"""List the improvement branches the loop prepared, or ship them with `improve ship`.

`improve` only reads. `improve ship` pushes each ready branch, opens and merges its pull request, and bumps the
marketplace entry. It is the only part of the loop that pushes or calls a GitHub write API.

The worker's agent commits on auto-improve/* branches in per-run clones, and the worker imports them into the user
repo as quarantine refs, refs/improvement-loop/quarantine/<repo>/<suffix>. A ready branch is a quarantine ref ahead of
origin/main whose branch has no published.json entry. Ship creates the branch from its quarantine ref with
update-ref, prepares it in a temporary worktree under <state>/ship-tmp/<run>/, runs its tests there inside the OS
sandbox (sandbox-exec with loop/ship-tests.sb on macOS, bwrap on Linux), records a pending published.json entry,
pushes it and clears the pending flag. A published branch is settled from its pull request's state: an open one is
left for the user to merge, a merged one gets the marketplace bump and cleanup, and a closed one's local refs are
deleted. Nothing here reads or runs git in a worker run directory.

Every git command runs with repo hooks and fsmonitor disabled (common.HARDENING), and diffs and logs pass
--no-ext-diff, so no checkout's configuration runs a program during a ship.
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from typing import Collection, Mapping, NamedTuple

sys.dont_write_bytecode = True
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT))

from loop import common, privacy  # noqa: E402

MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json")
MARKETPLACE_FILE = Path(".claude-plugin") / "marketplace.json"
VERSION = re.compile(r"\d+(?:\.\d+)*")
VERSION_FIELD = re.compile(r'("version"\s*:\s*")[^"\\]*(")')
NO_TESTS_FOUND = 5
TEST_TIMEOUT_SECONDS = 1800
KILL_WAIT_SECONDS = 10
# Each stop is one rebased commit whose only conflicts are manifests; a branch has a handful of commits.
MAX_REBASE_STOPS = 50
SHIP_TOOLS = ("git", "gh")
PR_FIELDS = "number,state,mergeCommit,url,headRefOid,isCrossRepository"
# Manifest keys whose string values name files Claude Code runs or loads, and the prefix those values may use.
EXTENSION_KEYS = ("hooks", "mcpServers", "lspServers")
PLUGIN_ROOT_VARIABLE = "${CLAUDE_PLUGIN_ROOT}/"
MISSING = object()
UNREADABLE = object()
NOT_CONFIGURED = "improvement loop not configured; run install.py"
EXIT_MISSING_TOOLS = 2
EXIT_AGENT_SESSION = 2
EXIT_USAGE = 2
AGENT_SESSION_REFUSAL = "run `improve ship` in your own terminal; it pushes, and agent sessions must not push"
SHIP_TEST_PROFILE = PLUGIN_ROOT / "loop" / "ship-tests.sb"
EXIT_WORKER_RUNNING = 3
GUIDE = PLUGIN_ROOT / "docs" / "improvement-loop.md"
HELP_WORDS = ("-h", "--help", "help")
SHIP_HELP_WORDS = ("-h", "--help")
HELP = """\
improve - propose and ship fixes to your code

After a Claude Code session ends, a background Claude session reviews it and
prepares fixes on local branches. Nothing is pushed until you run
`improve ship`. Today the loop fixes the plugin repos you chose when you
installed it.

Usage:
  improve
  improve ship
  improve -h | --help | help

Commands:
  improve         List what the loop prepared: each ready branch with its
                  commit subjects and status, each branch awaiting merge, and
                  any failed runs. It only reads.
  improve ship    Publish the ready branches. It runs their tests, pushes
                  them, opens and merges pull requests and updates the
                  marketplace. Run it in your own terminal. For the steps,
                  run `improve ship --help`.

Options:
  -h, --help, help
                  Print this help and exit. It changes nothing.

Examples:
  improve                  See what is ready.
  improve ship --help      Read what shipping does before you run it.
  improve ship             Ship everything that is ready.

State directory:
  {state}

Guide:
  {guide}
"""
SHIP_HELP = """\
improve ship - publish the fixes the loop prepared

Usage:
  improve ship
  improve ship -h | --help

Run it in your own terminal. It pushes branches and merges pull requests, so
it refuses to run inside an agent session.

For each ready branch, in this order:
  1. Scan the branch for private text and for changes under .github/. A
     branch that fails either is blocked and nothing is pushed.
  2. Rebase it onto origin/main, raise the version if needed and check the
     plugin manifests.
  3. Run the repo's tests in an OS sandbox, if it has a tests/ folder.
  4. Push the branch and open a pull request.
  5. Merge the pull request with a squash merge.
  6. Point the marketplace entry at the merge commit, push the marketplace,
     and delete the branch on origin and in your repo.

Before it starts, ship checks that the marketplace checkout is on main with
nothing uncommitted or unpushed. It first settles branches an earlier ship
published.

Changes you merge yourself:
  Ship opens the pull request, prints its URL and leaves the merge to you
  when the change touches the loop's own files, the guard hooks, any hooks,
  MCP or LSP registration or an agent definition, weakens a deny rule, or
  deletes a test file. After you merge it, run `improve ship` again to
  update the marketplace and clean up.

Exit codes:
  0  Each branch was merged or left for you to merge, or none was ready.
  1  A branch failed or was blocked, or the marketplace can't take a bump.
  2  Not run in your own terminal, git or gh is missing, the test sandbox
     doesn't work, or the arguments are wrong.
  3  The background worker is running. Try again later.

Example:
  improve ship        Publish every ready branch.
"""


class ShipFailure(Exception):
    """A step failed, so the branch is kept and `improve ship` exits 1."""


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
    except (ValueError, AttributeError):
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
    fetched = common.git(path, "fetch", "--quiet", "origin")
    if fetched.returncode != 0:
        return f"git fetch origin failed in {path}: {fetched.stderr.strip()}"
    ahead = common.git_output(path, "rev-list", "--count", "refs/remotes/origin/main..refs/heads/main")
    if ahead != "0":
        return f"marketplace has unpushed commits in {path}"
    return None


def marketplace_document_problem(path: Path) -> str | None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        return f"{path} is not readable JSON: {error}"
    return None if isinstance(document, dict) else f"{path} does not hold a JSON object"


# Privacy scan and manual-merge rules


def privacy_hits(checkout: Path, branch: str, head: str) -> list[str]:
    """Scan everything the branch would publish: its name and every commit from origin/main to head, as text.

    `--format=fuller` shows the committer as well as the author, `--cc` shows merge commits' own changes and
    `--text` shows files git would treat as binary.
    """
    log = run_inspection(checkout, "log", "-p", "--cc", "--text", "--format=fuller", "--no-color",
                         f"{common.BASE_REF}..{head}", failure="blocked: privacy scan could not read the branch")
    return privacy.scan(f"{branch}\n{log}", common.private_terms())


def require_private_text_free(checkout: Path, branch: str, head: str) -> None:
    hits = privacy_hits(checkout, branch, head)
    if hits:
        raise ShipFailure(f"blocked: privacy ({', '.join(hits)})")


def changed_files(checkout: Path, base: str, head: str) -> list[tuple[str, str]]:
    """Return the (status, path) pairs changed from base to head, renames detected. A rename lists both paths."""
    listing = run_inspection(checkout, "diff", "--no-color", "--name-status", "-M", base, head,
                             failure="could not list the changed files")
    return privacy.parse_name_status(listing)


def require_no_ci_changes(checkout: Path, head: str) -> None:
    """Raise ShipFailure with the `blocked: ...` status when the change from origin/main to head touches `.github/`.

    A workflow runs on push with the branch's token, so this check must come before any push.
    """
    base = run_step(checkout, "merge-base", common.BASE_REF, head, failure="could not find the merge base")
    status = privacy.ci_block_reason(changed_files(checkout, base, head))
    if status:
        raise ShipFailure(status)


def merge_reason(checkout: Path, head: str) -> str | None:
    """Return why the change from origin/main to head needs a manual merge, or None. Renames are detected."""
    base = run_step(checkout, "merge-base", common.BASE_REF, head, failure="could not find the merge base")
    diff_text = run_inspection(checkout, "diff", "--no-color", "-M", base, head, failure="could not read the diff")
    changed = changed_files(checkout, base, head)
    return privacy.manual_merge_reason(
        changed, diff_text, protected_paths(checkout, base), deny_regressions(checkout, base, head, changed)
    )


def protected_paths(checkout: Path, base: str) -> list[str]:
    """Return the repo-relative paths the base manifests register under hooks, mcpServers or lspServers.

    A path that names a directory in base ends in "/", so it protects everything under it.
    """
    values = []
    for manifest in MANIFESTS:
        document = json_at(checkout, base, manifest)
        if isinstance(document, dict):
            values += [text for key in EXTENSION_KEYS for text in string_values(document.get(key))]
    candidates = dict.fromkeys(path for text in values for path in referenced_paths(text))
    return [as_directory(checkout, base, path) for path in candidates]


def string_values(value: object) -> list[str]:
    """Return every string in a JSON value, however deeply nested in objects and lists."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in string_values(item)]
    if isinstance(value, list):
        return [text for item in value for text in string_values(item)]
    return []


def referenced_paths(text: str) -> list[str]:
    """Return the repo-relative paths a manifest string names: the whole string, and each word of a command that
    starts with ${CLAUDE_PLUGIN_ROOT}/, without a leading "./". Absolute paths and empty names are dropped."""
    words = [word.strip("\"'") for word in text.split() if PLUGIN_ROOT_VARIABLE in word]
    paths = [path.strip().removeprefix(PLUGIN_ROOT_VARIABLE).removeprefix("./") for path in (text, *words)]
    return [path for path in paths if path not in ("", ".") and not path.startswith("/")]


def as_directory(checkout: Path, base: str, path: str) -> str:
    if path.endswith("/"):
        return path
    kind = common.git_output(checkout, "cat-file", "-t", f"{base}:{path}")
    return f"{path}/" if kind == "tree" else path


def deny_regressions(checkout: Path, base: str, head: str, changed: list[tuple[str, str]]) -> list[str]:
    """Return the changed JSON files, present in base and head, where a key containing "deny" lost something.

    A renamed file's base JSON comes from its source path.
    """
    pairs = dict.fromkeys(pair for pair in base_and_head_paths(changed) if pair[1].endswith(".json"))
    return [
        head_path for base_path, head_path in pairs
        if weakens_deny(json_at(checkout, base, base_path), json_at(checkout, head, head_path))
    ]


def base_and_head_paths(changed: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Pair each changed path with the path it had in base: a rename's source and destination arrive as consecutive
    entries with the same R status; every other path keeps its name."""
    pairs, index = [], 0
    while index < len(changed):
        status, path = changed[index]
        renamed = status.startswith("R") and index + 1 < len(changed) and changed[index + 1][0] == status
        pairs.append((path, changed[index + 1][1]) if renamed else (path, path))
        index += 2 if renamed else 1
    return pairs


def json_at(checkout: Path, ref: str, path: str) -> object:
    """Return a file's parsed JSON at ref, MISSING when the file is absent, or UNREADABLE when it isn't JSON."""
    text = common.git_output(checkout, "cat-file", "-p", f"{ref}:{path}")
    if text is None:
        return MISSING
    try:
        return json.loads(text)
    except ValueError:
        return UNREADABLE


def weakens_deny(base: object, head: object) -> bool:
    """Tell whether head drops part of any deny value in base. An unreadable head drops everything."""
    if base is MISSING or base is UNREADABLE or head is MISSING:
        return False
    return any(not covers(value_at(head, path), value) for path, value in deny_values(base))


def deny_values(document: object, path: tuple = ()) -> list[tuple[tuple, object]]:
    """Return (key path, value) for every key whose name contains "deny", at any depth."""
    if isinstance(document, list):
        return [found for index, item in enumerate(document) for found in deny_values(item, (*path, index))]
    if not isinstance(document, dict):
        return []
    found = []
    for key, value in document.items():
        found += [((*path, key), value)] if "deny" in str(key).lower() else deny_values(value, (*path, key))
    return found


def value_at(document: object, path: tuple) -> object:
    for step in path:
        if isinstance(document, dict) and step in document:
            document = document[step]
        elif isinstance(document, list) and isinstance(step, int) and step < len(document):
            document = document[step]
        else:
            return MISSING
    return document


def covers(head: object, base: object) -> bool:
    """Tell whether head keeps all of base: every list element, every object key recursively, or the same value."""
    if isinstance(base, list):
        return isinstance(head, list) and all(item in head for item in base)
    if isinstance(base, dict):
        return isinstance(head, dict) and all(key in head and covers(head[key], value) for key, value in base.items())
    return head == base


# Listing


def branch_status(repo: Path, branch: str) -> str:
    head = common.quarantine_ref(repo, branch)
    try:
        require_private_text_free(repo, branch, head)
        require_no_ci_changes(repo, head)
        reason = merge_reason(repo, head)
    except ShipFailure as failure:
        return str(failure)
    return f"manual merge: {reason}" if reason else "ready"


def commit_subjects(repo: Path, branch: str) -> list[str]:
    span = f"{common.BASE_REF}..{common.quarantine_ref(repo, branch)}"
    result = common.git(repo, *common.inspection_arguments("log", "--format=%s", span))
    return result.stdout.splitlines() if result.returncode == 0 else []


def describe_branch(repo: Path, branch: str) -> str:
    subjects = "".join(f"\n    - {subject}" for subject in commit_subjects(repo, branch))
    return f"{repo.name}  {branch}  {branch_status(repo, branch)}{subjects}"


def list_ready(config: dict) -> int:
    """Print each ready branch with its commit subjects and status, then the published branches awaiting merge
    and any failed loop runs. Changes nothing."""
    state = common.state_dir()
    repos = common.configured_repos(config)
    descriptions = [describe_branch(repo, branch) for repo in repos for branch in common.ready_branches(repo, state)]
    descriptions += [f"{repo.name}  {branch}  awaiting merge" for repo in repos
                     for branch in common.published_branches(repo, state)]
    print("\n".join(descriptions) if descriptions else "no improvements ready")
    failed = common.failed_run_count(state)
    if failed > 0:
        print(common.failed_runs_message(state, failed))
    return 0


# Running git and gh


def report(repo: Path, branch: str, message: str) -> None:
    print(f"{repo.name} {branch}: {message}", flush=True)


def run_inspection(checkout: Path, subcommand: str, *arguments: str, failure: str) -> str:
    """Run a diff or log of branch content with common.inspection_arguments, raising ShipFailure on failure."""
    result = common.git(checkout, *common.inspection_arguments(subcommand, *arguments))
    if result.returncode != 0:
        raise ShipFailure(f"{failure}: {(result.stderr or result.stdout).strip()}")
    return result.stdout.strip()


def run_step(repo: Path, *arguments: str, failure: str, env: dict | None = None) -> str:
    """Run git in a checkout and return its stdout, raising ShipFailure with git's message on failure."""
    result = common.git(repo, *arguments, env=env)
    if result.returncode != 0:
        raise ShipFailure(f"{failure}: {(result.stderr or result.stdout).strip()}")
    return result.stdout.strip()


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
    except ValueError as error:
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
    for line in listing.splitlines():
        current = Path(line.removeprefix("worktree ")) if line.startswith("worktree ") else current
        if line == f"branch refs/heads/{branch}":
            return current
    return None


def main_worktree(repo: Path) -> Path | None:
    listing = common.git_output(repo, "worktree", "list", "--porcelain") or ""
    first = next((line for line in listing.splitlines() if line.startswith("worktree ")), None)
    return Path(first.removeprefix("worktree ")) if first else None


class ShipRun(NamedTuple):
    """One ship test run's directories: the worktree, and the private temp directory and home its tests get."""

    worktree: Path
    tmp: Path
    home: Path


def ship_layout(state: Path, run: str) -> tuple[Path, Path, Path]:
    """Return (worktree, tmp, home) for a ship run: siblings under <state>/ship-tmp/<run>/.

    The worktree is never inside the temp directory, because hook_end skips sessions whose cwd is under TMPDIR.
    """
    base = Path(state) / "ship-tmp" / run
    return base / "worktree", base / "tmp", base / "home"


@contextmanager
def ship_worktree(repo: Path, ref: str, detach: bool = False):
    """Yield a ShipRun whose worktree of the user repo has ref checked out, in a fresh <state>/ship-tmp/<run>/.

    The whole run directory is removed afterwards, whatever happens.
    """
    parent = common.make_private_directory(common.state_dir().resolve() / "ship-tmp")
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
        if run.worktree.exists():
            common.git(repo, "worktree", "remove", "--force", str(run.worktree))
        shutil.rmtree(base, ignore_errors=True)
        common.git(repo, "worktree", "prune")


# The rebase, version and test rules below have a companion statement for the headless subagent in prompt.md §4
# ("Change"). Change both together.


def rebase_onto_origin_main(checkout: Path) -> None:
    """Rebase the checked-out branch onto origin/main, resolving conflicts that touch only the manifests.

    A manifest conflict means origin/main released a version meanwhile, so the branch takes origin/main's manifest
    at the next patch version. Any other failure aborts the rebase and raises ShipFailure with git's message.
    """
    result = common.git(checkout, "rebase", "--quiet", common.BASE_REF)
    try:
        for _ in range(MAX_REBASE_STOPS):
            if result.returncode == 0:
                return
            resolve_manifest_conflicts(checkout, result)
            # Git skips the editor for ":" without running a program, so no `true` binary is needed on PATH.
            result = common.git(checkout, "rebase", "--continue", env={"GIT_EDITOR": ":"})
        raise ShipFailure(f"rebase onto origin/main stopped more than {MAX_REBASE_STOPS} times")
    except ShipFailure:
        common.git(checkout, "rebase", "--abort")
        raise


def resolve_manifest_conflicts(checkout: Path, stopped: subprocess.CompletedProcess) -> None:
    """Resolve a rebase stop whose only conflicts are manifests, or raise ShipFailure for any other stop."""
    listing = common.git(checkout, *common.inspection_arguments("diff", "--name-only", "--diff-filter=U"))
    conflicted = listing.stdout.splitlines() if listing.returncode == 0 else []
    if not conflicted or not set(conflicted) <= set(MANIFESTS):
        listing = f" (conflicts: {', '.join(conflicted)})" if conflicted else ""
        message = (stopped.stderr or stopped.stdout).strip()
        raise ShipFailure(f"rebase onto origin/main failed{listing}; rebase aborted: {message}")

    version = next_patch_over_origin_main(checkout)
    for path in conflicted:
        upstream = committed_text(checkout, common.BASE_REF, path)
        (checkout / path).write_text(manifest_with_version(upstream, version), encoding="utf-8")
    run_step(checkout, "add", "--", *conflicted, failure="could not stage the resolved manifests")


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
        (checkout / path).write_text(manifest_with_version(current, version), encoding="utf-8")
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
    passes."""
    if not (run.worktree / "tests").is_dir():
        return
    real_home = Path(os.environ.get("HOME") or Path.home())
    environment = ship_test_environment(os.environ, run.tmp, run.home)
    common_dir = git_common_dir(run.worktree)
    try:
        for pattern in ((), ("-p", "*_test.py")):
            # The preflight checks this same resolved interpreter inside the sandbox.
            command = [os.path.realpath(sys.executable), "-B", "-m", "unittest", "discover", "-s", "tests", *pattern]
            wrapped = sandboxed_command(sys.platform, command, run.worktree, run.tmp, run.home, real_home,
                                        SHIP_TEST_PROFILE, git_common_dir=common_dir)
            run_test_command(wrapped, command, run.worktree, environment)
    finally:
        shutil.rmtree(environment["GH_CONFIG_DIR"], ignore_errors=True)


def run_test_command(wrapped: list[str], command: list[str], checkout: Path, environment: dict) -> None:
    """Run the wrapped test command in a new session. On timeout, kill its whole process group and raise
    ShipFailure, so nothing the tests started outlives the run."""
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
        kill_process_group(process)
        raise ShipFailure(f"tests timed out: {description}") from timeout
    if process.returncode not in (0, NO_TESTS_FOUND):
        raise ShipFailure(f"tests failed: {description}\n{stderr.strip()[-2000:]}")


def kill_process_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    # A process that left the group could keep the pipes open, so the wait is bounded.
    try:
        process.communicate(timeout=KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()


def prepare_branch(repo: Path, branch: str) -> str:
    """Rebase the branch, settle its version, check the manifests and run the tests. Return its version."""
    run_step(repo, "fetch", "--quiet", "origin", failure="git fetch origin failed")
    with ship_worktree(repo, branch) as run:
        rebase_onto_origin_main(run.worktree)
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
        record_published(repo, branch, common.git_output(repo, "rev-parse", "--verify", quarantined), pending=True)
        # A plain push fails rather than replace a same-named branch already on the origin. Every push in ship passes
        # --no-follow-tags, so push.followTags can't publish a tag that only exists locally.
        refspec = f"refs/heads/{branch}:refs/heads/{branch}"
        run_step(repo, "push", "--quiet", "--no-follow-tags", "-u", "origin", refspec, failure="git push failed")
    except Exception:
        forget_published(repo, branch)
        common.git(repo, "branch", "-D", branch)
        raise
    record_published(repo, branch, published_entry(repo, branch).get("imported_sha"))
    return version, reason


def record_published(repo: Path, branch: str, imported: str | None, pending: bool = False) -> None:
    """Record the branch in published.json with the sha pushed, or about to be pushed, and the quarantine tip it
    came from."""
    state = common.state_dir()
    entries = common.read_published(state)
    entry = {"repo": str(repo), "branch": branch, "pushed_sha": branch_tip(repo, branch)}
    if imported:
        entry["imported_sha"] = imported
    if pending:
        entry["pending"] = True
    entries[common.published_key(repo, branch)] = entry
    common.write_published(state, entries)


def forget_published(repo: Path, branch: str) -> None:
    state = common.state_dir()
    entries = common.read_published(state)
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
    run_step(marketplace, "pull", "--quiet", "--ff-only", "origin", "main",
             failure="marketplace git pull --ff-only failed")
    repo_url = run_step(repo, "remote", "get-url", "origin", failure="could not read the origin URL")
    target = common.normalize_repo_url(repo_url)
    document = json.loads((marketplace / MARKETPLACE_FILE).read_text(encoding="utf-8"))
    entries = matching_entries(document, target) if target else []
    if not entries:
        return f"no marketplace entry matches {repo_url}; marketplace not bumped"

    run_step(repo, "fetch", "--quiet", "origin", failure="git fetch origin failed")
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
        run_step(marketplace, "push", "--quiet", "--no-follow-tags", "origin", "main",
                 failure="marketplace push failed")
    except ShipFailure:
        common.git(marketplace, "reset", "--quiet", "--hard", start)
        raise


def delete_remote_branch(repo: Path, branch: str) -> str | None:
    """Delete the merged branch on the origin. Return a problem to report, or None."""
    result = common.git(repo, "push", "--quiet", "--no-follow-tags", "origin", "--delete", branch)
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
        removed = common.git(checkout, "worktree", "remove", str(worktree))
        if removed.returncode != 0:
            problems.append(f"could not remove worktree {worktree}: {removed.stderr.strip()}")
    deleted = common.git(checkout, "branch", "-D", branch)
    if deleted.returncode != 0:
        problems.append(f"could not delete {branch} in {checkout}: {deleted.stderr.strip()}")
    return problems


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
    try:
        summary = ship_to_marketplace(marketplace, repo, merged.merge_commit, version)
    except (ShipFailure, OSError, ValueError) as failure:
        raise ShipFailure(f"merged; marketplace bump failed (sha {merged.merge_commit}): {failure}") from failure

    notes = [f"merged {merged.url}", summary]
    remote_problem = delete_remote_branch(repo, branch)
    if remote_problem:
        notes.append(remote_problem)
    tip = quarantine_tip(repo, branch)
    if tip is not None and tip != imported_sha(repo, branch, merged):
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
    existing = pull_requests(repo, branch)
    if existing:
        raise ShipFailure(f"unexpected existing PR for an unpublished branch: {existing[0].url}")

    version, reason = import_and_prepare(repo, branch, quarantined)
    url = open_pull_request(repo, branch)
    if reason:
        return Outcome(True, f"{awaiting_manual_merge_message(url, reason)}; the change needs a manual merge")
    return finish_merged(repo, branch, marketplace, merge_pull_request(repo, branch, url), version)


def ship_published(repo: Path, branch: str, marketplace: Path) -> Outcome:
    """Settle a branch an earlier ship pushed, or was pushing, from its newest pull request's state. Never pushes
    the branch."""
    pull_request = next(iter(pull_requests(repo, branch)), None)
    if pull_request is None:
        return ship_published_without_pr(repo, branch, marketplace)
    if pull_request.state == "OPEN":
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
    run_step(repo, "fetch", "--quiet", "origin", failure="git fetch origin failed")
    on_origin = origin_branch_sha(repo, branch)
    if entry.get("pending") and on_origin is None:
        forget_published(repo, branch)
        common.git(repo, "branch", "-D", branch)
        return ship_ready(repo, branch, marketplace)
    if not pushed or on_origin != pushed:
        raise ShipFailure("published branch has no PR")

    record_published(repo, branch, entry.get("imported_sha"))
    require_private_text_free(repo, branch, pushed)
    rerun_published_tests(repo, pushed)
    reason = merge_reason(repo, pushed)
    url = open_pull_request(repo, branch)
    if reason:
        return Outcome(True, f"{awaiting_manual_merge_message(url, reason)}; the change needs a manual merge")
    merged = merge_pull_request(repo, branch, url)
    return finish_merged(repo, branch, marketplace, merged, version_at(repo, pushed))


def closed_outcome(repo: Path, branch: str) -> Outcome:
    """Delete the local branch and the quarantine ref of a branch whose pull request closed unmerged. The origin
    branch is left alone."""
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
        outcome = ship_one(repo, branch, marketplace)
    except ShipFailure as failure:
        report(repo, branch, f"failed: {failure}")
        return False
    except Exception as error:  # noqa: BLE001 - one broken branch must not stop the others.
        report(repo, branch, f"failed: unexpected error: {error!r}")
        return False
    report(repo, branch, outcome.message)
    return outcome.intended


def ship_all(config: dict) -> int:
    """With the worker locked out: check the marketplace, then settle every published branch and ship every ready
    one. Published branches go first, so an earlier merge is bumped before a newer one. Both lists are taken
    first, so a branch this run pushes isn't settled again in the same run."""
    problem = marketplace_problem(config)
    if problem:
        print(f"cannot ship: {problem}", file=sys.stderr)
        return 1
    marketplace = Path(config["marketplace"])
    state = common.state_dir()
    repos = common.configured_repos(config)
    attempts = [(ship_published, repo, branch) for repo in repos for branch in common.published_branches(repo, state)]
    attempts += [(ship_ready, repo, branch) for repo in repos for branch in common.ready_branches(repo, state)]
    if not attempts:
        print("no improvements ready")
    results = [attempt(ship_one, repo, branch, marketplace) for ship_one, repo, branch in attempts]
    return 0 if all(results) else 1


def start_worker_if_queued(state: Path) -> None:
    """Start the worker detached when sessions are queued, as the SessionEnd hook does, unless
    IMPROVEMENT_LOOP_SPAWN=0. Sessions that ended during the ship found the lock held and are still waiting."""
    queue = state / "queue"
    if os.environ.get("IMPROVEMENT_LOOP_SPAWN") == "0" or not queue.is_dir() or not any(queue.glob("*.json")):
        return
    subprocess.Popen(
        [sys.executable, str(PLUGIN_ROOT / "loop" / "worker.py")],
        start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def worker_running_message(state: Path) -> str:
    """Name the agent pid the worker wrote into worker.lock, when it can be read."""
    try:
        pid = (state / "worker.lock").read_text(encoding="utf-8").strip()
    except OSError:
        pid = ""
    # ship can't tell the agent from a descendant that kept the lock's descriptor, so the clause is always there.
    return (f"worker running (pid {pid or 'unknown'}); try again later "
            "(a process started by the agent may still hold the lock)")


def ship(config: dict) -> int:
    """Ship every ready branch. Return 0 when each merged or was left for manual merge, else non-zero.

    The worker imports into the user repos' quarantine refs, so ship refuses while a worker holds worker.lock, naming
    the pid the worker wrote there, and holds the lock itself until it is done. Then it starts the worker for any
    session queued meanwhile.
    """
    missing = [tool for tool in SHIP_TOOLS if shutil.which(tool) is None]
    if missing:
        print(f"missing required tools: {', '.join(missing)}", file=sys.stderr)
        return EXIT_MISSING_TOOLS
    problem = common.sandbox_works(sys.platform, SHIP_TEST_PROFILE)
    if problem:
        print(f"cannot run branch tests in a sandbox: {problem}", file=sys.stderr)
        return EXIT_MISSING_TOOLS

    state = common.state_dir()
    lock = common.acquire_worker_lock(state)
    if lock is None:
        print(worker_running_message(state), file=sys.stderr)
        return EXIT_WORKER_RUNNING
    with lock:
        result = ship_all(config)
    start_worker_if_queued(state)
    return result


def help_text(arguments: list[str]) -> str | None:
    """Return the help for a help request, or None when the arguments aren't one."""
    if len(arguments) == 1 and arguments[0] in HELP_WORDS:
        return HELP.format(state=common.state_dir().absolute(), guide=GUIDE)
    if len(arguments) == 2 and arguments[0] == "ship" and arguments[1] in SHIP_HELP_WORDS:
        return SHIP_HELP
    return None


def first_unknown_argument(arguments: list[str]) -> str:
    """Return the first argument that isn't part of `improve`, `improve ship` or a help request."""
    known = 1 if arguments[0] in ("ship", *HELP_WORDS) else 0
    if arguments[0] == "ship" and len(arguments) > 1 and arguments[1] in SHIP_HELP_WORDS:
        known = 2
    return arguments[known]


def main(arguments: list[str]) -> int:
    text = help_text(arguments)
    if text is not None:
        print(text, end="")
        return 0
    if arguments not in ([], ["ship"]):
        print(f"improve: unknown argument: {first_unknown_argument(arguments)}; run `improve --help` for usage",
              file=sys.stderr)
        return EXIT_USAGE
    if arguments == ["ship"] and os.environ.get("CLAUDECODE"):
        # This prevents an agent from running ship by accident. It is not a barrier: removing the variable gets past it.
        print(AGENT_SESSION_REFUSAL, file=sys.stderr)
        return EXIT_AGENT_SESSION
    config = common.load_config()
    if config is None:
        print(NOT_CONFIGURED, file=sys.stderr)
        return 0
    return ship(config) if arguments == ["ship"] else list_ready(config)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
