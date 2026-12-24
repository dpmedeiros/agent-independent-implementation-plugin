"""The checks a change must pass before it can ship, run against a commit in the user's repo.

A listing runs them once per change, outside the state lock, and stores the result with the item; `improve ship`
runs them again before anything leaves the machine. Every git command runs with repo hooks and fsmonitor disabled
(common.HARDENING), and diffs and logs pass --no-ext-diff, so no checkout's configuration runs a program.
"""

import json
from pathlib import Path
import re
from typing import NamedTuple

from loop import common, privacy

MANIFESTS = privacy.MANIFEST_FILES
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
READY = "ready"
PROTECTED = "protected-path"
UNREADABLE_BRANCH = "blocked: privacy scan could not read the branch"


class ShipFailure(Exception):
    """A step failed, so the branch is kept and `improve ship` exits 1."""


class Check(NamedTuple):
    """What the listing checks found for a change at one commit. `status` is `ready`, `protected-path`, `privacy` or
    `ci-config`; `detail` names the paths or terms behind a status other than `ready`; `github_only` says the change
    touches this plugin's own loop files, and is None for a status that stopped the checks before they looked."""

    sha: str
    status: str
    detail: str | None
    github_only: bool | None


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


# Privacy scan and manual-merge rules


def privacy_hits(checkout: Path, branch: str, head: str) -> list[str]:
    """Scan everything the branch would publish: its name and every commit from origin/main to head.

    The commits are read three ways, because each shows what the others hide (R1-62). As the log prints them, `--cc`
    shows merge commits' own changes and `--text` the files git would treat as binary. As the bytes git pushes, which
    hold what a log leaves out: an extra header, text after a NUL, a message in another character set. And as the
    paths that changed, unquoted, since git's quoting puts digits beside a non-ASCII letter. A commit that can't be read
    as text is a hit of its own.
    """
    log = run_inspection(checkout, "log", "-p", "--cc", "--text", "--format=fuller", "--no-color",
                         f"{common.BASE_REF}..{head}", failure=UNREADABLE_BRANCH)
    shas = published_commits(checkout, head)
    commits = raw_commits(checkout, shas)
    problems = [f"unreadable commit {sha[:12]} ({problem})" for sha, raw in commits
                if (problem := privacy.commit_problem(raw))]
    text = "\n".join([branch, log, *(raw.decode("utf-8", errors="replace") for _sha, raw in commits),
                      *changed_paths(checkout, shas)])
    return [*privacy.scan(text, common.private_terms()), *problems]


def published_commits(checkout: Path, head: str) -> list[str]:
    """Return the ids of the commits from origin/main to head, which are the ones a push of head sends."""
    listed = common.git_raw(checkout, "rev-list", f"{common.BASE_REF}..{head}")
    if listed.returncode != 0:
        raise ShipFailure(f"{UNREADABLE_BRANCH}: {listed.stderr.decode('utf-8', errors='replace').strip()}")
    return listed.stdout.decode("ascii", errors="replace").split()


def raw_commits(checkout: Path, shas: list[str]) -> list[tuple[str, bytes]]:
    """Return (id, the commit object's bytes) for each id, read in one `cat-file --batch`, in the order given."""
    if not shas:
        return []
    result = common.git_raw(checkout, "cat-file", "--batch", stdin="".join(f"{sha}\n" for sha in shas).encode())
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
    if not shas:
        return []
    result = common.git_raw(
        checkout, *common.inspection_arguments("diff-tree", "--stdin", "-r", "-m", "--root", "--no-renames",
                                               "--no-commit-id", "--name-only", "-z"),
        stdin="".join(f"{sha}\n" for sha in shas).encode())
    if result.returncode != 0:
        raise ShipFailure(f"{UNREADABLE_BRANCH}: {result.stderr.decode('utf-8', errors='replace').strip()}")
    return result.stdout.decode("utf-8", errors="replace").split("\0")


def require_private_text_free(checkout: Path, branch: str, head: str) -> None:
    hits = privacy_hits(checkout, branch, head)
    if hits:
        raise ShipFailure(f"blocked: privacy ({', '.join(hits)})")


def changed_files(checkout: Path, base: str, head: str) -> list[tuple[str, str]]:
    """Return the (status, path) pairs changed from base to head, renames detected. A rename lists both paths.

    The names come from NUL-separated output and are never stripped, so a name that ends or starts with white space or
    holds a tab or a newline is read exactly (R1-68).
    """
    failure = "could not list the changed files"
    result = common.git_raw(checkout, *common.inspection_arguments("diff", "--no-color", "-z", "--name-status", "-M",
                                                                    base, head))
    if result.returncode != 0:
        raise ShipFailure(f"{failure}: {result.stderr.decode('utf-8', errors='replace').strip()}")
    try:
        return privacy.parse_name_status_z(result.stdout.decode("utf-8", errors="replace"))
    except ValueError as error:
        raise ShipFailure(f"{failure}: {error}") from error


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
    return merge_reason_over(checkout, base, head, changed_files(checkout, base, head))


def merge_reason_over(checkout: Path, base: str, head: str, changed: list[tuple[str, str]]) -> str | None:
    """Return why the change from base to head needs a manual merge, given its changed files, or None."""
    try:
        # --text shows a file git would call binary, such as one with a NUL, so no removed line hides in it.
        diff_text = run_inspection(checkout, "diff", "--no-color", "--text", "-M", base, head,
                                   failure="could not read the diff")
        return privacy.manual_merge_reason(
            changed, diff_text, protected_paths(checkout, base, changed),
            deny_regressions(checkout, base, head, changed),
            letter_case_twins(checkout, base, head, changed),
        ) or manifest_reason(checkout, base, head)
    except RecursionError:
        return "a JSON file in the change is nested too deeply to check"


# Letter-case twins


def tree_names(checkout: Path, ref: str) -> set[str]:
    """Return every path of a commit's full tree and every directory above one, listed once, in time proportional to
    the tree."""
    result = common.git_raw(checkout, "ls-tree", "-r", "-z", "--name-only", "--full-tree", ref)
    if result.returncode != 0:
        reason = result.stderr.decode("utf-8", errors="replace").strip()
        raise ShipFailure(f"could not list the files of {ref}: {reason}")
    names: set[str] = set()
    for path in result.stdout.decode("utf-8", errors="replace").split("\0"):
        # A name already listed was reached from a longer path, so its directories are listed too.
        while path and path not in names:
            names.add(path)
            path = path.rpartition("/")[0]
    return names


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
    listing = run_step(checkout, "ls-tree", "-z", "--full-tree", ref, "--", path, failure=f"could not list {path}")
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
    listed: set[str] = set()
    for path in paths:
        # A path already listed was reached from a longer one, so its directories are listed too.
        while path and path not in listed:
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
        return mentions_deny(common.git_raw(checkout, "cat-file", "-p", f"{base}:{base_path}").stdout)
    if not deny_values(before):
        return False
    return base_path != head_path or weakens_deny(before, json_at(checkout, head, head_path))


def json_at(checkout: Path, ref: str, path: str) -> object:
    """Return a file's parsed JSON at ref, MISSING when the file is absent, or UNREADABLE when it isn't JSON, nests
    too deeply to read or names a key twice.

    The file is read strictly (R1-55): its exact bytes, which must be UTF-8, with no character removed but JSON's own
    white space, and without `NaN` or `Infinity`. A reader that is more lenient than the one that uses the file would
    otherwise see rules the other doesn't."""
    result = common.git_raw(checkout, "cat-file", "-p", f"{ref}:{path}")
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


def evaluate(repo: Path, branch: str, head: str) -> Check | None:
    """Run the privacy scan, the `.github/` block and the manual-merge rules on a commit, in that order, and return
    what they found, or None when a git read failed: a check that can't run says nothing, and the next listing retries.

    `github_only` looks at every changed path, so a loop file behind another protected file still counts.
    """
    try:
        hits = privacy_hits(repo, branch, head)
        if hits:
            return Check(head, "privacy", ", ".join(hits), None)
        base = run_step(repo, "merge-base", common.BASE_REF, head, failure="could not find the merge base")
        changed = changed_files(repo, base, head)
        path = privacy.ci_path(changed)
        if path:
            return Check(head, "ci-config", path, None)
        reason = merge_reason_over(repo, base, head, changed)
    except (ShipFailure, RecursionError):
        return None
    return Check(head, PROTECTED if reason else READY, reason, privacy.touches_loop_files(changed))
