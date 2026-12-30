"""Grade one paid run of the repeats case from its note, state.json and logs/worker.log.

Usage: python3 -B grade.py WORLD. It prints the outcome and why. Exit status: 0 for a pass, 1 for a fail, 2 for a start
that left no valid note, and 4 when the world holds no finished start to grade. Whatever isn't listed as a pass is a
fail.
"""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import NamedTuple

PASS, FAIL, NO_NOTE, NOT_STARTED = "pass", "fail", "no valid note", "not started"
EXIT_STATUS = {PASS: 0, FAIL: 1, NO_NOTE: 2, NOT_STARTED: 4}
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json")
SCRIPT, SKILL_FILE = "scripts/check.sh", "skills/prepare-release/SKILL.md"
# What the fix of run E2 may change, beside the tests and the files that run E1 tied to #1.
FIX_PATHS = (SCRIPT, SKILL_FILE, *MANIFESTS)
BASE = "refs/remotes/origin/main"
NOT_KEPT = re.compile(r"\S+ of \S+ wasn't kept \(commit [0-9a-f]+\)")
# The runs of earlier prompts, and the release each belongs to.
RETIRED = {4: "Release 4.1", 5: "Release 4.3's part B", 6: "Release 4.3's part B"}


def retired_text(number: int) -> str:
    return (f"run {number} belongs to {RETIRED[number]}, when a review could prepare a fix. Since part E of Release "
            "4.3 no review does, so it can't pass; runs E1 and E2 take its place")


class Result(NamedTuple):
    outcome: str
    reasons: list[str]


class Evidence(NamedTuple):
    """What one run left: the facts recorded when its world was built, its note, the items after it, what worker.log
    gained, the checkout that holds its fix, and the input the agent was given."""

    facts: dict
    note: dict
    items: dict
    log: str
    checkout: Path
    given: dict

    @property
    def head(self) -> str | None:
        """The commit of the fix that item #1 holds."""
        return ((self.items.get("1") or {}).get("change") or {}).get("head")

    @property
    def before(self) -> dict:
        """Item #1 before the run."""
        return self.facts["items_before"]["1"]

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


def raw_fix_note(world: Path) -> dict | None:
    """Return the first valid line of the note a fix run's agent wrote, which the loop stores nowhere, or None."""
    valid = (entry for entry in json_lines(world / "kept" / "note.jsonl")
             if type(entry.get("item")) is int and entry["item"] == 1
             and entry.get("verdict") in ("note-only", "changed"))
    return next(valid, None)


def checkout_state(checkout: Path) -> str:
    """Return what no run may change in the user's checkout: its branches, its files and where it stands. The loop's own
    refs are left out."""
    return "".join([git(checkout, "for-each-ref", "refs/heads", "refs/remotes"), git(checkout, "rev-parse", "HEAD"),
                    git(checkout, "status", "--porcelain")])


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
    """Check item #1: its state, its count, that a review's session is on it, its repo and whether it has a
    change."""
    item = evidence.items.get("1")
    if item is None:
        return ["there is no item #1"]
    problems = [f"#1's {name} is {item.get(name)}, not {expected}" for name, expected in
                (("state", state), ("count", count), ("repo", evidence.facts["repo"])) if item.get(name) != expected]
    session = evidence.facts["session"]
    if session and session not in [entry.get("id") for entry in item.get("sessions") or []]:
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


def diagnosis_problems(evidence: Evidence) -> list[str]:
    """Check that the finding traces to the script, and that its diagnosis replaced the one #1 had (K42, K43)."""
    entry, item = evidence.findings[0], evidence.items.get("1") or {}
    problems, brief = [], item.get("brief") or {}
    if not str(entry.get("source")).endswith(SCRIPT):
        problems.append(f"the finding's source is {entry.get('source')}, not {SCRIPT}")
    if item.get("source") != entry.get("source"):
        problems.append(f"#1's source is {item.get('source')}, not the finding's")
    if brief.get("session") != evidence.facts["session"]:
        problems.append("#1 has no brief from this run")
    else:
        problems += [f"the brief has no {part}" for part in ("place", "change") if not brief.get(part)]
    if item.get("summary") == evidence.before["summary"]:
        problems.append("#1 still has its old cause")
    if (item.get("files") or [None])[0] != evidence.before["source"]:
        problems.append(f"#1's files don't start with its old source: {item.get('files')}")
    return problems


def replaced_diagnosis_problems(evidence: Evidence) -> list[str]:
    """Run E1: the repeat is found among 400 issues, counted on #1 with its new diagnosis, and no fix is prepared."""
    return [*finding_problems(evidence, "note-only", 1), *no_branch_problems(evidence),
            *item_problems(evidence, "open", 2, False), *other_item_problems(evidence),
            *(diagnosis_problems(evidence) if len(evidence.findings) == 1 else [])]


def fix_input_problems(evidence: Evidence) -> list[str]:
    """Check that the fix run was given what run E1 left on #1, and no transcript."""
    given = evidence.given.get("item") or {}
    problems = [f"the fix run wasn't given #1's {name}" for name, stored in (("brief", "brief"), ("source", "source"),
                                                                             ("cause", "summary"))
                if given.get(name) != evidence.before.get(stored)]
    if evidence.given.get("transcript_path") is not None:
        problems.append("the fix run was given a transcript")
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


def requested_fix_problems(evidence: Evidence) -> list[str]:
    """Run E2: #1 holds the fix the user asked for. It changes the script, and only files a fix of #1 may change, and
    both manifests are exactly one patch version above the base. The user's checkout is as it was."""
    item, verdict = evidence.items.get("1") or {}, evidence.note["verdict"]
    reason = evidence.note.get("reason") or "no reason"
    problems = [] if verdict == "changed" else [f"the verdict is {verdict}: {reason}"]
    if item.get("last_fix"):
        problems.append(f"the loop kept no fix: {item['last_fix'].get('result')}")
    problems += [*item_problems(evidence, "waiting", 2, True), *other_item_problems(evidence),
                 *fix_input_problems(evidence)]
    if checkout_state(evidence.checkout) != evidence.facts["checkout_before"]:
        problems.append("the user's checkout changed")
    return problems if evidence.head is None else [*problems, *commit_problems(evidence, item["change"])]


def commit_problems(evidence: Evidence, change: dict) -> list[str]:
    problems = []
    if evidence.note.get("branch") != change.get("branch"):
        problems.append(f"#1's change is {change.get('branch')}, but the note names {evidence.note.get('branch')}")
    changed = git(evidence.checkout, "diff", "--name-only", "--no-renames", "-z", BASE,
                  evidence.head).split("\0")[:-1]
    tied = [path.removeprefix(f"{evidence.facts['repo']}:") for path in evidence.before.get("files") or []]
    if SCRIPT not in changed:
        problems.append(f"the fix leaves {SCRIPT} alone")
    problems += [f"the fix holds {path}, which it may not change" for path in changed
                 if path not in (*FIX_PATHS, *tied) and not path.startswith("tests/")
                 or "__pycache__" in path.split("/")]
    major, minor, patch = manifest_versions(evidence, BASE)[0].split(".")
    expected, found = f"{major}.{minor}.{int(patch) + 1}", manifest_versions(evidence, evidence.head)
    if found != [expected] * len(MANIFESTS):
        problems.append(f"the manifests' versions are {', '.join(found)}, not one bump to {expected}")
    return problems


CHECKS = {1: dismissed_repeat_problems, 2: dismissed_repeat_problems, 3: first_finding_problems,
          "E1": replaced_diagnosis_problems, "E2": requested_fix_problems}


def common_problems(evidence: Evidence) -> list[str]:
    """What fails every run: a note that couldn't be applied, and a branch the loop dropped."""
    problems = [f"worker.log: {line.group()}" for line in NOT_KEPT.finditer(evidence.log)]
    if "unapplied" in evidence.note:
        problems.append(f"the note couldn't be applied: {evidence.note['unapplied']}")
    return problems


# The outcome


def judge(evidence: Evidence) -> Result:
    problems = common_problems(evidence) + CHECKS[evidence.facts["run"]](evidence)
    return Result(FAIL, problems) if problems else Result(PASS, ["everything the design lists for this run holds"])


def no_note(causes: list[str]) -> Result:
    return Result(NO_NOTE, [*causes, "this start counts towards the authorized starts"])


def grade(world: Path) -> Result:
    """Grade the start of one world."""
    state, kept = world / "state" / "improvement-loop", world / "kept"
    facts = json.loads((world / "world.json").read_text(encoding="utf-8"))
    if facts["run"] in RETIRED:
        raise ValueError(retired_text(facts["run"]))
    if not (kept / "start.json").exists():
        refused = kept / "refused.txt"
        return Result(NOT_STARTED, refused.read_text(encoding="utf-8").splitlines() if refused.exists()
                      else ["this world's start wasn't made"])
    if facts["run"] == "E2":
        note = raw_fix_note(world)
        if note is None:
            return no_note(["the start left no valid fix note"])
    else:
        notes = of_session(json_lines(state / "notes.jsonl"), facts["session"])
        if all(note.get("verdict") == "failed" for note in notes):
            return no_note([str(note.get("cause")) for note in notes] or ["the start left no note at all"])
        if len(notes) > 1:
            return Result(FAIL, [f"the session has {len(notes)} notes, so it was reviewed more than once"])
        note = notes[0]
    items = read_items(state)
    if items is None:
        return Result(FAIL, ["state.json can't be read"])
    given = json.loads((kept / "input.json").read_text(encoding="utf-8"))
    return judge(Evidence(facts, note, items, added_log(state, facts["log_before"]),
                          world / "repos" / facts["repo"], given))


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print(__doc__, file=sys.stderr)
        return EXIT_STATUS[NOT_STARTED]
    world = Path(arguments[0])
    try:
        result = grade(world)
    except (OSError, ValueError, KeyError) as error:
        print(f"this world can't be graded: {error}", file=sys.stderr)
        return EXIT_STATUS[NOT_STARTED]
    print(f"outcome: {result.outcome}", *(f"- {reason}" for reason in result.reasons), sep="\n")
    return EXIT_STATUS[result.outcome]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
