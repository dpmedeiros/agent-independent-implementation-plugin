"""Acceptance tests for the timer: `improve timer on|off`, `install.py --timer` and `--uninstall`, and macOS (A40, A41,
A42 and A47 of docs/design/improvement-loop-redesign.md).

systemctl is always a stub (tests/loop_acceptance_support/stub_systemctl.py). Only `systemd-analyze verify`, which reads
files in a scratch directory, is the computer's own.
"""

from itertools import product
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, SUPPORT, patched_command, run, write_executable  # noqa: E402
from terminal import run_on_terminal  # noqa: E402
import timer_fixtures as timers  # noqa: E402
from timer_fixtures import SERVICE, TIMER, WANTS_LINK  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    IMPROVE, INSTALL, PLATFORM_FAKE, InstallTestCase, LoopCommandTestCase, directory_entries,
)
from test_loop_review_acceptance import CONTROL_TEXT, loop_module  # noqa: E402

SHOW = ["--user", "show", "--property=Version"]
RELOAD = ["--user", "daemon-reload"]
ENABLE = ["--user", "enable", "--now", TIMER]
DISABLE = ["--user", "disable", "--now", TIMER]
IS_ACTIVE = ["--user", "is-active", TIMER]
QUESTION = "Install the timer? [y/N] "
CONSENT = ("If you install the timer, every 15 minutes it starts a background Claude session to review each Claude "
           "Code session you have left for two hours whose repos got commits, at most 2 each time and 10 a day. "
           "Without the timer, reviews run only when you run improve review. Reviews use your tokens. Nothing is "
           "pushed until you run improve ship, unless you set a repo to ship = \"pr\".")
TIMER_ON = "Timer on. The first check runs in 15 minutes; improve timer off removes it."
TIMER_OFF = "Timer off. Reviews now run only when you run improve review."
NO_TIMER = "No timer is installed."
NO_SYSTEMD = ("This system has no systemd user manager. On WSL, set [boot] systemd=true in /etc/wsl.conf and restart "
              "WSL, or run improve review yourself.")
NO_TERMINAL = "improve: timer on asks you to confirm; run it in a terminal"
NOT_ON_MACOS = "improve: the timer isn't available on macOS yet; run improve review yourself."
STILL_LOADED = re.compile(r"improve: systemctl --user disable --now improvement-loop\.timer failed: .+; "
                          r"its files are removed, so it reviews nothing")
NOT_INSTALLED = re.compile(r"the loop is installed, but the timer isn't: .+; run improve timer on later")
NO_UNIT = {"exit": 1, "stderr": "Unit improvement-loop.timer does not exist\n"}
SILENT = {"sleep": 30}
SHORT_WAIT = {"loop.timer.MANAGER_SECONDS": 1}
REFUSED_RENAME = SUPPORT / "refused_rename"


def words(text):
    """The text on one line, so that a test doesn't depend on where a command wraps it."""
    return " ".join(text.split())


class UnitTextTests(unittest.TestCase):
    """A40."""

    def setUp(self):
        self.timer = loop_module(self, "loop.timer")

    def test_given_plain_values_when_the_units_are_written_then_their_text_is_exactly_the_designs(self):
        shim, path = "/home/you/.local/bin/improve", "/home/you/.local/bin:/usr/local/bin:/usr/bin:/bin"
        for state_home in ("/home/you/.local/state", None):
            with self.subTest(xdg_state_home=state_home):
                self.assertEqual(self.timer.service_text(shim, path, state_home),
                                 timers.service_text(shim, path, state_home))
        self.assertEqual(self.timer.timer_text(), timers.TIMER_TEXT)

    def test_given_special_characters_when_the_service_is_written_then_each_is_quoted_as_systemd_reads_it(self):
        # When
        text = self.timer.service_text("/home/a b/100%/$x/improve", '/a b:/50%:/q"uote:/back\\slash:/$HOME:/it\'s',
                                       '/st"ate\\%$')

        # Then
        self.assertEqual(text, timers.service_text(
            "/home/a b/100%%/$x/improve", '/a b:/50%%:/q\\"uote:/back\\\\slash:/$HOME:/it\'s', '/st\\"ate\\\\%%$'))

    def test_given_a_character_a_unit_file_cannot_hold_when_quoted_then_it_is_refused(self):
        refused = {"newline": ("/a\nExecStartPost=/bad", False), "tab": ("/a\tb", False), "escape": ("/a\x1bb", False),
                   "DEL": ("/a\x7fb", False), "newline in the command": ("/a\nb", True),
                   "backslash in the command": ("/a\\b", True), "double quote in the command": ('/a"b', True),
                   "single quote in the command": ("/a'b", True)}
        for label, (text, command) in refused.items():
            with self.subTest(refused=label), self.assertRaises(self.timer.UnitTextError):
                self.timer.unit_quote(text, command=command)

    def test_given_letters_outside_ascii_when_quoted_then_they_are_kept(self):
        self.assertIn("/home/zoë", self.timer.service_text("/home/zoë/improve", "/home/zoë/bin", None))

    @unittest.skipUnless(shutil.which("systemd-analyze"), "needs systemd-analyze")
    def test_given_awkward_paths_when_systemd_checks_the_units_then_both_pass(self):
        # Given a command whose path holds a space, a % and a $, and a PATH that holds " and \.
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name).resolve()
        shim = root / "a b 50% $x" / "improve"
        shim.parent.mkdir()
        write_executable(shim, "#!/bin/sh\nexit 0\n")
        texts = {SERVICE: self.timer.service_text(str(shim), '/usr/bin:/q"uote:/back\\slash', str(root / "state")),
                 TIMER: self.timer.timer_text()}
        for name, text in texts.items():
            (root / name).write_text(text, encoding="utf-8")

        # When
        result = subprocess.run(["systemd-analyze", "--user", "verify", *(str(root / name) for name in texts)],
                                capture_output=True, text=True, timeout=60, check=False)

        # Then
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(str(root), result.stderr)


class TimerChecks:
    """What the timer cases read, for a test case with a sandbox."""

    @property
    def improve_path(self):
        return self.sandbox.home / ".local" / "bin" / "improve"

    @property
    def units(self):
        return timers.units_directory(self.sandbox)

    def calls(self):
        return [call["argv"] for call in self.sandbox.systemctl_calls()]

    def files_at(self, argv):
        """The unit files that were there when the stub got this call."""
        found = [call["files"] for call in self.sandbox.systemctl_calls() if call["argv"] == argv]
        self.assertEqual(len(found), 1, f"{argv} in {self.calls()}")
        return found[0]

    def assertUnitFiles(self, *names):
        self.assertEqual(timers.unit_files(self.sandbox), sorted(names))

    def expected_service(self, path=None, state_home=True):
        return timers.service_text(self.improve_path, path or self.sandbox.bin,
                                   self.sandbox.state_home if state_home else None)

    def assertTimerInstalled(self):
        """Both files hold the design's text, readable only by the user, and the manager was told in order."""
        self.assertUnitFiles(SERVICE, TIMER, WANTS_LINK)
        for name, text in ((SERVICE, self.expected_service()), (TIMER, timers.TIMER_TEXT)):
            self.assertEqual((self.units / name).read_text(encoding="utf-8"), text)
            self.assertEqual((self.units / name).stat().st_mode & 0o777, 0o600, name)
        self.assertEqual(self.calls(), [SHOW, RELOAD, ENABLE])
        self.assertEqual(self.files_at(SHOW), [])
        self.assertEqual(self.files_at(RELOAD), [SERVICE, TIMER])


class TimerCommandTestCase(TimerChecks, LoopCommandTestCase):
    def setUp(self):
        super().setUp()
        self.new_world()

    def new_world(self):
        self.sandbox = self.new_sandbox()
        self.enable_loop()
        timers.record_claude_directory(self.sandbox)

    def environment(self, systemctl=None, **env):
        # No XDG_CONFIG_HOME, which `timer on` writes into the service when it is set (K26 of Release 4.3).
        return self.sandbox.env(**{"TZ": "UTC", "STUB_SYSTEMCTL": json.dumps(systemctl or {}), "XDG_CONFIG_HOME": "",
                                   **env})

    def command(self, *arguments, patches=None):
        if patches:
            return patched_command(patches, IMPROVE, *arguments)
        return [sys.executable, str(PLUGIN_ROOT / IMPROVE), *arguments]

    def timer_on(self, typed="y\n", systemctl=None, patches=None, stdout_is_terminal=True, **env):
        result = run_on_terminal(self.command("timer", "on", patches=patches), self.environment(systemctl, **env),
                                 self.sandbox.root, typed, stdout_is_terminal)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def timer_off(self, systemctl=None, patches=None, **env):
        result = run(self.command("timer", "off", patches=patches), env=self.environment(systemctl, **env),
                            cwd=self.sandbox.root)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def assertEnded(self, result, code, stderr=""):
        """The command exited with the code and said exactly this on stderr."""
        self.assertEqual((result.returncode, result.stderr.strip()), (code, stderr), result.stdout)


class TimerOnTests(TimerCommandTestCase):
    """A41, `timer on`."""

    def test_given_no_user_manager_when_turned_on_then_the_wsl_message_is_printed_and_nothing_is_written(self):
        cases = {"show fails": {"systemctl": {"show": {"exit": 1, "stderr": "Failed to connect to bus\n"}}},
                 "show doesn't answer": {"systemctl": {"show": SILENT}, "patches": SHORT_WAIT},
                 "no systemctl": {"IMPROVEMENT_LOOP_SYSTEMCTL": "/nonexistent/systemctl"}}
        for label, options in cases.items():
            with self.subTest(label):
                # Given
                self.new_world()

                # When
                result = self.timer_on(**options)

                # Then
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(words(result.stderr).removeprefix("improve: "), NO_SYSTEMD)
                self.assertNotIn(QUESTION.strip(), result.stdout)
                self.assertUnitFiles()
                self.assertIn(self.calls(), ([SHOW], []))

    def test_given_no_terminal_when_turned_on_then_it_refuses_and_writes_nothing(self):
        for label in ("stdin is a pipe", "stdout is a pipe"):
            with self.subTest(label):
                # Given
                self.new_world()

                # When
                if label == "stdin is a pipe":
                    result = run(self.command("timer", "on"), env=self.environment(), cwd=self.sandbox.root,
                                        stdin="y\n")
                else:
                    result = self.timer_on(stdout_is_terminal=False)

                # Then
                self.assertEnded(result, 2, NO_TERMINAL)
                self.assertUnitFiles()
                self.assertNotIn(ENABLE, self.calls())

    def test_given_any_answer_but_y_when_asked_then_nothing_is_written(self):
        for answer in ("n", ""):
            with self.subTest(answer=answer):
                # Given
                self.new_world()

                # When
                result = self.timer_on(f"{answer}\n")

                # Then
                self.assertEnded(result, 0)
                self.assertTrue(result.stdout.rstrip().endswith("Cancelled; nothing was written."), result.stdout)
                self.assertUnitFiles()
                self.assertEqual(self.calls(), [SHOW])

    def test_given_yes_when_asked_then_the_files_shown_are_written_and_the_timer_is_enabled(self):
        # When
        result = self.timer_on()

        # Then
        self.assertEnded(result, 0)
        shown, answered = result.stdout.split(QUESTION)
        listing = (f"improve timer on writes these files:\n\n{self.units / SERVICE}\n{self.expected_service()}\n"
                   f"{self.units / TIMER}\n{timers.TIMER_TEXT}\n")
        self.assertEqual(shown[:len(listing)], listing)
        self.assertEqual(words(shown[len(listing):]),
                         f"{CONSENT} Claude Code sessions are read from {self.sandbox.home / '.claude'}.")
        self.assertEqual(answered.strip(), TIMER_ON)
        self.assertTimerInstalled()

    def test_given_a_recorded_directory_with_control_characters_when_turned_on_then_home_is_shown_plainly(self):
        """A22."""
        for control in ("\x1b[2K", "\x7f", "\t"):
            with self.subTest(ascii(control)):
                # Given
                self.new_world()
                (self.sandbox.state / "claude_dir").write_text(f"/work{control}/claude\n", encoding="utf-8")

                # When
                result = self.timer_on("n\n")

                # Then
                self.assertEnded(result, 0)
                self.assertIn(f"Claude Code sessions are read from {self.sandbox.home / '.claude'}.",
                              words(result.stdout))
                self.assertIsNone(CONTROL_TEXT.search(result.stdout + result.stderr), ascii(result.stdout))

    def test_given_a_home_with_control_characters_when_turned_on_then_none_is_printed(self):
        """A22. A unit file can't hold the first, so that one is refused before anything is shown."""
        for name in ("ho\x1b[2Kme", "ho\x9bme"):
            with self.subTest(home=ascii(name)):
                # Given
                self.new_world()
                home = self.sandbox.root / name
                home.mkdir()

                # When
                result = self.timer_on("n\n", HOME=str(home))

                # Then
                self.assertIsNone(CONTROL_TEXT.search(result.stdout + result.stderr), ascii(result.stdout))
                self.assertNotEqual(result.stdout + result.stderr, "")

    def test_given_the_recorded_claude_directory_when_asked_then_it_is_the_one_shown(self):
        # Given
        recorded = self.sandbox.root / "other-claude"
        (self.sandbox.state / "claude_dir").write_text(f"{recorded}\n", encoding="utf-8")

        # When
        result = self.timer_on("n\n", CLAUDE_CONFIG_DIR=str(self.sandbox.root / "of-this-shell"))

        # Then
        self.assertIn(f"Claude Code sessions are read from {recorded}.", words(result.stdout))

    def test_given_no_state_home_variable_when_turned_on_then_the_service_sets_none(self):
        # Given the loop configured under ~/.local/state.
        default = self.sandbox.home / ".local" / "state"
        shutil.copytree(self.sandbox.state_home, default)

        # When
        result = self.timer_on(XDG_STATE_HOME="")

        # Then
        self.assertEnded(result, 0)
        self.assertEqual((self.units / SERVICE).read_text(encoding="utf-8"), self.expected_service(state_home=False))

    def test_given_moved_credential_folders_when_turned_on_then_the_service_has_both_variables(self):
        """R4-A85, K26: a run the timer starts denies the same files as one by hand. Each is quoted as PATH is."""
        # Given
        moved = {"GH_CONFIG_DIR": f"{self.sandbox.root}/gh 50%", "XDG_CONFIG_HOME": f"{self.sandbox.root}/config"}
        lines = {f'Environment="GH_CONFIG_DIR={self.sandbox.root}/gh 50%%"',
                 f'Environment="XDG_CONFIG_HOME={self.sandbox.root}/config"'}

        # When
        result = self.timer_on(**moved)

        # Then the service is the usual one with these two lines besides its other variables, and it was shown whole
        self.assertEnded(result, 0)
        text = (self.units / SERVICE).read_text(encoding="utf-8")
        self.assertIn(text, result.stdout)
        added = [line for line in text.splitlines() if line in lines]
        self.assertEqual(set(added), lines)
        self.assertEqual("".join(line for line in text.splitlines(True) if line.strip() not in lines),
                         self.expected_service())
        self.assertGreater(text.index(added[0]), text.index("[Service]"))

    def test_given_a_credential_folder_no_unit_file_can_hold_when_turned_on_then_it_refuses_and_writes_nothing(self):
        """R4-A85, K26: as for XDG_STATE_HOME."""
        values = {"a newline": "/config\nNice=5", "a byte that isn't UTF-8": os.fsdecode(b"/config-\xff")}
        for name, kind in product(("GH_CONFIG_DIR", "XDG_CONFIG_HOME"), values):
            with self.subTest(variable=name, value=kind):
                # Given
                self.new_world()

                # When
                result = self.timer_on(**{name: values[kind]})

                # Then
                self.assertEnded(result, 2, f"improve: {name} holds a character a unit file can't hold")
                self.assertUnitFiles()
                self.assertNotIn(ENABLE, self.calls())

    def test_given_errors_with_control_characters_when_switched_or_installed_then_none_is_printed(self):
        """As every other line the loop prints, through state.sanitize."""
        broken = {"exit": 1, "stderr": "It \x1b[31mbroke\x07 \u202ehere\n"}
        cases = {"timer on": (lambda: self.timer_on(systemctl={"enable": broken}), 1),
                 "timer off": (lambda: self.timer_off(systemctl={"disable": broken, "is-active": broken}), 1)}
        for name, (command, code) in cases.items():
            with self.subTest(command=name):
                # Given
                self.new_world()
                if name == "timer off":
                    timers.leave_unit_files(self.sandbox, SERVICE, TIMER)

                # When
                result = command()

                # Then
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertIn("It [31mbroke here", result.stderr)
                self.assertIsNone(CONTROL_TEXT.search(result.stderr), ascii(result.stderr))

    def test_given_an_earlier_timer_when_turned_on_again_then_its_files_are_rewritten_for_the_user_alone(self):
        # Given
        timers.leave_unit_files(self.sandbox, SERVICE, TIMER)
        for name in (SERVICE, TIMER):
            (self.units / name).chmod(0o644)

        # When
        result = self.timer_on()

        # Then
        self.assertEnded(result, 0)
        self.assertEqual((self.units / SERVICE).read_text(encoding="utf-8"), self.expected_service())
        self.assertEqual((self.units / TIMER).read_text(encoding="utf-8"), timers.TIMER_TEXT)
        self.assertEqual([(self.units / name).stat().st_mode & 0o777 for name in (SERVICE, TIMER)], [0o600, 0o600])

    def test_given_a_systemctl_step_that_fails_when_turned_on_then_no_file_says_the_timer_is_on(self):
        for step, arguments in {"daemon-reload": "daemon-reload", "enable": f"enable --now {TIMER}"}.items():
            with self.subTest(failing=step):
                # Given
                self.new_world()

                # When
                result = self.timer_on(systemctl={step: {"exit": 1, "stderr": "It broke\nand more\n"}})

                # Then
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"improve: systemctl --user {arguments} failed: It broke; the timer isn't on",
                              result.stderr.splitlines())
                self.assertNotIn("Timer on.", result.stdout)
                self.assertUnitFiles()
                self.assertIn(DISABLE, self.calls())

    def test_given_a_file_that_cannot_be_written_when_turned_on_then_neither_file_is_left(self):
        for name in (SERVICE, TIMER):
            with self.subTest(refused=name):
                # Given
                self.new_world()
                path = self.units / name

                # When
                result = self.timer_on(PYTHONPATH=str(REFUSED_RENAME), STUB_REFUSED_FILE=str(path))

                # Then
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertRegex(result.stderr.strip(), rf"^improve: couldn't write {re.escape(str(path))}: "
                                                        r".*No space left on device.*; nothing was enabled$")
                self.assertNotIn("Timer on.", result.stdout)
                self.assertUnitFiles()
                self.assertEqual(self.calls(), [SHOW])

    def test_given_a_value_a_unit_file_cannot_hold_when_turned_on_then_it_names_the_value_and_writes_nothing(self):
        control_path = f"{self.sandbox.bin}:/x\x01y"
        state_home, quoted_home = self.sandbox.root / "state\x01home", self.sandbox.root / "it's home"
        shutil.copytree(self.sandbox.state_home, state_home)
        quoted_home.mkdir()
        cases = {"PATH": {"PATH": control_path}, "XDG_STATE_HOME": {"XDG_STATE_HOME": str(state_home)},
                 "the improve command's path": {"HOME": str(quoted_home)}}
        for name, env in cases.items():
            with self.subTest(value=name):
                # When
                result = self.timer_on(**env)

                # Then
                self.assertEnded(result, 2, f"improve: {name} holds a character a unit file can't hold")
                self.assertUnitFiles()
                self.assertFalse((quoted_home / ".config").exists())
                self.assertNotIn(ENABLE, self.calls())


class TimerOffTests(TimerCommandTestCase):
    """A41, `timer off`."""

    def test_given_a_timer_when_turned_off_then_it_is_disabled_before_its_files_are_deleted(self):
        # Given
        timers.turn_timer_on(self.sandbox)

        # When
        result = self.timer_off()

        # Then
        self.assertEnded(result, 0)
        self.assertEqual(result.stdout.splitlines(), [TIMER_OFF])
        self.assertUnitFiles()
        self.assertEqual(self.calls(), [DISABLE, RELOAD])
        self.assertEqual(self.files_at(DISABLE), sorted([SERVICE, TIMER, WANTS_LINK]))
        self.assertEqual(self.files_at(RELOAD), [])

    def test_given_a_disable_that_fails_when_turned_off_then_the_files_go_and_what_still_runs_decides_the_exit(self):
        answers = {"inactive": ({"stdout": "inactive\n", "exit": 3}, 0),
                   "failed": ({"stdout": "failed\n", "exit": 3}, 0),
                   "active": ({"stdout": "active\n"}, 1), "activating": ({"stdout": "activating\n", "exit": 3}, 1),
                   "is-active fails": ({"exit": 1, "stderr": "Failed to connect to bus\n"}, 1),
                   "is-active doesn't answer": (SILENT, 1)}
        broken = {"exit": 1, "stderr": "Failed to connect to bus\n"}
        for label, (answer, code) in answers.items():
            with self.subTest(label):
                # Given
                self.new_world()
                timers.turn_timer_on(self.sandbox)

                # When
                result = self.timer_off({"disable": broken, "is-active": answer}, SHORT_WAIT)

                # Then
                self.assertOffWith(result, code)

    def test_given_a_disable_that_does_not_answer_when_turned_off_then_the_files_go_anyway(self):
        for state, code in {"inactive": 0, "active": 1}.items():
            with self.subTest(is_active=state):
                # Given
                self.new_world()
                timers.turn_timer_on(self.sandbox)

                # When
                result = self.timer_off({"disable": SILENT, "is-active": {"stdout": f"{state}\n"}}, SHORT_WAIT)

                # Then
                self.assertOffWith(result, code)

    def assertOffWith(self, result, code):
        """The three files went before is-active was asked, and the still-loaded line is there only with exit 1."""
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines(), [TIMER_OFF])
        if code:
            self.assertRegex(result.stderr.strip(), rf"^{STILL_LOADED.pattern}$")
        else:
            self.assertEqual(result.stderr, "")
        self.assertUnitFiles()
        self.assertEqual(self.files_at(IS_ACTIVE), [])

    def test_given_one_leftover_file_when_turned_off_then_it_is_deleted_and_the_exit_is_0(self):
        for name in (SERVICE, TIMER, WANTS_LINK):
            with self.subTest(left=name):
                # Given a manager that no longer knows the timer.
                self.new_world()
                timers.leave_unit_files(self.sandbox, name)

                # When
                result = self.timer_off({"disable": NO_UNIT, "is-active": {"stdout": "inactive\n", "exit": 4}})

                # Then
                self.assertOffWith(result, 0)

    def test_given_no_timer_when_turned_off_then_it_says_so_and_runs_no_systemctl(self):
        # When
        result = self.timer_off({"disable": NO_UNIT})

        # Then
        self.assertEnded(result, 0)
        self.assertEqual(result.stdout.splitlines(), [NO_TIMER])
        self.assertEqual(self.calls(), [])

    def test_given_a_file_that_cannot_be_deleted_when_turned_off_then_it_is_named_and_the_exit_is_1(self):
        # Given a folder where the timer file belongs.
        timers.leave_unit_files(self.sandbox, SERVICE)
        blocked = self.units / TIMER
        (blocked / "inside").mkdir(parents=True)

        # When
        result = self.timer_off()

        # Then
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stderr, rf"(?m)^improve: couldn't delete {re.escape(str(blocked))}: .+$")


class InstallTimerTests(TimerChecks, InstallTestCase):
    """A42."""

    def setUp(self):
        super().setUp()
        self.arguments = self.install_arguments()

    def setup_install(self, *extra, typed=None, systemctl=None):
        """Run the installer with one answer waiting, or none."""
        result = self.run_command(INSTALL, self.arguments + list(extra), stdin=typed,
                                  env=self.sandbox.env(STUB_SYSTEMCTL=json.dumps(systemctl or {}), XDG_CONFIG_HOME=""))
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def uninstall(self, systemctl=None, *extra):
        self.sandbox.systemctl_log.unlink(missing_ok=True)
        return self.run_command(INSTALL, ["--uninstall", *extra],
                                env=self.sandbox.env(STUB_SYSTEMCTL=json.dumps(systemctl or {})))

    def test_given_the_timer_option_when_installed_then_one_consent_covers_the_unit_files(self):
        for label, extra, typed in (("asked", (), "y\n"), ("--yes", ("--yes",), None)):
            with self.subTest(label):
                # Given
                self.assertSucceeded(self.uninstall())
                self.sandbox.systemctl_log.unlink(missing_ok=True)

                # When
                result = self.setup_install("--timer", *extra, typed=typed)

                # Then
                self.assertSucceeded(result)
                before_writing = result.stdout.split("Proceed?")[0] if typed else result.stdout.split("written:")[0]
                for name in (SERVICE, TIMER):
                    self.assertIn(str(self.units / name), before_writing)
                self.assertIn(CONSENT, words(before_writing))
                self.assertNotIn(QUESTION.strip(), result.stdout)
                self.assertIn(TIMER_ON, result.stdout)
                self.assertTimerInstalled()

    def test_given_no_when_asked_then_neither_the_loop_nor_the_timer_is_installed(self):
        # When
        result = self.setup_install("--timer", typed="n\n")

        # Then
        self.assertIn("Proceed?", result.stdout)
        self.assertIn(str(self.units / SERVICE), result.stdout)
        self.assertNothingInstalled()
        self.assertUnitFiles()
        self.assertNotIn(ENABLE, self.calls())

    def test_given_no_timer_option_when_installed_then_no_unit_file_is_listed_or_written(self):
        # When
        result = self.setup_install("--yes")

        # Then
        self.assertSucceeded(result)
        self.assertNotIn(SERVICE, result.stdout)
        self.assertUnitFiles()
        self.assertEqual(self.calls(), [])

    def test_given_a_failing_manager_when_installed_then_the_loop_stays_and_the_exit_is_1(self):
        for step in ("show", "daemon-reload", "enable"):
            with self.subTest(failing=step):
                # Given
                self.uninstall()

                # When
                result = self.setup_install("--timer", "--yes", systemctl={step: {"exit": 1, "stderr": "It broke\n"}})

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertRegex(words(result.stdout + result.stderr), NOT_INSTALLED)
                self.assertNotIn(TIMER_ON, result.stdout)
                self.assertTrue((self.sandbox.state / "config.toml").is_file())
                self.assertTrue(self.shim.is_file())
                self.assertUnitFiles()

    def test_given_a_timer_when_uninstalled_then_the_timer_and_the_loop_go_even_when_disable_fails(self):
        cases = {"disable works": ({}, 0),
                 "nothing still runs": ({"disable": NO_UNIT, "is-active": {"stdout": "inactive\n", "exit": 3}}, 0),
                 "the manager is broken": ({"disable": {"exit": 1, "stderr": "It broke\n"},
                                            "is-active": {"exit": 1}}, 1)}
        for label, (systemctl, code) in cases.items():
            with self.subTest(label):
                # Given
                self.assertSucceeded(self.setup_install("--yes"))
                timers.turn_timer_on(self.sandbox)

                # When
                result = self.uninstall(systemctl)

                # Then
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertIn(TIMER_OFF, result.stdout)
                self.assertEqual(bool(STILL_LOADED.search(result.stderr)), code == 1, result.stderr)
                self.assertEqual(self.calls()[0], DISABLE)
                self.assertUnitFiles()
                self.assertNothingInstalled()

    def test_given_no_timer_and_a_failing_disable_when_uninstalled_then_no_systemctl_runs(self):
        # Given
        self.assertSucceeded(self.setup_install("--yes"))

        # When
        result = self.uninstall({"disable": NO_UNIT})

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.calls(), [])
        self.assertNothingInstalled()


class NoTimerOnMacTests(TimerCommandTestCase):
    """A47."""

    LISTED = ("Automatic reviews aren't available on macOS yet. To keep reviewing by hand with improve review, ask "
              "Claude in a new session to set up the improvement loop again.")
    HOOK = ("automatic reviews aren't available on macOS yet - to keep reviewing by hand, ask Claude in a new session "
            "to set up the improvement loop again")
    CONSENT = ("Reviews run only when you run improve review; the timer isn't available on macOS yet. Reviews use your "
               "tokens. Nothing is pushed until you run improve ship, unless you set a repo to ship = \"pr\".")

    def environment(self, systemctl=None, **env):
        return super().environment(systemctl, PYTHONPATH=str(PLATFORM_FAKE), FAKE_PLATFORM="darwin", **env)

    def improve(self, *arguments):
        result = self.run_command(IMPROVE, arguments, env=self.environment())
        self.assertSucceeded(result)
        return result.stdout

    def test_given_macos_when_the_timer_is_asked_for_then_it_refuses_and_writes_nothing(self):
        # When / Then
        self.assertEnded(self.timer_on(), 2, NOT_ON_MACOS)
        self.assertUnitFiles()
        self.assertEqual(self.calls(), [])

    def test_given_macos_when_installed_with_the_timer_then_it_refuses_and_without_it_names_only_manual_reviews(self):
        # Given
        self.sandbox = self.new_sandbox()
        repo = fixtures.create_plugin_repo(self.sandbox)
        marketplace = fixtures.create_marketplace(self.sandbox, [
            fixtures.marketplace_entry(repo.name, f"https://github.com/{fixtures.OWNER}/{repo.name}.git")])
        arguments = ["--repos", str(repo), "--marketplace", str(marketplace), "--yes"]
        before = directory_entries(self.sandbox.home, self.sandbox.state_home)

        # When
        refused = self.run_command(INSTALL, [*arguments, "--timer"], env=self.environment())

        # Then
        self.assertEqual((refused.returncode, refused.stderr.strip()), (2, NOT_ON_MACOS))
        self.assertEqual(directory_entries(self.sandbox.home, self.sandbox.state_home), before)
        self.assertEqual(self.calls(), [])

        # When
        installed = self.run_command(INSTALL, arguments, env=self.environment())

        # Then
        self.assertSucceeded(installed)
        self.assertIn(self.CONSENT, words(installed.stdout))
        self.assertNotIn("timer on", installed.stdout)
        self.assertUnitFiles()

    def test_given_macos_after_the_upgrade_when_listed_or_started_then_no_text_names_timer_on(self):
        # Given
        (self.sandbox.state / "claude_dir").unlink()

        # When
        listed = self.improve()
        started = timers.start_session(self.sandbox, PYTHONPATH=str(PLATFORM_FAKE), FAKE_PLATFORM="darwin")

        # Then
        self.assertIn(self.LISTED, listed.splitlines())
        self.assertIn(self.HOOK, timers.message_of(started))
        self.assertNotIn("timer on", listed + started.stdout)

    def test_given_macos_when_previewed_then_the_last_line_says_reviews_run_by_hand(self):
        # Given
        text = (self.sandbox.state / "config.toml").read_text(encoding="utf-8")
        (self.sandbox.state / "config.toml").write_text(f'installed_at = "2026-01-01T00:00:00+00:00"\n{text}',
                                                        encoding="utf-8")

        # When / Then
        self.assertEqual(self.improve("review", "--dry-run").splitlines()[-1],
                         "Automatic reviews aren't available on macOS yet: run improve review to review these.")

    def test_given_macos_when_resumed_then_it_names_only_manual_reviews(self):
        # Given
        self.improve("pause")

        # When / Then
        self.assertEqual(self.improve("resume").splitlines(),
                         ["Resumed. Automatic reviews aren't available on macOS yet; review by hand with improve "
                          "review."])

    def test_given_macos_when_help_is_shown_then_the_timers_entry_ends_with_linux_only(self):
        # When
        shown = words(self.improve("--help"))

        # Then
        self.assertIn("improve timer on|off Install or remove the background timer", shown)
        entry = shown.split("improve timer on|off ", 1)[1].split(" improve help ", 1)[0]
        self.assertTrue(entry.endswith(" Linux only for now."), entry)

    def test_given_macos_without_a_timer_when_turned_off_then_no_systemctl_runs(self):
        # When
        result = self.timer_off({"disable": NO_UNIT})

        # Then
        self.assertEnded(result, 0)
        self.assertEqual(result.stdout.splitlines(), [NO_TIMER])
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
