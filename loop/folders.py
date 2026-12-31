"""Folders the loop tracks without git (part C of Release 4.3): the one reader of a folder's files (K10), the store that
stands in for a checkout (K11), what a fix changes in a folder (K32, K33) and the packing of stores (K36).

Every read of a folder goes through `read_folder`: the snapshot, the test of a fix's paths, `apply`, `--undo` and the
check for a fix applied by hand. It never follows a link, and works through open directories, so a folder swapped for a
link while it runs is not read or written through. The writes of `apply` and `--undo` are in loop/apply.py.
"""

from dataclasses import dataclass, field
import errno
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import tempfile
import time
from typing import NamedTuple

from loop import common, config, privacy, state

MIB = 1024 * 1024
TEMPORARY = ".improve-tmp"
SNAPSHOT = common.FALLBACK_BASE
BACKUP_REFS = "refs/improvement-loop/backups"
LOOP_NAME, LOOP_EMAIL = "Improvement loop", "improvement-loop@example.invalid"
FILE_LIMIT = MIB
EXEC_BIT = 0o100
GIT_SECONDS = 60
PACK_SECONDS = 60
TERM_WAIT_SECONDS = 10
REGULAR_MODES = ("100644", "100755")
SECRET_ENDINGS = (".pem", ".key", ".p12", ".pfx")
SECRET_STARTS = ("id_rsa", "id_ecdsa", "id_ed25519", ".env.", "credentials.")
SECRET_NAMES = (".env", ".netrc", ".npmrc", ".pypirc", ".git-credentials", "credentials")
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
ATTRIBUTES = "* -text -filter -ident !working-tree-encoding\n"
# The most content of a fix that is read: two versions of K10's 16 MiB.
BLOB_LIMIT = 32 * MIB
TOO_BIG = "its files are past what the loop reads of a folder"
SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


class Limits(NamedTuple):
    files: int
    size: int


READ_LIMITS = Limits(1000, 16 * MIB)
MATCH_LIMITS = Limits(2000, 32 * MIB)


class Unreadable(Exception):
    """The folder, or its store, can't be read this time. The text says why."""


class Denied(Unreadable):
    """The operating system refused a read: a permission the user can give back."""


class OverLimit(Unreadable):
    """A read of the store passed one of R3-20's limits: time, output or memory."""


@dataclass(frozen=True)
class File:
    """A file as K32 knows it: its content and its owner's execute bit. `modified` is when it was last changed on disk,
    which K30 reads and no comparison of two files uses."""

    executable: bool
    content: bytes
    modified: float = field(default=0.0, compare=False)


class Taken(NamedTuple):
    """What K10 reads of a folder: {path as bytes: File} and how many files it left out."""

    files: dict
    left_out: int


def text_of(path: bytes) -> str:
    return os.fsdecode(path)


def is_secret_name(name: bytes) -> bool:
    lowered = os.fsdecode(name).lower()
    return (lowered in SECRET_NAMES or lowered.endswith(SECRET_ENDINGS) or lowered.startswith(SECRET_STARTS))


def holds_credential(content: bytes) -> bool:
    text = content.decode("utf-8", errors="replace")
    return any(next(privacy.finder(pattern, "credential")(text, 0), None) for pattern in privacy.CREDENTIALS)


def is_git_name(name: bytes) -> bool:
    return name.lower() == b".git"


def is_skipped_name(name: bytes) -> bool:
    return is_git_name(name) or name == TEMPORARY.encode()


def is_writable_path(path: bytes) -> bool:
    """Tell whether no part of a path is a name K10 skips, a dot part or empty: such a path is never written, matched or
    read, wherever the skipped name stands in it (K10, K33)."""
    return not any(is_skipped_name(part) or part in (b".", b"..") or not part for part in path.split(b"/"))


def unreadable(path: bytes | str, error: OSError) -> Unreadable:
    shown = path if isinstance(path, str) else text_of(path)
    return (Denied if isinstance(error, PermissionError) else Unreadable)(
        f"{shown} can't be read: {error.strerror or error}")


def read_file(directory: int, name: bytes, path: bytes) -> File | None | int:
    """Read the regular file `name` in an open directory. Return None for something that isn't a regular file, and
    LEFT_OUT for a file K10 leaves out. Raises Unreadable."""
    try:
        descriptor = os.open(name, FILE_FLAGS, dir_fd=directory)
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENXIO, errno.ENOTDIR):
            return None
        raise unreadable(path, error) from error
    try:
        status = os.fstat(descriptor)
        if not stat.S_ISREG(status.st_mode):
            return None
        if is_secret_name(name) or status.st_size > FILE_LIMIT:
            return LEFT_OUT
        chunks, size = [], 0
        while True:
            chunk = os.read(descriptor, MIB)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
            if size > FILE_LIMIT:
                return LEFT_OUT
        content = b"".join(chunks)
    except OSError as error:
        raise unreadable(path, error) from error
    finally:
        os.close(descriptor)
    if holds_credential(content):
        return LEFT_OUT
    return File(bool(status.st_mode & EXEC_BIT), content, status.st_mtime)


LEFT_OUT = -1
# What an open says of a path that isn't there, is a link where a folder should be, or isn't a folder.
ABSENT = (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)


def open_top(path: str | Path) -> int:
    """Open the configured folder, following a link at its own name once, as a configured path may be one."""
    try:
        return os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ENOTDIR):
            raise Unreadable(f"{path} isn't a folder") from error
        raise unreadable(str(path), error) from error


class Reader:
    """One read of a folder: what it takes, what it leaves out and the limits."""

    def __init__(self, limits: Limits):
        self.limits, self.files, self.left_out, self.size = limits, {}, 0, 0

    def add(self, path: bytes, found) -> None:
        if found is None:
            return
        if found == LEFT_OUT:
            self.left_out += 1
            return
        if len(self.files) >= self.limits.files:
            raise Unreadable(f"it has more than {self.limits.files:,} files the loop can read")
        self.size += len(found.content)
        if self.size > self.limits.size:
            raise Unreadable(f"it has more than {self.limits.size // MIB} MiB the loop can read")
        self.files[path] = found

    def walk(self, directory: int, prefix: bytes) -> None:
        try:
            with os.scandir(directory) as entries:
                names = sorted(os.fsencode(entry.name) for entry in entries)
        except OSError as error:
            raise unreadable(prefix or b".", error) from error
        for name in names:
            if is_skipped_name(name):
                continue
            path = prefix + name
            try:
                status = os.stat(name, dir_fd=directory, follow_symlinks=False)
            except FileNotFoundError:
                continue
            except OSError as error:
                raise unreadable(path, error) from error
            if stat.S_ISDIR(status.st_mode):
                self.walk_into(directory, name, path, status)
            elif stat.S_ISREG(status.st_mode):
                self.add(path, read_file(directory, name, path))

    def walk_into(self, directory: int, name: bytes, path: bytes, listed: os.stat_result) -> None:
        try:
            child = os.open(name, DIRECTORY_FLAGS, dir_fd=directory)
        except OSError as error:
            if error.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT):
                return  # Swapped for a link or removed since it was listed: it isn't read.
            raise unreadable(path, error) from error
        try:
            now = os.fstat(child)
            if (now.st_dev, now.st_ino) == (listed.st_dev, listed.st_ino):
                self.walk(child, path + b"/")
        finally:
            os.close(child)

    def take_listed(self, top: int, listed: list) -> None:
        """Take the files git lists. A path that isn't on disk, or lies under a link or a file, is absent; one under a
        folder that can't be read makes the folder unreadable, raised as Unreadable (K10)."""
        for path in listed:
            parts = path.split(b"/")
            if path.endswith(b"/") or any(is_skipped_name(part) for part in parts) or not all(parts):
                continue
            directory = descend(top, parts[:-1], path)
            if directory is None:
                continue
            try:
                try:
                    status = os.stat(parts[-1], dir_fd=directory, follow_symlinks=False)
                except OSError as error:
                    if error.errno in ABSENT:
                        continue
                    raise unreadable(path, error) from error
                if stat.S_ISREG(status.st_mode):
                    self.add(path, read_file(directory, parts[-1], path))
            finally:
                os.close(directory)


def descend(top: int, parts: list, path: bytes) -> int | None:
    """Return an open directory at the path below `top`, or None when a part is missing, is a link or isn't a folder.
    Raises Unreadable when a part exists and can't be opened. The caller closes it."""
    current = os.dup(top)
    for part in parts:
        try:
            following = os.open(part, DIRECTORY_FLAGS, dir_fd=current)
        except OSError as error:
            os.close(current)
            if error.errno in ABSENT:
                return None
            raise unreadable(path, error) from error
        os.close(current)
        current = following
    return current


def has_git(path: str | Path) -> bool:
    return os.path.lexists(os.path.join(path, ".git"))


def refuse_leaving_paths(listed) -> None:
    """Raise Unreadable, naming the first path, for a path git lists that starts with `/` or has a `.` or `..` part: it
    leads out of the folder or names it, and the index that lists it may be hand-written (K10). A trailing slash, as a
    nested repository has, and names that only hold dots are fine. This comes before any use of a listed path."""
    for path in listed:
        if path.startswith(b"/") or any(part in (b".", b"..") for part in path.split(b"/")):
            raise Unreadable(f"git lists {state.sanitize(text_of(path))}, which leads out of the folder")


def index_only_ignore_files(folder: Path) -> dict:
    """Return {path: object} for each `.gitignore` the index marks skip-worktree with no regular file at its path, so
    that git takes its rules from the index (K10). One `ls-files` lists them all. Raises Unreadable."""
    result = common.checkout_git(folder, "ls-files", "-z", "-s", "-t", "--", ":(glob)**/.gitignore", text=False)
    if result.returncode != 0:
        raise Unreadable("git ls-files failed there")
    marked = {}
    for entry in result.stdout.split(b"\0"):
        fields, _, path = entry.partition(b"\t")
        tag, _, rest = fields.partition(b" ")
        _mode, _, rest = rest.partition(b" ")
        sha, _, stage = rest.partition(b" ")
        if tag == b"S" and stage == b"0" and path.rsplit(b"/", 1)[-1] == b".gitignore":
            marked[path] = sha
    if not marked:
        return {}
    refuse_leaving_paths(marked)
    top = open_top(folder)
    try:
        return {path: sha for path, sha in marked.items() if not has_regular_file(top, path)}
    finally:
        os.close(top)


def has_regular_file(top: int, path: bytes) -> bool:
    """Tell whether a regular file stands at a path below `top`, reached through no link."""
    parts = path.split(b"/")
    directory = descend(top, parts[:-1], path)
    if directory is None:
        return False
    try:
        return stat.S_ISREG(os.stat(parts[-1], dir_fd=directory, follow_symlinks=False).st_mode)
    except OSError as error:
        if error.errno in ABSENT:
            return False
        raise unreadable(path, error) from error
    finally:
        os.close(directory)


OBJECT_ID = re.compile(rb"\b(?:[0-9a-f]{40}|[0-9a-f]{64})\b")  # A git failure that names an object it couldn't read.


def check_ignore_files(folder: Path) -> None:
    """Raise Unreadable, naming the path, for an ignore file that git takes from the index and whose object isn't in
    the repository as a blob, whatever the entry's mode: the folder's ignore rules are then unknown (K10). Nothing is
    fetched, as the loop's git has no transport and no lazy fetch (R3-19)."""
    wanted = index_only_ignore_files(folder)
    if not wanted:
        return
    # In path order, so that the first object without a definite answer is the first path's. A partial clone's git can
    # die at a missing object instead of saying "missing", after answering for those before it.
    first = {}
    for path in sorted(wanted):
        first.setdefault(wanted[path], path)
    result = common.checkout_git(folder, "cat-file", "--batch-check", text=False,
                                 stdin=b"".join(sha + b"\n" for sha in first))
    answers = result.stdout.splitlines()
    for number, (sha, path) in enumerate(first.items()):
        fields = answers[number].split(b" ") if number < len(answers) else []
        if not (len(fields) == 3 and fields[0] == sha and fields[1] == b"blob" and fields[2].isdigit()):
            raise Unreadable(f"{text_of(path)} is an ignore file git takes from its index, and its object isn't here")
    if result.returncode != 0:
        raise Unreadable("git cat-file failed there")


def listed_paths(path: str | Path) -> list:
    """Return the paths git lists for a folder that holds `.git` (K10). Raises Unreadable. Git prints a warning, and
    still exits 0, for a folder it couldn't open, whose files it then leaves out, so any text on its standard error is
    a failed read."""
    folder = Path(path)
    try:
        top = common.checkout_git(folder, "rev-parse", "--show-toplevel")
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != folder.resolve():
            raise Unreadable("git doesn't read its .git as the repository of the folder")
        result = common.checkout_git(folder, "ls-files", "-z", "-co", "--exclude-standard", "--deduplicate",
                                     text=False)
        if result.returncode == 0:
            refuse_leaving_paths(entry for entry in result.stdout.split(b"\0") if entry)
        if result.returncode == 0 or OBJECT_ID.search(result.stderr):
            check_ignore_files(folder)  # Before the warning, which doesn't name the file, so the reason does.
    except common.CheckoutUnreadable as error:
        raise Unreadable(str(error)) from error
    if result.returncode != 0:
        raise Unreadable("git ls-files failed there")
    if result.stderr.strip():
        problem = common.failure_text(result.stderr.decode("utf-8", errors="replace"))
        raise Unreadable(f"git ls-files couldn't read all of it: {problem}")
    return list(dict.fromkeys(entry for entry in result.stdout.split(b"\0") if entry))


def read_folder(path: str | Path, limits: Limits = READ_LIMITS, top: int | None = None) -> Taken:
    """Read a folder as K10 says. Raises Unreadable, with the reason, for a folder it can't read or that is past the
    limits. `top` is an open folder, for a caller that keeps one."""
    own = top is None
    top = open_top(path) if own else top
    try:
        reader = Reader(limits)
        if has_git(path):
            reader.take_listed(top, listed_paths(path))
        else:
            reader.walk(top, b"")
        return Taken(reader.files, reader.left_out)
    finally:
        if own:
            os.close(top)


def changed_between(path: str | Path, start: float, end: float) -> bool:
    """Tell whether a file K10 takes in the folder was last changed from `start` until `end` (K30). A file it leaves
    out never counts. A folder it can't read counts for nothing."""
    try:
        taken = read_folder(path)
    except Unreadable:
        return False
    return any(start <= each.modified <= end for each in taken.files.values())


# The store


def git_in(store: Path, *arguments: str, stdin: bytes | None = None, seconds: int = GIT_SECONDS):
    """Run a git command that writes to a store, within a time limit, and return its output as bytes. Raises Unreadable
    when it runs out of time. Reads use `read_store`."""
    try:
        return common.git_within(store, *arguments, seconds=seconds, text=False, drop=common.LOCATING_VARIABLES,
                                 stdin=stdin)
    except subprocess.TimeoutExpired:
        raise Unreadable(f"git {common.subcommand_of(arguments)} ran out of time") from None


def read_store(store: Path, *arguments: str, stdin: bytes | None = None, env: dict | None = None):
    """Run a git read in a store within R3-20's limits, as every read of an agent's fix is (`checks.inspect_git`): no
    transport and no lazy fetch, and limits on time, output and memory. Return its output as bytes. A failing exit is
    the result's, for the caller to tell from an answer. Raises OverLimit when a limit passes."""
    from loop import checks  # noqa: PLC0415 - checks reads this module too, so the import can't sit at the top.
    try:
        return checks.inspect_git(store, *arguments, stdin=stdin, env=env)
    except checks.TooLarge as problem:
        raise OverLimit(str(problem)) from None


def failed(result, what: str) -> Unreadable:
    """The error for a read that exited with a failure the caller can't take for an answer."""
    said = common.failure_text(result.stderr.decode("utf-8", errors="replace"))
    return Unreadable(f"git {what} failed in the store: {said}")


def config_value(store: Path, name: str) -> str:
    """Return a setting of the store's own configuration, or "" when it has none. Raises Unreadable."""
    result = read_store(store, "config", "--local", "--get", name)
    if result.returncode == 1:
        return ""  # `git config --get` exits 1 for a setting that isn't there.
    if result.returncode != 0:
        raise failed(result, "config")
    return result.stdout.decode("utf-8", errors="replace").strip()


def ensure_store(repo: config.Repo) -> Path:
    """Make the folder's store when it has none, and give it what K11 says: no automatic packing, no reflog and the
    loop's identity. Raises Unreadable when git can't."""
    store = repo.home
    if not (store / "HEAD").is_file():
        common.make_private_directory(store.parent)
        result = common.git_raw(store.parent, "init", "--quiet", "--bare", "--template=", "-b", "main", store.name)
        if result.returncode != 0:
            raise Unreadable(f"git init failed: {common.failure_text(result.stderr.decode('utf-8', 'replace'))}")
    wanted = (("gc.auto", "0"), ("core.logAllRefUpdates", "false"), ("user.name", LOOP_NAME),
              ("user.email", LOOP_EMAIL))
    for name, value in wanted:
        if name.startswith("user.") and config_value(store, name):
            continue
        if name == "gc.auto" and config_value(store, name) == value:
            continue
        if common.git_raw(store, "config", "--local", name, value).returncode != 0:
            raise Unreadable(f"git config failed in the store of {repo.key}")
    return store


def quoted(path: bytes) -> bytes:
    """Return a path as git fast-import's quoted form."""
    out = bytearray(b'"')
    for byte in path:
        if byte in (0x22, 0x5c):
            out += b"\\" + bytes([byte])
        elif byte < 0x20 or byte == 0x7f:
            out += b"\\%03o" % byte
        else:
            out.append(byte)
    return bytes(out + b'"')


def commit_stream(ref: str, files: dict, moment: int) -> bytes:
    identity = f"{LOOP_NAME} <{LOOP_EMAIL}> {moment} +0000".encode()
    message = b"Snapshot of the folder\n"
    parts = [b"commit %s\ncommitter %s\ndata %d\n%s" % (ref.encode(), identity, len(message), message)]
    for path in sorted(files):
        entry = files[path]
        mode = b"100755" if entry.executable else b"100644"
        parts.append(b"M %s inline %s\ndata %d\n%s\n" % (mode, quoted(path), len(entry.content), entry.content))
    return b"".join(parts)


def rev(store: Path, name: str) -> str | None:
    """Return the commit a name leads to, or None when there is none. Raises Unreadable when git failed: an answer
    that couldn't be read is not an answer of "none"."""
    result = read_store(store, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}")
    if result.returncode == 1:
        return None  # `--verify --quiet` exits 1, with nothing printed, for a name that leads to no commit.
    if result.returncode != 0:
        raise failed(result, "rev-parse")
    return result.stdout.decode().strip()


def tree_of(store: Path, commit: str) -> str:
    """Return a commit's tree. Raises Unreadable when git can't tell."""
    result = read_store(store, "rev-parse", "--verify", "--quiet", f"{commit}^{{tree}}")
    if result.returncode != 0:
        raise failed(result, "rev-parse")
    return result.stdout.decode().strip()


def snapshot(repo: config.Repo) -> tuple[str | None, int]:
    """Commit the files K10 reads to the folder's store as its snapshot when they differ from the latest one (K11).
    Return the snapshot's commit and how many files were left out, or None for the commit when the folder isn't
    readable: the reason is raised as Unreadable. Writes the blobs without filters, and the ref only after the commit is
    complete."""
    taken = read_folder(repo.path)
    store = ensure_store(repo)
    scratch = "refs/improvement-loop/snapshot-in-progress"
    result = git_in(store, "fast-import", "--quiet", "--force",
                    stdin=commit_stream(scratch, taken.files, int(time.time())))
    try:
        if result.returncode != 0:
            raise Unreadable("git fast-import failed in the store")
        new = rev(store, scratch)
        latest = rev(store, SNAPSHOT)
        if new is None:
            raise Unreadable("the store has no snapshot")
        if latest is not None and tree_of(store, latest) == tree_of(store, new):
            return latest, taken.left_out
        if common.git_raw(store, "update-ref", SNAPSHOT, new).returncode != 0:
            raise Unreadable("git update-ref failed in the store")
        return new, taken.left_out
    finally:
        # The next snapshot overwrites the scratch ref, so a failure to delete it costs nothing.
        common.git_raw(store, "update-ref", "-d", scratch)


def write_attributes(clone: Path) -> None:
    """Make the clone's own attributes outrank every .gitattributes, so no file changes bytes on checkout (K11)."""
    info = clone / ".git" / "info"
    info.mkdir(parents=True, exist_ok=True)
    (info / "attributes").write_text(ATTRIBUTES, encoding="utf-8")


def root_commit(store: Path, head: str) -> str | None:
    """Return the one commit without a parent in a fix's history, or None when there is not exactly one. Raises
    Unreadable when git failed."""
    result = read_store(store, "rev-list", "--max-parents=0", head)
    if result.returncode != 0:
        raise failed(result, "rev-list")
    roots = result.stdout.decode().split()
    return roots[0] if len(roots) == 1 else None


def base_of_fix(store: Path, head: str) -> str:
    """Return a fix's base (K11). Raises FixGone when the store or the commit is gone or has no single first commit, and
    Unreadable when git failed."""
    if not (store / "HEAD").is_file() or rev(store, head) is None:
        raise FixGone(head)
    base = root_commit(store, head)
    if base is None:
        raise FixGone(head)
    return base


def pack_store(store: Path, seconds: int = PACK_SECONDS) -> bool:
    """Run `git gc --prune=now --quiet` in a store (K36). A run that outlives its time gets SIGTERM first, so git
    removes its lock files, and SIGKILL after TERM_WAIT_SECONDS. Return whether it exited 0."""
    process = subprocess.Popen(
        [*common.git_prefix(store), *common.HARDENING, "gc", "--prune=now", "--quiet"], stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=common.git_environment(drop=common.LOCATING_VARIABLES),
        start_new_session=True)
    try:
        return process.wait(timeout=seconds) == 0
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=TERM_WAIT_SECONDS)
        except (subprocess.TimeoutExpired, ProcessLookupError, PermissionError):
            common.kill_process_group(process)
        return False
    finally:
        common.kill_process_group(process)


# Backups (K14)


def backup_name(number: int, head: str) -> str:
    return f"{number}-{head[:12]}"


def backup_path(state: Path, item: dict) -> Path | None:
    """Return where `apply` keeps the backup of a folder fix's item, or None for an item with no change."""
    change = item.get("change")
    head = change.get("head") if isinstance(change, dict) else None
    if not isinstance(head, str) or not SHA.fullmatch(head):
        return None
    return state / "backups" / backup_name(item["id"], head)


def backup_exists(path: Path) -> bool:
    """Tell whether a backup's folder is there. Raises Unreadable when the backups can't be searched: that is no answer
    of "no backup" (K36)."""
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError as error:
        raise unreadable(path, error) from error


# What a fix changes


class Change(NamedTuple):
    """One path a fix changes: its start and target, each a File or None for no file."""

    path: bytes
    start: File | None
    target: File | None


class Fix(NamedTuple):
    """A fix as K32 holds it: the changes, the paths whose mode isn't a regular file's, and the commits."""

    base: str
    head: str
    changes: list
    odd: list


class FixGone(Exception):
    """The fix's commit or its store is gone."""


class FixTooLarge(FixGone):
    """The fix's files are past BLOB_LIMIT: they can't be read, which isn't that the fix is gone."""


def over_limit(output: bytes, separators: int) -> None:
    """Raise FixTooLarge when git's output holds more entries than K32 reads, before anything parses it."""
    if output.count(b"\0") > separators:
        raise FixTooLarge("it names more files than the loop reads")


def blob_sizes(store: Path, shas: list) -> dict:
    """Return {sha: size} for these blobs from `cat-file --batch-check`, which reads no content. Raises FixGone for an
    object that is missing or isn't a blob."""
    result = read_store(store, "cat-file", "--batch-check", stdin=("\n".join(shas) + "\n").encode())
    if result.returncode != 0:
        raise failed(result, "cat-file")
    lines = result.stdout.decode().split("\n")
    sizes = {}
    for sha, line in zip(shas, lines):
        fields = line.split(" ")
        if len(fields) != 3 or fields[0] != sha or fields[1] != "blob" or not fields[2].isdigit():
            raise FixGone(sha)
        sizes[sha] = int(fields[2])
    return sizes


def read_blobs(store: Path, shas: list) -> dict:
    """Return {sha: bytes} for these blobs. Their sizes are read first, and past BLOB_LIMIT together none is read: it
    raises FixTooLarge. Raises FixGone for a missing object."""
    if not shas:
        return {}
    wanted = list(dict.fromkeys(shas))
    if sum(blob_sizes(store, wanted).values()) > BLOB_LIMIT:
        raise FixTooLarge(wanted[0])
    result = read_store(store, "cat-file", "--batch", stdin=("\n".join(wanted) + "\n").encode())
    if result.returncode != 0:
        raise failed(result, "cat-file")
    data, found, position = result.stdout, {}, 0
    for sha in wanted:
        end = data.find(b"\n", position)
        header = data[position:end].split(b" ") if end >= 0 else []
        if len(header) != 3 or header[1] != b"blob":
            raise FixGone(sha)
        size = int(header[2])
        found[sha] = data[end + 1:end + 1 + size]
        position = end + 1 + size + 1
    return found


def raw_changes(store: Path, base: str, head: str) -> list:
    """Return (old mode, new mode, old sha, new sha, path) for each path that differs. Raises FixTooLarge past the files
    K32 reads, and Unreadable when git failed."""
    result = read_store(store, "diff-tree", "-r", "-z", "--raw", "--no-renames", "--no-abbrev", "--no-ext-diff",
                        "--ignore-submodules=none", base, head)
    if result.returncode != 0:
        raise failed(result, "diff-tree")
    over_limit(result.stdout, 2 * MATCH_LIMITS.files + 1)
    tokens, changes, index = result.stdout.split(b"\0"), [], 0
    while index + 1 < len(tokens) and tokens[index].startswith(b":"):
        old_mode, new_mode, old_sha, new_sha, _status = tokens[index][1:].decode().split(" ")
        changes.append((old_mode, new_mode, old_sha, new_sha, tokens[index + 1]))
        index += 2
    return changes


def load_fix(store: Path, base: str, head: str) -> Fix:
    """Read what a fix changes from the store, within R3-20's limits: the sizes of its blobs come before any content.
    Raises FixGone when the store or a commit is gone, FixTooLarge, which is one, when its files pass a limit, and
    Unreadable when git failed."""
    if not (store / "HEAD").is_file() or rev(store, base) is None or rev(store, head) is None:
        raise FixGone(head)
    try:
        return read_fix(store, base, head)
    except OverLimit as problem:
        raise FixTooLarge(str(problem)) from None


def read_fix(store: Path, base: str, head: str) -> Fix:
    # Git's diff of two trees keeps every difference in memory before it prints one, so the trees are counted first, by
    # a listing that streams and is cut off at its output limit (R3-20).
    list_tree(store, base)
    list_tree(store, head)
    raw = raw_changes(store, base, head)
    absent = "0" * len(raw[0][2]) if raw else ""
    odd, wanted = [], []
    for old_mode, new_mode, old_sha, new_sha, path in raw:
        if (old_mode not in (*REGULAR_MODES, "000000") or new_mode not in (*REGULAR_MODES, "000000")):
            odd.append(path)
            continue
        wanted += [sha for sha in (old_sha, new_sha) if sha != absent]
    blobs = read_blobs(store, wanted)
    changes = []
    for old_mode, new_mode, old_sha, new_sha, path in raw:
        if path in odd:
            continue
        start = None if old_mode == "000000" else File(old_mode == "100755", blobs[old_sha])
        target = None if new_mode == "000000" else File(new_mode == "100755", blobs[new_sha])
        changes.append(Change(path, start, target))
    return Fix(base, head, changes, odd)


class TreeEntry(NamedTuple):
    mode: str
    kind: str
    sha: str
    size: int
    path: bytes


def list_tree(store: Path, commit: str) -> list:
    """Return the TreeEntry of every path in a commit's tree, sizes included, none of them read. Raises FixTooLarge
    past the files K32 reads, and Unreadable when git failed."""
    try:
        result = read_store(store, "ls-tree", "-r", "-l", "-z", "--full-tree", commit)
    except OverLimit as problem:
        raise FixTooLarge(str(problem)) from None
    if result.returncode != 0:
        raise failed(result, "ls-tree")
    over_limit(result.stdout, MATCH_LIMITS.files)
    entries = []
    for line in result.stdout.split(b"\0"):
        if line:
            head, _, path = line.partition(b"\t")
            mode, kind, sha, size = head.decode().split()
            entries.append(TreeEntry(mode, kind, sha, int(size) if size.isdigit() else 0, path))
    return entries


def base_files(store: Path, base: str) -> dict:
    """Return {path: File} for the base's tree, which `apply` compares the folder with. Raises FixTooLarge, FixGone and
    Unreadable as `load_fix` does."""
    entries = [entry for entry in list_tree(store, base) if entry.kind == "blob" and entry.mode in REGULAR_MODES]
    if sum(entry.size for entry in entries) > BLOB_LIMIT:
        raise FixTooLarge(base)
    try:
        blobs = read_blobs(store, [entry.sha for entry in entries])
    except OverLimit as problem:
        raise FixTooLarge(str(problem)) from None
    return {entry.path: File(entry.mode == "100755", blobs[entry.sha]) for entry in entries}


# The safe-path test (K33)


def unsafe_reason(repo: config.Repo, fix_base: str, head: str) -> str | None:
    """Return why apply wouldn't write the paths a fix changes, or None when it would (K33). Raises FixGone, for a fix
    that can't be read because its commits are gone, and Unreadable: a read that failed says nothing, so no caller may
    take it for a fix that is safe."""
    store = repo.home
    try:
        fix = load_fix(store, fix_base, head)
        before = {entry.path for entry in list_tree(store, fix_base)}
    except FixTooLarge:
        return TOO_BIG
    if fix.odd:
        return f"it changes a link or submodule: {text_of(fix.odd[0])}"
    for change in fix.changes:
        path = change.path
        parts = path.split(b"/")
        if not is_writable_path(path) or parts[-1].lower() == b".gitignore":
            return f"it changes {text_of(path)}"
        for length in range(1, len(parts)):
            if b"/".join(parts[:length]) in before:
                return f"it puts a folder where {text_of(b'/'.join(parts[:length]))} is a file"
        if any(name.startswith(path + b"/") for name in before):
            return f"it puts a file where {text_of(path)} is a folder"
        if change.target is not None:
            found = change.target
            if is_secret_name(parts[-1]) or len(found.content) > FILE_LIMIT or holds_credential(found.content):
                return f"it writes {text_of(path)}, which the loop leaves out"
    try:
        reason = tree_reason(store, head)
    except FixTooLarge:
        return TOO_BIG
    if reason:
        return reason
    if has_git(repo.path):
        return ignored_reason(repo.path, [change.path for change in fix.changes if change.target is not None])
    return None


def tree_reason(store: Path, head: str) -> str | None:
    """Check the target's tree with K10's limits for the whole tree and git's own path rules. Raises FixTooLarge and
    Unreadable as `load_fix` does."""
    entries = list_tree(store, head)
    names, size = set(), 0
    for entry in entries:
        if entry.mode not in REGULAR_MODES:
            return f"its tree holds a link or submodule: {text_of(entry.path)}"
        size += entry.size
        if entry.path in names:
            return f"it has two names for {text_of(entry.path)}"
        names.add(entry.path)
    if len(entries) > READ_LIMITS.files or size > READ_LIMITS.size:
        return TOO_BIG
    with tempfile.TemporaryDirectory(prefix="tree-check-") as scratch:
        result = read_store(store, "-c", "core.protectHFS=true", "-c", "core.protectNTFS=true", "read-tree", head,
                            env={"GIT_INDEX_FILE": os.path.join(scratch, "index"), "LC_ALL": "C"})
    if result.returncode == 0:
        return None
    if b"invalid path" in result.stderr:
        return "git refuses one of its paths"
    raise failed(result, "read-tree")


def ignored_reason(folder: Path, paths: list) -> str | None:
    """Return why git's ignore rules in the folder cover a path, or None (K33). Raises Unreadable when git can't say. It
    runs as every read of a folder that may be anyone's does (R3-19): no transport and no lazy fetch."""
    if not paths:
        return None
    try:
        check_ignore_files(folder)
        result = common.checkout_git(folder, "check-ignore", "-z", "--stdin", text=False,
                                     stdin=b"".join(path + b"\0" for path in paths))
    except common.CheckoutUnreadable as error:
        raise Unreadable(str(error)) from error
    if result.returncode == 1:
        return None  # `check-ignore` exits 1 when none of the paths is ignored.
    if result.returncode != 0:
        raise Unreadable("git check-ignore failed there")
    named = [entry for entry in result.stdout.split(b"\0") if entry]
    return f"git ignores {text_of(named[0])}" if named else None


# Where a folder stands against a fix (K32, K16)


NEITHER = object()


def stand(directory: int, name: bytes, path: bytes, listed: set | None = None):
    """Return what stands at `name` in an open directory, as `current` says."""
    try:
        status = os.stat(name, dir_fd=directory, follow_symlinks=False)
    except OSError as error:
        if error.errno == errno.ENOENT:
            return None
        if isinstance(error, PermissionError):
            raise unreadable(path, error) from error  # What stands there is unknown, not something else.
        return NEITHER
    if not stat.S_ISREG(status.st_mode) or is_skipped_name(name):
        return NEITHER
    try:
        if os.fsdecode(name) not in os.listdir(directory):
            return NEITHER
    except OSError as error:
        raise unreadable(path, error) from error
    if listed is not None and path not in listed:
        return NEITHER
    found = read_file(directory, name, path)
    return NEITHER if found is None or found == LEFT_OUT else found


def open_parent(top: int, parts: list, make: bool = False) -> int | None:
    """Return an open directory at the path `parts` below `top`, made as needed when `make` says, or None when a part
    is missing. Raises Blocked when a part is a link or isn't a folder, and Unreadable when one can't be opened. The
    caller closes it."""
    current_fd = os.dup(top)
    for number, part in enumerate(parts):
        making = False
        try:
            try:
                following = os.open(part, DIRECTORY_FLAGS, dir_fd=current_fd)
            except FileNotFoundError:
                if not make:
                    os.close(current_fd)
                    return None
                making = True
                os.mkdir(part, 0o777, dir_fd=current_fd)
                making = False
                following = os.open(part, DIRECTORY_FLAGS, dir_fd=current_fd)
        except OSError as error:
            os.close(current_fd)
            if error.errno in (errno.ELOOP, errno.ENOTDIR, errno.ENOENT, errno.EEXIST):
                raise Blocked(b"/".join(parts)) from None
            if isinstance(error, PermissionError) and not making:
                raise unreadable(b"/".join(parts[:number + 1]), error) from error
            raise
        os.close(current_fd)
        current_fd = following
    return current_fd


class Blocked(Exception):
    """A path can't be written: a link or a file is above it, or something else stands where its folder would be."""

    def __init__(self, path: bytes):
        super().__init__(text_of(path))
        self.path = path


def current(top: int, path: bytes, listed: set | None = None):
    """Return what stands at a path: a File, None when nothing does, or NEITHER when anything stands there that K10
    doesn't return under exactly that name, or anything above is a link or isn't a folder. A path with a part K10
    skips is never matched."""
    if not is_writable_path(path):
        return NEITHER
    parts = path.split(b"/")
    try:
        directory = open_parent(top, parts[:-1])
    except Blocked:
        return NEITHER
    if directory is None:
        return None
    try:
        return stand(directory, parts[-1], path, listed)
    finally:
        os.close(directory)


class Standing(NamedTuple):
    """Where a folder stands against a fix: `problems` names the paths that stop a write, `at_start` and `at_target`
    the changed paths that hold each version."""

    problems: list
    at_start: list
    at_target: list


def stands(top: int, fix: Fix, before: dict | None, listed: set | None, taken: Taken | None) -> Standing:
    """Compare a folder with a fix: each changed path must hold its start or target, and when `taken` and `before` are
    given every other path must be as in the base."""
    problems, at_start, at_target = [], [], []
    changed = {change.path for change in fix.changes}
    for change in fix.changes:
        found = current(top, change.path, listed)
        if found is NEITHER:
            problems.append(change.path)
        elif found == change.target:
            at_target.append(change.path)
            if change.start == change.target:
                at_start.append(change.path)
        elif found == change.start:
            at_start.append(change.path)
        else:
            problems.append(change.path)
    problems += temporary_problems(top, fix)
    if taken is not None and before is not None:
        for path, entry in taken.files.items():
            if path not in changed and before.get(path) != entry:
                problems.append(path)
        problems += [path for path in before if path not in changed and path not in taken.files]
    return Standing(problems, at_start, at_target)


def temporary_problems(top: int, fix: Fix) -> list:
    """Return the temporary names beside a changed path that hold anything but a regular file, which stop a write (K32)."""
    found = []
    for directory_path in dict.fromkeys(change.path.rpartition(b"/")[0] for change in fix.changes):
        try:
            directory = open_parent(top, [part for part in directory_path.split(b"/") if part])
        except Blocked:
            continue
        if directory is None:
            continue
        try:
            status = os.stat(TEMPORARY, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            continue
        except OSError as error:
            raise unreadable(directory_path, error) from error
        finally:
            os.close(directory)
        if not stat.S_ISREG(status.st_mode):
            found.append((directory_path + b"/" if directory_path else b"") + TEMPORARY.encode())
    return found


def written_by_hand(repo: config.Repo, fix: Fix) -> bool:
    """Tell whether every path a fix changes holds the fix's version, as K16 reads them: a deleted path is absent, a
    link is nothing, and K10's limits for the folder don't apply."""
    if not fix.changes or fix.odd:
        return False
    try:
        top = open_top(repo.path)
    except Unreadable:
        return False
    try:
        listed = set(listed_paths(repo.path)) if has_git(repo.path) else None
        return all(current(top, change.path, listed) == change.target for change in fix.changes)
    except Unreadable:
        return False
    finally:
        os.close(top)
