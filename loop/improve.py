"""The `improve` command: list the loop's items, show or dismiss one, review sessions, or ship the prepared fixes.

`improve`, `improve show`, `improve dismiss`, `improve clear`, `improve report`, `improve pause`, `improve resume` and
`improve repos` live in loop/commands.py, `improve review` in loop/runner.py, `improve fix` in loop/fix.py and
`improve timer` in loop/timer.py; this module holds `improve ship`, which pushes each ready fix to its origin and, on
GitHub with `gh` signed in, opens a draft pull request for it. It merges nothing. It is the only part of the loop that
pushes or calls a GitHub write API. It records each outcome on the item (loop/shiplog.py).

A fix run's agent commits on auto-improve/* branches in per-run clones, and the run imports the one its note names into
the user repo as a quarantine ref, refs/improvement-loop/quarantine/<repo>/<suffix>. A ready fix is a quarantine ref
ahead of the repo's default branch (common.base_ref) whose item is `waiting` or `blocked` and isn't unsettled
(loop/state.py). Ship makes, moves and deletes no local branch of the user's repos. It squashes the fix to one commit,
rebases that in a detached worktree under <state>/ship-tmp/<run>/, makes the commit to push with a fixed message, runs
the tests there inside the OS sandbox (sandbox-exec with loop/ship-tests.sb on macOS, bwrap on Linux) and pushes the
commit to auto-improve/<id>-<commit> on origin.

On the GitHub path, which needs a github.com origin and a `gh` login, the pull request is what ship keeps of the fix: an
unsettled item is settled from its state, which `gh` reports. An open one is left for the user, a merged one gets the
marketplace pin, cleanup and, at the end of the run, the upgrade of the installed plugin (loop/upgrade.py), and a closed one's quarantine ref is deleted. The pin is a commit on the marketplace's
origin/main, made from git objects without a working tree, so ship touches none of the marketplace checkout's files,
index or branches. On the push path, the push is the end, and the item is done as `pushed`. Nothing here reads or runs
git in a review's run directory.

Every git command runs with repo hooks, fsmonitor and bundle downloads disabled (common.HARDENING), and diffs and logs
use no external diff.
"""

import os
import sys

sys.dont_write_bytecode = True
# Before any other import: a relative PYTHONPATH entry would let a file in the working directory stand in for a module.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
from loop import pythonpath  # noqa: E402

del sys.path[0]
if __name__ == "__main__":
    pythonpath.keep_absolute_entries()

from pathlib import Path  # noqa: E402

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT))

from loop import cli  # noqa: E402

if __name__ == "__main__":
    # The checks that come first need only the standard library: a platform without fcntl must reach its refusal.
    EARLY_EXIT = cli.gate(sys.argv[1:])
    if EARLY_EXIT is not None:
        sys.exit(EARLY_EXIT)

from contextlib import contextmanager  # noqa: E402
import functools  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import secrets  # noqa: E402
import shlex  # noqa: E402
import shutil  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
from typing import Collection, Mapping, NamedTuple  # noqa: E402
from urllib.parse import unquote, urlsplit  # noqa: E402

from loop import (  # noqa: E402
    catalog, commands, common, config as loop_config, fix, listing, reconcile, refs, runner, shiplog,
    state as loop_state, suggestions, timer, upgrade,
)
from loop.checks import (  # noqa: E402
    DIRECTORY_MODE, PLUGIN, REGULAR_FILE_MODES, SKILL, Conflict, ShipFailure, TooLarge, base_of, budget, changed_files,
    inspect_step, problem_text, protected_reason, repo_kind, require_no_ci_changes, require_private_text_free,
    require_regular_manifests, run_inspection, run_step,
)
from loop.catalog import entry_repo  # noqa: E402
from loop.shiplog import Dismissed  # noqa: E402


MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json")
VERSION = re.compile(r"\d+(?:\.\d+)*")
VERSION_FIELD = re.compile(r'("version"\s*:\s*")[^"\\]*(")')
NO_TESTS_FOUND = 5
# The count unittest ends a run with: the last line that starts so, at most nine digits (N1).
RAN_TESTS = re.compile(r"^Ran (\d{1,9}) tests? in ", re.MULTILINE)
TEST_TIMEOUT_SECONDS = 1800
# What ship keeps of a test run's standard error, and shows of it when the run failed.
TEST_OUTPUT_KEPT = 64 * 1024
FAILURE_TEXT_SHOWN = 2000
# The first setting leaves the rebase to move only the checked-out branch; `-c` works on every git, which `--no-update-refs`
# (git 2.38) doesn't.
# The one commit that is signed is the one made to push, so a rebase signs nothing.
REBASE_OPTIONS = ("-c", "rebase.updateRefs=false", "-c", "commit.gpgSign=false")
SHIP_TOOLS = ("git",)
PR_FIELDS = "number,state,mergeCommit,url,headRefName,isCrossRepository"
GH_LOGIN_SECONDS = 30
NOT_SIGNED_IN = "gh isn't signed in; run gh auth login, then improve ship"
NO_GH = "gh isn't installed; install it and run gh auth login, then improve ship"
NO_MARKETPLACE = "no marketplace configured"
COMMIT_FAILED = "could not make the commit to push"
# The longest link of the host's reply that ship prints (H13).
LINK_LIMIT = 1000
# One argument holds 128 KiB on Linux, at up to four bytes a character, and GitHub takes 65,536 characters.
BODY_LIMIT = 32_000
FENCED_LIMIT = 65_000  # The message and its two fences, which keeps a body under GitHub's 65,536 characters.
EXIT_MISSING_TOOLS = 2
EXIT_USAGE = 2
SHIP_TEST_PROFILE = PLUGIN_ROOT / "loop" / "ship-tests.sb"
EXIT_LOCK_HELD = 3
# What a ship run directory is renamed to when files stay behind, inside <state>/ship-tmp/ (R1-75).
LEFT_BEHIND = "left-behind-"


class Outcome(NamedTuple):
    """How one branch ended: whether that was the intended result, the line reported for it, and the marketplace
    entries its settled merge is in."""

    intended: bool
    message: str
    delivered: tuple = ()
    ending: str = ""  # What ends the line, after what ship observed of its tests.


class ShipTests:
    """What ship's lines about the fix in hand say of its tests (N2): the count of the run this ship made. It starts at
    0 for each fix, so a line that stops the fix before its tests says that ship ran none; None means the count isn't
    known, as for a pull request an earlier ship opened. `run_tests` sets it."""

    count: int | None = 0

    @classmethod
    def begin(cls, count: int | None = 0) -> None:
        cls.count = count

    @classmethod
    def said(cls) -> str:
        """Return the end of a line about a fix: what ship observed of its tests."""
        if cls.count is None:
            return "; test count not known"
        return f"; ship ran {tests_phrase(cls.count)}"


def tests_phrase(count: int) -> str:
    return "no tests" if count == 0 else f"{count} test" if count == 1 else f"{count} tests"


class TestsFailed(ShipFailure):
    """A test run ended in failure or timed out: the line about it says nothing more of the tests (N2)."""


class PullRequest(NamedTuple):
    state: str
    merge_commit: str | None
    url: str | None
    head: str | None


# Manifests and versions


def check_manifests(repo: Path, base_ref: str = "origin/main") -> str | None:
    """Check the committed manifests at HEAD against the base version. Return an error message, or None."""
    head_versions = committed_versions(repo, "HEAD")
    if not head_versions:
        return "no plugin.json or .claude-plugin/plugin.json is committed at HEAD"
    if len(set(head_versions.values())) > 1:
        return f"manifest versions disagree: {head_versions}"

    base_version = base_manifest_version(repo, base_ref)
    if base_version is None:
        return f"no plugin.json or .claude-plugin/plugin.json in {base_ref}"
    head_version = next(iter(head_versions.values()))
    head_tuple, base_tuple = parse_version(head_version), parse_version(base_version)
    if head_tuple is None or base_tuple is None:
        return f"versions must be dot-separated integers: {head_version} over {base_version}"
    if head_tuple <= base_tuple:
        return f"version {head_version} is not greater than {base_version} in {base_ref}"
    return None


def committed_versions(repo: Path, ref: str) -> dict[str, str]:
    """Return {manifest path: version} for each manifest committed at ref."""
    return {path: version for path in MANIFESTS if (version := manifest_version(repo, ref, path))}


def manifest_version(repo: Path, ref: str, path: str) -> str | None:
    """Return the version string committed in a manifest at ref, or None when the file is absent."""
    text = common.git_output(repo, "cat-file", "-p", f"{ref}:{path}")
    if text is None:
        return None
    try:
        version = json.loads(text).get("version")
    except (AttributeError, *common.JSON_ERRORS):
        return "unreadable"
    return str(version) if version is not None else "missing"


def base_manifest_version(repo: Path, base_ref: str) -> str | None:
    for path in MANIFESTS:
        version = manifest_version(repo, base_ref, path)
        if version is not None:
            return version
    return None


def parse_version(text: str) -> tuple[int, ...] | None:
    return tuple(int(part) for part in text.split(".")) if VERSION.fullmatch(text) else None


def next_patch(version: str) -> str:
    """Return the version with its last dot-separated integer incremented, such as 0.2.26 to 0.2.27."""
    parts = parse_version(version)
    if parts is None:
        raise ValueError(f"version must be dot-separated integers: {version}")
    return ".".join(str(part) for part in (*parts[:-1], parts[-1] + 1))


def version_at(repo: Path, ref: str) -> str:
    """Return the version in plugin.json at ref, or in .claude-plugin/plugin.json when the root file is absent."""
    return next(iter(committed_versions(repo, ref).values()), "unknown version")


# Marketplace


def bump_marketplace(text: str, repo_url: str, sha: str, keep: Collection[str] = ()) -> tuple[str, list[str]]:
    """Set source.sha on every entry of a marketplace.json text whose source names the repo. Return the new text
    and the updated names.

    Entries whose current sha is in `keep` are left alone. The text is returned unchanged when no entry is updated.
    Key order is kept; nothing but source.sha changes.
    """
    target = common.normalize_repo_url(repo_url)
    document = json.loads(text)
    if target is None:
        return text, []

    updated = [entry for entry in matching_entries(document, target) if entry["source"].get("sha") not in keep]
    if not updated:
        return text, []
    for entry in updated:
        entry["source"]["sha"] = sha
    new_text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    return new_text, [entry.get("name") for entry in updated]


def matching_entries(document: object, target: str) -> list[dict]:
    """Return the marketplace entries whose source names target."""
    plugins = document.get("plugins", []) if isinstance(document, dict) else []
    return [entry for entry in plugins if entry_repo(entry) == target]


def split_by_ancestry(repo: Path, entries: list[dict], sha: str) -> tuple[list[dict], list[dict]]:
    """Split matching entries into those that move forward to sha and those whose sha already includes it.

    Raise ShipFailure for an entry whose sha is neither an ancestor nor a descendant of sha in the plugin repo, or is
    unknown there, so a stale merge commit never rolls an entry back. The caller fetches the repo first.
    """
    forward, included = [], []
    for entry in entries:
        current = entry["source"].get("sha")
        if isinstance(current, str) and is_ancestor(repo, current, sha):
            forward.append(entry)
        elif isinstance(current, str) and is_ancestor(repo, sha, current):
            included.append(entry)
        else:
            raise ShipFailure(f"refusing to move {entry.get('name')} backwards: {current} and {sha} are unrelated")
    return forward, included


def is_ancestor(repo: Path, older: str, newer: str) -> bool:
    return common.git(repo, "merge-base", "--is-ancestor", older, newer).returncode == 0


def marketplace_problem(config: dict) -> str | None:
    """Return why the marketplace checkout can't take a bump, or None when it can, or when none is configured (K6).

    It must exist, be on main with nothing uncommitted or unpushed, and hold a parseable marketplace.json.
    """
    value = config.get("marketplace")
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        return "config.toml's marketplace is not a path"
    path = Path(value)
    if not path.is_dir():
        return f"the marketplace checkout {path} does not exist"
    if not common.is_checkout(path):
        return f"the marketplace checkout {path} is not the root of a git checkout"
    problem = off_main_problem(path)
    if problem:
        return problem
    status = common.git(path, "status", "--porcelain")
    if status.returncode != 0:
        return f"git status failed in {path}: {problem_text(status)}"
    if status.stdout.strip():
        return f"the marketplace checkout {path} has uncommitted changes"
    return unpushed_commits_problem(path) or marketplace_document_problem(path / catalog.FILE)


def off_main_problem(path: Path) -> str | None:
    if common.git_output(path, "symbolic-ref", "--quiet", "--short", "HEAD") == "main":
        return None
    return f"the marketplace checkout {path} is not on branch main"


def unpushed_commits_problem(path: Path) -> str | None:
    fetched = common.git(path, "fetch", "--quiet", "--no-recurse-submodules", "origin")
    if fetched.returncode != 0:
        return f"git fetch origin failed in {path}: {problem_text(fetched)}"
    ahead = common.git_output(path, "rev-list", "--count", f"{catalog.BASE}..refs/heads/main")
    if ahead != "0":
        return f"marketplace has unpushed commits in {path}"
    return None


def marketplace_document_problem(path: Path) -> str | None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, *common.JSON_ERRORS) as error:
        return f"{path} is not readable JSON: {error}"
    return None if isinstance(document, dict) else f"{path} does not hold a JSON object"


# Running git and gh


def report(repo: Path, branch: str, message: str) -> None:
    """Print one outcome. The repo and branch stay on one line; the message keeps its own line breaks, as a failed
    test run's output needs, and each line after the first is indented, so no line of test output can pass for
    another branch's outcome (R1-52)."""
    prefix = loop_state.sanitize(f"{repo.name} {branch}: ")
    body = loop_state.sanitize(message, multiline=True).replace("\n", "\n" + listing.INDENT)
    print(prefix + body, flush=True)


def origin_on_github(repo: Path) -> str | None:
    """Return "<owner>/<name>" when the user repo's origin URL is a github.com address, else None (H1)."""
    url = common.git_output(repo, "remote", "get-url", "origin")
    normalized = common.normalize_repo_url(url) if url else None
    return normalized.removeprefix("github.com/") if normalized else None


def github_repo(repo: Path) -> str:
    """Return "<owner>/<name>" from the user repo's origin URL, for gh's --repo flag."""
    name = origin_on_github(repo)
    if name is None:
        raise ShipFailure("origin is not a GitHub repository")
    return name


def run_gh(repo: Path, command: str, subcommand: str, *arguments: str, failure: str) -> str:
    """Run a gh command against the repo's origin, named with --repo, and return its stdout.

    Raise ShipFailure on failure.
    """
    result = subprocess.run(
        ["gh", command, subcommand, "--repo", github_repo(repo), *arguments], cwd=repo, capture_output=True,
        text=True, errors="replace", stdin=subprocess.DEVNULL, check=False,
    )
    if result.returncode != 0:
        raise ShipFailure(f"{failure}: {problem_text(result)}")
    return result.stdout.strip()


def pull_requests(repo: Path, branch: str) -> list[PullRequest]:
    """Return every same-repository pull request whose head is the branch, newest first, as gh reports them.

    A pull request from a fork with a same-named branch is ignored. Any gh failure raises ShipFailure, so an outage
    is never mistaken for "no pull request".
    """
    output = run_gh(repo, "pr", "list", "--head", branch, "--state", "all", "--json", PR_FIELDS,
                    failure="gh pr list failed")
    try:
        documents = json.loads(output or "[]")
    except common.JSON_ERRORS as error:
        raise ShipFailure(f"gh pr list printed unreadable JSON: {error}") from error
    if not isinstance(documents, list):
        raise ShipFailure("gh pr list did not print a JSON list")
    return [
        pull_request_from(document) for document in documents
        if isinstance(document, dict) and not document.get("isCrossRepository")
    ]


def pull_request_from(document: dict) -> PullRequest:
    merge_commit = document.get("mergeCommit") or {}
    return PullRequest(str(document.get("state", "")).upper(), merge_commit.get("oid") or None, document.get("url"),
                       document.get("headRefName") or None)


def view_pull_request(repo: Path, url: str) -> PullRequest:
    """Return the pull request at this address as gh reports it now."""
    output = run_gh(repo, "pr", "view", url, "--json", "state,mergeCommit,headRefName", failure="gh pr view failed")
    try:
        document = json.loads(output)
    except common.JSON_ERRORS as error:
        raise ShipFailure(f"gh pr view printed unreadable JSON: {error}") from error
    if not isinstance(document, dict):
        raise ShipFailure("gh pr view printed unreadable JSON: not a JSON object")
    return pull_request_from({**document, "url": url})


# Checkouts, rebase and checks


class ShipRun(NamedTuple):
    """One ship test run's directories: the worktree, and the private temp directory and home its tests get."""

    worktree: Path
    tmp: Path
    home: Path


def ship_layout(state: Path, run: str) -> tuple[Path, Path, Path]:
    """Return (worktree, tmp, home) for a ship run: siblings under <state>/ship-tmp/<run>/.

    The worktree is never inside the temp directory, because a review skips sessions whose cwd is under TMPDIR.
    """
    base = Path(state) / "ship-tmp" / run
    return base / "worktree", base / "tmp", base / "home"


@contextmanager
def ship_worktree(repo: Path, ref: str):
    """Yield a ShipRun whose detached worktree of the repo has ref checked out, in a fresh <state>/ship-tmp/<run>/.

    The whole run directory is removed afterwards, whatever happens, by ship's own file removal and without running git
    on any of its directories: the tests may have replaced one with a link, and git would act on the link's target
    (R1-61).
    """
    parent = common.own_directory(common.state_dir().resolve() / "ship-tmp")
    remove_left_behind(parent)
    base = Path(tempfile.mkdtemp(prefix="run-", dir=parent))
    run = ShipRun(*ship_layout(parent.parent, base.name))
    try:
        common.make_private_directory(run.tmp)
        common.make_private_directory(run.home)
        result = common.git(repo, "worktree", "add", "--quiet", "--detach", str(run.worktree), ref)
        if result.returncode != 0:
            raise ShipFailure(f"could not check out {ref}: {problem_text(result)}")
        yield run
    finally:
        release_run(repo, base)


def release_run(repo: Path, base: Path) -> None:
    """Remove a ship run's directory, then drop the entry of its own worktree.

    `common.remove_tree` restores the permissions the tests took away and follows no link. When it leaves files behind,
    the run directory is renamed inside ship-tmp/, which ship owns and the tests can't write, so the path git recorded
    for the worktree is gone whatever the tests do to the worktree or what is set on it (R1-61, R1-67, R1-75). The
    renamed directory is removed again by the next ship. When it can be neither removed nor renamed, git is run on
    nothing and the entry stays.
    """
    if common.remove_tree(base) or move_aside(base):
        common.git(repo, "worktree", "remove", str(base / "worktree"))


def move_aside(base: Path) -> bool:
    """Rename a run directory that stayed behind. Return whether it was renamed."""
    try:
        os.rename(base, base.with_name(f"{LEFT_BEHIND}{secrets.token_hex(4)}"))
    except OSError:
        return False
    return True


def remove_left_behind(area: Path) -> None:
    """Try again to remove the run directories earlier ships renamed because files stayed behind."""
    for left in area.glob(f"{LEFT_BEHIND}*"):
        common.remove_tree(left)


# The version and test rules below have a companion statement for the headless subagent in prompt.md §4 ("Change").
# Change both together. The rebase has none: the agent always starts a new branch from origin/main, which is the
# default branch in its clone, whatever that is called (H7).


def default_branch(base: str) -> str:
    """Return the base as it is shown to the user, `origin/<name>`. The name is the origin owner's text, so a caller
    prints it only through `report`, which sanitizes it."""
    return base.removeprefix("refs/remotes/")


def rebase_onto_base(checkout: Path, base: str, plugin: bool, *upstream: str) -> None:
    """Rebase the checked-out branch onto the base, or as the `upstream` arguments of `git rebase` say. In a `plugin`
    repo, conflicts that touch only the manifests are resolved.

    A manifest conflict means the default branch released a version meanwhile, so the branch takes its manifest at the
    next patch version. Any other failure aborts the rebase and raises ShipFailure with git's message.
    """
    # The checked-out branch is one commit, so the rebase stops once at most. No other branch moves, whatever
    # rebase.updateRefs says: a fix built on the user's own branch would otherwise take that branch along (R1-65).
    result = common.git(checkout, *REBASE_OPTIONS, "rebase", "--quiet", "--no-rebase-merges",
                        *(upstream or (base,)))
    if result.returncode == 0:
        return
    try:
        resolve_manifest_conflicts(checkout, result, base, plugin)
        # Git skips the editor for ":" without running a program, so no `true` binary is needed on PATH.
        result = common.git(checkout, *REBASE_OPTIONS, "rebase", "--continue", env={"GIT_EDITOR": ":"})
        if result.returncode != 0:
            raise ShipFailure(f"rebase onto {default_branch(base)} failed: {problem_text(result)}")
    except ShipFailure:
        common.git(checkout, "rebase", "--abort")
        raise


def resolve_manifest_conflicts(
        checkout: Path, stopped: subprocess.CompletedProcess, base: str, plugin: bool) -> None:
    """Resolve a rebase stop whose only conflicts are manifests of a `plugin` repo, or raise ShipFailure for any other
    stop."""
    listing = common.git_raw(checkout, *common.inspection_arguments("diff", "--name-only", "--diff-filter=U", "-z"))
    conflicted = ([path for path in listing.stdout.decode("utf-8", errors="replace").split("\0") if path]
                  if listing.returncode == 0 else [])
    if not plugin or not conflicted or not set(conflicted) <= set(MANIFESTS):
        listing = f" (conflicts: {', '.join(conflicted)})" if conflicted else ""
        message = problem_text(stopped)
        failure = f"rebase onto {default_branch(base)} failed{listing}; rebase aborted: {message}"
        if conflicted:
            raise Conflict(failure, default_branch(base), conflicted)
        raise ShipFailure(failure)

    version = next_patch_over_base(checkout, base)
    for path in conflicted:
        upstream = committed_text(checkout, base, path)
        write_manifest(checkout, path, manifest_with_version(upstream, version))
    run_step(checkout, "add", "--", *conflicted, failure="could not stage the resolved manifests")


def write_manifest(checkout: Path, path: str, text: str) -> None:
    """Replace a manifest in the worktree without following a link at any part of its path. The branch decides what
    its files are, and ship runs outside the test sandbox, so a link would let the branch write any file of the user's
    (R1-41). Raise ShipFailure for one."""
    try:
        common.write_existing_file_without_links(checkout, path, text)
    except OSError as error:
        raise ShipFailure(f"could not write {path} without following a link: {error}") from error


def committed_text(checkout: Path, ref: str, path: str) -> str:
    """Return a file's exact committed text at ref, trailing newline included."""
    result = common.git(checkout, "cat-file", "-p", f"{ref}:{path}")
    if result.returncode != 0:
        raise ShipFailure(f"could not read {path} at {ref}: {problem_text(result)}")
    return result.stdout


def next_patch_over_base(checkout: Path, base: str) -> str:
    version = base_manifest_version(checkout, base)
    if version is None or parse_version(version) is None:
        raise ShipFailure(f"{default_branch(base)} has no dot-separated integer version to bump: {version}")
    return next_patch(version)


def manifest_with_version(text: str, version: str) -> str:
    """Return manifest text with the value of its first "version" field replaced, every other byte kept."""
    replaced, count = VERSION_FIELD.subn(lambda match: f"{match.group(1)}{version}{match.group(2)}", text, count=1)
    if count == 0:
        raise ShipFailure('a manifest has no "version" field to set')
    return replaced


def raise_version_if_needed(checkout: Path, base: str) -> None:
    """Stage the next patch over the base when the rebased branch's agreed version isn't above it.

    Disagreeing or malformed versions are left for check_manifests to report.
    """
    head_versions = committed_versions(checkout, "HEAD")
    parsed = {parse_version(version) for version in head_versions.values()}
    base_version = base_manifest_version(checkout, base)
    base_tuple = parse_version(base_version) if base_version else None
    if base_tuple is None or len(parsed) != 1 or None in parsed or parsed.pop() > base_tuple:
        return

    version = next_patch(base_version)
    for path in head_versions:
        current = committed_text(checkout, "HEAD", path)
        write_manifest(checkout, path, manifest_with_version(current, version))
    run_step(checkout, "add", "--", *head_versions, failure="could not stage the version bump")


# The test sandbox's command builder lives in common, so the preflight there builds exactly what ship runs.
sandboxed_command = common.sandboxed_command
# Variables that would reach a desktop session bus outside the sandbox.
SESSION_BUS_VARIABLES = ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")


def ship_test_environment(base: Mapping[str, str], tmp: Path, home: Path) -> dict[str, str]:
    """Return the environment for sandboxed branch tests: the no-push environment without the desktop session bus,
    with TMPDIR and HOME set to the run's private directories and IMPROVEMENT_LOOP_SHIP_SANDBOX=1.

    The caller removes GH_CONFIG_DIR afterwards.
    """
    environment = common.no_push_environment(base)
    for name in (*SESSION_BUS_VARIABLES, "GH_TOKEN"):
        environment.pop(name, None)
    environment.update(IMPROVEMENT_LOOP_SHIP_SANDBOX="1", TMPDIR=str(tmp), HOME=str(home))
    return environment


def git_common_dir(worktree: Path) -> Path:
    """Return the absolute, resolved common git directory of the user's repository, which the linked ship worktree
    points to.

    This runs trusted git in the worktree git itself created, before any branch code runs. It avoids
    `--path-format`, which needs git 2.31, so a relative answer is resolved against the worktree.
    """
    result = common.git_output(worktree, "rev-parse", "--git-common-dir")
    if not result:
        raise ShipFailure("could not find the repository's git directory")
    return (Path(worktree) / result).resolve()


def run_tests(run: ShipRun) -> int | None:
    """Run both unittest discovery patterns in the OS sandbox when the repo has tests/. A run that finds no tests
    passes. Return the sum of the counts the runs ended with, 0 without a tests/ folder (O61 b), or None when a run
    passed without a count: a test that ends Python before unittest does leaves none (N1). `ShipTests` gets the same
    count, and None from the first run on, so a run that stops halfway leaves it unknown.

    The worktree, tmp and home are resolved once, before any branch code runs, and their identities recorded. Each
    run starts only while all three are still those directories: the first run's tests can write to them, and could
    otherwise leave a link or another directory where the next run's sandbox would open its write access (R1-54). The
    sandbox command takes those resolved paths as given (R1-61).
    """
    if not (run.worktree / "tests").is_dir():
        ShipTests.begin(0)
        return 0
    ShipTests.begin(None)
    directories = [Path(directory).resolve() for directory in run]
    identities = [common.directory_identity(directory) for directory in directories]
    worktree, tmp, home = directories
    real_home = Path(os.environ.get("HOME") or Path.home()).resolve()
    environment = ship_test_environment(os.environ, tmp, home)
    counts = []
    try:
        # Both commands are built now, before any branch code runs: building one resolves the common git directory, a
        # path the first run's leftovers could redirect (R1-61).
        common_dir = git_common_dir(worktree)
        commands = [unittest_command(pattern) for pattern in ((), ("-p", "*_test.py"))]
        wrapped = [sandboxed_command(sys.platform, command, worktree, tmp, home, real_home, SHIP_TEST_PROFILE,
                                     git_common_dir=common_dir) for command in commands]
        for command, sandboxed in zip(commands, wrapped):
            require_unmoved(directories, identities)
            counts.append(run_test_command(sandboxed, command, worktree, environment))
    finally:
        common.remove_tree(Path(environment["GH_CONFIG_DIR"]))
    known = all(isinstance(count, int) for count in counts)
    total = sum(counts) if known else None
    ShipTests.begin(total)
    return total


def unittest_command(pattern: tuple[str, ...]) -> list[str]:
    """Return the unittest discovery command for one file pattern, with the interpreter the preflight checks inside the
    sandbox."""
    return [os.path.realpath(sys.executable), "-B", "-m", "unittest", "discover", "-s", "tests", *pattern]


def require_unmoved(directories: list[Path], identities: list[tuple[int, int] | None]) -> None:
    """Raise ShipFailure when one of the sandbox's directories is no longer the directory it was, or was never one."""
    moved = [str(directory) for directory, identity in zip(directories, identities)
             if identity is None or common.directory_identity(directory) != identity]
    if moved:
        raise ShipFailure(f"the tests replaced the sandbox directory {', '.join(moved)}; no further tests were run")


def run_test_command(wrapped: list[str], command: list[str], checkout: Path, environment: dict) -> int | None:
    """Run the wrapped test command in a new session, then kill its whole process group, however the run ended: on a
    timeout ShipFailure is raised, and a process the tests left behind doesn't outlive the run. The run's standard
    output goes to /dev/null, and of its standard error ship keeps the last TEST_OUTPUT_KEPT bytes (K23).

    A process that starts a session of its own is not in the group. On Linux the sandbox's PID namespace ends it with
    the run; on macOS only the sandbox profile limits it, which is why ship resolves nothing again afterwards (R1-61).

    Return the count on the last line of the kept standard error that starts `Ran <n> test(s) in `, which counts skipped
    tests too, or None when the run passed without such a line (N1).
    """
    description = " ".join(command[2:])
    try:
        process = subprocess.Popen(wrapped, cwd=checkout, env=environment, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, start_new_session=True)
    except OSError as error:
        raise ShipFailure(f"could not run the sandboxed tests: {error}") from error
    try:
        stderr = common.read_tail(process, TEST_TIMEOUT_SECONDS, TEST_OUTPUT_KEPT)
    except subprocess.TimeoutExpired as timeout:
        raise TestsFailed(f"tests timed out: {description}") from timeout
    finally:
        common.kill_group(process)
        process.stderr.close()
        process.wait()
    if process.returncode not in (0, NO_TESTS_FOUND):
        text = stderr.decode("utf-8", errors="replace").strip()[-FAILURE_TEXT_SHOWN:]
        raise TestsFailed(f"tests failed: {description}\n{text}")
    counted = RAN_TESTS.findall(stderr.decode("utf-8", errors="replace"))
    return int(counted[-1]) if counted else None


def fetch_branch(repo: Path, name: str) -> str:
    """Fetch the one branch of the origin by name and return its ref. A fetch of all branches doesn't prune, so only
    this one fails for a branch that was deleted there."""
    ref = common.ORIGIN_REFS + name
    run_step(repo, "fetch", "--quiet", "--no-recurse-submodules", "origin", f"+refs/heads/{name}:{ref}",
             failure=f"could not fetch {name} from origin")
    return ref


def prepare_branch(repo: Path, branch: str, sha: str, message: str, target: dict | None = None,
                   number: int | None = None) -> tuple[str, int | None]:
    """Make the commit to push for the fix at `sha`, and run the tests on it. The fix is squashed to one commit on its
    merge base and rebased onto the default branch, or the branch of the item's `target`, its version is settled, and
    the result is committed again with the message, the committer time of `sha` and the checkout's identity and signing
    setting. Return that commit, made before the tests run, so a commit they make is never pushed, and the count of
    tests that `run_tests` gives. Raise ShipFailure when the default branch already holds the change (H5). Only a
    `plugin` repo, judged at the base, has its manifests checked and its version raised (K8)."""
    run_step(repo, "fetch", "--quiet", "--no-recurse-submodules", "origin",
             failure="git fetch origin failed")
    if target:
        try:
            base = fetch_branch(repo, target["branch"])
        except ShipFailure as failure:
            raise ShipFailure(f"{failure}; to use another branch, run improve fix {number} --rebase <branch>") from None
    else:
        base = base_of(repo)
    plugin = repo_kind(repo, base) == PLUGIN
    # Without a setting, git would guess a name and address from the system's, which would then be published.
    missing = [key for key in ("user.name", "user.email") if not common.git_output(repo, "config", "--get", key)]
    if missing:
        raise ShipFailure(f"{COMMIT_FAILED}: {' and '.join(missing)} not set in the repo")
    # Where the shown diff starts, so nothing the diff lacks is pushed or reversed.
    fork = inspect_step(repo, "merge-base", target["base"] if target else base, sha,
                        failure="could not find the merge base")
    squashed, dates = squash_fix(repo, sha, fork, message)
    with ship_worktree(repo, squashed) as run:
        rebase_onto_base(run.worktree, base, plugin, *(("--onto", base, "HEAD^") if target else ()))
        if not change_is_left(run.worktree, base, fork, sha):
            raise ShipFailure(no_change_left(repo, branch, base))
        if plugin:
            require_regular_manifests(run.worktree, "HEAD")
            raise_version_if_needed(run.worktree, base)
        prepared = commit_head(repo, run.worktree, message, dates, *signing_options(repo, COMMIT_FAILED))
        run_step(run.worktree, "update-ref", "--no-deref", "HEAD", prepared,
                 failure="could not check out the prepared commit")
        if plugin:
            error = check_manifests(run.worktree, base)
            if error:
                raise ShipFailure(f"manifest check failed: {error}")
        tests = run_tests(run)
    return prepared, tests


def squash_fix(repo: Path, sha: str, fork: str, message: str) -> tuple[str, dict]:
    """Commit the net change of the fix at `sha` on its merge base `fork`, with the committer time of `sha`. Return the
    commit and the dates that keep that time."""
    committed = run_inspection(repo, "log", "-1", "--no-show-signature", "--format=%cI", sha,
                               failure="could not read the fix's time")
    dates = {"GIT_AUTHOR_DATE": committed, "GIT_COMMITTER_DATE": committed}
    return commit_fix(repo, f"{sha}^{{tree}}", fork, message, dates), dates


def commit_head(repo: Path, worktree: Path, message: str, dates: dict, *options: str) -> str:
    """Commit what the rebased worktree holds again, on the same parent."""
    tree = run_step(worktree, "write-tree", failure="could not write the prepared tree")
    parent = run_step(worktree, "rev-parse", "HEAD^", failure="could not read the prepared commit")
    return commit_fix(repo, tree, parent, message, dates, *options)


def rebase_fix(repo: Path, number: int, change: dict, onto: str | None) -> str:
    """Bring the ready fix of the item's `change` onto the newest commit of its target, as one commit, and return the
    line to print. The target is the branch `onto` when given, else the one stored, else the default branch. It pushes
    nothing, runs no test and changes only the fix's quarantine ref and item. The fix's change is measured before the
    fetch, and one that changes CI or git configuration stops before any checkout. Raise ShipFailure, Conflict among
    them, or TooLarge, each of which leaves the fix as it was."""
    branch, sha, stored = change["branch"], change["head"], change.get("target")
    with budget(fetch_missing=True):
        default = base_of(repo).removeprefix(common.ORIGIN_REFS)
        start = stored["base"] if stored else common.ORIGIN_REFS + default
        fork = inspect_step(repo, "merge-base", start, sha, failure="could not find the merge base")
        require_no_ci_changes(repo, sha, start)
        kept = stored["branch"] if stored else None
        name = onto or kept or default
        aim = kept if onto is None else None if onto == default else onto  # The target to store.
        base = fetch_branch(repo, name)
        if aim == kept and inspect_step(repo, "rev-list", "--count", f"{sha}..{base}",
                                        failure="could not compare the fix with its base") == "0":
            return f"the fix for #{number} is up to date with {default_branch(base)}"
        plugin = repo_kind(repo, base) == PLUGIN
        message = first_message(repo, fork, sha)[:BODY_LIMIT].rstrip()
        squashed, dates = squash_fix(repo, sha, fork, message)
        with ship_worktree(repo, squashed) as run:
            # --onto HEAD^ moves the squashed commit and nothing else, whatever became of the branch's history.
            try:
                rebase_onto_base(run.worktree, base, plugin, "--onto", base, "HEAD^")
            except Conflict as conflict:
                conflict.branch = aim
                raise
            if not change_is_left(run.worktree, base, fork, sha):
                raise ShipFailure(no_change_left(repo, branch, base))
            moved = commit_head(repo, run.worktree, message, dates)
        target = None
        if aim:
            put_on = inspect_step(repo, "rev-parse", "--verify", f"{moved}^", failure="could not read the new commit")
            target = {"branch": aim, "base": put_on}
        replace_fix(repo, number, change, moved, target)
    return f"rebased the fix for #{number} onto {default_branch(base)}; run improve show {number}"


def replace_fix(repo: Path, number: int, change: dict, new: str, target: dict | None) -> None:
    """Move the fix's quarantine ref from the head of `change` to `new`, and point its item there with the `target`, in
    one hold of the state lock. Raise ShipFailure, and change neither, when the item or the ref is no longer as
    `change` was read."""
    branch, old = change["branch"], change["head"]
    state = common.state_dir()
    with loop_state.transaction(state) as loaded:
        item = loop_state.item_numbered(loaded.document, number)
        if (item is not None and loop_state.ready_fix(item) and item["change"].get("head") == old
                and loop_state.target_of(item) == change.get("target")):
            # Named before the ref moves, so the old commit can be found until git prunes it.
            common.log_line(state, f"rebasing {branch} of {item['repo']}; it was commit {old}")
            if refs.update_refs(repo, [f"update {common.quarantine_ref(repo, branch)} {new} {old}"]):
                before = loop_state.snapshot(item)
                loop_state.set_target(item["change"], target)
                reconcile.reconcile_item(item, {branch: refs.QuarantinedRef(new, True)})
                loop_state.finish(item, before)
                return
    raise ShipFailure("the fix changed or its ref couldn't be updated; it was left as it is")


def commit_fix(repo: Path, tree: str, parent: str, message: str, dates: dict, *options: str) -> str:
    """Commit a tree on a parent in the user repo, without moving any ref, and return the commit."""
    result = common.git(repo, "commit-tree", *options, "-p", parent, "-m", message, tree, env=dates)
    if result.returncode != 0 or not result.stdout.strip():
        raise ShipFailure(f"{COMMIT_FAILED}: {problem_text(result)}")
    return result.stdout.strip()


def change_is_left(checkout: Path, base: str, fork: str, imported: str) -> bool:
    """Tell whether the rebased branch still holds a change that is more than the manifests' `version` values, unless
    the imported fix, from its merge base `fork`, is itself only that: a fix that only bumps the version is an allowed
    kind (O8). None is left when
    the branch has the same files as the base, however many commits it holds, as when the fix was cherry-picked onto
    the default branch (H5). A base without a manifest has none to differ in its `version`, so in another kind of repo
    any difference from the base is a change (K8). Nothing is committed here."""
    trees = inspect_step(checkout, "rev-parse", f"{base}^{{tree}}", "HEAD^{tree}", failure="could not read the branch")
    if len(set(trees.split())) == 1:
        return False
    if not only_versions_differ(checkout, base, "HEAD"):
        return True
    return only_versions_differ(checkout, fork, imported)


def only_versions_differ(checkout: Path, old: str, new: str) -> bool:
    """Tell whether the change from old to new edits the manifests' `version` values and nothing else."""
    changed = changed_files(checkout, old, new)
    if not changed or any(status != "M" or path not in MANIFESTS for status, path in changed):
        return False
    try:
        return all(manifest_with_version(committed_text(checkout, old, path), "0")
                   == manifest_with_version(committed_text(checkout, new, path), "0") for _status, path in changed)
    except ShipFailure:
        return False


def no_change_left(repo: Path, branch: str, base: str) -> str:
    number = shiplog.item_number(repo, branch)
    drop = f"improve dismiss {number}" if number else "improve dismiss with its id, which improve lists"
    return f"no change is left on top of {default_branch(base)}; to drop it, run {drop}"


# Publishing


def require_pushable(repo: Path, branch: str, prepared: str, base: str | None) -> None:
    """Scan the commit for private text and for CI and git configuration, then stop for a dismissal: the last steps
    before it is pushed. `base` is the commit it was put on when that isn't the default branch."""
    require_private_text_free(repo, branch, prepared, base)
    require_no_ci_changes(repo, prepared, base)
    shiplog.stop_if_dismissed(repo, branch)


def push_branch(repo: Path, branch: str, sha: str) -> str:
    """Push a commit to the branch on origin and return the host's reply, git's stderr.

    A plain push fails rather than replace a same-named branch already on the origin. Every push in ship passes
    --no-follow-tags, so push.followTags can't publish a tag that only exists locally.
    """
    result = common.git(repo, "push", "--quiet", "--no-follow-tags", "--recurse-submodules=no", "origin",
                        f"{sha}:refs/heads/{branch}")
    if result.returncode != 0:
        raise ShipFailure(f"git push failed: {problem_text(result)}")
    return result.stderr


def push_fix(repo: Path, name: str, sha: str) -> str:
    """Push like push_branch, and say so when a failed push finds the origin's branch at another commit."""
    try:
        return push_branch(repo, name, sha)
    except ShipFailure as failure:
        try:
            there = origin_branch_sha(repo, name)
        except ShipFailure:
            there = None
        if there in (None, sha):
            raise
        raise ShipFailure(f"origin already has {name}; delete that branch there, then run improve ship; {failure}"
                          ) from failure


def origin_branch_sha(repo: Path, branch: str) -> str | None:
    listing = run_step(repo, "ls-remote", "origin", f"refs/heads/{branch}", failure="git ls-remote origin failed")
    return listing.split()[0] if listing else None


def tests_line(tests: int | None) -> str:
    """Return the line that ends a pull request's body (N2): what ship observed of its own run of the tests."""
    if tests is None:
        return "Tests: ship ran the repo's tests in the improvement loop's sandbox, and has no count."
    if tests == 0:
        return "Tests: ship ran none."
    return f"Tests: ship ran {tests} in the improvement loop's sandbox, and none failed."


def first_message(repo: Path, base: str, fix: str) -> str:
    """Return the whole message of the first commit of `base..fix`."""
    messages = run_inspection(repo, "log", "--reverse", "--topo-order", "--format=%B%x00", f"{base}..{fix}",
                              failure="could not read the commit message")
    return messages.split("\0")[0]


def pull_request_body(repo: Path, base: str, fix: str, prepared: str, tests: int | None) -> str:
    """Return the body: the whole message of the fix's first commit, which is the model's text, cut at BODY_LIMIT (half
    that when its fences would pass FENCED_LIMIT), in a code block it can't end; the `Tests:` line; and a line when the prepared commit changes a protected path."""
    first = first_message(repo, base, fix)
    for limit in (BODY_LIMIT, BODY_LIMIT // 2):
        message = first[:limit].rstrip()
        fence = "`" * max([3, *(len(run) + 1 for run in re.findall("`+", message))])
        if len(message) + 2 * len(fence) <= FENCED_LIMIT:
            break
    lines = [fence, message, fence, "", tests_line(tests)]
    parent = f"{prepared}^"
    if protected_reason(repo, parent, prepared, changed_files(repo, parent, prepared)):
        lines += ["", "Changes a protected path."]
    return "\n".join(lines)


def open_pull_request(repo: Path, base: str, name: str, title: str, body: str) -> tuple[str, str]:
    """Open a draft pull request of the branch, or a ready one where GitHub refuses a draft. Return its address and what
    the line about it adds. `--base=<name>` names the base in one argument, so a name that starts
    with a dash is no option of gh's."""
    arguments = ("--title", title, "--body", body, f"--base={base.removeprefix(common.ORIGIN_REFS)}", "--head", name)
    try:
        url = run_gh(repo, "pr", "create", "--draft", *arguments, failure="gh pr create failed")
    except ShipFailure as failure:
        if "draft" not in str(failure).lower():
            raise
        return run_gh(repo, "pr", "create", *arguments, failure="gh pr create failed"), "; GitHub refused a draft"
    return url, ""


def ship_to_marketplace(marketplace: Path, repo: Path, sha: str) -> tuple[str, list[upgrade.Delivery]]:
    """Point the marketplace entries for the repo at the merge commit, on the marketplace's origin/main. Return a
    summary and the entries the merge is in.

    The pin is made without a working tree. The checkout's files, index and branches stay as they are, so it is behind
    origin/main until the user pulls.
    """
    run_step(marketplace, "fetch", "--quiet", "--no-recurse-submodules", "origin",
             failure="marketplace git fetch failed")
    # Read once: the catalog and the pin's parent are of one commit, whatever moves the ref meanwhile.
    base = object_id(marketplace, "rev-parse", "--verify", f"{catalog.BASE}^{{commit}}",
                     failure="could not read the marketplace's origin/main")
    return pin_entries(marketplace, base, repo, sha)


def left_to_do(repo: Path, sha: str) -> str:
    """Return what the line about a merge no marketplace entry delivers adds, by the repo's kind."""
    try:
        kind = repo_kind(repo, base_of(repo))
    except (ShipFailure, TooLarge, OSError, common.CheckoutUnreadable):
        return ""
    if kind not in (PLUGIN, SKILL):
        return ""
    folder = shlex.quote(str(repo))
    entry = f"; if a marketplace lists it, its owner has to point the entry at {sha[:12]}" if kind == PLUGIN else ""
    return f"{entry}; if Claude Code loads it from {folder}, run git -C {folder} pull --ff-only"


def pin_entries(marketplace: Path, base: str, repo: Path, sha: str) -> tuple[str, list[upgrade.Delivery]]:
    """Change the matching entries of the catalog at the marketplace commit `base`, and publish that. Return a summary
    and the entries the merge is in.

    An entry whose sha already descends from the merge commit is left as it is and counts as pinned, and so does one
    with neither `sha` nor `ref`, which follows the default branch.
    """
    repo_url = run_step(repo, "remote", "get-url", "origin", failure="could not read the origin URL")
    target = common.normalize_repo_url(repo_url)
    text, trees = catalog_at(marketplace, base)
    document = json.loads(text)
    entries = matching_entries(document, target) if target else []
    if not entries:
        name = target.removeprefix("github.com/") if target else "origin"
        return f"no marketplace entry matches {name}; marketplace not bumped{left_to_do(repo, sha)}", []

    run_step(repo, "fetch", "--quiet", "--no-recurse-submodules", "origin",
             failure="git fetch origin failed")
    following = [entry for entry in entries if not {"sha", "ref"} & entry["source"].keys()]
    forward, included = split_by_ancestry(repo, [entry for entry in entries if entry not in following], sha)
    commits = [(entry, sha) for entry in forward]
    commits += [(entry, entry["source"]["sha"]) for entry in included]
    if following:
        head = object_id(repo, "rev-parse", "--verify", f"{base_of(repo)}^{{commit}}",
                         failure="could not read the default branch")
        commits += [(entry, head) for entry in following]
    catalog_name = document.get("name")
    delivered = [upgrade.Delivery(catalog_name, entry, repo, commit) for entry, commit in commits
                 if isinstance(catalog_name, str) and isinstance(entry.get("name"), str)]

    notes = [f"marketplace already includes {sha[:12]} ({entry.get('name')})" for entry in included]
    notes += [f"marketplace entry {entry.get('name')} names no commit, so there is nothing to move"
              for entry in following]
    keep = {entry["source"].get("sha") for entry in [*included, *following]}
    new_text, names = bump_marketplace(text, repo_url, sha, keep=keep)
    if not names:
        return "; ".join(notes), delivered
    if new_text == text:
        return "; ".join([*notes, f"marketplace already points at {sha}"]), delivered

    message = f"Ship {', '.join(names)} {version_at(repo, sha)}"
    publish_marketplace(marketplace, base, trees, new_text, message)
    return "; ".join([*notes, f"marketplace committed and pushed: {message}"]), delivered


def catalog_at(checkout: Path, commit: str) -> tuple[str, tuple[dict, dict]]:
    """Return the text of marketplace.json in a commit, and the entries of the root tree and of the tree that holds it.

    The file is read from git's objects, so no link is followed and no filter runs. Raise ShipFailure unless it is a
    regular file in a directory, and UTF-8 text.
    """
    folder_name, file_name = (os.fsencode(part) for part in Path(catalog.FILE).parts)
    root = tree_entries(checkout, commit)
    folder = tree_entries(checkout, catalog_object(root, folder_name, (DIRECTORY_MODE,)))
    blob = catalog_object(folder, file_name, REGULAR_FILE_MODES)

    data = read_git(checkout, "cat-file", "blob", blob, failure=f"could not read {catalog.FILE}")
    try:
        return data.decode("utf-8"), (root, folder)
    except UnicodeDecodeError as error:
        raise ShipFailure(f"{catalog.FILE} on the marketplace's origin/main is not UTF-8: {error}") from error


def tree_entries(checkout: Path, tree: str) -> dict[bytes, list[bytes]]:
    """Return {name: [mode, type, object id]} for the entries of a tree, in git's order, names as git stores them."""
    listing = read_git(checkout, "ls-tree", "-z", tree, failure="could not list the marketplace's tree")
    pairs = (entry.split(b"\t", 1) for entry in listing.split(b"\0") if entry)
    return {name: details.split(b" ") for details, name in pairs}


def catalog_object(entries: dict[bytes, list[bytes]], name: bytes, modes: tuple[str, ...]) -> str:
    """Return the object id of a tree entry on the way to marketplace.json, raising ShipFailure when it is missing or
    has another mode."""
    mode, _, found = entries.get(name, (b"", b"", b""))
    if mode.decode() not in modes:
        raise ShipFailure(f"{catalog.FILE} is not a regular file on the marketplace's origin/main")
    return found.decode()


def tree_with(checkout: Path, entries: dict[bytes, list[bytes]], name: bytes, new_object: str) -> str:
    """Write a tree with these entries, the one called `name` naming `new_object`. Return the tree's id."""
    mode, kind, _ = entries[name]
    changed = {**entries, name: [mode, kind, new_object.encode()]}
    listing = b"".join(b" ".join(details) + b"\t" + path + b"\0" for path, details in changed.items())
    # --missing: a partial clone doesn't have every object that the other entries name.
    return object_id(checkout, "mktree", "-z", "--missing", stdin=listing, failure="marketplace commit failed")


def publish_marketplace(checkout: Path, base: str, trees: tuple[dict, dict], text: str, message: str) -> None:
    """Commit the new marketplace.json text on top of `base` and push the commit to main.

    Only unreferenced objects are written in the checkout. Git runs there, so that its identity and signing settings
    apply; some may hold only on main, so main must be checked out before them and again before the push, which a
    signing program can delay. The push is refused unless origin's main is still `base`.
    """
    require_on_main(checkout)
    root, folder = trees
    folder_name, file_name = (os.fsencode(part) for part in Path(catalog.FILE).parts)
    blob = object_id(checkout, "hash-object", "-w", "--stdin", stdin=text.encode("utf-8"),
                     failure="marketplace commit failed")
    tree = tree_with(checkout, root, folder_name, tree_with(checkout, folder, file_name, blob))
    commit = object_id(checkout, "commit-tree", *signing_options(checkout, "marketplace commit failed"), "-p", base, "-m", message, tree,
                       failure="marketplace commit failed")

    require_on_main(checkout)
    run_step(checkout, "push", "--quiet", "--no-follow-tags", "--recurse-submodules=no",
             f"--force-with-lease=refs/heads/main:{base}", "origin", f"{commit}:refs/heads/main",
             failure="marketplace push failed")


def require_on_main(checkout: Path) -> None:
    """Raise ShipFailure unless the checkout has main checked out."""
    problem = off_main_problem(checkout)
    if problem:
        raise ShipFailure(problem)


def signing_options(checkout: Path, failure: str) -> tuple[str, ...]:
    """Return commit-tree's option for the checkout's commit.gpgSign, which it doesn't read itself. Raise ShipFailure
    for a value git can't read, rather than make an unsigned commit."""
    value = read_git(checkout, "config", "--type=bool", "--default=false", "--get", "commit.gpgSign",
                     failure=failure)
    return ("-S",) if value.strip() == b"true" else ()


def read_git(checkout: Path, *arguments: str, failure: str, stdin: bytes | None = None) -> bytes:
    """Run git in a checkout and return its output as bytes, raising ShipFailure with git's message on failure."""
    result = common.git_raw(checkout, *arguments, stdin=stdin)
    if result.returncode != 0:
        raise ShipFailure(f"{failure}: {problem_text(common.as_text(result))}")
    return result.stdout


def object_id(checkout: Path, *arguments: str, failure: str, stdin: bytes | None = None) -> str:
    """Return the object id that a git command prints, raising ShipFailure when it prints none: an empty commit id
    would turn a push into a deletion."""
    printed = read_git(checkout, *arguments, failure=failure, stdin=stdin).strip().decode()
    if not printed:
        raise ShipFailure(f"{failure}: git printed no object id")
    return printed


def delete_remote_branch(repo: Path, branch: str) -> str | None:
    """Delete the merged branch on the origin. Return a problem to report, or None."""
    result = common.git(repo, "push", "--quiet", "--no-follow-tags", "--recurse-submodules=no", "origin", "--delete",
                        branch)
    if result.returncode != 0:
        return f"could not delete the origin branch: {problem_text(result)}"
    return None


def delete_quarantine_ref(repo: Path, branch: str, expected: str | None = None) -> str | None:
    """Delete the branch's quarantine ref, only while it is at `expected` when one is given. Return a problem to report,
    or None."""
    quarantined = common.quarantine_ref(repo, branch)
    found = common.git(repo, "rev-parse", "--verify", "--quiet", quarantined)
    if found.returncode == 1:  # No such ref, or a ref file git can't read: only a file that isn't there is gone.
        path = repo / common.git_output(repo, "rev-parse", "--git-path", quarantined).strip()
        try:
            if stat.S_ISDIR(os.lstat(path).st_mode):  # Only refs below this name.
                return None
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError as error:
            return f"could not read {quarantined}: {error}"
        return f"could not read {quarantined}: git can't read {path}"
    if found.returncode != 0:
        return f"could not read {quarantined}: {problem_text(found)}"
    old = [expected] if expected else []
    deleted = common.git(repo, "update-ref", "--no-deref", "-d", quarantined, *old)
    return None if deleted.returncode == 0 else f"could not delete {quarantined}: {problem_text(deleted)}"


def finish_merged(repo: Path, branch: str, marketplace: Path | None, merged: PullRequest) -> Outcome:
    """Pin the marketplace to a merged pull request, delete its branch on the origin and the quarantine ref, and only
    then record the item as done. A failed pin or ref deletion leaves the item unsettled, so a re-run retries it. A
    failed origin deletion is only reported."""
    shiplog.merged(repo, branch, merged.merge_commit, merged.url)
    target = shiplog.target_of(repo, branch)
    delivered = []
    try:
        default = base_of(repo).removeprefix(common.ORIGIN_REFS) if target else None
        if target and target["branch"] != default:
            summary = f"its target is {target['branch']}, not {default}, so the marketplace isn't moved"
        elif marketplace is None:
            summary = NO_MARKETPLACE + left_to_do(repo, merged.merge_commit)
        else:
            summary, delivered = ship_to_marketplace(marketplace, repo, merged.merge_commit)
            summary += catalog.moved_words(marketplace, repo)
    except (ShipFailure, OSError, *common.JSON_ERRORS) as failure:
        raise ShipFailure(f"merged; marketplace bump failed (sha {merged.merge_commit}): {failure}") from failure

    notes = [f"merged {merged.url}", summary]
    remote_problem = delete_remote_branch(repo, merged.head or branch)
    if remote_problem:
        notes.append(remote_problem)
    problem = delete_quarantine_ref(repo, branch)
    if problem:
        raise ShipFailure("; ".join([*notes, problem]))
    shiplog.pinned(repo, branch)
    return Outcome(True, "; ".join(notes), tuple(delivered))


def finish_closed(repo: Path, branch: str) -> Outcome:
    """Delete the quarantine ref of a fix whose pull request closed unmerged. The origin branch is left alone."""
    problem = delete_quarantine_ref(repo, branch)
    if problem:
        raise ShipFailure(problem)
    shiplog.closed_unmerged(repo, branch)
    return Outcome(True, "closed without merge; deleted its quarantine ref; the origin branch is kept")


def settle(repo: Path, branch: str, marketplace: Path | None, pull_request: PullRequest) -> Outcome:
    """Do what the state of a fix's pull request asks for."""
    if pull_request.state == "OPEN":
        return Outcome(True, f"pull request open: {pull_request.url}")
    if pull_request.state == "CLOSED":
        return finish_closed(repo, branch)
    if pull_request.state != "MERGED":
        raise ShipFailure(f"pull request {pull_request.url} is in an unexpected state: {pull_request.state}")
    if not pull_request.merge_commit:
        raise ShipFailure("merged, but gh reported no merge commit; run improve ship again")
    return finish_merged(repo, branch, marketplace, pull_request)


def settle_unsettled(url: str, repo: Path, branch: str, marketplace: Path | None) -> Outcome:
    """Settle an unsettled item from its pull request's state. This ship runs no tests for it."""
    ShipTests.begin(None)
    if shutil.which("gh") is None:
        raise ShipFailure(NO_GH)
    if not signed_in_to_github():
        raise ShipFailure(NOT_SIGNED_IN)
    return settle(repo, branch, marketplace, view_pull_request(repo, url))


def finish_pushed(repo: Path, branch: str, name: str, sha: str, reply: str, marketplace: Path | None,
                  into: str | None = None) -> Outcome:
    """End a fix of the push path once its commit is on origin (H3): the item is done as `pushed`, and the quarantine
    ref goes, unless it moved from `sha` meanwhile."""
    shiplog.pushed(repo, branch)
    line = pushed_message(repo, name, reply, into) + catalog.moved_words(marketplace, repo)
    problem = delete_quarantine_ref(repo, branch, sha)
    if problem:
        raise ShipFailure(f"{line}; {problem}")
    return Outcome(True, line)


def pushed_message(repo: Path, name: str, reply: str, into: str | None) -> str:
    """Say where the user goes on, with the host's link when its reply gave one. `into` is the branch of a fix whose
    target isn't the default branch."""
    branch = f" into {into}" if into else ""
    where = (f"no gh login, so open the pull request{branch} there"
             if origin_on_github(repo) and not signed_in_to_github() else f"merge it{branch} there")
    line = f"pushed to origin as {name}; {where}"
    link = host_link(reply, name)
    return f"{line}: {link}" if link else line


def host_link(reply: str, branch: str) -> str | None:
    """Return the first word of the host's `remote:` lines that is a link to the pushed branch (H13): it starts with
    `https://`, has no user part, is at most LINK_LIMIT characters long and holds the branch's name once
    percent-decoded, which tells the link that opens a request from others, such as one to a renamed repository.
    Nothing else of the reply is kept, and the link is the host's own text: its query stays, as a host's link may need
    it."""
    lines = (line.removeprefix("remote:") for line in reply.splitlines() if line.startswith("remote:"))
    return next((word for line in lines for word in line.split() if is_link_to(word, branch)), None)


def is_link_to(word: str, branch: str) -> bool:
    if not word.startswith("https://") or len(word) > LINK_LIMIT:
        return False
    try:
        user_part = "@" in urlsplit(word).netloc
    except ValueError:
        return False
    return not user_part and branch in unquote(word)


@functools.cache
def signed_in_to_github() -> bool:
    """Tell whether `gh` holds a login for github.com's active account. Ship clears the answer when it starts, so gh is
    asked once per ship (H1).

    `gh auth token` reads the stored token without the network. Its output goes to /dev/null, so no token is captured,
    logged or printed. An expired login still counts: `gh pr list` is the first call that tells.
    """
    if shutil.which("gh") is None:
        return False
    try:
        result = subprocess.run(["gh", "auth", "token", "--hostname", "github.com"], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=GH_LOGIN_SECONDS,
                                check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def takes_github_path(repo: Path) -> bool:
    """Tell whether a fix of the repo goes out as a pull request: its origin is on github.com and `gh` is signed in
    (H1)."""
    return origin_on_github(repo) is not None and signed_in_to_github()


def ship_ready(repo: Path, branch: str, marketplace: Path | None) -> Outcome:
    """Ship a ready fix: scan it, prepare and test the commit to push, push it to a branch named for the item and the
    fix, and on the GitHub path open a draft pull request. On that path a pull request that the branch has already was
    opened by an earlier ship that stopped before recording it: record it and settle it instead. The scan and the block
    on CI and git configuration come before any gh call and any checkout, and are run again on the prepared commit."""
    shiplog.stop_if_dismissed(repo, branch)
    sha = run_step(repo, "rev-parse", "--verify", common.quarantine_ref(repo, branch),
                   failure="could not read the quarantine ref")
    number = shiplog.item_number(repo, branch)
    if number is None:
        raise ShipFailure("could not read the item of this fix")
    target = shiplog.target_of(repo, branch)
    base = target["base"] if target else None
    name = f"{common.LOOP_BRANCH_PREFIX}{number}-{sha[:12]}"
    require_private_text_free(repo, branch, sha, base)
    require_no_ci_changes(repo, sha, base)
    if repo_kind(repo, base or base_of(repo)) == PLUGIN:
        require_regular_manifests(repo, sha)
    on_github = takes_github_path(repo)
    if on_github:
        existing = pull_requests(repo, name)
        if existing:
            ShipTests.begin(None)
            shiplog.pull_request_opened(repo, branch, existing[0].url)
            if existing[0].state == "MERGED" and marketplace is not None:
                problem = marketplace_problem({"marketplace": str(marketplace)})
                if problem:
                    raise ShipFailure(problem)
            return settle(repo, branch, marketplace, existing[0])

    shiplog.stop_if_dismissed(repo, branch)
    title = f"Improvement loop: fix for item {number}"
    try:
        prepared, tests = prepare_branch(repo, branch, sha, title, target, number)
    except Conflict as conflict:
        raise ShipFailure(f"{conflict}; run improve fix {number} --rebase") from conflict
    into = target["branch"] if target else None
    if on_github:  # Read before the push, so a read that fails or passes a limit publishes nothing.
        pr_base = common.ORIGIN_REFS + into if into else base_of(repo)
        # From the stored base, not the branch: a rewritten branch could give a withdrawn message that no scan read.
        body = pull_request_body(repo, base or pr_base, sha, prepared, tests)
    # The prepared commit's one parent is the target just fetched, so the scan covers exactly what the push adds.
    require_pushable(repo, branch, prepared, f"{prepared}^" if target else None)
    reply = push_fix(repo, name, prepared)
    if not on_github:
        return finish_pushed(repo, branch, name, sha, reply, marketplace, into)
    try:
        url, refused = open_pull_request(repo, pr_base, name, title, body)
    except ShipFailure as failure:
        raise ShipFailure(f"pushed to origin as {name}, but {failure}") from failure
    shiplog.pull_request_opened(repo, branch, url)
    moved = catalog.moved_words(marketplace, repo)
    ending = f"; its base is {into}" if into else ""
    return Outcome(True, f"{'' if refused else 'draft '}pull request opened: {url}{refused}{moved}", ending=ending)


def attempt(ship_one, repo: Path, branch: str, marketplace: Path | None, delivered: list | None = None) -> bool:
    """Ship one branch with ship_one and report the outcome. Return whether it ended as intended, and add to `delivered`
    the marketplace entries of a merge it settled. Each line ends with what ship observed of its tests (N2), except one
    that says the tests failed or timed out."""
    ShipTests.begin()
    try:
        with budget(fetch_missing=True):
            outcome = ship_one(repo, branch, marketplace)
    except Dismissed as stopped:
        report(repo, branch, f"skipped: {stopped}{ShipTests.said()}")
        return True
    except TestsFailed as failure:
        report(repo, branch, f"failed: {failure}")
        return False
    except ShipFailure as failure:
        report(repo, branch, f"failed: {failure}{ShipTests.said()}")
        return False
    except TooLarge as stopped:
        report(repo, branch, f"failed: the checks stopped: {stopped}{ShipTests.said()}")
        return False
    except common.LinkedDirectory:
        raise  # A linked ship-tmp/ stops ship, whatever branch is next (R3-21); `main` prints it and exits 1.
    except Exception as error:  # noqa: BLE001 - one broken branch must not stop the others.
        report(repo, branch, f"failed: unexpected error: {error!r}{ShipTests.said()}")
        return False
    report(repo, branch, f"{outcome.message}{ShipTests.said()}{outcome.ending}")
    if delivered is not None:
        delivered.extend(outcome.delivered)
    return outcome.intended


def default_branch_problem(repo: Path) -> str | None:
    """Return why the repo's default branch can't be told, or None (H6). A repo that isn't there has no ready branches,
    as it never had."""
    if not common.is_directory(repo):
        return None
    try:
        return None if common.base_ref(repo) else common.no_base_reason(repo)
    except common.CheckoutUnreadable as problem:
        return str(problem)


def published_problem(state: Path) -> str | None:
    """Return why published.json, which an earlier version wrote, stops ship, or None."""
    entries = common.published_state(state)
    if entries is None:
        return f"{state / 'published.json'} does not parse; fix or move it away"
    if entries:
        return "published.json holds branches an earlier version pushed; finish them on the host, then delete the file"
    return None


def refused_by_published(state: Path) -> bool:
    """Print why published.json stops ship, and tell whether it does."""
    problem = published_problem(state)
    if problem:
        print(f"cannot ship: {loop_state.sanitize(problem)}", file=sys.stderr)
    return problem is not None


def report_repo_problem(repo: Path, problem: str) -> None:
    print(loop_state.sanitize(f"{repo.name}: {problem}"), flush=True)


def report_unconfigured(document: dict, keys: set[str]) -> bool:
    """Name, repo by repo, what ship would settle or ship but skips because the repo isn't configured: a fix that
    waits, and an unsettled item, unless dismissed. Return whether there was any."""
    skipped = {}
    for item in loop_state.all_items(document):
        waits = loop_state.label(item) == "fix" and item.get("state") == "waiting"
        if not loop_state.repo_configured(item, keys) and item.get("state") != "dismissed" and (
                waits or loop_state.unsettled(item)):
            skipped.setdefault(loop_state.safe_name(item["repo"]) or "-", []).append(f"#{item['id']}")
    for key, numbers in skipped.items():
        print(f"skipped {', '.join(numbers)}: repo {key} is not added to the loop; run {loop_state.ADD_REPO}", flush=True)
    return bool(skipped)


def ship_all(config: dict) -> int:
    """With reviews locked out: settle every unsettled item and ship every ready fix, and check the marketplace first
    when an item may be pinned. Unsettled items go first, so an earlier merge is bumped before a newer one. A repo whose
    default branch can't be told, or whose ready branches can't be read, fails the run (H6)."""
    state = common.state_dir()
    if refused_by_published(state):
        return 1
    signed_in_to_github.cache_clear()
    problems = {repo: default_branch_problem(repo) for repo in common.configured_repos(config)}
    for repo, problem in problems.items():
        if problem:
            report_repo_problem(repo, problem)
    repos = [repo for repo in loop_config.repos(loop_config.with_defaults(config)) if not problems.get(repo.path)]
    document = loop_state.read_document(state) or {"items": {}}
    skipped = report_unconfigured(document, loop_state.configured_keys(config))
    unsettled = [(repo.path, item) for repo in repos for item in loop_state.all_items(document)
                 if item.get("repo") == repo.key and loop_state.unsettled(item)]
    ready = []
    for repo in repos:
        try:
            names = common.ready_branches(repo.path, loop_state.ready_names(document, repo.key))
        except common.CheckoutUnreadable as problem:
            problems[repo.path] = str(problem)
            report_repo_problem(repo.path, str(problem))
            continue
        ready += [(repo.path, branch) for branch in names]
    if unsettled and signed_in_to_github():
        problem = marketplace_problem(config)
        if problem:
            print(f"cannot ship: {loop_state.sanitize(problem)}", file=sys.stderr)
            return 1

    for line in suggestions.fix_warnings(document, {each.key for each in loop_config.repos(config)}):
        print(loop_state.sanitize(line), flush=True)
    marketplace = Path(config["marketplace"]) if config.get("marketplace") else None
    attempts = [(functools.partial(settle_unsettled, item["pr"]["url"]), repo, item["change"]["branch"])
                for repo, item in unsettled]
    attempts += [(ship_ready, repo, branch) for repo, branch in ready]
    if not attempts and not skipped and not any(problems.values()):
        print("no improvements ready")
    delivered = []
    results = [attempt(ship_one, repo, branch, marketplace, delivered) for ship_one, repo, branch in attempts]
    if delivered:
        upgrade.upgrade_all(delivered, marketplace, common.configured_repos(config))
    return 0 if all(results) and not skipped and not any(problems.values()) else 1


def missing_for_ship() -> int | None:
    """Print which tool or sandbox ship can't do without, and return the exit code, or None when it has them."""
    missing = [tool for tool in SHIP_TOOLS if shutil.which(tool) is None]
    if missing:
        print(f"missing required tools: {', '.join(missing)}", file=sys.stderr)
        return EXIT_MISSING_TOOLS
    problem = common.sandbox_works(sys.platform, SHIP_TEST_PROFILE)
    if problem:
        print(f"cannot run branch tests in a sandbox: {loop_state.sanitize(problem)}", file=sys.stderr)
        return EXIT_MISSING_TOOLS
    return None


def ship_checks(repo: Path) -> int | None:
    """Run ship's own checks for a repo before `improve fix` asks in a repo on `ship = pr`: print ship's line and return
    its exit code when one fails, else None. The marketplace isn't checked: opening a pull request pins nothing."""
    code = missing_for_ship()
    if code is not None:
        return code
    if refused_by_published(common.state_dir()):
        return 1
    problem = default_branch_problem(repo)
    if problem:
        report_repo_problem(repo, problem)
        return 1
    return None


def ship_fix(number: int) -> int:
    """Ship the one ready fix of an item, as `improve ship` ships each, for `improve fix` in a repo on `ship = pr`. The
    caller holds the run lock. Return 0 when the line says it ended as intended, else 1."""
    state = common.state_dir()
    config = loop_config.load(state)
    item = loop_state.item_numbered(loop_state.read_document(state), number)
    repo = next(repo.path for repo in loop_config.repos(loop_config.with_defaults(config))
                if repo.key == item["repo"])
    marketplace = Path(config["marketplace"]) if config.get("marketplace") else None
    signed_in_to_github.cache_clear()
    return 0 if attempt(ship_ready, repo, item["change"]["branch"], marketplace) else 1


def ship(config: dict) -> int:
    """Ship every ready fix. Return 0 when no line failed and every default branch could be told, else non-zero.

    A review imports into the user repos' quarantine refs, so ship refuses while a review holds the run lock,
    saying who holds it (R3-4), and holds the lock itself until it is done. A `cleanup` holding it is waited for
    up to five seconds. Ship sweeps the refs of dismissed items first and last, and once more after it lets go of the
    lock, in case a dismissal came in between (R1-33).
    """
    code = missing_for_ship()
    if code is not None:
        return code

    state = common.state_dir()
    lock = common.acquire_worker_lock_after_cleanup(state, "ship", "user")
    if lock is None:
        print(listing.held_text(state), file=sys.stderr)
        return EXIT_LOCK_HELD
    try:
        reconcile.sweep(state)
        result = ship_all(config)
        reconcile.sweep(state)
    finally:
        common.release_worker_lock(lock)
    if reconcile.has_dismissed_refs(state):
        reconcile.sweep_if_free(state, "user")
    return result


def report_loading_error(error: Exception) -> int:
    """Print a state or config error on one line. An error in what the loop reads is a usage problem for the user to
    fix (exit 2); one in writing it is a failure (exit 1)."""
    code = 1 if isinstance(error, OSError) else EXIT_USAGE
    print(loop_state.sanitize(str(error) if code == EXIT_USAGE else f"improve: {error}"), file=sys.stderr)
    return code


def dispatch(request: cli.Request) -> int:
    """Run a parsed command once the checks that come first have passed."""
    state = common.state_dir()
    refusal = common.temp_state_reason(state, os.environ, tempfile.gettempdir())
    if refusal is not None:
        print(loop_state.sanitize(f"improve: {refusal}; set XDG_STATE_HOME to a directory outside it and reinstall"),
              file=sys.stderr)
        return EXIT_USAGE
    if request.command == "list":
        return commands.list_items(state, request.as_json)
    if request.command == "dry-run":
        return commands.dry_run(state)
    if request.command == "review":
        commands.require_configured(state)
        return runner.review_command(state, request.session)
    if request.command == "auto":
        commands.require_installed(state)
        return runner.auto_command(state)
    if request.command == "pause":
        return commands.pause(state)
    if request.command == "resume":
        return commands.resume(state)
    if request.command in ("timer-on", "timer-off"):
        commands.require_configured(state)
        return timer.timer_on(state) if request.command == "timer-on" else timer.timer_off(state)
    if request.command == "show":
        return commands.show_item(state, request.number, request.as_json, request.detail)
    if request.command == "fix":
        if request.rebase:
            return fix.rebase_command(state, request.number, request.onto, rebase_fix, ship_checks, ship_fix)
        return fix.fix_command(state, request.number, request.instruction, ship_checks, ship_fix)
    if request.command == "dismiss" and request.suggestion is not None:
        return commands.dismiss_suggestion(state, request.number, request.suggestion, request.reason)
    if request.command == "dismiss":
        return commands.dismiss_item(state, request.number, request.reason)
    if request.command == "clear" and request.suggestion is not None:
        return commands.clear_suggestion(state, request.number, request.suggestion)
    if request.command == "clear":
        return commands.clear_items(state, None if request.everything else request.number)
    if request.command == "report":
        return commands.report(state)
    if request.command == "repos":
        return commands.list_repos(state)
    if request.command in ("repos-add", "repos-remove"):
        add = request.command == "repos-add"
        return (commands.add_repo if add else commands.remove_repo)(state, request.path)
    commands.check_state(state)
    return ship(loop_config.load(state))


def main(arguments: list[str]) -> int:
    common.keep_absolute_path_entries()
    code = cli.gate(arguments)
    if code is not None:
        return code
    common.drop_git_variables()
    try:
        return dispatch(cli.parse(arguments))
    except READ_ERRORS as error:
        return report_loading_error(error)


READ_ERRORS = (loop_state.NewerStateError, loop_state.StateFileError, loop_config.ConfigError, OSError)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
