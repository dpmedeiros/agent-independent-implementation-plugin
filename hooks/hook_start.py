"""SessionStart hook: record the plugin root and the Claude directory, and tell the user how many items wait for them.

It reads status.json, which the loop writes, and prints a fixed-format line from its counts and warnings. It runs no
git, reads no transcript and writes nothing but plugin_root and claude_config_dir. It always exits 0. Without
config.toml, or in a session the worker started, it prints and writes nothing. With a config but a Python older
than 3.11, it says so instead of failing silently.

Claude Code runs this hook for everyone who installs the plugin, under whatever `python3` is on PATH. So this file
must parse and run on Python 3.8, and it checks for config.toml with os and pathlib alone before importing the loop
package, whose tomllib needs Python 3.11.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
MINIMUM_PYTHON = (3, 11)
MANIFEST = Path(".claude-plugin") / "plugin.json"
STATUS_SCHEMA = 1
NO_STATUS_MESSAGE = "run improve to see the loop's items"
UNREADABLE_MESSAGE = "can't read every configured repo - run `improve`"
UNREADABLE_CODE = "repo-unreadable"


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


# The plugin root


def claude_plugins_directory() -> Path:
    config = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(config) if config else Path(os.environ.get("HOME") or Path.home()) / ".claude"
    return base / "plugins"


def is_installed_plugin(root: Path) -> bool:
    """Tell whether a plugin root is strictly inside Claude Code's plugins directory, so a checkout the user runs
    from, or a directory beside it, is never recorded as where the plugin is installed."""
    plugins = Path(os.path.realpath(claude_plugins_directory()))
    resolved = Path(os.path.realpath(root))
    return resolved != plugins and plugins in resolved.parents


def manifest_version(root: Path):
    """Return a plugin's version from its .claude-plugin/plugin.json as a tuple of integers, or None."""
    try:
        text = json.loads((root / MANIFEST).read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError, RecursionError):
        return None
    numbers = re.findall(r"\d+", text) if isinstance(text, str) else []
    return tuple(int(number) for number in numbers) or None


def should_record(path: Path, candidate: Path) -> bool:
    """Tell whether plugin_root should name the candidate: it holds nothing usable, or names a folder that is gone
    or has a lower version."""
    try:
        recorded_text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return True
    if not recorded_text or not Path(recorded_text).is_dir():
        return True
    recorded, own = manifest_version(Path(recorded_text)), manifest_version(candidate)
    if recorded is None:
        return True
    return own is not None and recorded < own


def record_claude_directory(state: Path, common) -> None:
    """Write claude_config_dir atomically: `$CLAUDE_CONFIG_DIR` as this session saw it, or an empty line when it is
    unset or empty, which means `~/.claude`. A value that isn't an absolute path of one line is not written and the file
    stays as it was, so the selector never finds transcripts under a name it can't trust (R2-4)."""
    value = os.environ.get("CLAUDE_CONFIG_DIR", "")
    if value and not (os.path.isabs(value) and "\n" not in value and "\r" not in value and "\0" not in value):
        return
    common.write_atomically(state / "claude_config_dir", value + "\n")


def record_plugin_root(state: Path, common) -> None:
    """Write plugin_root atomically from CLAUDE_PLUGIN_ROOT, or this hook's own root, when that is an installed
    plugin and plugin_root needs it."""
    named = os.environ.get("CLAUDE_PLUGIN_ROOT") or str(PLUGIN_ROOT)
    path = state / "plugin_root"
    if not is_installed_plugin(Path(named)) or not should_record(path, Path(named)):
        return
    content = named + "\n"
    if not path.is_file() or path.read_text(encoding="utf-8") != content:
        common.write_atomically(path, content)


# The message


def read_status(state: Path):
    """Return status.json's document, or None when it is missing, unparseable, not an object or another schema."""
    try:
        document = json.loads((state / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(document, dict) or isinstance(document.get("schema"), bool):
        return None
    return document if document.get("schema") == STATUS_SCHEMA else None


def label_counts(status: dict) -> dict:
    counts = {"approval": 0, "finding": 0, "question": 0}
    items = status.get("items")
    for item in items if isinstance(items, list) else []:
        label = item.get("label") if isinstance(item, dict) else None
        if isinstance(label, str) and label in counts:
            counts[label] += 1
    return counts


def counts_message(counts: dict) -> str:
    """Return `Improvement loop: <counts> - run `improve` to see them` for the labels that need the user, or ""."""
    parts = []
    if counts["approval"]:
        parts.append(f"{counts['approval']} fix needs your OK" if counts["approval"] == 1
                     else f"{counts['approval']} fixes need your OK")
    if counts["finding"]:
        parts.append(f"{counts['finding']} finding" + ("" if counts["finding"] == 1 else "s"))
    if counts["question"]:
        parts.append(f"{counts['question']} question" + ("" if counts["question"] == 1 else "s"))
    return f"Improvement loop: {', '.join(parts)} - run `improve` to see them" if parts else ""


def warning_count(warnings: dict, name: str) -> int:
    value = warnings.get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def status_message(status: dict, state: Path, common) -> str:
    """Return the systemMessage text for a status document, or "" when nothing needs saying."""
    warnings = status.get("warnings") if isinstance(status.get("warnings"), dict) else {}
    parts = [counts_message(label_counts(status))]
    if warning_count(warnings, "failed_runs"):
        parts.append(common.failed_runs_message(state, warning_count(warnings, "failed_runs")))
    if warning_count(warnings, "skipped_repos"):
        parts.append(common.skipped_message(state, warning_count(warnings, "skipped_repos")))
    if UNREADABLE_CODE in (warnings.get("messages") if isinstance(warnings.get("messages"), list) else []):
        parts.append(UNREADABLE_MESSAGE)
    return "; ".join(part for part in parts if part)


def run(state: Path) -> None:
    """Record the plugin root and the Claude directory, and print the message. Imports the loop only once it is known to
    be configured."""
    sys.path.insert(0, str(PLUGIN_ROOT))
    from loop import common

    for record in (record_plugin_root, record_claude_directory):
        try:
            record(state, common)
        except Exception:  # noqa: BLE001 - a record that can't be written never costs the user the message.
            pass
    status = read_status(state)
    message = NO_STATUS_MESSAGE if status is None else status_message(status, state, common)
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
