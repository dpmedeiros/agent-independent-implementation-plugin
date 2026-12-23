"""What `improve ship` tells the items: it records each branch's outcome and asks whether the item was dismissed.

Ship holds the run lock for its whole run and takes the state lock only here, for one local change at a time, so a
dismissal made meanwhile gets through. A branch with no item records nothing. A failure to record is reported on
stderr and never stops the ship: the branch has already left the machine, and 0.2.81's cleanup must still run.
"""

from pathlib import Path
import sys

from loop import common, config as loop_config, state as loop_state

READ_ERRORS = (loop_state.NewerStateError, loop_state.StateFileError, loop_config.ConfigError, OSError)


class Dismissed(Exception):
    """The user dismissed the item while it shipped, so the steps that publish stop here."""


def holder(loaded: loop_state.Loaded, repo: Path, branch: str) -> dict | None:
    key = loop_config.repo_key(loaded.settings, str(repo))
    return loop_state.owner_of(loaded.document, key, branch)


def is_dismissed(repo: Path, branch: str) -> bool:
    """Tell whether the item that holds the branch is dismissed. A state that can't be read says no."""
    try:
        with loop_state.transaction(common.state_dir()) as loaded:
            item = holder(loaded, repo, branch)
            return item is not None and item["state"] == "dismissed"
    except READ_ERRORS:
        return False


def stop_if_dismissed(repo: Path, branch: str) -> None:
    if is_dismissed(repo, branch):
        raise Dismissed(f"{branch} was dismissed while it shipped")


def record(repo: Path, branch: str, **outcome) -> None:
    """Record an outcome on the item that holds the branch, if one does: see loop.state.record_outcome."""
    try:
        with loop_state.transaction(common.state_dir()) as loaded:
            item = holder(loaded, repo, branch)
            if item is not None:
                loop_state.record_outcome(item, **outcome)
    except READ_ERRORS as error:
        print(loop_state.sanitize(f"could not record the outcome of {branch} on its item: {error}"), file=sys.stderr)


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


def closed_unmerged(repo: Path, branch: str, url: str | None) -> None:
    """The pull request closed without a merge: the item is an open finding again, with its change left in place
    until the next load finds the ref gone (R1-2)."""
    record(repo, branch, state="open", reason=None, pr_state="CLOSED", url=url)
