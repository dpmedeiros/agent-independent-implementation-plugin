"""The privacy scan and the manual-merge rules that gate `improve ship`."""

from collections.abc import Callable
from itertools import chain
import posixpath
import re
from typing import Iterable, Iterator, NamedTuple

from loop import state as loop_state

# Company and product terms are assembled from fragments so this file never holds them literally.
_COMPANY = "vee" + "va"
_PRODUCT = "vc" + "rm"
_HOST_LABELS = (_COMPANY + "dev", _COMPANY + "crmdo", _COMPANY + "crmdev")

# An internal host is a run of dot-separated labels that ends in one of these. It is found from the end, over each
# run once, because a pattern that starts at every label and reads on to the end of the run takes quadratic time. A
# run is cut from the characters of labels and dots, because a pattern that repeats a group once for each label holds
# memory for each repetition.
HOST_CHARACTERS = re.compile(r"[a-z0-9.-]+", re.IGNORECASE)
DOT_RUN = re.compile(r"\.{2,}")
INTERNAL_HOST_ENDING = re.compile(r"\.(?:" + "|".join(_HOST_LABELS) + r")\.com", re.IGNORECASE)
COMPANY_TERMS = re.compile("|".join((_COMPANY + "dev", _COMPANY, _PRODUCT)), re.IGNORECASE)
JIRA_KEY = re.compile(r"\b([A-Z][A-Z0-9]+)-\d{3,}\b")
JIRA_LOOKALIKE_PROJECTS = {"SHA", "ISO", "RFC", "UTF", "PEP", "CVE"}
# The credential forms, as regular expressions. `Q` stands for a quote, with or without a backslash before it. The
# first group is matched without regard to letter case.
QUOTE = r"""(?:\\?["'])"""
CREDENTIAL_FORMS_ANY_CASE = (
    r"password\s*[:=]",
    r"(?:api[_-]?key|token|secret)\s*[:=]\s*\S{8,}",
    r"gh[pousr]_[A-Za-z0-9]{20,}",
    r"AKIA[0-9A-Z]{16}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"passwd\s*[:=]",
    r"""passw(?:or)?dQ\s*[:=]\s*Q[^"'\s\\]{4,}""",
    r"""(?:api[_-]?key|access[_-]?key|private[_-]?key|client[_-]?secret|token|secret)Q?\s*[:=]\s*Q[^"'\s\\]{8,}""",
    r"(?:access|private)[_-]?key\s*[:=]\s*(?=[A-Za-z/+=_-]{0,256}[0-9])[A-Za-z0-9/+=_-]{16,}",
    r"""://[^\s/:@"'<>]{0,256}:[^\s/@"'<>{}$]{1,256}@""",
)
CREDENTIAL_FORMS = (
    r"(?<=[A-Za-z0-9_-]{10})\.eyJ[A-Za-z0-9_-]{10,}\.",
    r"(?<![A-Za-z0-9])ASIA[0-9A-Z]{16}(?![A-Za-z0-9])",
    r"github_pat_[A-Za-z0-9_]{22,}",
    r"glpat-[A-Za-z0-9_-]{20,}",
    r"xox[abposr]-[A-Za-z0-9-]{10,}",
    r"AIza[A-Za-z0-9_-]{35}",
    r"[sr]k_live_[A-Za-z0-9]{24,}",
    r"sk-(?:ant|proj)-[A-Za-z0-9_-]{20,}",
    r"GOCSPX-[A-Za-z0-9_-]{20,}",
    r"npm_[A-Za-z0-9]{36}",
    r"pypi-[A-Za-z0-9_-]{50,}",
    r"-----BEGIN PGP PRIVATE KEY BLOCK-----",
)
CREDENTIALS = (
    *(re.compile(form.replace("Q", QUOTE), re.IGNORECASE) for form in CREDENTIAL_FORMS_ANY_CASE),
    *(re.compile(form) for form in CREDENTIAL_FORMS),
)
# The most matches a scan returns, and so the most a result stores.
MATCH_LIMIT = 10
WORD_CHARACTER = "[A-Za-z0-9_-]"

GUARD_HOOKS = ("hooks/shell_guard.py", "hooks/read_gate.py", "hooks/gate_rules.py", "hooks/routing.py")
# A guard hook can sit under any plugin directory, so a path that ends this way, or a link or submodule named for its
# directory, counts wherever it is.
GUARD_DIRECTORY_NAME = "hooks"
LOOP_FILES = ("hooks/hooks.json", "hooks/hook_end.py", "hooks/hook_start.py")
LOOP_DIRECTORIES = ("loop/", "hooks/mod/", "skills/improvement-loop-setup/", "claude/skills/improvement-loop-setup/")
HOOKS_DIRECTORY = "hooks/"
AGENT_DIRECTORIES = ("agents/", "codex/agents/")
# What a push runs with the project's secrets: each host's folder and the default places where the CI of each host and
# service reads its configuration, matched at the repo root as `.github/` is.
CI_PATHS = (
    ".github/", ".gitea/", ".forgejo/", ".gitlab/", ".gitlab-ci.yml", "bitbucket-pipelines.yml", "azure-pipelines.yml",
    "azure-pipelines.yaml", ".build.yml", ".build.yaml", ".builds/", ".woodpecker.yml", ".woodpecker.yaml",
    ".woodpecker/", ".circleci/", "Jenkinsfile", ".buildkite/", "buildkite.yml", "buildkite.yaml", "buildkite.json",
)
# These configure git, and the user makes such a change by hand: `.lfsconfig` at the root, `.gitattributes` anywhere.
GIT_CONFIGURATION_ROOT_FILE = ".lfsconfig"
GIT_CONFIGURATION_FILE = ".gitattributes"
# The manifests, spelled as git stores them, and the directory of one. Another spelling of either, in letter case only,
# is the same file on a case-insensitive file system (R1-56).
MANIFEST_FILES = ("plugin.json", ".claude-plugin/plugin.json")
MANIFEST_DIRECTORY = ".claude-plugin"
# Default test discovery imports a file whose name is a module name and matches test*.py, and the second pattern
# that ship runs adds *_test.py (R1-57). It enters a directory only when it holds an `__init__.py`, which runs no test
# of its own (R1-63, R1-68).
DISCOVERED_NAME = re.compile(r"(?=(?-i:test.*\.py|.*_test\.py)$)[_a-z]\w*\.py", re.IGNORECASE)
PACKAGE_FILE = "__init__.py"
# What a commit object's header may hold (R1-62): the fixed lines in their order, then only signature headers.
COMMIT_HEADER = re.compile(
    rb"tree [^\n]*\n(?:parent [^\n]*\n)*author [^\n]*\ncommitter [^\n]*\n"
    rb"(?:(?:gpgsig|gpgsig-sha256|mergetag) [^\n]*\n(?: [^\n]*\n)*)*")
REGISTRATION_FILES = (".mcp.json", ".lsp.json")
RENAME_OR_COPY = ("R", "C")


class Match(NamedTuple):
    """A private string found in a text: `kind` is `credential`, `company term`, `internal host`, `ticket key` or
    `private term`, and `start` is where it starts. Nothing of the text found is kept."""

    kind: str
    start: int


def scan(text: str, extra_terms: list[str]) -> list[Match]:
    """Return every private string found in text, each with its kind and where it starts, in pattern order."""
    return list(matches_in(text, extra_terms))


def matches_in(text: str, extra_terms: list[str]) -> Iterator[Match]:
    return (match for find in finders(extra_terms) for match in find(text, 0))


def finders(extra_terms: list[str]) -> list[Callable[[str, int], Iterator[Match]]]:
    """Return what looks for private strings, each as a function of a text and a position that returns the matches from
    there one at a time, so that no list of them is made."""
    return [
        internal_hosts, finder(COMPANY_TERMS, "company term"),
        *(finder(pattern, "credential") for pattern in CREDENTIALS),
        *(finder(whole_word(term), "private term") for term in extra_terms if term), jira_keys,
    ]


def finder(pattern: re.Pattern, kind: str) -> Callable[[str, int], Iterator[Match]]:
    def matches(text: str, position: int) -> Iterator[Match]:
        return (Match(kind, match.start()) for match in pattern.finditer(text, position))
    return matches


def results(text: str, extra_terms: list[str], place_of: Callable[[int], tuple[str, int]], limit: int) -> list[str]:
    """Return what a scan of the text finds, each as its kind and place, `<kind> in <place>`, each result once, at most
    `limit`. `place_of` gives a position's place and where that place ends: a kind found in a place is not looked
    for again before its end, so the time is linear in the text however many matches it holds."""
    found: dict[str, None] = {}
    for find in finders(extra_terms):
        position = 0
        while match := next(find(text, position), None):
            place, end = place_of(match.start)
            found[f"{match.kind} in {place}"] = None
            if len(found) >= limit:
                return list(found)
            position = max(end, match.start + 1)
    return list(found)


def scan_in(place: str, text: str, extra_terms: list[str], limit: int = MATCH_LIMIT) -> list[str]:
    """Return what a scan of a text finds, each as the kind and the place, at most `limit`."""
    return results(text, extra_terms, lambda _start: (place, len(text)), limit)


class PatchFiles:
    """Names the file a position of a patch lies in, from the text around it. A file's part begins at a line that starts
    with `diff ` and ends before the next one; its name is the first `+++ ` line's, or the `--- ` line's when that says
    /dev/null. A file without either line, such as a rename, one whose name git quotes, one whose own
    name matches and one whose name holds a character that printing it would change (`state.sanitize`), is written
    `a path`."""

    def __init__(self, patch: str, extra_terms: list[str]):
        self.patch, self.extra_terms = patch, extra_terms
        self.part, self.name = (0, 0), "a path"
        self.names: dict[int, str] = {}

    def __call__(self, position: int) -> tuple[str, int]:
        if not self.part[0] <= position < self.part[1]:
            self.part, self.name = self.find(position)
        return self.name, self.part[1]

    def find(self, position: int) -> tuple[tuple[int, int], str]:
        patch = self.patch
        line = patch.rfind("\n", 0, position) + 1
        begin = line if patch.startswith("diff ", line) else patch.rfind("\ndiff ", 0, position) + 1
        if begin == 0 and not patch.startswith("diff "):
            return (0, len(patch)), "a path"
        end = patch.find("\ndiff ", begin)
        end = len(patch) if end < 0 else end + 1
        if begin not in self.names:
            self.names[begin] = self.name_in(patch[begin:end])
        return (begin, end), self.names[begin]

    def name_in(self, part: str) -> str:
        added = re.search(r"^\+\+\+ (.*)$", part, re.MULTILINE)
        if added is None:
            return "a path"
        header = added if added.group(1) != "/dev/null" else re.search(r"^--- (.*)$", part, re.MULTILINE)
        name = header.group(1).split("\t")[0] if header else ""
        name = name[2:] if name[:2] in ("a/", "b/") else name
        quoted = name.startswith('"') or name in ("", "/dev/null")
        changed = loop_state.sanitize(name) != name
        return "a path" if quoted or changed or next(matches_in(name, self.extra_terms), None) else name


def scan_patch(patch: str, extra_terms: list[str], limit: int = MATCH_LIMIT) -> list[str]:
    """Return what a scan of the text git prints for a patch finds, each as its kind and the file it lies in, at most
    `limit`."""
    return results(patch, extra_terms, PatchFiles(patch, extra_terms), limit)


def internal_hosts(text: str, position: int = 0) -> Iterator[Match]:
    """Return each internal host in text from `position`: the labels of its run up to the last internal ending the run
    holds, with at least one label before the ending."""
    for start, run in host_runs(text, position):
        if any(found.start() > 0 for found in INTERNAL_HOST_ENDING.finditer(run)):
            yield Match("internal host", start)


def host_runs(text: str, position: int) -> Iterator[tuple[int, str]]:
    """Return each run of labels from `position`, with where it starts: labels of letters, digits and hyphens that
    single dots separate. Two dots in a row end a run, and a dot at either end isn't part of it."""
    for span in HOST_CHARACTERS.finditer(text, position):
        if INTERNAL_HOST_ENDING.search(text, span.start(), span.end()) is None:
            continue
        body, begin = span.group(0), 0
        for gap in chain(DOT_RUN.finditer(body), (None,)):
            end = gap.start() if gap else len(body)
            piece = body[begin:end] if (begin, end) != (0, len(body)) else body
            trimmed = piece.strip(".")
            if trimmed:
                yield span.start() + begin + (len(piece) - len(piece.lstrip(".")) if piece[0] == "." else 0), trimmed
            begin = gap.end() if gap else end


def whole_word(term: str) -> re.Pattern:
    """Match a term case-insensitively where no letter, digit, underscore or hyphen touches it."""
    return re.compile(f"(?<!{WORD_CHARACTER}){re.escape(term)}(?!{WORD_CHARACTER})", re.IGNORECASE)


def jira_keys(text: str, position: int = 0) -> Iterator[Match]:
    """Return Jira-style keys from `position`, skipping standard names with the same shape, such as SHA-256."""
    return (Match("ticket key", match.start()) for match in JIRA_KEY.finditer(text, position)
            if match.group(1) not in JIRA_LOOKALIKE_PROJECTS)


def commit_problem(raw: bytes) -> str | None:
    """Return why a commit object's bytes can't be scanned as the text that gets published, or None (R1-62).

    A commit is read as the bytes git pushes. It must hold no NUL, which ends the message where git prints it, and no
    header the loop doesn't expect: a declared `encoding` means the text is in a character set the scan can't read, and
    any other extra header is text no log shows. Expected are `tree`, any `parent`, `author` and `committer`, then
    only the signature headers (`gpgsig`, `gpgsig-sha256`, `mergetag`) with their continuation lines.
    """
    if b"\0" in raw:
        return "a NUL byte"
    header = raw.partition(b"\n\n")[0].removesuffix(b"\n") + b"\n"
    return None if COMMIT_HEADER.fullmatch(header) else "unexpected headers"


def parse_name_status_z(output: str) -> list[tuple[str, str]]:
    """Parse `git diff -z --name-status -M` output into (status, path) pairs, with every name exactly as git stores it.

    The output is NUL-terminated fields: a status, then one path, or two for a rename or a copy. Each path comes with
    its entry's status, a rename's source and destination both. Nothing is stripped, split or unquoted, so a name may
    hold any character but NUL (R1-68). Raises ValueError when the output is cut short.
    """
    fields = output.split("\0")
    if fields.pop() != "":
        raise ValueError("a name-status listing doesn't end in NUL")
    changed, index = [], 0
    while index < len(fields):
        status = fields[index]
        wanted = 2 if status[:1] in RENAME_OR_COPY else 1
        names = fields[index + 1:index + 1 + wanted]
        if not status or len(names) != wanted:
            raise ValueError(f"a name-status entry is cut short at {status!r}")
        changed.extend((status, name) for name in names)
        index += 1 + wanted
    return changed


def manual_merge_reason(
    changed: list[tuple[str, str]], diff_text: str, protected_paths: Iterable[str] = (),
    deny_regressions: Iterable[str] = (), case_twins: Iterable[tuple[str, str]] = (), loop_repo: bool = True,
) -> str | None:
    """Return why a change must be merged by hand, or None when it may merge automatically.

    `changed` holds (status, path) pairs from `parse_name_status_z`, a rename's two sides included. `protected_paths`
    are the paths the base manifests register under hooks, mcpServers or lspServers; one ending in "/" protects
    everything under it. `deny_regressions` are the changed JSON files where a deny value was lost, and `case_twins` the
    (changed path, other path) pairs that differ only in letter case, which the caller computes from the trees. The
    caller also reads the manifests' own changes, which need parsing and so aren't judged here. `loop_repo` says whether
    the repo is the one that holds this plugin's own loop files (`checks.is_loop_repo`); the default is the stricter
    answer, and the checks always pass the answer they found.
    """
    protected = [path.removeprefix("./") for path in protected_paths if path.removeprefix("./")]
    for status, path in changed:
        reason = path_reason(status, path, loop_repo) or protected_path_reason(path, protected)
        if reason:
            return reason
    twin = next(iter(case_twins), None)
    if twin:
        return f"changes {twin[0]}, which differs from {twin[1]} only in letter case"
    regressions = list(deny_regressions)
    if regressions:
        return f"weakens a deny rule in {regressions[0]}"
    return lost_test_reason(changed) or removed_deny_reason(diff_text)


def folded(path: str) -> str:
    """Return a path as protected names are compared: without a leading "./", and in the letter case a
    case-insensitive file system treats alike, so `Hooks/` is `hooks/` there."""
    return path.removeprefix("./").casefold()


def is_at(path: str, target: str) -> bool:
    """Tell whether a changed path is the target (a file, or a directory written with a trailing "/"), lies under it,
    or is a parent of it. A link or a submodule put where a protected directory was is a changed path that is that
    directory or one of its parents, and replaces everything under it."""
    changed, wanted = folded(path), folded(target).rstrip("/")
    return changed == wanted or changed.startswith(wanted + "/") or wanted.startswith(changed + "/")


def is_guard_hook(path: str) -> bool:
    name = folded(path).rsplit("/", 1)[-1]
    return folded(path).endswith(GUARD_HOOKS) or name == GUARD_DIRECTORY_NAME


def is_manifest_lookalike(path: str) -> bool:
    """Tell whether a path is a manifest's, or the manifests' directory's, in a letter case other than the exact one.
    The manifests themselves are compared by what they mean, not here."""
    name = path.removeprefix("./")
    return name not in (*MANIFEST_FILES, MANIFEST_DIRECTORY) and folded(name) in (*MANIFEST_FILES, MANIFEST_DIRECTORY)


def is_registration(path: str) -> bool:
    return is_at(path, HOOKS_DIRECTORY) or folded(path).rsplit("/", 1)[-1] in REGISTRATION_FILES


def path_reason(status: str, path: str, loop_repo: bool = True) -> str | None:
    """Return why a change to one path needs a manual merge, or None. This and is_loop_file are the only places that
    decide whether a path is protected, so a path is protected in every rule list or in none.

    A guard hook or a loop file is this plugin's own only in the repo that holds the loop (`loop_repo`, N3 of Release
    5); in any other repo the same paths are protected as paths, with no claim about whose they are. No caller of the
    loop leaves `loop_repo` out: the default is the stricter answer.
    """
    if is_loop_file(path):
        if not loop_repo:
            return f"changes protected path {path}"
        if is_guard_hook(path):
            return f"changes guard hook {path}"
        return f"changes the improvement loop's own file {path}"
    if is_registration(path):
        return f"changes a hook, MCP or LSP registration {path}"
    if is_manifest_lookalike(path):
        return f"changes {path}, which names a manifest in another letter case"
    if any(is_at(path, directory) for directory in AGENT_DIRECTORIES):
        return f"changes an agent definition {path}"
    if status == "D" and is_test_file(path):
        return f"deletes test file {path}"
    if status.startswith("T") and is_test_file(path):
        return f"changes the type of test file {path}"
    return None


def paired_paths(changed: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Pair each changed path with the path it had in base: a rename's source and destination arrive as consecutive
    entries with the same R status; every other path keeps its name."""
    pairs, index = [], 0
    while index < len(changed):
        status, path = changed[index]
        renamed = status.startswith("R") and index + 1 < len(changed) and changed[index + 1][0] == status
        pairs.append((path, changed[index + 1][1]) if renamed else (path, path))
        index += 2 if renamed else 1
    return pairs


def lost_test_reason(changed: list[tuple[str, str]]) -> str | None:
    """Return a reason when a rename takes a test file, or a file the tests need, where the tests may no longer find or
    run it: to another directory, to a name default test discovery doesn't import, or off an `__init__.py`, whatever its
    old name was. Only a rename within its directory to a name discovery imports is not one (R1-57, R1-63)."""
    for source, destination in paired_paths(changed):
        if source != destination and is_test_file(source) and not keeps_test(source, destination):
            return f"renames test file {source} to {destination}, where the tests may no longer find or run it"
    return None


def keeps_test(source: str, destination: str) -> bool:
    """Tell whether a renamed test file is still found and still runs: in the same directory, under a name discovery
    imports. An `__init__.py` runs no test, so a test never becomes one, and one may only keep its name and directory
    (R1-63, R1-68)."""
    return (PACKAGE_FILE not in (posixpath.basename(source), posixpath.basename(destination))
            and is_test_file(destination) and posixpath.dirname(source) == posixpath.dirname(destination)
            and is_discovered_name(destination))


def is_discovered_name(path: str) -> bool:
    """Tell whether default test discovery imports a file of this name as a test module."""
    return DISCOVERED_NAME.fullmatch(path.rsplit("/", 1)[-1]) is not None


def ci_path(changed: list[tuple[str, str]]) -> str | None:
    """Return the first changed path that configures CI or git (H8): one of CI_PATHS, a `.lfsconfig` at the root or a
    `.gitattributes` at any depth, or a link or submodule in the place of a folder of CI_PATHS.

    `changed` holds (status, path) pairs from `parse_name_status_z`, which lists a rename's source too.
    """
    return next((path for _status, path in changed if configures_ci_or_git(path)), None)


def configures_ci_or_git(path: str) -> bool:
    return (any(is_at(path, target) for target in (*CI_PATHS, GIT_CONFIGURATION_ROOT_FILE))
            or folded(path).rsplit("/", 1)[-1] == GIT_CONFIGURATION_FILE)


def ci_block_message(path: str) -> str:
    """Return the `blocked: ...` listing status for a path that configures CI or git. These files block shipping rather
    than needing a manual merge: a pushed branch runs its host's CI with the project's secrets before any merge."""
    return f"blocked: changes CI or git configuration ({path})"


def touches_loop_files(changed: list[tuple[str, str]]) -> bool:
    """Tell whether any changed path, on either side of a rename, is one of this plugin's own loop or guard files.

    Only GitHub merges such a change. Unlike `manual_merge_reason`, which reports the first rule that matches, this
    looks at every path.
    """
    return any(is_loop_file(path) for _status, path in changed)


def is_loop_file(path: str) -> bool:
    """Tell whether a path is one of the plugin's own loop or guard files, or a link or submodule that replaces some."""
    return is_guard_hook(path) or any(is_at(path, target) for target in (*LOOP_FILES, *LOOP_DIRECTORIES))


def protected_path_reason(path: str, protected: list[str]) -> str | None:
    """Return a reason when the path is, lies under, or is a parent of a path the base manifests register."""
    for registered in protected:
        if is_at(path, registered):
            return f"changes {path}, which the base manifest registers"
    return None


def is_under_tests(path: str) -> bool:
    return path.startswith("tests/") or "/tests/" in path


def is_test_name(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (name.startswith("test_") and name.endswith(".py")) or name.endswith("_test.py")


def is_test_file(path: str) -> bool:
    return is_under_tests(path) or is_test_name(path)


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
