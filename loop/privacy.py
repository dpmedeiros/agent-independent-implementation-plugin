"""The privacy scan and the manual-merge rules that gate `improve ship`."""

import ast
import re
from typing import Iterable

# Company and product terms are assembled from fragments so this file never holds them literally.
_COMPANY = "vee" + "va"
_PRODUCT = "vc" + "rm"
_HOST_LABELS = (_COMPANY + "dev", _COMPANY + "crmdo", _COMPANY + "crmdev")

# An internal host is a run of dot-separated labels that ends in one of these. It is found from the end, over each
# run once, because a pattern that starts at every label and reads on to the end of the run takes quadratic time.
HOST_LABEL_RUN = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)*", re.IGNORECASE)
INTERNAL_HOST_ENDING = re.compile(r"\.(?:" + "|".join(_HOST_LABELS) + r")\.com", re.IGNORECASE)
COMPANY_TERMS = re.compile("|".join((_COMPANY + "dev", _COMPANY, _PRODUCT)), re.IGNORECASE)
JIRA_KEY = re.compile(r"\b([A-Z][A-Z0-9]+)-\d{3,}\b")
JIRA_LOOKALIKE_PROJECTS = {"SHA", "ISO", "RFC", "UTF", "PEP", "CVE"}
CREDENTIALS = (
    re.compile(r"password\s*[:=]", re.IGNORECASE),
    re.compile(r"(?:api[_-]?key|token|secret)\s*[:=]\s*\S{8,}", re.IGNORECASE),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}", re.IGNORECASE),
    re.compile(r"AKIA[0-9A-Z]{16}", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", re.IGNORECASE),
)
WORD_CHARACTER = "[A-Za-z0-9_-]"

GUARD_HOOKS = ("hooks/shell_guard.py", "hooks/read_gate.py", "hooks/gate_rules.py")
LOOP_FILES = ("hooks/hooks.json", "hooks/hook_end.py", "hooks/hook_start.py")
LOOP_DIRECTORIES = ("loop/", "skills/improvement-loop-setup/", "claude/skills/improvement-loop-setup/")
HOOKS_DIRECTORY = "hooks/"
AGENT_DIRECTORIES = ("agents/", "codex/agents/")
CI_DIRECTORY = ".github/"
MCP_FILE = ".mcp.json"
LSP_FILE = ".lsp.json"


def scan(text: str, extra_terms: list[str]) -> list[str]:
    """Return each distinct private string found in text, in pattern order."""
    patterns = [COMPANY_TERMS, *CREDENTIALS, *(whole_word(term) for term in extra_terms if term)]
    matches = internal_hosts(text)
    matches += [match.group(0) for pattern in patterns for match in pattern.finditer(text)]
    matches += jira_keys(text)
    return list(dict.fromkeys(matches))


def internal_hosts(text: str) -> list[str]:
    """Return each internal host in text: the labels of its run up to the last internal ending the run holds, with at
    least one label before the ending."""
    hosts = []
    for run in HOST_LABEL_RUN.finditer(text):
        endings = [ending for ending in INTERNAL_HOST_ENDING.finditer(run.group(0)) if ending.start() > 0]
        if endings:
            hosts.append(run.group(0)[:endings[-1].end()])
    return hosts


def whole_word(term: str) -> re.Pattern:
    """Match a term case-insensitively where no letter, digit, underscore or hyphen touches it."""
    return re.compile(f"(?<!{WORD_CHARACTER}){re.escape(term)}(?!{WORD_CHARACTER})", re.IGNORECASE)


def jira_keys(text: str) -> list[str]:
    """Return Jira-style keys, skipping standard names with the same shape, such as SHA-256."""
    return [match.group(0) for match in JIRA_KEY.finditer(text) if match.group(1) not in JIRA_LOOKALIKE_PROJECTS]


def parse_name_status(text: str) -> list[tuple[str, str]]:
    """Parse `git diff -M --name-status` output into (status, path) pairs.

    A rename or copy line (R<n> or C<n>) yields its source and its destination, each with the line's status, so a
    protected file moved away still counts as changed. Blank lines are ignored.
    """
    changed = []
    for line in text.split("\n"):
        status, *paths = line.split("\t")
        changed.extend((status, unquote_path(path)) for path in paths if path)
    return changed


def unquote_path(path: str) -> str:
    """Decode a path git C-quoted because it holds a quote, backslash, control or non-ASCII character."""
    if len(path) < 2 or not (path.startswith('"') and path.endswith('"')):
        return path
    try:
        return ast.literal_eval("b" + path).decode("utf-8", errors="replace")
    except (SyntaxError, ValueError):
        return path


def manual_merge_reason(
    changed: list[tuple[str, str]], diff_text: str, protected_paths: Iterable[str] = (),
    deny_regressions: Iterable[str] = (),
) -> str | None:
    """Return why a change must be merged by hand, or None when it may merge automatically.

    `changed` holds (status, path) pairs from `parse_name_status`. `protected_paths` are the paths the base
    manifests register under hooks, mcpServers or lspServers; one ending in "/" protects everything under it.
    `deny_regressions` are the changed JSON files where a deny value lost an entry, which the caller computes. The
    caller also reads the manifests' own changes, which need parsing and so aren't judged here.
    """
    protected = [path.removeprefix("./") for path in protected_paths if path.removeprefix("./")]
    for status, path in changed:
        reason = path_reason(status, path) or protected_path_reason(path.removeprefix("./"), protected)
        if reason:
            return reason
    regressions = list(deny_regressions)
    if regressions:
        return f"weakens a deny rule in {regressions[0]}"
    return removed_deny_reason(diff_text)


def path_reason(status: str, path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    if path.endswith(GUARD_HOOKS):
        return f"changes guard hook {path}"
    if path in LOOP_FILES or path.startswith(LOOP_DIRECTORIES):
        return f"changes the improvement loop's own file {path}"
    if path.startswith(HOOKS_DIRECTORY) or name in (MCP_FILE, LSP_FILE):
        return f"changes a hook, MCP or LSP registration {path}"
    if path.startswith(AGENT_DIRECTORIES):
        return f"changes an agent definition {path}"
    if status == "D" and is_test_file(path):
        return f"deletes test file {path}"
    return None


def ci_path(changed: list[tuple[str, str]]) -> str | None:
    """Return the first changed path that is the root `.github` or lies under it, else None.

    `changed` holds (status, path) pairs from `parse_name_status`, which lists a rename's source too.
    """
    for _status, path in changed:
        name = path.removeprefix("./")
        if name == CI_DIRECTORY.rstrip("/") or name.startswith(CI_DIRECTORY):
            return path
    return None


def ci_block_reason(changed: list[tuple[str, str]]) -> str | None:
    """Return the `blocked: ...` listing status when any changed path is the root `.github` or lies under it, else None.

    CI files block shipping rather than needing a manual merge: a workflow runs on push with the branch's token,
    before any merge.
    """
    path = ci_path(changed)
    return f"blocked: changes CI configuration under {CI_DIRECTORY} ({path})" if path else None


def touches_loop_files(changed: list[tuple[str, str]]) -> bool:
    """Tell whether any changed path, on either side of a rename, is one of this plugin's own loop or guard files.

    Only GitHub merges such a change. Unlike `manual_merge_reason`, which reports the first rule that matches, this
    looks at every path.
    """
    return any(is_loop_file(path.removeprefix("./")) for _status, path in changed)


def is_loop_file(path: str) -> bool:
    return path.endswith(GUARD_HOOKS) or path in LOOP_FILES or path.startswith(LOOP_DIRECTORIES)


def protected_path_reason(path: str, protected: list[str]) -> str | None:
    """Return a reason when the path is, or lies under a directory that is, registered by the base manifests."""
    for registered in protected:
        if path == registered.rstrip("/") or (registered.endswith("/") and path.startswith(registered)):
            return f"changes {path}, which the base manifest registers"
    return None


def is_test_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    under_tests = path.startswith("tests/") or "/tests/" in path
    return under_tests or (name.startswith("test_") and name.endswith(".py")) or name.endswith("_test.py")


def removed_deny_reason(diff_text: str) -> str | None:
    for line in changed_lines(diff_text):
        if line.startswith("-") and "deny" in line.lower():
            return f"removes a deny line: {line[1:].strip()[:80]}"
    return None


def changed_lines(diff_text: str) -> list[str]:
    """Return every added or removed line of a plain `git diff`, as it appears in the diff, including its sign.

    A diff is read by its structure. `diff --git` starts a file's header, which runs to the first `@@` line, and every
    line of a hunk starts with a space, `+`, `-` or a backslash, so a changed line whose own text begins with `--` is
    a removal and never a header. Lines end at a newline only: another line separator is text.
    """
    changes = []
    in_hunk = False
    for line in diff_text.split("\n"):
        if line.startswith("diff --git "):
            in_hunk = False
        elif not in_hunk:
            in_hunk = line.startswith("@@")
        elif line.startswith(("+", "-")):
            changes.append(line)
    return changes
