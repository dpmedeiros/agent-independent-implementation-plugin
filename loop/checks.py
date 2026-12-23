"""The checks a change must pass before it can ship, run against a commit in the user's repo.

A listing runs them once per change, outside the state lock, and stores the result with the item; `improve ship`
runs them again before anything leaves the machine. Every git command runs with repo hooks and fsmonitor disabled
(common.HARDENING), and diffs and logs pass --no-ext-diff, so no checkout's configuration runs a program.
"""

import json
from pathlib import Path
from typing import NamedTuple

from loop import common, privacy

MANIFESTS = privacy.MANIFEST_FILES
# Manifest keys whose string values name files Claude Code runs or loads, and the prefix those values may use.
EXTENSION_KEYS = ("hooks", "mcpServers", "lspServers", "agents")
# Manifest keys that only describe the plugin. A change to any other key may add something Claude Code loads or runs.
DESCRIPTIVE_KEYS = ("name", "version", "description", "author", "homepage", "repository", "license", "keywords")
REGULAR_FILE_MODES = ("100644", "100755")
DIRECTORY_MODE = "040000"
PLUGIN_ROOT_VARIABLE = "${CLAUDE_PLUGIN_ROOT}/"
MISSING = object()
UNREADABLE = object()
READY = "ready"
PROTECTED = "protected-path"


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
    return merge_reason_over(checkout, base, head, changed_files(checkout, base, head))


def merge_reason_over(checkout: Path, base: str, head: str, changed: list[tuple[str, str]]) -> str | None:
    """Return why the change from base to head needs a manual merge, given its changed files, or None."""
    try:
        # --text shows a file git would call binary, such as one with a NUL, so no removed line hides in it.
        diff_text = run_inspection(checkout, "diff", "--no-color", "--text", "-M", base, head,
                                   failure="could not read the diff")
        return privacy.manual_merge_reason(
            changed, diff_text, protected_paths(checkout, base), deny_regressions(checkout, base, head, changed)
        ) or manifest_reason(checkout, base, head)
    except RecursionError:
        return "a JSON file in the change is nested too deeply to check"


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
