"""The timer's unit files, and the texts about automatic reviews that `improve` and the SessionStart hook print."""

import json
import sys

from loop_sandbox import PLUGIN_ROOT, run

SERVICE, TIMER = "improvement-loop.service", "improvement-loop.timer"
WANTS_LINK = f"timers.target.wants/{TIMER}"
NO_TIMER_LISTED = ("Automatic reviews now need the timer: run improve timer on. To keep reviewing by hand, ask Claude "
                   "in a new session to set up the improvement loop again.")
NO_TIMER_HOOK = ("automatic reviews need the timer - run improve timer on, or, to keep reviewing by hand, ask Claude "
                 "in a new session to set up the improvement loop again")
PAUSED_HOOK = "automatic reviews are paused - run improve resume to start them"
SERVICE_TEXT = """\
[Unit]
Description=Improvement loop: automatic reviews

[Service]
Type=oneshot
ExecStart="{shim}" review --auto
Environment="PATH={path}"
{xdg_line}Nice=10
TimeoutStartSec=4h
OOMPolicy=continue
"""
TIMER_TEXT = """\
[Unit]
Description=Improvement loop: every 15 minutes

[Timer]
OnActiveSec=15min
OnUnitInactiveSec=15min

[Install]
WantedBy=timers.target
"""


def service_text(shim, path, xdg_state_home=None):
    """R3-22's service file, for values that are already quoted as a unit file needs."""
    xdg_line = f'Environment="XDG_STATE_HOME={xdg_state_home}"\n' if xdg_state_home else ""
    return SERVICE_TEXT.format(shim=shim, path=path, xdg_line=xdg_line)


def units_directory(sandbox):
    return sandbox.home / ".config" / "systemd" / "user"


def unit_files(sandbox):
    """Every file and link under the user's unit directory, by its path there."""
    units = units_directory(sandbox)
    return sorted(str(path.relative_to(units)) for path in units.rglob("*") if path.is_symlink() or path.is_file())


def leave_unit_files(sandbox, *names):
    """Put these of the timer's three files there, as an earlier `timer on` left them."""
    units = units_directory(sandbox)
    for name in names:
        path = units / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            continue
        if name == WANTS_LINK:
            path.symlink_to(units / TIMER)
        else:
            path.write_text("[Unit]\nDescription=An earlier one\n", encoding="utf-8")


def turn_timer_on(sandbox):
    leave_unit_files(sandbox, SERVICE, TIMER, WANTS_LINK)


def record_claude_directory(sandbox):
    """Leave `claude_dir` as install.py writes it for ~/.claude, so the no-timer text isn't due."""
    (sandbox.state / "claude_dir").write_text("\n", encoding="utf-8")


def start_session(sandbox, root=PLUGIN_ROOT, **env):
    """Run the SessionStart hook of the plugin at `root`, as Claude Code does."""
    payload = json.dumps({"session_id": "session-start", "source": "startup", "cwd": str(sandbox.root)})
    return run([sys.executable, "-B", str(root / "hooks" / "hook_start.py")], stdin=payload, cwd=sandbox.root,
               env=sandbox.env(**{"TZ": "UTC", "CLAUDE_PLUGIN_ROOT": str(root), **env}))


def message_of(result):
    """The message a session start printed, or "" for none."""
    return json.loads(result.stdout)["systemMessage"] if result.stdout.strip() else ""
