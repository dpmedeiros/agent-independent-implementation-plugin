"""The `improve` command: list the loop's items, show or dismiss one, review sessions, or ship the prepared fixes.

`improve`, `improve show`, `improve dismiss`, `improve clear`, `improve report`, `improve pause`, `improve resume` and
`improve repos` live in loop/commands.py, `improve review` in loop/runner.py, `improve fix` in loop/fix.py and
`improve timer` in loop/timer.py; this module holds `improve ship` and `improve ship <id>`, which push each ready
branch, or the one shown, to its origin and, on GitHub with `gh` signed in, open its pull request, merge it once its
checks allow and, when a marketplace is configured, bump the marketplace entry. It is the only part of the loop that
pushes or calls a GitHub write API. It records each branch's outcome on its item (loop/shiplog.py) before 0.2.81's
cleanup deletes the refs, and stops before it publishes a branch whose item was dismissed.

A fix run's agent commits on auto-improve/* branches in per-run clones, and the run imports the one its note names into
the user repo as a quarantine ref, refs/improvement-loop/quarantine/<repo>/<suffix>. A ready branch is a quarantine ref
ahead of the repo's default branch (common.base_ref) whose branch has no published.json entry. Ship makes, moves and
deletes no local branch of the user's repos. It prepares the quarantine ref in a detached worktree under
<state>/ship-tmp/<run>/, runs the tests there inside the OS sandbox (sandbox-exec with loop/ship-tests.sb on macOS, bwrap on Linux), records a
pending published.json entry and pushes the commit it prepared to the branch on origin.

Two paths follow (H1). On the GitHub path, which needs a github.com origin and a `gh` login, the pending flag is
cleared and a published branch is settled from its pull request's state: an open one is merged once its checks allow,
unless it waits for the user, a merged one gets the marketplace pin and cleanup, and a closed one's quarantine ref is
deleted. The pin is a commit on the marketplace's origin/main, made from git objects without a working tree, so ship
touches none of the marketplace checkout's files, index or branches. On the push path, the entry is marked `push_only`,
the push is the end, and the item is done as `pushed`: the user opens or merges the request on the host. An entry keeps
the path it was made on. Nothing here reads or runs git in a review's run directory.

Every git command runs with repo hooks, fsmonitor and bundle downloads disabled (common.HARDENING), and diffs and logs
use no external diff.
"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT))

from loop import cli  # noqa: E402

if __name__ == "__main__":
    # The checks that come first need only the standard library: a platform without fcntl must reach its refusal.
    EARLY_EXIT = cli.gate(sys.argv[1:])
    if EARLY_EXIT is not None:
        sys.exit(EARLY_EXIT)

from contextlib import contextmanager  # noqa: E402
import difflib  # noqa: E402
import functools  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import secrets  # noqa: E402
import shlex  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
from typing import Callable, Collection, Mapping, NamedTuple  # noqa: E402
from urllib.parse import unquote, urlsplit  # noqa: E402

from loop import (  # noqa: E402
    apply, commands, common, config as loop_config, fix, listing, privacy, reconcile, runner, shiplog,
    state as loop_state, suggestions, timer,
)
from loop.checks import (  # noqa: E402
    DIRECTORY_MODE, PLUGIN, REGULAR_FILE_MODES, ShipFailure, TooLarge, base_of, budget, changed_files, inspect_step,
    inspect_git, is_loop_repo, merge_reason, problem_text, repo_kind, require_no_ci_changes,
    require_private_text_free, require_regular_manifests, run_inspection, run_step, skipped_checks_reason,
    tree_entry_mode,
)
from loop.checks import branch_status  # noqa: E402,F401  (only the tests call it, as improve.branch_status)
from loop.shiplog import Dismissed  # noqa: E402


MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json")
MARKETPLACE_FILE = Path(".claude-plugin") / "marketplace.json"
# The marketplace's branch is `main` whatever its plugins' default branches are (0.5.4's S-4).
MARKETPLACE_BASE = "refs/remotes/origin/main"
VERSION = re.compile(r"\d+(?:\.\d+)*")
VERSION_FIELD = re.compile(r'("version"\s*:\s*")[^"\\]*(")')
NO_TESTS_FOUND = 5
# The count unittest ends a run with: the last line that starts so, at most nine digits (N1).
RAN_TESTS = re.compile(r"^Ran (\d{1,9}) tests? in ", re.MULTILINE)
TEST_TIMEOUT_SECONDS = 1800
# What ship keeps of a test run's standard error, and shows of it when the run failed.
TEST_OUTPUT_KEPT = 64 * 1024
FAILURE_TEXT_SHOWN = 2000
# The setting leaves the rebase to move only the checked-out branch; `-c` works on every git, which `--no-update-refs`
# (git 2.38) doesn't.
REBASE_OPTIONS = ("-c", "rebase.updateRefs=false")
# Each stop is one rebased commit whose only conflicts are manifests; a branch has a handful of commits.
MAX_REBASE_STOPS = 50
SHIP_TOOLS = ("git",)
PR_FIELDS = "number,state,mergeCommit,url,headRefOid,isCrossRepository"
# What N6 of Release 5 reads before a merge, and the words of GitHub's refusal of a field to gh's login (O95).
CHECK_FIELDS = "headRefOid,mergeStateStatus,statusCheckRollup"
FIELD_REFUSED = "Resource not accessible by"
CHECKS_UNREAD = "GitHub's checks can't be read"
# How long after a pull request opened a check is awaited, and for how long one more may start while an Actions
# workflow is active. Ship reads again every CHECKS_POLL_SECONDS, for up to CHECKS_WAIT_SECONDS.
CHECKS_START_SECONDS = 60
CHECKS_WAIT_SECONDS = 60
CHECKS_APPEAR_SECONDS = 3600
CHECKS_POLL_SECONDS = 10
ACTIONS_TIMEOUT_SECONDS = 30
PASSED_CONCLUSIONS = ("SUCCESS", "NEUTRAL", "SKIPPED")
STATUS_OUTCOMES = {"SUCCESS": "passed", "FAILURE": "failed", "ERROR": "failed", "PENDING": "running",
                   "EXPECTED": "running"}
UNREADABLE_CHECK = "a check the loop can't read"
MERGEABLE_STATES = ("CLEAN", "HAS_HOOKS", "UNSTABLE")
BLOCKING_STATES = ("BEHIND", "BLOCKED", "DIRTY", "DRAFT", "UNKNOWN")
NO_CHECK_YET = "no check has appeared on GitHub yet"
WAITS_AN_HOUR = "; from an hour after it opened, ship merges it without one"
# What GitHub's answer about Actions (`actions_state`) adds to a merged line, or to the reason a fix waits.
ACTIONS_MERGES = {"off": "; GitHub Actions is turned off for this repo",
                  "none": "; the repo has no active GitHub Actions workflows"}
ACTIONS_WAITS = {"active": f"{NO_CHECK_YET}, and the repo has active GitHub Actions workflows{WAITS_AN_HOUR}",
                 "unread": f"{NO_CHECK_YET}, and its GitHub Actions workflows can't be read{WAITS_AN_HOUR}"}
NO_CHECK_APPEARED = "; no check appeared on GitHub"
CHECKS_REFUSED = "GitHub didn't let gh's login read its checks"
MERGED_UNCHECKED = "; GitHub didn't let gh's login read the checks, so ship merged without them"
UNREAD_AT_QUESTION = "the pushed commit couldn't be read when ship asked"
UNREAD_COMMIT = "the pushed commit can't be read"
# `improve ship <id>` (N4), and R8-2's lines of Release 8. Each question is asked with ` [y/N]` after it.
ITEM_NEEDS_TERMINAL = "run improve ship {number} in your own terminal; it asks first"
SHIP_QUESTION = (
    "Ship #{number} at {sha}? Ship tests it in a sandbox, pushes it unless origin has it, opens its pull request and "
    "merges it if its checks have passed, and may also merge it when no check appears. A pull request it opens now "
    "merges at once if GitHub doesn't let gh's login read its checks.")
LOOP_FILES_NOTE = "#{number} changes the improvement loop's own files, which merge only on GitHub. "
GITHUB_ONLY_QUESTION = LOOP_FILES_NOTE + (
    "Ship #{number} at {sha}? Ship tests it in a sandbox, pushes it unless origin has it, and opens its pull request.")
OPEN_QUESTION = (
    "Ship #{number} at {sha}? Its pull request is {url}. If it is still open, ship merges it if its checks have "
    "passed, and may also merge it when no check appears.")
OPEN_GITHUB_ONLY_QUESTION = LOOP_FILES_NOTE + (
    "Ship #{number} at {sha}? Its pull request is {url}; ship leaves it for you to merge there.")
PUSH_QUESTION = "Ship #{number} at {sha}? Ship tests it in a sandbox and pushes it to origin."
NOT_SHIPPED = "Cancelled; nothing was shipped."
CHANGED_SINCE_SHOWN = "#{number} changed since it was shown; nothing was shipped"
SAVE_FIRST = ("#{number}: nothing was shipped: an earlier ship may have pushed another version of this fix. Save this "
              "one first: git -C {checkout} branch fix-{number}-{short} {ref}")
SAVE_THEN = ("Then merge or close the earlier one's pull request on GitHub, if there is one, and run improve ship. It "
             "won't ship this version unless the earlier push failed or was cut off, and if you closed the pull "
             "request, it deletes the loop's copy of this version.")
GH_LOGIN_SECONDS = 30
NOT_SIGNED_IN = "gh isn't signed in; run gh auth login, then improve ship"
NO_MARKETPLACE = "no marketplace configured"
PUSHED_TO_ORIGIN = "pushed to origin; merge it there"
PUSHED_NO_LOGIN = "pushed to origin; no gh login, so open the pull request there"
KEPT_AFTER_PUSH = "kept: commits after the pushed one"
# The longest link of the host's reply that ship prints (H13).
LINK_LIMIT = 1000
# The longest title GitHub takes.
TITLE_LIMIT = 256
# One argument holds 128 KiB on Linux, at up to four bytes a character, and GitHub takes 65,536 characters.
BODY_LIMIT = 32_000
EXIT_MISSING_TOOLS = 2
EXIT_USAGE = 2
SHIP_TEST_PROFILE = PLUGIN_ROOT / "loop" / "ship-tests.sb"
EXIT_LOCK_HELD = 3
# What a ship run directory is renamed to when files stay behind, inside <state>/ship-tmp/ (R1-75).
LEFT_BEHIND = "left-behind-"


class Outcome(NamedTuple):
    """How one branch ended: whether that was the intended result, and the line reported for it."""

    intended: bool
    message: str


class ShipTests:
    """What ship's lines about the fix in hand say of its tests (N2): the count of the run this ship made, or of the one
    that pushed the fix when the line settles an entry. It starts at 0 for each fix, so a line that stops the fix before
    its tests says that ship ran none; None means the count isn't known. `run_tests` sets it, and the entries that
    settle a fix set it from their `tests`."""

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


def entry_tests(entry: dict) -> int | None:
    """Return the count of tests an entry of published.json keeps, or None for an entry without one, as an earlier
    version wrote it."""
    count = entry.get("tests")
    return count if isinstance(count, int) and not isinstance(count, bool) and count >= 0 else None


class Shown(NamedTuple):
    """The user's OK to `improve ship <id>`: the item it showed, the commit, where that diff forked from the default
    branch, and whether the question offered no merge (N4, N5). It is stored nowhere."""

    number: int
    sha: str
    fork: str
    github_only: bool = False


class ShownDiffers(Exception):
    """What ship would push or merge isn't the change it showed. The text is the whole line."""


class Verdict(NamedTuple):
    """What N6 found about a pull request: `forbidden`, `moved`, `failed`, `running`, `not-started`, `blocked`, `green`
    or `none`. `name` is the check's name for `failed` and `running`, the merge state for `blocked` (None for one the
    loop doesn't know), the reason it waits for `not-started`, and what the merged line adds for `green` and `none`."""

    kind: str
    name: str | None = None


class TestsFailed(ShipFailure):
    """A test run ended in failure or timed out: the line about it says nothing more of the tests (N2)."""


class PullRequest(NamedTuple):
    state: str
    merge_commit: str | None
    url: str | None
    head_oid: str | None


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
    """Set source.sha on every entry of a marketplace.json text whose source.url names the repo. Return the new text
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
    """Return the marketplace entries whose source.url normalizes to target."""
    plugins = document.get("plugins", []) if isinstance(document, dict) else []
    return [entry for entry in plugins if entry_repo(entry) == target]


def entry_repo(entry: object) -> str | None:
    """Return the normalized repo of a marketplace entry, or None when it has no usable source.url."""
    source = entry.get("source") if isinstance(entry, dict) else None
    url = source.get("url") if isinstance(source, dict) else None
    return common.normalize_repo_url(url) if isinstance(url, str) else None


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
    return unpushed_commits_problem(path) or marketplace_document_problem(path / MARKETPLACE_FILE)


def off_main_problem(path: Path) -> str | None:
    if common.git_output(path, "symbolic-ref", "--quiet", "--short", "HEAD") == "main":
        return None
    return f"the marketplace checkout {path} is not on branch main"


def unpushed_commits_problem(path: Path) -> str | None:
    fetched = common.git(path, "fetch", "--quiet", "--no-recurse-submodules", "origin")
    if fetched.returncode != 0:
        return f"git fetch origin failed in {path}: {problem_text(fetched)}"
    ahead = common.git_output(path, "rev-list", "--count", f"{MARKETPLACE_BASE}..refs/heads/main")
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
    try:
        result = subprocess.run(
            ["gh", command, subcommand, "--repo", github_repo(repo), *arguments], cwd=repo, capture_output=True,
            text=True, errors="replace", stdin=subprocess.DEVNULL, check=False,
        )
    except OSError as error:  # gh was removed, or can't be run, since ship asked for its login.
        raise ShipFailure(f"{failure}: {error}") from error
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
                       document.get("headRefOid") or None)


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


def rebase_onto_base(checkout: Path, base: str, plugin: bool) -> None:
    """Rebase the checked-out branch onto the base. In a `plugin` repo, conflicts that touch only the manifests are
    resolved.

    A manifest conflict means the default branch released a version meanwhile, so the branch takes its manifest at the
    next patch version. Any other failure aborts the rebase and raises ShipFailure with git's message.
    """
    # Merges are dropped, whatever rebase.rebaseMerges says, so the pushed branch is the linear history that was scanned
    # and tested (R1-58). No other branch moves, whatever rebase.updateRefs says: a fix built on the user's own branch
    # would otherwise take that branch along (R1-65).
    result = common.git(checkout, *REBASE_OPTIONS, "rebase", "--quiet", "--no-rebase-merges", base)
    try:
        for _ in range(MAX_REBASE_STOPS):
            if result.returncode == 0:
                return
            resolve_manifest_conflicts(checkout, result, base, plugin)
            # Git skips the editor for ":" without running a program, so no `true` binary is needed on PATH.
            result = common.git(checkout, *REBASE_OPTIONS, "rebase", "--continue", env={"GIT_EDITOR": ":"})
        raise ShipFailure(f"rebase onto {default_branch(base)} stopped more than {MAX_REBASE_STOPS} times")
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
        raise ShipFailure(f"rebase onto {default_branch(base)} failed{listing}; rebase aborted: {message}")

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
    """Commit the next patch over the base when the rebased branch's agreed version isn't above it.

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
    run_step(checkout, "commit", "--quiet", "-m", f"Bump version to {version}", failure="could not commit the bump")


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


def prepare_branch(repo: Path, branch: str, quarantined: str,
                   shown: Shown | None = None) -> tuple[str, int | None]:
    """Rebase the quarantined commit onto the default branch, settle its version, check the manifests and run the tests.
    Return the prepared commit, read before the tests run, so a commit they make is never pushed, and the count of
    tests that `run_tests` gives. Raise ShipFailure when
    the default branch already holds the change (H5). Only a `plugin` repo, judged at the base, has its manifests
    checked and its version raised (K8). With the user's OK, the rebased change must be the shown one, before ship
    adds its own edit."""
    run_step(repo, "fetch", "--quiet", "--no-recurse-submodules", "origin",
             failure="git fetch origin failed")
    base = base_of(repo)
    plugin = repo_kind(repo, base) == PLUGIN
    with ship_worktree(repo, quarantined) as run:
        rebase_onto_base(run.worktree, base, plugin)
        if not change_is_left(run.worktree, base, quarantined):
            raise ShipFailure(no_change_left(repo, branch, base))
        if shown is not None:
            require_shown(run.worktree, shown, "HEAD")
        if plugin:
            require_regular_manifests(run.worktree, "HEAD")
            raise_version_if_needed(run.worktree, base)
            error = check_manifests(run.worktree, base)
            if error:
                raise ShipFailure(f"manifest check failed: {error}")
        prepared = run_step(run.worktree, "rev-parse", "HEAD", failure="could not read the prepared commit")
        tests = run_tests(run)
    return prepared, tests


def changed_lines(checkout: Path, old: str, new: str, apart: list[str]) -> list[bytes]:
    """Return what the change from old to new does, outside the paths in `apart`: each file's paths and modes and its
    removed and added lines, without line numbers, context, object ids or a rename's similarity."""
    excluded = [f":(exclude,top,literal){path}" for path in apart]
    result = inspect_git(checkout, *common.inspection_options(
        "diff", "--text", "-M", "--unified=0", "--inter-hunk-context=0", old, new, "--", ":(top)", *excluded))
    if result.returncode != 0:
        raise ShipFailure(f"could not read the change: {problem_text(common.as_text(result))}")
    unstable = (b"@@", b"similarity index ", b"dissimilarity index ")
    return [b" ".join([b"index", *line.split(b" ")[2:]]) if line.startswith(b"index ") else line
            for line in result.stdout.split(b"\n") if not line.startswith(unstable)]


def manifest_change(checkout: Path, old: str, new: str, path: str) -> tuple:
    """Return a manifest's change from old to new with the version value ship writes left out: its two modes, and its
    removed and added lines."""
    modes = tree_entry_mode(checkout, old, path), tree_entry_mode(checkout, new, path)
    before, after = (manifest_with_version(committed_text(checkout, ref, path), "0").split("\n") if mode else []
                     for ref, mode in zip((old, new), modes))
    lines = difflib.unified_diff(before, after, n=0, lineterm="")
    return (*modes, [line for line in list(lines)[2:] if not line.startswith("@@")])


def require_shown(checkout: Path, shown: Shown, candidate: str) -> None:
    """Raise ShownDiffers unless `candidate` changes the default branch as the shown commit did: the same files, modes
    and renames, and the same removed and added lines per file. A manifest of a `plugin` repo that holds the next patch
    version, which ship writes, is compared without its version value. A read that fails raises: it is never "the
    same"."""
    fork = inspect_step(checkout, "merge-base", base_of(checkout), candidate, failure="could not find the merge base")
    versioned = []
    if repo_kind(checkout, fork) == PLUGIN:
        version = base_manifest_version(checkout, fork)
        if version is not None and parse_version(version) is not None:
            versioned = [path for path in MANIFESTS
                         if manifest_version(checkout, candidate, path) == next_patch(version)]
    seen, made = ((changed_lines(checkout, old, new, versioned),
                   [manifest_change(checkout, old, new, path) for path in versioned])
                  for old, new in ((shown.fork, shown.sha), (fork, candidate)))
    if seen != made:
        raise ShownDiffers(f"#{shown.number} would ship a change that differs from the one shown; nothing was shipped")


def change_is_left(checkout: Path, base: str, imported: str) -> bool:
    """Tell whether the rebased branch still holds a change that is more than the manifests' `version` values, unless
    the imported fix is itself only that: a fix that only bumps the version is an allowed kind (O8). None is left when
    the branch has the same files as the base, however many commits it holds, as when the fix was cherry-picked onto
    the default branch (H5). A base without a manifest has none to differ in its `version`, so in another kind of repo
    any difference from the base is a change (K8). Nothing is committed here."""
    trees = inspect_step(checkout, "rev-parse", f"{base}^{{tree}}", "HEAD^{tree}", failure="could not read the branch")
    if len(set(trees.split())) == 1:
        return False
    if not only_versions_differ(checkout, base, "HEAD"):
        return True
    fork = inspect_step(checkout, "merge-base", base, imported, failure="could not find the merge base")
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


def rerun_published_tests(repo: Path, sha: str) -> int | None:
    """Rerun the tests on a commit an earlier ship pushed, in a detached ship worktree, and return their count."""
    with ship_worktree(repo, sha) as run:
        return run_tests(run)


# Publishing


def prepare_commit(repo: Path, branch: str, quarantined: str,
                   shown: Shown | None = None) -> tuple[str, str, int | None]:
    """Return the quarantine tip, the commit prepared from it and the count of tests ship ran on it. With the user's OK,
    a tip other than the one shown is refused (N5)."""
    imported = run_step(repo, "rev-parse", "--verify", quarantined, failure="could not read the quarantine ref")
    if shown is not None and imported != shown.sha:
        raise ShipFailure(f"#{shown.number} changed since it was shown")
    return (imported, *prepare_branch(repo, branch, imported, shown))


def require_pushable(repo: Path, branch: str, prepared: str, published: str = shiplog.NOTHING_PUBLISHED) -> None:
    """Scan the commit for private text and for CI and git configuration, then stop for a dismissal, saying what had
    been published: the last steps before a commit is pushed, the first time or again."""
    require_private_text_free(repo, branch, prepared)
    require_no_ci_changes(repo, prepared)
    shiplog.stop_if_dismissed(repo, branch, published)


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


def import_and_prepare(repo: Path, branch: str, quarantined: str,
                       shown: Shown | None = None) -> tuple[str, str | None, int | None]:
    """Prepare the commit of the quarantine ref, scan the result and push it to the branch on origin, on the GitHub
    path.

    Return the pushed commit, its manual-merge reason and the count of tests ship ran. Before the push, published.json
    gets a pending entry for the commit being pushed; after it, the pending flag is cleared. A failed push removes the
    entry, so the next ship finds the branch ready again.
    """
    imported, prepared, tests = prepare_commit(repo, branch, quarantined, shown)
    reason = merge_reason(repo, prepared)
    require_pushable(repo, branch, prepared)
    record_published(repo, branch, prepared, imported, pending=True, tests=tests)
    try:
        push_branch(repo, branch, prepared)
    except Exception:
        forget_published(repo, branch)
        raise
    record_published(repo, branch, prepared, imported, tests=tests)
    return prepared, reason, tests


def push_ready(repo: Path, branch: str, quarantined: str, shown: Shown | None = None) -> Outcome:
    """Prepare and push a quarantined branch on the push path (H3), and finish its item.

    The pending entry is written before the push and kept when it fails: the commit may have reached an origin, so
    the next ship pushes the same one (H4).
    """
    shiplog.stop_if_dismissed(repo, branch)
    imported, prepared, tests = prepare_commit(repo, branch, quarantined, shown)
    require_pushable(repo, branch, prepared)
    record_published(repo, branch, prepared, imported, pending=True, push_only=True, tests=tests)
    reply = push_branch(repo, branch, prepared)
    record_published(repo, branch, prepared, imported, push_only=True, tests=tests)
    return finish_pushed(repo, branch, reply)


def published_for_update(state: Path) -> dict[str, dict]:
    """Return published.json's entries for a change to them, raising ShipFailure when the file doesn't parse: the
    entries it holds would be lost by writing it from nothing (R1-39)."""
    entries = common.published_state(state)
    if entries is None:
        raise ShipFailure(f"{state / 'published.json'} does not parse; fix or move it away")
    return entries


def record_published(repo: Path, branch: str, pushed: str, imported: str | None, pending: bool = False,
                     push_only: bool = False, tests: int | None = None) -> None:
    """Record the branch in published.json with the sha pushed, or about to be pushed, and the quarantine tip it
    came from. A `push_only` entry is of the push path: no pull request is ever opened for it. `tests` is the count of
    tests ship ran on the commit (N1), kept as `tests`; None, a count not known, leaves it out, as an entry of an
    earlier version has none. A rewrite of the entry of the same pushed commit keeps its `tests` and `unattended`
    (N7)."""
    state = common.state_dir()
    entries = published_for_update(state)
    entry = {"repo": str(repo), "branch": branch, "pushed_sha": pushed}
    earlier = entries.get(common.published_key(repo, branch), {})
    if earlier.get("pushed_sha") == pushed:
        entry.update({name: earlier[name] for name in ("unattended", "tests") if name in earlier})
    if imported:
        entry["imported_sha"] = imported
    if pending:
        entry["pending"] = True
    if push_only:
        entry["push_only"] = True
    if tests is not None:
        entry["tests"] = tests
    entries[common.published_key(repo, branch)] = entry
    common.write_published(state, entries)


def forget_published(repo: Path, branch: str) -> None:
    state = common.state_dir()
    entries = published_for_update(state)
    if entries.pop(common.published_key(repo, branch), None) is not None:
        common.write_published(state, entries)


def published_entry(repo: Path, branch: str) -> dict:
    return common.read_published(common.state_dir()).get(common.published_key(repo, branch), {})


def tests_line(tests: int | None) -> str:
    """Return the line that ends a pull request's body (N2): what ship observed of its own run of the tests."""
    if tests is None:
        return "Tests: ship ran the repo's tests in the improvement loop's sandbox, and has no count."
    if tests == 0:
        return "Tests: ship ran none."
    return f"Tests: ship ran {tests} in the improvement loop's sandbox, and none failed."


def open_pull_request(repo: Path, branch: str, pushed: str, tests: int | None) -> str:
    """Open the branch's pull request with the subject and body of the fix's first commit, the oldest of the pushed
    commits that the default branch lacks, which are the ones the privacy scan read. The body is cut at BODY_LIMIT, and
    a blank line and the `Tests:` line for `tests` follow it. `--base=<name>` names the base in one argument, so a name
    that starts with a dash is no option of gh's."""
    base = base_of(repo)
    messages = run_inspection(repo, "log", "--reverse", "--topo-order", "--format=%s%x00%b%x00", f"{base}..{pushed}",
                              failure="could not read the commit message")
    if not messages:
        raise ShipFailure(f"{pushed} is already on {default_branch(base)}; there is nothing to open")
    title, body = messages.split("\0")[:2]
    body = body[:BODY_LIMIT].rstrip()
    body = f"{body}\n\n{tests_line(tests)}" if body else tests_line(tests)
    return run_gh(repo, "pr", "create", "--title", title[:TITLE_LIMIT], "--body", body,
                  f"--base={base.removeprefix(common.ORIGIN_REFS)}", "--head", branch, failure="gh pr create failed")


def merge_pull_request(repo: Path, branch: str, url: str | None, sha: str) -> PullRequest:
    """Squash-merge the branch's pull request and return it as merged, or raise ShipFailure when it isn't merged.
    GitHub refuses the merge when the pull request's head isn't `sha`.

    gh can exit non-zero after merging, for example while tidying up local branches, so the state gh reports
    afterwards decides.
    """
    try:
        run_gh(repo, "pr", "merge", url or branch, "--squash", "--match-head-commit", sha,
               failure="gh pr merge failed")
        detail = "the pull request is not merged"
    except ShipFailure as failure:
        detail = str(failure)
    merged = next(iter(pull_requests(repo, branch)), None)
    if merged is None or merged.state != "MERGED":
        raise ShipFailure(f"{detail}; branch kept")
    if not merged.merge_commit:
        raise ShipFailure("merged, but gh reported no merge commit; marketplace not bumped; run improve ship again")
    return merged


# Before a merge (N6 and O69 of Release 5)


def read_checks(repo: Path, url: str) -> dict | None:
    """Return gh's answer about a pull request's head, merge state and checks, or None when GitHub refuses gh's login
    one of these fields (O95). Any other failure, and an answer that isn't a JSON object, raises ShipFailure."""
    merge_there = f"merge {url} on GitHub, or run improve ship again"
    try:
        output = run_gh(repo, "pr", "view", url, "--json", CHECK_FIELDS, failure=CHECKS_UNREAD)
    except ShipFailure as failure:
        if FIELD_REFUSED in str(failure):
            return None
        raise ShipFailure(f"{failure}; {merge_there}") from failure
    try:
        document = json.loads(output)
    except common.JSON_ERRORS as error:
        raise ShipFailure(f"{CHECKS_UNREAD}: gh printed unreadable JSON: {error}; {merge_there}") from error
    if not isinstance(document, dict):
        raise ShipFailure(f"{CHECKS_UNREAD}: gh did not print a JSON object; {merge_there}")
    return document


def check_of(entry: object) -> tuple[str, str]:
    """Return what one entry of statusCheckRollup says, `passed`, `failed` or `running`, and the check's name. An entry
    of another shape counts as running."""
    kind = entry.get("__typename") if isinstance(entry, dict) else None
    outcome, name = None, None
    if kind == "CheckRun":
        name = entry.get("name")
        passed = entry.get("conclusion") in PASSED_CONCLUSIONS
        outcome = ("passed" if passed else "failed") if entry.get("status") == "COMPLETED" else "running"
    elif kind == "StatusContext":
        name, status = entry.get("context"), entry.get("state")
        outcome = STATUS_OUTCOMES.get(status) if isinstance(status, str) else None
    if outcome is None:
        return "running", UNREADABLE_CHECK
    return outcome, loop_state.sanitize(name) if isinstance(name, str) and name else UNREADABLE_CHECK


def checks_problem(document: dict, sha: str) -> Verdict | None:
    """Return the first of `moved`, `failed` and `running` that the answer gives, or None."""
    if document.get("headRefOid") != sha:
        return Verdict("moved")
    rollup = document.get("statusCheckRollup", "")
    if rollup is None:
        return None
    found = [check_of(entry) for entry in rollup] if isinstance(rollup, list) else [("running", UNREADABLE_CHECK)]
    for kind in ("failed", "running"):
        name = next((name for outcome, name in found if outcome == kind), None)
        if name is not None:
            return Verdict(kind, name)
    return None


def read_api(repo: Path, path: str) -> dict:
    """Return GitHub's JSON object for an API path, or an empty one when it can't be read, however that fails: nothing
    is printed (O69)."""
    try:
        result = subprocess.run(["gh", "api", "--hostname", "github.com", path], cwd=repo, capture_output=True,
                                stdin=subprocess.DEVNULL, timeout=ACTIONS_TIMEOUT_SECONDS, check=False)
        answer = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, *common.JSON_ERRORS):
        return {}
    return answer if isinstance(answer, dict) else {}


def actions_state(repo: Path) -> str:
    """Return what GitHub says about Actions in the repo: `off`, `none` (no active workflow), `active` or `unread`. The
    permissions are read first, because GitHub lists a workflow as active also while Actions is off (O69)."""
    path = f"repos/{github_repo(repo)}/actions"
    if read_api(repo, f"{path}/permissions").get("enabled") is False:
        return "off"
    listed = read_api(repo, f"{path}/workflows?per_page=100")
    workflows = listed.get("workflows")
    if not isinstance(workflows, list) or not all(isinstance(each, dict) and isinstance(each.get("state"), str)
                                                  for each in workflows):
        return "unread"
    if any(each["state"] == "active" for each in workflows):
        return "active"
    return "none" if listed.get("total_count") == len(workflows) else "unread"


def pull_request_verdict(repo: Path, url: str, sha: str, opened_at: float | None, start: int, wait: int) -> Verdict:
    """Read a pull request's head, checks and merge state and say whether `sha` may merge (N6). With no check, it waits
    until `start` seconds after `opened_at` (now without one), and up to CHECKS_APPEAR_SECONDS while an Actions workflow
    may still start. While none has appeared, or GitHub hasn't worked out the merge state, it reads again for up to
    `wait` seconds. GitHub is asked about Actions at most once."""
    opened_at = loop_state.ship_time() if opened_at is None else opened_at
    waited, actions = 0, None
    while True:
        document = read_checks(repo, url)
        if document is None:
            return Verdict("forbidden")
        verdict, note = checks_problem(document, sha), ""
        appeared = bool(document.get("statusCheckRollup"))
        if verdict is None and not appeared:
            age = loop_state.ship_time() - opened_at
            if age >= CHECKS_APPEAR_SECONDS:
                note = NO_CHECK_APPEARED
            elif age < start:
                verdict = Verdict("not-started", NO_CHECK_YET)
            else:
                actions = actions or actions_state(repo)
                note = ACTIONS_MERGES.get(actions, "")
                verdict = None if note else Verdict("not-started", ACTIONS_WAITS[actions])
        state = document.get("mergeStateStatus")
        if verdict is None and state not in MERGEABLE_STATES:
            verdict = Verdict("blocked", state if state in BLOCKING_STATES else None)
        if verdict is None:
            return Verdict("green" if appeared else "none", note)
        if waited >= wait or not (verdict.kind == "not-started" or verdict == Verdict("blocked", "UNKNOWN")):
            return verdict
        loop_state.ship_wait(CHECKS_POLL_SECONDS)
        waited += CHECKS_POLL_SECONDS


def ship_to_marketplace(marketplace: Path, repo: Path, sha: str) -> str:
    """Point the marketplace entries for the repo at the merge commit, on the marketplace's origin/main. Return a
    summary.

    The pin is made without a working tree. The checkout's files, index and branches stay as they are, so it is behind
    origin/main until the user pulls.
    """
    run_step(marketplace, "fetch", "--quiet", "--no-recurse-submodules", "origin",
             failure="marketplace git fetch failed")
    # Read once: the catalog and the pin's parent are of one commit, whatever moves the ref meanwhile.
    base = object_id(marketplace, "rev-parse", "--verify", f"{MARKETPLACE_BASE}^{{commit}}",
                     failure="could not read the marketplace's origin/main")
    return pin_entries(marketplace, base, repo, sha)


def pin_entries(marketplace: Path, base: str, repo: Path, sha: str) -> str:
    """Change the matching entries of the catalog at the marketplace commit `base`, and publish that. Return a summary.

    An entry whose sha already descends from the merge commit is left as it is and counts as pinned.
    """
    repo_url = run_step(repo, "remote", "get-url", "origin", failure="could not read the origin URL")
    target = common.normalize_repo_url(repo_url)
    text, trees = catalog_at(marketplace, base)
    entries = matching_entries(json.loads(text), target) if target else []
    if not entries:
        name = target.removeprefix("github.com/") if target else "origin"
        return f"no marketplace entry matches {name}; marketplace not bumped"

    run_step(repo, "fetch", "--quiet", "--no-recurse-submodules", "origin",
             failure="git fetch origin failed")
    forward, included = split_by_ancestry(repo, entries, sha)
    notes = [f"marketplace already includes {sha[:12]} ({entry.get('name')})" for entry in included]
    new_text, names = bump_marketplace(text, repo_url, sha, keep={entry["source"]["sha"] for entry in included})
    if not names:
        return "; ".join(notes)
    if new_text == text:
        return "; ".join([*notes, f"marketplace already points at {sha}"])

    message = f"Ship {', '.join(names)} {version_at(repo, sha)}"
    publish_marketplace(marketplace, base, trees, new_text, message)
    return "; ".join([*notes, f"marketplace committed and pushed: {message}"])


def catalog_at(checkout: Path, commit: str) -> tuple[str, tuple[dict, dict]]:
    """Return the text of marketplace.json in a commit, and the entries of the root tree and of the tree that holds it.

    The file is read from git's objects, so no link is followed and no filter runs. Raise ShipFailure unless it is a
    regular file in a directory, and UTF-8 text.
    """
    folder_name, file_name = (os.fsencode(part) for part in MARKETPLACE_FILE.parts)
    root = tree_entries(checkout, commit)
    folder = tree_entries(checkout, catalog_object(root, folder_name, (DIRECTORY_MODE,)))
    blob = catalog_object(folder, file_name, REGULAR_FILE_MODES)

    data = read_git(checkout, "cat-file", "blob", blob, failure=f"could not read {MARKETPLACE_FILE}")
    try:
        return data.decode("utf-8"), (root, folder)
    except UnicodeDecodeError as error:
        raise ShipFailure(f"{MARKETPLACE_FILE} on the marketplace's origin/main is not UTF-8: {error}") from error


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
        raise ShipFailure(f"{MARKETPLACE_FILE} is not a regular file on the marketplace's origin/main")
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
    folder_name, file_name = (os.fsencode(part) for part in MARKETPLACE_FILE.parts)
    blob = object_id(checkout, "hash-object", "-w", "--stdin", stdin=text.encode("utf-8"),
                     failure="marketplace commit failed")
    tree = tree_with(checkout, root, folder_name, tree_with(checkout, folder, file_name, blob))
    commit = object_id(checkout, "commit-tree", *signing_options(checkout), "-p", base, "-m", message, tree,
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


def signing_options(checkout: Path) -> tuple[str, ...]:
    """Return commit-tree's option for the checkout's commit.gpgSign, which it doesn't read itself. Raise ShipFailure
    for a value git can't read, rather than make an unsigned commit."""
    value = read_git(checkout, "config", "--type=bool", "--default=false", "--get", "commit.gpgSign",
                     failure="marketplace commit failed")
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


def clean_up(repo: Path, branch: str) -> str | None:
    """Delete the branch's quarantine ref, then its published.json entry. Return a problem to report, or None.

    While the quarantine ref exists, the entry keeps the branch from counting as ready again.
    """
    quarantined = common.quarantine_ref(repo, branch)
    if common.git_output(repo, "rev-parse", "--verify", "--quiet", quarantined) is not None:
        deleted = common.git(repo, "update-ref", "--no-deref", "-d", quarantined)
        if deleted.returncode != 0:
            return f"could not delete {quarantined}: {problem_text(deleted)}"
    forget_published(repo, branch)
    return None


def quarantine_tip(repo: Path, branch: str) -> str | None:
    return common.git_output(repo, "rev-parse", "--verify", "--quiet", common.quarantine_ref(repo, branch))


def imported_sha(repo: Path, branch: str, pull_request: PullRequest) -> str | None:
    """Return the quarantine tip the published branch was prepared from, or the pull request's head when
    unrecorded."""
    return published_entry(repo, branch).get("imported_sha") or pull_request.head_oid


def finish_merged(repo: Path, branch: str, marketplace: Path | None, merged: PullRequest) -> Outcome:
    """Pin the marketplace to a merged pull request, then delete the branch on the origin and its quarantine ref.

    When the pin fails, the published.json entry is kept, so a re-run finds the merged pull request and retries it.
    A failed origin deletion is only reported. The quarantine ref is deleted only when its tip is still the one that
    was published; otherwise it holds later work from the agent, so it is kept and the outcome is unintended, as is a
    failed cleanup.
    """
    shiplog.merged(repo, branch, merged.merge_commit, merged.url)
    try:
        summary = NO_MARKETPLACE if marketplace is None else ship_to_marketplace(marketplace, repo, merged.merge_commit)
    except (ShipFailure, OSError, *common.JSON_ERRORS) as failure:
        raise ShipFailure(f"merged; marketplace bump failed (sha {merged.merge_commit}): {failure}") from failure

    notes = [f"merged {merged.url}", summary]
    remote_problem = delete_remote_branch(repo, branch)
    if remote_problem:
        notes.append(remote_problem)
    tip = quarantine_tip(repo, branch)
    kept = tip is not None and tip != imported_sha(repo, branch, merged)
    shiplog.pinned(repo, branch, tip if kept else None)
    if kept:
        return Outcome(False, "; ".join([*notes, "kept: local commits after the merged PR"]))
    return cleaned_up(repo, branch, notes)


def cleaned_up(repo: Path, branch: str, notes: list[str]) -> Outcome:
    """Delete the branch's quarantine ref and entry, and end with these notes: unintended when that failed."""
    problem = clean_up(repo, branch)
    return Outcome(problem is None, "; ".join([*notes, problem] if problem else notes))


def finish_pushed(repo: Path, branch: str, reply: str | None) -> Outcome:
    """End a branch of the push path once its commit is on origin (H3): the item is done as `pushed`, and the quarantine
    ref and the entry go as after a merge, only while the ref is still at the commit the push was made from. Otherwise
    both stay and the item waits at the ref's new commit. `reply` is the host's reply to the push, or None when this
    ship made none."""
    tip = quarantine_tip(repo, branch)
    kept = tip is not None and tip != published_entry(repo, branch).get("imported_sha")
    shiplog.pushed(repo, branch, tip if kept else None)
    notes = [pushed_message(repo, branch, reply)]
    if kept:
        return Outcome(False, "; ".join([*notes, KEPT_AFTER_PUSH]))
    return cleaned_up(repo, branch, notes)


def pushed_message(repo: Path, branch: str, reply: str | None) -> str:
    """Say where the user goes on, with the host's link when its reply gave one."""
    line = PUSHED_NO_LOGIN if origin_on_github(repo) and not signed_in_to_github() else PUSHED_TO_ORIGIN
    link = host_link(reply or "", branch)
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


def turned_down_skip(repo: Path, branch: str, shown: Shown | None) -> Outcome | None:
    """Return the skip of a ready fix the separate review asked changes for, or None. The user's OK (`shown`) ships
    it (N7)."""
    if shown is not None or not (number := shiplog.turned_down(repo, branch)):
        return None
    return Outcome(True, f"skipped: the separate review asked for changes; see improve show {number}, then improve ship "
                         f"{number}")


def ship_ready(repo: Path, branch: str, marketplace: Path | None, shown: Shown | None = None) -> Outcome:
    """Ship a quarantined branch: scan it, then on the push path prepare and push it, or on the GitHub path check it
    has no PR, prepare and push it with a pending published.json entry, open its pull request and maybe merge it. The
    scan and the block on CI and git configuration come before any gh call names the branch and before any checkout,
    and the block is checked again on the rebased branch before it is pushed."""
    ShipTests.begin()
    quarantined = common.quarantine_ref(repo, branch)
    require_private_text_free(repo, branch, quarantined)
    require_no_ci_changes(repo, quarantined)
    if repo_kind(repo, base_of(repo)) == PLUGIN:
        require_regular_manifests(repo, quarantined)
    if skipped := turned_down_skip(repo, branch, shown):
        return skipped
    if not takes_github_path(repo):
        return push_ready(repo, branch, quarantined, shown)

    existing = pull_requests(repo, branch)
    if existing:
        raise ShipFailure(f"unexpected existing PR for an unpublished branch: {existing[0].url}")

    shiplog.stop_if_dismissed(repo, branch)
    pushed, reason, tests = import_and_prepare(repo, branch, quarantined, shown)
    shiplog.stop_if_dismissed(repo, branch, shiplog.PUSHED)
    url = open_pull_request(repo, branch, pushed, tests)
    shiplog.pull_request_opened(repo, branch, url)
    return settle_open_pull_request(repo, branch, marketplace, url, pushed, reason, shown, opened_now=True)


def ship_item_command(repo: Path, branch: str) -> str:
    """Return the command that ships the branch's fix alone, as a line names it."""
    number = shiplog.item_number(repo, branch)
    return f"improve ship {number}" if number else "improve ship with its id, which improve lists"


def is_sha(value: object) -> bool:
    return isinstance(value, str) and loop_state.SAFE_SHA.fullmatch(value) is not None


def is_github_only(repo: Path, sha: object) -> bool:
    """Tell whether only GitHub merges the change from the default branch to `sha`, because it touches this plugin's own
    loop files. It is read from the commit, never from a stored check, and one that can't be read counts as one (N5)."""
    if not is_sha(sha):
        return True
    try:
        with budget(fetch_missing=True):
            base = inspect_step(repo, "merge-base", base_of(repo), sha, failure="could not find the merge base")
            return privacy.touches_loop_files(changed_files(repo, base, sha)) and is_loop_repo(repo, base)
    except (ShipFailure, TooLarge):
        return True


def pushed_commit_reason(repo: Path, sha: object) -> str | None:
    """Return the manual-merge reason of the commit ship pushed, as published.json records it, or None (N7). One that
    isn't recorded or can't be read gets UNREAD_COMMIT: a failed read is never taken for no reason."""
    if not is_sha(sha):
        return UNREAD_COMMIT
    try:
        return merge_reason(repo, sha)
    except (ShipFailure, TooLarge):
        return UNREAD_COMMIT


def stopping_reason(repo: Path, sha: object, shown: Shown | None, reason: str | None) -> str | None:
    """Return the manual-merge reason that stops this ship's merge, or None. Without the user's OK every reason does.
    With it, only that of a commit that can't be read or that merges only on GitHub (N5)."""
    if shown is None or reason == UNREAD_COMMIT:
        return reason
    if is_github_only(repo, sha):
        return reason or UNREAD_COMMIT
    # The question said ship leaves the pull request, whatever could be read since.
    return (reason or UNREAD_AT_QUESTION) if shown.github_only else None


def settle_open_pull_request(repo: Path, branch: str, marketplace: Path | None, url: str, sha: object,
                             reason: str | None, shown: Shown | None, opened_now: bool, later: str = "") -> Outcome:
    """Leave an open pull request for the user and say why, or merge it once its checks allow (N5 to N7). `reason` is
    the manual-merge reason of `sha`, `opened_now` whether this ship opened the pull request, and `later` what a line
    that leaves it open says of commits that weren't pushed."""
    if shown is None and published_entry(repo, branch).get("unattended"):
        command = ship_item_command(repo, branch)
        return Outcome(True, f"pull request open: {url}; read it, then merge it there or run {command}{later}")
    reason = stopping_reason(repo, sha, shown, reason)
    if reason:
        ending = "; the change needs a manual merge" if opened_now else later
        return Outcome(True, f"{awaiting_manual_merge_message(url, reason)}{ending}")
    if shown is not None:
        require_shown(repo, shown, sha)
    return merge_and_finish(repo, branch, marketplace, url, sha, opened_now, later)


def merge_and_finish(repo: Path, branch: str, marketplace: Path | None, url: str, sha: str, opened_now: bool,
                     later: str) -> Outcome:
    """Merge the branch's pull request at `sha` and settle the marketplace, once N6 allows it, unless the item was
    dismissed before the merge, or its state can't be read (R1-32). When GitHub doesn't let gh's login read the checks,
    only a pull request this ship opened merges (O95).

    A dismissal stops the merge but not what follows it: a merged fix with no pin would fail again on every later
    `improve ship`.
    """
    verdict = pull_request_verdict(repo, url, sha, shiplog.opened_at(repo, branch, url), CHECKS_START_SECONDS,
                                   CHECKS_WAIT_SECONDS)
    forbidden = verdict.kind == "forbidden"
    if forbidden and not opened_now:
        return Outcome(True, f"{awaiting_manual_merge_message(url, CHECKS_REFUSED)}{later}")
    if not forbidden and verdict.kind not in ("green", "none"):
        return left_open(repo, branch, url, sha, verdict, later)
    if shiplog.is_dismissed(repo, branch, shiplog.PULL_REQUEST_OPEN):
        shipping = " while it shipped" if opened_now else ""
        return Outcome(True, f"dismissed{shipping}; the pull request stays open: {url}")

    note = MERGED_UNCHECKED if forbidden else verdict.name
    merged = merge_pull_request(repo, branch, url, sha)
    try:
        outcome = finish_merged(repo, branch, marketplace, merged)
    except ShipFailure as failure:
        raise ShipFailure(f"{failure}{note}") from failure  # Merged all the same, so the line still says how.
    return outcome._replace(message=f"{outcome.message}{note}")


def left_open(repo: Path, branch: str, url: str, sha: str, verdict: Verdict, later: str) -> Outcome:
    """Record why a pull request waits for its checks or for GitHub, and say it (N6). Its entry stays, so a later ship
    settles it."""
    kind, name = verdict
    if kind in ("moved", "blocked"):
        if kind == "moved":
            detail = f"its head on GitHub isn't {sha[:12]}"
        elif name:
            detail = f"GitHub reports the pull request as {name.lower()}"
        else:
            detail = "GitHub gives no merge state the loop knows"
        shiplog.waits(repo, branch, "github-blocked")
        return Outcome(True, f"{awaiting_manual_merge_message(url, detail)}{later}")

    detail = {"failed": f"{name} failed", "running": f"{name} is still running"}.get(kind, name)
    shiplog.waits(repo, branch, "checks-failed" if kind == "failed" else "waiting-for-checks")
    command = ship_item_command(repo, branch)
    return Outcome(True, f"awaiting checks: {url}; {detail}; run {command} once they pass{later}")


def ship_published(repo: Path, branch: str, marketplace: Path | None, shown: Shown | None = None) -> Outcome:
    """Settle a branch an earlier ship pushed, or was pushing, by the path its entry records (H4). An entry of the
    GitHub path is settled from its newest pull request's state, and never pushes the branch; without a `gh` login it
    fails and changes nothing."""
    entry = published_entry(repo, branch)
    ShipTests.begin(entry_tests(entry))
    if entry.get("push_only"):
        return settle_pushed(repo, branch, marketplace, entry, shown)
    if not signed_in_to_github():
        raise ShipFailure(NOT_SIGNED_IN)

    pull_request = next(iter(pull_requests(repo, branch)), None)
    if pull_request is None:
        return ship_published_without_pr(repo, branch, marketplace, shown)
    if pull_request.state == "OPEN":
        if pull_request.url:
            shiplog.pull_request_opened(repo, branch, pull_request.url)
        note = unpushed_note(repo, branch, imported_sha(repo, branch, pull_request))
        sha = entry.get("pushed_sha")
        return settle_open_pull_request(repo, branch, marketplace, pull_request.url, sha,
                                        pushed_commit_reason(repo, sha), shown, opened_now=False, later=note)
    if pull_request.state == "CLOSED":
        return closed_outcome(repo, branch)
    if pull_request.state == "MERGED" and pull_request.merge_commit:
        return finish_merged(repo, branch, marketplace, pull_request)
    raise ShipFailure(f"pull request {pull_request.url} is in an unexpected state: {pull_request.state}")


def settle_pushed(repo: Path, branch: str, marketplace: Path | None, entry: dict,
                  shown: Shown | None = None) -> Outcome:
    """Settle an entry of the push path, after a fetch (H4). One that isn't pending ends as H3 says. A pending one,
    whose push may have reached an origin, is dropped when its item was dismissed or its ref is gone, and ships the
    ref's tip as ready when the ref moved or the recorded commit is missing. Otherwise the recorded commit passes the
    last steps before a push again (`require_pushable`) and is pushed again, without force: that changes nothing where
    the branch is at the commit, makes it where it is missing, and is refused where another commit is there."""
    run_step(repo, "fetch", "--quiet", "--no-recurse-submodules", "origin", failure="git fetch origin failed")
    if not entry.get("pending"):
        return finish_pushed(repo, branch, None)

    if shiplog.is_dismissed(repo, branch, shiplog.NOTHING_PUBLISHED) or quarantine_tip(repo, branch) is None:
        forget_published(repo, branch)
        return Outcome(True, f"skipped: {shiplog.MAY_BE_ON_ORIGIN}")
    if entry_is_outdated(repo, branch, entry):
        forget_published(repo, branch)
        return ship_ready(repo, branch, marketplace, shown)

    pushed = entry["pushed_sha"]
    if shown is not None:
        require_shown(repo, shown, pushed)
    require_pushable(repo, branch, pushed, shiplog.MAY_BE_ON_ORIGIN)
    reply = push_branch(repo, branch, pushed)
    record_published(repo, branch, pushed, entry.get("imported_sha"), push_only=True, tests=entry_tests(entry))
    return finish_pushed(repo, branch, reply)


def entry_is_outdated(repo: Path, branch: str, entry: dict) -> bool:
    """Tell whether a push-path entry no longer describes its branch: the ref moved from the commit the push was made
    from, or the commit the entry records is missing."""
    pushed = entry.get("pushed_sha")
    has_commit = (isinstance(pushed, str) and loop_state.SAFE_SHA.fullmatch(pushed) is not None
                  and common.git(repo, "cat-file", "-e", f"{pushed}^{{commit}}").returncode == 0)
    return not has_commit or quarantine_tip(repo, branch) != entry.get("imported_sha")


def awaiting_manual_merge_message(url: str, reason: str) -> str:
    return f"awaiting manual merge: {url}; reason: {reason}"


def origin_branch_sha(repo: Path, branch: str, failure: str = "git ls-remote origin failed") -> str | None:
    listing = run_step(repo, "ls-remote", "origin", f"refs/heads/{branch}", failure=failure)
    return listing.split()[0] if listing else None


def ship_published_without_pr(repo: Path, branch: str, marketplace: Path | None,
                              shown: Shown | None = None) -> Outcome:
    """Handle a recorded branch with no pull request.

    When the origin branch is the recorded push, open the missing pull request and go on as for a ready branch.
    When a pending entry's push never reached the origin, drop the entry and ship the branch as ready. Anything
    else is a failure.
    """
    entry = published_entry(repo, branch)
    pushed = entry.get("pushed_sha")
    run_step(repo, "fetch", "--quiet", "--no-recurse-submodules", "origin",
             failure="git fetch origin failed")
    on_origin = origin_branch_sha(repo, branch)
    if entry.get("pending") and on_origin is None:
        forget_published(repo, branch)
        # A dismissal has deleted the quarantine ref that ship_ready's scan would read, so ask about it first.
        shiplog.stop_if_dismissed(repo, branch)
        return ship_ready(repo, branch, marketplace, shown)
    if not pushed or on_origin != pushed:
        raise ShipFailure("published branch has no PR")
    if shown is not None:
        require_shown(repo, shown, pushed)

    shiplog.stop_if_dismissed(repo, branch, shiplog.PUSHED)
    record_published(repo, branch, pushed, entry.get("imported_sha"), tests=entry_tests(entry))
    require_private_text_free(repo, branch, pushed)
    tests = rerun_published_tests(repo, pushed)
    record_published(repo, branch, pushed, entry.get("imported_sha"), tests=tests)
    reason = merge_reason(repo, pushed)
    shiplog.stop_if_dismissed(repo, branch, shiplog.PUSHED)
    url = open_pull_request(repo, branch, pushed, tests)
    shiplog.pull_request_opened(repo, branch, url)
    return settle_open_pull_request(repo, branch, marketplace, url, pushed, reason, shown, opened_now=True)


def closed_outcome(repo: Path, branch: str) -> Outcome:
    """Delete the quarantine ref of a branch whose pull request closed unmerged. The origin branch is left alone."""
    shiplog.closed_unmerged(repo, branch, None)
    return cleaned_up(repo, branch, ["closed without merge; deleted its quarantine ref; the origin branch is kept"])


def unpushed_note(repo: Path, branch: str, published_sha: str | None) -> str:
    """Return "; <n> local commit(s) not pushed" when the quarantine ref moved past what was published, and say so when
    git can't count them."""
    tip = quarantine_tip(repo, branch)
    if tip is None or tip == published_sha:
        return ""
    count = common.git_output(repo, "rev-list", "--count", f"{published_sha}..{tip}") if published_sha else None
    return f"; {count} local commit(s) not pushed" if count else "; local commits after it can't be counted"


def attempt(ship_one, repo: Path, branch: str, marketplace: Path | None) -> bool:
    """Ship one branch with ship_one and report the outcome. Return whether it ended as intended. Each line ends with
    what ship observed of its tests (N2), except one that says the tests failed or timed out."""
    ShipTests.begin()
    try:
        with budget(fetch_missing=True):
            outcome = ship_one(repo, branch, marketplace)
    except ShownDiffers as stopped:
        print(stopped, flush=True)
        return False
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
    report(repo, branch, f"{outcome.message}{ShipTests.said()}")
    return outcome.intended


def default_branch_problem(repo: Path) -> str | None:
    """Return why the repo's default branch can't be told, or None (H6). A repo that isn't there has no ready branches,
    as it never had."""
    if not common.is_directory(repo):
        return None
    try:
        return None if common.base_ref(repo) else common.NO_DEFAULT_BRANCH
    except common.CheckoutUnreadable as problem:
        return str(problem)


def entry_takes_github_path(repo: Path, branch: str) -> bool:
    """Tell whether settling a published branch needs the marketplace (H9): an entry of the GitHub path does when `gh`
    is signed in, since without a login it fails before any pin; an entry of the push path only when its ref moved, so
    that it ships as ready on the GitHub path."""
    entry = published_entry(repo, branch)
    if not entry.get("push_only"):
        return signed_in_to_github()
    if not entry.get("pending") or quarantine_tip(repo, branch) is None:
        return False
    return entry_is_outdated(repo, branch, entry) and takes_github_path(repo)


def needs_marketplace(published: list[tuple[Path, str]], ready: list[tuple[Path, str]]) -> bool:
    """Tell whether a branch of this run takes the GitHub path, the only path that pins the marketplace (H9)."""
    return (any(entry_takes_github_path(repo, branch) for repo, branch in published)
            or any(takes_github_path(repo) for repo, _branch in ready))


def published_unreadable(state: Path) -> bool:
    """Tell whether published.json doesn't parse, and say that ship can't go on when it doesn't."""
    if common.published_state(state) is not None:
        return False
    print(f"cannot ship: {loop_state.sanitize(str(state / 'published.json'))} does not parse; fix or move it away",
          file=sys.stderr)
    return True


def marketplace_stops(config: dict, published: list[tuple[Path, str]], ready: list[tuple[Path, str]]) -> bool:
    """Tell whether a branch of this run needs the marketplace and it can't take a bump, and say why."""
    problem = marketplace_problem(config) if needs_marketplace(published, ready) else None
    if problem:
        print(f"cannot ship: {loop_state.sanitize(problem)}", file=sys.stderr)
    return problem is not None


def marketplace_of(config: dict) -> Path | None:
    return Path(config["marketplace"]) if config.get("marketplace") else None


def ship_all(config: dict) -> int:
    """With reviews locked out: settle every published branch and ship every ready one, and check the marketplace first
    when one of them takes the GitHub path. Published branches go first, so an earlier merge is bumped before a newer
    one. Both lists are taken first, so a branch this run pushes isn't settled again in the same run. A repo whose
    default branch can't be told ships nothing and fails the run (H6)."""
    state = common.state_dir()
    if published_unreadable(state):
        return 1
    signed_in_to_github.cache_clear()
    problems = {repo: default_branch_problem(repo) for repo in common.configured_repos(config)}
    for repo, problem in problems.items():
        if problem:
            print(loop_state.sanitize(f"{repo.name}: {problem}"), flush=True)
    repos = [repo for repo, problem in problems.items() if problem is None]
    published = [(repo, branch) for repo in repos for branch in common.published_branches(repo, state)]
    ready = [(repo, branch) for repo in repos for branch in common.ready_branches(repo, state)]
    if marketplace_stops(config, published, ready):
        return 1

    document = loop_state.read_document(state) or {"items": {}}
    for line in suggestions.fix_warnings(document, {each.key for each in loop_config.repos(config) if not each.folder}):
        print(loop_state.sanitize(line), flush=True)
    marketplace = marketplace_of(config)
    attempts = [(ship_published, repo, branch) for repo, branch in published]
    attempts += [(ship_ready, repo, branch) for repo, branch in ready]
    if not attempts and not any(problems.values()):
        print("no improvements ready")
    results = [attempt(ship_one, repo, branch, marketplace) for ship_one, repo, branch in attempts]
    return 0 if all(results) and not any(problems.values()) else 1


def missing_for_ship() -> bool:
    """Tell whether a tool or the test sandbox that ship needs is missing, and say which."""
    missing = [tool for tool in SHIP_TOOLS if shutil.which(tool) is None]
    if missing:
        print(f"missing required tools: {', '.join(missing)}", file=sys.stderr)
        return True
    problem = common.sandbox_works(sys.platform, SHIP_TEST_PROFILE)
    if problem:
        print(f"cannot run branch tests in a sandbox: {loop_state.sanitize(problem)}", file=sys.stderr)
    return problem is not None


def under_run_lock(state: Path, shipping: Callable[[], int]) -> int:
    """Run `shipping` with reviews locked out, and return its exit code.

    A review imports into the user repos' quarantine refs, so ship refuses while a review holds the run lock,
    saying who holds it (R3-4), and holds the lock itself until it is done. A `cleanup` holding it is waited for
    up to five seconds. Ship sweeps the refs of dismissed items first and last, and once more after it lets go of the
    lock, in case a dismissal came in between (R1-33).
    """
    lock = common.acquire_worker_lock_after_cleanup(state, "ship", "user")
    if lock is None:
        print(listing.held_text(state), file=sys.stderr)
        return EXIT_LOCK_HELD
    try:
        reconcile.sweep(state)
        result = shipping()
        reconcile.sweep(state)
    finally:
        common.release_worker_lock(lock)
    if reconcile.has_dismissed_refs(state):
        reconcile.sweep_if_free(state, "user")
    return result


def ship(config: dict) -> int:
    """Ship every ready branch. Return 0 when each was pushed, merged or left open, else non-zero."""
    if missing_for_ship():
        return EXIT_MISSING_TOOLS
    return under_run_lock(common.state_dir(), functools.partial(ship_all, config))


# improve ship <id> (N4 and N5)


def ship_refusal(item: dict, repos: list[loop_config.Repo]) -> str | None:
    """Return why `improve ship <id>` can't ship the item, or None."""
    number = item["id"]
    if item.get("state") in ("dismissed", "done"):
        return f"#{number} is {item['state']}"
    if not item.get("change"):
        return f"#{number} has no fix to ship; run improve fix {number}"
    repo = next((repo for repo in repos if repo.key == item.get("repo")), None)
    if repo is None:
        return f"#{number} isn't in a repo you added"
    if repo.folder:
        return f"#{number} is a folder's fix; run improve apply {number}"
    return None


def ship_question(repo: Path, item: dict) -> tuple[str, bool]:
    """Return what `improve ship <id>` asks: what ship may then do with the commit it showed, on the path it takes. And
    tell whether it offers no merge because only GitHub merges the change."""
    number, head, branch = item["id"], item["change"]["head"], item["change"]["branch"]
    signed_in_to_github.cache_clear()
    entry = published_entry(repo, branch)
    pending = bool(entry.get("pending"))
    # A push that was cut off, whose recorded commit is missing, ships as a ready fix does.
    as_ready = not entry or bool(entry.get("push_only") and pending) and entry_is_outdated(repo, branch, entry)
    words = {"number": number, "sha": head[:12]}
    if not (takes_github_path(repo) if as_ready else not entry.get("push_only")):
        return PUSH_QUESTION.format(**words), False
    # What never reached origin is prepared anew, so the head says which files it changes.
    anew = as_ready or pending and origin_branch_sha(repo, branch, "origin can't be read") is None
    github_only = is_github_only(repo, head if anew else entry.get("pushed_sha"))
    pull_request = item.get("pr") if isinstance(item.get("pr"), dict) else {}
    if not anew and pull_request.get("state") == "OPEN" and pull_request.get("url"):
        question = OPEN_GITHUB_ONLY_QUESTION if github_only else OPEN_QUESTION
        return question.format(**words, url=pull_request["url"]), github_only
    return (GITHUB_ONLY_QUESTION if github_only else SHIP_QUESTION).format(**words), github_only


def ship_item(state: Path, number: int) -> int:
    """`improve ship <id>`: show one fix with its diff, ask, and on `y` ship only that fix at the commit shown. Return 0
    when it was pushed, merged or left open, 1 when the user said no, it changed since it was shown or it failed, 2 for
    a refusal or a missing tool, and 3 while another run holds the lock."""
    if not commands.at_terminal(ITEM_NEEDS_TERMINAL.format(number=number)) or missing_for_ship():
        return EXIT_USAGE
    commands.require_configured(state)
    loaded = reconcile.refresh(state)
    commands.warn_if_published_unreadable(loaded)
    item = loop_state.item_numbered(loaded.document, number)
    repos = loop_config.repos(loaded.settings)
    refusal = commands.NO_ITEM.format(number=number) if item is None else ship_refusal(item, repos)
    if refusal:
        print(loop_state.sanitize(refusal), file=sys.stderr)
        return EXIT_USAGE
    if published_unreadable(state):
        return 1
    repo = next(repo for repo in repos if repo.key == item["repo"])
    diff = listing.diff_of(item, repo.home)
    if diff[:1] != ["diff:"]:  # What can't be shown whole is never approved.
        why = diff[0] if diff else "the change can't be read"
        print(f"#{number}: {why}", file=sys.stderr)
        return EXIT_USAGE

    head = item["change"]["head"]
    try:
        with budget():
            fork = inspect_step(repo.path, "merge-base", base_of(repo.path), head,
                                failure="could not find the merge base")
            skips = skipped_checks_reason(repo.path, head)
    except (ShipFailure, TooLarge) as failure:
        print(loop_state.sanitize(f"#{number}: the change can't be read: {failure}"), file=sys.stderr)
        return EXIT_USAGE
    print(listing.show(item, repo.home, repos=repos, document=loaded.document, diff=diff), end="")
    if skips:
        print(f"#{number}: {skips}")
    try:
        question, github_only = ship_question(repo.path, item)
    except ShipFailure as failure:
        print(loop_state.sanitize(f"#{number}: {failure}"), file=sys.stderr)
        return EXIT_USAGE
    if not commands.confirmed(question):
        print(NOT_SHIPPED)
        return 1
    shown = Shown(number, head, fork, github_only)
    return under_run_lock(state, functools.partial(ship_shown, state, item, shown))


def ship_shown(state: Path, seen: dict, shown: Shown) -> int:
    """Everything after the `y`, holding the run lock: read the item again, refuse what isn't the shown commit, and ship
    its branch alone. `seen` is the item as the user saw it, `shown` what their OK covers."""
    number = seen["id"]
    loaded = reconcile.refresh(state)
    item = loop_state.item_numbered(loaded.document, number)
    repos = loop_config.repos(loaded.settings)
    if (item is None or ship_refusal(item, repos)
            or (item["state"], item["change"].get("head")) != (seen["state"], seen["change"]["head"])):
        print(CHANGED_SINCE_SHOWN.format(number=number), file=sys.stderr)
        return 1
    if published_unreadable(state):
        return 1
    repo = next(repo.path for repo in repos if repo.key == item["repo"])
    branch, head = item["change"]["branch"], item["change"]["head"]
    entry = published_entry(repo, branch)
    # Only the shown commit (R8-2 of Release 8): an entry of another version may have reached origin.
    if entry and entry.get("imported_sha") != head:
        print(loop_state.sanitize(SAVE_FIRST.format(
            number=number, checkout=shlex.quote(str(repo)), short=head[:12],
            ref=shlex.quote(common.quarantine_ref(repo, branch)))))
        print(SAVE_THEN)
        return 1

    # The login answer the question used stands: a sign-in while it asked must not turn a push into a merge.
    problem = default_branch_problem(repo)
    if problem:
        print(loop_state.sanitize(f"{repo.name}: {problem}"))
        return 1
    config = loop_config.load(state)
    published, ready = ([(repo, branch)], []) if entry else ([], [(repo, branch)])
    if marketplace_stops(config, published, ready):
        return 1
    ship_one = functools.partial(ship_published if entry else ship_ready, shown=shown)
    return 0 if attempt(ship_one, repo, branch, marketplace_of(config)) else 1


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
    if request.command == "show" and request.patch:
        return apply.patch_command(state, request.number)
    if request.command == "show":
        return commands.show_item(state, request.number, request.as_json, request.detail)
    if request.command == "apply":
        return apply.command(state, request.number, request.undo)
    if request.command == "fix":
        return fix.fix_command(state, request.number)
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
    if request.command == "ship" and request.number is not None:
        return ship_item(state, request.number)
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
