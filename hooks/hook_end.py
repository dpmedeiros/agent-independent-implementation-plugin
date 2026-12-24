"""SessionEnd hook: queue an eligible session for the improvement loop and start the background worker.

It always exits 0 and prints nothing. Without config.toml it does nothing at all.

Claude Code runs this hook for everyone who installs the plugin, under whatever `python3` is on PATH. So this file
must parse and run on Python 3.8, and it checks for config.toml with os and pathlib alone before importing the loop
package, whose tomllib needs Python 3.11.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import traceback

sys.dont_write_bytecode = True
PLUGIN_ROOT = Path(__file__).resolve().parents[1]

MINIMUM_USER_TURNS = 2
SYSTEM_TEMP_DIRECTORIES = ("/tmp", "/private/tmp")
PRIVATE_DIRECTORY_MODE = 0o700
PRIVATE_FILE_MODE = 0o600


def state_directory() -> Path:
    """Resolve the loop's state directory the same way as loop.common.state_dir, without importing the loop."""
    xdg = os.environ.get("XDG_STATE_HOME", "")
    base = Path(xdg) if xdg else Path(os.environ.get("HOME") or Path.home()) / ".local" / "state"
    return base / "improvement-loop"


def read_payload(stream, common) -> dict | None:
    """Return the hook input when it is a JSON object with usable fields, else None."""
    try:
        payload = json.loads(stream.read())
    except ValueError:
        return None
    if not isinstance(payload, dict) or not common.is_safe_session_id(payload.get("session_id")):
        return None
    if not all(isinstance(payload.get(key), str) for key in ("transcript_path", "cwd")):
        return None
    return payload


def inside_temp_directory(cwd: str, scratchpad: object) -> bool:
    """Tell whether cwd resolves inside the scratchpad, the system temp directory, /tmp or /private/tmp."""
    roots = [tempfile.gettempdir(), *SYSTEM_TEMP_DIRECTORIES]
    if isinstance(scratchpad, str) and scratchpad:
        roots.append(scratchpad)
    resolved = Path(os.path.realpath(cwd))
    return any(resolved.is_relative_to(os.path.realpath(root)) for root in roots)


def should_skip(payload: dict, common) -> bool:
    if inside_temp_directory(payload["cwd"], payload.get("scratchpad_dir")):
        return True
    turns = common.count_user_turns(Path(payload["transcript_path"]), stop_at=MINIMUM_USER_TURNS)
    return turns < MINIMUM_USER_TURNS


def queue_session(state: Path, payload: dict, common) -> None:
    """Write queue/<session_id>.json atomically: a temp file the worker ignores, then a rename."""
    queue = common.make_private_directory(state / "queue")
    item = {
        "session_id": payload["session_id"],
        "transcript_path": payload["transcript_path"],
        "cwd": payload["cwd"],
        "reason": payload.get("reason"),
        "queued_at": datetime.now(timezone.utc).isoformat(),
    }
    target = queue / f"{payload['session_id']}.json"
    temporary = queue / f".{payload['session_id']}.json.tmp"
    temporary.write_text(json.dumps(item), encoding="utf-8")
    os.replace(temporary, target)


def start_worker() -> None:
    """Start the worker detached from this session, unless IMPROVEMENT_LOOP_SPAWN=0."""
    if os.environ.get("IMPROVEMENT_LOOP_SPAWN") == "0":
        return
    subprocess.Popen(
        [sys.executable, str(PLUGIN_ROOT / "loop" / "worker.py")],
        start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def log_error(state: Path) -> None:
    """Append the current exception to logs/hook_end.log, using only the standard library."""
    logs = state / "logs"
    if not logs.is_dir():
        logs.mkdir()
        logs.chmod(PRIVATE_DIRECTORY_MODE)
    descriptor = os.open(logs / "hook_end.log", os.O_WRONLY | os.O_APPEND | os.O_CREAT, PRIVATE_FILE_MODE)
    with os.fdopen(descriptor, "a", encoding="utf-8") as log:
        log.write(f"{datetime.now(timezone.utc).isoformat()}\n{traceback.format_exc()}\n")


def run(stream, state: Path) -> None:
    """Queue the session and start the worker. Imports the loop only once the loop is known to be configured."""
    sys.path.insert(0, str(PLUGIN_ROOT))
    from loop import common

    common.drop_git_variables()
    if common.load_config() is None:
        return
    payload = read_payload(stream, common)
    if payload is None or should_skip(payload, common):
        return
    queue_session(state, payload, common)
    start_worker()


def main() -> int:
    if os.environ.get("IMPROVEMENT_LOOP_WORKER") == "1":
        return 0
    state = state_directory()
    if not (state / "config.toml").is_file():
        return 0
    try:
        run(sys.stdin, state)
    except Exception:  # noqa: BLE001 - the hook must never block or fail the session ending.
        try:
            log_error(state)
        except Exception:  # noqa: BLE001 - logging is best effort.
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
