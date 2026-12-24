"""The `improve` command: list the loop's items, show or dismiss one, review sessions, or ship the prepared fixes.

`improve`, `improve show`, `improve dismiss`, `improve pause` and `improve resume` live in loop/commands.py, `improve
review` in loop/runner.py and `improve timer` in loop/timer.py; this module holds `improve ship`, which
pushes each ready branch, opens and merges its pull request, and bumps the marketplace entry. It is the only part of
the loop that pushes or calls a GitHub write API. It records each branch's outcome on its item (loop/shiplog.py)
before 0.2.81's cleanup deletes the refs, and stops before it publishes a branch whose item was dismissed.

A review's agent commits on auto-improve/* branches in per-run clones, and the review imports them into the user
repo as quarantine refs, refs/improvement-loop/quarantine/<repo>/<suffix>. A ready branch is a quarantine ref ahead of
origin/main whose branch has no published.json entry. Ship creates the branch from its quarantine ref with
update-ref, prepares it in a temporary worktree under <state>/ship-tmp/<run>/, runs its tests there inside the OS
sandbox (sandbox-exec with loop/ship-tests.sb on macOS, bwrap on Linux), records a pending published.json entry,
pushes it and clears the pending flag. A published branch is settled from its pull request's state: an open one is
left for the user to merge, a merged one gets the marketplace bump and cleanup, and a closed one's local refs are
deleted. Nothing here reads or runs git in a review's run directory.

Every git command runs with repo hooks and fsmonitor disabled (common.HARDENING), and diffs and logs pass
--no-ext-diff, so no checkout's configuration runs a program during a ship.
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
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import secrets  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
from typing import Collection, Mapping, NamedTuple  # noqa: E402

from loop import (  # noqa: E402
    commands, common, config as loop_config, listing, reconcile, runner, shiplog, state as loop_state, timer,
)
from loop.checks import (  # noqa: E402,F401
    ShipFailure, TooLarge, branch_status, budget, changed_files, deny_regressions, merge_reason, privacy_hits,
    protected_paths, require_no_ci_changes, require_private_text_free, require_regular_manifests, run_inspection,
    run_step,
)
from loop.cli import HELP, SHIP_HELP  # noqa: E402,F401
from loop.shiplog import Dismissed  # noqa: E402


MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json")
MARKETPLACE_FILE = Path(".claude-plugin") / "marketplace.json"
VERSION = re.compile(r"\d+(?:\.\d+)*")
VERSION_FIELD = re.compile(r'("version"\s*:\s*")[^"\\]*(")')
NO_TESTS_FOUND = 5
TEST_TIMEOUT_SECONDS = 1800
# The setting leaves the rebase to move only the checked-out branch; `-c` works on every git, which `--no-update-refs`
# (git 2.38) doesn't.
REBASE_OPTIONS = ("-c", "rebase.updateRefs=false")
# Each stop is one rebased commit whose only conflicts are manifests; a branch has a handful of commits.
MAX_REBASE_STOPS = 50
SHIP_TOOLS = ("git", "gh")
PR_FIELDS = "number,state,mergeCommit,url,headRefOid,isCrossRepository"
EXIT_MISSING_TOOLS = 2
EXIT_AGENT_SESSION = 2
EXIT_USAGE = 2
SHIP_TEST_PROFILE = PLUGIN_ROOT / "loop" / "ship-tests.sb"
EXIT_LOCK_HELD = 3
# What a ship run directory is renamed to when files stay behind, inside <state>/ship-tmp/ (R1-75).
LEFT_BEHIND = "left-behind-"


class Outcome(NamedTuple):
    """How one branch ended: whether that was the intended result, and the line reported for it."""

    intended: bool
    message: str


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


def bump_marketplace(marketplace: Path, repo_url: str, sha: str, keep: Collection[str] = ()) -> list[str]:
    """Set source.sha on every marketplace entry whose source.url names the repo. Return the updated names.

    Entries whose current sha is in `keep` are left alone. The file is rewritten only when an entry is updated.
    Key order is kept; nothing but source.sha changes.
    """
    target = common.normalize_repo_url(repo_url)
    path = Path(marketplace) / MARKETPLACE_FILE
    document = json.loads(path.read_text(encoding="utf-8"))
    if target is None:
        return []

    updated = [entry for entry in matching_entries(document, target) if entry["source"].get("sha") not in keep]
    for entry in updated:
        entry["source"]["sha"] = sha
    if updated:
        path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return [entry.get("name") for entry in updated]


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
    """Return why the marketplace checkout can't take a bump, or None when it can.

    It must exist, be on main with nothing uncommitted or unpushed, and hold a parseable marketplace.json, so a
    bump never publishes the user's own edits or commits, or lands on another branch.
    """
    value = config.get("marketplace")
    if not isinstance(value, str) or not value:
        return "config.toml names no marketplace checkout"
    path = Path(value)
    if not path.is_dir():
        return f"the marketplace checkout {path} does not exist"
    if common.git_output(path, "symbolic-ref", "--quiet", "--short", "HEAD") != "main":
        return f"the marketplace checkout {path} is not on branch main"
    status = common.git(path, "status", "--porcelain")
    if status.returncode != 0:
        return f"git status failed in {path}: {status.stderr.strip()}"
    if status.stdout.strip():
        return f"the marketplace checkout {path} has uncommitted changes"
    return unpushed_commits_problem(path) or marketplace_document_problem(path / MARKETPLACE_FILE)


def unpushed_commits_problem(path: Path) -> str | None:
    fetched = common.git(path, *common.NO_BUNDLE_URI, "fetch", "--quiet", "--no-recurse-submodules", "origin")
    if fetched.returncode != 0:
        return f"git fetch origin failed in {path}: {fetched.stderr.strip()}"
    ahead = common.git_output(path, "rev-list", "--count", "refs/remotes/origin/main..refs/heads/main")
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


def github_repo(repo: Path) -> str:
    """Return "<owner>/<name>" from the user repo's origin URL, for gh's --repo flag."""
    url = run_step(repo, "remote", "get-url", "origin", failure="could not read the origin URL")
    normalized = common.normalize_repo_url(url)
    if normalized is None:
        raise ShipFailure(f"origin {url} is not a GitHub repository")
    return normalized.removeprefix("github.com/")


def run_gh(repo: Path, command: str, subcommand: str, *arguments: str, failure: str) -> str:
    """Run a gh command against the repo's origin, named with --repo, and return its stdout.

    Raise ShipFailure on failure.
    """
    result = subprocess.run(
        ["gh", command, subcommand, "--repo", github_repo(repo), *arguments], cwd=repo, capture_output=True,
        text=True, errors="replace", stdin=subprocess.DEVNULL, check=False,
    )
    if result.returncode != 0:
        raise ShipFailure(f"{failure}: {(result.stderr or result.stdout).strip()}")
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


def branch_tip(repo: Path, branch: str) -> str | None:
    return common.git_output(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")


# Checkouts, rebase and checks


def find_worktree(repo: Path, branch: str) -> Path | None:
    """Return the worktree that has the branch checked out, or None."""
    listing = common.git_output(repo, "worktree", "list", "--porcelain") or ""
    current = None
    for line in listing.split("\n"):
        current = Path(line.removeprefix("worktree ")) if line.startswith("worktree ") else current
        if line == f"branch refs/heads/{branch}":
            return current
    return None


def main_worktree(repo: Path) -> Path | None:
    listing = common.git_output(repo, "worktree", "list", "--porcelain") or ""
    first = next((line for line in listing.split("\n") if line.startswith("worktree ")), None)
    return Path(first.removeprefix("worktree ")) if first else None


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
def ship_worktree(repo: Path, ref: str, detach: bool = False):
    """Yield a ShipRun whose worktree of the user repo has ref checked out, in a fresh <state>/ship-tmp/<run>/.

    The whole run directory is removed afterwards, whatever happens, by ship's own file removal and without running git
    on any of its directories: the tests may have replaced one with a link, and git would act on the link's target
    (R1-61). The branch is freed and the worktree's entry dropped even when files stay behind (R1-67).
    """
    parent = common.own_directory(common.state_dir().resolve() / "ship-tmp")
    remove_left_behind(parent)
    base = Path(tempfile.mkdtemp(prefix="run-", dir=parent))
    run = ShipRun(*ship_layout(parent.parent, base.name))
    try:
        common.make_private_directory(run.tmp)
        common.make_private_directory(run.home)
        result = common.git(repo, "worktree", "add", "--quiet", *(["--detach"] if detach else []), str(run.worktree),
                            ref)
        if result.returncode != 0:
            raise ShipFailure(f"could not check out {ref}: {result.stderr.strip()}")
        yield run
    finally:
        release_run(repo, base)


def release_run(repo: Path, base: Path) -> None:
    """Remove a ship run's directory and drop its worktree's entry, so the branch it held can be deleted again.

    `common.remove_tree` restores the permissions the tests took away and follows no link. When it leaves files behind,
    the run directory is renamed inside ship-tmp/, which ship owns and the tests can't write, so the path git recorded
    for the worktree is gone whatever the tests do to the worktree or what is set on it; pruning then drops the entry,
    and nothing more is run on a directory the tests could have changed (R1-61, R1-67, R1-75). The renamed directory is
    removed again by the next ship.
    """
    if not common.remove_tree(base):
        move_aside(base)
    common.git(repo, "worktree", "prune")


def move_aside(base: Path) -> None:
    try:
        os.rename(base, base.with_name(f"{LEFT_BEHIND}{secrets.token_hex(4)}"))
    except OSError:
        pass


def remove_left_behind(area: Path) -> None:
    """Try again to remove the run directories earlier ships renamed because files stayed behind."""
    for left in area.glob(f"{LEFT_BEHIND}*"):
        common.remove_tree(left)


# The version and test rules below have a companion statement for the headless subagent in prompt.md §4 ("Change").
# Change both together. The rebase has none: the agent always starts a new branch from origin/main.


def rebase_onto_origin_main(checkout: Path) -> None:
    """Rebase the checked-out branch onto origin/main, resolving conflicts that touch only the manifests.

    A manifest conflict means origin/main released a version meanwhile, so the branch takes origin/main's manifest
    at the next patch version. Any other failure aborts the rebase and raises ShipFailure with git's message.
    """
    # Merges are dropped, whatever rebase.rebaseMerges says, so the pushed branch is the linear history that was scanned
    # and tested (R1-58). No other branch moves, whatever rebase.updateRefs says: a fix built on the user's own branch
    # would otherwise take that branch along (R1-65).
    result = common.git(checkout, *REBASE_OPTIONS, "rebase", "--quiet", "--no-rebase-merges", common.BASE_REF)
    try:
        for _ in range(MAX_REBASE_STOPS):
            if result.returncode == 0:
                return
            resolve_manifest_conflicts(checkout, result)
            # Git skips the editor for ":" without running a program, so no `true` binary is needed on PATH.
            result = common.git(checkout, *REBASE_OPTIONS, "rebase", "--continue", env={"GIT_EDITOR": ":"})
        raise ShipFailure(f"rebase onto origin/main stopped more than {MAX_REBASE_STOPS} times")
    except ShipFailure:
        common.git(checkout, "rebase", "--abort")
        raise


def resolve_manifest_conflicts(checkout: Path, stopped: subprocess.CompletedProcess) -> None:
    """Resolve a rebase stop whose only conflicts are manifests, or raise ShipFailure for any other stop."""
    listing = common.git_raw(checkout, *common.inspection_arguments("diff", "--name-only", "--diff-filter=U", "-z"))
    conflicted = ([path for path in listing.stdout.decode("utf-8", errors="replace").split("\0") if path]
                  if listing.returncode == 0 else [])
    if not conflicted or not set(conflicted) <= set(MANIFESTS):
        listing = f" (conflicts: {', '.join(conflicted)})" if conflicted else ""
        message = (stopped.stderr or stopped.stdout).strip()
        raise ShipFailure(f"rebase onto origin/main failed{listing}; rebase aborted: {message}")

    version = next_patch_over_origin_main(checkout)
    for path in conflicted:
        upstream = committed_text(checkout, common.BASE_REF, path)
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
        raise ShipFailure(f"could not read {path} at {ref}: {result.stderr.strip()}")
    return result.stdout


def next_patch_over_origin_main(checkout: Path) -> str:
    base = base_manifest_version(checkout, common.BASE_REF)
    if base is None or parse_version(base) is None:
        raise ShipFailure(f"origin/main has no dot-separated integer version to bump: {base}")
    return next_patch(base)


def manifest_with_version(text: str, version: str) -> str:
    """Return manifest text with the value of its first "version" field replaced, every other byte kept."""
    replaced, count = VERSION_FIELD.subn(lambda match: f"{match.group(1)}{version}{match.group(2)}", text, count=1)
    if count == 0:
        raise ShipFailure('a manifest has no "version" field to set')
    return replaced


def raise_version_if_needed(checkout: Path) -> None:
    """Commit the next patch over origin/main when the rebased branch's agreed version isn't above it.

    Disagreeing or malformed versions are left for check_manifests to report.
    """
    head_versions = committed_versions(checkout, "HEAD")
    parsed = {parse_version(version) for version in head_versions.values()}
    base = base_manifest_version(checkout, common.BASE_REF)
    base_tuple = parse_version(base) if base else None
    if base_tuple is None or len(parsed) != 1 or None in parsed or parsed.pop() > base_tuple:
        return

    version = next_patch(base)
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
    environment = common.no_push_environment(base, PLUGIN_ROOT)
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


def run_tests(run: ShipRun) -> None:
    """Run both unittest discovery patterns in the OS sandbox when the repo has tests/. A run that finds no tests
    passes.

    The worktree, tmp and home are resolved once, before any branch code runs, and their identities recorded. Each
    run starts only while all three are still those directories: the first run's tests can write to them, and could
    otherwise leave a link or another directory where the next run's sandbox would open its write access (R1-54). The
    sandbox command takes those resolved paths as given (R1-61).
    """
    if not (run.worktree / "tests").is_dir():
        return
    directories = [Path(directory).resolve() for directory in run]
    identities = [common.directory_identity(directory) for directory in directories]
    worktree, tmp, home = directories
    real_home = Path(os.environ.get("HOME") or Path.home()).resolve()
    environment = ship_test_environment(os.environ, tmp, home)
    try:
        # Both commands are built now, before any branch code runs: building one resolves the common git directory, a
        # path the first run's leftovers could redirect (R1-61).
        common_dir = git_common_dir(worktree)
        commands = [unittest_command(pattern) for pattern in ((), ("-p", "*_test.py"))]
        wrapped = [sandboxed_command(sys.platform, command, worktree, tmp, home, real_home, SHIP_TEST_PROFILE,
                                     git_common_dir=common_dir) for command in commands]
        for command, sandboxed in zip(commands, wrapped):
            require_unmoved(directories, identities)
            run_test_command(sandboxed, command, worktree, environment)
    finally:
        common.remove_tree(Path(environment["GH_CONFIG_DIR"]))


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


def run_test_command(wrapped: list[str], command: list[str], checkout: Path, environment: dict) -> None:
    """Run the wrapped test command in a new session, then kill its whole process group, however the run ended: on a
    timeout ShipFailure is raised, and a process the tests left behind doesn't outlive the run.

    A process that starts a session of its own is not in the group. On Linux the sandbox's PID namespace ends it with
    the run; on macOS only the sandbox profile limits it, which is why ship resolves nothing again afterwards (R1-61).
    """
    description = " ".join(command[2:])
    try:
        process = subprocess.Popen(wrapped, cwd=checkout, env=environment, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace",
                                   start_new_session=True)
    except OSError as error:
        raise ShipFailure(f"could not run the sandboxed tests: {error}") from error
    try:
        _, stderr = process.communicate(timeout=TEST_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired as timeout:
        raise ShipFailure(f"tests timed out: {description}") from timeout
    finally:
        common.kill_process_group(process)
    if process.returncode not in (0, NO_TESTS_FOUND):
        raise ShipFailure(f"tests failed: {description}\n{stderr.strip()[-2000:]}")


def prepare_branch(repo: Path, branch: str) -> str:
    """Rebase the branch, settle its version, check the manifests and run the tests. Return its version."""
    run_step(repo, *common.NO_BUNDLE_URI, "fetch", "--quiet", "--no-recurse-submodules", "origin",
             failure="git fetch origin failed")
    with ship_worktree(repo, branch) as run:
        rebase_onto_origin_main(run.worktree)
        require_regular_manifests(run.worktree, "HEAD")
        raise_version_if_needed(run.worktree)
        error = check_manifests(run.worktree)
        if error:
            raise ShipFailure(f"manifest check failed: {error}")
        version = version_at(run.worktree, "HEAD")
        run_tests(run)
    return version


def rerun_published_tests(repo: Path, sha: str) -> None:
    """Rerun the tests on a commit an earlier ship pushed, in a detached ship worktree."""
    with ship_worktree(repo, sha, detach=True) as run:
        run_tests(run)


# Publishing


def import_and_prepare(repo: Path, branch: str, quarantined: str) -> tuple[str, str | None]:
    """Create the branch from its quarantine ref, prepare it, scan it again and push it.

    Return its version and its manual-merge reason. Before the push, published.json gets a pending entry for the
    sha being pushed; after it, the pending flag is cleared. When a step fails before the push succeeds, the branch
    and the pending entry are removed again, so the user repo keeps nothing from a failed ship.
    """
    run_step(repo, "update-ref", f"refs/heads/{branch}", quarantined, failure="could not create the branch")
    head = f"refs/heads/{branch}"
    try:
        version = prepare_branch(repo, branch)
        reason = merge_reason(repo, head)
        require_private_text_free(repo, branch, head)
        require_no_ci_changes(repo, head)
        shiplog.stop_if_dismissed(repo, branch)
        record_published(repo, branch, common.git_output(repo, "rev-parse", "--verify", quarantined), pending=True)
        # A plain push fails rather than replace a same-named branch already on the origin. Every push in ship passes
        # --no-follow-tags, so push.followTags can't publish a tag that only exists locally.
        refspec = f"refs/heads/{branch}:refs/heads/{branch}"
        run_step(repo, "push", "--quiet", "--no-follow-tags", "--recurse-submodules=no", "-u", "origin", refspec,
                 failure="git push failed")
    except Exception:
        abandon_branch(repo, branch)
        raise
    record_published(repo, branch, published_entry(repo, branch).get("imported_sha"))
    return version, reason


def abandon_branch(repo: Path, branch: str) -> None:
    """Remove the branch and its published.json entry after a step failed before the push succeeded. The branch goes
    even when the entry can't be removed because the file doesn't parse."""
    try:
        forget_published(repo, branch)
    finally:
        common.git(repo, "branch", "-D", branch)


def published_for_update(state: Path) -> dict[str, dict]:
    """Return published.json's entries for a change to them, raising ShipFailure when the file doesn't parse: the
    entries it holds would be lost by writing it from nothing (R1-39)."""
    entries = common.published_state(state)
    if entries is None:
        raise ShipFailure(f"{state / 'published.json'} does not parse; fix or move it away")
    return entries


def record_published(repo: Path, branch: str, imported: str | None, pending: bool = False) -> None:
    """Record the branch in published.json with the sha pushed, or about to be pushed, and the quarantine tip it
    came from."""
    state = common.state_dir()
    entries = published_for_update(state)
    entry = {"repo": str(repo), "branch": branch, "pushed_sha": branch_tip(repo, branch)}
    if imported:
        entry["imported_sha"] = imported
    if pending:
        entry["pending"] = True
    entries[common.published_key(repo, branch)] = entry
    common.write_published(state, entries)


def forget_published(repo: Path, branch: str) -> None:
    state = common.state_dir()
    entries = published_for_update(state)
    if entries.pop(common.published_key(repo, branch), None) is not None:
        common.write_published(state, entries)


def published_entry(repo: Path, branch: str) -> dict:
    return common.read_published(common.state_dir()).get(common.published_key(repo, branch), {})


def open_pull_request(repo: Path, branch: str) -> str:
    return run_gh(repo, "pr", "create", "--fill", "--base", "main", "--head", branch, failure="gh pr create failed")


def merge_pull_request(repo: Path, branch: str, url: str | None) -> PullRequest:
    """Squash-merge the branch's pull request and return it as merged, or raise ShipFailure when it isn't merged.

    gh can exit non-zero after merging, for example while tidying up local branches, so the state gh reports
    afterwards decides.
    """
    try:
        run_gh(repo, "pr", "merge", url or branch, "--squash", failure="gh pr merge failed")
        detail = "the pull request is not merged"
    except ShipFailure as failure:
        detail = str(failure)
    merged = next(iter(pull_requests(repo, branch)), None)
    if merged is None or merged.state != "MERGED":
        raise ShipFailure(f"{detail}; branch kept")
    if not merged.merge_commit:
        raise ShipFailure("merged, but gh reported no merge commit; marketplace not bumped; run improve ship again")
    return merged


def ship_to_marketplace(marketplace: Path, repo: Path, sha: str, version: str) -> str:
    """Point the matching marketplace entries at the merge commit, then commit and push. Return a summary.

    An entry whose sha already descends from the merge commit is left as it is and counts as bumped.
    """
    run_step(marketplace, *common.NO_BUNDLE_URI, "pull", "--quiet", "--ff-only", "--no-recurse-submodules", "origin",
             "main", failure="marketplace git pull --ff-only failed")
    repo_url = run_step(repo, "remote", "get-url", "origin", failure="could not read the origin URL")
    target = common.normalize_repo_url(repo_url)
    document = json.loads((marketplace / MARKETPLACE_FILE).read_text(encoding="utf-8"))
    entries = matching_entries(document, target) if target else []
    if not entries:
        return f"no marketplace entry matches {repo_url}; marketplace not bumped"

    run_step(repo, *common.NO_BUNDLE_URI, "fetch", "--quiet", "--no-recurse-submodules", "origin",
             failure="git fetch origin failed")
    forward, included = split_by_ancestry(repo, entries, sha)
    notes = [f"marketplace already includes {sha[:12]} ({entry.get('name')})" for entry in included]
    names = bump_marketplace(marketplace, repo_url, sha, keep={entry["source"]["sha"] for entry in included})
    if not names:
        return "; ".join(notes)
    if not common.git_output(marketplace, "status", "--porcelain", "--", str(MARKETPLACE_FILE)):
        return "; ".join([*notes, f"marketplace already points at {sha}"])

    message = f"Ship {', '.join(names)} {version}"
    publish_marketplace(marketplace, message)
    return "; ".join([*notes, f"marketplace committed and pushed: {message}"])


def publish_marketplace(marketplace: Path, message: str) -> None:
    """Commit marketplace.json and push main. On failure, reset the checkout to its pre-bump HEAD.

    The preflight found the checkout clean and level with origin, so the reset discards only this bump, and a
    re-run passes the preflight again.
    """
    start = run_step(marketplace, "rev-parse", "HEAD", failure="could not read the marketplace HEAD")
    try:
        run_step(marketplace, "commit", "--quiet", "-m", message, "--", str(MARKETPLACE_FILE),
                 failure="marketplace commit failed")
        run_step(marketplace, "push", "--quiet", "--no-follow-tags", "--recurse-submodules=no", "origin", "main",
                 failure="marketplace push failed")
    except ShipFailure:
        common.git(marketplace, "reset", "--quiet", "--hard", start)
        raise


def delete_remote_branch(repo: Path, branch: str) -> str | None:
    """Delete the merged branch on the origin. Return a problem to report, or None."""
    result = common.git(repo, "push", "--quiet", "--no-follow-tags", "--recurse-submodules=no", "origin", "--delete",
                        branch)
    if result.returncode != 0:
        return f"could not delete the origin branch: {result.stderr.strip()}"
    return None


def clean_up(repo: Path, branch: str) -> list[str]:
    """Delete the branch in the user repo, after removing a worktree that holds it, and its quarantine ref.

    The published.json entry is removed once the quarantine ref is gone; while it exists, the entry keeps the branch
    from counting as ready again. Return the problems met, each with git's message.
    """
    problems = delete_local_branch(repo, branch)
    quarantined = common.quarantine_ref(repo, branch)
    if common.git_output(repo, "rev-parse", "--verify", "--quiet", quarantined) is not None:
        deleted = common.git(repo, "update-ref", "-d", quarantined)
        if deleted.returncode != 0:
            return [*problems, f"could not delete {quarantined}: {deleted.stderr.strip()}"]
    forget_published(repo, branch)
    return problems


def delete_local_branch(checkout: Path, branch: str) -> list[str]:
    """Remove the worktree holding the branch, unless it is the main checkout, then delete the branch."""
    if branch_tip(checkout, branch) is None:
        return []
    problems = []
    worktree = find_worktree(checkout, branch)
    if worktree is not None and worktree != main_worktree(checkout):
        problems += remove_linked_worktree(checkout, worktree)
    deleted = common.git(checkout, "branch", "-D", branch)
    if deleted.returncode != 0:
        problems.append(f"could not delete {branch} in {checkout}: {deleted.stderr.strip()}")
    return problems


def remove_linked_worktree(checkout: Path, worktree: Path) -> list[str]:
    """Remove a linked worktree that holds a branch and return the problems met.

    One under ship's own test area is what a run that couldn't be cleaned left. It is removed as the run's own is, with
    no git on its path, which a surviving test process could swap for a link (R1-67). Any other is the user's, and git
    removes it.
    """
    area = common.state_dir().resolve() / "ship-tmp"
    if worktree.is_relative_to(area) and worktree != area:
        common.own_directory(area)
        release_run(checkout, area / worktree.relative_to(area).parts[0])
        return []
    removed = common.git(checkout, "worktree", "remove", str(worktree))
    return [f"could not remove worktree {worktree}: {removed.stderr.strip()}"] if removed.returncode != 0 else []


def quarantine_tip(repo: Path, branch: str) -> str | None:
    return common.git_output(repo, "rev-parse", "--verify", "--quiet", common.quarantine_ref(repo, branch))


def imported_sha(repo: Path, branch: str, pull_request: PullRequest) -> str | None:
    """Return the quarantine tip the published branch was created from, or the pull request's head when
    unrecorded."""
    return published_entry(repo, branch).get("imported_sha") or pull_request.head_oid


def finish_merged(repo: Path, branch: str, marketplace: Path, merged: PullRequest, version: str) -> Outcome:
    """Bump the marketplace for a merged pull request, then delete the branch on the origin and locally.

    When the bump fails, the branch is kept, so a re-run finds the merged pull request and retries the bump.
    A failed origin deletion is only reported. The local refs are deleted only when the quarantine tip is still the
    one that was published; otherwise it holds later work from the agent, so it is kept and the outcome is
    unintended, as is a failed local cleanup.
    """
    shiplog.merged(repo, branch, merged.merge_commit, merged.url)
    try:
        summary = ship_to_marketplace(marketplace, repo, merged.merge_commit, version)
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
    local_problems = clean_up(repo, branch)
    return Outcome(not local_problems, "; ".join(notes + local_problems))


def ship_ready(repo: Path, branch: str, marketplace: Path) -> Outcome:
    """Ship a quarantined branch: scan it, check it has no PR, create, prepare and push it with a pending
    published.json entry, open its pull request and maybe merge it. The scan and the `.github/` block come before
    any gh call names the branch, and the block is checked again on the rebased branch before it is pushed."""
    quarantined = common.quarantine_ref(repo, branch)
    require_private_text_free(repo, branch, quarantined)
    require_no_ci_changes(repo, quarantined)
    require_regular_manifests(repo, quarantined)
    existing = pull_requests(repo, branch)
    if existing:
        raise ShipFailure(f"unexpected existing PR for an unpublished branch: {existing[0].url}")

    shiplog.stop_if_dismissed(repo, branch)
    version, reason = import_and_prepare(repo, branch, quarantined)
    shiplog.stop_if_dismissed(repo, branch, shiplog.PUSHED)
    url = open_pull_request(repo, branch)
    shiplog.pull_request_opened(repo, branch, url)
    if reason:
        return Outcome(True, f"{awaiting_manual_merge_message(url, reason)}; the change needs a manual merge")
    return merge_and_finish(repo, branch, marketplace, url, version)


def merge_and_finish(repo: Path, branch: str, marketplace: Path, url: str | None, version: str) -> Outcome:
    """Merge the branch's pull request and settle the marketplace, unless the item was dismissed before the merge, or
    its state can't be read (R1-32).

    A dismissal stops the merge but not what follows it: a merged fix with no pin would fail again on every later
    `improve ship`.
    """
    if shiplog.is_dismissed(repo, branch, shiplog.PULL_REQUEST_OPEN):
        return Outcome(True, f"dismissed while it shipped; the pull request stays open: {url}")
    return finish_merged(repo, branch, marketplace, merge_pull_request(repo, branch, url), version)


def ship_published(repo: Path, branch: str, marketplace: Path) -> Outcome:
    """Settle a branch an earlier ship pushed, or was pushing, from its newest pull request's state. Never pushes
    the branch."""
    pull_request = next(iter(pull_requests(repo, branch)), None)
    if pull_request is None:
        return ship_published_without_pr(repo, branch, marketplace)
    if pull_request.state == "OPEN":
        if pull_request.url:
            shiplog.pull_request_opened(repo, branch, pull_request.url)
        reason = published_merge_reason(repo, branch, pull_request)
        note = unpushed_note(repo, branch, imported_sha(repo, branch, pull_request))
        return Outcome(True, f"{awaiting_manual_merge_message(pull_request.url, reason)}{note}")
    if pull_request.state == "CLOSED":
        return closed_outcome(repo, branch)
    if pull_request.state == "MERGED" and pull_request.merge_commit:
        version = version_at(repo, pull_request.head_oid or f"refs/heads/{branch}")
        return finish_merged(repo, branch, marketplace, pull_request, version)
    raise ShipFailure(f"pull request {pull_request.url} is in an unexpected state: {pull_request.state}")


def awaiting_manual_merge_message(url: str, reason: str | None) -> str:
    return f"awaiting manual merge: {url}; reason: {reason or 'merge failed earlier'}"


def published_merge_reason(repo: Path, branch: str, pull_request: PullRequest) -> str | None:
    """Return the manual-merge reason for the published branch, or None when none applies or it can't be read."""
    head = f"refs/heads/{branch}" if branch_tip(repo, branch) else pull_request.head_oid
    try:
        return merge_reason(repo, head) if head else None
    except ShipFailure:
        return None


def origin_branch_sha(repo: Path, branch: str) -> str | None:
    listing = run_step(repo, "ls-remote", "origin", f"refs/heads/{branch}", failure="git ls-remote origin failed")
    return listing.split()[0] if listing else None


def ship_published_without_pr(repo: Path, branch: str, marketplace: Path) -> Outcome:
    """Handle a recorded branch with no pull request.

    When the origin branch is the recorded push, open the missing pull request and go on as for a ready branch.
    When a pending entry's push never reached the origin, drop the entry and ship the branch as ready. Anything
    else is a failure.
    """
    entry = published_entry(repo, branch)
    pushed = entry.get("pushed_sha")
    run_step(repo, *common.NO_BUNDLE_URI, "fetch", "--quiet", "--no-recurse-submodules", "origin",
             failure="git fetch origin failed")
    on_origin = origin_branch_sha(repo, branch)
    if entry.get("pending") and on_origin is None:
        forget_published(repo, branch)
        common.git(repo, "branch", "-D", branch)
        # A dismissal has deleted the quarantine ref that ship_ready's scan would read, so ask about it first.
        shiplog.stop_if_dismissed(repo, branch)
        return ship_ready(repo, branch, marketplace)
    if not pushed or on_origin != pushed:
        raise ShipFailure("published branch has no PR")

    shiplog.stop_if_dismissed(repo, branch, shiplog.PUSHED)
    record_published(repo, branch, entry.get("imported_sha"))
    require_private_text_free(repo, branch, pushed)
    rerun_published_tests(repo, pushed)
    reason = merge_reason(repo, pushed)
    shiplog.stop_if_dismissed(repo, branch, shiplog.PUSHED)
    url = open_pull_request(repo, branch)
    shiplog.pull_request_opened(repo, branch, url)
    if reason:
        return Outcome(True, f"{awaiting_manual_merge_message(url, reason)}; the change needs a manual merge")
    return merge_and_finish(repo, branch, marketplace, url, version_at(repo, pushed))


def closed_outcome(repo: Path, branch: str) -> Outcome:
    """Delete the local branch and the quarantine ref of a branch whose pull request closed unmerged. The origin
    branch is left alone."""
    shiplog.closed_unmerged(repo, branch, None)
    problems = clean_up(repo, branch)
    message = "closed without merge; deleted the local branch and its quarantine ref; the origin branch is kept"
    return Outcome(not problems, "; ".join([message, *problems]))


def unpushed_note(repo: Path, branch: str, published_sha: str | None) -> str:
    """Return "; <n> local commit(s) not pushed" when the quarantine ref moved past what was published."""
    tip = quarantine_tip(repo, branch)
    if tip is None or tip == published_sha:
        return ""
    count = common.git_output(repo, "rev-list", "--count", f"{published_sha}..{tip}") if published_sha else None
    return f"; {count or 'some'} local commit(s) not pushed"


def attempt(ship_one, repo: Path, branch: str, marketplace: Path) -> bool:
    """Ship one branch with ship_one and report the outcome. Return whether it ended as intended."""
    try:
        with budget():
            outcome = ship_one(repo, branch, marketplace)
    except Dismissed as stopped:
        report(repo, branch, f"skipped: {stopped}")
        return True
    except ShipFailure as failure:
        report(repo, branch, f"failed: {failure}")
        return False
    except TooLarge as stopped:
        report(repo, branch, f"failed: the checks stopped: {stopped}")
        return False
    except common.LinkedDirectory:
        raise  # A linked ship-tmp/ stops ship, whatever branch is next (R3-21); `main` prints it and exits 1.
    except Exception as error:  # noqa: BLE001 - one broken branch must not stop the others.
        report(repo, branch, f"failed: unexpected error: {error!r}")
        return False
    report(repo, branch, outcome.message)
    return outcome.intended


def ship_all(config: dict) -> int:
    """With reviews locked out: check the marketplace, then settle every published branch and ship every ready
    one. Published branches go first, so an earlier merge is bumped before a newer one. Both lists are taken
    first, so a branch this run pushes isn't settled again in the same run."""
    problem = marketplace_problem(config)
    if problem:
        print(f"cannot ship: {loop_state.sanitize(problem)}", file=sys.stderr)
        return 1
    marketplace = Path(config["marketplace"])
    state = common.state_dir()
    if common.published_state(state) is None:
        print(f"cannot ship: {loop_state.sanitize(str(state / 'published.json'))} does not parse; fix or move it away",
              file=sys.stderr)
        return 1
    repos = common.configured_repos(config)
    attempts = [(ship_published, repo, branch) for repo in repos for branch in common.published_branches(repo, state)]
    attempts += [(ship_ready, repo, branch) for repo in repos for branch in common.ready_branches(repo, state)]
    if not attempts:
        print("no improvements ready")
    results = [attempt(ship_one, repo, branch, marketplace) for ship_one, repo, branch in attempts]
    return 0 if all(results) else 1


def ship(config: dict) -> int:
    """Ship every ready branch. Return 0 when each merged or was left for manual merge, else non-zero.

    A review imports into the user repos' quarantine refs, so ship refuses while a review holds the run lock,
    saying who holds it (R3-4), and holds the lock itself until it is done. A `cleanup` holding it is waited for
    up to five seconds. Ship sweeps the refs of dismissed items first and last, and once more after it lets go of the
    lock, in case a dismissal came in between (R1-33).
    """
    missing = [tool for tool in SHIP_TOOLS if shutil.which(tool) is None]
    if missing:
        print(f"missing required tools: {', '.join(missing)}", file=sys.stderr)
        return EXIT_MISSING_TOOLS
    problem = common.sandbox_works(sys.platform, SHIP_TEST_PROFILE)
    if problem:
        print(f"cannot run branch tests in a sandbox: {loop_state.sanitize(problem)}", file=sys.stderr)
        return EXIT_MISSING_TOOLS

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
    if request.command in ("review", "auto"):
        commands.require_configured(state)
        if request.command == "review":
            return runner.review_command(state, request.session)
        return runner.auto_command(state)
    if request.command == "pause":
        return commands.pause(state)
    if request.command == "resume":
        return commands.resume(state)
    if request.command in ("timer-on", "timer-off"):
        commands.require_configured(state)
        return timer.timer_on(state) if request.command == "timer-on" else timer.timer_off(state)
    if request.command == "show":
        return commands.show_item(state, request.number, request.as_json)
    if request.command == "dismiss":
        return commands.dismiss_item(state, request.number, request.reason)
    commands.check_state(state)
    return ship(loop_config.load(state))


def main(arguments: list[str]) -> int:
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
