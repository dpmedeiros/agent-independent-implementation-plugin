"""The refs the loop keeps in the user's repos: quarantine refs for prepared fixes, staging refs for a run's import.

A prepared fix lives at refs/improvement-loop/quarantine/<repo directory name>/<suffix>, which nothing checks out. A
review run first fetches the branches its note names into
refs/improvement-loop/incoming/<run id>/<repo key>/<suffix>, which nothing else reads, and moves the accepted ones to
quarantine refs in one `git update-ref --stdin` transaction.
A failed git read is None here, never "nothing found": a caller that reads None must leave what it knows alone.
"""

from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import tempfile
import time
from typing import NamedTuple

from loop import common, folders
from loop.config import Repo

STAGING = "refs/improvement-loop/incoming"
# The import's git commands read no configuration file, and a git that knows GIT_NO_LAZY_FETCH starts no lazy fetch,
# whatever the user's environment says (R3-11). The repositories it works in are the loop's own, with no promisor remote.
IMPORT_ENVIRONMENT = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_NO_LAZY_FETCH": "1"}
IMPORT_TIMEOUT_VARIABLE = "IMPROVEMENT_LOOP_IMPORT_TIMEOUT"
DEFAULT_IMPORT_SECONDS = 300
UNREADABLE_BRANCH = "the branch can't be read"
PACK_FAILED = "git pack-objects failed"
# What the import reads of a clone: a ref file, `packed-refs`, and the most of a pack that it indexes, in bytes.
REF_FILE_LIMIT = 4096
PACKED_REFS_LIMIT = 1024 * 1024
PACK_LIMIT = 64 * 1024 * 1024
COMMIT_ID = re.compile(rb"[0-9a-f]{40}")
LOOSE_REF = re.compile(rb"([0-9a-f]{40})\n?")


class ImportRefused(Exception):
    """The import stopped at a step. The text says which, and is fixed: git's own is never kept."""


class ImportTimedOut(Exception):
    """Reading an agent's clone didn't finish in time. Everything the fetch started is dead."""


class QuarantinedRef(NamedTuple):
    """A quarantine ref: the commit it holds, and whether it is ahead of the base ref."""

    sha: str
    ahead: bool


def checkout_read(repo_path: Path, *arguments: str, text: bool = True) -> subprocess.CompletedProcess | None:
    """Run a read in a configured checkout within R3-19's limits. A read that ran out of time or printed too much is a
    failed read: None, as the module says above."""
    try:
        return common.checkout_git(repo_path, *arguments, text=text)
    except common.CheckoutUnreadable:
        return None


def is_own_checkout(repo_path: Path) -> bool:
    """Tell whether git reads the folder as a checkout with its own `.git`, and not as part of a folder above it, which
    a damaged `.git` leaves git to find."""
    if not common.is_checkout(repo_path):
        return False
    result = checkout_read(repo_path, "rev-parse", "--show-toplevel")
    return (result is not None and result.returncode == 0
            and Path(result.stdout.strip()).resolve() == repo_path.resolve())


def is_readable(repo: Repo) -> bool:
    """Tell whether a configured repo's refs can be read: its checkout is its own, or its folder's store is a repository
    (K11)."""
    if repo.folder:
        return common.is_directory(repo.home) and (repo.home / "HEAD").is_file()
    return is_own_checkout(repo.path)


def listing(repo_path: Path, prefix: str) -> dict[str, str] | None:
    """Return {ref name without the prefix: sha} for the refs under a prefix ending in "/", or None when git failed.

    Git ends each name with a newline and allows other line separators, such as U+2028, inside one, so the output is
    split on newlines only (R1-35). A byte of a name that isn't UTF-8 comes back as a lone surrogate, so deleting the ref
    by this name reaches the ref (R1-45); `is_plain_text` tells such a name apart.
    """
    result = checkout_read(repo_path, "for-each-ref", "--format=%(objectname) %(refname)", prefix, text=False)
    if result is None or result.returncode != 0:
        return None
    text = result.stdout.decode("utf-8", errors="surrogateescape")
    entries = (line.split(" ", 1) for line in text.split("\n") if line)
    return {name.removeprefix(prefix): sha for sha, name in entries}


def is_plain_text(name: str) -> bool:
    """Tell whether a ref name read by `listing` holds only characters that can be stored and printed."""
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def checkout_base(repo_path: Path) -> str | None:
    """Return the ref of a configured checkout's default branch, or None when it can't be told or read."""
    try:
        return common.base_ref(repo_path)
    except common.CheckoutUnreadable:
        return None


def commits_ahead(repo_path: Path, sha: str) -> bool | None:
    """Tell whether a commit is ahead of the default branch, or None when git couldn't count or there is no default
    branch: a failed count is a failed read, never "not ahead"."""
    base = checkout_base(repo_path)
    return None if base is None else commits_over(repo_path, base, sha)


def commits_over(repo_path: Path, base: str | None, sha: str) -> bool | None:
    if base is None:
        return None
    result = checkout_read(repo_path, "rev-list", "--count", f"{base}..{sha}")
    count = result.stdout.strip() if result else ""
    return int(count) > 0 if result and result.returncode == 0 and count.isdigit() else None


def fix_base(store: Path, base: str, sha: str) -> str | None:
    """Return a folder's fix's base: the one commit without a parent in its history, never a merge base (K11). A fix
    with no such commit counts against the latest snapshot. None when git couldn't tell: a failed read is no fix without
    a root."""
    try:
        return folders.root_commit(store, sha) or base
    except folders.Unreadable:
        return None


def read_repo(repo: Repo) -> dict[str, QuarantinedRef] | None:
    """Return {branch: its quarantine ref} for a configured repo, or None when its checkout, its default branch, its ref
    listing or any commit count can't be read. A ref whose name isn't text is left out: the loop never makes one."""
    base = checkout_base(repo.home) if common.is_directory(repo.home) else None
    if base is None:
        return None
    present = listing(repo.home, common.quarantine_prefix(repo.path))
    if present is None:
        return None
    present = {suffix: sha for suffix, sha in present.items() if is_plain_text(suffix)}
    counted = {suffix: commits_over(repo.home, fix_base(repo.home, base, sha) if repo.folder else base, sha)
               for suffix, sha in present.items()}
    if None in counted.values():
        return None
    return {common.LOOP_BRANCH_PREFIX + suffix: QuarantinedRef(present[suffix], counted[suffix]) for suffix in present}


def commit_subject(repo_path: Path, sha: str) -> str | None:
    result = checkout_read(repo_path, *common.inspection_options("log", "-1", "--format=%s", sha))
    return result.stdout.strip() or None if result and result.returncode == 0 else None


def commit_date(repo_path: Path, sha: str) -> str | None:
    """Return the UTC date of a commit's committer time, as YYYY-MM-DD, or None when it has none Python can hold (a
    year 9999 date in a late time zone has no UTC form)."""
    result = checkout_read(repo_path, *common.inspection_options("log", "-1", "--format=%cI", sha))
    try:
        stamp = datetime.fromisoformat(result.stdout.strip() if result else "")
        return stamp.astimezone(timezone.utc).date().isoformat()
    except (ValueError, OverflowError):
        return None


def update_refs(repo_path: Path, commands: list[str]) -> bool:
    """Apply `create`, `update` and `delete` commands in one `git update-ref --stdin` transaction. Return whether it
    succeeded; a transaction that fails leaves every ref as it was. A name read by `listing` is written back byte for
    byte. A `delete` removes the ref itself and never what a symbolic ref points to. The command has the bounded
    environment (no transport, no lazy fetch: deleting a ref rewrites `packed-refs`, which peels the refs it keeps, and
    a partial clone would fetch the object it lacks) and no time limit, so a killed process can't leave a `.lock`."""
    if not commands:
        return True
    commands = [line for command in commands for line in (["option no-deref", command] if command.startswith("delete ")
                                                          else [command])]
    result = subprocess.run(
        [*common.git_prefix(repo_path), *common.HARDENING, "update-ref", "--stdin"],
        input="".join(f"{line}\n" for line in commands).encode("utf-8", errors="surrogateescape"),
        capture_output=True, check=False,
        env=common.git_environment(common.BOUNDED_ENVIRONMENT, drop=common.LOCATING_VARIABLES),
    )
    return result.returncode == 0


# Staging


def import_seconds() -> int:
    """Return how long importing from an agent's clone may take, all its steps together:
    IMPROVEMENT_LOOP_IMPORT_TIMEOUT when it is a positive integer, else five minutes. Only the import reads it."""
    return common.seconds_from_environment(IMPORT_TIMEOUT_VARIABLE, DEFAULT_IMPORT_SECONDS)


def time_left(deadline: float, arguments: tuple) -> float:
    """Return the seconds before `deadline`. Raises subprocess.TimeoutExpired when none is left."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(arguments, 0)
    return remaining


def import_step(directory: Path, deadline: float, *arguments: str, env: dict | None = None
                ) -> subprocess.CompletedProcess:
    """Run one git command of the import in a repository of the loop's own, in the time left before `deadline`, in a
    process group of its own with the import's environment and a memory limit. Raises subprocess.TimeoutExpired when no
    time is left or the command runs out of it."""
    return common.git_within(
        directory, *arguments, seconds=time_left(deadline, arguments), drop=common.LOCATING_VARIABLES,
        memory=common.MEMORY_LIMIT, env={**IMPORT_ENVIRONMENT, **(env or {})})


def clone_commit(clone: Path, suffix: str) -> str | None:
    """Return the commit id the clone's branch auto-improve/<suffix> holds, or None. It is read as text from the ref's
    file under `.git/refs/heads/`, else from the line for that ref in `.git/packed-refs`. Both are regular files reached
    through no link, of at most REF_FILE_LIMIT and PACKED_REFS_LIMIT bytes; a ref file holds 40 lowercase hexadecimal
    digits and at most one newline. No git runs in the clone."""
    ref = f"refs/heads/{common.LOOP_BRANCH_PREFIX}{suffix}"
    try:
        loose = common.read_below(clone, f".git/{ref}", REF_FILE_LIMIT)
    except FileNotFoundError:
        return packed_commit(clone, ref)
    except OSError:
        return None
    found = LOOSE_REF.fullmatch(loose)
    return found.group(1).decode() if found else None


def packed_commit(clone: Path, ref: str) -> str | None:
    try:
        packed = common.read_below(clone, ".git/packed-refs", PACKED_REFS_LIMIT)
    except OSError:
        return None
    wanted = b" " + ref.encode("utf-8", errors="surrogateescape")
    ids = [line[:-len(wanted)] for line in packed.split(b"\n") if line.endswith(wanted)]
    found = COMMIT_ID.fullmatch(ids[0]) if len(ids) == 1 else None
    return found.group().decode() if found else None


def is_ref_name(ref: str, deadline: float) -> bool:
    """Tell whether git allows the name, asked outside any repository."""
    result = import_step(common.state_dir(), deadline, "check-ref-format", ref)
    return result.returncode == 0


def checkout_alternates(clone: Path) -> str:
    """Return the clone's object folder as an entry of GIT_ALTERNATE_OBJECT_DIRECTORIES, in double quotes, so that no
    character of its path, a colon included, splits the list."""
    path = f"{clone}/.git/objects"
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def pack_commit(repository: Path, deadline: float, clone: Path, commit: str, base: str) -> bool:
    """Make the pack of the commit over the base from the clone's objects, and store it in the loop's repository with
    `index-pack`, which completes it with the base's objects. Only `pack-objects` is told of the clone, and only of its
    object folder. Both commands' error output is read and dropped, within OUTPUT_LIMIT together and the deadline.
    Return whether both exited 0, and False when the error output passes its limit. Raises subprocess.TimeoutExpired;
    every process is dead by then."""
    prefix = [*common.git_prefix(repository), *common.HARDENING]
    own = common.git_environment(IMPORT_ENVIRONMENT, drop=common.LOCATING_VARIABLES)
    limit = common.limit_data_memory(common.MEMORY_LIMIT)
    started = []
    with tempfile.TemporaryFile() as revisions:
        revisions.write(f"{commit}\n^{base}\n".encode())
        revisions.seek(0)
        try:
            pack = subprocess.Popen(
                [*prefix, "pack-objects", "--revs", "--thin", "--stdout"], stdin=revisions, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env={**own, "GIT_ALTERNATE_OBJECT_DIRECTORIES": checkout_alternates(clone)},
                start_new_session=True, preexec_fn=limit)
            started.append(pack)
            index = subprocess.Popen(
                [*prefix, "index-pack", "--stdin", "--fix-thin", f"--max-input-size={PACK_LIMIT}"], stdin=pack.stdout,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=own, start_new_session=True, preexec_fn=limit)
            started.append(index)
            pack.stdout.close()
            pack.stdout = None
            common.drain_within([pack.stderr, index.stderr], time_left(deadline, ("pack-objects",)),
                                common.OUTPUT_LIMIT)
            for process in started:
                process.wait(timeout=time_left(deadline, ("index-pack",)))
        except common.OutputTooLarge:
            return False
        finally:
            for process in started:
                common.kill_process_group(process)
    return pack.returncode == 0 and index.returncode == 0


def run_import(directory: Path, deadline: float, clone: Path, commit: str, common_dir: Path, base: str) -> str:
    """Import the commit into the checkout's object store, in two repositories of the loop's own under `directory`.
    Return the imported commit. Raises ImportRefused at the step that fails, and subprocess.TimeoutExpired when the time
    runs out.

    In the first, the pack of the commit over the base is made from the clone's objects and stored; the checkout's
    objects are its alternates, and its `shallow` file is the checkout's, if that is a regular file. In the second,
    whose object folder is the checkout's, `git fetch` takes the commit from the first, which also refuses objects that
    don't match."""
    stored, fetching = directory / "stored", directory / "fetching"
    stored.mkdir()
    fetching.mkdir()
    init = ("init", "--quiet", "--bare", "--template=", ".")
    if import_step(stored, deadline, *init).returncode != 0:
        raise ImportRefused("git init failed")
    (stored / "objects" / "info" / "alternates").write_text(f"{common_dir}/objects\n", encoding="utf-8")
    shallow = common.read_regular_file(common_dir / "shallow")
    if shallow is not None:
        (stored / "shallow").write_bytes(shallow)
    if not pack_commit(stored, deadline, clone, commit, base):
        raise ImportRefused(PACK_FAILED)
    if import_step(stored, deadline, "update-ref", "refs/import", commit).returncode != 0:
        raise ImportRefused(PACK_FAILED)

    checkout = {"GIT_OBJECT_DIRECTORY": str(common_dir / "objects"), "GIT_SHALLOW_FILE": str(common_dir / "shallow")}
    fetch = ("-c", "fetch.fsckObjects=false", "-c", "transfer.fsckObjects=false",
             "-c", "core.alternateRefsCommand=true", "-c", "fetch.unpackLimit=1", "fetch", "--quiet", "--no-tags",
             "--no-recurse-submodules", "--no-auto-maintenance", str(stored), "+refs/import:refs/import")
    for arguments in (init, ("update-ref", "refs/base", base), fetch):
        result = import_step(fetching, deadline, *arguments, env=checkout)
        if result.returncode != 0:
            raise ImportRefused(f"git {common.subcommand_of(arguments)} failed (exit {result.returncode})")
    result = import_step(fetching, deadline, "rev-parse", "--verify", "--quiet", "refs/import", env=checkout)
    fetched = result.stdout.strip()
    if result.returncode != 0 or not fetched:
        raise ImportRefused("the fetch left no branch")
    return fetched


def read_checkout(repo_path: Path) -> tuple[Path, str]:
    """Return the checkout's common git directory and the commit of its default branch. Raises ImportRefused."""
    try:
        base_name = common.base_ref(repo_path)
        if base_name is None:
            raise ImportRefused(f"git rev-parse failed: {common.NO_DEFAULT_BRANCH}")
        read = common.checkout_git(repo_path, "rev-parse", "--path-format=absolute", "--git-common-dir", base_name)
    except common.CheckoutUnreadable as error:
        raise ImportRefused(f"git rev-parse failed: {error}") from error
    common_dir, _, base = read.stdout.strip().partition("\n")
    if read.returncode != 0 or not base:
        raise ImportRefused(f"git rev-parse failed: {common.failure_text(read.stderr) or 'the default branch is gone'}")
    return Path(common_dir), base


def stage(repo_path: Path, clone: Path, run_id: str, key: str, suffix: str, staged: dict[str, str]) -> str | None:
    """Import one auto-improve/<suffix> branch of a run clone into the checkout and its run's staging namespace. Return
    a message when it failed, else None, and then record the staged commit in `staged` under the suffix, so the caller
    needs no second read of the checkout. A step after the first read fails with a fixed text, never git's. The caller
    passes only names it checked.

    The import reads files and objects only. The branch's name passes `git check-ref-format`, and its commit id is read
    from the clone's files (`clone_commit`). One command packs the clone's objects, and the pack goes through
    `index-pack` into a repository of the loop's own, under <state>/runs/, with at most PACK_LIMIT bytes of input. Then
    a `git fetch` from that repository stores the objects in the checkout's object store and refuses any that don't
    match (R3-11). It knows the checkout's default branch, so only the fix's objects come. Only the staging ref is
    written in the checkout, and the directory is removed however this ends.

    Every git command runs with empty global and system configuration files and git's own defaults, in a process
    group of its own and within one time limit, and nothing a step started survives it (R1-60). Raises ImportTimedOut
    when the limit passes.
    """
    seconds = import_seconds()
    deadline = time.monotonic() + seconds
    try:
        commit = clone_commit(clone, suffix) if is_ref_name(f"refs/heads/{common.LOOP_BRANCH_PREFIX}{suffix}",
                                                              deadline) else None
        if commit is None:
            return UNREADABLE_BRANCH
        common_dir, base = read_checkout(repo_path)
        directory = Path(tempfile.mkdtemp(prefix="import-", dir=common.state_dir() / "runs"))
        try:
            fetched = run_import(directory, deadline, clone, commit, common_dir, base)
        finally:
            common.remove_tree(directory)
    except ImportRefused as refused:
        return str(refused)
    except subprocess.TimeoutExpired as error:
        raise ImportTimedOut(f"reading {clone} took more than {seconds} seconds") from error
    staging_ref = f"{STAGING}/{run_id}/{key}/{suffix}"
    if not update_refs(repo_path, [f"update {staging_ref} {fetched}"]):
        return "git update-ref failed"
    staged[suffix] = fetched
    return None


def delete_staging(repo_path: Path, run_id: str | None = None) -> None:
    """Delete one run's staging namespace, or every run's when no id is given: a crash leaves them behind."""
    prefix = f"{STAGING}/{run_id}/" if run_id else f"{STAGING}/"
    found = listing(repo_path, prefix) or {}
    update_refs(repo_path, [f"delete {prefix}{name}" for name in found])
