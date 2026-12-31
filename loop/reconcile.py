"""Keep the items and the refs in the user's repos telling the same story.

`apply` runs inside a state transaction and compares each configured repo's quarantine refs with its items, as the
design's 6.6 says. A repo that can't be read in full keeps its items as they are. `refresh` is what a listing runs:
reconcile, run the checks that are due outside the lock, then store the results after a reload. `sweep` deletes the
refs of dismissed items; its caller holds the run lock.
"""

import copy
import traceback
from typing import NamedTuple

from loop import checks, common, config as loop_config, folders, refs, state as loop_state
from loop.config import Repo
from loop.refs import QuarantinedRef

FOUND_OUTSIDE = "prepared outside the item list"
READ_ERRORS = (loop_state.NewerStateError, loop_state.StateFileError, loop_config.ConfigError, OSError)


class DueCheck(NamedTuple):
    number: int
    repo: Repo
    branch: str
    head: str


# Reconciliation


def apply(loaded: loop_state.Loaded) -> bool:
    """Reconcile every configured repo with the document in `loaded`, in place. Nothing is saved here.

    Return False when published.json doesn't parse: nothing was reconciled, and a first load saves nothing.
    """
    entries = common.published_state(loaded.state)
    if entries is None:
        common.log_line(loaded.state, "published.json does not parse; items are left as they are until it does")
        loaded.defer_save = loaded.fresh
        loaded.published_unreadable = True
        return False
    for repo in loop_config.repos(loaded.settings):
        reconcile_repo(loaded, repo, entries)
    return True


def repo_entries(repo: Repo, entries: dict) -> list[dict]:
    prefix = common.published_prefix(repo.path)
    return [entry for key, entry in entries.items() if key.startswith(prefix) and isinstance(entry.get("branch"), str)]


def published_branches(repo: Repo, entries: dict) -> set[str]:
    return {entry["branch"] for entry in repo_entries(repo, entries)}


def pull_request_branches(repo: Repo, entries: dict) -> set[str]:
    """Return the published branches whose entry is of the GitHub path. An entry of the push path (`push_only`) never
    gets a pull request, so no item of it is `pull-request-open` (H4)."""
    return {entry["branch"] for entry in repo_entries(repo, entries) if not entry.get("push_only")}


def reconcile_repo(loaded: loop_state.Loaded, repo: Repo, entries: dict) -> None:
    """Reconcile one repo. A repo that can't be read in full, or any error while reading or reconciling it, leaves its
    items exactly as they were loaded, lists it as unreadable and logs why, so one bad repo or ref never stops the
    others (R1-35)."""
    kept = keep_items(loaded.document, repo.key)
    if repo.folder and not has_snapshot(repo):
        return  # Until its first snapshot a folder has no base and no fix, and is not listed as unreadable (K11).
    try:
        reads = refs.read_repo(repo)
        if reads is not None:
            reconcile_reads(loaded, repo, reads, entries)
            return
        common.log_line(loaded.state, f"can't read {repo.key} ({repo.path}); its items stay as last seen")
    except Exception:  # noqa: BLE001 - whatever went wrong, the other repos go on.
        restore_items(loaded.document, repo.key, kept)
        common.log_line(loaded.state, f"can't reconcile {repo.key} ({repo.path}); its items stay as last seen\n"
                        f"{traceback.format_exc()}")
    loaded.unreadable.append(repo.key)


def has_snapshot(repo: Repo) -> bool:
    """Tell whether a folder's store is there with a base or a fix of ours: one with neither has nothing to read. A
    store git can't list has something that can't be read, so the folder is read and listed as unreadable (K10)."""
    if not (repo.home / "HEAD").is_file():
        return False
    base = refs.listing(repo.home, folders.SNAPSHOT)
    mine = refs.listing(repo.home, common.quarantine_prefix(repo.path))
    return base is None or mine is None or bool(base or mine)


def keep_items(document: dict, key: str) -> tuple[dict, int]:
    """Copy a repo's items and the next id, to put back when reconciling the repo fails."""
    items = {number: copy.deepcopy(item) for number, item in document["items"].items() if item.get("repo") == key}
    return items, document["next_id"]


def restore_items(document: dict, key: str, kept: tuple[dict, int]) -> None:
    """Put a repo's items back as keep_items found them, and remove the ones reconciling it added."""
    items, next_id = kept
    for number in [number for number, item in document["items"].items() if item.get("repo") == key]:
        del document["items"][number]
    document["items"].update(items)
    document["next_id"] = next_id


def reconcile_reads(loaded: loop_state.Loaded, repo: Repo, reads: dict[str, QuarantinedRef], entries: dict) -> None:
    published, with_pull_request = published_branches(repo, entries), pull_request_branches(repo, entries)
    document = loaded.document
    for item in [item for item in loop_state.all_items(document) if item.get("repo") == repo.key]:
        if isinstance(item.get("change"), dict):
            reconcile_item(item, repo, reads, published, with_pull_request)
    add_new_items(loaded, repo, reads, with_pull_request)
    loaded.dismissed_refs += dismissed_refs(document, repo, reads)


def reconcile_item(item: dict, repo: Repo, reads: dict[str, QuarantinedRef], published: set[str],
                   with_pull_request: set[str]) -> None:
    before = loop_state.snapshot(item)
    branch = item["change"].get("branch")
    ref = reads.get(branch)
    if item["state"] in loop_state.CHECKED_STATES:
        reconcile_unfinished(item, ref, branch in published, branch in with_pull_request)
        if repo.folder and ref is not None and item["state"] in ("waiting", "blocked"):
            close_if_applied_by_hand(item, repo, ref)
    elif item["state"] == "open" and ref is None and branch not in published:
        item["change"] = None
    loop_state.finish(item, before)


def close_if_applied_by_hand(item: dict, repo: Repo, ref: QuarantinedRef) -> None:
    """A folder's fix whose every path holds its version, or is absent where it deletes, is applied (K16)."""
    if ref.sha != item["change"].get("head") or is_too_large(item):
        return
    try:
        fix = folders.load_fix(repo.home, folders.base_of_fix(repo.home, ref.sha), ref.sha)
    except (folders.FixGone, folders.Unreadable):
        return  # What can't be read isn't applied: the item stays as it is.
    if folders.written_by_hand(repo, fix):
        loop_state.set_state(item, "done", "applied")
        item["approval"] = None


def is_too_large(item: dict) -> bool:
    """Tell whether the item's current check found its fix past what the loop reads, so no load reads it again
    (R3-20)."""
    check = loop_state.current_check(item)
    return check is not None and (check["status"] == "too-large" or (
        check["status"] == checks.UNSAFE_FILE and check.get("detail") == folders.TOO_BIG))


def reconcile_unfinished(item: dict, ref: QuarantinedRef | None, is_published: bool, has_pull_request: bool) -> None:
    """Apply the design's 6.6 rules to an item in `waiting`, `approved` or `blocked`."""
    if ref is None or not ref.ahead:
        if not is_published:
            loop_state.set_state(item, "done", "gone")
            item["approval"] = None
        return
    if ref.sha != item["change"].get("head"):
        loop_state.move_head(item["change"], ref.sha)
        item["change"]["head_date"] = None
        loop_state.set_state(item, "waiting", "commit-changed")
        item["approval"] = None
    elif item["state"] == "waiting" and item["reason"] == "ready-to-ship" and has_pull_request:
        loop_state.set_state(item, "waiting", "pull-request-open")
    elif item["state"] == "waiting" and item["reason"] == "pull-request-open" and not has_pull_request:
        settle_without_entry(item)


def settle_without_entry(item: dict) -> None:
    """A failed push removed the entry a load had seen: the reason is the one the item's check gives."""
    loop_state.set_state(item, "waiting", "ready-to-ship")
    check = loop_state.current_check(item)
    if check is not None:
        loop_state.place(item, check, False)


def add_new_items(loaded: loop_state.Loaded, repo: Repo, reads: dict[str, QuarantinedRef],
                  with_pull_request: set[str]) -> None:
    document = loaded.document
    for branch in sorted(reads):
        ref = reads[branch]
        if ref.ahead and loop_state.owner_of(document, repo.key, branch, ref.sha) is None:
            add_item_for_ref(loaded, repo, branch, ref, branch in with_pull_request)


def add_item_for_ref(loaded: loop_state.Loaded, repo: Repo, branch: str, ref: QuarantinedRef,
                     has_pull_request: bool) -> None:
    """Add a `waiting` item for a quarantine ref no item holds. A first load that migrates 0.2.81's state summarizes
    it by its head commit's subject; a later load says it was prepared outside the item list."""
    summary = FOUND_OUTSIDE
    if loaded.fresh:
        summary = (refs.commit_subject(repo.home, ref.sha) or branch)[:500]
    reason = "pull-request-open" if has_pull_request else "ready-to-apply" if repo.folder else "ready-to-ship"
    item = loop_state.new_item(loaded.document, state="waiting", reason=reason, repo=repo.key, summary=summary)
    item["change"] = loop_state.new_change(branch, ref.sha, refs.commit_date(repo.home, ref.sha))


def dismissed_refs(document: dict, repo: Repo, reads: dict[str, QuarantinedRef]) -> list[tuple[Repo, str]]:
    """Return the repo's quarantine refs that belong to a dismissed item, which a sweep deletes."""
    found = []
    for branch, ref in reads.items():
        owner = loop_state.owner_of(document, repo.key, branch, ref.sha)
        if owner is not None and owner["state"] == "dismissed":
            found.append((repo, branch))
    return found


# Checks


def due_checks(loaded: loop_state.Loaded) -> list[DueCheck]:
    """Return the changes whose stored check is missing or made at another commit, in repos that were read."""
    repos = {repo.key: repo for repo in loop_config.repos(loaded.settings) if repo.key not in loaded.unreadable}
    due = []
    for item in loop_state.all_items(loaded.document):
        repo = repos.get(item.get("repo"))
        if repo is not None and loop_state.check_is_due(item):
            due.append(DueCheck(item["id"], repo, item["change"]["branch"], item["change"]["head"]))
    return due


def run_checks(state_dir, due: list[DueCheck]) -> list[tuple[DueCheck, dict]]:
    """Run the checks for each due change, outside every lock. A check that couldn't run, or that raised, is left out
    and the next listing retries it; one bad change never stops the others."""
    results = []
    for change in due:
        try:
            check = (checks.evaluate_folder(change.repo, change.branch, change.head) if change.repo.folder
                     else checks.evaluate(change.repo.path, change.branch, change.head))
        except Exception:  # noqa: BLE001 - the error is logged; the other changes are still checked.
            common.log_line(state_dir, f"could not check {change.branch} in {change.repo.key}\n"
                            f"{traceback.format_exc()}")
            continue
        if check is not None:
            results.append((change, check._asdict()))
    return results


def store_checks(loaded: loop_state.Loaded, results: list[tuple[DueCheck, dict]]) -> None:
    """Store each result on its item, unless the item changed head, branch or state since the check began."""
    entries = common.published_state(loaded.state)
    for change, check in results:
        item = loop_state.item_numbered(loaded.document, change.number)
        if item is not None and still_due(item, change):
            published = entries is None or change.branch in published_branches(change.repo, entries)
            loop_state.apply_check(item, check, published, change.repo.folder)


def still_due(item: dict, change: DueCheck) -> bool:
    current = item.get("change")
    return (item.get("state") in loop_state.CHECKED_STATES and isinstance(current, dict)
            and current.get("head") == change.head and current.get("branch") == change.branch)


def refresh(state_dir) -> loop_state.Loaded:
    """Load and reconcile state, run the checks that are due outside the lock, then reload and store them.

    Return the state as the last transaction left it. Errors the loading raises are the caller's to report.
    """
    with loop_state.transaction(state_dir) as first:
        apply(first)
        due = due_checks(first)
        first.defer_status = bool(due)
    if not due:
        return first
    results = run_checks(state_dir, due)
    with loop_state.transaction(state_dir) as second:
        second.unreadable, second.dismissed_refs = first.unreadable, first.dismissed_refs
        second.published_unreadable = first.published_unreadable
        store_checks(second, results)
    return second


# Sweeping dismissed items' refs


def sweep(state_dir) -> bool:
    """Delete the quarantine refs of dismissed items, repo by repo, in one hold of the state lock each time.

    The caller holds the run lock. A failure is logged and not retried. Return whether the sweep ran to its end.
    """
    try:
        with loop_state.transaction(state_dir) as loaded:
            apply(loaded)
            for repo in loop_config.repos(loaded.settings):
                sweep_repo(loaded, repo)
    except READ_ERRORS as error:
        common.log_line(state_dir, f"could not sweep dismissed fixes: {error}")
        return False
    return True


def sweep_repo(loaded: loop_state.Loaded, repo: Repo) -> None:
    if repo.folder and not (repo.home / "HEAD").is_file():
        return
    present = refs.listing(repo.home, common.quarantine_prefix(repo.path))
    if present is None:
        common.log_line(loaded.state, f"could not list the refs in {repo.key}; its dismissed fixes stay")
        return
    doomed = []
    for suffix, sha in present.items():
        owner = loop_state.owner_of(loaded.document, repo.key, common.LOOP_BRANCH_PREFIX + suffix, sha)
        if owner is not None and owner["state"] == "dismissed":
            doomed.append(f"delete {common.quarantine_prefix(repo.path)}{suffix}")
    if doomed and not refs.update_refs(repo.home, doomed):
        common.log_line(loaded.state, f"git refused to delete dismissed fixes in {repo.key}; they stay")


def sweep_if_free(state_dir, started_by: str) -> bool | None:
    """Take the run lock as a `cleanup` and sweep. Return None when a run holds the lock (that run sweeps before it
    ends), else whether the sweep ran to its end."""
    lock = common.acquire_worker_lock(state_dir, "cleanup", started_by)
    if lock is None:
        return None
    try:
        return sweep(state_dir)
    finally:
        common.release_worker_lock(lock)


def has_dismissed_refs(state_dir) -> bool:
    """Tell, without the lock, whether a configured repo still holds the quarantine ref of a dismissed item. A guess:
    a sweep decides for itself."""
    try:
        document = loop_state.read_document(state_dir)
        settings = loop_config.load(state_dir)
    except READ_ERRORS:
        return False
    if document is None or settings is None:
        return False
    return any(dismissed_refs(document, repo, reads) for repo in loop_config.repos(loop_config.with_defaults(settings))
               if (reads := refs.read_repo(repo)) is not None)
