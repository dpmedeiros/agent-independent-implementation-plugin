"""`improve apply <id>` and `improve apply <id> --undo` (K14, K15), and `improve show <id> --patch` (K13): writing a
folder fix into the user's folder, and taking it out again.

The user's files come first. Every read and write goes through a folder opened once and then through open directories,
never through a path that could be swapped for a link meanwhile. The folder must match the fix (K32): each path the fix
changes holds its start or its target, and every other path is as in the snapshot the fix was made from. Before each
rename or removal the path is read again, and a path that holds anything else is left alone. A path is written through a
temporary file in its own folder, renamed over it, so a kill leaves the old file or the new one, never half of one.
Nothing here touches git's index or refs in the folder: they are not written, and no command that reads the folder's
repository can run a program of it.
"""

import json
import os
from pathlib import Path
import secrets
import stat
import sys

from loop import (
    checks, commands, common, config as loop_config, folders, listing, reconcile, runner, state as loop_state,
    suggestions,
)

NO_TERMINAL = "improve apply asks you to confirm; run it in a terminal"
EXIT_FAILED, EXIT_USAGE, EXIT_LOCK_HELD = 1, 2, 3
CHANGED = "#{number} changed; nothing was applied"
GONE = "the fix of #{number} is gone"
UNREAD = "the fix of #{number} can't be read now: {problem}"
TOO_LARGE = "the fix of #{number} is past what the loop reads"
UNCHECKED = "#{number} has no current check, so nothing was written; run improve to check it, then try again"
NO_BACKUP = "#{number} has no backup"
UNSAFE_TEXT = "changes a path apply won't write"
BACKUP_DAYS = 14
ONLY_OWNER = 0o600


class Stop(Exception):
    """A command ends here with this message and exit code. Nothing it printed before changes."""

    def __init__(self, text: str, code: int = EXIT_FAILED):
        super().__init__(text)
        self.text, self.code = text, code


class Hinted(Stop):
    """A Stop that `run` ends with where the item's backup is, when there is one at that moment (K32)."""


class FolderUnread(Hinted):
    """A Stop because the folder can't be read."""


def refused(text: str, problem: folders.Unreadable) -> FolderUnread:
    """The Stop for a folder that can't be read before anything is written: exit 2 when a permission stops the read, as
    the user can give it back, else exit 1."""
    return FolderUnread(text, EXIT_USAGE if isinstance(problem, folders.Denied) else EXIT_FAILED)


def say(text: str, stream=None) -> None:
    print(loop_state.sanitize(text), file=stream or sys.stdout)


def named(paths: list) -> str:
    return ", ".join(folders.text_of(path) for path in paths[:10]) + (" and more" if len(paths) > 10 else "")


# What the item is


class Target:
    """The item a command is about, its folder and its fix as the store holds them."""

    def __init__(self, repo: loop_config.Repo, item: dict, fix: folders.Fix, before: dict):
        self.repo, self.item, self.fix, self.before = repo, item, fix, before


def check_item(item: dict | None, repo: loop_config.Repo | None, number: int, undo: bool) -> None:
    """Refuse, with exit 2 and a reason, an item the command doesn't take (K14, K15)."""
    if item is None:
        raise Stop(f"{commands.NO_ITEM.format(number=number)}; run improve to list the items", EXIT_USAGE)
    if repo is None or not repo.folder:
        raise Stop(f"#{number} isn't a fix for a folder, so improve apply doesn't take it", EXIT_USAGE)
    if not isinstance(item.get("change"), dict):
        raise Stop(f"#{number} has no fix to {'restore' if undo else 'apply'}", EXIT_USAGE)
    if undo:
        return
    if (item.get("state"), item.get("reason")) not in (("waiting", "ready-to-apply"), ("done", "applied")):
        raise Stop(f"#{number} can't be applied now: {loop_state.state_text(item)}", EXIT_USAGE)


def require_check(item: dict) -> None:
    """Refuse an item without a current check that lets its fix be written (K14): the check must have been made at the
    fix's commit under the current rules, and not have found a path `apply` won't write. A check that couldn't run is
    none, not a pass, and so is one an item closed by hand never had."""
    number, check = item["id"], loop_state.current_check(item)
    if check is None:
        raise Stop(UNCHECKED.format(number=number))
    if check.get("status") == checks.UNSAFE_FILE:
        raise Stop(f"#{number} {UNSAFE_TEXT}", EXIT_USAGE)


def explain_unchecked(repo: loop_config.Repo) -> None:
    """Raise Stop with K10's reason when a folder that holds .git can't be read, as that is why a fix may have no check:
    one that couldn't run stores none (K33)."""
    if folders.has_git(repo.path):
        try:
            folders.listed_paths(repo.path)
        except folders.Unreadable as problem:
            raise refused(f"the folder can't be read: {problem}", problem) from None


def load_target(repo: loop_config.Repo, item: dict) -> Target:
    """Read the fix from the store. Raises Stop when the store or the commit is gone, when git can't read it, or when it
    passes a limit."""
    number, head = item["id"], item["change"].get("head")
    try:
        base = folders.base_of_fix(repo.home, head)
        fix = folders.load_fix(repo.home, base, head)
        return Target(repo, item, fix, folders.base_files(repo.home, base))
    except folders.FixTooLarge:
        raise Stop(TOO_LARGE.format(number=number)) from None
    except folders.FixGone:
        raise Stop(GONE.format(number=number)) from None
    except folders.Unreadable as problem:
        raise Stop(UNREAD.format(number=number, problem=problem)) from None


def backup_of(state: Path, item: dict) -> Path:
    return folders.backup_path(state, item)


def backup_exists(state: Path, item: dict) -> bool:
    """Tell whether the item's backup is there. Raises Stop when the backups can't be searched, which is no answer."""
    try:
        return folders.backup_exists(backup_of(state, item))
    except folders.Unreadable as problem:
        raise Stop(f"the backups can't be searched: {problem}") from None


def backup_hint(state: Path, item: dict) -> str:
    try:
        place = backup_of(state, item)
        return f"; the backup is in {place}" if folders.backup_exists(place) else ""
    except folders.Unreadable:
        return ""


def inspect(state: Path, target: Target, hint: bool = True) -> None:
    """Compare the folder with the fix (K32) and raise Stop, naming the paths, when it doesn't match."""
    repo, item = target.repo, target.item
    try:
        top = folders.open_top(repo.path)
    except folders.Unreadable as problem:
        raise refused(f"{repo.path} can't be read: {problem}", problem) from None
    try:
        listed = set(folders.listed_paths(repo.path)) if folders.has_git(repo.path) else None
        taken = folders.read_folder(repo.path, folders.MATCH_LIMITS, top)
        standing = folders.stands(top, target.fix, target.before, listed, taken)
    except folders.Unreadable as problem:
        raise refused(f"the folder can't be read: {problem}", problem) from None
    finally:
        os.close(top)
    if target.fix.odd:
        raise Stop(f"#{item['id']} {UNSAFE_TEXT}", EXIT_USAGE)
    if standing.problems:
        raise Stop(f"the folder no longer matches the fix of #{item['id']}; these differ: {named(standing.problems)}"
                   f"{backup_hint(state, item) if hint else ''}")


def recheck_ignored(target: Target) -> None:
    """In a folder that holds .git, git's ignore rules may have come to cover a path the fix writes (K14)."""
    if not folders.has_git(target.repo.path):
        return
    try:
        problem = folders.ignored_reason(target.repo.path,
                                         [change.path for change in target.fix.changes if change.target is not None])
    except folders.Unreadable as unread:
        raise refused(f"nothing was written: git couldn't say which paths it ignores: {unread}", unread) from None
    if problem:
        raise Stop(f"nothing was written: {problem}")


# The question


def mode_text(file: folders.File | None) -> str:
    return "none" if file is None else ("755" if file.executable else "644")


def undo_line(change: folders.Change) -> str:
    """What `--undo` does to one path: the reverse of the fix's change (K15)."""
    path = folders.text_of(change.path)
    if change.start is None:
        return f"  {path}  removed"
    if change.target is None:
        return f"  {path}  restored, mode {mode_text(change.start)}"
    if change.start.content == change.target.content:
        return f"  {path}  mode {mode_text(change.target)} -> {mode_text(change.start)}"
    return f"  {path}  restored, mode {mode_text(change.start)}"


def change_line(change: folders.Change) -> str:
    path = folders.text_of(change.path)
    if change.target is None:
        return f"  {path}  deleted"
    if change.start is None:
        return f"  {path}  new file, mode {mode_text(change.target)}"
    if change.start.content == change.target.content:
        return f"  {path}  mode {mode_text(change.start)} -> {mode_text(change.target)}"
    return f"  {path}  edited, mode {mode_text(change.target)}"


def show_plan(target: Target, undo: bool) -> None:
    item = target.item
    say(f"#{item['id']} {'restores' if undo else 'changes'} these files in {target.repo.path}:")
    for change in target.fix.changes:
        say(undo_line(change) if undo else change_line(change))
    detail = item.get("detail")
    if detail and not undo:
        say(str(detail))


# Writing


def with_execute_bits(mode: int, executable: bool) -> int:
    """Return the bits with execute set where read is, or with no execute bit at all, as the version says: the other
    bits of the file stay, so 0600 becomes 0700, 0644 becomes 0755 and 0700 becomes 0600."""
    if executable:
        return mode | ((mode & 0o444) >> 2)
    return mode & ~0o111


def new_mode(executable: bool, existing: int | None, copied: int | None) -> int:
    """The bits of a file written (K32): it keeps the other bits of the one it replaces, and only its execute bits
    follow the version; one that replaces none takes those of its backup copy, else a file `--undo` makes is for its
    owner only and one `apply` makes takes the umask's bits."""
    if existing is not None:
        return with_execute_bits(existing, executable)
    if copied is not None:
        return with_execute_bits(copied, executable)
    return with_execute_bits(ONLY_OWNER, executable)


def create_mode(executable: bool, undo: bool, copied: int | None) -> int:
    if undo or copied is not None:
        return new_mode(executable, None, copied)
    mask = os.umask(0)
    os.umask(mask)
    return (0o777 if executable else 0o666) & ~mask


def write_file(directory: int, name: bytes, content: bytes, mode: int, still_expected=None) -> None:
    """Write the content to the temporary name beside the path and rename it over the path. `still_expected` runs once the
    temporary file is complete, just before the rename, and raises to stop it; the temporary file is then removed."""
    temporary = folders.TEMPORARY.encode()
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, ONLY_OWNER,
                         dir_fd=directory)
    try:
        try:
            write_all(descriptor, content)
            os.fchmod(descriptor, mode)
        finally:
            os.close(descriptor)
        if still_expected is not None:
            still_expected()
        os.rename(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
    except BaseException:
        try:
            os.unlink(temporary, dir_fd=directory)
        except OSError:
            pass
        raise


def existing_mode(directory: int, name: bytes) -> int | None:
    try:
        status = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except OSError:
        return None
    return stat.S_IMODE(status.st_mode) if stat.S_ISREG(status.st_mode) else None


def copied_mode(backup: Path | None, path: bytes) -> int | None:
    if backup is None:
        return None
    try:
        status = os.lstat(os.path.join(os.fsencode(backup), path))
    except OSError:
        return None
    return stat.S_IMODE(status.st_mode) if stat.S_ISREG(status.st_mode) else None


def clear_temporary_files(top: int, fix: folders.Fix) -> None:
    """Remove a regular file with the temporary name beside every path the fix changes (K32)."""
    for directory_path in dict.fromkeys(change.path.rpartition(b"/")[0] for change in fix.changes):
        try:
            directory = folders.open_parent(top, [part for part in directory_path.split(b"/") if part])
        except folders.Blocked:
            continue
        if directory is None:
            continue
        try:
            status = os.stat(folders.TEMPORARY, dir_fd=directory, follow_symlinks=False)
            if stat.S_ISREG(status.st_mode):
                os.unlink(folders.TEMPORARY, dir_fd=directory)
        except FileNotFoundError:
            pass
        finally:
            os.close(directory)


def write_paths(repo: loop_config.Repo, fix: folders.Fix, undo: bool, backup: Path | None) -> None:
    """Write each path not yet as wanted: the targets for `apply`, the starts for `--undo`. Each path is read again just
    before its rename or removal through the open folder, and one that holds anything else is named and left, and the
    paths already written stay (K32). Raises Stop."""
    try:
        top = folders.open_top(repo.path)
    except folders.Unreadable as problem:
        raise FolderUnread(f"{repo.path} can't be read: {problem}") from None
    try:
        clear_temporary_files(top, fix)
        for change in sorted(fix.changes, key=lambda each: each.path):
            want, other = (change.start, change.target) if undo else (change.target, change.start)
            write_path(top, change, want, other, undo, backup)
    except folders.Blocked as blocked:
        raise Hinted(f"stopped: {blocked.path.decode('utf-8', 'replace')} can't be written through a link or a file; "
                     "what was written stays") from None
    except folders.Unreadable as problem:
        raise FolderUnread(f"stopped: {problem}; what was written stays") from None
    except OSError as error:
        raise Hinted(f"stopped: {error.strerror or error}; what was written stays") from None
    finally:
        os.close(top)


def write_path(top: int, change: folders.Change, want: folders.File | None, other: folders.File | None, undo: bool,
               backup: Path | None) -> None:
    parts = change.path.split(b"/")
    directory = folders.open_parent(top, parts[:-1], make=want is not None)
    if directory is None:
        return  # Nothing above it, so there is nothing to remove.
    def changed() -> Hinted:
        return Hinted(f"stopped: {folders.text_of(change.path)} changed while it ran, and keeps the change; what was "
                      "written stays")

    def still_expected() -> None:
        """Read the path again once the new content is staged: it must still hold what it held (K32)."""
        again = folders.stand(directory, parts[-1], change.path)
        if again is folders.NEITHER or again != other:
            raise changed()

    try:
        found = folders.stand(directory, parts[-1], change.path)
        if found == want and found is not folders.NEITHER:
            return
        if found is folders.NEITHER or found != other:
            raise changed()
        if want is None:
            os.unlink(parts[-1], dir_fd=directory)
            return
        present = existing_mode(directory, parts[-1])
        copied = copied_mode(backup, change.path) if undo else None
        mode = new_mode(want.executable, present, copied) if present is not None else create_mode(
            want.executable, undo, copied)
        write_file(directory, parts[-1], want.content, mode, still_expected)
    finally:
        os.close(directory)


# Backups


def read_with_mode(top: int, path: bytes) -> tuple[folders.File | None, int]:
    """Return the file at a path as the folder holds it now, with its permission bits. Raises Blocked."""
    parts = path.split(b"/")
    directory = folders.open_parent(top, parts[:-1])
    if directory is None:
        return None, 0
    try:
        found = folders.stand(directory, parts[-1], path)
        if found is None:
            return None, 0
        if found is folders.NEITHER:
            raise folders.Blocked(path)
        return found, existing_mode(directory, parts[-1]) or ONLY_OWNER
    finally:
        os.close(directory)


def write_all(descriptor: int, content: bytes) -> None:
    view, written = memoryview(content), 0
    while written < len(content):
        written += os.write(descriptor, view[written:])


def save_copy(root: Path, path: bytes, file: folders.File, mode: int) -> None:
    place = os.path.join(os.fsencode(root), path)
    os.makedirs(os.path.dirname(place), mode=0o700, exist_ok=True)
    descriptor = os.open(place, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, ONLY_OWNER)
    try:
        write_all(descriptor, file.content)
        os.fchmod(descriptor, mode)
    finally:
        os.close(descriptor)


def make_backup(state: Path, target: Target) -> Path:
    """Make the backup of the files at the fix's paths (K14): copies with their permission bits, made under another name
    and renamed when complete. A backup already there is kept, and its days start again. The fix's commit is held by a
    ref first, so no pack takes the objects the backup restores from. Raises Stop."""
    final = backup_of(state, target.item)
    store, head = target.repo.home, target.fix.head
    ref = f"{folders.BACKUP_REFS}/{final.name}"
    if common.git_raw(store, "update-ref", ref, head).returncode != 0:
        raise Stop("git couldn't keep the fix: nothing was applied")
    common.make_private_directory(final.parent)
    if backup_exists(state, target.item):
        os.utime(final)
        return final
    temporary = final.parent / f".making-{final.name}-{secrets.token_hex(4)}"
    try:
        top = folders.open_top(target.repo.path)
    except folders.Unreadable as problem:
        raise refused(f"{target.repo.path} can't be read: {problem}", problem) from None
    try:
        os.mkdir(temporary, 0o700)
        for change in target.fix.changes:
            found, mode = read_with_mode(top, change.path)
            if found is None:
                continue
            if found not in (change.start, change.target):
                raise Stop(f"nothing was applied: {folders.text_of(change.path)} changed before its backup was made")
            save_copy(temporary, change.path, found, mode)
        os.rename(temporary, final)
    except folders.Blocked as blocked:
        discard(temporary)
        raise Stop(f"nothing was applied: {blocked.path.decode('utf-8', 'replace')} changed before its backup was "
                   "made") from None
    except folders.Unreadable as problem:
        discard(temporary)
        raise refused(f"improve: nothing was applied: {problem}", problem) from None
    except (Stop, OSError):
        discard(temporary)
        raise
    finally:
        os.close(top)
    return final


def discard(path: Path) -> None:
    """Delete a folder made under another name, never following a link; a failure leaves it for cleanup."""
    try:
        common.remove_tree(path)
    except OSError:
        pass


def remove_backup(state: Path, target: Target) -> None:
    """Delete the backup by renaming it first, so a stop leaves no complete one, then its ref last (K15)."""
    final = backup_of(state, target.item)
    if backup_exists(state, target.item):
        gone = final.parent / f".removing-{final.name}-{secrets.token_hex(4)}"
        try:
            os.rename(final, gone)
        except OSError as error:
            # The folder is restored and recorded by now, so this is a line, not a failure; cleanup deletes the backup.
            say(f"couldn't delete the backup {final}: {error.strerror or error}; cleanup deletes it once the item no "
                f"longer waits and the backup is {BACKUP_DAYS} days old", sys.stderr)
            return
        discard(gone)
    ref = f"{folders.BACKUP_REFS}/{final.name}"
    if common.git_raw(target.repo.home, "update-ref", "-d", ref).returncode != 0:
        common.log_line(state, f"couldn't delete the ref {ref}; cleanup deletes it once the backup is gone")


# Recording


def record(state: Path, number: int, undo: bool) -> None:
    """Record the state `apply` or `--undo` leaves, unless the item was dismissed meanwhile."""
    with loop_state.transaction(state) as loaded:
        item = loop_state.item_numbered(loaded.document, number)
        if item is None or not isinstance(item.get("change"), dict):
            return
        before = loop_state.snapshot(item)
        if item.get("state") == "dismissed":
            if undo:  # The item stays dismissed, but its fix is no longer in the folder (W1).
                item.pop("shipped_at", None)
                loop_state.finish(item, before)
            return
        if undo:
            check = loop_state.current_check(item)
            loop_state.set_state(item, "waiting", "ready-to-apply")
            item.pop("shipped_at", None)  # The fix is no longer in the folder (W1).
            if check is not None:
                loop_state.place_folder(item, check)
        else:
            loop_state.set_state(item, "done", "applied")
            item["approval"] = None
        loop_state.finish(item, before)


# The commands


def command(state: Path, number: int, undo: bool = False) -> int:
    """`improve apply <id>` and `improve apply <id> --undo`. Return 0 when done, 1 when the user said no or the folder
    doesn't match or the write stopped, 2 for an item it doesn't take or when no person can answer, and 3 while a run
    holds the lock."""
    try:
        return run(state, number, undo)
    except Stop as stop:
        say(stop.text, sys.stderr)
        return stop.code


def run(state: Path, number: int, undo: bool) -> int:
    if not commands.at_terminal(NO_TERMINAL):
        return EXIT_USAGE
    commands.require_configured(state)
    loaded = reconcile.refresh(state)
    commands.warn_if_published_unreadable(loaded)
    item = loop_state.item_numbered(loaded.document, number)
    repos = loop_config.repos(loaded.settings)
    repo = next((each for each in repos if item is not None and each.key == item.get("repo")), None)
    check_item(item, repo, number, undo)
    try:
        return ask_and_write(state, number, undo, item, repo)
    except Hinted as stopped:
        raise Stop(stopped.text + backup_hint(state, item), stopped.code) from None


def ask_and_write(state: Path, number: int, undo: bool, item: dict, repo: loop_config.Repo) -> int:
    """Everything after the item is known to be one the command takes."""
    if not undo:
        if loop_state.current_check(item) is None:
            explain_unchecked(repo)
        require_check(item)
    target = load_target(repo, item)
    if undo and not backup_exists(state, item):
        raise Stop(NO_BACKUP.format(number=number))
    inspect(state, target)
    if not undo:
        recheck_ignored(target)
        for line in suggestions.dismissed_lines(item):
            say(line)
    show_plan(target, undo)
    folder = repo.key
    question = f"Restore #{number} in {folder}?" if undo else f"Apply #{number} to {folder}?"
    if not commands.confirmed(question):
        say("Cancelled; nothing was changed.")
        return EXIT_FAILED
    lock = common.acquire_worker_lock_after_cleanup(state, "cleanup", "user")
    if lock is None:
        say(listing.held_text(state), sys.stderr)
        return EXIT_LOCK_HELD
    try:
        return finish(state, number, undo, item, repo)
    finally:
        common.release_worker_lock(lock)


def unchanged(state: Path, number: int, seen: dict, undo: bool) -> dict:
    """Read the item again after the answer, and raise Stop when it is not the item that was shown."""
    document = loop_state.read_document(state) or {"items": {}}
    item = loop_state.item_numbered(document, number)
    if item is None:
        raise Stop(CHANGED.format(number=number))
    if undo:
        if (item.get("change") or {}).get("head") != seen["change"]["head"] or item.get("repo") != seen.get("repo"):
            raise Stop(CHANGED.format(number=number))
    elif json.dumps(item, sort_keys=True) != json.dumps(seen, sort_keys=True):
        raise Stop(CHANGED.format(number=number))
    return item


def finish(state: Path, number: int, undo: bool, seen: dict, repo: loop_config.Repo) -> int:
    """Everything after the `y`, holding the run lock."""
    item = unchanged(state, number, seen, undo)
    if not undo:
        require_check(item)
    target = load_target(repo, item)
    if undo and not backup_exists(state, item):
        raise Stop(NO_BACKUP.format(number=number))  # A cleanup may have deleted it while the question waited.
    inspect(state, target)
    if not undo:
        recheck_ignored(target)
        backup = make_backup(state, target)
        write_paths(repo, target.fix, False, None)
        record(state, number, False)
        say(f"applied #{number}; a backup of the files it changed is in {backup} for {BACKUP_DAYS} days")
        return 0
    backup = backup_of(state, item)
    write_paths(repo, target.fix, True, backup)
    record(state, number, True)
    remove_backup(state, target)
    say(f"restored #{number}")
    return 0


# improve show <id> --patch (K13)


def patch_command(state: Path, number: int) -> int:
    """Print a folder fix as `git diff --text` from its base, with paths relative to the folder. A pipe gets git's own
    bytes; a terminal gets the visible form, which is for reading only. Return 2 for a fix `apply` won't write."""
    loaded = reconcile.refresh(state)
    commands.warn_if_published_unreadable(loaded)
    item = loop_state.item_numbered(loaded.document, number)
    if item is None:
        say(commands.NO_ITEM.format(number=number), sys.stderr)
        return EXIT_USAGE
    repo = next((each for each in loop_config.repos(loaded.settings) if each.key == item.get("repo")), None)
    if repo is None or not repo.folder or not isinstance(item.get("change"), dict):
        say(f"#{number} has no fix for a folder to show as a patch", sys.stderr)
        return EXIT_USAGE
    if item.get("reason") == "unsafe-file":
        say(f"#{number} {UNSAFE_TEXT}, so it has no patch", sys.stderr)
        return EXIT_USAGE
    head = item["change"].get("head")
    try:
        base = folders.base_of_fix(repo.home, head)
        result = folders.read_store(repo.home, *patch_arguments(base, head))
    except folders.FixGone:
        say(GONE.format(number=number), sys.stderr)
        return EXIT_FAILED
    except folders.Unreadable as problem:
        say(UNREAD.format(number=number, problem=problem), sys.stderr)
        return EXIT_FAILED
    if result.returncode != 0:
        say(UNREAD.format(number=number, problem=f"git diff failed: {common.failure_text(result.stderr.decode())}"),
            sys.stderr)
        return EXIT_FAILED
    if sys.stdout.isatty():
        print(loop_state.visible(result.stdout.decode("utf-8", errors="replace")), end="")
    else:
        sys.stdout.buffer.write(result.stdout)
        sys.stdout.buffer.flush()
    return 0


def patch_arguments(base: str, head: str) -> list[str]:
    return ["-c", "core.attributesFile=/dev/null", *common.inspection_options(
        "diff", "--text", "--no-renames", "--no-textconv", base, head)]
