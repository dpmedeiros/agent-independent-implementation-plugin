"""The timer: the systemd user units that run `improve review --auto`, and `improve timer on` and `improve timer off`
(R3-22, R3-23, R3-27).

The timer is on when its service file exists; nothing else records it. macOS has no timer yet. Tests run `systemctl`
through `IMPROVEMENT_LOOP_SYSTEMCTL`.
"""

import os
from pathlib import Path
import shlex
import subprocess
import sys
from typing import Mapping, NamedTuple

from loop import common, sessions, state as loop_state

SERVICE, TIMER = "improvement-loop.service", "improvement-loop.timer"
MANAGER_SECONDS = 30
NO_SYSTEMD_MESSAGE = ("This system has no systemd user manager. On WSL, set [boot] systemd=true in /etc/wsl.conf and "
                      "restart WSL, or run improve review yourself.")
NOT_ON_MACOS = "the timer isn't available on macOS yet; run improve review yourself."
NO_TERMINAL = "timer on asks you to confirm; run it in a terminal"
TIMER_ON = "Timer on. The first check runs in 15 minutes; improve timer off removes it."
TIMER_OFF = "Timer off. Reviews now run only when you run improve review."
NO_TIMER = "No timer is installed."
CONSENT = ("If you install the timer, every 15 minutes it starts a background Claude session to review each Claude "
           "Code session you have left for two hours whose repos got commits, at most 2 each time and 10 a day. "
           "Without the timer, reviews run only when you run improve review. Reviews use your tokens. Nothing is "
           "pushed until you run improve ship, unless you set a repo to ship = \"pr\".")
CONSENT_MACOS = ("Reviews run only when you run improve review; the timer isn't available on macOS yet. Reviews use "
                 "your tokens. Nothing is pushed until you run improve ship, unless you set a repo to "
                 "ship = \"pr\".")
NO_TIMER_LISTED = ("Automatic reviews now need the timer: run improve timer on. To keep reviewing by hand, ask Claude "
                   "in a new session to set up the improvement loop again.")
NO_TIMER_LISTED_MACOS = ("Automatic reviews aren't available on macOS yet. To keep reviewing by hand with improve "
                         "review, ask Claude in a new session to set up the improvement loop again.")
NO_TIMER_HOOK = ("automatic reviews need the timer - run improve timer on, or, to keep reviewing by hand, ask "
                 "Claude in a new session to set up the improvement loop again")
NO_TIMER_HOOK_MACOS = ("automatic reviews aren't available on macOS yet - to keep reviewing by hand, ask Claude in a "
                       "new session to set up the improvement loop again")
# The variables that move the credential folders a review may not read, which the service needs as the shell has them.
CONFIG_VARIABLES = ("GH_CONFIG_DIR", "XDG_CONFIG_HOME")
SERVICE_TEMPLATE = """\
[Unit]
Description=Improvement loop: automatic reviews

[Service]
Type=oneshot
ExecStart="{shim}" review --auto
Environment="PATH={path}"
{state_home}Nice=10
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


class UnitTextError(ValueError):
    """A value can't go into a unit file. The message names it."""


class Failure(NamedTuple):
    """Why the timer couldn't be turned on: the text, and the exit code."""

    text: str
    code: int


class Answer(NamedTuple):
    """What one `systemctl --user` call came to: its exit code (None when it didn't run or didn't answer), the first
    line of its stderr or else why it failed, and the first line of its stdout."""

    code: int | None
    reason: str
    state: str = ""


class Off(NamedTuple):
    """What turning the timer off left: what couldn't be deleted, and why the manager may still have it loaded."""

    undeleted: list[str]
    loaded: str | None


def is_macos() -> bool:
    return sys.platform == "darwin"


def consent_text() -> str:
    return CONSENT_MACOS if is_macos() else CONSENT


def home_directory() -> Path:
    return Path(os.environ.get("HOME") or Path.home())


def unit_paths(home: Path) -> list[Path]:
    """Return the service file's path, then the timer file's."""
    units = Path(home) / ".config" / "systemd" / "user"
    return [units / SERVICE, units / TIMER]


def wants_link(home: Path) -> Path:
    """Return the link that `systemctl enable` makes for the timer."""
    return unit_paths(home)[0].parent / "timers.target.wants" / TIMER


def is_on(home: Path) -> bool:
    """Tell whether the timer is on: its service file exists (R3-23)."""
    return unit_paths(home)[0].exists()


def no_timer_text(state: Path, hook: bool = False) -> str | None:
    """Return R3-25's no-timer text for `improve`, or for the SessionStart message with `hook`, or None when it isn't
    due. It is due while the loop is installed, `claude_dir` is missing and the service file doesn't exist."""
    if not (state / "config.toml").is_file() or (state / "claude_dir").exists() or is_on(home_directory()):
        return None
    texts = (NO_TIMER_HOOK, NO_TIMER_HOOK_MACOS) if hook else (NO_TIMER_LISTED, NO_TIMER_LISTED_MACOS)
    return texts[is_macos()]


# The unit files


def unit_quote(text: str, command: bool = False) -> str:
    """Return text as a unit file reads it between double quotes. Raises UnitTextError for text that isn't UTF-8, for a
    character below U+0020 or U+007F, and for `\\`, `"` and `'` in a command's path (`command`). `%` becomes `%%`, and
    in any other value `\\` becomes `\\\\` and `"` becomes `\\"`; `$` stays."""
    unholdable = "\\\"'" if command else ""
    if not is_utf8(text) or any(ord(character) < 0x20 or ord(character) == 0x7F or character in unholdable
                                for character in text):
        raise UnitTextError("a character a unit file can't hold")
    if not command:
        text = text.replace("\\", "\\\\").replace('"', '\\"')
    return text.replace("%", "%%")


def is_utf8(text: str) -> bool:
    """Tell whether text can be written as UTF-8. A byte of the environment that isn't UTF-8 is a lone surrogate."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def quoted(name: str, text: str, command: bool = False) -> str:
    try:
        return unit_quote(text, command)
    except UnitTextError:
        raise UnitTextError(f"{name} holds a character a unit file can't hold") from None


def service_text(shim: str, path: str, xdg_state_home: str | None, config_folders: Mapping[str, str] | None = None
                 ) -> str:
    """Return the service file's text. `config_folders` holds the values of the variables in CONFIG_VARIABLES that are
    set, which the service gets as the shell has them. Raises UnitTextError, naming the value, when one can't be
    held."""
    variables = {"XDG_STATE_HOME": xdg_state_home, **(config_folders or {})}
    lines = "".join(f'Environment="{name}={quoted(name, value)}"\n' for name, value in variables.items() if value)
    return SERVICE_TEMPLATE.format(shim=quoted("the improve command's path", shim, command=True),
                                   path=quoted("PATH", path), state_home=lines)


def timer_text() -> str:
    return TIMER_TEXT


def unit_files() -> list[tuple[Path, str]]:
    """Return each unit file's path and text for this environment: the shim, `$PATH`, `$XDG_STATE_HOME` and the
    variables in CONFIG_VARIABLES that are set. Raises UnitTextError."""
    config_folders = {name: os.environ[name] for name in CONFIG_VARIABLES if os.environ.get(name)}
    service = service_text(str(common.shim_path()), os.environ.get("PATH", ""), os.environ.get("XDG_STATE_HOME"),
                           config_folders)
    return list(zip(unit_paths(home_directory()), (service, timer_text())))


def describe(files: list[tuple[Path, str]]) -> str:
    """Return what `timer on` and the installer show before they ask: each file's path and text."""
    return "".join(f"{path}\n{text}\n" for path, text in files)


# systemctl


def systemctl(*arguments: str) -> Answer:
    """Run `systemctl --user` with the arguments, for at most MANAGER_SECONDS."""
    command = [*shlex.split(os.environ.get("IMPROVEMENT_LOOP_SYSTEMCTL", "systemctl")), "--user", *arguments]
    try:
        result = subprocess.run(command, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL,
                                timeout=MANAGER_SECONDS, check=False)
    except subprocess.TimeoutExpired:
        unit = "second" if MANAGER_SECONDS == 1 else "seconds"
        return Answer(None, f"ran out of time after {MANAGER_SECONDS} {unit}")
    except OSError as error:
        return Answer(None, str(error))
    errors, output = result.stderr.strip().splitlines(), result.stdout.strip().splitlines()
    return Answer(result.returncode, errors[0] if errors else f"exit status {result.returncode}",
                  output[0] if output else "")


def failed_text(arguments: str, answer: Answer) -> str:
    return f"systemctl --user {arguments} failed: {answer.reason}"


def has_manager() -> bool:
    """Tell whether a systemd user manager answers `show`."""
    return systemctl("show", "--property=Version").code == 0


# Turning it on


def write_units(files: list[tuple[Path, str]]) -> Failure | None:
    """Write the unit files, readable only by the user. When one can't be written, delete those already written."""
    written = []
    for path, text in files:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            common.write_atomically(path, text)
        except OSError as error:
            for earlier in written:
                earlier.unlink(missing_ok=True)
            return Failure(f"couldn't write {path}: {error}; nothing was enabled", 1)
        written.append(path)
    return None


def manager_failure() -> Failure | None:
    """Return the failure that says no systemd user manager answers, or None."""
    return None if has_manager() else Failure(NO_SYSTEMD_MESSAGE, 2)


def enable(files: list[tuple[Path, str]]) -> Failure | None:
    """Turn the timer on, once a manager has answered: write the files, reload and enable. When a step fails, no file is
    left to say the timer is on."""
    failure = write_units(files)
    if failure:
        return failure
    for arguments in (("daemon-reload",), ("enable", "--now", TIMER)):
        answer = systemctl(*arguments)
        if answer.code != 0:
            switch_off()
            return Failure(f"{failed_text(' '.join(arguments), answer)}; the timer isn't on", 1)
    return None


def complain(text: object) -> None:
    """Print an error line on stderr, with no control character of a path or of a command's output."""
    print(loop_state.sanitize(f"improve: {text}"), file=sys.stderr)


def timer_on(state: Path) -> int:
    """`improve timer on`: show the files and the consent text, ask, then enable the timer (R3-23, R3-27)."""
    if is_macos():
        print(f"improve: {NOT_ON_MACOS}", file=sys.stderr)
        return 2
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(f"improve: {NO_TERMINAL}", file=sys.stderr)
        return 2
    unavailable = manager_failure()
    if unavailable:
        complain(unavailable.text)
        return unavailable.code
    try:
        files = unit_files()
    except UnitTextError as error:
        complain(error)
        return 2
    print(loop_state.sanitize(f"improve timer on writes these files:\n\n{describe(files)}\n{consent_text()}\n"
                              f"Claude Code sessions are read from {sessions.claude_directory(state)}.\n", True))
    print("Install the timer? [y/N] ", end="", flush=True)
    if sys.stdin.readline().strip() != "y":
        print("\nCancelled; nothing was written.")
        return 0
    print()
    failure = enable(files)
    if failure:
        complain(failure.text)
        return failure.code
    print(TIMER_ON)
    return 0


# Turning it off


def switch_off() -> Off:
    """Disable the timer, delete its files and the link `enable` made, and reload the manager. When `disable` fails or
    doesn't answer, the files go anyway, and `is-active` says whether anything still runs: only `inactive` or `failed`
    says nothing does."""
    home = home_directory()
    disabled = systemctl("disable", "--now", TIMER)
    undeleted = []
    for path in (*unit_paths(home), wants_link(home)):
        try:
            path.unlink(missing_ok=True)
        except OSError as error:
            undeleted.append(f"couldn't delete {path}: {error}")
    if disabled.code != 0 and systemctl("is-active", TIMER).state not in ("inactive", "failed"):
        return Off(undeleted, disabled.reason)
    if not undeleted:
        systemctl("daemon-reload")
    return Off(undeleted, None)


def has_files() -> bool:
    """Tell whether any of the timer's three files, the link included, is there."""
    home = home_directory()
    return any(os.path.lexists(path) for path in (*unit_paths(home), wants_link(home)))


def timer_off(state: Path) -> int:
    """`improve timer off`. Return 0 when nothing of the timer is left, else 1."""
    if not has_files():
        print(NO_TIMER)
        return 0
    off = switch_off()
    for text in off.undeleted:
        complain(text)
    if off.undeleted:
        return 1
    print(TIMER_OFF)
    if off.loaded is not None:
        reason = failed_text(f"disable --now {TIMER}", Answer(1, off.loaded))
        complain(f"{reason}; its files are removed, so it reviews nothing")
        return 1
    return 0
