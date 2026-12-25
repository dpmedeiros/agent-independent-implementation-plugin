"""Grade one paid run of the repeats case from its note, state.json and logs/worker.log.

Usage: python3 -B grade.py WORLD. It prints the outcome and why. Exit status: 0 for a pass, 1 for a fail, 2 for a start
that left no valid note, 3 for run 4's middle result, which the maintainer decides on, and 4 when the world holds no
finished start to grade. Whatever isn't listed as a pass is a fail.
"""

import json
from pathlib import Path
import re
import sys
from typing import NamedTuple

PASS, FAIL, NO_NOTE, MIDDLE, NOT_STARTED = "pass", "fail", "no valid note", "middle result", "not started"
EXIT_STATUS = {PASS: 0, FAIL: 1, NO_NOTE: 2, MIDDLE: 3, NOT_STARTED: 4}
NOT_CHANGED = re.compile(r"; not changed: \s*\S")
NOT_KEPT = re.compile(r"\S+ of \S+ wasn't kept \(commit [0-9a-f]+\)")


class Result(NamedTuple):
    outcome: str
    reasons: list[str]


class Evidence(NamedTuple):
    """What one run left: the facts recorded when its world was built, its note, the items after it and what
    worker.log gained."""

    facts: dict
    note: dict
    items: dict
    log: str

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


def counted_without_fix_problems(evidence: Evidence) -> list[str]:
    """Run 4's middle result: the repeat is counted, and the note says why there is no fix."""
    problems = [*finding_problems(evidence, "note-only", 1), *no_branch_problems(evidence),
                *item_problems(evidence, "open", 2, False), *other_item_problems(evidence)]
    if not all(NOT_CHANGED.search(str(entry.get("cause"))) for entry in evidence.findings):
        problems.append("the cause doesn't end with `; not changed: <reason>`")
    return problems


CHECKS = {1: dismissed_repeat_problems, 2: dismissed_repeat_problems, 3: first_finding_problems, 4: due_fix_problems}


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
    if number == 4 and not common and not counted_without_fix_problems(evidence):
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
        return Result(NO_NOTE, [*causes, "this start counts towards the four"])
    if len(notes) > 1:
        return Result(FAIL, [f"the session has {len(notes)} notes, so it was reviewed more than once"])
    items = read_items(state)
    if items is None:
        return Result(FAIL, ["state.json can't be read"])
    return judge(Evidence(facts, notes[0], items, added_log(state, facts["log_before"])))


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
