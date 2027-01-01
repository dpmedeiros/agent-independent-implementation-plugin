"""Keep the items and the refs in the user's repos telling the same story.

`apply` runs inside a state transaction and compares each configured repo's quarantine refs with its items, as the
design's 6.6 says. A repo that can't be read in full keeps its items as they are. `refresh` is what a listing runs:
reconcile, run the checks that are due outside the lock, then store the results after a reload. `sweep` deletes the
refs of dismissed items; its caller holds the run lock.
"""

import copy
import traceback
from typing import NamedTuple

from loop import checks, common, config as loop_config, refs, state as loop_state
from loop.config import Repo
from loop.refs import QuarantinedRef

FOUND_OUTSIDE = "prepared outside the item list"
READ_ERRORS = (loop_state.NewerStateError, loop_state.StateFileError, loop_config.ConfigError, OSError)


class DueCheck(NamedTuple):
    number: int
    repo: Repo
    branch: str
    head: str
    base: str | None  # The stored base of a fix with a target.


# Reconciliation


def apply(loaded: loop_state.Loaded) -> None:
    """Reconcile every configured repo with the document in `loaded`, in place. Nothing is saved here."""
    for repo in loop_config.repos(loaded.settings):
        reconcile_repo(loaded, repo)


def reconcile_repo(loaded: loop_state.Loaded, repo: Repo) -> None:
    """Reconcile one repo. A repo that can't be read in full, or any error while reading or reconciling it, leaves its
    items exactly as they were loaded, lists it as unreadable and logs why, so one bad repo or ref never stops the
    others (R1-35)."""
    kept = keep_items(loaded.document, repo.key)
    try:
        reads = refs.read_repo(repo)
        if reads is not None:
            reconcile_reads(loaded, repo, reads)
            return
        common.log_line(loaded.state, f"can't read {repo.key} ({repo.path}); its items stay as last seen")
    except Exception:  # noqa: BLE001 - whatever went wrong, the other repos go on.
        restore_items(loaded.document, repo.key, kept)
        common.log_line(loaded.state, f"can't reconcile {repo.key} ({repo.path}); its items stay as last seen\n"
                        f"{traceback.format_exc()}")
    loaded.unreadable.append(repo.key)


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


def reconcile_reads(loaded: loop_state.Loaded, repo: Repo, reads: dict[str, QuarantinedRef]) -> None:
    document = loaded.document
    for item in [item for item in loop_state.all_items(document) if item.get("repo") == repo.key]:
        if isinstance(item.get("change"), dict) and not loop_state.unsettled(item):
            reconcile_item(item, reads)
    add_new_items(loaded, repo, reads)
    loaded.dismissed_refs += dismissed_refs(document, repo, reads)


def reconcile_item(item: dict, reads: dict[str, QuarantinedRef]) -> None:
    before = loop_state.snapshot(item)
    ref = reads.get(item["change"].get("branch"))
    if item["state"] in loop_state.CHECKED_STATES:
        reconcile_unfinished(item, ref)
    elif item["state"] == "open" and ref is None:
        item["change"] = None
    loop_state.finish(item, before)


def reconcile_unfinished(item: dict, ref: QuarantinedRef | None) -> None:
    """Apply the design's 6.6 rules to an item in `waiting` or `blocked`."""
    if ref is None or not ref.ahead:
        loop_state.set_state(item, "done", "gone")
    elif ref.sha != item["change"].get("head"):
        loop_state.move_head(item["change"], ref.sha)
        item["change"]["head_date"] = None
        loop_state.set_state(item, "waiting", "ready-to-ship")


def add_new_items(loaded: loop_state.Loaded, repo: Repo, reads: dict[str, QuarantinedRef]) -> None:
    document = loaded.document
    for branch in sorted(reads):
        ref = reads[branch]
        if ref.ahead and loop_state.owner_of(document, repo.key, branch, ref.sha) is None:
            add_item_for_ref(loaded, repo, branch, ref)


def add_item_for_ref(loaded: loop_state.Loaded, repo: Repo, branch: str, ref: QuarantinedRef) -> None:
    """Add a `waiting` item for a quarantine ref no item holds. A first load that migrates 0.2.81's state summarizes
    it by its head commit's subject; a later load says it was prepared outside the item list."""
    summary = FOUND_OUTSIDE
    if loaded.fresh:
        summary = (refs.commit_subject(repo.path, ref.sha) or branch)[:500]
    item = loop_state.new_item(loaded.document, state="waiting", reason="ready-to-ship", repo=repo.key,
                               summary=summary)
    item["change"] = loop_state.new_change(branch, ref.sha, refs.commit_date(repo.path, ref.sha))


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
            base = (loop_state.target_of(item) or {}).get("base")
            due.append(DueCheck(item["id"], repo, item["change"]["branch"], item["change"]["head"], base))
    return due


def run_checks(state_dir, due: list[DueCheck]) -> list[tuple[DueCheck, dict]]:
    """Run the checks for each due change, outside every lock. A check that couldn't run, or that raised, is left out
    and the next listing retries it; one bad change never stops the others."""
    results = []
    for change in due:
        try:
            check = checks.evaluate(change.repo.path, change.branch, change.head, change.base)
        except Exception:  # noqa: BLE001 - the error is logged; the other changes are still checked.
            common.log_line(state_dir, f"could not check {change.branch} in {change.repo.key}\n"
                            f"{traceback.format_exc()}")
            continue
        if check is None:
            common.log_line(state_dir, f"could not check {change.branch} in {change.repo.key}")
        else:
            results.append((change, check._asdict()))
    return results


def store_checks(loaded: loop_state.Loaded, results: list[tuple[DueCheck, dict]]) -> None:
    """Store each result on its item, unless the item changed head, branch or state since the check began."""
    for change, check in results:
        item = loop_state.item_numbered(loaded.document, change.number)
        if item is not None and still_due(item, change):
            loop_state.apply_check(item, check)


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
    if not refs.is_own_checkout(repo.path):
        return
    present = refs.listing(repo.path, common.quarantine_prefix(repo.path))
    if present is None:
        common.log_line(loaded.state, f"could not list the refs in {repo.key}; its dismissed fixes stay")
        return
    doomed = []
    for suffix, sha in present.items():
        owner = loop_state.owner_of(loaded.document, repo.key, common.LOOP_BRANCH_PREFIX + suffix, sha)
        if owner is not None and owner["state"] == "dismissed":
            doomed.append(f"delete {common.quarantine_prefix(repo.path)}{suffix}")
    if doomed and not refs.update_refs(repo.path, doomed):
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
