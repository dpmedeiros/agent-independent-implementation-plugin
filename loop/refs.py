"""The refs the loop keeps in the user's repos: quarantine refs for prepared fixes, staging refs for a run's import.

A prepared fix lives at refs/improvement-loop/quarantine/<repo directory name>/<suffix>, which nothing checks out. A
review run first fetches the agent's branches into refs/improvement-loop/incoming/<run id>/<repo key>/<suffix>, which
nothing else reads, and moves the accepted ones to quarantine refs in one `git update-ref --stdin` transaction.
A failed git read is None here, never "nothing found": a caller that reads None must leave what it knows alone.
"""

from datetime import datetime, timezone
from pathlib import Path
import subprocess
from typing import NamedTuple

from loop import common
from loop.config import Repo

STAGING = "refs/improvement-loop/incoming"


class QuarantinedRef(NamedTuple):
    """A quarantine ref: the commit it holds, and whether it is ahead of the base ref."""

    sha: str
    ahead: bool


def quarantine_ref(repo: Repo, branch: str) -> str:
    return common.quarantine_ref(repo.path, branch)


def listing(repo_path: Path, prefix: str) -> dict[str, str] | None:
    """Return {ref name without the prefix: sha} for the refs under a prefix ending in "/", or None when git failed."""
    result = common.git(repo_path, "for-each-ref", "--format=%(objectname) %(refname)", prefix)
    if result.returncode != 0:
        return None
    entries = (line.split(" ", 1) for line in result.stdout.splitlines() if line.strip())
    return {name.removeprefix(prefix): sha for sha, name in entries}


def commits_ahead(repo_path: Path, sha: str) -> bool | None:
    """Tell whether a commit is ahead of the base ref, or None when git couldn't count: a failed count is a failed
    read, never "not ahead"."""
    result = common.git(repo_path, "rev-list", "--count", f"{common.BASE_REF}..{sha}")
    count = result.stdout.strip()
    return int(count) > 0 if result.returncode == 0 and count.isdigit() else None


def read_repo(repo: Repo) -> dict[str, QuarantinedRef] | None:
    """Return {branch: its quarantine ref} for a configured repo, or None when its checkout, its base ref, its ref
    listing or any commit count can't be read."""
    if not repo.path.is_dir() or ref_sha(repo.path, common.BASE_REF) is None:
        return None
    present = listing(repo.path, f"{common.QUARANTINE}/{repo.path.name}/")
    if present is None:
        return None
    counted = {suffix: commits_ahead(repo.path, sha) for suffix, sha in present.items()}
    if None in counted.values():
        return None
    return {common.LOOP_BRANCH_PREFIX + suffix: QuarantinedRef(present[suffix], counted[suffix]) for suffix in present}


def present_branches(repo: Repo) -> set[str] | None:
    """Return the branches that have a quarantine ref, or None when git failed."""
    present = listing(repo.path, f"{common.QUARANTINE}/{repo.path.name}/")
    return None if present is None else {common.LOOP_BRANCH_PREFIX + suffix for suffix in present}


def ref_sha(repo_path: Path, ref: str) -> str | None:
    return common.git_output(repo_path, "rev-parse", "--verify", "--quiet", ref)


def commit_subject(repo_path: Path, sha: str) -> str | None:
    result = common.git(repo_path, *common.inspection_arguments("log", "-1", "--format=%s", sha))
    return result.stdout.strip() or None if result.returncode == 0 else None


def commit_date(repo_path: Path, sha: str) -> str | None:
    """Return the UTC date of a commit's committer time, as YYYY-MM-DD."""
    result = common.git(repo_path, *common.inspection_arguments("log", "-1", "--format=%cI", sha))
    try:
        stamp = datetime.fromisoformat(result.stdout.strip())
    except ValueError:
        return None
    return stamp.astimezone(timezone.utc).date().isoformat()


def update_refs(repo_path: Path, commands: list[str]) -> bool:
    """Apply `create`, `update` and `delete` commands in one `git update-ref --stdin` transaction. Return whether it
    succeeded; a transaction that fails leaves every ref as it was."""
    if not commands:
        return True
    result = subprocess.run(
        ["git", "-C", str(repo_path), *common.HARDENING, "update-ref", "--stdin"],
        input="".join(f"{line}\n" for line in commands), capture_output=True, text=True, errors="replace", check=False,
    )
    return result.returncode == 0


def delete_ref(repo_path: Path, ref: str) -> bool:
    return update_refs(repo_path, [f"delete {ref}"])


# Staging


def stage(repo_path: Path, clone: Path, run_id: str, key: str) -> str | None:
    """Fetch a run clone's auto-improve/* branches into the run's staging namespace. Return git's message when it
    failed, else None. The clone is only a source: upload-pack runs there, and it runs no hooks."""
    refspec = f"+refs/heads/{common.LOOP_BRANCH_PREFIX}*:{STAGING}/{run_id}/{key}/*"
    result = common.git(repo_path, "fetch", "--quiet", "--no-tags", str(clone), refspec)
    return None if result.returncode == 0 else result.stderr.strip() or "git fetch failed"


def staged(repo_path: Path, run_id: str, key: str) -> dict[str, str]:
    """Return {suffix: sha} for what a run staged for a repo; a failed read stages nothing."""
    return listing(repo_path, f"{STAGING}/{run_id}/{key}/") or {}


def delete_staging(repo_path: Path, run_id: str | None = None) -> None:
    """Delete one run's staging namespace, or every run's when no id is given: a crash leaves them behind."""
    prefix = f"{STAGING}/{run_id}/" if run_id else f"{STAGING}/"
    found = listing(repo_path, prefix) or {}
    update_refs(repo_path, [f"delete {prefix}{name}" for name in found])
