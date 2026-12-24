"""Apply a review run's note: turn its findings into items, and move the branches it accepted into quarantine refs.

The worker stages the run's branches under refs/improvement-loop/incoming/<run id>/<repo key>/, runs the checks on the
accepted ones outside the state lock, and calls `apply_note`, which does everything else in one hold of the state
lock: items and quarantine refs change together, so a listing never sees a ref without its item. Every value in a
note comes from an agent and is checked for type, length and shape before it is used.

Everything that can fail on a hostile value is computed before the ref transaction, and a note that can't be applied
at all (R1-29) still keeps its stateless branches through `quarantine_unapplied`.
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
    """What the rules of 6.5 decided about one finding: its repo, the item it joins, the branch it keeps, and the
    quarantine ref of a dismissed target that the finding reopens, while it still exists."""

    finding: Finding
    repo: Repo | None
    target: dict | None
    related: dict | None
    branch: str | None
    stale: str | None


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


def session_info(queued: dict, repos: list[Repo]) -> SessionInfo:
    """Name a queued session's project and date: the key of the configured repo sharing its cwd's common git
    directory (so a linked worktree counts as its repo), else the basename of the repo root; the date is UTC."""
    return SessionInfo(queued["session_id"], project_of(queued.get("cwd"), repos), utc_date(queued.get("queued_at")))


def utc_date(text: object) -> str:
    try:
        moment = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return datetime.now(timezone.utc).date().isoformat()
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).date().isoformat()


def git_path(directory: Path, option: str) -> Path | None:
    """Return the absolute, resolved path git prints for a `rev-parse` option. Git prints it relative to the directory
    for some options, so it is resolved against the directory, which avoids `--path-format` (git 2.31)."""
    text = common.git_output(directory, "rev-parse", option)
    return (directory / text).resolve() if text else None


def project_of(cwd: object, repos: list[Repo]) -> str:
    """Name a session's project; a directory that can't be reached is `unknown`, and never an error (R1-29)."""
    directory = Path(cwd) if isinstance(cwd, str) and cwd else None
    if directory is None or not common.is_directory(directory):
        return "unknown"
    common_directory = git_path(directory, "--git-common-dir")
    for repo in repos:
        if common_directory is not None and common_directory == git_path(repo.path, "--git-common-dir"):
            return repo.key
    top = git_path(directory, "--show-toplevel")
    return (top or directory.resolve()).name or "unknown"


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
    ImportTimedOut is raised, so the worker handles the note as one it couldn't apply (R1-29).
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


def usable_target(document: dict, repo: Repo | None, number: int | None) -> dict | None:
    """Return the item `same_as` names when it exists, is in the finding's repo and isn't `done`."""
    item = loop_state.item_numbered(document, number) if number is not None else None
    if item is None or repo is None or item.get("repo") != repo.key or item.get("state") == "done":
        return None
    return item


def related_target(document: dict, repo: Repo | None, number: int | None) -> dict | None:
    item = loop_state.item_numbered(document, number) if number is not None else None
    same_repo = item is not None and repo is not None and item.get("repo") == repo.key
    return item if same_repo and item.get("state") == "done" else None


def resolve(document: dict, findings: list[Finding], repos: list[Repo],
            accepted: set[tuple[str, str]]) -> list[Resolved]:
    """Decide, for each finding, its repo, the item it joins or relates to, and whether its branch is accepted."""
    resolved = []
    for finding in findings:
        repo = repo_for(finding.target, repos)
        target = usable_target(document, repo, finding.same_as)
        related = None if target else related_target(document, repo, finding.same_as)
        branch = finding.branch if repo is not None and (repo.key, finding.branch) in accepted \
            and not held_by_dismissed(document, repo, finding.branch) else None
        resolved.append(Resolved(finding, repo, target, related, branch, stale_ref(repo, target)))
    return resolved


def held_by_dismissed(document: dict, repo: Repo, branch: str) -> bool:
    """Tell whether a dismissed item holds the branch name. Such a name isn't imported again, by the rule that a
    published one follows (R1-53): the finding becomes an item with no change, or joins its item without one. That
    holds for the item the finding joins too (R1-59): it reopens with its change cleared, and no other item then holds
    the old name back."""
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
    """Return, per repo key, the `update-ref --stdin` commands that create each accepted branch's quarantine ref and
    delete the ref of a dismissed item this note reopens, each ref once however many findings name its item."""
    commands: dict[str, tuple[Repo, list[str]]] = {}
    for entry in resolved:
        if entry.repo is None:
            continue
        lines = commands.setdefault(entry.repo.key, (entry.repo, []))[1]
        wanted = []
        if entry.branch:
            wanted.append(f"create {common.quarantine_ref(entry.repo.path, entry.branch)} "
                          f"{candidates[(entry.repo.key, entry.branch)]}")
        if entry.stale:
            wanted.append(f"delete {entry.stale}")
        lines += [line for line in wanted if line not in lines]
    return {key: value for key, value in commands.items() if value[1]}


def stale_ref(repo: Repo | None, target: dict | None) -> str | None:
    """Return the quarantine ref of a dismissed target that a finding reopens, if it still exists."""
    if repo is None or target is None or target["state"] != "dismissed" or not isinstance(target.get("change"), dict):
        return None
    ref = common.quarantine_ref(repo.path, target["change"]["branch"])
    return ref if refs.ref_sha(repo.path, ref) else None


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
    entries = common.published_state(loaded.state)
    touched = []
    for entry in resolved:
        ref_done = entry.repo is not None and entry.repo.key in imported
        branch = entry.branch if ref_done else None
        target, related = joined_target(entry, entries)
        found = inspected.get((entry.repo.key, branch)) if branch else None
        change = new_change_for(branch, found, tests)
        if target is not None:
            join_target(target, session)
            touched.append(target["id"])
        if target is not None and change is not None and not target.get("change"):
            attach(target, change, found.check)
        elif target is None or change is not None:
            touched.append(add_item(loaded.document, entry, session, change, found.check if found else None,
                                    target or related)["id"])
    return list(dict.fromkeys(touched))


def joined_target(entry: Resolved, entries: dict | None) -> tuple[dict | None, dict | None]:
    """Return the item a finding joins and the item it only relates to.

    A dismissed item reopens only when the loop has read that its old work is gone, after the ref changes of this run
    were tried: otherwise it stays as it is, its work stays sweepable and unshippable, and the finding becomes a new
    item that relates to it (R1-30, R1-38).
    """
    target = entry.target
    if target is not None and target["state"] == "dismissed" and not reconcile.old_work_is_gone(
            entry.repo, target, entries):
        return None, target
    return target, entry.related


def join_target(target: dict, session: SessionInfo) -> None:
    """Count the finding on the item it repeats, and reopen the item when the user had dismissed it."""
    before = loop_state.snapshot(target)
    target["count"] += 1
    if not any(isinstance(known, dict) and known.get("id") == session.id for known in target["sessions"]):
        target["sessions"].append(session.entry())
    if target["state"] == "dismissed":
        loop_state.reopen(target)
    loop_state.finish(target, before)


def new_change_for(branch: str | None, found: Inspected | None, tests: dict | None) -> dict | None:
    if branch is None or found is None:
        return None
    return loop_state.new_change(branch, found.sha, found.date, tests)


def attach(target: dict, change: dict, check: dict | None) -> None:
    """Give an item that had no change the branch a finding named."""
    before = loop_state.snapshot(target)
    target["change"] = change
    loop_state.set_state(target, "waiting", "ready-to-ship")
    if check is not None:
        loop_state.apply_check(target, check, False)
    loop_state.finish(target, before)


def add_item(document: dict, entry: Resolved, session: SessionInfo, change: dict | None, check: dict | None,
             related: dict | None) -> dict:
    finding = entry.finding
    question = None
    if finding.question:
        question = {"text": finding.question, "choices": None, "origin": "review", "answered": False}
    item = loop_state.new_item(
        document, repo=entry.repo.key if entry.repo else None, source=finding.source, summary=finding.cause,
        sessions=[session.entry()], question=question, related=related["id"] if related else None)
    if change is not None:
        item["change"] = change
        loop_state.set_state(item, "waiting", "ready-to-ship")
        if check is not None:
            loop_state.apply_check(item, check, False)
    return item


def apply_note(state_dir: Path, note: dict, session: SessionInfo, staged: dict[str, dict[str, str]]) -> list[int]:
    """Apply a note by the rules of the design's 6.5. Return the ids of the items it created or joined.

    Outside the state lock the candidate branches are checked and dated. Inside one hold of it, state is loaded and
    reconciled, each finding is resolved, the refs change in one transaction per repo, and the items follow. Raises
    when it can't: the worker has recorded the note by then, and keeps the stateless branches (R1-29).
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
        resolved = resolve(loaded.document, findings, repos, accepted)
        imported = run_transactions(state_dir, ref_commands(resolved, candidates))
        return apply_resolved(loaded, resolved, session, inspected, tests, imported)


def readable_document(state_dir: Path) -> dict | None:
    """Return state.json's document, or None when it can't be read: a fix is then kept, as R1-29 says."""
    try:
        return loop_state.read_document(state_dir)
    except (loop_state.NewerStateError, loop_state.StateFileError, OSError):
        return None


def quarantine_unapplied(state_dir: Path, note: dict, repos: list[Repo], staged: dict[str, dict[str, str]]) -> None:
    """Keep the work of a note that couldn't be applied (R1-29): give each branch it names that passes the rules of
    6.5 that need no state a quarantine ref, if it has none. Each ref is its own transaction, and `create` fails for a
    ref that exists, so nothing is replaced. The next load lists the refs as prepared outside the item list. It reads
    no configuration, only what the worker already holds, published.json and, when it can be read, state.json: a
    branch name with an entry in the first (R1-48), or that a dismissed item holds in the second (R1-53), is never
    imported. A file that can't be read (R1-34 for published.json) can't say which names were used, so the branches are
    kept as R1-29 says; a ref for a name that a dismissed item still holds is swept at the next load, and ship never
    publishes under a name a dismissed item holds."""
    entries = common.published_state(state_dir)
    if entries is None:
        common.log_line(state_dir, "published.json does not parse; the unapplied note's branches were kept without "
                                   "checking it for names already pushed")
        entries = {}
    document = readable_document(state_dir)
    for (key, branch), sha in candidate_branches(findings_of(note), repos, staged).items():
        repo = next(repo for repo in repos if repo.key == key)
        if branch not in reconcile.published_branches(repo, entries) and not (
                document is not None and held_by_dismissed(document, repo, branch)):
            refs.update_refs(repo.path, [f"create {common.quarantine_ref(repo.path, branch)} {sha}"])
