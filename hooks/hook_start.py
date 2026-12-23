"""SessionStart hook: record the plugin root, and announce ready improvements, failed runs and skipped repos.

Ready improvements are the quarantine refs in the user repos; it never reads or runs git in a worker run directory.

It always exits 0. Without config.toml, or in a session the worker started, it prints and writes nothing. With a
config but a Python older than 3.11, it says so instead of failing silently.

Claude Code runs this hook for everyone who installs the plugin, under whatever `python3` is on PATH. So this file
must parse and run on Python 3.8, and it checks for config.toml with os and pathlib alone before importing the loop
package, whose tomllib needs Python 3.11.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
MINIMUM_PYTHON = (3, 11)


def state_directory() -> Path:
    """Resolve the loop's state directory the same way as loop.common.state_dir, without importing the loop."""
    xdg = os.environ.get("XDG_STATE_HOME", "")
    base = Path(xdg) if xdg else Path(os.environ.get("HOME") or Path.home()) / ".local" / "state"
    return base / "improvement-loop"


def interpreter_too_old() -> bool:
    """Tell whether this interpreter is older than the loop needs; checked before the loop package is imported."""
    return sys.version_info < MINIMUM_PYTHON


def old_interpreter_message() -> str:
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    return f"improvement loop needs Python 3.11+; hooks run Python {version}"


def record_plugin_root(state: Path, common) -> None:
    """Write plugin_root atomically, from CLAUDE_PLUGIN_ROOT when set, rewriting the file only when it changes."""
    content = (os.environ.get("CLAUDE_PLUGIN_ROOT") or str(PLUGIN_ROOT)) + "\n"
    path = state / "plugin_root"
    if not path.is_file() or path.read_text(encoding="utf-8") != content:
        common.write_atomically(path, content)


def status_message(ready: int, failed: int, skipped: int, state: Path, common) -> str:
    """Return the systemMessage text for ready branches, failed runs and skipped repos, or "" when all are zero."""
    parts = []
    if ready > 0:
        parts.append(f"{ready} improvement(s) ready — run `improve` to review and `improve ship` to ship")
    if failed > 0:
        parts.append(common.failed_runs_message(state, failed))
    if skipped > 0:
        parts.append(common.skipped_message(state, skipped))
    return "; ".join(parts)


def run(state: Path) -> None:
    """Record the plugin root and print the status. Imports the loop only once it is known to be configured."""
    sys.path.insert(0, str(PLUGIN_ROOT))
    from loop import common

    config = common.load_config()
    if config is None:
        return
    record_plugin_root(state, common)
    ready = sum(len(common.ready_branches(repo, state)) for repo in common.configured_repos(config))
    message = status_message(ready, common.failed_run_count(state), common.skipped_count(state), state, common)
    if message:
        print(json.dumps({"systemMessage": message}))


def main() -> int:
    if os.environ.get("IMPROVEMENT_LOOP_WORKER") == "1":
        return 0
    state = state_directory()
    if not (state / "config.toml").is_file():
        return 0
    if interpreter_too_old():
        print(json.dumps({"systemMessage": old_interpreter_message()}))
        return 0
    try:
        run(state)
    except Exception:  # noqa: BLE001 - the hook must never fail the session starting.
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
