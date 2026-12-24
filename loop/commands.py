"""The reading and dismissing commands: `improve`, `improve show`, `improve dismiss` and `improve review --dry-run`.

Each one loads state through `loop.reconcile` or `loop.state`, which take the state lock only for local work. The
commands raise the loading errors (a newer schema, a file that doesn't parse, a value the config can't keep) for
`improve.main` to turn into an exit code.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

from loop import config as loop_config, listing, reconcile, selection, state as loop_state

NO_ITEM = "improve: no item {number}"
EXIT_USAGE = 2
WORKER = Path(__file__).resolve().parent / "worker.py"
PLUGIN_ROOT = Path(__file__).resolve().parents[1]


def start_worker_if_queued(state: Path) -> None:
    """Start the worker detached when sessions are queued, as the SessionEnd hook does, unless
    IMPROVEMENT_LOOP_SPAWN=0. Sessions that ended while the run lock was held are still waiting."""
    queue = state / "queue"
    if os.environ.get("IMPROVEMENT_LOOP_SPAWN") == "0" or not queue.is_dir() or not any(queue.glob("*.json")):
        return
    subprocess.Popen(
        [sys.executable, str(PLUGIN_ROOT / "loop" / "worker.py")],
        start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def sweep_and_start(state: Path) -> None:
    """Delete the refs of dismissed items when the run lock is free, then start the worker for queued sessions: the
    sweep may have turned a starting worker away. The run lock is taken only when a dismissed item still has a ref,
    so a plain listing or a dismissal with nothing to sweep never starts a review (R1-17, R1-33)."""
    if reconcile.sweep_if_free(state, "user") is not None:
        start_worker_if_queued(state)


def status_of(loaded: loop_state.Loaded) -> dict:
    return loaded.status if loaded.status is not None else loop_state.status_document(loaded)


def warn_if_published_unreadable(loaded: loop_state.Loaded) -> None:
    """Name published.json on stderr when it doesn't parse: nothing was reconciled, so the list may lack a prepared
    fix, and a first load shows "No items." (R1-39)."""
    if loaded.published_unreadable:
        print(loop_state.sanitize(f"improve: {loaded.state / 'published.json'} does not parse, so the list may be "
                                  "missing fixes; fix or move it away"), file=sys.stderr)


def list_items(state: Path, as_json: bool) -> int:
    loaded = reconcile.refresh(state)
    warn_if_published_unreadable(loaded)
    if loaded.dismissed_refs:
        sweep_and_start(state)
    status = status_of(loaded)
    print(json.dumps(status, indent=2) if as_json else listing.listing(loaded, status), end="\n" if as_json else "")
    return 0


def show_item(state: Path, number: int, as_json: bool) -> int:
    loaded = reconcile.refresh(state)
    warn_if_published_unreadable(loaded)
    item = loop_state.item_numbered(loaded.document, number)
    if item is None:
        print(NO_ITEM.format(number=number), file=sys.stderr)
        return EXIT_USAGE
    if as_json:
        print(json.dumps(item, indent=2))
        return 0
    repos = loop_config.repos(loaded.settings)
    print(listing.show(item, listing.repo_path_of(item, repos)), end="")
    return 0


def dismiss_item(state: Path, number: int, reason: str | None) -> int:
    """Move an item to `dismissed`, keep the reason as a reply, and delete its quarantine ref when no run holds the
    lock, as a listing does (R1-33). A run that holds it deletes the ref before it ends."""
    with loop_state.transaction(state) as loaded:
        reconcile.apply(loaded)
        item = loop_state.item_numbered(loaded.document, number)
        if item is None:
            warn_if_published_unreadable(loaded)
            print(NO_ITEM.format(number=number), file=sys.stderr)
            return EXIT_USAGE
        loop_state.dismiss(item, reason)
        pull_request = item.get("pr") if isinstance(item.get("pr"), dict) else {}
    message = f"dismissed #{number}"
    if pull_request.get("state") == "OPEN" and pull_request.get("url"):
        message += f"; its pull request is still open: {pull_request['url']}"
    print(loop_state.sanitize(message))
    if reconcile.has_dismissed_refs(state):
        sweep_and_start(state)
    return 0


def check_state(state: Path) -> None:
    """Load and reconcile state once, so `improve ship` stops before it runs anything when state can't be used, and
    every branch it ships already has its item."""
    with loop_state.transaction(state) as loaded:
        reconcile.apply(loaded)


def print_text(text: str) -> None:
    """Print text that may hold characters the terminal's encoding can't write, as `?`, so one odd file name can't stop
    the list."""
    encoding = sys.stdout.encoding or "utf-8"
    sys.stdout.write(text.encode(encoding, "replace").decode(encoding))


def dry_run(state: Path) -> int:
    """List the sessions a review would cover, and why (R2-2). Reads state and the transcripts; writes nothing but
    scan.json, and takes no lock. Refuses, as other commands do, a configuration or state this version can't use."""
    settings = loop_config.load(state)
    if settings is None:
        raise loop_config.ConfigError(loop_state.NOT_CONFIGURED)
    loop_state.read_document(state)
    found = selection.select(state, settings, time.time())
    if found.cache_problem:
        print(loop_state.sanitize(f"improve: couldn't save scan.json ({found.cache_problem}); "
                                  "the next run reads the transcripts again"), file=sys.stderr)
    print_text(listing.dry_run(found))
    return 0
