"""Acceptance tests for `improve pause` and `improve resume`, and for what `status.json`, `improve` and the SessionStart
message say about the last run (A43 and A44 of docs/design/improvement-loop-redesign.md).

What a pause does to the timer's runs is in tests/test_loop_auto_acceptance.py.
"""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

from loop_sandbox import SUPPORT, install_stub_git, read_json_lines  # noqa: E402
import timer_fixtures as timers  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    IMPROVE, LoopCommandTestCase, held_worker_lock, item_document, lock_content, status_document, write_state,
    write_status,
)

PAUSED = ("Paused: automatic reviews stop on this computer until improve resume. A review that is running finishes.")
RESUMED = "Resumed: the next timer run reviews again."
RESUMED_WITHOUT_TIMER = ("Resumed. No timer is installed: run improve timer on, or review by hand with improve review.")
NOT_PAUSED = "Not paused."
DAY_REASON = "today's 10 automatic reviews have started"
LISTED_SINCE = "Paused since {time}: no automatic reviews until improve resume."
NOT_READ = "a run reads the 1,000 most recently active within 10 minutes."
REFUSED_RENAME, SPAWN_LOG = SUPPORT / "refused_rename", SUPPORT / "spawn_log"
# Long ago, so that any form of a local time names the date, in a zone five hours ahead of UTC.
LONG_AGO, ZONE, LONG_AGO_THERE = "2026-01-02T21:30:00+00:00", "LOC-5", "2026-01-03 02:30"


def last_run(unreadable=0, not_read=0, waiting=0, reason=None):
    return {"at": "2026-12-24T21:15:00+00:00", "unreadable": unreadable, "not_read": not_read, "waiting": waiting,
            "reason": reason}


class PauseTestCase(LoopCommandTestCase):
    def setUp(self):
        super().setUp()
        self.new_world()

    def new_world(self):
        self.sandbox = self.new_sandbox()
        self.enable_loop()
        self.sandbox.state.chmod(0o700)
        timers.record_claude_directory(self.sandbox)
        self.paused = self.sandbox.state / "paused"

    def improve(self, *arguments, **env):
        result = self.run_command(IMPROVE, arguments, env=self.sandbox.env(**{"TZ": "UTC", **env}))
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def listed(self, **env):
        result = self.improve(**env)
        self.assertSucceeded(result)
        return result.stdout.splitlines()

    def status(self):
        """status.json as the last command left it."""
        return json.loads((self.sandbox.state / "status.json").read_text(encoding="utf-8"))

    def record_last_run(self, **fields):
        write_state(self.sandbox, item_document(1))
        path = self.sandbox.state / "state.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**document, "last_run": last_run(**fields)}), encoding="utf-8")

    def pause_since(self, at=LONG_AGO):
        self.paused.write_text(json.dumps({"at": at, "via": "terminal"}), encoding="utf-8")

    def message(self, **env):
        """What a session start says. The hook always exits 0 and prints nothing on stderr."""
        result = timers.start_session(self.sandbox, **env)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return timers.message_of(result)

    def assertEnded(self, result, *lines, code=0, stderr=""):
        self.assertEqual((result.stdout.splitlines(), result.stderr.strip(), result.returncode),
                         (list(lines), stderr, code))


class PauseTests(PauseTestCase):
    """A43."""

    def test_given_the_loop_when_paused_then_the_file_says_since_when_and_status_follows(self):
        # Given
        began = datetime.now(timezone.utc) - timedelta(seconds=1)

        # When
        result = self.improve("pause")

        # Then
        self.assertEnded(result, PAUSED)
        content = json.loads(self.paused.read_text(encoding="utf-8"))
        self.assertEqual((set(content), content["via"]), ({"at", "via"}, "terminal"))
        at = datetime.fromisoformat(content["at"])
        self.assertEqual(at.utcoffset(), timedelta(0))
        self.assertTrue(began <= at <= datetime.now(timezone.utc), content)
        self.assertEqual(self.paused.stat().st_mode & 0o777, 0o600)
        self.assertIs(self.status()["paused"], True)

    def test_given_a_pause_when_paused_again_then_it_says_since_when_and_keeps_the_time(self):
        # Given
        self.pause_since()
        before = self.paused.read_bytes()

        # When / Then
        self.assertEnded(self.improve("pause", TZ=ZONE), f"Already paused since {LONG_AGO_THERE}.")
        self.assertEqual(self.paused.read_bytes(), before)

    def test_given_a_pause_when_resumed_then_the_file_goes_and_the_line_says_whether_a_timer_runs(self):
        for timer, line in {True: RESUMED, False: RESUMED_WITHOUT_TIMER}.items():
            with self.subTest(timer=timer):
                # Given
                self.new_world()
                self.assertSucceeded(self.improve("pause"))
                if timer:
                    timers.turn_timer_on(self.sandbox)

                # When / Then
                self.assertEnded(self.improve("resume"), line)
                self.assertFalse(self.paused.exists())
                self.assertIs(self.status()["paused"], False)

                # When / Then
                self.assertEnded(self.improve("resume"), NOT_PAUSED)

    def test_given_a_running_review_when_paused_and_resumed_then_neither_waits_for_the_lock(self):
        with held_worker_lock(self.sandbox, lock_content("review", "timer")):
            self.assertEnded(self.improve("pause"), PAUSED)
            self.assertTrue(self.paused.is_file())
            self.assertEnded(self.improve("resume"), RESUMED_WITHOUT_TIMER)
            self.assertFalse(self.paused.exists())

    def test_given_a_status_file_that_cannot_be_written_when_paused_or_resumed_then_the_change_still_holds(self):
        # Given
        status = self.sandbox.state / "status.json"
        refusing = {"PYTHONPATH": str(REFUSED_RENAME), "STUB_REFUSED_FILE": str(status)}
        for command, line, paused in (("pause", PAUSED, True), ("resume", RESUMED_WITHOUT_TIMER, False)):
            with self.subTest(command=command):
                # When
                result = self.improve(command, **refusing)

                # Then
                self.assertEqual((result.stdout.splitlines(), result.returncode), ([line], 0), result.stderr)
                self.assertRegex(result.stderr.strip(),
                                 r"^improve: couldn't update status\.json: .*No space left on device.*$")
                self.assertEqual(self.paused.exists(), paused)

    def test_given_a_pause_file_that_cannot_be_changed_when_paused_or_resumed_then_nothing_changes(self):
        # Given / When
        refused = self.improve("pause", PYTHONPATH=str(REFUSED_RENAME), STUB_REFUSED_FILE=str(self.paused))

        # Then
        self.assertEqual((refused.stdout, refused.returncode), ("", 1), refused.stderr)
        self.assertRegex(refused.stderr.strip(), r"^improve: couldn't pause: .*No space left on device.*$")
        self.assertFalse(self.paused.exists())

        # Given a folder there, which can't be deleted as a file is and still means paused.
        (self.paused / "inside").mkdir(parents=True)

        # When
        kept = self.improve("resume")

        # Then
        self.assertEqual((kept.stdout, kept.returncode), ("", 1), kept.stderr)
        self.assertRegex(kept.stderr.strip(), r"^improve: couldn't resume: .+$")
        self.assertTrue((self.paused / "inside").is_dir())

    def test_given_a_pause_when_listed_or_started_then_it_replaces_only_the_waiting_line(self):
        # Given a pause that status.json, written before it, doesn't show.
        self.record_last_run(waiting=3, reason=DAY_REASON, unreadable=2)
        unreadable = "2 sessions couldn't be read"
        waiting_line, waiting_part = f"3 sessions wait for a review: {DAY_REASON}.", "3 sessions wait for a review"
        self.assertIn(waiting_line, self.listed())
        self.assertIn(waiting_part, self.message())
        self.pause_since()
        self.assertIs(self.status()["paused"], False)

        # When
        message, listed = self.message(), self.listed(TZ=ZONE)

        # Then
        self.assertIn(timers.PAUSED_HOOK, message)
        self.assertNotIn(waiting_part, message)
        self.assertIn(unreadable, message)
        self.assertIn(LISTED_SINCE.format(time=LONG_AGO_THERE), listed)
        self.assertNotIn(waiting_line, listed)
        self.assertIn(unreadable, listed)

    def test_given_no_pause_when_a_stale_status_says_paused_then_the_file_decides(self):
        # Given
        write_status(self.sandbox, {**status_document(), "paused": True})

        # When / Then
        self.assertNotIn("paused", self.message())
        self.assertEqual([line for line in self.listed() if "aused" in line], [])

    def test_given_a_dangling_link_at_the_pause_file_when_a_session_starts_then_it_says_paused(self):
        # Given
        self.paused.symlink_to(self.sandbox.root / "nowhere")

        # When / Then
        self.assertIn(timers.PAUSED_HOOK, self.message())
        self.assertIs(json.loads(self.improve("--json").stdout)["paused"], True)

    def test_given_no_timer_text_due_and_a_pause_when_shown_then_the_timers_text_comes_first(self):
        # Given
        (self.sandbox.state / "claude_dir").unlink()
        self.pause_since()

        # When
        message, listed = self.message(), self.listed(TZ=ZONE)

        # Then
        for text, first, second in ((message, timers.NO_TIMER_HOOK, timers.PAUSED_HOOK),
                                    (listed, timers.NO_TIMER_LISTED, LISTED_SINCE.format(time=LONG_AGO_THERE))):
            self.assertIn(first, text)
            self.assertIn(second, text)
            self.assertLess(text.index(first), text.index(second))


class LastRunTextTests(PauseTestCase):
    """A44."""

    WARNINGS = ("unreadable_sessions", "sessions_not_read", "waiting_sessions", "waiting_reason")

    def warnings(self):
        result = self.improve("--json")
        self.assertSucceeded(result)
        self.assertEqual(json.loads(result.stdout), self.status())
        return tuple(self.status()["warnings"][name] for name in self.WARNINGS)

    def test_given_a_last_run_when_status_is_written_then_its_warnings_follow_it(self):
        for label, fields, expected in (("a run", {"unreadable": 2, "not_read": 5, "waiting": 3, "reason": DAY_REASON},
                                         (2, 5, 3, DAY_REASON)),
                                        ("a later run", {"unreadable": 1}, (1, 0, 0, None))):
            with self.subTest(label):
                self.record_last_run(**fields)
                self.assertEqual(self.warnings(), expected)
        with self.subTest("none, as after the upgrade"):
            write_state(self.sandbox, item_document(1))
            self.assertEqual(self.warnings(), (0, 0, 0, None))

    def test_given_a_last_run_when_listed_then_each_count_has_its_line_after_the_items(self):
        cases = {"several": ({"unreadable": 2, "not_read": 5, "waiting": 3, "reason": DAY_REASON},
                             [f"3 sessions wait for a review: {DAY_REASON}.", "2 sessions couldn't be read",
                              f"5 sessions weren't read: {NOT_READ}"]),
                 "one of each": ({"unreadable": 1, "not_read": 1, "waiting": 1, "reason": DAY_REASON},
                                 [f"1 session waits for a review: {DAY_REASON}.", "1 session couldn't be read",
                                  f"1 session wasn't read: {NOT_READ}"]),
                 "nothing": ({}, [])}
        for label, (fields, expected) in cases.items():
            with self.subTest(label):
                # Given
                self.record_last_run(**fields)

                # When
                lines = self.listed()

                # Then
                self.assertTrue(lines[0].startswith("#1"), lines)
                self.assertEqual([line for line in lines[1:] if "session" in line], expected)

    def test_given_warnings_when_a_session_starts_then_the_waiting_and_unreadable_lines_are_shown(self):
        cases = {"several": ({"waiting_sessions": 3, "waiting_reason": DAY_REASON, "unreadable_sessions": 2},
                             "3 sessions wait for a review - run improve; 2 sessions couldn't be read"),
                 "one of each": ({"waiting_sessions": 1, "waiting_reason": DAY_REASON, "unreadable_sessions": 1},
                                 "1 session waits for a review - run improve; 1 session couldn't be read"),
                 "zeros": ({"waiting_sessions": 0, "waiting_reason": None, "unreadable_sessions": 0}, ""),
                 "a status.json from 0.4.1": ({}, "")}
        for label, (warnings, expected) in cases.items():
            with self.subTest(label):
                write_status(self.sandbox, status_document(**warnings))
                self.assertEqual(self.message(), expected)

    def test_given_a_message_to_show_when_a_session_starts_then_no_program_runs(self):
        # Given
        write_status(self.sandbox, status_document(waiting_sessions=3, waiting_reason=DAY_REASON))
        self.pause_since()
        timers.turn_timer_on(self.sandbox)
        git_log, spawned = install_stub_git(self.sandbox.bin, self.sandbox.root), self.sandbox.root / "spawned.jsonl"

        # When
        message = self.message(PYTHONPATH=str(SPAWN_LOG), STUB_SPAWN_LOG=str(spawned))

        # Then
        self.assertEqual(message, timers.PAUSED_HOOK)
        self.assertEqual((read_json_lines(git_log), read_json_lines(spawned), self.sandbox.systemctl_calls()),
                         ([], [], []))


if __name__ == "__main__":
    unittest.main()
