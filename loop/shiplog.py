"""What `improve ship` tells the items: it records each branch's outcome and asks whether the item was dismissed.

Ship holds the run lock for its whole run and takes the state lock only here, for one local change at a time, so a
dismissal made meanwhile gets through. A branch with no item records nothing. A failure to record is reported on
stderr and never stops the ship: the branch has already left the machine.
A failure to ask is the opposite: a state that can't be read stops the ship before the next step that publishes.
"""

from contextlib import contextmanager
from pathlib import Path
import sys

from loop import common, config as loop_config, state as loop_state
from loop.checks import ShipFailure

class Dismissed(Exception):
    """The user dismissed the item while it shipped, so the steps that publish stop here."""


@contextmanager
def items():
    """Hold the loaded items for one question or change. A state that doesn't exist yet has no item to read or record
    on, and ship never writes the first one: only a load that reconciled does (R1-39)."""
    with loop_state.transaction(common.state_dir()) as loaded:
        loaded.defer_save = loaded.fresh
        yield loaded


def holder(loaded: loop_state.Loaded, repo: Path, branch: str) -> dict | None:
    key = loop_config.repo_key(loaded.settings, str(repo))
    return loop_state.owner_of(loaded.document, key, branch)


def is_dismissed(repo: Path, branch: str) -> bool:
    """Tell whether any item that holds the branch's name is dismissed, whichever other item holds it too (R1-48). A
    state that can't be read stops the ship with a ShipFailure."""
    try:
        with items() as loaded:
            key = loop_config.repo_key(loaded.settings, str(repo))
            return any(item["state"] == "dismissed" for item in loop_state.holders_of(loaded.document, key, branch))
    except Exception as error:  # noqa: BLE001 - whatever stopped the read, the next step must not publish.
        raise ShipFailure(f"could not read the items ({error}); nothing was published") from error


def stop_if_dismissed(repo: Path, branch: str) -> None:
    if is_dismissed(repo, branch):
        raise Dismissed("dismissed while it shipped; nothing was published")


def record(repo: Path, branch: str, **outcome) -> None:
    """Record an outcome on the item that holds the branch, if one does: see loop.state.record_outcome."""
    try:
        with items() as loaded:
            item = holder(loaded, repo, branch)
            if item is not None:
                loop_state.record_outcome(item, **outcome)
    except Exception as error:  # noqa: BLE001 - nothing that goes wrong here may stop a ship between merge and pin.
        print(loop_state.sanitize(f"could not record the outcome of {branch} on its item: {error}"), file=sys.stderr)


def upgraded(plugin: str, version: str, improvements: int) -> None:
    """Record the upgrade of an installed plugin, in place of an earlier one of the same plugin."""
    try:
        with items() as loaded:
            loaded.document.setdefault("upgrades", {})[plugin] = {
                "version": version, "improvements": improvements, "at": loop_state.now_text()}
    except Exception as error:  # noqa: BLE001 - the plugin is updated already.
        print(loop_state.sanitize(f"could not record the upgrade of {plugin}: {error}"), file=sys.stderr)


def item_number(repo: Path, branch: str) -> int | None:
    """Return the id of the item that holds the branch, or None when none does or the state can't be read: the id is
    only advice for the user, so it never stops a ship."""
    try:
        with items() as loaded:
            item = holder(loaded, repo, branch)
            return item["id"] if item is not None else None
    except Exception:  # noqa: BLE001 - a state that can't be read leaves the advice without an id.
        return None


def target_of(repo: Path, branch: str) -> dict | None:
    """Return the target (loop.state.target_of) of the item that holds the branch, or None for the default branch. A
    state that can't be read stops the ship with a ShipFailure: an unread target is never taken for the default branch,
    which would push there or pin a merge into another branch. A loop that isn't configured has no items."""
    try:
        with items() as loaded:
            item = holder(loaded, repo, branch)
            return loop_state.target_of(item) if item is not None else None
    except Exception as error:  # noqa: BLE001 - whatever stopped the read, the pin must not move.
        if str(error) == loop_state.NOT_CONFIGURED:
            return None
        raise ShipFailure(f"could not read the items ({error})") from error


def pull_request_opened(repo: Path, branch: str, url: str) -> None:
    record(repo, branch, state="waiting", reason="pull-request-open", pr_state="OPEN", url=url)


def merged(repo: Path, branch: str, merge_commit: str, url: str | None) -> None:
    """The merge happened; the marketplace pin is still to come."""
    record(repo, branch, state="merged", reason="marketplace-not-updated", pr_state="MERGED", url=url,
           delivery={"merge_commit": merge_commit, "pinned": False})


def pinned(repo: Path, branch: str) -> None:
    """The marketplace points at the merge commit, so the item is done."""
    record(repo, branch, state="done", reason="shipped", delivery={"pinned": True})


def pushed(repo: Path, branch: str) -> None:
    """The fix is on origin and ship opens no pull request for it (H3), so the item is done."""
    record(repo, branch, state="done", reason="pushed")


def closed_unmerged(repo: Path, branch: str) -> None:
    """The pull request closed without a merge: the item is an open finding again, without its change (R1-2)."""
    record(repo, branch, state="open", reason=None, pr_state="CLOSED")
