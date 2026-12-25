"""The reading and dismissing commands: `improve`, `improve show`, `improve dismiss` and `improve review --dry-run`.

Each one loads state through `loop.reconcile` or `loop.state`, which take the state lock only for local work. The
commands raise the loading errors (a newer schema, a file that doesn't parse, a value the config can't keep) for
`improve.main` to turn into an exit code.
"""

from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

from loop import (
    common, config as loop_config, listing, reconcile, runner, selection, state as loop_state, timer,
)

NO_ITEM = "improve: no item {number}"
EXIT_USAGE = 2
PAUSED_TEXT = "Paused: automatic reviews stop on this computer until improve resume. A review that is running finishes."
RESUMED_TEXT = "Resumed: the next timer run reviews again."
RESUMED_WITHOUT_TIMER = "Resumed. No timer is installed: run improve timer on, or review by hand with improve review."
RESUMED_ON_MACOS = "Resumed. Automatic reviews aren't available on macOS yet; review by hand with improve review."


def sweep_if_dismissed(state: Path) -> None:
    """Delete the refs of dismissed items when the run lock is free. The lock is taken only when a dismissed item still
    has a ref, so a plain listing or a dismissal with nothing to sweep never waits for a review (R1-17, R1-33)."""
    reconcile.sweep_if_free(state, "user")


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
        sweep_if_dismissed(state)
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
        sweep_if_dismissed(state)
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
    """List the sessions a review would cover, and why (R2-2), then what automatic reviews do (R3-3). Reads state and
    the transcripts; writes nothing but scan.json, and takes no lock. Refuses, as other commands do, a configuration
    or state this version can't use."""
    settings = require_configured(state)
    loop_state.read_document(state)
    now = time.time()
    found = selection.select(state, settings, now)
    if found.cache_problem:
        print(loop_state.sanitize(f"improve: couldn't save scan.json ({found.cache_problem}); "
                                  "the next run reads the transcripts again"), file=sys.stderr)
    print_text(listing.dry_run(found, runner.preview_line(state, now)))
    return 0


def require_installed(state: Path) -> None:
    """Raise ConfigError when the loop isn't installed, which only a missing config.toml means. A file that doesn't
    parse is another failure, which `improve review --auto` logs and reports itself (R3-5 step 3)."""
    if not (state / "config.toml").is_file():
        raise loop_config.ConfigError(loop_state.NOT_CONFIGURED)


def require_configured(state: Path) -> dict:
    """Return the configuration. Raises ConfigError when the loop isn't installed or its config can't be used."""
    settings = loop_config.load(state)
    if settings is None:
        raise loop_config.ConfigError(loop_state.NOT_CONFIGURED)
    return settings


# pause and resume (R3-24)


def rewrite_status(state: Path) -> None:
    """Write status.json again, so its `paused` follows the file. When that fails, the pause or resume has still
    happened: say so on stderr."""
    try:
        with loop_state.transaction(state) as loaded:
            reconcile.apply(loaded)
    except (loop_state.NewerStateError, loop_state.StateFileError, loop_config.ConfigError, OSError) as error:
        print(loop_state.sanitize(f"improve: couldn't update status.json: {error}"), file=sys.stderr)


def pause(state: Path) -> int:
    """Pause automatic reviews: write the pause file, unless there is one."""
    require_configured(state)
    path = state / "paused"
    if common.is_paused(state):
        since = common.paused_at(state)
        print(f"Already paused since {loop_state.local_time(since)}." if since else "Already paused.")
        return 0
    stamp = datetime.now(timezone.utc).isoformat()
    try:
        common.write_atomically(path, json.dumps({"at": stamp, "via": "terminal"}))
    except OSError as error:
        print(loop_state.sanitize(f"improve: couldn't pause: {error}"), file=sys.stderr)
        return 1
    rewrite_status(state)
    print(PAUSED_TEXT)
    return 0


def resume_text() -> str:
    if timer.is_on(timer.home_directory()):
        return RESUMED_TEXT
    return RESUMED_ON_MACOS if timer.is_macos() else RESUMED_WITHOUT_TIMER


def resume(state: Path) -> int:
    """Resume automatic reviews: delete the pause file, when there is one."""
    require_configured(state)
    if not common.is_paused(state):
        print("Not paused.")
        return 0
    try:
        (state / "paused").unlink()
    except OSError as error:
        print(loop_state.sanitize(f"improve: couldn't resume: {error}"), file=sys.stderr)
        return 1
    rewrite_status(state)
    print(resume_text())
    return 0
