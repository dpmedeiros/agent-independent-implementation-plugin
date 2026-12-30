"""Acceptance tests for `improve review --auto`, which the timer runs (A34 to A38 of
docs/design/improvement-loop-redesign.md), and for what a run records in `last_run` (R3-25).

Each case runs loop/improve.py as a process, with `claude`, `gh` and `systemctl` stubbed and GitHub served by local bare
repositories. The timer counts as on when its service file exists, so a case that needs it writes that file.
"""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import signal
import sys
import time
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import install_stub_git, read_json_lines  # noqa: E402
from session_fixtures import set_mtime  # noqa: E402
import timer_fixtures as timers  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    IMPROVE, INSTALL, held_worker_lock, lock_content, lock_is_free, wait_until, write_state,
)
from test_loop_review_acceptance import CLEAN, MORE_THAN_ANY_DISK, ManualReviewTestCase, loop_function  # noqa: E402

DAY_REASON = "today's 10 automatic reviews have started"
FAILING_REASON = ("the last 2 reviews failed, so automatic reviews start again at {end} or when a review you run "
                  "succeeds")
DISK_REASON = "reviews need 2 GiB free in {state}"
TOOLS_REASON = ("the timer can't find the tools reviews need; run improve review to see which, then improve timer on "
                "from a shell where they work")
FAILURE_PREFIX = "improve review --auto: "
CLEANUP_WAIT_SECONDS = 5  # How long `review`, but never `--auto`, waits for a cleanup.
LAST_RUN_KEYS = {"at", "unreadable", "not_read", "waiting", "reason"}


def noon_zone():
    """A TZ value whose local time is now between 12:00 and 13:00, and its distance from UTC. In it no case here can
    cross midnight, and 11 hours either way are the same local day."""
    hours = 12 - datetime.now(timezone.utc).hour
    return f"LOC{-hours:+d}", timedelta(hours=hours)


class AutomaticReviewTestCase(ManualReviewTestCase):
    """The timer is on, and `claude_dir` is recorded, so no message about the timer is due."""

    def setUp(self):
        super().setUp()
        self.prepare_timer()

    def new_world(self):
        super().new_world()
        self.prepare_timer()

    def prepare_timer(self):
        timers.turn_timer_on(self.sandbox)
        timers.record_claude_directory(self.sandbox)

    @property
    def paused(self):
        return self.sandbox.state / "paused"

    # Sessions

    def sessions(self, *hours_ago, write=True):
        """Sessions that qualify, last active so many hours ago. The agent leaves a clean note for each."""
        found = []
        for hours in hours_ago:
            transcript = self.session_with_work(start=self.ago(hours=hours + 1), end=self.ago(hours=hours))
            found.append(self.agent_writes(transcript) if write else transcript)
        return found

    def starts(self):
        """The lines of starts.jsonl that parse, which begin after an empty line."""
        return read_json_lines(self.sandbox.state / "starts.jsonl")

    def write_starts(self, *moments):
        """Record a start, of a session that no transcript has, at each moment."""
        lines = [{"session": str(uuid.uuid4()), "run_started": at.isoformat(timespec="microseconds"),
                  "at": at.isoformat(timespec="microseconds")} for at in moments]
        with open(self.sandbox.state / "starts.jsonl", "a", encoding="utf-8") as starts:
            starts.write("".join(f"\n{json.dumps(line)}" for line in lines))

    # Running

    def auto(self, **env):
        result = self.improve("review", "--auto", **self.agent_environment(**env))
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def gated_auto(self, on, **env):
        """Start `--auto` and wait until the agent for the session `on` waits at its gate. Return the process and a
        function that lets the agent end."""
        for name in ("ready", "release"):
            (self.sandbox.root / f"{on.short_id}.{name}").unlink(missing_ok=True)
        return self.start_gated(IMPROVE, "review", "--auto", on=on, **env)

    def last_run(self):
        """What the last run recorded, or None."""
        path = self.sandbox.state / "state.json"
        return json.loads(path.read_text(encoding="utf-8")).get("last_run") if path.exists() else None

    # Checking

    def assertRan(self, result, code=0, failures=0):
        """The run exited with the code, printed nothing on stdout, and one line on stderr for each failure, which
        worker.log holds too."""
        lines = result.stderr.splitlines()
        self.assertEqual((result.returncode, result.stdout, len(lines)), (code, "", failures),
                         f"{result.stderr}\n{self.worker_log()}")
        for line in lines:
            self.assertTrue(line.startswith(FAILURE_PREFIX), line)
            self.assertIn(line.removeprefix(FAILURE_PREFIX), self.worker_log())

    def assertReviewed(self, *transcripts):
        """The agent was started for exactly these sessions, in this order."""
        self.assertEqual(self.runs(), [transcript.session_id for transcript in transcripts], self.worker_log())

    def assertWaiting(self, waiting, reason):
        """The last run left this count and reason, and `improve` prints them, as the SessionStart message does without
        the reason."""
        last = self.last_run()
        self.assertIsNotNone(last, "no last_run was recorded")
        self.assertEqual((last["waiting"], last["reason"]), (waiting, reason))
        noun = "1 session waits" if waiting == 1 else f"{waiting} sessions wait"
        self.assertIn(f"{noun} for a review: {reason}.", self.improve().stdout.splitlines())
        self.assertIn(f"{noun} for a review - run improve", timers.message_of(timers.start_session(self.sandbox)))


class QuietRunTests(AutomaticReviewTestCase):
    """A34."""

    def test_given_a_pause_or_no_timer_when_the_timer_runs_then_it_ends_silently_without_the_lock(self):
        cases = {"paused": lambda: self.paused.write_text("{}", encoding="utf-8"),
                 "paused by a dangling link": lambda: self.paused.symlink_to(self.sandbox.root / "nowhere"),
                 "no service file": lambda: (timers.units_directory(self.sandbox) / timers.SERVICE).unlink()}
        for label, stop_the_timer in cases.items():
            with self.in_new_world(label):
                # Given
                self.sessions(3)
                stop_the_timer()

                # When
                result = self.auto()

                # Then
                self.assertRan(result)
                self.assertReviewed()
                self.assertFalse((self.sandbox.state / "worker.lock").exists(), "it took the run lock")

    def test_given_a_held_lock_when_the_timer_runs_then_it_ends_silently_without_waiting(self):
        self.sessions(3)
        for what in ("review", "ship", "cleanup", "fix"):
            with self.subTest(holder=what), held_worker_lock(self.sandbox, lock_content(what, "user")):
                # When
                began = time.monotonic()
                result = self.auto()
                elapsed = time.monotonic() - began

                # Then a run that waited for the lock, as `review` does for a cleanup, takes at least five seconds.
                self.assertRan(result)
                self.assertReviewed()
                self.assertLess(elapsed, CLEANUP_WAIT_SECONDS)

    def test_given_an_idle_session_when_the_timer_runs_then_it_is_reviewed_with_nothing_printed(self):
        # Given
        session, = self.sessions(3)

        # When
        result = self.auto()

        # Then
        self.assertRan(result)
        self.assertReviewed(session)
        self.assertEqual(self.only_note()["verdict"], "clean")
        self.assertEqual(self.sandbox.claude_runs()[0]["lock"]["started_by"], "timer")

    def test_given_nothing_to_review_when_the_timer_runs_then_nothing_is_printed(self):
        self.assertRan(self.auto())
        self.assertReviewed()

    def test_given_reviews_that_fail_when_the_timer_runs_then_each_is_one_line_on_stderr_and_in_the_log(self):
        # Given two agents that leave no note.
        first, second = self.sessions(3, 4, write=False)

        # When
        result = self.auto()

        # Then
        self.assertRan(result, code=1, failures=2)
        self.assertReviewed(first, second)

    def test_given_state_it_cannot_use_when_the_timer_runs_then_only_a_newer_version_is_no_failure(self):
        cases = {"newer": (lambda: write_state(self.sandbox, schema=99), 0),
                 "unusable": (lambda: (self.sandbox.state / "state.json").write_text("{", encoding="utf-8"), 1)}
        for label, (break_state, code) in cases.items():
            with self.in_new_world(label):
                # Given
                self.sessions(3)
                break_state()

                # When
                result = self.auto()

                # Then
                self.assertEqual((result.returncode, result.stdout), (code, ""), result.stderr)
                self.assertReviewed()
                self.assertNotEqual(self.worker_log().strip(), "")

    def test_given_a_configuration_that_does_not_parse_when_the_timer_runs_then_it_is_a_failure_that_names_it(self):
        # Given
        self.sessions(3)
        self.config.write_text("repos = [", encoding="utf-8")

        # When
        result = self.auto()

        # Then
        self.assertRan(result, code=1, failures=1)
        self.assertIn(f"{self.config} does not parse", result.stderr)
        self.assertReviewed()
        self.assertEqual((self.notes(), self.starts()), ([], []))

    def test_given_no_configuration_or_a_temporary_state_directory_when_the_timer_runs_then_it_exits_2(self):
        # Given
        self.sessions(3)

        # When / Then
        for label, env, said in (("temporary", {"IMPROVEMENT_LOOP_ALLOW_TEMP_STATE": ""}, "temporary"),
                                 ("not configured", {}, "improvement loop not configured")):
            with self.subTest(label):
                if label == "not configured":
                    self.config.unlink()
                result = self.auto(**env)
                self.assertEqual((result.returncode, result.stdout), (2, ""), result.stderr)
                self.assertIn(said, result.stderr)
                self.assertReviewed()


class IdleAndPausedTests(AutomaticReviewTestCase):
    """A35."""

    def test_given_a_session_used_in_the_last_two_hours_when_the_timer_runs_then_only_the_idle_one_is_reviewed(self):
        # Given one session on each side of the two hours.
        self.sessions(1.9)
        idle, = self.sessions(2.1)

        # When
        result = self.auto()

        # Then
        self.assertRan(result)
        self.assertReviewed(idle)
        self.assertEqual((self.last_run()["waiting"], self.last_run()["reason"]), (0, None))

    def test_given_a_session_used_again_during_an_earlier_review_when_its_turn_comes_then_it_is_left(self):
        for label in ("its transcript", "its subagent's"):
            with self.in_new_world(label):
                # Given
                first, second = self.sessions(3, 4)
                process, release = self.gated_auto(first)

                # When
                now = datetime.now(timezone.utc)
                if label == "its transcript":
                    set_mtime(second.path, now)
                else:
                    second.subagent("late", now)
                release()

                # Then
                self.assertRan(self.finish(process))
                self.assertReviewed(first)

    def test_given_a_stop_of_the_timer_during_a_review_when_it_ends_then_no_other_review_starts(self):
        stops = {"pause": (IMPROVE, "pause"), "timer off": (IMPROVE, "timer", "off"),
                 "uninstall": (INSTALL, "--uninstall")}
        for label, (script, *arguments) in stops.items():
            with self.in_new_world(label):
                # Given
                first, _ = self.sessions(3, 4)
                process, release = self.gated_auto(first)

                # When
                stopped = self.run_command(script, arguments, env=self.sandbox.env(TZ="UTC"))
                running = process.poll() is None
                release()
                self.finish(process)

                # Then
                self.assertSucceeded(stopped)
                self.assertTrue(running, "the running review was stopped")
                self.assertReviewed(first)
                note = self.only_note()
                self.assertEqual((note["session"], note["verdict"]), (first.session_id, "clean"))

    def test_given_a_pause_when_the_user_reviews_by_hand_then_it_runs(self):
        # Given
        session, = self.sessions(3)
        self.assertSucceeded(self.improve("pause"))

        # When
        result = self.review()

        # Then
        self.assertSucceeded(result)
        self.assertReviewed(session)
        self.assertTrue(self.paused.exists())


class LimitTests(AutomaticReviewTestCase):
    """A36."""

    def test_given_three_sessions_when_the_timer_runs_then_two_start_in_order_and_the_next_run_takes_the_third(self):
        # Given one session that leaves the seven days within a day.
        newest, older, expiring = self.sessions(3, 4, 6.2 * 24)

        # When / Then
        self.assertRan(self.auto())
        self.assertReviewed(expiring, newest)
        self.assertEqual((self.last_run()["waiting"], self.last_run()["reason"]), (0, None))

        # When / Then
        self.assertRan(self.auto())
        self.assertReviewed(expiring, newest, older)

    def test_given_ten_starts_today_when_the_timer_runs_then_none_starts_and_the_user_is_told(self):
        # Given one review by hand, and nine starts that left no note, as stopped and killed reviews do.
        zone, _ = noon_zone()
        by_hand, = self.sessions(3)
        self.assertSucceeded(self.review(TZ=zone))
        self.write_starts(*[self.now - timedelta(hours=11, minutes=minute) for minute in range(9)])
        waiting = self.sessions(4, 5, 6)

        # When
        result = self.auto(TZ=zone)

        # Then
        self.assertRan(result)
        self.assertReviewed(by_hand)
        self.assertWaiting(3, DAY_REASON)

        # When the user reviews by hand, no limit applies.
        self.assertSucceeded(self.review(TZ=zone))

        # Then
        self.assertReviewed(by_hand, *waiting)

    def test_given_nine_reviews_and_a_fix_run_started_today_when_the_timer_runs_then_none_starts(self):
        """K39 of Release 4.3: a fix run's start names its item and no session, and counts toward the day's ten."""
        # Given
        zone, _ = noon_zone()
        earlier = self.now - timedelta(hours=11)
        self.write_starts(*[earlier] * 9)
        at = earlier.isoformat(timespec="microseconds")
        with open(self.sandbox.state / "starts.jsonl", "a", encoding="utf-8") as starts:
            starts.write("\n" + json.dumps({"kind": "fix", "item": 1, "run_started": at, "at": at}))
        self.sessions(3)

        # When
        result = self.auto(TZ=zone)

        # Then
        self.assertRan(result)
        self.assertReviewed()
        self.assertWaiting(1, DAY_REASON)

    def test_given_nine_starts_today_and_ten_yesterday_when_the_timer_runs_then_one_starts(self):
        # Given
        zone, _ = noon_zone()
        self.write_starts(*[self.now - timedelta(hours=11)] * 9, *[self.now - timedelta(hours=13, minutes=1)] * 10)
        newest, _, _ = self.sessions(3, 4, 5)

        # When
        result = self.auto(TZ=zone)

        # Then
        self.assertRan(result)
        self.assertReviewed(newest)
        self.assertWaiting(2, DAY_REASON)

    def test_given_ten_starts_on_the_day_before_when_the_timer_runs_then_it_starts_again(self):
        # Given
        zone, _ = noon_zone()
        self.write_starts(*[self.now - timedelta(hours=13, minutes=1)] * 10)
        session, = self.sessions(3)

        # When / Then
        self.assertRan(self.auto(TZ=zone))
        self.assertReviewed(session)
        self.assertIsNone(self.last_run()["reason"])

    def test_given_starts_around_local_midnight_when_counted_then_the_local_day_decides(self):
        # Given a time zone eight hours behind UTC, at 19:00 on 23 December there.
        started_today = loop_function(self, "loop.runner", "started_today")
        previous = os.environ.get("TZ")
        self.addCleanup(self.set_zone, previous)
        self.set_zone("LOC8")
        now = datetime(2026, 12, 24, 3, tzinfo=timezone.utc).timestamp()
        counted = ("2026-12-23T08:00:00.000000+00:00", "2026-12-24T00:30:00.000000+00:00")
        others = ("2026-12-23T07:59:59.999999+00:00", "2026-12-22T20:00:00.000000+00:00")

        # When / Then
        self.assertEqual(started_today([{"session": "s", "run_started": at, "at": at} for at in counted + others], now),
                         len(counted))

    @staticmethod
    def set_zone(zone):
        if zone is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = zone
        time.tzset()

    def test_given_a_review_that_kills_improve_when_the_timer_runs_on_then_it_starts_twice_and_the_others_run(self):
        # Given
        killer, second, third = self.sessions(3, 4, 5)
        environment = {"STUB_CLAUDE_KILL_PARENT": json.dumps([killer.session_id])}

        # When
        for _ in range(2):
            self.assertEqual(self.auto(**environment).returncode, -signal.SIGKILL)
            self.assertTrue(wait_until(lambda: lock_is_free(self.sandbox.state / "worker.lock"), 20))
        result = self.auto(**environment)

        # Then
        self.assertRan(result)
        self.assertReviewed(killer, killer, second, third)
        self.assertEqual(len(self.starts()), 4)
        self.assertEqual([note["session"] for note in self.notes()], [second.session_id, third.session_id])


class UnopenedLogTests(AutomaticReviewTestCase):
    """A11 and A36: a session whose run log can't be opened isn't a start (R3-3, R3-6)."""

    def block_log(self, transcript):
        """Put a folder where the session's run log belongs. Return the start of the line that says so."""
        log = self.sandbox.state / "logs" / f"{transcript.session_id}.log"
        log.mkdir(parents=True)
        return f"{FAILURE_PREFIX}{transcript.short_id}  failed: couldn't open its log {log}: "

    def assertFailureLines(self, result, starts):
        """The run failed with one line for each of these, in this order, and no other."""
        self.assertRan(result, code=1, failures=len(starts))
        for line, start in zip(result.stderr.splitlines(), starts):
            self.assertTrue(line.startswith(start), line)

    def test_given_two_logs_that_cannot_be_opened_when_the_timer_runs_then_the_next_two_sessions_are_reviewed(self):
        # Given
        first, second, third, fourth, fifth = self.sessions(3, 4, 5, 6, 7)
        lines = [self.block_log(each) for each in (first, second)]

        # When / Then
        self.assertFailureLines(self.auto(), lines)
        self.assertReviewed(third, fourth)
        for entries in (self.starts(), self.notes()):
            self.assertEqual([entry["session"] for entry in entries], [third.session_id, fourth.session_id])

        # And neither used one of its two tries.
        listing = self.dry_run()
        for each in (first, second):
            self.assertEqual(listing.sessions[each.short_id].verdict, "would review")

        # When / Then each later run says the same and goes on.
        self.assertFailureLines(self.auto(), lines)
        self.assertReviewed(third, fourth, fifth)
        self.assertFailureLines(self.auto(), lines)
        self.assertReviewed(third, fourth, fifth)

    def test_given_nine_starts_today_when_two_logs_cannot_be_opened_then_the_tenth_review_still_starts(self):
        # Given
        zone, _ = noon_zone()
        self.write_starts(*[self.now - timedelta(hours=11)] * 9)
        first, second, third, _ = self.sessions(3, 4, 5, 6)
        lines = [self.block_log(each) for each in (first, second)]

        # When
        result = self.auto(TZ=zone)

        # Then
        self.assertFailureLines(result, lines)
        self.assertReviewed(third)
        self.assertWaiting(1, DAY_REASON)


class FailurePauseTests(AutomaticReviewTestCase):
    """A37."""

    def failed_notes(self, *notes):
        """Write notes that are (session, hours before now, fields), each by default a failed review's."""
        self.write_notes(*[{**self.note(session, self.ago(hours=hours), "failed"),
                            "at": self.ago(hours=hours).isoformat(), **fields} for session, hours, fields in notes])

    def test_given_notes_of_two_sessions_when_the_timer_runs_then_two_failures_in_a_row_pause_it_for_a_day(self):
        unapplied = {"verdict": "clean", "unapplied": "ValueError: bad"}
        cases = {"two sessions failed": ((("a", 30, {}), ("b", 23.9, {})), False),
                 "over 24 hours ago": ((("a", 30, {}), ("b", 24.1, {})), True),
                 "one couldn't be applied": ((("a", 2, {}), ("b", 1, unapplied)), False),
                 "a follow-up failed": ((("a", 2, {}), ("b", 1, {"run": "follow-up"})), False),
                 "one session failed twice": ((("a", 2, {}), ("a", 1, {})), True),
                 "a success between": ((("a", 3, {}), ("c", 2, CLEAN), ("b", 1, {})), True)}
        for label, (notes, starts) in cases.items():
            with self.in_new_world(label):
                # Given notes of sessions that no transcript has, and one session to review.
                others = {name: self.session(self.api) for name in "abc"}
                self.failed_notes(*[(others[name], hours, fields) for name, hours, fields in notes])
                session, = self.sessions(3)

                # When
                result = self.auto()

                # Then
                self.assertRan(result)
                self.assertReviewed(*[session] if starts else [])
                if starts:
                    self.assertIsNone(self.last_run()["reason"])

    def test_given_the_pause_when_the_user_looks_then_the_reason_gives_its_local_end(self):
        # Given
        zone, distance = noon_zone()
        self.failed_notes((self.session(self.api), 2, {}), (self.session(self.api), 1, {}))
        self.sessions(3)

        # When
        self.auto(TZ=zone)

        # Then
        end = self.listed_time(self.ago(hours=1) + timedelta(hours=24) + distance)
        self.assertWaiting(1, FAILING_REASON.format(end=end))

    def test_given_a_failed_review_when_the_next_one_in_the_run_fails_then_the_run_stops(self):
        # Given one failed note of another session, so the run's first failure is the second in a row.
        self.failed_notes((self.session(self.api), 1, {}))
        first, second = self.sessions(3, 4, write=False)

        # When
        result = self.auto()

        # Then
        self.assertRan(result, code=1, failures=1)
        self.assertReviewed(first)
        self.assertEqual(self.last_run()["waiting"], 1)
        self.assertRegex(self.last_run()["reason"], r"^the last 2 reviews failed, so automatic reviews start again at ")

        # When / Then the next run starts nothing either.
        self.agent_writes(second)
        self.assertRan(self.auto())
        self.assertReviewed(first)

    def test_given_one_session_that_fails_twice_when_the_timer_runs_on_then_the_others_are_reviewed(self):
        # Given
        failing, = self.sessions(3, write=False)
        for _ in range(2):
            self.assertRan(self.auto(), code=1, failures=1)
        other, = self.sessions(4)

        # When
        result = self.auto()

        # Then
        self.assertRan(result)
        self.assertReviewed(failing, failing, other)

    def test_given_reviews_stopped_by_signals_when_the_timer_runs_on_then_they_leave_no_note_and_no_pause(self):
        # Given the reviews of two sessions stopped in a row, one of them twice.
        first, second = self.sessions(3, 4)
        stops = ((first, signal.SIGTERM), (first, signal.SIGINT), (second, signal.SIGHUP))
        for session, number in stops:
            process, _ = self.gated_auto(session)
            process.send_signal(number)
            result = self.finish(process)
            self.assertRan(result, code=1, failures=1)
            self.assertEqual(result.stderr, f"{FAILURE_PREFIX}stopped by {number.name}; {session.short_id} wasn't "
                                            "reviewed\n")
        self.assertEqual(self.notes(), [])

        # When
        result = self.auto()

        # Then
        self.assertRan(result)
        self.assertReviewed(first, first, second, second)
        self.assertEqual(self.only_note()["session"], second.session_id)

    def test_given_the_pause_when_a_manual_review_succeeds_then_automatic_reviews_start_again(self):
        # Given
        self.failed_notes((self.session(self.api), 2, {}), (self.session(self.api), 1, {}))
        first, second = self.sessions(3, 4)
        self.assertRan(self.auto())
        self.assertReviewed()

        # When
        self.assertSucceeded(self.review(first.short_id))
        result = self.auto()

        # Then
        self.assertRan(result)
        self.assertReviewed(first, second)


class UnattendedRunTests(AutomaticReviewTestCase):
    """A38."""

    @unittest.skipUnless(sys.platform == "linux", "only Linux needs bwrap")
    def test_given_no_bwrap_when_the_timer_runs_then_no_note_is_written_and_the_reason_is_recorded(self):
        # Given
        self.sessions(3, 4)
        (self.sandbox.bin / "bwrap").unlink()

        # When
        result = self.auto()

        # Then
        self.assertRan(result, code=1, failures=1)
        self.assertEqual(result.stderr, f"{FAILURE_PREFIX}missing required tools: bwrap\n")
        self.assertNothingStarted()
        self.assertWaiting(2, TOOLS_REASON)

    def test_given_no_git_when_the_timer_runs_then_the_tools_reason_and_the_idle_sessions_are_recorded(self):
        # Given two idle sessions, one in use, and a file that a run that selected would count as unreadable.
        idle = self.sessions(3, 4)
        self.sessions(1)
        (idle[0].folder / "unexpected.jsonl").write_text("{}\n", encoding="utf-8")
        (self.sandbox.bin / "git").unlink()

        # When
        result = self.auto()

        # Then
        self.assertRan(result, code=1, failures=1)
        self.assertEqual(result.stderr, f"{FAILURE_PREFIX}missing required tools: git\n")
        self.assertNothingStarted()
        last = self.last_run()
        self.assertIsNotNone(last, "no last_run was recorded")
        self.assertEqual({name: last[name] for name in LAST_RUN_KEYS - {"at"}},
                         {"unreadable": 0, "not_read": 0, "waiting": 2, "reason": TOOLS_REASON})
        self.assertTrue(lock_is_free(self.sandbox.state / "worker.lock"))

        # And once git is back, `improve` shows it.
        self.sandbox.install_tools(("git",))
        self.assertWaiting(2, TOOLS_REASON)

    def test_given_low_disk_when_the_timer_runs_then_no_note_is_written_and_the_reason_is_recorded(self):
        # Given
        self.sessions(3)

        # When
        result = self.auto(IMPROVEMENT_LOOP_MIN_FREE=MORE_THAN_ANY_DISK)

        # Then
        self.assertRan(result, code=1, failures=1)
        self.assertRegex(result.stderr, r"only \d+\.\d GiB are free in \S+; a review needs 2 GiB")
        self.assertNothingStarted()
        self.assertWaiting(1, DISK_REASON.format(state=self.sandbox.state))

    def assertNothingStarted(self):
        self.assertReviewed()
        self.assertEqual((self.notes(), self.starts()), ([], []))

    def test_given_a_ready_fix_when_the_timer_runs_then_no_fix_is_made_nothing_is_pushed_and_no_gh_runs(self):
        """Also R4-A58: `--auto` starts reviews only, and keeps no branch that one names."""
        # Given a fix of an allowed kind that is ready to ship, and an idle session whose review names a branch for a
        # finding that another session showed.
        fixtures.write_files(self.api, {"docs/guide.md": "First line.\n"})
        fixtures.commit_all(self.sandbox, self.api, "Add the guide")
        self.git(self.api, "push", "-q", "origin", "main")
        ready = "auto-improve/api-20261217110000"
        fixtures.create_branch(self.sandbox, fixtures.create_clone(self.sandbox, "api"), ready,
                               {"docs/guide.md": "First line, better.\n"})
        self.assertSucceeded(self.improve())
        self.assertEqual([item["reason"] for item in self.stored_items().values()], ["ready-to-ship"])
        session, = self.sessions(4)
        named = self.agent_makes_a_fix(session, "The second cause.")
        bare = fixtures.bare_path(self.sandbox, "api")
        before = fixtures.local_refs(self.sandbox, bare)
        git_log = install_stub_git(self.sandbox.bin, self.sandbox.root)

        # When
        result = self.auto()

        # Then
        self.assertRan(result)
        self.assertReviewed(session)
        self.assertEqual([(item["state"], (item["change"] or {}).get("branch"), item["count"])
                          for item in self.stored_items().values()], [("waiting", ready, 1), ("open", None, 2)])
        self.assertIsNone(fixtures.quarantine_sha(self.sandbox, "api", named))
        self.assertEqual(self.sandbox.gh_calls(), [])
        self.assertEqual(fixtures.local_refs(self.sandbox, bare), before)
        calls = read_json_lines(git_log)
        self.assertNotEqual(calls, [])
        self.assertEqual([call["argv"] for call in calls if "push" in call["argv"]], [])


class LastRunTests(AutomaticReviewTestCase):
    """R3-25: which runs write `last_run`, and what it holds."""

    def test_given_an_unreadable_session_when_each_kind_of_run_ends_then_all_but_a_single_review_record_it(self):
        for arguments, recorded in {("--auto",): True, (): True, ("the session",): False}.items():
            with self.in_new_world(arguments):
                # Given
                session, = self.sessions(3)
                unreadable = self.session(self.api)
                unreadable.lines = [b"not JSON"]
                unreadable.write(self.end)
                began = datetime.now(timezone.utc) - timedelta(seconds=1)

                # When
                names = [session.short_id] if arguments == ("the session",) else arguments
                self.assertSucceeded(self.review(*names))

                # Then
                last = self.last_run()
                if not recorded:
                    self.assertIsNone(last)
                    continue
                self.assertIsNotNone(last, "no last_run was recorded")
                self.assertEqual(set(last), LAST_RUN_KEYS)
                self.assertEqual({name: last[name] for name in LAST_RUN_KEYS - {"at"}},
                                 {"unreadable": 1, "not_read": 0, "waiting": 0, "reason": None})
                self.assertTrue(began <= datetime.fromisoformat(last["at"]) <= datetime.now(timezone.utc), last)


if __name__ == "__main__":
    unittest.main()
