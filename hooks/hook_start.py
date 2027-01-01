"""SessionStart hook: record the plugin root, and tell the user how many items wait for them.

It reads status.json, which the loop writes, and prints a fixed-format line from its counts and warnings. It runs no
git or other program, reads no transcript and writes nothing but plugin_root, the empty file `queue` that replaces
0.4.1's directory and, in its own copy of the plugin, the `improve` launcher that 0.2.77 to 0.17.3 installed. It always exits 0. Without config.toml, or in a session a review started, it prints and writes
nothing. With a config but a Python older than 3.11, it says so instead of failing silently.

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
DIRECTORY_MISMATCH_MESSAGE = ("the loop reads sessions from another Claude Code directory than this one - to have this "
                              "one's reviewed, ask Claude in a new session that uses this CLAUDE_CONFIG_DIR to set up "
                              "the improvement loop again")
PAUSED_MESSAGE = "automatic reviews are paused - run improve resume to start them"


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


def plugins_directory(environment, state: Path) -> Path:
    """Return where a plugin root may be (R3-1): `plugins` in the directory `claude_dir` records, once the installer
    has written that file, else in Release 2's directory, this session's `$CLAUDE_CONFIG_DIR` or `~/.claude`."""
    from loop import common

    home = Path(environment.get("HOME") or Path.home()) / ".claude"
    if (state / "claude_dir").is_file():
        return (common.recorded_claude_directory(state) or home) / "plugins"
    config = environment.get("CLAUDE_CONFIG_DIR")
    return (Path(config) if config else home) / "plugins"


def directory_mismatch(environment, state: Path) -> bool:
    """Tell whether this session's Claude directory differs, after realpath, from the one the loop reads (R3-1). A
    `$CLAUDE_CONFIG_DIR` that isn't one absolute line is compared with nothing."""
    from loop import common, sessions

    value = environment.get("CLAUDE_CONFIG_DIR", "")
    if value and not common.is_one_absolute_path(value):
        return False
    own = Path(value) if value else Path(environment.get("HOME") or Path.home()) / ".claude"
    return os.path.realpath(own) != os.path.realpath(sessions.claude_directory(state))


def is_installed_plugin(root: Path, state: Path) -> bool:
    """Tell whether a plugin root is strictly inside Claude Code's plugins directory, so a checkout the user runs
    from, or a directory beside it, is never recorded as where the plugin is installed."""
    plugins = Path(os.path.realpath(plugins_directory(os.environ, state)))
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


def record_plugin_root(state: Path, common) -> None:
    """Write plugin_root atomically from this hook's own location, never `CLAUDE_PLUGIN_ROOT`, which a repo's settings
    might set (R3-1), when that is an installed plugin and plugin_root needs it."""
    named = str(PLUGIN_ROOT)
    path = state / "plugin_root"
    if not is_installed_plugin(PLUGIN_ROOT, state) or not should_record(path, PLUGIN_ROOT):
        return
    content = named + "\n"
    if not path.is_file() or path.read_text(encoding="utf-8") != content:
        common.write_atomically(path, content)


def replace_earlier_launcher(state: Path, common) -> None:
    """Replace the launcher that 0.2.77 to 0.17.3 installed with the new text, silently, when plugin_root names this
    hook's own folder (N14: the copy that is recorded acts). Takes no state lock: the rename is atomic. Creates nothing,
    and leaves any other file or link alone."""
    from loop import launcher

    try:
        recorded = (state / "plugin_root").read_text(encoding="utf-8").strip()
    except OSError:
        return
    if recorded and os.path.realpath(recorded) == str(PLUGIN_ROOT):
        launcher.replace_earlier_shim(common.shim_path(), state)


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
    counts = {"ready": 0, "repo": 0, "open": 0, "finding": 0, "expired": warning_count(status, "expired")}
    items = status.get("items")
    for item in items if isinstance(items, list) else []:
        label = item.get("label") if isinstance(item, dict) else None
        if label == "finding":
            counts["finding"] += 1
        # An earlier version labelled a waiting fix `approval`; a merged `fix` waits for nothing.
        elif label == "approval" or label == "fix" and item.get("state") == "waiting":
            waits_for = "repo" if item.get("repo_configured") is False else "ready"
            counts["open" if item.get("reason") == "pull-request-open" else waits_for] += 1
    return counts


def counts_message(counts: dict) -> str:
    """Return `Improvement loop: <counts> - run `improve` to see them` for the labels that need the user and the
    findings that expired (K18), or ""."""
    parts = []
    if counts["ready"]:
        parts.append(f"{counts['ready']} fix ready to ship" if counts["ready"] == 1
                     else f"{counts['ready']} fixes ready to ship")
    if counts["repo"]:
        parts.append(f"{counts['repo']} fix waits for a repo to be added" if counts["repo"] == 1
                     else f"{counts['repo']} fixes wait for a repo to be added")
    if counts["open"]:
        parts.append(f"{counts['open']} pull request" + ("" if counts["open"] == 1 else "s") + " open")
    if counts["finding"]:
        parts.append(f"{counts['finding']} finding" + ("" if counts["finding"] == 1 else "s"))
    if counts["expired"]:
        parts.append(f"{counts['expired']} finding expired" if counts["expired"] == 1
                     else f"{counts['expired']} findings expired")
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


def session_count(count: int, one: str, many: str) -> str:
    return f"{count} session {one}" if count == 1 else f"{count} sessions {many}"


def last_run_message(warnings: dict) -> str:
    """Return what the last run left (R3-25): the sessions that wait for a review, and those it couldn't read."""
    parts = []
    waiting, unreadable = warning_count(warnings, "waiting_sessions"), warning_count(warnings, "unreadable_sessions")
    if waiting:
        parts.append(session_count(waiting, "waits for a review", "wait for a review") + " - run improve")
    if unreadable:
        parts.append(session_count(unreadable, "couldn't be read", "couldn't be read"))
    return "; ".join(parts)


def message_parts(status: dict | None, state: Path, common) -> list:
    """Return the parts of the message, in order (R3-25): the status's, the last run's, the no-timer text and the
    pause. While paused, the pause stands in for the waiting sessions."""
    from loop import timer

    paused = common.is_paused(state)
    warnings = status.get("warnings") if status is not None and isinstance(status.get("warnings"), dict) else {}
    parts = [NO_STATUS_MESSAGE if status is None else status_message(status, state, common)]
    parts.append(last_run_message({**warnings, "waiting_sessions": 0} if paused else warnings))
    parts.append(timer.no_timer_text(state, hook=True) or "")
    parts.append(PAUSED_MESSAGE if paused else "")
    return parts


def attempt(record, *arguments) -> None:
    """Make one record and go on whatever happens: a record that can't be written never costs the user the message."""
    try:
        record(*arguments)
    except Exception:  # noqa: BLE001 - see above.
        pass


def run(state: Path) -> None:
    """Replace the queue, record the plugin root and print the message. Imports the loop only once it is known to be
    configured."""
    sys.path.insert(0, str(PLUGIN_ROOT))
    from loop import common

    common.drop_git_variables()
    attempt(common.replace_queue, state)  # 0.4.1's `queue/` becomes an empty file, which stops its hooks (R3-26).
    attempt(record_plugin_root, state, common)
    attempt(replace_earlier_launcher, state, common)
    parts = message_parts(read_status(state), state, common)
    if directory_mismatch(os.environ, state):
        parts.append(DIRECTORY_MISMATCH_MESSAGE)
    message = "; ".join(part for part in parts if part)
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
