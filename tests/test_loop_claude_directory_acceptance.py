"""Tests for the Claude directory the loop trusts, and for the login its review agent may not read (Release 3a).

Most run `improve`, the worker, `install.py` or the SessionStart hook as subprocesses; the unit tests call only
functions whose signatures R3-33 gives. The requirements are section 14's Release 3 choices in
docs/design/improvement-loop-redesign.md; R3-n names one of them, and A-n a row of its acceptance table.
"""

import importlib
import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, run  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    HOOK_START, INSTALL, SESSION_CWD, InstallTestCase, LoopCommandTestCase, status_document, status_items,
    write_status,
)
from test_loop_sessions_acceptance import WOULD_REVIEW  # noqa: E402
from test_loop_shared_repo_acceptance import ReviewedSessionsTestCase  # noqa: E402
from test_loop_units import isolated_environment, load, make_temp_dir, values_after  # noqa: E402

MISMATCH_CODE = "claude-dir-mismatch"
HOOK_MISMATCH = ("the loop reads sessions from another Claude Code directory than this one - to have this one's "
                 "reviewed, rerun install.py with this session's CLAUDE_CONFIG_DIR")
CONSENT = ("After a Claude Code session with at least two user turns ends, a background Claude session reviews it, and "
           "improve review reviews your other sessions when you run it. Reviews use your tokens. Nothing is pushed "
           "until you run improve ship in your own terminal.")
SETUP_SKILL = PLUGIN_ROOT / "claude" / "skills" / "improvement-loop-setup" / "SKILL.md"


def plain(text):
    """Text on one line without code marks, so neither wrapping nor backticks matter."""
    return " ".join(text.replace("`", "").split())


def hook_start():
    return importlib.import_module("hooks.hook_start")


class ReviewDirectoryTests(ReviewedSessionsTestCase):
    """A15: every review path reads sessions from, and starts claude with, the directory the installer recorded."""

    PATHS = ("review", "review <session>", "queue")

    def setUp(self):
        super().setUp()
        self.publish(self.api)
        self.commit(self.api, "By hand", self.end)
        self.recorded = self.sandbox.root / "claude é work"
        self.seen = self.sandbox.root / "seen"
        self.inherited = self.sandbox.root / "inherited"
        self.sessions = {name: self.saved_session(self.api, claude_dir=folder) for name, folder in {
            "recorded": self.recorded, "seen": self.seen, "inherited": self.inherited, "home": self.claude_dir,
        }.items()}
        # A repo's settings might set both of these (R3-6), so neither may decide anything.
        (self.sandbox.state / "claude_config_dir").write_text(f"{self.seen}\n", encoding="utf-8")
        self.variables = {"CLAUDE_CONFIG_DIR": str(self.inherited)}

    def record(self, content):
        path = self.sandbox.state / "claude_dir"
        path.unlink(missing_ok=True)
        if content is not None:
            path.write_text(content, encoding="utf-8")

    def run_path(self, path, session):
        """Start a review of the session in one of the three ways, and return the claude run it made."""
        before = len(self.sandbox.claude_runs())
        if path == "queue":
            self.drain(session, **self.variables)
        else:
            arguments = [session.session_id] if path == "review <session>" else []
            self.assertSucceeded(self.review(*arguments, sessions=self.sessions.values(), **self.variables))
        runs = self.sandbox.claude_runs()[before:]
        self.assertEqual([entry["session"] for entry in runs], [session.session_id])
        return runs[0]

    def assertEachPathUses(self, content, name, directory):
        for path in self.PATHS:
            with self.subTest(claude_dir=content, path=path):
                # Given
                (self.sandbox.state / "notes.jsonl").unlink(missing_ok=True)
                self.record(content)

                # When
                entry = self.run_path(path, self.sessions[name])

                # Then
                self.assertEqual(entry["env"].get("CLAUDE_CONFIG_DIR"), directory)

    def test_given_each_record_when_listed_then_only_claude_dir_decides(self):
        for content, name in ((f"{self.recorded}\n", "recorded"), (None, "home"), ("", "home"), ("\n", "home"),
                              ("relative/claude\n", "home"), (f"{self.recorded}\n{self.seen}\n", "home")):
            with self.subTest(claude_dir=content):
                # Given
                self.record(content)

                # When / Then
                self.assertVerdicts(self.dry_run(**self.variables), {name: (self.sessions[name], WOULD_REVIEW)})

    def test_given_a_recorded_directory_when_reviewed_then_its_session_runs_and_claude_gets_that_directory(self):
        self.assertEachPathUses(f"{self.recorded}\n", "recorded", str(self.recorded))

    def test_given_no_or_an_empty_record_when_reviewed_then_home_is_read_and_claude_gets_no_directory(self):
        self.assertEachPathUses("\n", "home", None)
        self.assertEachPathUses(None, "home", None)


class ClaudeDirectoryUnitTests(unittest.TestCase):
    """A15: sessions.claude_directory(state) -> Path and common.claude_environment(state, base) -> dict."""

    def setUp(self):
        self.root = make_temp_dir(self)
        self.home, self.state = self.root / "home", self.root / "state"
        self.home.mkdir()
        self.state.mkdir()
        isolated_environment(self, self.home, CLAUDE_CONFIG_DIR=str(self.root / "inherited"))
        (self.state / "claude_config_dir").write_text(f"{self.root / 'seen'}\n", encoding="utf-8")

    def test_given_each_record_when_read_then_only_one_absolute_path_is_used(self):
        chosen, default = self.root / "chosen", self.home / ".claude"
        cases = {"a path": (f"{chosen}\n", chosen), "no line break": (str(chosen), chosen), "missing": (None, default),
                 "empty": ("", default), "an empty line": ("\n", default), "relative": ("claude\n", default),
                 "two paths": (f"{chosen}\n{chosen}\n", default), "a zero byte": (f"{chosen}\0x\n", default)}
        for name, (content, expected) in cases.items():
            with self.subTest(claude_dir=name):
                # Given
                (self.state / "claude_dir").unlink(missing_ok=True)
                if content is not None:
                    (self.state / "claude_dir").write_text(content, encoding="utf-8")

                # When
                directory = load("sessions").claude_directory(self.state)
                environment = load("common").claude_environment(self.state, dict(os.environ))

                # Then
                self.assertEqual(directory, expected)
                self.assertEqual(environment.get("CLAUDE_CONFIG_DIR"), str(chosen) if expected == chosen else None)


class ListedMismatchTests(LoopCommandTestCase):
    """A16: `status.json` and `improve` report a directory a session used that isn't the loop's (R3-7)."""

    def setUp(self):
        super().setUp()
        self.enable_loop()
        self.ours, self.other = self.sandbox.root / "claude-ours", self.sandbox.root / "claude-other"
        self.home = self.sandbox.home / ".claude"
        for directory in (self.ours, self.other, self.home):
            directory.mkdir()
        self.link = self.sandbox.root / "claude-link"
        self.link.symlink_to(self.ours, target_is_directory=True)

    def write(self, name, value):
        path = self.sandbox.state / name
        path.unlink(missing_ok=True)
        if value is not None:
            path.write_text(f"{value}\n", encoding="utf-8")

    def listed(self):
        """What `improve` prints, and status.json's text."""
        result = self.run_command("loop/improve.py")
        self.assertSucceeded(result)
        return plain(result.stdout), (self.sandbox.state / "status.json").read_text(encoding="utf-8")

    @staticmethod
    def message(seen, directory):
        return (f"A Claude Code session used {seen}, but the loop reads sessions from {directory}. If {seen} is where "
                "your sessions are, rerun install.py with CLAUDE_CONFIG_DIR set to it.")

    def test_given_the_directory_a_session_used_when_listed_then_only_another_one_is_reported(self):
        cases = {
            "another": (self.ours, self.other, (self.other, self.ours)),
            "the same": (self.ours, self.ours, None),
            "a link to the same": (self.ours, self.link, None),
            "both links": (self.link, self.ours, None),
            "no session yet": (self.ours, None, None),
            "home, where another is recorded": (self.ours, "", (self.home, self.ours)),
            "another, where home is recorded": ("", self.other, (self.other, self.home)),
            "home for both": ("", "", None),
            "home by its path": ("", self.home, None),
            "another, before install.py ran again": (None, self.other, (self.other, self.home)),
        }
        for name, (recorded, seen, reported) in cases.items():
            with self.subTest(case=name):
                # Given
                self.write("claude_dir", recorded)
                self.write("claude_config_dir", seen)

                # When
                output, status = self.listed()

                # Then
                codes = json.loads(status)["warnings"]["messages"]
                self.assertEqual(MISMATCH_CODE in codes, reported is not None)
                if reported:
                    self.assertIn(self.message(*reported), output)
                    self.assertNotIn(str(seen or self.home), status)
                else:
                    self.assertNotIn("A Claude Code session used", output)

    def test_given_a_directory_named_with_control_characters_when_listed_then_none_of_them_is_printed(self):
        # Given
        self.write("claude_dir", self.ours)
        self.write("claude_config_dir", f"{self.sandbox.root}/odd\x1b[31m\u202ename")

        # When
        output, status = self.listed()

        # Then
        self.assertIn("A Claude Code session used", output)
        for character in ("\x1b", "\u202e"):
            self.assertNotIn(character, output)
        self.assertNotIn("odd", status)


class HookTestCase(LoopCommandTestCase):
    def setUp(self):
        super().setUp()
        self.enable_loop()
        self.home = self.sandbox.home / ".claude"
        self.recorded_root = self.sandbox.state / "plugin_root"

    def record_directory(self, content):
        path = self.sandbox.state / "claude_dir"
        path.unlink(missing_ok=True)
        if content is not None:
            path.write_text(content, encoding="utf-8")

    def start_session(self, root=PLUGIN_ROOT, **env):
        """Start a session whose hook is the one under this plugin root. Return its message, "" for none."""
        payload = json.dumps({"session_id": "session-start", "source": "startup", "cwd": str(SESSION_CWD)})
        result = run([sys.executable, "-B", str(root / HOOK_START)], env=self.sandbox.env(**env),
                     cwd=self.sandbox.root, stdin=payload)
        self.assertSucceeded(result)
        return json.loads(result.stdout or "{}").get("systemMessage", "")


class HookMismatchTests(HookTestCase):
    """A16: the hook compares this session's directory with the loop's itself (R3-7)."""

    def setUp(self):
        super().setUp()
        self.ours, self.other = self.sandbox.root / "claude-ours", self.sandbox.root / "claude-other"
        for directory in (self.ours, self.other, self.home):
            directory.mkdir()
        self.link = self.sandbox.root / "claude-link"
        self.link.symlink_to(self.ours, target_is_directory=True)

    def cases(self):
        """Each case: claude_dir's content, the session's CLAUDE_CONFIG_DIR, and whether the two differ."""
        ours = f"{self.ours}\n"
        return {
            "another": (ours, str(self.other), True),
            "the same": (ours, str(self.ours), False),
            "a link to the same": (ours, str(self.link), False),
            "a recorded link": (f"{self.link}\n", str(self.ours), False),
            "unset, where another is recorded": (ours, None, True),
            "empty, where another is recorded": (ours, "", True),
            "relative": (ours, "claude-other", False),
            "two lines": (ours, f"{self.other}\n/x", False),
            "another, where home is recorded": ("\n", str(self.other), True),
            "another, with no record": (None, str(self.other), True),
            "another, with an unusable record": ("claude-ours\n", str(self.other), True),
            "unset, with no record": (None, None, False),
            "home by its path": (None, str(self.home), False),
        }

    def test_given_each_session_directory_when_a_session_starts_then_only_another_one_gives_the_fixed_text(self):
        write_status(self.sandbox, status_document(status_items(finding=1)))
        counts = "Improvement loop: 1 finding - run `improve` to see them"
        for name, (content, variable, differs) in self.cases().items():
            with self.subTest(case=name):
                # Given
                self.record_directory(content)

                # When
                message = self.start_session(**({} if variable is None else {"CLAUDE_CONFIG_DIR": variable}))

                # Then
                self.assertIn(counts, message)
                self.assertEqual(HOOK_MISMATCH in message, differs, message)
                self.assertNotIn(str(self.sandbox.root), message)

    def test_given_no_status_or_an_older_recorded_plugin_when_a_session_starts_then_the_text_still_shows(self):
        # Given
        self.record_directory(f"{self.ours}\n")
        older = self.home / "plugins" / "older"
        fixtures.write_files(older, fixtures.manifests("independent-implementation", "0.0.1"))
        for name, given in {"no status.json": lambda: None,
                            "older plugin_root": lambda: self.recorded_root.write_text(f"{older}\n")}.items():
            with self.subTest(case=name):
                given()

                # When / Then
                self.assertIn(HOOK_MISMATCH, self.start_session(CLAUDE_CONFIG_DIR=str(self.other)))

    def test_given_a_worker_session_or_no_configuration_when_a_session_starts_then_nothing_is_said(self):
        # Given
        self.record_directory(f"{self.ours}\n")
        variables = {"CLAUDE_CONFIG_DIR": str(self.other)}

        # When / Then
        self.assertEqual(self.start_session(IMPROVEMENT_LOOP_WORKER="1", **variables), "")
        (self.sandbox.state / "config.toml").unlink()
        self.assertEqual(self.start_session(**variables), "")

    def test_given_each_session_directory_when_compared_then_directory_mismatch_agrees(self):
        """hook_start.directory_mismatch(environment, state) -> bool."""
        for name, (content, variable, differs) in self.cases().items():
            with self.subTest(case=name):
                # Given
                self.record_directory(content)
                environment = {"HOME": str(self.sandbox.home)}
                if variable is not None:
                    environment["CLAUDE_CONFIG_DIR"] = variable

                # When / Then
                with mock.patch.dict(os.environ, environment):
                    self.assertIs(hook_start().directory_mismatch(environment, self.sandbox.state), differs)


class HookRootTests(HookTestCase):
    """A17: the hook records the root of the copy that runs, under the directory the installer recorded (R3-8)."""

    def setUp(self):
        super().setUp()
        self.custom = self.sandbox.root / "claude-custom"

    def plugin_copy(self, claude_directory, name="plugin", version="0.3.0"):
        root = claude_directory / "plugins" / name
        for part in ("hooks", "loop"):
            shutil.copytree(PLUGIN_ROOT / part, root / part, ignore=shutil.ignore_patterns("__pycache__"))
        fixtures.write_files(root, fixtures.manifests("independent-implementation", version))
        return root

    def recorded(self):
        return self.recorded_root.read_text(encoding="utf-8") if self.recorded_root.is_file() else None

    def test_given_a_variable_that_names_another_plugin_when_a_session_starts_then_the_hooks_own_root_counts(self):
        # Given
        own = self.plugin_copy(self.home, "own")
        named = self.plugin_copy(self.home, "named", "9.9.9")
        outside = self.plugin_copy(self.sandbox.root / "elsewhere", "own")

        # When / Then
        self.start_session(own, CLAUDE_PLUGIN_ROOT=str(named))
        self.assertEqual(self.recorded(), f"{own}\n")

        # When / Then a hook outside the directory records nothing, whatever the variable names.
        self.recorded_root.unlink()
        self.start_session(outside, CLAUDE_PLUGIN_ROOT=str(named))
        self.assertIsNone(self.recorded())

    def test_given_each_record_when_a_session_starts_then_it_decides_where_a_root_may_be(self):
        custom, home = self.plugin_copy(self.custom), self.plugin_copy(self.home)
        variables = {"CLAUDE_CONFIG_DIR": str(self.custom)}
        cases = {
            "upgraded, own root under the session's directory": (None, custom, variables, True),
            "upgraded, own root elsewhere": (None, home, variables, False),
            "upgraded, no variable": (None, home, {}, True),
            "home recorded, own root under the session's directory": ("\n", custom, variables, False),
            "home recorded by its path": (f"{self.home}\n", custom, variables, False),
            "home recorded, own root there": ("\n", home, variables, True),
            "custom recorded, own root there": (f"{self.custom}\n", custom, {}, True),
            "custom recorded, own root at home": (f"{self.custom}\n", home, {}, False),
        }
        for name, (content, root, environment, accepted) in cases.items():
            with self.subTest(case=name):
                # Given
                self.recorded_root.unlink(missing_ok=True)
                self.record_directory(content)

                # When
                self.start_session(root, **environment)

                # Then
                self.assertEqual(self.recorded(), f"{root}\n" if accepted else None)

    def test_given_each_record_when_asked_then_plugins_directory_names_where_a_root_may_be(self):
        """hook_start.plugins_directory(environment, state) -> Path."""
        custom, other = str(self.custom), str(self.sandbox.root / "other")
        for content, variable, expected in ((None, custom, self.custom), (None, "", self.home), (None, None, self.home),
                                            ("\n", custom, self.home), (f"{other}\n", custom, Path(other)),
                                            (f"{other}\n", None, Path(other))):
            with self.subTest(claude_dir=content, variable=variable):
                # Given
                self.record_directory(content)
                environment = {"HOME": str(self.sandbox.home)}
                if variable is not None:
                    environment["CLAUDE_CONFIG_DIR"] = variable

                # When
                with mock.patch.dict(os.environ, environment):
                    directory = hook_start().plugins_directory(environment, self.sandbox.state)

                # Then
                self.assertEqual(Path(os.path.realpath(directory)), expected / "plugins")


class InstallDirectoryTests(InstallTestCase):
    """A18: install.py records its own Claude directory and shows it, with 3a's consent text."""

    def setUp(self):
        super().setUp()
        self.arguments = self.install_arguments()
        self.record = self.sandbox.state / "claude_dir"
        self.home = self.sandbox.home / ".claude"

    def run_install(self, *extra, stdin=None, **env):
        return self.run_command(INSTALL, [*self.arguments, *extra], stdin=stdin, env=self.sandbox.env(**env))

    def test_given_each_environment_when_installed_again_then_claude_dir_is_rewritten_and_shown(self):
        chosen = self.sandbox.root / "claude é"
        cases = (({"CLAUDE_CONFIG_DIR": str(chosen)}, f"{chosen}\n", chosen), ({}, "\n", self.home),
                 ({"CLAUDE_CONFIG_DIR": str(chosen)}, f"{chosen}\n", chosen),
                 ({"CLAUDE_CONFIG_DIR": ""}, "\n", self.home), ({"CLAUDE_CONFIG_DIR": "claude"}, "\n", self.home),
                 ({"CLAUDE_CONFIG_DIR": f"{chosen}\n/x"}, "\n", self.home))
        for variables, content, shown in cases:
            with self.subTest(environment=variables):
                # When
                result = self.run_install("--yes", **variables)

                # Then
                self.assertSucceeded(result)
                self.assertIn(plain(f"{self.record} where Claude Code keeps your sessions: {shown}"),
                              plain(result.stdout))
                self.assertTrue(self.record.is_file(), "no claude_dir was written")
                self.assertEqual(self.record.read_text(encoding="utf-8"), content)
                self.assertEqual(self.record.stat().st_mode & 0o777, 0o600)

    def test_given_a_declined_install_when_asked_then_the_directory_was_shown_and_nothing_is_written(self):
        # Given
        chosen = self.sandbox.root / "claude-work"

        # When
        result = self.run_install(stdin="n\n", CLAUDE_CONFIG_DIR=str(chosen))

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"where Claude Code keeps your sessions: {chosen}", plain(result.stdout))
        self.assertFalse(self.record.exists())

    def test_given_a_record_that_cannot_be_written_when_installing_then_it_stops_with_an_error(self):
        # Given a folder where the file belongs.
        (self.record / "in-the-way").mkdir(parents=True)

        # When
        result = self.run_install("--yes")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertRegex(result.stderr, r"(?m)^error: ")
        self.assertNotIn("Traceback", result.stderr)

    def test_given_the_consent_screen_and_the_setup_skill_when_read_then_both_give_the_same_sentences(self):
        # When
        shown = plain(self.run_install(stdin="n\n").stdout)
        step = SETUP_SKILL.read_text(encoding="utf-8").split("\n2. ")[1].split("\n3. ")[0]

        # Then
        self.assertIn(f"Installing turns this on: {CONSENT}", shown)
        self.assertIn(CONSENT, plain(step))


class LoginRulesTests(unittest.TestCase):
    """A19: worker.claude_arguments(prompt, run_dir, model, marketplace_name, claude_directory, home) -> list[str]
    keeps the review agent from Claude Code's own login (R3-25)."""

    def setUp(self):
        self.root = make_temp_dir(self).resolve()
        isolated_environment(self, self.root)
        self.claude, self.home = self.root / "claude", self.root / "home"
        for directory in (self.claude, self.home):
            directory.mkdir()

    def arguments(self, claude, home):
        return load("worker").claude_arguments("the prompt", self.root / "runs" / "r1", "a-model", "a-marketplace",
                                               claude, home)

    def login_rules(self, claude, home):
        """The deny rules that name one of the login files."""
        deny = json.loads(values_after(self.arguments(claude, home), "--settings")[0])["permissions"]["deny"]
        return {rule for rule in deny if rule.endswith(("/.credentials.json)", "/.claude.json)", "/login.json)"))}

    @staticmethod
    def default_login(home):
        """R3-25: the files of a login under the default directory, denied whatever the Claude directory is."""
        return home / ".claude" / ".credentials.json", home / ".claude.json"

    @staticmethod
    def rules(*paths):
        return {f"Read(//{str(path).lstrip('/')})" for path in paths}

    def test_given_any_run_when_arguments_are_built_then_no_mcp_server_but_those_named_is_used(self):
        self.assertIn("--strict-mcp-config", self.arguments(self.claude, self.home))

    def test_given_plain_directories_when_arguments_are_built_then_the_four_login_files_are_denied(self):
        self.assertEqual(self.login_rules(self.claude, self.home),
                         self.rules(self.claude / ".credentials.json", self.claude / ".claude.json",
                                    *self.default_login(self.home)))

    def test_given_linked_directories_when_arguments_are_built_then_both_names_of_each_file_are_denied(self):
        # Given
        claude, home = self.root / "claude-link", self.root / "home-link"
        claude.symlink_to(self.claude, target_is_directory=True)
        home.symlink_to(self.home, target_is_directory=True)

        # When / Then
        self.assertEqual(self.login_rules(claude, home), self.rules(
            *(folder / name for folder in (claude, self.claude) for name in (".credentials.json", ".claude.json")),
            *self.default_login(home), *self.default_login(self.home)))

    def test_given_a_linked_login_file_when_arguments_are_built_then_its_target_is_denied_too(self):
        # Given
        target = self.root / "elsewhere" / "login.json"
        target.parent.mkdir()
        target.touch()
        for link in (self.claude / ".credentials.json", self.home / ".claude.json"):
            link.symlink_to(target)

        # When / Then
        self.assertEqual(self.login_rules(self.claude, self.home), self.rules(
            self.claude / ".credentials.json", self.claude / ".claude.json", *self.default_login(self.home), target))

    def denied(self, claude, home):
        """Every Read deny rule, in order."""
        deny = json.loads(values_after(self.arguments(claude, home), "--settings")[0])["permissions"]["deny"]
        return [rule for rule in deny if rule.startswith("Read(")]

    def ordered(self, *paths):
        return [f"Read(//{str(path).lstrip('/')})" for path in paths]

    def test_given_linked_credential_folders_when_arguments_are_built_then_each_is_denied_as_written_and_resolved(self):
        """A42."""
        # Given
        keys, settings = self.root / "disk" / "keys", self.root / "disk" / "settings"
        for target, link in ((keys, ".ssh"), (settings, ".config")):
            target.mkdir(parents=True)
            (self.home / link).symlink_to(target, target_is_directory=True)

        # When / Then
        self.assertEqual(self.denied(self.claude, self.home), self.ordered(
            self.home / ".ssh/**", keys / "**", self.home / ".config/gh/**", settings / "gh/**",
            self.home / ".git-credentials", self.home / ".netrc",
            self.home / ".config/git/credentials", settings / "git/credentials", self.home / ".aws/**",
            self.claude / ".credentials.json", self.claude / ".claude.json", *self.default_login(self.home)))

    def test_given_a_linked_folder_or_file_below_a_linked_one_when_arguments_are_built_then_its_end_is_denied(self):
        """A42: `.config/gh` itself, `.aws` and the plain credential files."""
        # Given
        disk = self.root / "disk"
        (disk / "gh").mkdir(parents=True)
        (self.home / ".config").mkdir()
        (self.home / ".config" / "gh").symlink_to(disk / "gh", target_is_directory=True)
        for name in (".netrc", ".git-credentials"):
            (disk / f"file{name}").touch()
            (self.home / name).symlink_to(disk / f"file{name}")
        (self.home / ".aws").symlink_to(disk / "not-there-yet", target_is_directory=True)

        # When / Then
        self.assertEqual(self.denied(self.claude, self.home), self.ordered(
            self.home / ".ssh/**", self.home / ".config/gh/**", disk / "gh/**",
            self.home / ".git-credentials", disk / "file.git-credentials", self.home / ".netrc", disk / "file.netrc",
            self.home / ".config/git/credentials", self.home / ".aws/**", disk / "not-there-yet/**",
            self.claude / ".credentials.json", self.claude / ".claude.json", *self.default_login(self.home)))

    def test_given_the_default_directory_when_arguments_are_built_then_no_rule_appears_twice(self):
        """A42, also with the default directory a link, whose target `<claude dir>` then names."""
        for name, linked in (("ordinary", False), ("linked", True)):
            with self.subTest(directory=name):
                # Given
                home = self.root / f"home-{name}"
                home.mkdir()
                default, target = home / ".claude", self.root / f"target-{name}"
                target.mkdir()
                if linked:
                    default.symlink_to(target, target_is_directory=True)
                else:
                    default.mkdir()

                for claude in (default, default.resolve()):
                    # When
                    denied = self.denied(claude, home)

                    # Then
                    self.assertEqual(len(denied), len(set(denied)), denied)
                    self.assertLessEqual(set(self.ordered(*self.default_login(home))), set(denied))


if __name__ == "__main__":
    unittest.main()
