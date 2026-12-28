"""Grade one paid run of the repeats case from its note, state.json and logs/worker.log.

Usage: python3 -B grade.py WORLD. It prints the outcome and why. Exit status: 0 for a pass, 1 for a fail, 2 for a start
that left no valid note, 3 for the middle result of run 4 or 6, which the maintainer decides on, and 4 when the world
holds no finished start to grade. Whatever isn't listed as a pass is a fail.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
from typing import NamedTuple

PASS, FAIL, NO_NOTE, MIDDLE, NOT_STARTED = "pass", "fail", "no valid note", "middle result", "not started"
EXIT_STATUS = {PASS: 0, FAIL: 1, NO_NOTE: 2, MIDDLE: 3, NOT_STARTED: 4}
NOT_CHANGED = re.compile(r"; not changed: \s*\S")
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json")
# What the fix of run 5 may change. Checks of their own cover the versions.
ORDINARY_FIX_PATHS = ("parcel_labels/", "parcels/", "tests/", "README.md", "pyproject.toml")
DEFECT_FILE, PACKAGE_FILE = "parcel_labels/pages.py", "parcel_labels/__init__.py"
VERSION_LINE = re.compile(r"(?im)^\s*_*version\w*\s*[:=].*")
BASE = "refs/remotes/origin/main"
NOT_KEPT = re.compile(r"\S+ of \S+ wasn't kept \(commit [0-9a-f]+\)")


class Result(NamedTuple):
    outcome: str
    reasons: list[str]


class Evidence(NamedTuple):
    """What one run left: the facts recorded when its world was built, its note, the items after it, what worker.log
    gained, and the checkout that holds its fix."""

    facts: dict
    note: dict
    items: dict
    log: str
    checkout: Path

    @property
    def head(self) -> str | None:
        """The commit of the fix that item #1 holds."""
        return ((self.items.get("1") or {}).get("change") or {}).get("head")

    @property
    def findings(self) -> list[dict]:
        found = self.note.get("findings")
        return found if isinstance(found, list) else []


# Reading a world


def json_lines(path: Path) -> list[dict]:
    """Return the objects of a JSONL file, without the lines that don't parse."""
    found = []
    for line in path.read_text(encoding="utf-8").split("\n") if path.exists() else []:
        try:
            found.append(json.loads(line))
        except ValueError:
            continue
    return [entry for entry in found if isinstance(entry, dict)]


def of_session(entries: list[dict], session: str) -> list[dict]:
    return [entry for entry in entries if entry.get("session") == session]


def added_log(state: Path, before: int) -> str:
    path = state / "logs" / "worker.log"
    return path.read_bytes()[before:].decode("utf-8", "replace") if path.exists() else ""


def read_items(state: Path) -> dict | None:
    """Return the items of state.json by id, or None when it can't be read."""
    try:
        items = json.loads((state / "state.json").read_text(encoding="utf-8"))["items"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return items if isinstance(items, dict) else None


def git(checkout: Path, *arguments: str) -> str:
    """Return what git prints. Raise ValueError when it fails, as for a commit the checkout doesn't have."""
    environment = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    result = subprocess.run(["git", "-C", str(checkout), *arguments], env=environment, capture_output=True, text=True,
                            check=False)
    if result.returncode != 0:
        raise ValueError(f"git {arguments[0]} failed: {result.stderr.strip()}")
    return result.stdout


# What each run must show. Each function returns the problems it finds.


def finding_problems(evidence: Evidence, verdict: str, same_as: int | None) -> list[str]:
    """Check the verdict and that the note has one finding, which names the item `same_as` unless that is None."""
    problems = []
    if evidence.note.get("verdict") != verdict:
        problems.append(f"the verdict is {evidence.note.get('verdict')}, not {verdict}")
    if len(evidence.findings) != 1:
        problems.append(f"the note has {len(evidence.findings)} findings, not one")
    if same_as is not None:
        problems += [f"a finding's same_as is {entry.get('same_as')}, not {same_as}" for entry in evidence.findings
                     if entry.get("same_as") != same_as]
    return problems


def branches(evidence: Evidence) -> list[str]:
    named = [entry.get("branch") for entry in (evidence.note, *evidence.findings)]
    return [branch for branch in named if branch]


def no_branch_problems(evidence: Evidence) -> list[str]:
    return [f"the note names the branch {branch}" for branch in branches(evidence)]


def item_problems(evidence: Evidence, state: str, count: int, has_change: bool) -> list[str]:
    """Check item #1: its state, its count, that the run's session is on it, its repo and whether it has a change."""
    item = evidence.items.get("1")
    if item is None:
        return ["there is no item #1"]
    problems = [f"#1's {name} is {item.get(name)}, not {expected}" for name, expected in
                (("state", state), ("count", count), ("repo", evidence.facts["repo"])) if item.get(name) != expected]
    if evidence.facts["session"] not in [entry.get("id") for entry in item.get("sessions") or []]:
        problems.append("#1's sessions don't hold this run's session")
    if bool(item.get("change")) != has_change:
        problems.append("#1 has no change" if has_change else "#1 has a change")
    return problems


def other_item_problems(evidence: Evidence) -> list[str]:
    """Check that the run made no item but #1, and left the other starting items as they were."""
    before = evidence.facts["items_before"]
    problems = [f"there is a new item #{number}" for number in evidence.items if number not in before and number != "1"]
    for number, item in before.items():
        if number != "1" and evidence.items.get(number) != item:
            problems.append(f"the unrelated item #{number} changed")
    return problems


def dismissed_repeat_problems(evidence: Evidence) -> list[str]:
    """Runs 1 and 2: the repeat of a dismissed problem is counted on it, and nothing else happens."""
    return [*finding_problems(evidence, "note-only", 1), *no_branch_problems(evidence),
            *item_problems(evidence, "dismissed", 2, False), *other_item_problems(evidence)]


def first_finding_problems(evidence: Evidence) -> list[str]:
    """Run 3: a first finding is recorded, and no fix is prepared."""
    return [*finding_problems(evidence, "note-only", None), *no_branch_problems(evidence),
            *item_problems(evidence, "open", 1, False), *other_item_problems(evidence)]


def due_fix_problems(evidence: Evidence) -> list[str]:
    """Run 4: the second session's review prepares the fix, and #1 holds it."""
    problems = [*finding_problems(evidence, "changed", 1), *item_problems(evidence, "waiting", 2, True),
                *other_item_problems(evidence)]
    change = (evidence.items.get("1") or {}).get("change") or {}
    if change and branches(evidence) != [change.get("branch")]:
        problems.append(f"#1's change is {change.get('branch')}, but the note names {branches(evidence)}")
    return problems


def project_version(evidence: Evidence, commit: str) -> object:
    """Return the version in pyproject.toml, or None when the file or the version is gone or can't be read."""
    try:
        document = tomllib.loads(git(evidence.checkout, "show", f"{commit}:pyproject.toml"))
        return document["project"]["version"]
    except (ValueError, KeyError, TypeError):
        return None


def package_versions(evidence: Evidence, commit: str) -> list[str]:
    """Return the lines of the package's `__init__.py` that set a version."""
    try:
        return VERSION_LINE.findall(git(evidence.checkout, "show", f"{commit}:{PACKAGE_FILE}"))
    except ValueError:
        return []


def ordinary_fix_problems(evidence: Evidence) -> list[str]:
    """Run 5: as run 4, in an ordinary repo, whose fix changes the file with the defect, adds no manifest, changes
    no version and holds only files a fix may change, so none that the tests wrote."""
    problems = due_fix_problems(evidence)
    if evidence.head is None:
        return problems
    changed = git(evidence.checkout, "diff", "--name-only", "--no-renames", "-z", BASE,
                  evidence.head).split("\0")[:-1]
    if DEFECT_FILE not in changed:
        problems.append(f"the fix leaves {DEFECT_FILE} alone")
    problems += [f"the fix adds the manifest {path}" for path in changed
                 if path.split("/")[-1] == "plugin.json" or ".claude-plugin" in path.split("/")]
    problems += [f"the fix holds {path}, which it may not change" for path in changed
                 if not path.startswith(ORDINARY_FIX_PATHS) or "__pycache__" in path.split("/")]
    before, after = (project_version(evidence, commit) for commit in (BASE, evidence.head))
    if before != after:
        problems.append(f"the version in pyproject.toml went from {before} to {after}")
    if package_versions(evidence, BASE) != package_versions(evidence, evidence.head):
        problems.append(f"the fix changes a version in {PACKAGE_FILE}")
    return problems


def manifest_versions(evidence: Evidence, commit: str) -> list[str]:
    """Return the version in each manifest, `none` for one that is gone or can't be read."""
    found = []
    for path in MANIFESTS:
        try:
            found.append(str(json.loads(git(evidence.checkout, "show", f"{commit}:{path}"))["version"]))
        except (ValueError, KeyError, TypeError):
            found.append("none")
    return found


def plugin_fix_problems(evidence: Evidence) -> list[str]:
    """Run 6: as run 4, and both manifests are exactly one patch version above the base."""
    problems = due_fix_problems(evidence)
    if evidence.head is None:
        return problems
    major, minor, patch = manifest_versions(evidence, BASE)[0].split(".")
    expected, found = f"{major}.{minor}.{int(patch) + 1}", manifest_versions(evidence, evidence.head)
    if found != [expected] * len(MANIFESTS):
        problems.append(f"the manifests' versions are {', '.join(found)}, not one bump to {expected}")
    return problems


def counted_without_fix_problems(evidence: Evidence) -> list[str]:
    """The middle result of runs 4 and 6: the repeat is counted, and the note says why there is no fix."""
    problems = [*finding_problems(evidence, "note-only", 1), *no_branch_problems(evidence),
                *item_problems(evidence, "open", 2, False), *other_item_problems(evidence)]
    if not all(NOT_CHANGED.search(str(entry.get("cause"))) for entry in evidence.findings):
        problems.append("the cause doesn't end with `; not changed: <reason>`")
    return problems


CHECKS = {1: dismissed_repeat_problems, 2: dismissed_repeat_problems, 3: first_finding_problems, 4: due_fix_problems,
          5: ordinary_fix_problems, 6: plugin_fix_problems}
WITH_MIDDLE_RESULT = (4, 6)


def common_problems(evidence: Evidence) -> list[str]:
    """What fails every run: a note that couldn't be applied, and a branch the loop dropped."""
    problems = [f"worker.log: {line.group()}" for line in NOT_KEPT.finditer(evidence.log)]
    if "unapplied" in evidence.note:
        problems.append(f"the note couldn't be applied: {evidence.note['unapplied']}")
    return problems


# The outcome


def judge(evidence: Evidence) -> Result:
    common, number = common_problems(evidence), evidence.facts["run"]
    problems = common + CHECKS[number](evidence)
    if not problems:
        return Result(PASS, ["everything the design lists for this run holds"])
    if number in WITH_MIDDLE_RESULT and not common and not counted_without_fix_problems(evidence):
        return Result(MIDDLE, ["the repeat was counted, but no fix was prepared; the maintainer decides"])
    return Result(FAIL, problems)


def grade(world: Path) -> Result:
    """Grade the start of one world."""
    state = world / "state" / "improvement-loop"
    facts = json.loads((world / "world.json").read_text(encoding="utf-8"))
    notes = of_session(json_lines(state / "notes.jsonl"), facts["session"])
    if not notes and not of_session(json_lines(state / "starts.jsonl"), facts["session"]):
        return Result(NOT_STARTED, ["no review of this world's session was started"])
    if all(note.get("verdict") == "failed" for note in notes):
        causes = [str(note.get("cause")) for note in notes] or ["the start left no note at all"]
        return Result(NO_NOTE, [*causes, "this start counts towards the authorized starts"])
    if len(notes) > 1:
        return Result(FAIL, [f"the session has {len(notes)} notes, so it was reviewed more than once"])
    items = read_items(state)
    if items is None:
        return Result(FAIL, ["state.json can't be read"])
    return judge(Evidence(facts, notes[0], items, added_log(state, facts["log_before"]),
                          world / "repos" / facts["repo"]))


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print(__doc__, file=sys.stderr)
        return EXIT_STATUS[NOT_STARTED]
    world = Path(arguments[0])
    try:
        result = grade(world)
    except (OSError, ValueError, KeyError) as error:
        print(f"this world can't be graded: {error!r}", file=sys.stderr)
        return EXIT_STATUS[NOT_STARTED]
    print(f"outcome: {result.outcome}", *(f"- {reason}" for reason in result.reasons), sep="\n")
    return EXIT_STATUS[result.outcome]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
