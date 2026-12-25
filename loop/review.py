"""Apply a review run's note: turn its findings into items, and move the branches it accepted into quarantine refs.

The worker stages the run's branches under refs/improvement-loop/incoming/<run id>/<repo key>/, runs the checks on the
accepted ones outside the state lock, and calls `apply_note`, which does everything else in one hold of the state
lock: items and quarantine refs change together, so a listing never sees a ref without its item. Every value in a
note comes from an agent and is checked for type, length and shape before it is used.

Everything that can fail on a hostile value is computed before the ref transaction. A note that can't be applied keeps
no branch; the worker logs each branch that wasn't kept.
"""

from datetime import datetime, timezone
from pathlib import Path
import re
from typing import NamedTuple

from loop import checks, common, config as loop_config, reconcile, refs, state as loop_state
from loop.config import Repo

MAX_FINDINGS = 5
CAUSE_CHARACTERS = 500
QUESTION_CHARACTERS = 500
SOURCE_CHARACTERS = 300
TESTS_CHARACTERS = 500
BRANCH_SHAPE = re.compile(r"[A-Za-z0-9._/-]{1,200}")
NOTE_VERDICTS_WITH_ITEMS = ("note-only", "changed")
# What an agent's note may hold besides `session`, `verdict` and `findings`, and what one of its findings may hold.
NOTE_TEXT_FIELDS = ("cause", "source", "target", "branch", "tests")
FINDING_TEXT_FIELDS = ("target", "source", "cause", "branch", "question")
STORED_TEXT_CHARACTERS = 4096
NO_CAUSE = "(the review gave no cause)"


class SessionInfo(NamedTuple):
    id: str
    project: str
    date: str

    def entry(self) -> dict:
        return {"id": self.id, "project": self.project, "date": self.date}


class Finding(NamedTuple):
    same_as: int | None
    target: str | None
    source: str | None
    cause: str
    branch: str | None
    question: str | None


class Resolved(NamedTuple):
    """What the rules of 6.5 decided about one finding: its repo, the item it joins and the branch it keeps."""

    finding: Finding
    repo: Repo | None
    target: dict | None
    branch: str | None


class Inspected(NamedTuple):
    """What is read from a candidate's commit before the lock: the commit, its check (None when it couldn't run) and
    its date (None when it has no UTC one)."""

    sha: str
    check: dict | None
    date: str | None


# Reading the note


def stored_text(value: object) -> str | None:
    return value[:STORED_TEXT_CHARACTERS] if isinstance(value, str) else None


def stored_finding(entry: dict) -> dict:
    """Keep a finding's own fields, each of a type and length the item rules can use (R1-44)."""
    kept = {name: stored_text(entry.get(name)) for name in FINDING_TEXT_FIELDS}
    same_as = entry.get("same_as")
    kept["same_as"] = same_as if loop_state.is_integer(same_as) else None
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


def finding_from(entry: dict) -> Finding:
    same_as = entry.get("same_as")
    return Finding(
        same_as if loop_state.is_integer(same_as) else None, text_field(entry.get("target"), 4096),
        text_field(entry.get("source"), SOURCE_CHARACTERS),
        text_field(entry.get("cause"), CAUSE_CHARACTERS) or NO_CAUSE,
        text_field(entry.get("branch"), 200), text_field(entry.get("question"), QUESTION_CHARACTERS),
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
    """Tell whether a finding's branch could be imported for a repo: plain ASCII, and named for the repo (R1-45)."""
    return bool(branch) and BRANCH_SHAPE.fullmatch(branch) is not None and branch.startswith(
        f"{common.LOOP_BRANCH_PREFIX}{repo.key}-")


def named_branches(note: dict, repos: list[Repo]) -> dict[str, list[str]]:
    """Return {repo key: the branches the note's findings name for that repo}, each importable and listed once."""
    wanted: dict[str, list[str]] = {}
    for finding in findings_of(note):
        repo = repo_for(finding.target, repos)
        if repo is not None and plain_branch(finding.branch, repo) and finding.branch not in wanted.get(repo.key, []):
            wanted.setdefault(repo.key, []).append(finding.branch)
    return wanted


def stage_branches(state: Path, pairs: list[tuple[Repo, Path]], run_id: str, note: dict) -> dict[str, dict[str, str]]:
    """Fetch the branches the note names from each clone into the run's staging refs, and nothing else. Return
    {repo key: {suffix: sha}}. The agent controls every other branch, and its name, so none is fetched (R1-45).

    A clone that can't be read in time fails its repo's import (R1-60): the other repos are still imported, and then
    ImportTimedOut is raised, so the worker handles the note as one it couldn't apply.
    """
    wanted = named_branches(note, [repo for repo, _clone in pairs])
    timed_out = []
    for repo, clone in pairs:
        try:
            import_branches(state, repo, clone, run_id, wanted.get(repo.key, []))
        except refs.ImportTimedOut as error:
            common.log_line(state, f"could not import into {repo.path}: {error}")
            timed_out.append(repo.key)
    if timed_out:
        raise refs.ImportTimedOut(f"the clones of {', '.join(timed_out)} could not be read in time")
    return staged_branches([repo for repo, _clone in pairs], run_id)


def import_branches(state: Path, repo: Repo, clone: Path, run_id: str, branches: list[str]) -> None:
    for branch in branches:
        problem = refs.stage(repo.path, clone, run_id, repo.key, branch.removeprefix(common.LOOP_BRANCH_PREFIX))
        if problem:
            common.log_line(state, f"could not import {branch} into {repo.path}: {problem}")


def staged_branches(repos: list[Repo], run_id: str) -> dict[str, dict[str, str]]:
    """Return {repo key: {suffix: sha}} for what the run has staged so far."""
    return {repo.key: refs.staged(repo.path, run_id, repo.key) for repo in repos}


def delete_staging(repos: list[Repo], run_id: str) -> None:
    for repo in repos:
        refs.delete_staging(repo.path, run_id)


# Applying the note


def repo_for(target: str | None, repos: list[Repo]) -> Repo | None:
    """Map a `target` path to the configured repo whose checkout it names."""
    if target is None:
        return None
    try:
        resolved = Path(target).resolve()
        return next((repo for repo in repos if repo.path.resolve() == resolved), None)
    except (OSError, RuntimeError, ValueError):
        return None


def named_once(findings: list[Finding]) -> set[str]:
    """Return the branches exactly one finding names."""
    names = [finding.branch for finding in findings if finding.branch]
    return {name for name in names if names.count(name) == 1}


def candidate_branches(findings: list[Finding], repos: list[Repo], staged: dict[str, dict[str, str]]) -> dict:
    """Return {(repo key, branch): sha} for the branches that pass every rule that needs no state: named by one
    finding whose target is the repo, `auto-improve/<repo key>-` named, staged by this run, and ahead of the base."""
    unique = named_once(findings)
    found = {}
    for finding in findings:
        repo = repo_for(finding.target, repos)
        branch = finding.branch
        if repo is None or branch not in unique or not plain_branch(branch, repo):
            continue
        sha = staged.get(repo.key, {}).get(branch.removeprefix(common.LOOP_BRANCH_PREFIX))
        if sha is not None and refs.commits_ahead(repo.path, sha):
            found[(repo.key, branch)] = sha
    return found


def inspect_candidates(candidates: dict, repos: list[Repo]) -> dict[tuple[str, str], Inspected]:
    """Run the listing checks on each candidate's staged commit and read its date, outside the lock."""
    by_key = {repo.key: repo for repo in repos}
    inspected = {}
    for (key, branch), sha in candidates.items():
        check = checks.evaluate(by_key[key].path, branch, sha)
        inspected[(key, branch)] = Inspected(sha, check._asdict() if check is not None else None,
                                             refs.commit_date(by_key[key].path, sha))
    return inspected


def item_named(document: dict, number: int | None) -> dict | None:
    """Return the item `same_as` names when it exists and isn't `done`."""
    item = loop_state.item_numbered(document, number) if number is not None else None
    return None if item is None or item.get("state") == "done" else item


def repo_and_item(document: dict, finding: Finding, repos: list[Repo]) -> tuple[Repo | None, dict | None]:
    """Return the repo a finding belongs to and the item it joins, by rule 4 of 6.5: the item is in the finding's repo.
    A finding with no `target` takes the repo of the item it names when that repo is configured (C6)."""
    repo = repo_for(finding.target, repos)
    item = item_named(document, finding.same_as)
    if item is not None and finding.target is None:
        repo = next((candidate for candidate in repos if candidate.key == item.get("repo")), None)
    return repo, item if item is not None and repo is not None and item.get("repo") == repo.key else None


def resolve(document: dict, findings: list[Finding], repos: list[Repo], accepted: set[tuple[str, str]],
            session_id: str) -> list[Resolved]:
    """Decide, for each finding, its repo, the item it joins and the branch it keeps: an accepted one that a dismissed
    item doesn't hold, for an item a fix is due for, which no earlier finding of the note gave a branch (C3). The
    caller holds the state lock, so each item is read as it is then."""
    resolved = []
    given = set()
    for finding in findings:
        repo, target = repo_and_item(document, finding, repos)
        branch = None
        if (target is not None and target["id"] not in given and (repo.key, finding.branch) in accepted
                and loop_state.fix_due(target, session_id) and not held_by_dismissed(document, repo, finding.branch)):
            branch = finding.branch
            given.add(target["id"])
        resolved.append(Resolved(finding, repo, target, branch))
    return resolved


def held_by_dismissed(document: dict, repo: Repo, branch: str) -> bool:
    """Tell whether a dismissed item holds the branch name. Such a name isn't imported again, by the rule that a
    published one follows (R1-53): the finding is recorded without the branch."""
    return any(item["state"] == "dismissed" for item in loop_state.holders_of(document, repo.key, branch))


def accepted_branches(repos: list[Repo], candidates: dict, entries: dict) -> set[tuple[str, str]]:
    """Keep the candidates that have no quarantine ref yet, in a repo whose refs could be listed, and whose name has no
    published.json entry: a name that was pushed is used once (R1-48)."""
    present = {}
    published = {}
    for repo in repos:
        listing = refs.listing(repo.path, f"{common.QUARANTINE}/{repo.path.name}/")
        present[repo.key] = None if listing is None else set(listing)
        published[repo.key] = reconcile.published_branches(repo, entries)
    return {(key, branch) for (key, branch) in candidates
            if present.get(key) is not None and branch.removeprefix(common.LOOP_BRANCH_PREFIX) not in present[key]
            and branch not in published[key]}


def ref_commands(resolved: list[Resolved], candidates: dict) -> dict[str, tuple[Repo, list[str]]]:
    """Return, per repo key, the `update-ref --stdin` commands that create each kept branch's quarantine ref. A branch
    is named by one finding only, so no command repeats."""
    commands: dict[str, tuple[Repo, list[str]]] = {}
    for entry in resolved:
        if entry.branch:
            lines = commands.setdefault(entry.repo.key, (entry.repo, []))[1]
            lines.append(f"create {common.quarantine_ref(entry.repo.path, entry.branch)} "
                         f"{candidates[(entry.repo.key, entry.branch)]}")
    return commands


def run_transactions(state: Path, commands: dict[str, tuple[Repo, list[str]]]) -> set[str]:
    """Run each repo's ref transaction. Return the keys of the repos where it succeeded; a failure is logged."""
    done = set()
    for key, (repo, lines) in commands.items():
        if refs.update_refs(repo.path, lines):
            done.add(key)
        else:
            common.log_line(state, f"git refused the ref changes for {key}; its findings are recorded without changes")
    return done


def apply_resolved(loaded: loop_state.Loaded, resolved: list[Resolved], session: SessionInfo,
                   inspected: dict[tuple[str, str], Inspected], tests: dict | None, imported: set[str]) -> list[int]:
    """Apply each finding. Return the ids of the items it created or joined, in order, each once."""
    touched = []
    for entry in resolved:
        if entry.target is None:
            touched.append(add_item(loaded.document, entry, session)["id"])
            continue
        join_target(entry.target, session)
        if entry.branch and entry.repo.key in imported:
            attach(entry.target, entry.branch, inspected[(entry.repo.key, entry.branch)], tests)
        touched.append(entry.target["id"])
    return list(dict.fromkeys(touched))


def join_target(target: dict, session: SessionInfo) -> None:
    """Count a repeat on the item it names (C2): the session joins when it isn't there yet, and `count` is then the
    number of sessions. The item keeps its state, replies and change, a dismissed one too."""
    if any(isinstance(known, dict) and known.get("id") == session.id for known in target["sessions"]):
        return
    before = loop_state.snapshot(target)
    target["sessions"].append(session.entry())
    target["count"] = len(target["sessions"])
    loop_state.finish(target, before)


def attach(target: dict, branch: str, found: Inspected, tests: dict | None) -> None:
    """Give an item a fix is due for the branch a finding named."""
    before = loop_state.snapshot(target)
    target["change"] = loop_state.new_change(branch, found.sha, found.date, tests)
    loop_state.set_state(target, "waiting", "ready-to-ship")
    if found.check is not None:
        loop_state.apply_check(target, found.check, False)
    loop_state.finish(target, before)


def add_item(document: dict, entry: Resolved, session: SessionInfo) -> dict:
    finding = entry.finding
    question = None
    if finding.question:
        question = {"text": finding.question, "choices": None, "origin": "review", "answered": False}
    return loop_state.new_item(
        document, repo=entry.repo.key if entry.repo else None, source=finding.source, summary=finding.cause,
        sessions=[session.entry()], question=question)


def apply_note(state_dir: Path, note: dict, session: SessionInfo, staged: dict[str, dict[str, str]]) -> list[int]:
    """Apply a note by the rules of the design's 6.5. Return the ids of the items it created or joined.

    Outside the state lock the candidate branches are checked and dated. Inside one hold of it, state is loaded and
    reconciled, each finding is resolved, the refs change in one transaction per repo, and the items follow. Raises
    when it can't: the worker has recorded the note by then, as `unapplied`, and keeps no branch.
    """
    findings = findings_of(note)
    settings = loop_config.load(state_dir)
    repos = loop_config.repos(loop_config.with_defaults(settings or {}))
    candidates = candidate_branches(findings, repos, staged)
    inspected = inspect_candidates(candidates, repos)
    tests = tests_of(note)
    with loop_state.transaction(state_dir) as loaded:
        published_readable = reconcile.apply(loaded)
        if not findings:
            return []
        if not published_readable:
            raise loop_state.StateFileError(f"{state_dir / 'published.json'} does not parse; fix or move it away")
        repos = loop_config.repos(loaded.settings)
        accepted = accepted_branches(repos, candidates, common.published_state(state_dir) or {})
        resolved = resolve(loaded.document, findings, repos, accepted, session.id)
        imported = run_transactions(state_dir, ref_commands(resolved, candidates))
        return apply_resolved(loaded, resolved, session, inspected, tests, imported)


def unkept_branches(repos: list[Repo], run_id: str) -> list[tuple[str, str, str]]:
    """Return (branch, repo key, commit) for each branch that wasn't kept: the run staged it and no quarantine ref of
    its repo holds its commit. They are read from the staging refs, so a note that raised is covered too. A listing git
    can't give is read as holding nothing: a line that turns out needless costs less than a commit nobody is told of."""
    found = []
    for repo in repos:
        held = set((refs.listing(repo.path, f"{common.QUARANTINE}/{repo.path.name}/") or {}).values())
        for suffix, sha in sorted(refs.staged(repo.path, run_id, repo.key).items()):
            if sha not in held:
                found.append((f"{common.LOOP_BRANCH_PREFIX}{suffix}", repo.key, sha))
    return found
