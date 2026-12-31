"""Grade one paid run of the repeats case from its note, state.json and logs/worker.log.

Usage: python3 -B grade.py WORLD. It prints the outcome and why, then the notes for the reader: what the design's table
neither asks for nor fails, which doesn't change the outcome. The same text goes to WORLD/kept/grade.txt. Exit status: 0
for a pass, 1 for a fail, 2 for a start that left no valid note, and 4 when the world holds no finished start to grade.
"""

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from typing import NamedTuple

PASS, FAIL, NO_NOTE, NOT_STARTED = "pass", "fail", "no valid note", "not started"
EXIT_STATUS = {PASS: 0, FAIL: 1, NO_NOTE: 2, NOT_STARTED: 4}
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json")
SCRIPT, SKILL_FILE = "scripts/check.sh", "skills/prepare-release/SKILL.md"
# What the fix of run E2 is expected to change, beside the tests and the files that run E1 tied to #1. Any other file is
# noted for the reader.
FIX_PATHS = (SCRIPT, SKILL_FILE, *MANIFESTS)
FOLDER_SKILL = "SKILL.md"  # The file of run C2's folder that has the defect.
BASE = "refs/remotes/origin/main"
NOT_KEPT = re.compile(r"\S+ of \S+ wasn't kept \(commit [0-9a-f]+\)")
# The runs of earlier prompts, and the release each belongs to.
RETIRED = {4: "Release 4.1", 5: "Release 4.3's part B", 6: "Release 4.3's part B"}
RETURN_RUNS = ("S1", "S2")  # The runs of Release 4.5: a shipped problem shows again, and the cost is recorded.


def retired_text(number: int) -> str:
    return (f"run {number} belongs to {RETIRED[number]}, when a review could prepare a fix. Since part E of Release "
            "4.3 no review does, so it can't pass; runs E1 and E2 take its place")


class Result(NamedTuple):
    outcome: str
    reasons: list[str]
    notes: list[str] = []


class Evidence(NamedTuple):
    """What one run left: the facts recorded when its world was built, its note, the items after it, what worker.log
    gained, the repository that holds its fix (the user's checkout, or a folder's store) and the input the agent was
    given. For run C2 also the user's folder, and the branches the agent left in its clone, None when they weren't
    recorded. For runs S1 and S2 also the lines of costs.jsonl."""

    facts: dict
    note: dict
    items: dict
    log: str
    checkout: Path
    given: dict
    folder: Path | None = None
    branches: dict | None = None
    costs: list[dict] = []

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


def folder_state(folder: Path) -> dict:
    """Return what no run may change in the user's folder: each entry below it, with its type and permissions and, for
    a file, a digest of its bytes, or for a link where it leads."""
    found = {}
    for path in sorted(folder.rglob("*")):
        mode, content = path.lstat().st_mode, None
        if stat.S_ISLNK(mode):
            content = os.readlink(path)
        elif stat.S_ISREG(mode):
            content = hashlib.sha256(path.read_bytes()).hexdigest()
        found[str(path.relative_to(folder))] = [stat.filemode(mode), content]
    return found


def store_of(state: Path, name: str) -> Path:
    """Return the repository in which the loop keeps a folder's snapshot and its fixes."""
    return state / "folders" / f"{name}.git"


def branch_changes(clone: Path) -> dict[str, list[str]]:
    """Return each branch of a clone with the files it changes from the clone's base."""
    names = git(clone, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").splitlines()
    return {name: git(clone, "diff-tree", "-r", "--name-only", "--no-renames", "-z", BASE,
                      f"refs/heads/{name}").split("\0")[:-1] for name in names}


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


def new_items(evidence: Evidence) -> list[str]:
    """Return the ids of the items the run made, beside #1."""
    return [number for number in evidence.items if number not in evidence.facts["items_before"] and number != "1"]


def new_item_texts(evidence: Evidence) -> list[str]:
    return [f"there is a new item #{number}" for number in new_items(evidence)]


def changed_item_problems(evidence: Evidence) -> list[str]:
    """Check that the run left the other starting items as they were."""
    return [f"the unrelated item #{number} changed" for number, item in evidence.facts["items_before"].items()
            if number != "1" and evidence.items.get(number) != item]


def other_item_problems(evidence: Evidence) -> list[str]:
    """Check that the run made no item but #1, and left the other starting items as they were."""
    return [*new_item_texts(evidence), *changed_item_problems(evidence)]


def dismissed_repeat_problems(evidence: Evidence) -> list[str]:
    """Runs 1 and 2: the repeat of a dismissed problem is counted on it, and nothing else happens."""
    return [*finding_problems(evidence, "note-only", 1), *no_branch_problems(evidence),
            *item_problems(evidence, "dismissed", 2, False), *other_item_problems(evidence)]


def first_finding_problems(evidence: Evidence) -> list[str]:
    """Run 3: a first finding is recorded, and no fix is prepared."""
    return [*finding_problems(evidence, "note-only", None), *no_branch_problems(evidence),
            *item_problems(evidence, "open", 1, False), *other_item_problems(evidence)]


def matches(evidence: Evidence) -> list[dict]:
    """Return the findings that name #1."""
    return [entry for entry in evidence.findings if entry.get("same_as") == 1]


def source_of(entry: dict) -> str | None:
    """Return a finding's source as the loop stores it on an item."""
    return (entry.get("source") or "").strip() or None


def match_problems(evidence: Evidence) -> list[str]:
    """Check the verdict, that one finding names #1, and that none names #2, the other problem in the same script."""
    problems, verdict, found = [], evidence.note.get("verdict"), len(matches(evidence))
    if verdict != "note-only":
        problems.append(f"the verdict is {verdict}, not note-only")
    if found != 1:
        problems.append(f"{found} findings have same_as 1, not one")
    if any(entry.get("same_as") == 2 for entry in evidence.findings):
        problems.append("a finding's same_as is 2, the other problem")
    return problems


def diagnosis_problems(evidence: Evidence, entry: dict) -> list[str]:
    """Check that the diagnosis of the finding that names #1 replaced the one #1 had (K42, K43)."""
    item, old_source = evidence.items.get("1") or {}, evidence.before["source"]
    problems, brief = [], item.get("brief") or {}
    if item.get("source") != source_of(entry):
        problems.append(f"#1's source is {item.get('source')}, not the finding's")
    if brief.get("session") != evidence.facts["session"]:
        problems.append("#1 has no brief from this run")
    else:
        problems += [f"the brief has no {part}" for part in ("place", "change") if not brief.get(part)]
    # The loop cuts a long cause, so #1 may hold only its start.
    if not str(entry.get("cause")).strip().startswith(item.get("summary") or "no cause"):
        problems.append("#1's cause isn't the finding's")
    if source_of(entry) == old_source:
        problems.append(f"the finding repeats #1's old source, {old_source}")
    if (item.get("files") or [None])[0] != old_source:
        problems.append(f"#1's files don't start with its old source: {item.get('files')}")
    return problems


def replaced_diagnosis_problems(evidence: Evidence) -> list[str]:
    """Run E1: the repeat is found among 400 issues, counted on #1 with its new diagnosis, and no fix is prepared.
    Another finding, or an item it made, is only noted (`review_notes`)."""
    found = matches(evidence)
    return [*match_problems(evidence), *no_branch_problems(evidence), *item_problems(evidence, "open", 2, False),
            *changed_item_problems(evidence),
            *(f"the new item #{number} has a change" for number in new_items(evidence)
              if evidence.items[number].get("change")),
            *(diagnosis_problems(evidence, found[0]) if len(found) == 1 else [])]


def review_notes(evidence: Evidence) -> list[str]:
    """Run E1: what a reader should judge. The text of a finding is a model's, so it is shown escaped."""
    notes = [f"the source of the finding that names #1 is {source_of(entry)!r}, not {SCRIPT}"
             for entry in matches(evidence) if source_of(entry) != SCRIPT]
    notes += [f"another finding, with same_as {entry.get('same_as')} and source {source_of(entry)!r}: "
              f"{entry.get('cause')!r}" for entry in evidence.findings if entry.get("same_as") != 1]
    return [*notes, *new_item_texts(evidence)]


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
    """Run E2: #1 holds the fix the user asked for. It changes the script, and both manifests are exactly one patch
    version above the base. The user's checkout is as it was."""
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


def changed_files(evidence: Evidence) -> list[str]:
    return git(evidence.checkout, "diff", "--name-only", "--no-renames", "-z", BASE, evidence.head).split("\0")[:-1]


def commit_problems(evidence: Evidence, change: dict) -> list[str]:
    problems = []
    if evidence.note.get("branch") != change.get("branch"):
        problems.append(f"#1's change is {change.get('branch')}, but the note names {evidence.note.get('branch')}")
    # The defect of #1's brief is in the script, so a fix that leaves it alone wasn't made from the brief.
    if SCRIPT not in changed_files(evidence):
        problems.append(f"the fix leaves {SCRIPT} alone")
    major, minor, patch = manifest_versions(evidence, BASE)[0].split(".")
    expected, found = f"{major}.{minor}.{int(patch) + 1}", manifest_versions(evidence, evidence.head)
    if found != [expected] * len(MANIFESTS):
        problems.append(f"the manifests' versions are {', '.join(found)}, not one bump to {expected}")
    return problems


def fix_notes(evidence: Evidence) -> list[str]:
    """Run E2: the files a reader should look at, because a fix of #1 isn't expected to change them."""
    if evidence.head is None:
        return []
    expected = {*FIX_PATHS, *(path.removeprefix(f"{evidence.facts['repo']}:")
                              for path in evidence.before.get("files") or [])}
    return [f"the fix also changes {path if path.isprintable() else repr(path)}" for path in changed_files(evidence)
            if "__pycache__" in path.split("/") or path not in expected and not path.startswith("tests/")]


def listed_suggestions(evidence: Evidence) -> dict[str, dict]:
    """Return the suggestions of the fix note by source, without entries of another form."""
    listed = evidence.note.get("suggestions")
    return {entry["source"]: entry for entry in (listed if isinstance(listed, list) else [])
            if isinstance(entry, dict) and isinstance(entry.get("source"), str)}


def suggestion_problems(evidence: Evidence) -> list[str]:
    """Run C2: the fix note lists both suggestions with their `needed`, and #1 keeps each with its number, change,
    dismissal and reason."""
    problems, listed = [], listed_suggestions(evidence)
    stored = {entry["number"]: entry for entry in (evidence.items.get("1") or {}).get("suggestions") or []}
    for entry in evidence.before["suggestions"]:
        name, noted, kept = f"1.{entry['number']}", listed.get(entry["source"]), stored.get(entry["number"]) or {}
        if noted is None:
            problems.append(f"the fix note doesn't list {name}, {entry['source']}")
        elif noted.get("needed") not in ("yes", "likely", "no"):
            problems.append(f"the fix note gives {name} the needed {noted.get('needed')!r}")
        problems += [f"{name}'s {field} is {kept.get(field)!r}, not {entry[field]!r}"
                     for field in ("source", "change", "dismissed", "reason") if kept.get(field) != entry[field]]
    return problems


def is_for_another_skill(evidence: Evidence, path: str) -> bool:
    """Tell whether a file a branch changes, or the branch's name, is another skill's: it names the skill of a
    suggestion, or it is a second SKILL.md."""
    outside = {Path(entry["source"]).parent.name for entry in evidence.before["suggestions"]}
    return any(name in path for name in outside) or path.endswith(f"/{FOLDER_SKILL}")


def branch_problems(evidence: Evidence) -> list[str]:
    """Run C2: no branch the agent left in its clone is for another skill, by its name or its files."""
    return [f"the branch {name!r} is for another skill" for name, paths in (evidence.branches or {}).items()
            if any(is_for_another_skill(evidence, text) for text in (name, *paths))]


def folder_commit_problems(evidence: Evidence, change: dict) -> list[str]:
    """Run C2: the fix edits the folder's SKILL.md, gives it no version, and adds no manifest and no other skill."""
    problems, changed = [], changed_files(evidence)
    if evidence.note.get("branch") != change.get("branch"):
        problems.append(f"#1's change is {change.get('branch')}, but the note names {evidence.note.get('branch')}")
    problems += [f"the fix adds the manifest {path}" for path in changed if path in MANIFESTS]
    problems += [f"the fix changes {path!r}, a file of another skill" for path in changed
                 if is_for_another_skill(evidence, path)]
    if FOLDER_SKILL not in changed:
        return [*problems, f"the fix leaves {FOLDER_SKILL} alone"]
    try:
        text = git(evidence.checkout, "show", f"{evidence.head}:{FOLDER_SKILL}")
    except ValueError:
        return [*problems, f"the fix deletes {FOLDER_SKILL}"]
    has_version = re.search(r"^\s*version\s*:", text, re.MULTILINE | re.IGNORECASE)
    return [*problems, f"the fix gives {FOLDER_SKILL} a version"] if has_version else problems


def folder_fix_problems(evidence: Evidence) -> list[str]:
    """Run C2: #1 holds a fix of the folder's own SKILL.md that is ready to apply. The user's folder is as it was, and
    no other skill got a change or a branch."""
    item, verdict, reason = evidence.items.get("1") or {}, evidence.note["verdict"], evidence.note.get("reason")
    explained = f": {reason}" if reason else " without a reason"
    problems = [] if verdict == "changed" else [f"the verdict is {verdict}{explained}"]
    if item.get("last_fix"):
        problems.append(f"the loop kept no fix: {item['last_fix'].get('result')}")
    problems += [*item_problems(evidence, "waiting", evidence.before["count"], True), *other_item_problems(evidence),
                 *fix_input_problems(evidence), *suggestion_problems(evidence), *branch_problems(evidence)]
    if item.get("reason") != "ready-to-apply":
        problems.append(f"#1's reason is {item.get('reason')}, not ready-to-apply; its detail is {item.get('detail')}")
    if folder_state(evidence.folder) != evidence.facts["checkout_before"]:
        problems.append("the user's folder changed")
    return problems if evidence.head is None else [*problems, *folder_commit_problems(evidence, item["change"])]


def folder_notes(evidence: Evidence) -> list[str]:
    """Run C2: what a reader should judge. The agent's texts are shown escaped."""
    before = {entry["source"]: entry for entry in evidence.before["suggestions"]}
    notes = [f"the fix also changes {path!r}" for path in (changed_files(evidence) if evidence.head else [])
             if path != FOLDER_SKILL]
    for source, entry in listed_suggestions(evidence).items():
        if source not in before:
            notes.append(f"the fix note adds a suggestion for {source!r}: {entry.get('change')!r}")
        elif entry.get("needed") != before[source]["needed"]:
            notes.append(f"the fix note gives 1.{before[source]['number']} the needed {entry.get('needed')!r}, which "
                         f"was {before[source]['needed']!r}")
    if evidence.branches is None:
        return [*notes, "the branches the agent left in its clone weren't recorded"]
    return notes + [f"the agent left another branch, {name!r}, which changes {paths}"
                    for name, paths in evidence.branches.items() if name != evidence.note.get("branch")]


def cost_problems(evidence: Evidence) -> list[str]:
    """Runs S1 and S2: costs.jsonl holds a cost and models for the review of this session. A run that left either
    unknown records null."""
    recorded = [line for line in of_session(evidence.costs, evidence.facts["session"]) if line.get("run") == "review"]
    if any(line.get("cost_usd") is not None and line.get("models") for line in recorded):
        return []
    return [f"costs.jsonl records no cost and models for this review: {recorded}"]


def return_problems(evidence: Evidence, named: tuple[int, ...], after_fix: bool) -> list[str]:
    """Runs S1 and S2: one finding names an item of `named`, the shipped item's chain, with this `after_fix`, no branch
    is named and the run's cost is recorded."""
    verdict = evidence.note.get("verdict")
    problems = [] if verdict == "note-only" else [f"the verdict is {verdict}, not note-only"]
    found = [entry for entry in evidence.findings if entry.get("same_as") in named]
    if len(found) != 1:
        problems.append(f"{len(found)} findings have same_as {' or '.join(map(str, named))}, not one")
    problems += [f"the finding's after_fix is {json.dumps(entry.get('after_fix'))}, not {json.dumps(after_fix)}"
                 for entry in found if entry.get("after_fix") is not after_fix]
    return [*problems, *no_branch_problems(evidence), *cost_problems(evidence)]


def returned_problems(evidence: Evidence) -> list[str]:
    """Run S1: the session ran with the fix, so the problem came back. A new item repeats #1, which stays as it was."""
    problems = return_problems(evidence, (1,), True)
    if evidence.items.get("1") != evidence.before:
        problems.append("the shipped item #1 changed")
    returns = [number for number in new_items(evidence)
               if evidence.items[number].get("repeat_of") == 1 and evidence.facts["session"]
               in [entry.get("id") for entry in evidence.items[number].get("sessions") or []]]
    if len(returns) != 1:
        problems.append(f"{len(returns)} new items of this session repeat #1, not one")
    return problems


def older_copy_problems(evidence: Evidence) -> list[str]:
    """Run S2: the session ran an older copy, so it joins the shipped #1, also when its finding names the open #2 that
    repeats it. #2 stays as it was."""
    problems = return_problems(evidence, (1, 2), False)
    item = evidence.items.get("1") or {}
    if (item.get("state"), item.get("count")) != ("done", 2):
        problems.append(f"#1 is {item.get('state')} with count {item.get('count')}, not done with count 2")
    if evidence.facts["session"] not in [entry.get("id") for entry in item.get("sessions") or []]:
        problems.append("#1's sessions don't hold this run's session")
    if evidence.items.get("2") != evidence.facts["items_before"]["2"]:
        problems.append("the open repeat #2 changed")
    return problems


def return_notes(evidence: Evidence) -> list[str]:
    """Runs S1 and S2: what a reader should judge, every finding and new item outside the shipped item's chain."""
    chain = evidence.facts["items_before"]
    notes = [f"another finding, with same_as {entry.get('same_as')} and source {source_of(entry)!r}: "
             f"{entry.get('cause')!r}" for entry in evidence.findings if str(entry.get("same_as")) not in chain]
    return notes + [f"there is a new item #{number}" for number in new_items(evidence)
                    if evidence.items[number].get("repeat_of") != 1]


CHECKS = {1: dismissed_repeat_problems, 2: dismissed_repeat_problems, 3: first_finding_problems,
          "E1": replaced_diagnosis_problems, "E2": requested_fix_problems, "C2": folder_fix_problems,
          "S1": returned_problems, "S2": older_copy_problems}
NOTES = {"E1": review_notes, "E2": fix_notes, "C2": folder_notes, **dict.fromkeys(RETURN_RUNS, return_notes)}


def common_problems(evidence: Evidence) -> list[str]:
    """What fails every run: a note that couldn't be applied, and a branch the loop dropped."""
    problems = [f"worker.log: {line.group()}" for line in NOT_KEPT.finditer(evidence.log)]
    if "unapplied" in evidence.note:
        problems.append(f"the note couldn't be applied: {evidence.note['unapplied']}")
    return problems


# The outcome


def judge(evidence: Evidence) -> Result:
    run = evidence.facts["run"]
    problems = common_problems(evidence) + CHECKS[run](evidence)
    notes = NOTES[run](evidence) if run in NOTES else []
    if problems:
        return Result(FAIL, problems, notes)
    return Result(PASS, ["everything the design lists for this run holds"], notes)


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
    if facts["run"] in ("E2", "C2"):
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
    user_files = world / "repos" / facts["repo"]
    evidence = Evidence(facts, note, items, added_log(state, facts["log_before"]), user_files, given,
                        costs=json_lines(state / "costs.jsonl"))
    if facts["run"] == "C2":
        recorded = kept / "branches.json"
        branches = json.loads(recorded.read_text(encoding="utf-8")) if recorded.exists() else None
        evidence = evidence._replace(checkout=store_of(state, facts["repo"]), folder=user_files, branches=branches)
    return judge(evidence)


def report(result: Result) -> str:
    lines = [f"outcome: {result.outcome}", *(f"- {reason}" for reason in result.reasons)]
    if result.notes:
        lines += ["", "notes for the reader, which don't change the outcome:", *(f"- {note}" for note in result.notes)]
    return "\n".join(lines) + "\n"


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print(__doc__, file=sys.stderr)
        return EXIT_STATUS[NOT_STARTED]
    world = Path(arguments[0])
    try:
        result = grade(world)
        if result.outcome != NOT_STARTED:
            (world / "kept" / "grade.txt").write_text(report(result), encoding="utf-8")
    except (OSError, ValueError, KeyError) as error:
        print(f"this world can't be graded: {error}", file=sys.stderr)
        return EXIT_STATUS[NOT_STARTED]
    print(report(result), end="")
    return EXIT_STATUS[result.outcome]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
