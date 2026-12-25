"""The refs the loop keeps in the user's repos: quarantine refs for prepared fixes, staging refs for a run's import.

A prepared fix lives at refs/improvement-loop/quarantine/<repo directory name>/<suffix>, which nothing checks out. A
review run first fetches the branches its note names into
refs/improvement-loop/incoming/<run id>/<repo key>/<suffix>, which nothing else reads, and moves the accepted ones to
quarantine refs in one `git update-ref --stdin` transaction.
A failed git read is None here, never "nothing found": a caller that reads None must leave what it knows alone.
"""

from datetime import datetime, timezone
from pathlib import Path
import subprocess
import tempfile
import time
from typing import NamedTuple

from loop import common
from loop.config import Repo

STAGING = "refs/improvement-loop/incoming"
# The import's git commands read no configuration file, and a lazy fetch is off, whatever the user's environment says
# (R3-11).
IMPORT_ENVIRONMENT = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_NO_LAZY_FETCH": "1"}
IMPORT_TIMEOUT_VARIABLE = "IMPROVEMENT_LOOP_IMPORT_TIMEOUT"
DEFAULT_IMPORT_SECONDS = 300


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


def commits_over(repo_path: Path, base: str, sha: str) -> bool | None:
    result = checkout_read(repo_path, "rev-list", "--count", f"{base}..{sha}")
    count = result.stdout.strip() if result else ""
    return int(count) > 0 if result and result.returncode == 0 and count.isdigit() else None


def read_repo(repo: Repo) -> dict[str, QuarantinedRef] | None:
    """Return {branch: its quarantine ref} for a configured repo, or None when its checkout, its default branch, its ref
    listing or any commit count can't be read. A ref whose name isn't text is left out: the loop never makes one."""
    base = checkout_base(repo.path) if common.is_directory(repo.path) else None
    if base is None:
        return None
    present = listing(repo.path, f"{common.QUARANTINE}/{repo.path.name}/")
    if present is None:
        return None
    present = {suffix: sha for suffix, sha in present.items() if is_plain_text(suffix)}
    counted = {suffix: commits_over(repo.path, base, sha) for suffix, sha in present.items()}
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
    byte."""
    if not commands:
        return True
    result = subprocess.run(
        ["git", "-C", str(repo_path), *common.HARDENING, "update-ref", "--stdin"],
        input="".join(f"{line}\n" for line in commands).encode("utf-8", errors="surrogateescape"),
        capture_output=True, check=False, env=common.git_environment(),
    )
    return result.returncode == 0


# Staging


def import_seconds() -> int:
    """Return how long importing from an agent's clone may take, all its steps together:
    IMPROVEMENT_LOOP_IMPORT_TIMEOUT when it is a positive integer, else five minutes. Only the import reads it."""
    return common.seconds_from_environment(IMPORT_TIMEOUT_VARIABLE, DEFAULT_IMPORT_SECONDS)


def import_step(directory: Path, deadline: float, common_dir: Path, *arguments: str) -> subprocess.CompletedProcess:
    """Run one git command of the import in its bare repository, in the time left before `deadline`. Its objects go
    into the checkout's store, and it has the checkout's shallow boundary. Raises subprocess.TimeoutExpired when no time
    is left or the command runs out of it."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(arguments, 0)
    return common.git_within(
        directory, *arguments, seconds=remaining, drop=common.LOCATING_VARIABLES,
        env={**IMPORT_ENVIRONMENT, "GIT_OBJECT_DIRECTORY": str(common_dir / "objects"),
             "GIT_SHALLOW_FILE": str(common_dir / "shallow")})


def import_steps(base: str, clone: Path, suffix: str) -> list[tuple[str, ...]]:
    """Return the arguments of the import's first three git commands: make the bare repository, tell it what the
    checkout has, and fetch the branch."""
    fetch = ("-c", "fetch.fsckObjects=false", "-c", "transfer.fsckObjects=false",
             "-c", "core.alternateRefsCommand=true", "-c", "fetch.unpackLimit=1", "fetch", "--quiet", "--no-tags",
             "--no-recurse-submodules", "--no-auto-maintenance", str(clone),
             f"+refs/heads/{common.LOOP_BRANCH_PREFIX}{suffix}:refs/import")
    return [("init", "--quiet", "--bare", "--template=", "."), ("update-ref", "refs/base", base), fetch]


def run_import(directory: Path, deadline: float, common_dir: Path,
               steps: list[tuple[str, ...]]) -> tuple[str | None, str]:
    """Run the import's steps in its bare repository, then read refs/import. Return (the fetched sha, "") or (None,
    a fixed text naming the step that failed: git's own text is never kept). Raises subprocess.TimeoutExpired when the
    time runs out."""
    for arguments in steps:
        result = import_step(directory, deadline, common_dir, *arguments)
        if result.returncode != 0:
            return None, f"git {common.subcommand_of(arguments)} failed (exit {result.returncode})"
    result = import_step(directory, deadline, common_dir, "rev-parse", "--verify", "--quiet", "refs/import")
    fetched = result.stdout.strip()
    if result.returncode != 0 or not fetched:
        return None, "the fetch left no branch"
    return fetched, ""


def stage(repo_path: Path, clone: Path, run_id: str, key: str, suffix: str, staged: dict[str, str]) -> str | None:
    """Fetch one auto-improve/<suffix> branch of a run clone into the run's staging namespace. Return a message
    when it failed, else None, and then record the staged commit in `staged` under the suffix, so the caller needs no
    second read of the checkout. A step after the first read fails with a fixed text, never git's: the agent controls
    what git would say about its clone. The caller passes only names it checked. The clone is only a source: the
    import reads it and runs no hook there.

    The import runs in a bare repository made under <state>/runs/, with empty global and system configuration files
    and git's own defaults, so no setting of the checkout or the user applies (R3-11). Its objects go straight into
    the checkout's store, and it knows the checkout's default branch, so only the fix's objects come. A fix naming an
    object neither side has isn't imported. Only the staging ref is written in the checkout, and the directory is
    removed however this ends.

    The fetch doesn't check the objects it receives: in a partial clone that check fails and the fix is lost (R1-72).
    It says so itself, so no `fetch.fsckObjects` or `transfer.fsckObjects` can turn the check on (R1-77). It fetches no
    submodule and no bundle (R3-16), runs no automatic maintenance and no `core.alternateRefsCommand`. The agent
    controls the clone's files, and a FIFO in place of one would make git wait for ever, so each step runs in a process
    group of its own, all within one time limit, and nothing a step started survives it (R1-60). Raises ImportTimedOut
    when the limit passes.
    """
    seconds = import_seconds()
    deadline = time.monotonic() + seconds
    try:
        base_name = common.base_ref(repo_path)
        if base_name is None:
            return f"git rev-parse failed: {common.NO_DEFAULT_BRANCH}"
        read = common.checkout_git(repo_path, "rev-parse", "--path-format=absolute", "--git-common-dir", base_name)
    except common.CheckoutUnreadable as error:
        return f"git rev-parse failed: {error}"
    common_dir, _, base = read.stdout.strip().partition("\n")
    if read.returncode != 0 or not base:
        return f"git rev-parse failed: {common.failure_text(read.stderr) or 'the default branch is gone'}"

    directory = Path(tempfile.mkdtemp(prefix="import-", dir=common.state_dir() / "runs"))
    try:
        fetched, problem = run_import(directory, deadline, Path(common_dir),
                                      import_steps(base, clone, suffix))
    except subprocess.TimeoutExpired as error:
        raise ImportTimedOut(f"reading {clone} took more than {seconds} seconds") from error
    finally:
        common.remove_tree(directory)
    if fetched is None:
        return problem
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
