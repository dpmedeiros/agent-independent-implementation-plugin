"""What `improve ship` tells the items: it records each branch's outcome and asks whether the item was dismissed.

Ship holds the run lock for its whole run and takes the state lock only here, for one local change at a time, so a
dismissal made meanwhile gets through. A branch with no item records nothing. A failure to record is reported on
stderr and never stops the ship: the branch has already left the machine, and 0.2.81's cleanup must still run.
A failure to ask is the opposite: a state that can't be read stops the ship before the next step that publishes.
"""

from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
import sys

from loop import common, config as loop_config, state as loop_state
from loop.checks import ShipFailure

# What ship says had been published when a dismissal, or a state it couldn't read, stopped it.
NOTHING_PUBLISHED = "nothing was published"
MAY_BE_ON_ORIGIN = "its branch may be on origin"
PUSHED = "its branch is pushed to origin and no pull request was opened"
PULL_REQUEST_OPEN = "its pull request is open and stays unmerged"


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


def is_dismissed(repo: Path, branch: str, published: str) -> bool:
    """Tell whether any item that holds the branch's name is dismissed, whichever other item holds it too (R1-48). A
    state that can't be read stops the ship with a ShipFailure that says what had been published."""
    try:
        with items() as loaded:
            key = loop_config.repo_key(loaded.settings, str(repo))
            return any(item["state"] == "dismissed" for item in loop_state.holders_of(loaded.document, key, branch))
    except Exception as error:  # noqa: BLE001 - whatever stopped the read, the next step must not publish.
        raise ShipFailure(f"could not read the items ({error}); {published}") from error


def stop_if_dismissed(repo: Path, branch: str, published: str = NOTHING_PUBLISHED) -> None:
    if is_dismissed(repo, branch, published):
        raise Dismissed(f"dismissed while it shipped; {published}")


def record(repo: Path, branch: str, **outcome) -> None:
    """Record an outcome on the item that holds the branch, if one does: see loop.state.record_outcome."""
    try:
        with items() as loaded:
            item = holder(loaded, repo, branch)
            if item is not None:
                loop_state.record_outcome(item, **outcome)
    except Exception as error:  # noqa: BLE001 - nothing that goes wrong here may stop a ship between merge and pin.
        print(loop_state.sanitize(f"could not record the outcome of {branch} on its item: {error}"), file=sys.stderr)


def item_number(repo: Path, branch: str) -> int | None:
    """Return the id of the item that holds the branch, or None when none does or the state can't be read: the id is
    only advice for the user, so it never stops a ship."""
    try:
        with items() as loaded:
            item = holder(loaded, repo, branch)
            return item["id"] if item is not None else None
    except Exception:  # noqa: BLE001 - a state that can't be read leaves the advice without an id.
        return None


def turned_down(repo: Path, branch: str) -> int | None:
    """Return the id of the branch's item when the separate review asked for changes at its head (N7), else None. A
    state that can't be read stops the ship with a ShipFailure, as in is_dismissed."""
    try:
        with items() as loaded:
            item = holder(loaded, repo, branch)
    except Exception as error:  # noqa: BLE001 - whatever stopped the read, the next step must not publish.
        raise ShipFailure(f"could not read the items ({error}); {NOTHING_PUBLISHED}") from error
    change = (item or {}).get("change") or {}
    gate = change.get("gate")
    asked = (isinstance(gate, dict) and gate.get("verdict") == "changes-required"
             and gate.get("head") == change.get("head"))
    return item["id"] if asked else None


def opened_at(repo: Path, branch: str, url: str) -> float | None:
    """Return when the pull request at `url` opened, in seconds since the epoch, as the item records it, or None when
    the item records another one or it can't be read: ship then counts from now, which only makes it wait longer."""
    try:
        with items() as loaded:
            item = holder(loaded, repo, branch)
        if item["pr"]["url"] != url:
            return None
        return datetime.fromisoformat(item["pr"]["opened_at"]).timestamp()
    except Exception:  # noqa: BLE001 - without an item or a date, the wait starts now.
        return None


def waits(repo: Path, branch: str, reason: str) -> None:
    """The pull request stays open for its checks or for GitHub (N6)."""
    record(repo, branch, state="waiting", reason=reason)


def pull_request_opened(repo: Path, branch: str, url: str) -> None:
    record(repo, branch, state="waiting", reason="pull-request-open", pr_state="OPEN", url=url)


def merged(repo: Path, branch: str, merge_commit: str, url: str | None) -> None:
    """The merge happened; the marketplace pin is still to come."""
    record(repo, branch, state="merged", reason="marketplace-not-updated", pr_state="MERGED", url=url,
           delivery={"merge_commit": merge_commit, "pinned": False, "upgraded": None})


def pinned(repo: Path, branch: str, kept_head: str | None) -> None:
    """The marketplace points at the merge commit. The item is done, unless commits came after the merged pull
    request: those haven't shipped, so the item waits again at the branch's new head (R1-11)."""
    if kept_head is None:
        record(repo, branch, state="done", reason="shipped", delivery={"pinned": True})
    else:
        record(repo, branch, state="waiting", reason="commit-changed", delivery={"pinned": True}, head=kept_head)


def pushed(repo: Path, branch: str, kept_head: str | None) -> None:
    """The branch is on origin and ship opens no pull request for it (H3). The item is done, unless commits came after
    the pushed one: those haven't been pushed, so the item waits again at the branch's new head (R1-11)."""
    if kept_head is None:
        record(repo, branch, state="done", reason="pushed")
    else:
        record(repo, branch, state="waiting", reason="commit-changed", head=kept_head)


def closed_unmerged(repo: Path, branch: str, url: str | None) -> None:
    """The pull request closed without a merge: the item is an open finding again, with its change left in place
    until the next load finds the ref gone (R1-2)."""
    record(repo, branch, state="open", reason=None, pr_state="CLOSED", url=url)
