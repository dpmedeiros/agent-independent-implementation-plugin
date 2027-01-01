"""The checks a change must pass before it can ship, run against a commit in the user's repo.

A listing runs them once per change, outside the state lock, and stores the result with the item; `improve ship`
runs them again before anything leaves the machine. Every git command runs with repo hooks and fsmonitor disabled
(common.HARDENING), and diffs and logs pass --no-ext-diff, so no checkout's configuration runs a program.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json
from pathlib import Path
import re
import subprocess
import time
from typing import NamedTuple

from loop import common, folders, privacy, sessiongit

MANIFESTS = privacy.MANIFEST_FILES
# The manifest that names the repo that holds the loop's own files, and its name (N3 of Release 5), the first found.
LOOP_MANIFESTS = (".claude-plugin/plugin.json", "plugin.json")
LOOP_PLUGIN_NAME = "independent-implementation"
SKILL_FILE = "SKILL.md"
# Manifest keys whose string values name files Claude Code runs or loads.
EXTENSION_KEYS = ("hooks", "mcpServers", "lspServers", "agents")
# Manifest keys that only describe the plugin. A change to any other key may add something Claude Code loads or runs.
DESCRIPTIVE_KEYS = ("name", "version", "description", "author", "homepage", "repository", "license", "keywords")
REGULAR_FILE_MODES = ("100644", "100755")
DIRECTORY_MODE = "040000"
# Either spelling of the plugin root in a registered string, with any modifier, in any letter case (R1-74).
PLUGIN_ROOT_SPELLING = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT[^}]*\}|\$CLAUDE_PLUGIN_ROOT(?![A-Za-z0-9_])", re.IGNORECASE)
# What is removed from a registered string and from a changed name before they are compared, and the dot segments that
# are resolved in a registered string. A `..` segment never takes a plugin root with it.
QUOTES_AND_BACKSLASHES = re.compile(r"""["'\\]""")
EXTRA_SLASHES = re.compile(r"/{2,}")
CURRENT_DIRECTORY = re.compile(r"/(?:\./)+")
PARENT_DIRECTORY = re.compile(r"/[^/{}$]+/\.\./")
# The registered string is searched after each of this many single `/../` resolutions (R1-79), and its last search
# follows up to this many passes that resolve every one. The manifests are the base's, not the branch's.
RESOLUTION_LIMIT = 16
# A character that can continue a file name. After a changed path, any other character, or the end of the string, ends
# the name, so a separator, a space or a quote can't hide it (R1-74).
NON_NAME_CHARACTER = re.compile(r"[^\w.+@%~-]")
MISSING = object()
UNREADABLE = object()
# What the git commands that check a branch's commits may use (R3-20): each one, and all of one fix's together.
COMMAND_SECONDS, COMMAND_BYTES = 30, 64 * 1024 * 1024
FIX_SECONDS, FIX_BYTES = 60, 128 * 1024 * 1024
# The most characters of a result's `detail`, and the most paths and bytes of path names a check reads (K20).
DETAIL_LIMIT = 500
NAME_LIMIT, NAME_TEXT_LIMIT, PATH_LIMIT = 1_000_000, 64 * 2**20, 4096
READY = "ready"
UNSAFE_FILE = "unsafe-file"
PROTECTED = "protected-path"
OUTSIDE_ALLOWLIST = "outside-allowlist"
UNREADABLE_BRANCH = "blocked: privacy scan could not read the branch"
SKIPPED_CHECKS = "a commit message asks GitHub to skip its checks"
SKIP_MARKER = re.compile(r"\[(?:skip ci|ci skip|no ci|skip actions|actions skip)\]|^skip-checks: *true[ \t\r]*$",
                         re.IGNORECASE | re.MULTILINE)


class ShipFailure(Exception):
    """A step failed, so the branch is kept and `improve ship` exits 1."""


class TooLarge(Exception):
    """A check reached a limit (R3-20). The text says which, and is what the item's `detail` shows."""


class Budget:
    """What is left of one fix's time and output; each command takes what it used from it."""

    def __init__(self, fetch_missing: bool) -> None:
        self.seconds, self.size = float(FIX_SECONDS), FIX_BYTES
        self.fetch_missing = fetch_missing


# The budget of the fix being checked, or None between fixes: a command run then gets one of its own.
active: Budget | None = None


@contextmanager
def budget(fetch_missing: bool = False):
    """Open the budget of one fix: every inspect_git inside it shares FIX_SECONDS and FIX_BYTES. One already open
    stays, so a check run inside another counts against the same fix. `fetch_missing` lets the fix's commands download
    objects the checkout lacks, which `improve ship` allows and the listing and reviews don't (R3-20)."""
    global active
    if active is not None:
        yield active
        return
    active = Budget(fetch_missing)
    try:
        yield active
    finally:
        active = None


def seconds_text(count: int) -> str:
    return f"{count} second" if count == 1 else f"{count} seconds"


def inspect_git(checkout: Path, *arguments: str, stdin: bytes | None = None,
                env: dict | None = None) -> subprocess.CompletedProcess:
    """Run a git command that reads a branch's commits, within R3-20's limits, and return its output as bytes. Raises
    TooLarge when a limit is reached. A command that fails any other way is the result's, as in common.git_raw. `env`
    adds variables to the command's environment."""
    with budget() as fix:
        seconds, size = min(COMMAND_SECONDS, fix.seconds), min(COMMAND_BYTES, fix.size)
        started = time.monotonic()
        try:
            result = common.git_within(checkout, *arguments, seconds=seconds, text=False, max_output=size,
                                       memory=sessiongit.MEMORY_LIMIT, stdin=stdin,
                                       env={**({} if fix.fetch_missing else common.BOUNDED_ENVIRONMENT), **(env or {})},
                                       drop=common.LOCATING_VARIABLES)
        except subprocess.TimeoutExpired:
            raise TooLarge(f"git ran out of time after {seconds_text(COMMAND_SECONDS)}" if seconds == COMMAND_SECONDS
                           else f"the checks ran out of time after {seconds_text(FIX_SECONDS)}") from None
        except common.OutputTooLarge:
            raise TooLarge(f"git printed more than {COMMAND_BYTES // 2**20} MiB" if size == COMMAND_BYTES
                           else f"the checks read more than {FIX_BYTES // 2**20} MiB from git") from None
        finally:
            fix.seconds -= time.monotonic() - started
    fix.size -= len(result.stdout) + len(result.stderr)
    if result.returncode != 0 and b"Out of memory" in result.stderr:
        raise TooLarge("git ran out of memory")
    return result


class CheckFields(NamedTuple):
    sha: str
    status: str
    detail: str | None
    github_only: bool | None
    rules: int


class Check(CheckFields):
    """What the listing checks found for a change at one commit. `status` is `ready`, `protected-path`,
    `outside-allowlist`, `privacy`, `ci-config` or `too-large`; `detail` names the paths or the kinds and places of the
    matches behind a status other than `ready`, or the limit a `too-large` check reached, in at most DETAIL_LIMIT
    characters; `github_only` says the change touches this plugin's own loop files, and is None for a status that
    stopped the checks before they looked; `rules` is the version of the merge rules that made the result."""

    __slots__ = ()

    def __new__(cls, sha: str, status: str, detail: str | None, github_only: bool | None,
                rules: int = common.CHECK_RULES):
        return super().__new__(cls, sha, status, None if detail is None else detail[:DETAIL_LIMIT], github_only, rules)


def base_of(checkout: Path) -> str:
    """Return the ref of the checkout's default branch (H6). Raises ShipFailure when it can't be told, and TooLarge when
    reading it reached a limit of R3-19."""
    try:
        base = common.base_ref(checkout)
    except common.CheckoutUnreadable as problem:
        raise TooLarge(str(problem)) from None
    if base is None:
        raise ShipFailure(common.NO_DEFAULT_BRANCH)
    return base


def run_inspection(checkout: Path, subcommand: str, *arguments: str, failure: str) -> str:
    """Run a diff or log of branch content with common.inspection_arguments, raising ShipFailure on failure."""
    result = common.as_text(inspect_git(checkout, *common.inspection_options(subcommand, *arguments)))
    if result.returncode != 0:
        raise ShipFailure(f"{failure}: {problem_text(result)}")
    return result.stdout.strip()


def inspect_step(checkout: Path, *arguments: str, failure: str) -> str:
    """Run a read of a branch's commits with inspect_git and return its stdout, raising ShipFailure on failure."""
    result = common.as_text(inspect_git(checkout, *arguments))
    if result.returncode != 0:
        raise ShipFailure(f"{failure}: {problem_text(result)}")
    return result.stdout.strip()


def run_step(repo: Path, *arguments: str, failure: str, env: dict | None = None) -> str:
    """Run git in a checkout and return its stdout, raising ShipFailure with git's message on failure. It has no limit:
    it is for `improve.py`'s own steps, such as `push`; the checks of a branch's commits use inspect_step (R3-20)."""
    result = common.git(repo, *arguments, env=env)
    if result.returncode != 0:
        raise ShipFailure(f"{failure}: {problem_text(result)}")
    return result.stdout.strip()


def problem_text(result: subprocess.CompletedProcess) -> str:
    """Return what a failed command said, as a message holds it (H10)."""
    return common.failure_text(result.stderr or result.stdout)


# Privacy scan and manual-merge rules


def privacy_hits(checkout: Path, branch: str, head: str, folder_base: str | None = None) -> list[str]:
    """Scan everything the branch would publish: its name and every commit from the default branch to head. Return each
    match as its kind and its place, none of the text found, at most MATCH_LIMIT of them.

    The commits are read in parts, because each shows what the others hide (R1-62). The patch, as git prints it for
    the commits: `--cc` shows a merge only where it differs from every parent, `--text` prints a file git would call
    binary as text, and `core.quotePath=false` prints each name as it is. Each commit object's bytes as git pushes
    them, which hold what the patch leaves out: an extra header, text after a NUL, a message in another character
    set; its header and its message are scanned apart. And the paths each commit changes, unquoted, since git's quoting
    puts digits beside a non-ASCII letter. A commit that can't be read as text is a hit of its own.
    """
    base = folder_base or base_of(checkout)
    printed = inspect_git(checkout, *common.inspection_options(
        "log", "-p", "--cc", "--text", "--format=", "--no-color", f"{base}..{head}",
        settings=("-c", "core.quotePath=false")))
    if printed.returncode != 0:
        raise ShipFailure(f"{UNREADABLE_BRANCH}: {problem_text(common.as_text(printed))}")
    patch = printed.stdout.decode("utf-8", errors="replace")
    shas = published_commits(checkout, base, head)
    commits = raw_commits(checkout, shas)
    problems = [f"unreadable commit {sha[:12]} ({problem})" for sha, raw in commits
                if (problem := privacy.commit_problem(raw))]
    terms = common.private_terms()
    limit = privacy.MATCH_LIMIT
    found = dict.fromkeys(problems[:limit])
    for place, text in published_texts(checkout, branch, commits):
        if len(found) >= limit:
            break
        found.update(dict.fromkeys(privacy.scan_in(place, text, terms, limit - len(found))))
    if len(found) < limit:
        found.update(dict.fromkeys(privacy.scan_patch(patch, terms, limit - len(found))))
    return list(found)


def published_texts(checkout: Path, branch: str, commits: list[tuple[str, bytes]]) -> Iterator[tuple[str, str]]:
    """Return each text a scan reads besides the patch, with its place: the branch name, and for each commit its header,
    its message and the paths it changes, which are read when they are asked for."""
    yield "the branch name", branch
    for sha, raw in commits:
        header, _, message = raw.decode("utf-8", errors="replace").partition("\n\n")
        yield f"the header of {sha[:12]}", header
        yield f"the message of {sha[:12]}", message
        yield f"a path in {sha[:12]}", "\n".join(changed_paths(checkout, [sha]))


def published_commits(checkout: Path, base: str, head: str) -> list[str]:
    """Return the ids of the commits from the base to head, which are the ones a push of head sends."""
    listed = inspect_git(checkout, "rev-list", f"{base}..{head}")
    if listed.returncode != 0:
        raise ShipFailure(f"{UNREADABLE_BRANCH}: {problem_text(common.as_text(listed))}")
    return listed.stdout.decode("ascii", errors="replace").split()


def raw_commits(checkout: Path, shas: list[str]) -> list[tuple[str, bytes]]:
    """Return (id, the commit object's bytes) for each id, read in one `cat-file --batch`, in the order given."""
    if not shas:
        return []
    result = inspect_git(checkout, "cat-file", "--batch", stdin="".join(f"{sha}\n" for sha in shas).encode())
    contents, offset = [], 0
    for sha in shas:
        end = result.stdout.find(b"\n", offset)
        fields = result.stdout[offset:end].split(b" ") if result.returncode == 0 and end >= 0 else []
        if len(fields) != 3 or fields[1] != b"commit" or not fields[2].isdigit():
            raise ShipFailure(f"{UNREADABLE_BRANCH}: git could not print commit {sha}")
        start = end + 1
        contents.append((sha, result.stdout[start:start + int(fields[2])]))
        offset = start + int(fields[2]) + 1
    return contents


def changed_paths(checkout: Path, shas: list[str]) -> list[str]:
    """Return the paths each commit changes, as git stores them: unquoted, one per NUL, each side of a rename on its
    own, and a merge's changes against every parent."""
    return tree_paths(checkout, shas, "-m")


def combined_paths(checkout: Path, shas: list[str]) -> list[str]:
    """Return the paths each commit changes like changed_paths, but for a merge commit only the paths that differ from
    every parent."""
    return tree_paths(checkout, shas, "-c")


def tree_paths(checkout: Path, shas: list[str], merge_option: str) -> list[str]:
    if not shas:
        return []
    result = inspect_git(
        checkout, *common.inspection_options("diff-tree", "--stdin", "-r", merge_option, "--root", "--no-renames",
                                             "--no-commit-id", "--name-only", "-z"),
        stdin="".join(f"{sha}\n" for sha in shas).encode())
    if result.returncode != 0:
        raise ShipFailure(f"{UNREADABLE_BRANCH}: {problem_text(common.as_text(result))}")
    return result.stdout.decode("utf-8", errors="replace").split("\0")


def require_private_text_free(checkout: Path, branch: str, head: str) -> None:
    hits = privacy_hits(checkout, branch, head)
    if hits:
        raise ShipFailure(f"blocked: privacy ({', '.join(hits)})")


def changed_files(checkout: Path, base: str, head: str) -> list[tuple[str, str]]:
    """Return the (status, path) pairs changed from base to head, renames detected. A rename lists both paths.

    The names come from NUL-separated output and are never stripped, so a name that ends or starts with white space or
    holds a tab or a newline is read exactly (R1-68). Raises TooLarge when a path is longer than PATH_LIMIT bytes,
    before any command gets it as an argument.
    """
    failure = "could not list the changed files"
    result = inspect_git(checkout, *common.inspection_options("diff", "--no-color", "-z", "--name-status", "-M", base,
                                                              head))
    if result.returncode != 0:
        raise ShipFailure(f"{failure}: {problem_text(common.as_text(result))}")
    try:
        changed = privacy.parse_name_status_z(result.stdout.decode("utf-8", errors="replace"))
    except ValueError as error:
        raise ShipFailure(f"{failure}: {error}") from error
    if any(len(path.encode()) > PATH_LIMIT for _status, path in changed):
        raise TooLarge(f"a changed path is longer than {PATH_LIMIT:,} bytes")
    return changed


def configuring_path(checkout: Path, default: str, head: str, changed: list[tuple[str, str]]) -> str | None:
    """Return the first path that configures CI or git (H8): in `changed`, the whole change of the fix, or in any one
    of its commits over the default branch `default`. A merge commit adds only the paths that differ from every
    parent, so merging a newer default branch whose CI changed adds none. A file that a later commit undoes counts."""
    return privacy.ci_path(changed) or privacy.ci_path([("", path) for path in commit_paths(checkout, default, head)])


def commit_paths(checkout: Path, default: str, head: str) -> list[str]:
    """Return the paths that each commit of head over the default branch `default` changes."""
    commits = inspect_step(checkout, "rev-list", f"{default}..{head}", failure=UNREADABLE_BRANCH)
    return combined_paths(checkout, commits.split())


def require_no_ci_changes(checkout: Path, head: str) -> None:
    """Raise ShipFailure with the `blocked: ...` status when the change from the default branch to head, or one commit
    of it, touches what configures CI or git (H8).

    A pushed branch runs its host's CI with the project's secrets, so this check must come before any checkout or push.
    """
    default = base_of(checkout)
    base = inspect_step(checkout, "merge-base", default, head, failure="could not find the merge base")
    path = configuring_path(checkout, default, head, changed_files(checkout, base, head))
    if path:
        raise ShipFailure(privacy.ci_block_message(path))


def merge_reason(checkout: Path, head: str) -> str | None:
    """Return why the change from the default branch to head needs a manual merge, or None: the older rules' reason,
    else the allowed kinds' reason, else a commit message that asks GitHub to skip its checks."""
    base = inspect_step(checkout, "merge-base", base_of(checkout), head, failure="could not find the merge base")
    return (merge_reason_over(checkout, base, head, changed_files(checkout, base, head))
            or skipped_checks_reason(checkout, head))


def skipped_checks_reason(checkout: Path, head: str) -> str | None:
    """Return SKIPPED_CHECKS when a commit of head over the default branch asks GitHub to run no checks, else None."""
    messages = run_inspection(checkout, "log", "--format=%B", f"{base_of(checkout)}..{head}", failure=UNREADABLE_BRANCH)
    return SKIPPED_CHECKS if SKIP_MARKER.search(messages) else None


def merge_reason_over(checkout: Path, base: str, head: str, changed: list[tuple[str, str]]) -> str | None:
    """Return why the change from base to head needs a manual merge, given its changed files, or None: the older rules'
    reason, else the allowed kinds'."""
    return merge_status(checkout, base, head, changed)[1]


def protected_reason(checkout: Path, base: str, head: str, changed: list[tuple[str, str]]) -> str | None:
    """Return why the older rules (0.3.0's) make the change from base to head need a manual merge, given its changed
    files, or None. The push guard calls these rules alone."""
    try:
        # --text shows a file git would call binary, such as one with a NUL, so no removed line hides in it.
        diff_text = run_inspection(checkout, "diff", "--no-color", "--text", "-M", base, head,
                                   failure="could not read the diff")
        return privacy.manual_merge_reason(
            changed, diff_text, protected_paths(checkout, base, changed),
            deny_regressions(checkout, base, head, changed),
            letter_case_twins(checkout, base, head, changed),
            is_loop_repo(checkout, base),
        ) or manifest_reason(checkout, base, head)
    except RecursionError:
        return "a JSON file in the change is nested too deeply to check"


# The repo that holds this plugin's own loop files


def is_loop_repo(checkout: Path, base: str) -> bool:
    """Tell whether the repo at base is the one that holds this plugin's loop files (N3 of Release 5): its manifest, the
    `.claude-plugin/plugin.json` or, when that is missing, the `plugin.json`, is an object named
    `independent-implementation`. Only the base is read, so a fix can't make its repo the loop's by naming it, and a
    manifest that is missing, isn't JSON or has another shape makes it not the loop's. Raises ShipFailure when git
    can't read a manifest that the base holds: a failed read is never taken for a missing file."""
    for manifest in LOOP_MANIFESTS:
        mode = tree_entry_mode(checkout, base, manifest)
        document = json_at(checkout, base, manifest)
        if document is MISSING and mode in REGULAR_FILE_MODES:
            raise ShipFailure(f"could not read {manifest}")
        if document is not MISSING:
            return isinstance(document, dict) and document.get("name") == LOOP_PLUGIN_NAME
    return False


# Letter-case twins


def tree_names(checkout: Path, ref: str) -> set[str]:
    """Return every path of a commit's full tree and every directory above one, listed once, in time proportional to
    the tree."""
    result = inspect_git(checkout, "ls-tree", "-r", "-z", "--name-only", "--full-tree", ref)
    if result.returncode != 0:
        reason = problem_text(common.as_text(result))
        raise ShipFailure(f"could not list the files of {ref}: {reason}")
    names = Names()
    for path in null_separated(result.stdout):
        while path and path not in names.listed:
            names.add(path)
            path = path.rpartition("/")[0]
    return names.listed


class Names:
    """The distinct names a check has listed. Each is counted once, as it is added, so a tree that passes the limits
    stops the check where it is, not after it has been read whole (K20)."""

    def __init__(self) -> None:
        self.listed: set[str] = set()
        self.size = 0

    def add(self, name: str) -> None:
        """Raises TooLarge when the names pass NAME_LIMIT or hold more than NAME_TEXT_LIMIT characters."""
        self.listed.add(name)
        self.size += len(name)
        if len(self.listed) > NAME_LIMIT:
            raise TooLarge(f"the files and folders have more than {NAME_LIMIT:,} names")
        if self.size > NAME_TEXT_LIMIT:
            raise TooLarge(f"the names of the files and folders hold more than {NAME_TEXT_LIMIT // 2**20} MiB")


def null_separated(data: bytes) -> Iterator[str]:
    """Return the NUL-terminated names of git's output one at a time, so that no list of them is made."""
    start = 0
    while (end := data.find(b"\0", start)) >= 0:
        yield data[start:end].decode("utf-8", errors="replace")
        start = end + 1


def letter_case_twins(checkout: Path, base: str, head: str, changed: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Return (changed path, other path) for each changed path that, or whose directory, equals another path or
    directory of the base or the head except for letter case (R1-64, R1-69). On a case-insensitive file system the two
    are one, so the change could replace the other's content, whatever the other is.

    A changed path counts even when the base already holds it beside its twin: which of the two a checkout shows is
    left to chance, so editing or deleting either needs a manual merge. A directory above it counts only when the base
    didn't hold it as spelled, because twin directories both trees hold would otherwise hold back every edit below them.
    """
    if not changed:
        return []
    before = tree_names(checkout, base)
    spellings: dict[str, set[str]] = {}
    for name in before | tree_names(checkout, head):
        spellings.setdefault(privacy.folded(name), set()).add(name)
    twins = ((path, twin_of(path, before, spellings)) for _status, path in changed)
    return [(path, twin) for path, twin in twins if twin]


def twin_of(path: str, before: set[str], spellings: dict[str, set[str]]) -> str | None:
    """Return a name that differs from the path, or a directory of it, only in letter case, for the first that counts:
    the path itself, or a directory the base didn't already hold under that spelling. None when there is none."""
    parts = path.split("/")
    for depth in range(1, len(parts) + 1):
        name = "/".join(parts[:depth])
        others = spellings.get(privacy.folded(name), set()) - {name}
        if (name not in before or name == path) and others:
            return min(others)
    return None


# Manifests


def tree_entry_mode(checkout: Path, ref: str, path: str) -> str | None:
    """Return the mode git stores for a path in a commit's tree, or None when the commit has no such path.

    The mode comes from the tree, not from a checked-out file, because a branch decides what its files are: a
    `120000` entry is a symbolic link whatever text it holds. Git doesn't follow links in the path it is given.
    """
    listing = inspect_step(checkout, "ls-tree", "-z", "--full-tree", ref, "--", path, failure=f"could not list {path}")
    entry = listing.split("\0")[0]
    return entry.split(" ", 1)[0] if entry else None


def irregular_manifests(checkout: Path, ref: str) -> list[str]:
    """Return the manifests that a commit holds as anything but a regular file, or below anything but a directory."""
    found = []
    for manifest in MANIFESTS:
        parts = manifest.split("/")
        for depth in range(1, len(parts) + 1):
            mode = tree_entry_mode(checkout, ref, "/".join(parts[:depth]))
            if mode is None:
                break
            if mode not in (REGULAR_FILE_MODES if depth == len(parts) else (DIRECTORY_MODE,)):
                found.append(manifest)
                break
    return found


def require_regular_manifests(checkout: Path, ref: str) -> None:
    """Raise ShipFailure when a manifest of the commit isn't a regular file, before anything is written (R1-41)."""
    found = irregular_manifests(checkout, ref)
    if found:
        raise ShipFailure(f"{', '.join(found)} is not a regular file in the branch; ship writes no linked manifest; "
                          "merge it yourself")


def manifest_reason(checkout: Path, base: str, head: str) -> str | None:
    """Return why the manifests' own changes need a manual merge, or None.

    A manifest the head holds as a link, or that doesn't parse (a duplicate key and a nesting too deep to read
    included), needs one, and so does any change in the parsed value of a key that isn't only a description: the
    comparison is of what the manifest means, not of how its lines read (R1-41, R1-42).
    """
    irregular = irregular_manifests(checkout, head)
    if irregular:
        return f"{irregular[0]} is not a regular file"
    for manifest in MANIFESTS:
        reason = manifest_change_reason(manifest, json_at(checkout, base, manifest), json_at(checkout, head, manifest))
        if reason:
            return reason
    return None


def manifest_change_reason(manifest: str, base: object, head: object) -> str | None:
    if base is MISSING and head is MISSING:
        return None
    documents = [{} if document is MISSING else document for document in (base, head)]
    if UNREADABLE in (base, head) or not all(isinstance(document, dict) for document in documents):
        return f"{manifest} does not parse as a JSON object, so its changes can't be checked"
    base_keys, head_keys = documents
    for key in sorted({*base_keys, *head_keys} - set(DESCRIPTIVE_KEYS)):
        if canonical_json(base_keys.get(key, MISSING)) != canonical_json(head_keys.get(key, MISSING)):
            return f"changes {key} in {manifest}, which can add something Claude Code loads or runs"
    return None


def canonical_json(value: object) -> str:
    return "missing" if value is MISSING else json.dumps(value, sort_keys=True)


def protected_paths(checkout: Path, base: str, changed: list[tuple[str, str]]) -> list[str]:
    """Return the changed paths, and the directories above them, that a string the base manifests register under hooks,
    mcpServers, lspServers or agents names (R1-74).

    The strings are searched for each changed path, both sides of a rename included, and for each directory above it,
    never split into the paths they hold: a path may hold a space, a quote, a colon or a comma, and no way of cutting a
    command into paths agrees with every program that reads it. A string names a path when it is that path, or starts
    with it, or holds a plugin root, in either spelling, followed by it, and the character after it can't continue a
    name. The names and the strings both lose their quotes and backslashes first (R1-80), and each string is searched
    again after each single `/../` in it is resolved (R1-79). A registered directory covers its whole subtree, so a
    directory above a changed path counts when the string ends with it, with or without a slash, and a changed path
    counts when the string goes on below it, since a link or a submodule put in its place replaces everything there.
    """
    names = candidate_names([path for _status, path in changed])
    if not names:
        return []
    exact = {comparable(path) for _status, path in changed}
    searched = Searched(exact, set(names) - exact, {len(name) for name in names}, max(len(name) for name in names))
    found = (name for text in registered_strings(checkout, base) for name in names_in(text, searched))
    return [spelling for name in dict.fromkeys(found) for spelling in names[name]]


def registered_strings(checkout: Path, base: str) -> list[str]:
    """Return every string the base manifests hold under the keys that register something Claude Code loads or runs."""
    values = []
    for manifest in MANIFESTS:
        document = json_at(checkout, base, manifest)
        if isinstance(document, dict):
            values += [text for key in EXTENSION_KEYS for text in string_values(document.get(key))]
    return values


def string_values(value: object) -> list[str]:
    """Return every string in a JSON value, however deeply nested in objects and lists."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in string_values(item)]
    if isinstance(value, list):
        return [text for item in value for text in string_values(item)]
    return []


class Searched(NamedTuple):
    """What a registered string is searched for, as folded names: the changed paths, the directories above them, the
    lengths of both and the longest length."""

    exact: set[str]
    directories: set[str]
    lengths: set[int]
    longest: int


def candidate_names(paths: list[str]) -> dict[str, list[str]]:
    """Return {name as it is compared: its spellings} for each path and each directory above one. Two names that become
    equal once their quotes and backslashes are removed are both listed (R1-80)."""
    names: dict[str, list[str]] = {}
    listed = Names()
    for path in paths:
        # A path already listed was reached from a longer one, so its directories are listed too.
        while path and path not in listed.listed:
            listed.add(path)
            if name := comparable(path):
                names.setdefault(name, []).append(path)
            path = path.rpartition("/")[0]
    return names


def comparable(path: str) -> str:
    """Return a changed name as it is compared with a registered string: folded, and without the quotes, backslashes
    and extra slashes that the string lost (R1-80)."""
    return privacy.folded(without_quotes(path))


def without_quotes(text: str) -> str:
    """Return the text without quotes or backslashes, and with `//` and `/./` resolved."""
    return CURRENT_DIRECTORY.sub("/", EXTRA_SLASHES.sub("/", QUOTES_AND_BACKSLASHES.sub("", text)))


def names_in(text: str, searched: Searched) -> list[str]:
    """Return the folded names that a registered string holds as a path, as protected_paths describes, at any of the
    spellings of `spellings`. Only the first `longest` characters after a plugin root are read, so a long string takes
    time in proportion to its length and the longest name."""
    return [name for plain in spellings(text) for name in names_in_spelling(plain, searched)]


def names_in_spelling(plain: str, searched: Searched) -> list[str]:
    relative = plain.strip()
    while relative.startswith("./"):
        relative = relative[2:]
    roots = [root.end() for root in PLUGIN_ROOT_SPELLING.finditer(plain) if plain.startswith("/", root.end())]
    starts = [(plain, end + 1) for end in roots]
    if relative and not relative.startswith("/"):
        starts.append((relative, 0))
    return [name for source, start in starts for name in prefixes_at(source, start, searched)]


def spellings(text: str) -> list[str]:
    """Return the ways a registered string can read, for a search of each (R1-79): without quotes or backslashes and
    before any `/../` is resolved, after each single one is (the first RESOLUTION_LIMIT), and with all of them resolved.

    Resolving a `/../` can join two arguments, as in `scripts/guard.sh ../../lib/x`, and erase a path that was there,
    so a match at any of these counts."""
    plain = without_quotes(text)
    steps = [plain]
    for _ in range(RESOLUTION_LIMIT):
        step = PARENT_DIRECTORY.sub("/", steps[-1], count=1)
        if step == steps[-1]:
            break
        steps.append(step)
    resolved = plain
    for _ in range(RESOLUTION_LIMIT):
        step = PARENT_DIRECTORY.sub("/", CURRENT_DIRECTORY.sub("/", resolved))
        if step == resolved:
            break
        resolved = step
    return list(dict.fromkeys([*steps, resolved]))


def prefixes_at(text: str, start: int, searched: Searched) -> list[str]:
    """Return, folded, the searched names that text[start:] starts with and that are followed by a character that can't
    continue a name, or by the end of the text. A directory above a changed path only counts when nothing more of a
    path follows it."""
    folded = text[start:start + searched.longest + 1].casefold()
    stops = [stop.start() for stop in NON_NAME_CHARACTER.finditer(folded)]
    if start + searched.longest + 1 >= len(text):
        stops.append(len(folded))
    names = [(folded[:stop], stop) for stop in stops if stop in searched.lengths]
    return [name for name, stop in names
            if name in searched.exact or (name in searched.directories and ends_there(folded, stop))]


def ends_there(folded: str, stop: int) -> bool:
    """Tell whether the path that stops at `stop` ends there: at the end, at a character that can't continue a name, or
    at a slash that is followed by one of those."""
    rest = folded[stop:]
    rest = rest.removeprefix("/")
    return not rest or NON_NAME_CHARACTER.match(rest) is not None


def deny_regressions(checkout: Path, base: str, head: str, changed: list[tuple[str, str]]) -> list[str]:
    """Return the changed JSON files in base that held a deny rule and may no longer: one that lost a deny value,
    was deleted or renamed, or can't be read at either commit (R1-49).

    A renamed file's base JSON comes from its source path. A rename or a deletion drops every rule of the file, since
    nothing reads a settings file under another name. A base file that doesn't parse can't be compared, so it counts
    when its text mentions "deny" at all.
    """
    pairs = dict.fromkeys(pair for pair in privacy.paired_paths(changed) if pair[0].endswith(".json"))
    return [base_path for base_path, head_path in pairs if weakens_deny_at(checkout, base, head, base_path, head_path)]


def weakens_deny_at(checkout: Path, base: str, head: str, base_path: str, head_path: str) -> bool:
    before = json_at(checkout, base, base_path)
    if before is MISSING:
        return False
    if before is UNREADABLE:
        return mentions_deny(inspect_git(checkout, "cat-file", "-p", f"{base}:{base_path}").stdout)
    if not deny_values(before):
        return False
    return base_path != head_path or weakens_deny(before, json_at(checkout, head, head_path))


def json_at(checkout: Path, ref: str, path: str) -> object:
    """Return a file's parsed JSON at ref, MISSING when the file is absent, or UNREADABLE when it isn't JSON, nests
    too deeply to read or names a key twice.

    The file is read strictly (R1-55): its exact bytes, which must be UTF-8, with no character removed but JSON's own
    white space, and without `NaN` or `Infinity`. A reader that is more lenient than the one that uses the file would
    otherwise see rules the other doesn't."""
    result = inspect_git(checkout, "cat-file", "-p", f"{ref}:{path}")
    if result.returncode != 0:
        return MISSING
    try:
        return json.loads(result.stdout.decode("utf-8"), object_pairs_hook=reject_duplicate_keys,
                          parse_constant=reject_constant)
    except (UnicodeDecodeError, *common.JSON_ERRORS):
        return UNREADABLE


def reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict:
    """Build a JSON object, refusing one that names a key twice, which readers of the file disagree about."""
    keys = [key for key, _value in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("duplicate key")
    return dict(pairs)


def reject_constant(name: str) -> object:
    """Refuse `NaN`, `Infinity` and `-Infinity`, which Python reads and JSON doesn't have."""
    raise ValueError(f"{name} is not JSON")


def mentions_deny(content: bytes) -> bool:
    """Tell whether a file's bytes spell "deny" in any letter case, also with a NUL between letters, as in UTF-16."""
    return b"deny" in content.replace(b"\0", b"").lower()


def weakens_deny(base: object, head: object) -> bool:
    """Tell whether head drops part of any deny value in base. A head that is missing or unreadable drops everything."""
    if base is MISSING or base is UNREADABLE:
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


# Allowed kinds (O8 to O13): the files a change may touch and still merge without a person


PLUGIN, SKILL, ORDINARY = "plugin", "skill", "ordinary"
DOCUMENT_DIRECTORIES = ("skills/", "guides/", "docs/")
EDITED_TEXT_MODES = (("100644", "100644"),)
UNCHANGED_FILE_MODES = (("100644", "100644"), ("100755", "100755"))
NEW_REGULAR_FILE_MODES = (("000000", "100644"),)
VERSION_KEY = "version"
NOT_BY_ITSELF = ", which doesn't merge by itself"
# A listing entry: `:<old mode> <new mode> <old id> <new id> <status>`, one letter because renames are off.
RAW_ENTRY = re.compile(rb":([0-7]{6}) ([0-7]{6}) [0-9a-f]+ [0-9a-f]+ ([A-Z])")
# A first line `---`, then lines up to one that is exactly `---`; that line's line feed, if it has one, ends the match.
# Group 1 holds the lines between the two, which are none when the closing line comes right after the opening one.
FRONTMATTER = re.compile(rb"---\n((?:[^\n]*\n)*?)---(?:\n|\Z)")
# White space as a reader might take it: every character that Python's `\s` matches on text (those that
# str.isspace() accepts), plus U+FEFF, which JavaScript's `\s` matches and Python's doesn't. Over all code points, it
# is the only one of the two that Python lacks. U+200B is in neither.
WHITE_SPACE = r"\s\ufeff"
# The two forms that run a shell command before Claude sees a file: `!` right before a backtick, and a fence of
# three backticks or three tildes followed, after any white space, by `!`. It is matched on text. The possessive `*+`
# never backs off, so a long run of white space after a fence is read once.
LOAD_TIME_COMMAND = re.compile(rf"!`|(?:```|~~~)[{WHITE_SPACE}]*+!")
# Text that is empty or all white space.
BLANK = re.compile(rf"[{WHITE_SPACE}]*+")


class Entry(NamedTuple):
    """One tree entry of the change: its status, its mode before and after (`000000` when absent) and its path as git
    stores it."""

    status: str
    old_mode: str
    new_mode: str
    path: bytes


class AllowedKind(NamedTuple):
    """One row of the allowed-kinds table of the design's 8.7. An entry fits a row when the repo kind, status, path
    and (old, new) modes all match. `also_required` takes the checkout, the base, the head and the path, and returns
    the `detail` of an entry that fails it, without its ending, or None. A row without one requires nothing more."""

    repos: tuple[str, ...]
    status: str
    path: Callable[[str], bool]
    modes: tuple[tuple[str, str], ...]
    also_required: Callable[[Path, str, str, str], str | None] | None


def is_plugin_document(path: str) -> bool:
    return path.startswith(DOCUMENT_DIRECTORIES) and path.endswith(".md")


def is_docs_document(path: str) -> bool:
    return path.startswith("docs/") and path.endswith(".md")


def is_manifest(path: str) -> bool:
    return path in MANIFESTS


def is_new_test_path(path: str) -> bool:
    """Tell whether a new file's path is a test: all ASCII, under `tests/` and named as a test. A name beyond ASCII
    waits, since one the file system folds into another name could replace an existing test."""
    name = path.rpartition("/")[2]
    named_as_test = name.startswith("test_") and name.endswith(".py") or name.endswith("_test.py")
    return path.isascii() and path.startswith("tests/") and named_as_test


def version_bump_reason(checkout: Path, base: str, head: str, manifest: str) -> str | None:
    """Return the `detail` of a manifest whose two sides differ in more than the value of `version`, or None.

    Both sides are read with `json_at` and compared as parsed values, so white space and key order don't count. That
    the version rises is `check_manifests`' job."""
    documents = [json_at(checkout, ref, manifest) for ref in (base, head)]
    unreadable = f"changes {manifest} in a form the check can't read"
    if not all(isinstance(document, dict) for document in documents):
        return unreadable
    try:
        key = first_differing_key(*documents)
    except RecursionError:
        return unreadable
    return f"changes {printable(key)} in {manifest}" if key is not None else None


def first_differing_key(base: dict, head: dict) -> str | None:
    """Return the first key in code point order, `version` excepted, that one side lacks or whose values differ. Failing
    that, `version` when only one side has it."""
    for key in sorted({*base, *head} - {VERSION_KEY}):
        if canonical_json(base.get(key, MISSING)) != canonical_json(head.get(key, MISSING)):
            return key
    return VERSION_KEY if (VERSION_KEY in base) != (VERSION_KEY in head) else None


def printable(key: str) -> str:
    """Return a manifest key that can be written to a file: a lone surrogate, which JSON allows, is escaped."""
    return key.encode("utf-8", errors="backslashreplace").decode("utf-8")


def text_reason(checkout: Path, base: str, head: str, path: str) -> str | None:
    """Return the `detail` of the first text condition that an edit of an `.md` file fails, or None. Both sides are
    read from the commits as stored bytes, and nothing is read from a checked-out file."""
    sides = [read_blob(checkout, ref, path) for ref in (base, head)]
    return next((detail.format(path) for fails, detail in TEXT_CONDITIONS if fails(*sides)), None)


def read_blob(checkout: Path, ref: str, path: str) -> bytes:
    """Return a file's stored bytes at ref, with no filter or textconv. The listing has just shown the file on both
    sides, so a failed read is a git failure: it raises ShipFailure."""
    result = inspect_git(checkout, "cat-file", "blob", f"{ref}:{path}")
    if result.returncode != 0:
        raise ShipFailure(f"could not read {path}")
    return result.stdout


def starts_as_script(base: bytes, head: bytes) -> bool:
    return base[:2] == b"#!" or head[:2] == b"#!"


def is_unreadable(base: bytes, head: bytes) -> bool:
    """Tell whether a side isn't strict UTF-8, holds a NUL byte (so UTF-16 waits) or is in doubt about frontmatter."""
    return not (is_readable(base) and is_readable(head))


def is_readable(side: bytes) -> bool:
    try:
        side.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return b"\0" not in side and frontmatter_of(side) is not None


def frontmatter_of(side: bytes) -> bytes | None:
    """Return a side's frontmatter, the empty bytes when it has none, or None when it is in doubt.

    A side has none when it is empty or starts with a printable ASCII byte other than `-`. Any other start that isn't
    a closed frontmatter (`--- ` with a space, a byte order mark, a blank first line, an unclosed `---`) is in doubt.
    So is a frontmatter with nothing but white space between its two lines: a reader that skips it could close later,
    at a line that a fix added."""
    matched = FRONTMATTER.match(side)
    if matched:
        return None if is_blank(matched.group(1)) else matched.group()
    return b"" if not side or (0x21 <= side[0] <= 0x7E and side[0] != ord("-")) else None


def is_blank(lines: bytes) -> bool:
    """Tell whether the bytes are empty or hold only white space (see WHITE_SPACE). Bytes that aren't UTF-8 are not
    blank."""
    try:
        return BLANK.fullmatch(lines.decode("utf-8")) is not None
    except UnicodeDecodeError:
        return False


def changes_frontmatter(base: bytes, head: bytes) -> bool:
    return frontmatter_of(base) != frontmatter_of(head)


def holds_load_time_command(_base: bytes, head: bytes) -> bool:
    """Tell whether the head holds either form anywhere, frontmatter and code spans included, so a command the base
    already held still waits. The head has passed `is_unreadable`, so it decodes; one that doesn't counts as a hit."""
    try:
        return LOAD_TIME_COMMAND.search(head.decode("utf-8")) is not None
    except UnicodeDecodeError:
        return True


# The table of 8.7, row for row: repo kinds, status, path, (old, new) modes and what else is required.
ALLOWED_KINDS = (
    AllowedKind((PLUGIN,), "M", is_plugin_document, EDITED_TEXT_MODES, text_reason),
    AllowedKind((PLUGIN,), "M", is_manifest, UNCHANGED_FILE_MODES, version_bump_reason),
    AllowedKind((ORDINARY,), "M", is_docs_document, EDITED_TEXT_MODES, text_reason),
    AllowedKind((PLUGIN, ORDINARY), "A", is_new_test_path, NEW_REGULAR_FILE_MODES, None),
)
# The conditions on an edited `.md` file's two sides, in the order they are checked. Each is true when the edit fails
# it, and comes with the `detail` it gives.
TEXT_CONDITIONS = (
    (starts_as_script, "changes the script {}"),
    (is_unreadable, "changes {} in a form the check can't read"),
    (changes_frontmatter, "changes frontmatter in {}"),
    (holds_load_time_command, "changes {} with a command that runs on load"),
)


def allowlist_reason(checkout: Path, base: str, head: str) -> str | None:
    """Return why the change from base to head isn't of an allowed kind, or None when it is.

    It reads its own listing of tree entries, the base's manifests and the `.md` blobs, and relies on no older rule. The
    reason is `<what changed>, which doesn't merge by itself` for the first entry, in path byte order, that fits no row
    or fails what its row also requires. Whatever the check can't match or read waits. A git read that fails raises
    ShipFailure, so the caller doesn't take it for an answer.
    """
    entries = list_entries(checkout, base, head)
    if entries is None:
        return "changes files the check can't list" + NOT_BY_ITSELF
    if not entries:
        return "changes no file" + NOT_BY_ITSELF
    repo = PLUGIN if repo_kind(checkout, base) == PLUGIN else ORDINARY
    for entry in sorted(entries, key=lambda entry: entry.path):
        reason = entry_reason(checkout, base, head, repo, entry)
        if reason:
            return reason + NOT_BY_ITSELF
    return None


def list_entries(checkout: Path, base: str, head: str) -> list[Entry] | None:
    """Return the tree entries that differ from base to head, or None when the listing doesn't parse.

    One `git diff --raw -z --no-renames`, so a rename is a deletion and an addition. The caller sorts the entries, so no
    git setting, `diff.orderFile` included, can change which one comes first."""
    result = inspect_git(checkout, *common.inspection_options("diff", "--raw", "-z", "--no-renames", base, head, "--"))
    if result.returncode != 0:
        error = problem_text(common.as_text(result))
        raise ShipFailure(f"could not list the changed files: {error}")
    fields = result.stdout.split(b"\0")
    if fields.pop() != b"" or len(fields) % 2:
        return None
    entries = [parse_entry(header, path) for header, path in zip(fields[::2], fields[1::2])]
    return None if None in entries else entries


def parse_entry(header: bytes, path: bytes) -> Entry | None:
    matched = RAW_ENTRY.fullmatch(header)
    if not matched:
        return None
    old_mode, new_mode, status = (field.decode("ascii") for field in matched.groups())
    return Entry(status, old_mode, new_mode, path)


def repo_kind(checkout: Path, base: str) -> str:
    """Return `plugin` when the base commit holds a manifest as a regular file, else `skill` when it holds a regular
    `SKILL.md` at its top, else `ordinary`. The head never decides, so a change can't choose a looser kind."""
    modes = (tree_entry_mode(checkout, base, manifest) for manifest in MANIFESTS)
    if any(mode in REGULAR_FILE_MODES for mode in modes):
        return PLUGIN
    return SKILL if tree_entry_mode(checkout, base, SKILL_FILE) in REGULAR_FILE_MODES else ORDINARY


class RepoUnreadable(Exception):
    """A configured repo's kind can't be read. The text says why, and is fit to print after it is sanitized."""


def kind_of_checkout(checkout: Path) -> str:
    """Return the kind of a configured checkout, read at its default branch (K3). Raises RepoUnreadable when the folder
    or its git data can't be read, or when it has no default branch."""
    if not common.is_directory(checkout):
        raise RepoUnreadable("the folder doesn't exist")
    try:
        opened = common.checkout_git(checkout, "rev-parse", "--git-dir")
        if opened.returncode != 0:
            raise RepoUnreadable(common.failure_text(opened.stderr).splitlines()[0] if opened.stderr.strip()
                                 else "git can't read it")
        base = common.base_ref(checkout)
        if base is None:
            raise RepoUnreadable(common.NO_DEFAULT_BRANCH)
        return repo_kind(checkout, base)
    except (common.CheckoutUnreadable, ShipFailure, TooLarge) as problem:
        raise RepoUnreadable(str(problem)) from None


def entry_reason(checkout: Path, base: str, head: str, repo: str, entry: Entry) -> str | None:
    """Return the `detail`, without its ending, of an entry that fits no row of the table or fails what its row also
    requires, or None."""
    path = usable_path(entry.path)
    kind = next((kind for kind in ALLOWED_KINDS if path is not None and fits(kind, repo, entry, path)), None)
    if kind is None:
        return what_changed(entry)
    return kind.also_required(checkout, base, head, path) if kind.also_required else None


def usable_path(raw: bytes) -> str | None:
    """Return a path as text, or None when it isn't UTF-8 or has an empty, `.` or `..` part. It decides from the bytes,
    so a valid name that holds U+FFFD is an ordinary path."""
    try:
        path = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return None if set(path.split("/")) & {"", ".", ".."} else path


def fits(kind: AllowedKind, repo: str, entry: Entry, path: str) -> bool:
    return (repo in kind.repos and entry.status == kind.status and (entry.old_mode, entry.new_mode) in kind.modes
            and kind.path(path))


def what_changed(entry: Entry) -> str:
    """Name an entry's change by its status, then its modes. A path that isn't UTF-8 is shown with its undecodable bytes
    escaped, so the text can always be written."""
    path = entry.path.decode("utf-8", errors="backslashreplace")
    if entry.status == "A":
        return f"adds {path}"
    if entry.status == "D":
        return f"deletes {path}"
    if entry.status == "T":
        return f"changes the type of {path}"
    if entry.old_mode != entry.new_mode:
        return f"changes the mode of {path}"
    return f"changes {path}"


# Listing


def evaluate_folder(repo, branch: str, head: str) -> Check | None:
    """Check a folder's fix in its store (K12): first whether apply would write every path it changes (K33), then the
    usual checks over its base, the one snapshot it was made from. Return None when a read failed."""
    store = repo.home
    try:
        base = folders.root_commit(store, head)
        unsafe = folders.unsafe_reason(repo, base, head) if base else None
    except (folders.Unreadable, folders.FixGone):
        return None  # A read that failed says nothing about the fix: no check is stored, and the next listing retries.
    if base is None:
        return None
    if unsafe:
        return Check(head, UNSAFE_FILE, unsafe, None)
    return evaluate(store, branch, head, base)


def kind_of_folder(path: Path) -> str:
    """Return the kind of a configured folder (K3), read from the files K10 takes: `plugin` with a manifest, `skill` with
    a `SKILL.md` at its top, else `ordinary`. Raises RepoUnreadable with K10's reason."""
    try:
        taken = folders.read_folder(path)
    except folders.Unreadable as problem:
        raise RepoUnreadable(str(problem)) from None
    if any(manifest.encode() in taken.files for manifest in MANIFESTS):
        return PLUGIN
    return SKILL if SKILL_FILE.encode() in taken.files else ORDINARY


def kind_of_repo(repo) -> str:
    """Return the kind of a configured repo or folder."""
    return kind_of_folder(repo.path) if repo.folder else kind_of_checkout(repo.path)


def branch_status(repo: Path, branch: str) -> str:
    head = common.quarantine_ref(repo, branch)
    try:
        require_private_text_free(repo, branch, head)
        require_no_ci_changes(repo, head)
        reason = merge_reason(repo, head)
    except ShipFailure as failure:
        return str(failure)
    return f"manual merge: {reason}" if reason else "ready"


def evaluate(repo: Path, branch: str, head: str, folder_base: str | None = None) -> Check | None:
    """Run the privacy scan, the CI and git configuration block and the manual-merge rules on a commit, in that order,
    and return what they found, or None when a git read failed: a check that can't run says nothing, and the next
    listing retries.

    `github_only` looks at every changed path, so a loop file behind another protected file still counts. A limit of
    R3-20 gives `too-large`, with the limit's text. For a folder's store, `folder_base` is the fix's base, which no
    merge base replaces (K11).
    """
    try:
        with budget():
            return evaluate_within(repo, branch, head, folder_base)
    except TooLarge as stopped:
        return Check(head, "too-large", str(stopped), None)
    except (ShipFailure, RecursionError):
        return None


def evaluate_within(repo: Path, branch: str, head: str, folder_base: str | None = None) -> Check:
    hits = privacy_hits(repo, branch, head, folder_base)
    if hits:
        return Check(head, "privacy", ", ".join(hits), None)
    default = folder_base or base_of(repo)
    base = folder_base or inspect_step(repo, "merge-base", default, head, failure="could not find the merge base")
    changed = changed_files(repo, base, head)
    path = configuring_path(repo, default, head, changed)
    if path:
        return Check(head, "ci-config", path, None)
    status, reason = merge_status(repo, base, head, changed)
    return Check(head, status, reason, privacy.touches_loop_files(changed) and is_loop_repo(repo, base))


def merge_status(repo: Path, base: str, head: str, changed: list[tuple[str, str]]) -> tuple[str, str | None]:
    """Return the check status and the reason for a change: `protected-path` with the older rules' reason, else
    `outside-allowlist` with the allowed kinds' reason, else `ready` with none."""
    reason = protected_reason(repo, base, head, changed)
    if reason:
        return PROTECTED, reason
    reason = allowlist_reason(repo, base, head)
    return (OUTSIDE_ALLOWLIST, reason) if reason else (READY, None)
