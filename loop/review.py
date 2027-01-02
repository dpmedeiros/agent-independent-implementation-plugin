"""Apply a run's note: a review's note turns its findings into items, and a fix run's note changes its item and may move
its branch into a quarantine ref.

A review only diagnoses (K37): `apply_note` records its findings, counts repeats, places a finding that names an item
by the item's chain of fixes (`loop/repeats.py`) and keeps each finding's diagnosis (its cause, source, files and
brief, K42 and K43), and keeps no branch. A fix run (K39) has an item: `apply_fix` keeps the
branch its note names for that item, or records why it didn't (K40).

The worker stages the run's branches under refs/improvement-loop/incoming/<run id>/<repo key>/, so that a commit a
review made stays in the user's repo for the log to name. A fix run's branch is checked outside the state lock, and
`apply_fix` does everything else in one hold of the state lock: its item and its quarantine ref change together, so a
listing never sees a ref without its item. Every value in a note comes from an agent and is checked for type, length
and shape here before it is used, and none of its text reaches a log.

Everything that can fail on a hostile value is computed before the ref transaction. A note that can't be applied keeps
no branch; the worker logs each branch that wasn't kept.
"""

from datetime import datetime, timezone
from pathlib import Path
import re
from typing import NamedTuple

from loop import (
    checks, common, config as loop_config, privacy, reconcile, refs, repeats, state as loop_state, suggestions,
)
from loop.config import Repo
from loop.suggestions import Listed

MAX_FINDINGS = 5
# K19: the most items a session may make as the first to show a problem.
MAX_NEW_ITEMS = 5
CAUSE_CHARACTERS = 500
SOURCE_CHARACTERS = 300
TESTS_CHARACTERS = 500
REASON_CHARACTERS = 300
BRANCH_SHAPE = re.compile(r"[A-Za-z0-9._/-]{1,200}")
NOTE_VERDICTS_WITH_ITEMS = ("note-only", "changed")
FIX_VERDICTS = ("note-only", "changed")
# What an agent's note may hold besides `session`, `verdict` and `findings`, and what one of its findings may hold.
NOTE_TEXT_FIELDS = ("cause", "source", "target", "branch", "tests")
FINDING_TEXT_FIELDS = ("target", "source", "cause", "branch")
STORED_TEXT_CHARACTERS = 4096
NO_CAUSE = "(the review gave no cause)"
# K42: the parts of a brief that are text, with the most characters of each, and the most transcript lines.
BRIEF_LIMITS = {"place": 200, "evidence": 1000, "change": 1000, "ruled_out": 500, "verify": 500}
BRIEF_LINES = 20
# K43: the files a finding may name, the files an item keeps, and the most characters of one.
FINDING_FILES, ITEM_FILES, FILE_CHARACTERS = 10, 20, 200
# K34: the parts of a suggestion an agent gives.
SUGGESTION_FIELDS = ("source", "change", "needed")
# What a note keeps of a list or a number a finding gives, so a finding can't make the stored note large (R1-44).
RAW_ENTRIES, RAW_NUMBER = 100, 10 ** 9
# What `last_fix` says when a fix run's note didn't give the item a fix (K40).
NOT_KEPT_CHANGED = "not kept: the item changed during the run"
NOT_KEPT_REFUSED = "not kept: the branch was refused"
FAILED_FIX = "failed"
NO_REASON = "the run gave no reason"


class SessionInfo(NamedTuple):
    """The session a note is applied for: its id, project, the date its review ran, and when the work this review read
    began (W4), as seconds since the epoch, or None when it has no work line after the last review's."""

    id: str
    project: str
    date: str
    began: float | None = None

    def entry(self) -> dict:
        return {"id": self.id, "project": self.project, "date": self.date}


class Finding(NamedTuple):
    """One finding of a note, with the text the agent gave. `files` and `brief` are as the note stored them, unchecked.
    `after_fix` is True or False when the agent said so, and None for any other value (W3)."""

    same_as: int | None
    target: str | None
    source: str | None
    cause: str
    branch: str | None
    files: list = []
    brief: dict | None = None
    suggestions: list = []
    after_fix: bool | None = None


class Diagnosis(NamedTuple):
    """What a finding adds to an item besides its cause and source (K42, K43, K34), after the checks: its brief, which
    is None when it has none that is valid, its files and its suggestions."""

    brief: dict | None
    files: list[str]
    suggestions: Listed = Listed([], [])


class Resolved(NamedTuple):
    """What the rules of 6.5 and W4 decided about one finding: its repo, its place (the item it joins, or what a new
    item repeats) and its checked diagnosis."""

    finding: Finding
    repo: Repo | None
    place: repeats.Place
    diagnosis: Diagnosis


class Inspected(NamedTuple):
    """What is read from a candidate's commit before the lock: the commit, its check (None when it couldn't run) and
    its date (None when it has no UTC one)."""

    sha: str
    check: dict | None
    date: str | None


# Reading the note


def stored_text(value: object) -> str | None:
    return value[:STORED_TEXT_CHARACTERS] if isinstance(value, str) else None


def stored_files(value: object) -> list | None:
    """Keep the first entries of a finding's `files`, each a text or None, for `checked_files` to judge."""
    return [stored_text(entry) for entry in value[:RAW_ENTRIES]] if isinstance(value, list) else None


def stored_suggestions(value: object) -> list | None:
    """Keep the first entries of a list of suggestions, each an object whose `source`, `change` and `needed` are a text
    (a part of another type is left out), or None for an entry that isn't an object, for `checked_suggestions` to
    judge."""
    if not isinstance(value, list):
        return None
    texts = [{name: stored_text(entry.get(name)) for name in SUGGESTION_FIELDS} if isinstance(entry, dict) else None
             for entry in value[:RAW_ENTRIES]]
    return [{name: text for name, text in entry.items() if text is not None} if entry else None for entry in texts]


def stored_brief(value: object) -> dict | None:
    """Keep a finding's `brief` as an object whose parts are a text, or None for a part of another type, and whose
    `lines` are the first whole numbers of a list. `checked_brief` judges it."""
    if not isinstance(value, dict):
        return None
    kept = {name: stored_text(value.get(name)) for name in BRIEF_LIMITS}
    lines = value.get("lines")
    kept["lines"] = [number for number in lines[:RAW_ENTRIES] if loop_state.is_integer(number)
                     and 0 < number < RAW_NUMBER] if isinstance(lines, list) else None
    return kept


def stored_finding(entry: dict) -> dict:
    """Keep a finding's own fields, each of a type and length the item rules can use (R1-44)."""
    kept = {name: stored_text(entry.get(name)) for name in FINDING_TEXT_FIELDS}
    same_as, after_fix = entry.get("same_as"), entry.get("after_fix")
    kept["same_as"] = same_as if loop_state.is_integer(same_as) else None
    kept["after_fix"] = after_fix if isinstance(after_fix, bool) else None
    kept["files"], kept["brief"] = stored_files(entry.get("files")), stored_brief(entry.get("brief"))
    kept["suggestions"] = stored_suggestions(entry.get("suggestions"))
    return {name: value for name, value in kept.items() if value is not None}


def stored_fields(note: dict) -> dict:
    """Return the fields of an agent's note that the worker stores, and nothing else, so what an agent put in a note
    that no rule reads never reaches notes.jsonl (R1-44). Fields the worker adds are not the agent's to set."""
    kept = {"session": note.get("session"), "verdict": note.get("verdict")}
    kept.update({name: stored_text(note.get(name)) for name in NOTE_TEXT_FIELDS})
    listed = note.get("findings")
    if isinstance(listed, list):
        kept["findings"] = [stored_finding(entry) for entry in listed[:MAX_FINDINGS] if isinstance(entry, dict)]
    return {name: value for name, value in kept.items() if value is not None}


def text_field(value: object, limit: int) -> str | None:
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else None


def shown_field(value: object, limit: int, multiline: bool = True) -> str | None:
    """`text_field` of a text as `show` prints it, so what is stored is what the user agrees to (K38)."""
    return text_field(loop_state.shown_text(value, multiline), limit)


def finding_from(entry: dict) -> Finding:
    same_as, files, brief = entry.get("same_as"), entry.get("files"), entry.get("brief")
    listed, after_fix = entry.get("suggestions"), entry.get("after_fix")
    return Finding(
        same_as if loop_state.is_integer(same_as) else None, text_field(entry.get("target"), 4096),
        shown_field(entry.get("source"), SOURCE_CHARACTERS, multiline=False),
        shown_field(entry.get("cause"), CAUSE_CHARACTERS) or NO_CAUSE,
        text_field(entry.get("branch"), 200),
        files if isinstance(files, list) else [], brief if isinstance(brief, dict) else None,
        listed if isinstance(listed, list) else [], after_fix if isinstance(after_fix, bool) else None,
    )


def findings_of(note: dict) -> list[Finding]:
    """Return at most five findings: the note's `findings`, or, for a note without them, one built from its own
    `cause`, `source`, `target` and `branch`, as 0.2.81 wrote them. Only `note-only` and `changed` notes have any."""
    if note.get("verdict") not in NOTE_VERDICTS_WITH_ITEMS:
        return []
    listed = note.get("findings")
    if not isinstance(listed, list):
        return [finding_from(note)]
    return [finding_from(entry) for entry in listed[:MAX_FINDINGS] if isinstance(entry, dict)]


def tests_of(note: dict) -> dict | None:
    result = text_field(note.get("tests"), TESTS_CHARACTERS)
    return {"ran": None, "result": result} if result else None


def eval_names(value: object) -> list[str] | None:
    """Return a fix note's `evals`, or None when it isn't a list of texts, which differs from an empty list."""
    if not isinstance(value, list) or not all(isinstance(name, str) for name in value):
        return None
    return [name[:FILE_CHARACTERS] for name in value[:RAW_ENTRIES]]


def fix_note_from(note: object, number: int) -> dict | None:
    """Return a fix run's note as the loop uses it, or None when it is no valid note for item `number` (K39): an
    object whose `item` is that number, as a whole number and no other type, and whose `verdict` is `note-only` or
    `changed`. `reason` is one plain line cut to 300 characters, or None; `branch`, `tests` and `no_failing_test` are
    text or None; `evals` is as `eval_names` returns it.
    `findings` only says whether the note held any, since a fix note makes and joins no other item. `suggestions` is
    the note's list as `stored_suggestions` keeps it, for `checked_suggestions`."""
    if not isinstance(note, dict) or not loop_state.is_integer(note.get("item")) or note["item"] != number:
        return None
    if not isinstance(note.get("verdict"), str) or note["verdict"] not in FIX_VERDICTS:
        return None
    reason = note.get("reason")
    cleaned = loop_state.sanitize(reason).strip()[:REASON_CHARACTERS].strip() if isinstance(reason, str) else ""
    return {"verdict": note["verdict"], "branch": text_field(note.get("branch"), 200), "reason": cleaned or None,
            "tests": text_field(note.get("tests"), TESTS_CHARACTERS), "findings": "findings" in note,
            "evals": eval_names(note.get("evals")),
            "no_failing_test": text_field(note.get("no_failing_test"), TESTS_CHARACTERS),
            "suggestions": stored_suggestions(note.get("suggestions")) or []}


# The diagnosis of a finding


def checked_brief(state: Path, brief: dict | None, repo: Repo | None, session: str, base: str | None) -> dict | None:
    """Return a finding's brief as an item keeps it (K42), or None. It needs a repo to be judged against. Each text is
    cut to its limit, and the brief is dropped, with a line in the log that holds none of its text, when `evidence`
    is missing or only one of `place` and `change` is given. Each text is kept as `show` prints it, and "missing" is
    judged on that. `session`, `base` and `at` are the loop's."""
    if brief is None or repo is None:
        return None
    parts = {name: shown_field(brief.get(name), limit) for name, limit in BRIEF_LIMITS.items()}
    lines = brief.get("lines")
    numbers = [number for number in lines if loop_state.is_integer(number) and number > 0] if isinstance(
        lines, list) else []
    if parts["evidence"] is None or (parts["place"] is None) != (parts["change"] is None):
        common.log_line(state, "a finding's brief was dropped: it has no evidence, or only one of place and change")
        return None
    return {**parts, "lines": numbers[:BRIEF_LINES], "session": session, "base": base, "at": loop_state.now_text()}


def file_parts(entry: str, names: set[str]) -> list[str] | None:
    """Return the parts of a file's path in one of the forms of K43, or None when the entry has none of them."""
    if entry.startswith("plugin:"):
        return entry.removeprefix("plugin:").split("/") if "/" in entry else None
    if entry.startswith(("~/", "/")):
        return entry.removeprefix("~").removeprefix("/").split("/")
    name, colon, path = entry.partition(":")
    return path.split("/") if colon and name in names else None


def is_valid_file(entry: object, names: set[str], terms: list[str]) -> bool:
    """Tell whether a finding's file is written in one of K43's forms and holds nothing that could name more than a
    path: no empty, `.` or `..` part, no part named `.git` in any letter case, no control character, nothing the privacy
    scan flags."""
    if not isinstance(entry, str) or not 0 < len(entry) <= FILE_CHARACTERS:
        return False
    controls = any(ord(character) < 0x20 or character == "\x7f" for character in entry)
    if controls or loop_state.UNSAFE_CHARACTERS.search(entry):
        return False
    parts = file_parts(entry, names)
    if not parts or any(part in ("", ".", "..") or part.lower() == ".git" for part in parts):
        return False
    return not privacy.scan(entry, terms)


def repo_names(repo: Repo | None) -> set[str]:
    """The names a file of a repo may be written with: its key, and its directory's name."""
    return repo.names if repo else set()


def own_source(source: str | None, repo: Repo | None) -> set[str | None]:
    """Return what repeats an item's or a finding's `source`: the text itself, and it written as a file of the repo."""
    return {source, *(f"{name}:{source}" for name in repo_names(repo))} if source else {source}


def checked_files(state: Path, finding: Finding, repos: list[Repo], repo: Repo | None) -> list[str]:
    """Return the files a finding keeps (K43): the first ten valid ones, each once, and none that repeats its `source`.
    The log counts the entries dropped, never naming one."""
    names = set().union(*(repo_names(each) for each in repos))
    repeats, terms, kept = own_source(finding.source, repo), common.private_terms(), []
    for entry in finding.files:
        if len(kept) < FINDING_FILES and entry not in kept and entry not in repeats and is_valid_file(
                entry, names, terms):
            kept.append(entry)
    dropped = len(finding.files) - len(kept)
    if dropped:
        common.log_line(state, f"{dropped} {'file' if dropped == 1 else 'files'} named by a finding "
                               f"{'was' if dropped == 1 else 'were'} dropped")
    return kept


def checked_suggestion(entry: object, names: set[str], terms: list[str], repos: list[Repo],
                       setup: bool = False) -> dict | None:
    """Return one suggestion as an item keeps it (K34), or None. Its `source` is written as a file in K43's forms and
    outside every configured repo, since a file in one belongs to that repo's own finding. A review's finding (`setup`)
    also keeps a source in a repo's project setup (J3), which `suggestions.setup_holder_of` tells. Its `change` is cut
    to 1,000 characters as `show` prints it, and a `needed` other than `yes` and `no` reads as `likely`, so a bad value
    only adds a warning. An entry with no `change` has it as None: the item it joins keeps its entry's text for that
    source, or drops the entry (`suggestions.settle`), which only the item can tell."""
    if not isinstance(entry, dict):
        return None
    source, change = entry.get("source"), shown_field(entry.get("change"), suggestions.CHANGE_CHARACTERS)
    if not is_valid_file(source, names, terms):
        return None
    if suggestions.holder_of(source, repos) and not (setup and suggestions.setup_holder_of(source, repos)):
        return None
    needed = entry.get("needed")
    return {"source": source, "change": change, "needed": needed if needed in ("yes", "no") else "likely"}


def checked_suggestions(state: Path, listed: list, repos: list[Repo], setup: bool = False) -> suggestions.Listed:
    """Return the suggestions a finding or a fix note keeps (K34): the valid ones, a source once, cut to five. The log
    counts the ones it dropped, without the text. The item that takes the list cuts it again (`suggestions.settle`).
    Only a review's finding passes `setup`: a fix note's entry for project setup is dropped (J3)."""
    names = set().union(*(each.names for each in repos))
    terms, entries = common.private_terms(), []
    for entry in listed:
        checked = checked_suggestion(entry, names, terms, repos, setup)
        if checked is not None and checked["source"] not in (each["source"] for each in entries):
            entries.append(checked)
    kept = suggestions.cut(entries)
    log_dropped(state, len(listed) - len(kept.kept))
    return kept


def log_dropped(state: Path, dropped: int) -> None:
    """Count in the log the suggestions that were dropped, without their text: every drop is counted (K34)."""
    if dropped:
        common.log_line(state, f"{dropped} {'suggestion' if dropped == 1 else 'suggestions'} named by a finding "
                               f"{'was' if dropped == 1 else 'were'} dropped")


def diagnosis_of(state: Path, finding: Finding, repos: list[Repo], session: str, bases: dict[str, str]) -> Diagnosis:
    """Check what a finding gives besides its cause and source, outside the state lock, since the privacy scan is part
    of it. `bases` holds the commit each repo's clone had when the run began."""
    repo = repo_for(finding.target, repos)
    brief = checked_brief(state, finding.brief, repo, session, bases.get(repo.key) if repo else None)
    return Diagnosis(brief, checked_files(state, finding, repos, repo), checked_suggestions(state, finding.suggestions,
                                                                                            repos, setup=True))


def merged_files(known: object, named: list[str], source: str | None, repo: Repo | None) -> list[str]:
    """Return an item's files after a repeat (K43): the ones the repeat names first, then the others, each once, at
    most 20, without the item's own source."""
    own = own_source(source, repo)
    both = dict.fromkeys(entry for entry in (*named, *(known if isinstance(known, list) else []))
                         if isinstance(entry, str) and entry not in own)
    return list(both)[:ITEM_FILES]


# The session


def utc_date(text: object) -> str:
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc).date().isoformat()
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).date().isoformat()


# Staging


def plain_branch(branch: str | None, repo: Repo) -> bool:
    """Tell whether a branch could be imported for a repo: plain ASCII, and named for the repo (R1-45)."""
    return bool(branch) and BRANCH_SHAPE.fullmatch(branch) is not None and branch.startswith(
        f"{common.LOOP_BRANCH_PREFIX}{repo.key}-")


def named_branches(findings: list[Finding], repos: list[Repo]) -> dict[str, list[str]]:
    """Return {repo key: the branches the findings name for that repo}, each importable and listed once."""
    wanted: dict[str, list[str]] = {}
    for finding in findings:
        repo = repo_for(finding.target, repos)
        if repo is not None and plain_branch(finding.branch, repo) and finding.branch not in wanted.get(repo.key, []):
            wanted.setdefault(repo.key, []).append(finding.branch)
    return wanted


def stage_branches(state: Path, pairs: list[tuple[Repo, Path]], run_id: str, findings: list[Finding],
                   staged: dict[str, dict[str, str]]) -> None:
    """Fetch the branches the findings name from each clone into the run's staging refs, and nothing else. The agent
    controls every other branch, and its name, so none is fetched (R1-45). Each branch is recorded in `staged`,
    {repo key: {suffix: sha}}, the moment it is staged, so the caller knows what was staged however this ends.

    A clone that can't be read in time fails its repo's import (R1-60): the other repos are still imported, and then
    ImportTimedOut is raised, so the worker handles the note as one it couldn't apply.
    """
    wanted = named_branches(findings, [repo for repo, _clone in pairs])
    timed_out = []
    for repo, clone in pairs:
        try:
            import_branches(state, repo, clone, run_id, wanted.get(repo.key, []), staged.setdefault(repo.key, {}))
        except refs.ImportTimedOut as error:
            common.log_line(state, f"could not import into {repo.path}: {error}")
            timed_out.append(repo.key)
    if timed_out:
        raise refs.ImportTimedOut(f"the clones of {', '.join(timed_out)} could not be read in time")


def import_branches(state: Path, repo: Repo, clone: Path, run_id: str, branches: list[str],
                    staged: dict[str, str]) -> None:
    for branch in branches:
        suffix = branch.removeprefix(common.LOOP_BRANCH_PREFIX)
        problem = refs.stage(repo.path, clone, run_id, repo.key, suffix, staged)
        if problem:
            common.log_line(state, f"could not import {branch} into {repo.path}: {problem}")


def delete_staging(repos: list[Repo], run_id: str) -> None:
    for repo in repos:
        refs.delete_staging(repo.path, run_id)


# Applying a review's note


def repo_for(target: str | None, repos: list[Repo]) -> Repo | None:
    """Map a `target` path to the configured repo whose checkout it names."""
    if target is None:
        return None
    try:
        resolved = Path(target).resolve()
        return next((repo for repo in repos if repo.path.resolve() == resolved), None)
    except (OSError, RuntimeError, ValueError):
        return None


def finding_repo(document: dict, finding: Finding, chain: list[dict], repos: list[Repo]) -> Repo | None:
    """Return the repo a finding belongs to: the one its `target` names. A finding with no `target` takes the repo of
    the item it names, or, when that item is deleted, of its chain's items, when that repo is configured (C6)."""
    if finding.target is not None:
        return repo_for(finding.target, repos)
    named = loop_state.item_numbered(document, finding.same_as) if finding.same_as is not None else None
    keys = {named.get("repo")} if named is not None else {item.get("repo") for item in chain}
    return next((repo for repo in repos if keys == {repo.key}), None)


def resolve(document: dict, finding: Finding, diagnosis: Diagnosis, repos: list[Repo], began: float | None) -> Resolved:
    """Decide a finding's repo and place, by rule 4 of 6.5 and W4: only the items of the chain `same_as` names that are
    in the finding's repo count. A finding that names none makes an item that repeats nothing. The caller holds the
    state lock, and has applied the findings before this one, so each item is read as it is then."""
    chain = repeats.chain_of(document, finding.same_as) if finding.same_as is not None else []
    repo = finding_repo(document, finding, chain, repos)
    members = [item for item in chain if repo is not None and item.get("repo") == repo.key]
    place = repeats.place_of(members, began, finding.after_fix) if members else repeats.Place(link=repeats.Link())
    return Resolved(finding, repo, place, diagnosis)


def log_findings(state: Path, count: int, session: SessionInfo, why: str) -> None:
    if count:
        common.log_line(state, f"{count} {'finding' if count == 1 else 'findings'} of session {session.id[:8]} made no "
                               f"item: {why}")


def apply_findings(loaded: loop_state.Loaded, findings: list[Finding], diagnoses: list[Diagnosis], repos: list[Repo],
                   session: SessionInfo) -> list[int]:
    """Place and apply each finding, one at a time, so a new item counts for the findings after it (W4). Return the ids
    of the items it created or joined, in order, each once. A finding that joins no item makes one only while fewer
    than five items have this session as their first (K19); the log counts the others, and a repeat still joins its
    item."""
    touched, left_out, without_repo, unplaced = [], 0, 0, 0
    firsts = (loop_state.first_session(item).get("id") for item in loop_state.all_items(loaded.document))
    own = sum(1 for first in firsts if first == session.id)
    for finding, diagnosis in zip(findings, diagnoses):
        entry = resolve(loaded.document, finding, diagnosis, repos, session.began)
        target = entry.place.join
        if entry.repo is None:
            without_repo += 1  # No configured repo showed the problem: the note keeps it, no item does (K34).
        elif target is not None:
            join_target(target, session)
            if target.get("state") != "done":
                take_diagnosis(target, entry, loaded.state)  # A shipped item keeps its record as it was.
            touched.append(target["id"])
        elif entry.place.link is None:
            unplaced += 1  # No fix of the problem can be placed: the note keeps the finding.
        elif own >= MAX_NEW_ITEMS:
            left_out += 1
        else:
            touched.append(add_item(loaded.document, entry, session, loaded.state)["id"])
            own += 1
    log_findings(loaded.state, without_repo, session, "no configured repo shows the problem")
    log_findings(loaded.state, unplaced, session, "no fix of the problem it names can be placed: each is dated "
                 "after the session began, or the older copy it ran is a deleted item's")
    log_findings(loaded.state, left_out, session, f"the session already has {MAX_NEW_ITEMS} items of its own")
    return list(dict.fromkeys(touched))


def join_target(target: dict, session: SessionInfo) -> None:
    """Count a repeat on the item it names (C2): the session joins when it isn't there yet, and `count` is then the
    number of sessions. The item keeps its state, replies and change, a dismissed one too. Either way the item was seen
    today, which starts its findings window again (K18), without any other change to it."""
    target["last_seen"] = loop_state.today_text()
    if any(isinstance(known, dict) and known.get("id") == session.id for known in target["sessions"]):
        return
    before = loop_state.snapshot(target)
    target["sessions"].append(session.entry())
    target["count"] = len(target["sessions"])
    loop_state.finish(target, before)


def take_diagnosis(target: dict, entry: Resolved, state: Path) -> None:
    """Add a repeat's files to the item, newest first (K43). When the repeat has a valid brief and the item has no
    change, the repeat's cause, source, brief and suggestions replace the item's as a unit, the source too when the
    repeat has none, and the old source joins the files (K42, K34); otherwise the item's diagnosis stays. A session
    already counted still does both."""
    finding, diagnosis, before = entry.finding, entry.diagnosis, loop_state.snapshot(target)
    old_source = target.get("source")
    if diagnosis.brief is not None and not target.get("change"):
        target.update(summary=finding.cause, brief=diagnosis.brief, source=finding.source)
        log_dropped(state, suggestions.replace(target, diagnosis.suggestions))
    first = [old_source] if old_source and old_source != target.get("source") else []
    files = merged_files(target.get("files"), [*first, *diagnosis.files], target.get("source"), entry.repo)
    if files != (target.get("files") or []):
        target["files"] = files
    loop_state.finish(target, before)


def attach(target: dict, branch: str, found: Inspected, note: dict, onto: dict | None = None) -> None:
    """Give an item the branch a fix run made for it, with what its `note` says of tests and evals, and `onto`, the target the run started from (see
    loop.state.target_of)."""
    before = loop_state.snapshot(target)
    target["change"] = loop_state.new_change(branch, found.sha, found.date, tests_of(note), note["evals"],
                                             note["no_failing_test"])
    if onto:
        target["change"]["target"] = onto
    target["pr"] = None  # A pull request recorded before this fix was for an earlier one.
    loop_state.set_state(target, "waiting", "ready-to-ship")
    if found.check is not None:
        loop_state.apply_check(target, found.check)
    loop_state.finish(target, before)


def add_item(document: dict, entry: Resolved, session: SessionInfo, state: Path) -> dict:
    finding = entry.finding
    link = entry.place.link
    returned = {"repeat_of": link.repeat_of, "fixed_at": link.fixed_at, "after_fix": finding.after_fix or None}
    item = loop_state.new_item(
        document, repo=entry.repo.key if entry.repo else None, source=finding.source, summary=finding.cause,
        sessions=[session.entry()], files=entry.diagnosis.files, brief=entry.diagnosis.brief,
        last_seen=loop_state.today_text(), **(returned if link.repeat_of is not None else {}))
    log_dropped(state, suggestions.replace(item, entry.diagnosis.suggestions))
    return item


def apply_note(state_dir: Path, note: dict, session: SessionInfo, bases: dict[str, str]) -> list[int]:
    """Apply a review's note by the rules of the design's 6.5. Return the ids of the items it created or joined. A
    review keeps no branch (K37). `bases` holds the commit each repo's clone had when the run began.

    Outside the state lock each finding's brief and files are checked. Inside one hold of it, state is loaded and
    reconciled, and each finding is placed (W4) and applied in turn. Raises when it can't: the worker has recorded the
    note by then, as `unapplied`.
    """
    findings = findings_of(note)
    settings = loop_config.load(state_dir)
    repos = loop_config.repos(loop_config.with_defaults(settings or {}))
    diagnoses = [diagnosis_of(state_dir, finding, repos, session.id, bases) for finding in findings]
    with loop_state.transaction(state_dir) as loaded:
        reconcile.apply(loaded)
        if not findings:
            return []
        return apply_findings(loaded, findings, diagnoses, loop_config.repos(loaded.settings), session)


# Applying a fix run's note


def candidate_branches(findings: list[Finding], repos: list[Repo], staged: dict[str, dict[str, str]],
                       base: str | None = None) -> dict:
    """Return {(repo key, branch): sha} for the branches that pass every rule that needs no state: named by one
    finding whose target is the repo, `auto-improve/<repo key>-` named, staged by this run, and ahead of `base`, or else
    the default branch."""
    names = [finding.branch for finding in findings if finding.branch]
    unique = {name for name in names if names.count(name) == 1}
    found = {}
    for finding in findings:
        repo = repo_for(finding.target, repos)
        branch = finding.branch
        if repo is None or branch not in unique or not plain_branch(branch, repo):
            continue
        sha = staged.get(repo.key, {}).get(branch.removeprefix(common.LOOP_BRANCH_PREFIX))
        if sha is not None and (refs.commits_over(repo.path, base, sha) if base
                                else refs.commits_ahead(repo.path, sha)):
            found[(repo.key, branch)] = sha
    return found


def inspect_candidates(candidates: dict, repos: list[Repo],
                       base: str | None = None) -> dict[tuple[str, str], Inspected]:
    """Run the listing checks on each candidate's staged commit and read its date, outside the lock."""
    by_key = {repo.key: repo for repo in repos}
    inspected = {}
    for (key, branch), sha in candidates.items():
        repo = by_key[key]
        check = checks.evaluate(repo.path, branch, sha, base)
        inspected[(key, branch)] = Inspected(sha, check._asdict() if check is not None else None,
                                             refs.commit_date(repo.path, sha))
    return inspected


def name_is_held(document: dict, repo: Repo, branch: str) -> bool:
    """Tell whether a dismissed or unsettled item holds the branch name. Such a name isn't imported again (R1-53): ship
    finds an unsettled item by its name, and the fix is recorded without the branch."""
    return any(item["state"] == "dismissed" or loop_state.unsettled(item)
               for item in loop_state.holders_of(document, repo.key, branch))


def accepted_branches(repos: list[Repo], candidates: dict) -> set[tuple[str, str]]:
    """Keep the candidates that have no quarantine ref yet, in a repo whose refs could be listed."""
    present = {}
    named = {key for key, _ in candidates}
    for repo in (each for each in repos if each.key in named):
        listing = refs.listing(repo.path, common.quarantine_prefix(repo.path))
        present[repo.key] = None if listing is None else set(listing)
    return {(key, branch) for (key, branch) in candidates
            if present.get(key) is not None and branch.removeprefix(common.LOOP_BRANCH_PREFIX) not in present[key]}


def run_transactions(state: Path, commands: dict[str, tuple[Repo, list[str]]]) -> set[str]:
    """Run each repo's ref transaction. Return the keys of the repos where it succeeded; a failure is logged."""
    done = set()
    for key, (repo, lines) in commands.items():
        if refs.update_refs(repo.path, lines):
            done.add(key)
        else:
            common.log_line(state, f"git refused the ref changes for {key}; the fix is recorded without a change")
    return done


def fix_finding(repo: Repo, note: dict) -> Finding:
    """Return the one finding a fix run's note stands for: its branch, for the repo of its item."""
    return Finding(None, str(repo.path), None, NO_CAUSE, note["branch"], None)


def fix_note_result(note: dict) -> str:
    """Return what `last_fix` says of a note that made no change (K40)."""
    return f"not prepared: {note['reason'] or NO_REASON}"


def record_fix(item: dict, result: str) -> str:
    """Give the item `last_fix` and return the result."""
    before = loop_state.snapshot(item)
    item["last_fix"] = {"at": loop_state.now_text(), "result": result}
    loop_state.finish(item, before)
    return result


def record_failed_fix(state_dir: Path, number: int, head: str | None, staged: set[str]) -> bool:
    """Record that a fix run for an item failed (K40): the run left no valid note, ran out of time or was killed, or
    its note couldn't be applied, or it was stopped. Return True, and record nothing, when the item already holds the
    run's fix: a change at a commit the run `staged` other than `head`, the commit of the change the item had when the
    run started, or None. That hold writes nothing, since a state that couldn't be written is why the run may have ended
    here."""
    with loop_state.transaction(state_dir) as loaded:
        item = loop_state.item_numbered(loaded.document, number)
        change = item.get("change") if item is not None else None
        if change and change.get("head") != head and change.get("head") in staged:
            loaded.defer_save = True
            return True
        reconcile.apply(loaded)
        item = loop_state.item_numbered(loaded.document, number)
        if item is not None:
            record_fix(item, FAILED_FIX)
        return False


def apply_fix(state_dir: Path, number: int, repo: Repo, note: dict, staged: dict[str, dict[str, str]],
              replaced: dict | None = None, target: dict | None = None) -> str | None:
    """Apply a fix run's note (see `fix_note_from`) to its item `number`, which is in `repo`, and nothing else (K40).
    Return None when the fix is kept, and otherwise the result `last_fix` now holds.

    A `changed` note keeps the branch it names under 6.5's rule 5, as for a review that once did: the item is still
    `open` with no change, the branch was staged by this run, is named for the repo, has commits ahead of the default
    branch, or of the `target` the run started from, which the kept fix stores, has no quarantine ref, and no dismissed
    or unsettled item holds its name. `replaced` is the ready fix an instructed run started from: the item must still be
    `waiting` or `blocked` with that commit, the branch may be that fix's own, and the new fix's ref takes the old one's
    place in the same ref transaction. The ref and the item change in one hold of the state lock, and with them the
    note's suggestions, which join the item's (K34). A note that prepares nothing leaves them all. Raises when it can't:
    the worker records the run as `failed`. """
    changed = note["verdict"] == "changed"
    settings = loop_config.load(state_dir)
    repos = loop_config.repos(loop_config.with_defaults(settings or {}))
    base = target["base"] if target else None
    candidates = candidate_branches([fix_finding(repo, note)], repos, staged, base) if changed else {}
    inspected = inspect_candidates(candidates, repos, base)
    listed = checked_suggestions(state_dir, note["suggestions"], repos) if changed else suggestions.Listed([], [])
    with loop_state.transaction(state_dir) as loaded:
        reconcile.apply(loaded)
        item = loop_state.item_numbered(loaded.document, number)
        if item is None:
            return NOT_KEPT_CHANGED
        if not changed:
            return record_fix(item, fix_note_result(note))
        if replaced is None:
            same = item.get("state") == "open" and not item.get("change")
        else:
            head = (item.get("change") or {}).get("head")
            same = item.get("state") in ("waiting", "blocked") and head == replaced["head"]
        if not same or loop_state.unsettled(item) or item.get("repo") != repo.key:
            return record_fix(item, NOT_KEPT_CHANGED)
        branch = note["branch"]
        own = replaced is not None and branch == replaced["branch"]
        accepted = accepted_branches(loop_config.repos(loaded.settings), candidates)
        if ((repo.key, branch) not in candidates or (repo.key, branch) not in accepted and not own
                or name_is_held(loaded.document, repo, branch)):
            named = branch if BRANCH_SHAPE.fullmatch(branch or "") else "(not a plain branch name)"
            common.log_line(state_dir, f"the branch of the fix for #{number} was refused: {named}")
            return record_fix(item, NOT_KEPT_REFUSED)
        ref, sha = common.quarantine_ref(repo.path, branch), candidates[(repo.key, branch)]
        lines = [f"update {ref} {sha} {replaced['head']}" if own else f"create {ref} {sha}"]
        if replaced is not None and not own:
            lines.append(f"delete {common.quarantine_ref(repo.path, replaced['branch'])} {replaced['head']}")
        commands = {repo.key: (repo, lines)}
        if repo.key not in run_transactions(state_dir, commands):
            return record_fix(item, NOT_KEPT_REFUSED)
        log_dropped(state_dir, suggestions.merge_fix_note(item, listed))
        attach(item, branch, inspected[(repo.key, branch)], note, target)
        return None


def unkept_branches(repos: list[Repo], staged: dict[str, dict[str, str]]) -> list[tuple[str, str, str]]:
    """Return (branch, repo key, commit) for each branch that wasn't kept: the run staged it, as `staged` records, and
    no quarantine ref of its repo holds its commit. A listing git can't give is read as holding nothing: a line that
    turns out needless costs less than a commit nobody is told of."""
    found = []
    for repo in repos:
        held = set((refs.listing(repo.path, common.quarantine_prefix(repo.path)) or {}).values())
        for suffix, sha in sorted(staged.get(repo.key, {}).items()):
            if sha not in held:
                found.append((f"{common.LOOP_BRANCH_PREFIX}{suffix}", repo.key, sha))
    return found
