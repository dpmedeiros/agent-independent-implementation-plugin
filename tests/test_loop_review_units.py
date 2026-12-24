"""Tests for Release 3a's small rules: git's environment, the logs, the failed-run count, usage and the prompt.

Functions are called only with the signatures that R3-33 of docs/design/improvement-loop-redesign.md gives; everything
else runs the commands as subprocesses. R3-n names a choice in section 14, and A-n a row of its acceptance table.
"""

from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loop_sandbox import PLUGIN_ROOT, REAL_GIT, read_json_lines  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    HOOK_END, HOOK_START, IMPROVE, INSTALL, SESSION_CWD, WORKER, ImproveTestCase, InstallTestCase, directory_entries,
    prompt_section, text_units, user_line, wait_until,
)
from test_loop_sessions_acceptance import NOTHING_LISTED, SessionsTestCase  # noqa: E402
from test_loop_units import load, make_temp_dir  # noqa: E402

MIB = 1024 * 1024
DAY = 24 * 3600
KEPT_GIT_VARIABLES = {
    "GIT_SSH", "GIT_SSH_COMMAND", "GIT_SSH_VARIANT", "GIT_ASKPASS", "GIT_SSL_CAINFO", "GIT_SSL_CAPATH",
    "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL",
    "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
}
DRY_RUN_HEADER = ("Dry run: nothing is reviewed. Run improve review to review these now; a session is also reviewed "
                  "when it ends.")
REVIEW_REFUSAL = ("run improve review in your own terminal; it spends tokens, and agent sessions only preview it with "
                  "--dry-run")
# On PYTHONPATH, records the GIT_* names a loop script holds in its environment each time it starts a program, and when
# it ends, with whether it imported the loop.
GIT_NAMES_PROBE = """
import atexit, json, os, sys

def record(event):
    entry = {"script": sys.argv[0] if getattr(sys, "argv", None) else "", "event": event, "loop": "loop" in sys.modules,
             "names": sorted(name for name in os.environ if name.startswith("GIT_"))}
    with open(os.environ["STUB_GIT_NAMES_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps(entry) + "\\n")

sys.addaudithook(lambda event, _arguments: record("start") if event == "subprocess.Popen" else None)
atexit.register(record, "end")
"""


class GithubEnvironmentTests(unittest.TestCase):
    """A7: common.github_environment(base) -> dict (R3-21)."""

    SET = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
    LOCATING_NOTHING = {"GIT_CONFIG", "GIT_NO_REPLACE_OBJECTS", "GIT_INTERNAL_SUPER_PREFIX"}

    def test_given_any_base_when_built_then_the_three_values_are_set_and_the_rest_is_kept(self):
        # Given
        base = {"PATH": "/usr/bin", "HOME": "/home/me", "GH_TOKEN": "kept", "GIT_CONFIG_GLOBAL": "/home/me/mine",
                "GIT_CONFIG_NOSYSTEM": "0", "GIT_TERMINAL_PROMPT": "1"}
        before = dict(base)

        # When
        environment = load("common").github_environment(base)

        # Then
        self.assertEqual(environment, {**base, **self.SET})
        self.assertEqual(base, before)

    def test_given_variables_that_change_what_git_asks_or_reads_when_built_then_none_is_left(self):
        # Given the variables R3-21 names, and those git itself says locate a repo or carry configuration (R2-24).
        listed = subprocess.run([REAL_GIT, "rev-parse", "--local-env-vars"], capture_output=True, text=True, timeout=30,
                                check=True).stdout.split()
        self.assertIn("GIT_DIR", listed)
        names = {*(set(listed) - self.LOCATING_NOTHING), "GIT_ASKPASS", "SSH_ASKPASS",
                 "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS",
                 *(f"GIT_CONFIG_{kind}_{number}" for kind in ("KEY", "VALUE") for number in (0, 1, 12))}
        base = {"PATH": "/usr/bin", **dict.fromkeys(names, "1")}

        # When
        environment = load("common").github_environment(base)

        # Then
        self.assertEqual(names & set(environment), set())
        self.assertEqual(environment["PATH"], "/usr/bin")


class DropGitVariablesTests(unittest.TestCase):
    """A36: common.drop_git_variables() -> None and common.KEPT_GIT_VARIABLES (R3-21's rule 1)."""

    def test_given_every_git_variable_when_dropped_then_exactly_the_kept_ones_are_left(self):
        # Given
        dropped = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CONFIG", "GIT_TEMPLATE_DIR", "GIT_EDITOR",
                   "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_CONFIG_PARAMETERS",
                   "GIT_OBJECT_DIRECTORY", "GIT_TRACE", "GIT_AUTHOR_DATE", "GIT_A_LATER_VERSION_ADDS", "GIT_"}
        others = {"PATH": "/usr/bin", "GITHUB_TOKEN": "x", "GH_TOKEN": "x", "SSH_ASKPASS": "x", "MY_GIT_DIR": "x",
                  "git_dir": "x"}
        kept = {name: f"value of {name}" for name in KEPT_GIT_VARIABLES}
        with mock.patch.dict(os.environ, {**dict.fromkeys(dropped, "x"), **kept, **others}, clear=True):
            # When
            result = load("common").drop_git_variables()

            # Then
            self.assertIsNone(result)
            self.assertEqual(dict(os.environ), {**kept, **others})
        self.assertEqual(set(load("common").KEPT_GIT_VARIABLES), KEPT_GIT_VARIABLES)


class EntryPointTests(InstallTestCase):
    """A36: each entry point drops the variables before it starts any process (R3-21's rule 1)."""

    def setUp(self):
        super().setUp()
        self.repo, self.marketplace = self.create_installable_checkouts()
        self.enable_loop(repos=[self.repo], marketplace=self.marketplace)
        probe = self.sandbox.root / "probe"
        probe.mkdir()
        (probe / "sitecustomize.py").write_text(GIT_NAMES_PROBE, encoding="utf-8")
        self.log = self.sandbox.root / "git-names.jsonl"
        scratch = self.sandbox.root / "scratch"
        scratch.mkdir()
        subprocess.run([REAL_GIT, "init", "-q", str(scratch)], env=self.sandbox.env(), timeout=30, check=True)
        self.exported = {
            "GIT_DIR": str(scratch / ".git"), "GIT_WORK_TREE": str(scratch), "GIT_CONFIG": str(scratch / "config"),
            "GIT_INDEX_FILE": str(scratch / "index"), "GIT_TEMPLATE_DIR": str(scratch), "GIT_EDITOR": "false",
            "GIT_A_LATER_VERSION_ADDS": "x", "GIT_AUTHOR_NAME": "Kept", "GIT_SSL_CAINFO": "/kept",
            "PYTHONPATH": str(probe), "STUB_GIT_NAMES_LOG": str(self.log),
        }

    def records(self, script):
        """What the probe saw in processes that ran this script."""
        return [entry for entry in read_json_lines(self.log) if entry["script"].endswith(script)]

    def assertVariablesDropped(self, script, starts=True):
        entries = self.records(script)
        self.assertIn("end", [entry["event"] for entry in entries], f"{script} never ended")
        if starts:
            self.assertIn("start", [entry["event"] for entry in entries], f"{script} started nothing")
        for entry in entries:
            self.assertLessEqual(set(entry["names"]), KEPT_GIT_VARIABLES, entry)
            self.assertLessEqual({"GIT_AUTHOR_NAME", "GIT_SSL_CAINFO"}, set(entry["names"]), entry)

    def run_script(self, script, *arguments, stdin=None, **env):
        self.log.unlink(missing_ok=True)
        return self.run_command(script, arguments, stdin=stdin, env=self.sandbox.env(**{**self.exported, **env}))

    def session_payload(self):
        folder = self.sandbox.home / ".claude" / "projects" / "-src"
        folder.mkdir(parents=True, exist_ok=True)
        transcript = folder / "0b6c2f1e-1111-4222-8333-444455556666.jsonl"
        transcript.write_text("".join(json.dumps(user_line(text)) + "\n" for text in ("one", "two")), encoding="utf-8")
        return json.dumps({"session_id": transcript.stem, "transcript_path": str(transcript), "reason": "exit",
                           "cwd": str(SESSION_CWD), "source": "startup"})

    def test_given_exported_git_variables_when_improve_runs_then_no_process_it_starts_inherits_them(self):
        for arguments in ((), ("--json",), ("review", "--dry-run"), ("ship",)):
            with self.subTest(arguments=arguments):
                # When
                self.run_script(IMPROVE, *arguments)

                # Then the dry run has no session to ask git about, so only the end counts there.
                self.assertVariablesDropped(IMPROVE, starts=arguments != ("review", "--dry-run"))

    def test_given_exported_git_variables_when_the_worker_runs_then_no_process_it_starts_inherits_them(self):
        # When
        self.assertSucceeded(self.run_script(WORKER, IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command()))

        # Then
        self.assertVariablesDropped(WORKER)

    def test_given_exported_git_variables_when_the_installer_runs_then_no_process_it_starts_inherits_them(self):
        for arguments in (("--repos", str(self.repo), "--marketplace", str(self.marketplace), "--yes"),
                          ("--discover", "--search", str(self.sandbox.root / "work"))):
            with self.subTest(arguments=arguments[0]):
                # When
                result = self.run_script(INSTALL, *arguments)

                # Then
                self.assertVariablesDropped(INSTALL)
                self.assertSucceeded(result)

    def test_given_exported_git_variables_when_a_session_starts_then_the_hook_drops_them(self):
        # When
        self.assertSucceeded(self.run_script(HOOK_START, stdin=self.session_payload()))

        # Then
        self.assertVariablesDropped(HOOK_START, starts=False)

    def test_given_exported_git_variables_when_a_session_ends_then_the_worker_it_starts_inherits_none(self):
        # Given the run lock is held, so the worker it starts ends at once.
        with open(self.sandbox.state / "worker.lock", "a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

            # When
            self.assertSucceeded(self.run_script(HOOK_END, stdin=self.session_payload(), IMPROVEMENT_LOOP_SPAWN="1"))
            ended = wait_until(lambda: any(entry["event"] == "end" for entry in self.records(WORKER)), 10)

        # Then
        self.assertTrue(ended, "no worker ran")
        self.assertVariablesDropped(HOOK_END)

    def test_given_no_configuration_when_a_hook_runs_then_it_imports_and_starts_nothing(self):
        # Given
        (self.sandbox.state / "config.toml").unlink()
        for hook in (HOOK_START, HOOK_END):
            with self.subTest(hook=hook):
                # When
                self.assertSucceeded(self.run_script(hook, stdin=self.session_payload(), IMPROVEMENT_LOOP_SPAWN="1"))

                # Then
                self.assertEqual([(entry["event"], entry["loop"]) for entry in self.records(hook)], [("end", False)])


class LogSizeTests(unittest.TestCase):
    """A25: common.keep_logs_small(state) -> None (R3-24)."""

    def setUp(self):
        self.state = make_temp_dir(self)
        self.logs = self.state / "logs"
        self.logs.mkdir()

    def write(self, name, size=10, days_old=0.0, text="x"):
        path = self.logs / name
        path.write_text(text * size, encoding="utf-8")
        changed = datetime.now().timestamp() - days_old * DAY
        os.utime(path, (changed, changed))
        return path

    def keep_small(self):
        self.assertIsNone(load("common").keep_logs_small(self.state))

    def names(self):
        return {path.name for path in self.logs.iterdir()}

    def test_given_each_size_when_kept_small_then_only_a_log_over_one_mib_is_renamed_over_the_last_one(self):
        for name in ("worker.log", "timer.log"):
            for size, renamed in ((MIB, False), (MIB + 1, True)):
                with self.subTest(log=name, size=size):
                    # Given
                    self.write(name, size, text="n")
                    self.write(f"{name}.1", 3, text="o")

                    # When
                    self.keep_small()

                    # Then
                    self.assertEqual((self.logs / name).exists(), not renamed)
                    kept = (self.logs / f"{name}.1").read_text(encoding="utf-8")
                    self.assertEqual(kept, "n" * size if renamed else "ooo")

    def test_given_run_logs_of_each_age_when_kept_small_then_only_those_over_14_days_old_are_deleted(self):
        # Given
        for name in ("0b6c2f1e-1111-4222-8333-444455556666", "ship-20261201120000"):
            self.write(f"{name}.log", days_old=14.1)
            self.write(f"{name}-recent.log", days_old=13.9)
        for name in ("worker.log", "timer.log"):
            self.write(name)

        # When
        self.keep_small()

        # Then
        self.assertEqual(self.names(), {"0b6c2f1e-1111-4222-8333-444455556666-recent.log",
                                        "ship-20261201120000-recent.log", "worker.log", "timer.log"})

    def test_given_a_recent_run_log_over_one_mib_when_kept_small_then_it_is_kept_whole(self):
        # Given
        log = self.write("0b6c2f1e-1111-4222-8333-444455556666.log", 2 * MIB)

        # When
        self.keep_small()

        # Then
        self.assertEqual(self.names(), {log.name})
        self.assertEqual(log.stat().st_size, 2 * MIB)

    def test_given_a_rename_and_a_deletion_that_fail_when_kept_small_then_the_others_still_happen(self):
        # Given folders that hold a file, where the renamed log and a log to delete belong.
        worker, timer = self.write("worker.log", MIB + 1), self.write("timer.log", MIB + 1)
        (self.logs / "worker.log.1" / "in-the-way").mkdir(parents=True)
        stuck = self.logs / "a-folder.log"
        (stuck / "in-the-way").mkdir(parents=True)
        old = datetime.now().timestamp() - 20 * DAY
        os.utime(stuck, (old, old))
        self.write("old.log", days_old=20)

        # When
        self.keep_small()

        # Then
        self.assertEqual(self.names(), {worker.name, "worker.log.1", "timer.log.1", stuck.name})
        self.assertEqual(worker.stat().st_size, MIB + 1)
        self.assertFalse(timer.exists())

    def test_given_no_logs_directory_when_kept_small_then_nothing_is_raised(self):
        # Given
        self.logs.rmdir()

        # When / Then
        self.keep_small()


class FailedRunsTests(unittest.TestCase):
    """A26: state.failed_runs(notes, now) -> int (R3-32)."""

    NOW = datetime(2026, 12, 24, 12, tzinfo=timezone.utc)

    def note(self, hours_ago, verdict="failed", **fields):
        return {"session": "s", "verdict": verdict, "at": (self.NOW - timedelta(hours=hours_ago)).isoformat(), **fields}

    def test_given_notes_of_each_kind_and_age_when_counted_then_recent_failed_and_unapplied_ones_count(self):
        unapplied = {"unapplied": "ValueError: bad"}
        cases = {
            "no notes": ([], 0),
            "failed": ([self.note(1), self.note(23.9)], 2),
            "failed more than a day ago": ([self.note(24.1)], 0),
            "unapplied": ([self.note(1, "changed", **unapplied), self.note(1, "clean", **unapplied)], 2),
            "unapplied more than a day ago": ([self.note(24.1, "changed", **unapplied)], 0),
            "failed and unapplied counts once": ([self.note(1, **unapplied)], 1),
            "dated later, by a clock set back since": (
                [self.note(-1), self.note(-48), self.note(-1, "changed", **unapplied), self.note(-1, "clean")], 3),
            "neither": ([self.note(1, "clean"), self.note(1, "changed"), self.note(1, "note-only")], 0),
            "no usable time": ([{"session": "s", "verdict": "failed"}, {**self.note(1), "at": "yesterday"},
                                {**self.note(1), "at": 7}], 0),
            "another time zone": ([{**self.note(1), "at": "2026-12-24T03:00:00-08:00"}], 1),
        }
        for name, (notes, expected) in cases.items():
            with self.subTest(notes=name):
                # When / Then
                self.assertEqual(load("state").failed_runs(notes, self.NOW.timestamp()), expected)


class ReviewUsageTests(SessionsTestCase):
    """A28: the dry run's header, and what `review` takes (interfaces for Release 3)."""

    def test_given_a_dry_run_when_printed_then_it_starts_with_3as_header(self):
        self.assertEqual(self.dry_run_result().stdout.splitlines()[0], DRY_RUN_HEADER)

    def test_given_no_or_one_plain_argument_when_run_then_release_2s_refusal_is_gone(self):
        # Given nothing to review.
        nothing = "Nothing to review. improve review --dry-run says why for each session."

        # When
        every = self.improve("review", IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command())
        named = self.improve("review", "0b6c2f1e", IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command())

        # Then
        self.assertSucceeded(every)
        self.assertIn(nothing, every.stdout.splitlines())
        self.assertRefusedWith(named, "improve: no session 0b6c2f1e was active in the last seven days")
        for result in (every, named):
            self.assertNotIn("exists yet", result.stdout + result.stderr)
        self.assertEqual(self.sandbox.claude_runs(), [])

    def test_given_any_other_argument_when_run_then_it_is_unknown_and_nothing_changes(self):
        cases = {
            ("--auto",): "--auto", ("--bogus",): "--bogus", ("--json",): "--json",
            # With --dry-run, the first other one.
            ("--dry-run", "x"): "x", ("x", "--dry-run"): "x", ("0b6c2f1e", "--dry-run", "--bogus"): "0b6c2f1e",
            ("--dry-run", "--auto"): "--auto", ("--dry-run", "--dry-run"): "--dry-run",
            # Without it, the first that starts with "-", or else the second.
            ("0b6c2f1e", "x"): "x", ("0b6c2f1e", "x", "--bogus"): "--bogus", ("0b6c2f1e", "--auto"): "--auto",
            ("--bogus", "x"): "--bogus",
        }
        before = directory_entries(self.sandbox.state_home)
        for arguments, unknown in cases.items():
            for variables in ({}, {"CLAUDECODE": "1"}):
                with self.subTest(arguments=arguments, environment=variables):
                    # When
                    result = self.improve("review", *arguments, **variables)

                    # Then
                    self.assertRefusedWith(
                        result, f"improve: unknown argument: {unknown}; run `improve --help` for usage")
        self.assertEqual(directory_entries(self.sandbox.state_home), before)

    def test_given_an_agent_session_when_a_review_is_asked_for_then_only_the_dry_run_works(self):
        for arguments in ((), ("0b6c2f1e",)):
            with self.subTest(arguments=arguments):
                # When / Then
                self.assertRefusedWith(self.improve("review", *arguments, CLAUDECODE="1"), REVIEW_REFUSAL)
        self.assertIn(NOTHING_LISTED, self.dry_run_result(CLAUDECODE="1").stdout)


class ReviewHelpTests(ImproveTestCase):
    """A28: the help's lines for Release 3a (R3-1)."""

    def setUp(self):
        super().setUp()
        self.help = self.improve("--help").stdout

    def test_given_the_help_when_read_then_it_holds_each_of_3as_lines(self):
        for lines in (
            """\
  improve review [<session>]    Review now every session with new work and new commits in
                                its repos, or only <session> (its id, or its first 8
                                characters).
""",
            """\
  --dry-run          With review: list the sessions it would review and why, and the ones
                     it skips and why. Spends nothing and changes nothing.
""",
            """\
  improve review --dry-run        see which sessions a review would cover
  improve review                  review them now
""",
            "  1  a review or a ship step failed; the message says which\n",
            "  3  another review or ship is running; the message says since when and what started it\n",
        ):
            with self.subTest(lines=lines):
                self.assertIn(lines, self.help)
        self.assertIn("Inside a Claude Code session, improve only lists and shows items and previews reviews with "
                      "--dry-run. Run everything else in your own terminal.", " ".join(self.help.split()))

    def test_given_the_help_when_read_then_release_2s_entry_and_later_options_are_gone(self):
        text = " ".join(self.help.split())
        for gone in ("exists yet", "Reviews nothing", "waiting merges", "--auto", "improve pause", "improve timer"):
            with self.subTest(text=gone):
                self.assertNotIn(gone, text)


class PromptTests(unittest.TestCase):
    """A29, and the prompt's Release 3a changes (9.2, R3-22)."""

    INPUT = {"session_id", "transcript_path", "cwd", "mode", "since", "notes_path", "notes_history", "repos",
             "user_repos", "marketplace", "plugin_root", "stale_refs", "post_mortem", "exclude", "commits",
             "open_items", "reasons", "left_out"}

    def test_given_the_diagnosis_sections_the_prompt_applies_when_looked_up_then_each_is_still_a_heading(self):
        reference = PLUGIN_ROOT / "skills" / "implementation-post-mortem" / "references" / "diagnose.md"
        headings = set(re.findall(r"(?m)^#+ (.+?)\s*$", reference.read_text(encoding="utf-8")))
        section = prompt_section(2)
        for name in ("Establish what happened", "Diagnose the causes", "Choose the remedies"):
            with self.subTest(section=name):
                self.assertIn(f'"{name}"', section)
                self.assertIn(name, headings)

    def test_given_the_prompt_when_read_then_it_describes_each_input_and_no_reason(self):
        text = (PLUGIN_ROOT / "loop" / "prompt.md").read_text(encoding="utf-8")
        entries = [unit for unit in text_units(text.split("\n## 1.")[0]) if unit.lstrip().startswith("- `")]
        described = {name for unit in entries for name in re.findall(r"`([a-z_]+)`", unit)}
        self.assertLessEqual(self.INPUT, described)
        self.assertNotIn("reason", described)

    def test_given_the_prompt_when_read_then_it_says_how_to_use_the_new_inputs(self):
        cases = {1: ("`since`", "`exclude`", "`left_out`"), 2: ("`other`", "`another-session`")}
        for number, names in cases.items():
            for name in names:
                with self.subTest(section=number, name=name):
                    self.assertIn(name, prompt_section(number))


if __name__ == "__main__":
    unittest.main()
