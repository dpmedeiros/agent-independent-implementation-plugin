"""Cleanup (K18): what a run deletes when it ends, and the deletion `improve clear` (K44) shares with it.

A review run and a fix run end by calling `clean_up`. The caller holds the run lock, and the item pass takes the state
lock. Nothing here may change the result of the run that calls it, so a failure is logged.

An item goes with its quarantine ref, and the ref first: a stop between the two leaves an item without a ref, which the
next cleanup deletes, and never a ref nobody follows. A ref goes only if the item still owns it (`state.owner_of`). An
item that still has a change the loop follows, or one whose repo can't be read, stays, and so does one whose ref git
refuses to delete. `improve clear` and cleanup both decide those cases with `reach_problem` and `delete_item`.
"""

import os
from pathlib import Path
import re
import secrets
import time
import traceback
from typing import NamedTuple

from loop import (
    common, config as loop_config, costs, folders, reconcile, refs, selection, state as loop_state, transcripts,
)

DONE_DAYS = 90
NOTE_DAYS = 90
COST_DAYS = 90
START_DAYS = 7
BACKUP_DAYS = 14
DAY_SECONDS = 24 * 3600
BACKUP_NAME = re.compile(r"(\d+)-([0-9a-f]{12})")


class Checkouts:
    """The configured repos, and the quarantine refs of each, read when first asked for."""

    def __init__(self, settings: dict):
        self.repos = {repo.key: repo for repo in loop_config.repos(settings)}
        self.present: dict[str, dict[str, str] | None] = {}

    def refs_of(self, repo: loop_config.Repo) -> dict[str, str] | None:
        """Return the repo's quarantine refs as {suffix: sha}, or None when its checkout can't be read."""
        if repo.key not in self.present:
            readable = refs.is_readable(repo)
            self.present[repo.key] = refs.listing(repo.home, common.quarantine_prefix(repo.path)) if readable else None
        return self.present[repo.key]


def reach_problem(item: dict, checkouts: Checkouts, entries: dict) -> str | None:
    """Return why an item with a change can't be deleted now, or None: its ref can't be deleted because its repo isn't
    configured or can't be read (the ref would come back as a new item, 6.6), or a published.json entry names its
    branch, which the loop still follows. An item without a change has none."""
    change = item.get("change")
    if not isinstance(change, dict):
        return None
    repo = checkouts.repos.get(item.get("repo"))
    if repo is None:
        return "its repo isn't configured, so its branch can't be deleted"
    if checkouts.refs_of(repo) is None:
        return "its repo can't be read, so its branch can't be deleted"
    if change["branch"] in reconcile.published_branches(repo, entries):
        return "its branch is pushed to origin"
    return None


def delete_own_ref(document: dict, item: dict, checkouts: Checkouts) -> bool:
    """Delete the quarantine ref of an item's change when the item still owns it. Return False when git refuses; a ref
    that is gone or that another item holds is left alone and counts as done. The item's repo can be read."""
    repo, branch = checkouts.repos[item["repo"]], item["change"]["branch"]
    present = checkouts.refs_of(repo)
    ref = common.quarantine_ref(repo.path, branch)
    suffix = ref.removeprefix(common.quarantine_prefix(repo.path))
    sha = present.get(suffix)
    if sha is None or loop_state.owner_of(document, repo.key, branch, sha) is not item:
        return True
    if not refs.update_refs(repo.home, [f"delete {ref}"]):
        return False
    del present[suffix]
    return True


def delete_item(document: dict, item: dict, checkouts: Checkouts) -> bool:
    """Delete an item from the document after its ref. Return False, with both left as they are, when git refuses."""
    if isinstance(item.get("change"), dict) and not delete_own_ref(document, item, checkouts):
        return False
    del document["items"][str(item["id"])]
    return True


def log_failure(state: Path, text: str) -> None:
    try:
        common.log_line(state, text)
    except OSError:
        pass


# The end of a run


def clean_up(state: Path) -> None:
    """Delete what is old (K18): items, notes, starts and cost lines. The caller holds the run lock. Whatever goes wrong
    is logged and goes no further, so it never changes the result of the run or loses its note."""
    for step in (clean_backups, clean_items, clean_records, clean_costs, pack_stores):
        try:
            step(state)
        except Exception:  # noqa: BLE001 - the run's result and its note are not cleanup's to change.
            log_failure(state, f"cleanup could not finish {step.__name__}\n{traceback.format_exc()}")


def last_seen_of(item: dict) -> str | None:
    """Return the date an item was last seen: its `last_seen`, else its newest session's date, else the day it was
    created (an item an earlier version stored, or one reconcile made for a ref)."""
    if loop_state.days_since(item.get("last_seen")) is not None:
        return item["last_seen"]
    sessions = item.get("sessions") if isinstance(item.get("sessions"), list) else []
    dates = [entry.get("date") for entry in sessions if isinstance(entry, dict)]
    known = [date for date in dates if loop_state.days_since(date) is not None]
    return min(known, key=loop_state.days_since) if known else item.get("created")


def is_open_question(item: dict) -> bool:
    """Tell whether an item is one of the loop's own questions, which stays until it is answered or dismissed."""
    question = item.get("question")
    return item.get("kind") == "question" and not (isinstance(question, dict) and question.get("answered"))


def is_old(item: dict, days: int) -> bool:
    """Tell whether an item is old enough to go (K18): a `done` item 90 days after its last change; a dismissed item and
    an `open` finding with no change, but not one of the loop's own open questions, more than `days` dates after the
    day it was last seen. An item with any other state, or an open one with a change, never is."""
    state = item.get("state")
    if state == "done":
        age = loop_state.days_since(item.get("updated"))
        return age is not None and age > DONE_DAYS
    if state == "dismissed" or (state == "open" and not item.get("change") and not is_open_question(item)):
        age = loop_state.days_since(last_seen_of(item))
        return age is not None and age > days
    return False


BACKUP_KEPT = "apply left a backup of its files; restore it first with improve apply --undo"
BACKUP_UNKNOWN = "the backups can't be searched, so it may have one; restore it first with improve apply --undo"


def backup_blocker(state: Path, item: dict) -> str | None:
    """Return why an item must stay for its backup (K18), or None: `apply` left one, or the backups can't be searched
    and it may have one (K36), which no search that failed may count as none."""
    place = folders.backup_path(state, item)
    if place is None:
        return None
    try:
        return BACKUP_KEPT if folders.backup_exists(place) else None
    except folders.Unreadable:
        return BACKUP_UNKNOWN


def has_backup(state: Path, item: dict) -> bool:
    """Tell whether an item stays for its backup (K18)."""
    return backup_blocker(state, item) is not None


def waiting_backups(document: dict) -> set[str]:
    """Return the names of the backups whose items still wait, which cleanup keeps however old they are (K15)."""
    return {folders.backup_name(item["id"], item["change"]["head"]) for item in loop_state.all_items(document)
            if item.get("state") == "waiting" and isinstance(item.get("change"), dict)
            and isinstance(item["change"].get("head"), str)}


def newest_change(path: Path) -> float | None:
    try:
        return path.lstat().st_mtime
    except OSError:
        return None


def delete_backup(path: Path) -> bool:
    """Delete a backup by renaming it first (K15), so a kill leaves no folder under the real name with part of its files,
    which `--undo` would take for a whole backup. What stands under another name already, as a kill left it, is deleted
    where it is. Return False when the rename or the deletion failed; what remains is deleted by a later cleanup."""
    if BACKUP_NAME.fullmatch(path.name):
        gone = path.with_name(f".removing-{path.name}-{secrets.token_hex(4)}")
        try:
            os.rename(path, gone)
        except OSError:
            return False
        path = gone
    return common.remove_tree(path)


def clean_backups(state: Path) -> None:
    """Delete the backups `apply` made that are older than BACKUP_DAYS, with what a kill left under other names, and the
    backup refs whose backup is gone (K15, K36). A backup stays while its item still waits."""
    backups, now = state / "backups", time.time()
    document = loop_state.read_document(state) or {"items": {}}
    waiting = waiting_backups(document)
    try:
        entries = [entry for entry in os.scandir(backups)]
    except FileNotFoundError:
        entries = []
    except OSError as error:
        # The backups that are there are unknown, so no ref that holds a fix for one is deleted (K36).
        common.log_line(state, f"cleanup could not list the backups: {error.strerror or error}; no backup ref was "
                               "deleted")
        return
    present = set()
    for entry in entries:
        moment = newest_change(Path(entry.path))
        if entry.name in waiting or not is_older(moment, BACKUP_DAYS, now):
            present.add(entry.name)
        elif not delete_backup(Path(entry.path)):
            present.add(entry.name)
            common.log_line(state, f"cleanup could not delete the backup {entry.name}")
    settings = loop_config.with_defaults(loop_config.load(state) or {})
    for repo in loop_config.repos(settings):
        if not (repo.home / "HEAD").is_file():
            continue
        held = refs.listing(repo.home, f"{folders.BACKUP_REFS}/")
        if held is None:
            common.log_line(state, f"cleanup could not list the backup refs of {repo.key}; none was deleted")
            continue
        gone = [f"delete {folders.BACKUP_REFS}/{name}" for name in held if name not in present]
        if gone and not refs.update_refs(repo.home, gone):
            common.log_line(state, f"cleanup could not delete the backup refs of {repo.key}")


def pack_stores(state: Path) -> None:
    """Pack each folder's store (K36): `git gc --prune=now --quiet`, so what no ref holds goes at once. A store that
    can't be packed is logged, and the next run packs it."""
    settings = loop_config.with_defaults(loop_config.load(state) or {})
    done = set()
    for repo in loop_config.repos(settings):
        if not repo.folder or repo.home in done or not (repo.home / "HEAD").is_file():
            continue
        done.add(repo.home)
        if not folders.pack_store(repo.home):
            common.log_line(state, f"couldn't pack the store of {repo.key}")


def clean_items(state: Path) -> None:
    """Delete the old items and their refs in one hold of the state lock, and count the open findings the window
    removed. With published.json unreadable nothing is deleted, as no one can tell which branches were published."""
    with loop_state.transaction(state) as loaded:
        entries = common.published_state(state) if reconcile.apply(loaded) else None
        if entries is None:
            common.log_line(state, "cleanup deleted no item and no ref: published.json does not parse")
            return
        days, usable = loop_config.findings_days(loaded.settings)
        if not usable:
            common.log_line(state, "findings_days in config.toml isn't a whole number from 7 to 365; the window is "
                                   f"{days} days")
        document, checkouts = loaded.document, Checkouts(loaded.settings)
        gone = removed_open = 0
        for item in loop_state.all_items(document):
            if not is_old(item, days) or has_backup(state, item) or reach_problem(item, checkouts, entries):
                continue
            if delete_item(document, item, checkouts):
                gone, removed_open = gone + 1, removed_open + (item["state"] == "open")
            else:
                common.log_line(state, f"git refused to delete the ref of #{item['id']}; the item stays")
        expired = [*loop_state.live_expired(document, days)]
        if removed_open:
            expired.append({"date": loop_state.today_text(), "count": removed_open})
        if expired != (document.get("expired") or []):
            document["expired"] = expired
        if gone:
            common.log_line(state, f"cleanup deleted {gone} {'item' if gone == 1 else 'items'}")


# Notes and starts


def read_lines(path: Path) -> list[bytes] | None:
    """Return the lines of a regular file as bytes, or None when it doesn't exist. A link or another kind of entry
    raises NotRegularFile, and no link is followed."""
    try:
        descriptor = common.open_note_file(path, os.O_RDONLY)
    except FileNotFoundError:
        return None
    with os.fdopen(descriptor, "rb") as file:
        return file.read().split(b"\n")


def parsed(line: bytes) -> object:
    """Parse a line as the readers do: only a newline ends one, and a byte that isn't UTF-8 reads as U+FFFD."""
    return loop_state.parse_line(line.decode("utf-8", "replace"))


def is_older(moment: float | None, days: int, now: float) -> bool:
    return moment is not None and now - moment > days * DAY_SECONDS


def old_notes(notes: list[tuple[int, dict]], now: float) -> set[int]:
    """Return the line numbers of the notes to drop: each session's notes older than 90 days, except its newest note
    that isn't `failed`, its newest follow-up and every note after that newest one, which selection and 7.6 read. A
    session whose notes are all `failed` keeps them."""
    by_session: dict[str, list[tuple[int, dict]]] = {}
    for entry in notes:
        by_session.setdefault(entry[1]["session"], []).append(entry)
    doomed = set()
    for entries in by_session.values():
        reviewed = [place for place, (_, note) in enumerate(entries) if not selection.is_failed(note)]
        if not reviewed:
            continue
        follow_ups = [place for place in reviewed if entries[place][1].get("run") == "follow-up"]
        kept = {*range(reviewed[-1], len(entries)), *follow_ups[-1:]}
        doomed.update(line for place, (line, note) in enumerate(entries)
                      if place not in kept and is_older(selection.reviewed_at(note), NOTE_DAYS, now))
    return doomed


def failing_starts(notes: list[dict], starts: list[dict]) -> set[tuple[str, float]]:
    """Return the session and time of each review's start that still counts as a failed try (6.5 rule 1): none of its
    session's notes matches it, and it is later than the session's last note that isn't `failed`."""
    since = {note["session"]: selection.reviewed_at(note) for note in notes if not selection.is_failed(note)}
    return {(session, at) for session, at in loop_state.failed_start_times(notes, starts, None)
            if at > (since.get(session) or -1)}


def old_starts(starts: list[tuple[int, dict]], notes: list[dict], now: float) -> set[int]:
    """Return the line numbers of the starts to drop: those older than 7 days, a fix run's too, except a review's start
    that still counts as a failed try, so a session skipped after two failures stays skipped."""
    failing = failing_starts(notes, [start for _, start in starts])
    return {line for line, start in starts if is_older(transcripts.parse_time(start["at"]), START_DAYS, now)
            and (start.get("session"), transcripts.parse_time(start["at"])) not in failing}


def drop_lines(path: Path, lines: list[bytes], doomed: set[int]) -> None:
    """Write the file again without the doomed lines and without empty ones, as a new private file that replaces it.
    Every other line stays byte for byte, one that parses or not."""
    kept = [line for number, line in enumerate(lines) if line and number not in doomed]
    common.write_atomically(path, b"".join(line + b"\n" for line in kept))


def clean_records(state: Path) -> None:
    """Drop the old lines of notes.jsonl and starts.jsonl (K18), holding the run lock, which the appends hold too."""
    now = time.time()
    notes_path, starts_path = state / "notes.jsonl", state / "starts.jsonl"
    note_lines, start_lines = read_lines(notes_path), read_lines(starts_path)
    if note_lines is None or start_lines is None:
        return
    notes = [(number, note) for number, note in ((number, parsed(line)) for number, line in enumerate(note_lines))
             if isinstance(note, dict) and common.is_safe_session_id(note.get("session"))]
    starts = [(number, start) for number, start in ((number, parsed(line)) for number, line in enumerate(start_lines))
              if loop_state.is_start(start)]
    doomed_notes = old_notes(notes, now)
    doomed_starts = old_starts(starts, [note for _, note in notes], now)
    if doomed_notes:
        drop_lines(notes_path, note_lines, doomed_notes)
    if doomed_starts:
        drop_lines(starts_path, start_lines, doomed_starts)


def clean_costs(state: Path) -> None:
    """Drop the lines of costs.jsonl older than 90 days (U8), holding the run lock, which the appends hold too. A line
    that doesn't parse, or has no time, stays byte for byte."""
    now = time.time()
    path = state / costs.FILE_NAME
    lines = read_lines(path)
    if lines is None:
        return
    entries = [parsed(line) for line in lines]
    doomed = {number for number, entry in enumerate(entries) if isinstance(entry, dict)
              and is_older(transcripts.parse_time(entry.get("at")), COST_DAYS, now)}
    if doomed:
        drop_lines(path, lines, doomed)


# improve clear (K44)


class ClearPlan(NamedTuple):
    """What `improve clear` may delete, in id order, why it can't clear each other item now, and the checkouts the plan
    read. The deletion reuses them, so git isn't asked to list a repo's refs again."""

    items: list[dict]
    kept: dict[int, str]
    checkouts: Checkouts


def clear_blocker(item: dict, checkouts: Checkouts, entries: dict, state: Path | None = None) -> str | None:
    """Return why an item can't be cleared now (K44), or None: its branch is being shipped, it has an open pull request,
    or `reach_problem` says its ref can't be deleted or is followed."""
    pull_request = item.get("pr")
    problem = backup_blocker(state, item) if state is not None else None
    if problem:
        return problem
    if item.get("state") == "shipping":
        return "its branch is being shipped"
    if isinstance(pull_request, dict) and pull_request.get("state") == "OPEN":
        return "it has an open pull request"
    return reach_problem(item, checkouts, entries)


def plan_clear(document: dict, settings: dict, entries: dict, number: int | None = None,
               state: Path | None = None) -> ClearPlan:
    """Sort the items, or only item `number`, into those `improve clear` may delete and those it keeps."""
    checkouts = Checkouts(settings)
    items, kept = [], {}
    for item in loop_state.all_items(document):
        if number is not None and item["id"] != number:
            continue
        why = clear_blocker(item, checkouts, entries, state)
        if why:
            kept[item["id"]] = why
        else:
            items.append(item)
    return ClearPlan(items, kept, checkouts)


def clear_items(document: dict, items: list[dict], checkouts: Checkouts) -> tuple[int, list[int]]:
    """Delete these items of the document, each after its ref, and return how many went and the ids of those that
    stayed because git refused to delete their ref. One that stays doesn't stop the others. The checkouts are those the
    plan of these items read, so each item's repo has been read."""
    refused = []
    for item in items:
        if not delete_item(document, item, checkouts):
            refused.append(item["id"])
    return len(items) - len(refused), refused
