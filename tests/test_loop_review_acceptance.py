"""Acceptance tests for reviews by hand (Release 3 of the improvement-loop redesign): what `improve review` does and
prints, the run lock, notes, starts and signals.

Most cases run loop/improve.py as a process, with `claude` stubbed and GitHub served by local bare repositories. The
others call the functions that "Interfaces for Release 3" names. The requirements are "Release 3" and its rules in
docs/design/improvement-loop-redesign.md; A-n names a row of its acceptance table. The clones and git variables are in
tests/test_loop_review_git_acceptance.py, and what only the timer's runs do is tested apart from these.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import importlib
import itertools
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import textwrap
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import (  # noqa: E402
    PLUGIN_ROOT, REAL_GIT, install_git_call_logger, install_stub_git, patched_command, read_json_lines, run,
)
from session_fixtures import Transcript, set_mtime  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    IMPROVE, held_worker_lock, item_document, lock_content, lock_is_free, process_alive, seed_finding, session_entry,
    stop_process, wait_until, write_state,
)
from test_loop_sessions_acceptance import OTHER, SessionsTestCase  # noqa: E402

CONTROL_TEXT = re.compile("[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
REVIEW, REVIEW_SESSION, AUTO = "review", "review <session>", "review --auto"
BY_HAND = (REVIEW, REVIEW_SESSION)
TWICE_FAILED = "skipped: its last two reviews failed or were stopped"
NOTHING_TO_REVIEW = "Nothing to review. improve review --dry-run says why for each session."
AGENT_REFUSAL = ("run improve review in your own terminal; it spends tokens, and agent sessions only preview it with "
                 "--dry-run")
LOW_DISK = re.compile(r"only \d+\.\d GiB are free in (\S+); a review needs 2 GiB")
MORE_THAN_ANY_DISK = str(10 ** 18)
CLONE_REFSPEC = "+refs/remotes/origin/*:refs/remotes/origin/*"
PROCESS_SECONDS = 60
CLEAN = {"verdict": "clean", "findings": []}


def loop_module(case, name):
    """Import a module of the loop, or fail the test when this version doesn't have it."""
    if str(PLUGIN_ROOT) not in sys.path:
        sys.path.insert(0, str(PLUGIN_ROOT))
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as error:
        case.fail(f"{name} doesn't exist: {error}")


def loop_function(case, module, name):
    found = getattr(loop_module(case, module), name, None)
    if found is None:
        case.fail(f"{module}.{name} doesn't exist")
    return found


def seconds_of(text):
    return datetime.fromisoformat(text).timestamp()


def heed_stop_signals():
    """Undo, in a new child, the ignored SIGINT or SIGHUP that a background shell or nohup passes on."""
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGHUP, signal.SIG_DFL)


class ManualReviewTestCase(SessionsTestCase):
    """The configured repo `api`, now a checkout of a stub GitHub repo, and runs of each command that reviews."""

    def setUp(self):
        super().setUp()
        self.agent_notes, self.agent_commits = {}, []

    def new_repo(self, name, files=None, commits=True):
        when = self.ago(days=60).isoformat()
        return fixtures.create_checkout(self.sandbox, name, {"README.md": f"{name}\n", **(files or {})},
                                        extra_env={"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})

    def new_world(self):
        self.sandbox = self.new_sandbox()
        self.claude_dir = self.sandbox.home / ".claude"
        self.agent_notes, self.agent_commits = {}, []
        self.api = self.new_repo("api")
        self.configure(self.api)

    @contextmanager
    def in_new_world(self, *variant):
        """A subtest for one path or variant of a case, with a sandbox of its own."""
        with self.subTest(variant):
            self.new_world()
            yield

    # The agent

    def agent_writes(self, transcript, note=None):
        """Have the stub agent leave this note, a clean one by default. Without a call it leaves none."""
        self.agent_notes[transcript.session_id] = [{"session": transcript.session_id, **(note or CLEAN)}]
        return transcript

    def finding(self, cause="The guide repeats a step.", **fields):
        return {"cause": cause, "source": "docs/guide.md", "target": str(self.api), **fields}

    def noted(self, *findings):
        return {"verdict": "note-only", "findings": list(findings) or [self.finding()]}

    def agent_makes_a_fix(self, transcript, cause="The guide repeats a step.", second=0):
        """Have the agent commit a fix for api on a branch and name it in its note. It is for a finding with this cause
        that an earlier session showed, so the fix is due. Return the branch."""
        number = seed_finding(self.sandbox, "api", summary=cause)
        branch = f"auto-improve/api-202612171200{second:02d}"
        self.agent_commits.append({"branch": branch, "files": {"docs/fix.md": "Fixed.\n"},
                                   "session": transcript.session_id})
        self.agent_writes(transcript, {"verdict": "changed", "findings": [
            self.finding(cause, same_as=number, branch=branch)]})
        return branch

    def block_the_import_of(self, transcript):
        """Make applying this session's note fail: reading its clone's objects waits for a FIFO until the import's
        limit (K17 of Release 4.3)."""
        self.agent_makes_a_fix(transcript)
        return {"STUB_CLAUDE_FIFO": json.dumps({"on": transcript.session_id,
                                                "path": "objects/info/alternates"}),
                "IMPROVEMENT_LOOP_IMPORT_TIMEOUT": "1"}

    def agent_environment(self, **env):
        return {"TZ": "UTC", "IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(),
                "STUB_CLAUDE_NOTE": json.dumps(self.agent_notes), "STUB_CLAUDE_COMMIT": json.dumps(self.agent_commits),
                **env}

    # Sessions

    def session_with_work(self, cause="By hand", repo=None, **times):
        """A session that qualifies, because the user committed in its repo after it started."""
        repo = repo or self.api
        transcript = self.saved_session(repo, **times)
        self.commit(repo, cause, self.ago(minutes=40))
        return transcript

    # Running

    def review(self, *arguments, **env):
        result = self.improve("review", *arguments, **self.agent_environment(**env))
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def run_path(self, path, transcript, **env):
        """Review the session with one of the commands. `--auto` needs turn_timer_on()."""
        arguments = {REVIEW: (), REVIEW_SESSION: (transcript.short_id,), AUTO: ("--auto",)}[path]
        return self.review(*arguments, **env)

    def turn_timer_on(self):
        """Make the file that says the timer is on (R3-23)."""
        service = self.sandbox.home / ".config" / "systemd" / "user" / "improvement-loop.service"
        service.parent.mkdir(parents=True, exist_ok=True)
        service.touch()
        return service

    def launch(self, relative, *arguments, **env):
        """Start a command in the background. The cleanup kills it, and the agents it left, if they still run."""
        process = subprocess.Popen(
            [sys.executable, str(PLUGIN_ROOT / relative), *arguments],
            env=self.sandbox.env(**self.agent_environment(**env)), cwd=self.sandbox.root, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, preexec_fn=heed_stop_signals)
        self.addCleanup(self.stop, process)
        return process

    def stop(self, process):
        if process.poll() is None:
            process.kill()
            for run in self.sandbox.claude_runs():
                stop_process(run["pid"])
        process.communicate()

    def finish(self, process):
        stdout, stderr = process.communicate(timeout=PROCESS_SECONDS)
        self.assertNotIn("Traceback", stdout + stderr)
        return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)

    def start_gated(self, relative, *arguments, on, **env):
        """Start a command and wait until the agent for the session `on` has done its work and waits.

        Return the process and a function that lets the agent end."""
        gate = {name: str(self.sandbox.root / f"{on.short_id}.{name}") for name in ("ready", "release")}
        # An agent whose loop process died without killing it ends once its gate opens.
        self.addCleanup(lambda path: path.parent.is_dir() and path.touch(), Path(gate["release"]))
        for path in gate.values():
            Path(path).unlink(missing_ok=True)
        process = self.launch(relative, *arguments, STUB_CLAUDE_GATE=json.dumps({**gate, "on": on.session_id}), **env)
        wait_until(lambda: Path(gate["ready"]).exists() or process.poll() is not None, 20)
        if not Path(gate["ready"]).exists():
            process.kill()
            stdout, stderr = process.communicate()
            self.fail(f"no review of the session started:\n{stdout}{stderr}\n{self.worker_log()}")
        return process, Path(gate["release"]).touch

    # Reading what is left

    def notes(self):
        return read_json_lines(self.sandbox.state / "notes.jsonl")

    def only_note(self):
        notes = self.notes()
        self.assertEqual(len(notes), 1, notes)
        return notes[0]

    def runs(self):
        """The sessions the agent was started for, in order."""
        return [run["session"] for run in self.sandbox.claude_runs()]

    def inputs(self):
        """The JSON input of each run, in order."""
        return [run["input"] for run in self.sandbox.claude_runs()]

    def worker_log(self):
        path = self.sandbox.state / "logs" / "worker.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    @property
    def starts_file(self):
        return self.sandbox.state / "starts.jsonl"

    def starts(self):
        """Every recorded start, in order."""
        return read_json_lines(self.starts_file) if self.starts_file.is_file() else []

    def write_starts(self, transcript, *moments):
        """Record a start of the session at each of these times, as runs that left no note would have."""
        self.starts_file.write_text("".join("\n" + json.dumps(
            {"session": transcript.session_id, "run_started": moment.isoformat(timespec="microseconds"),
             "at": moment.isoformat(timespec="microseconds")}) for moment in moments), encoding="utf-8")

    def replace_notes_with_a_directory(self):
        """Make every append to notes.jsonl fail."""
        notes = self.sandbox.state / "notes.jsonl"
        if not notes.is_dir():
            notes.unlink(missing_ok=True)
            notes.mkdir()
        return notes

    def failed_runs(self):
        result = self.improve("--json")
        self.assertSucceeded(result)
        return json.loads(result.stdout)["warnings"]["failed_runs"]

    # Checking

    def listed_time(self, moment):
        return f"{moment:%Y-%m-%d %H:%M}"

    def start_line(self, transcript, project="api", end=None, follow_up=False):
        tail = " (follow-up)" if follow_up else ""
        return f"{transcript.short_id}  {project}  {self.listed_time(end or self.end)}  reviewing{tail}"

    def assertPrinted(self, result, *lines, code=0):
        """The command printed exactly these lines on stdout and exited with the code."""
        self.assertEqual((result.stdout.splitlines(), result.returncode), (list(lines), code),
                         f"stderr:\n{result.stderr}\nworker.log:\n{self.worker_log()}")

    def assertNoLastRun(self):
        path = self.sandbox.state / "state.json"
        self.assertIsNone(json.loads(path.read_text(encoding="utf-8")).get("last_run") if path.exists() else None)

    def assertNothingReviewed(self):
        self.assertEqual((self.runs(), self.notes(), self.starts()), ([], [], []))

    def assertCleanedUp(self):
        """No run directory and no held lock is left."""
        runs = self.sandbox.state / "runs"
        self.assertEqual(list(runs.iterdir()) if runs.exists() else [], [])
        self.assertTrue(lock_is_free(self.sandbox.state / "worker.lock"))

    def assertItemCauses(self, *causes):
        path = self.sandbox.state / "state.json"
        items = json.loads(path.read_text(encoding="utf-8"))["items"].values() if path.exists() else []
        self.assertEqual(sorted(item["summary"] for item in items), sorted(causes))


class ReviewEverySessionTests(ManualReviewTestCase):
    """A1."""

    def test_given_a_short_recent_session_when_reviewed_by_hand_then_it_is_reviewed_without_the_two_hour_wait(self):
        # Given one user turn, idle for 30 minutes, and a commit by the user on another branch.
        start, end = self.ago(hours=1), self.ago(minutes=30)
        transcript = self.agent_writes(self.saved_session(self.api, start=start, end=end))
        self.git(self.api, "switch", "-q", "-c", "feature/later")
        self.commit(self.api, "By hand", self.ago(minutes=20))
        self.git(self.api, "switch", "-q", "main")

        # When
        result = self.review()

        # Then
        self.assertPrinted(result, "Reviewing 1 session; Ctrl+C stops.", self.start_line(transcript, end=end),
                           f"{transcript.short_id}  done: nothing found", "Reviewed 1 session.")
        self.assertEqual(self.runs(), [transcript.session_id])
        self.assertEqual(self.only_note()["verdict"], "clean")
        self.assertCleanedUp()

    def test_given_several_sessions_when_reviewed_then_expiring_ones_go_first_and_each_outcome_has_its_line(self):
        """Also R3-3's order, and the exit code when one review fails."""
        # Given two sessions that leave the seven-day window within a day, and two newer ones.
        ends = [self.ago(days=6, hours=2), self.ago(hours=5), self.ago(days=6, hours=12), self.ago(hours=3)]
        soon, older, sooner, newest = [self.saved_session(self.api, start=end - timedelta(hours=1), end=end)
                                       for end in ends]
        self.commit(self.api, "By hand", self.ago(minutes=40))
        self.agent_writes(sooner, self.noted(self.finding("First."), self.finding("Second.")))
        self.agent_writes(soon, self.noted(self.finding("Third.")))
        self.agent_writes(older)

        # When
        result = self.review()

        # Then
        log = self.sandbox.state / "logs" / f"{newest.session_id}.log"
        self.assertPrinted(
            result, "Reviewing 4 sessions; Ctrl+C stops.",
            self.start_line(sooner, end=ends[2]), f"{sooner.short_id}  done: items #1, #2",
            self.start_line(soon, end=ends[0]), f"{soon.short_id}  done: item #3",
            self.start_line(newest, end=ends[3]), f"{newest.short_id}  failed: no valid note; see {log}",
            self.start_line(older, end=ends[1]), f"{older.short_id}  done: nothing found",
            "Reviewed 4 sessions; 1 failed.", code=1)
        self.assertTrue(log.is_file(), "the run's log isn't where the line says")
        self.assertItemCauses("First.", "Second.", "Third.")

    def test_given_a_review_by_hand_when_it_adds_an_item_then_the_item_has_the_utc_date_the_run_started(self):
        """R3-6. Its last activity is on an earlier date."""
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                transcript = self.saved_session(self.api, start=self.ago(days=2, hours=1), end=self.ago(days=2))
                self.commit(self.api, "By hand", self.ago(minutes=40))
                self.agent_writes(transcript, self.noted())

                # When: 14 hours from UTC, so that the local date differs for most of the day.
                self.assertSucceeded(self.run_path(path, transcript, TZ="FAR-14"))

                # Then
                started = datetime.fromisoformat(self.only_note()["run_started"]).astimezone(timezone.utc)
                (item,) = json.loads((self.sandbox.state / "state.json").read_text(encoding="utf-8"))["items"].values()
                self.assertEqual([(each["id"], each["date"]) for each in item["sessions"]],
                                 [(transcript.session_id, f"{started:%Y-%m-%d}")])

    def test_given_no_session_that_qualifies_when_reviewed_then_it_says_so_and_needs_no_sandbox(self):
        # Given a session without commits, and no bwrap: the tools are checked only when there is a session to review.
        self.saved_session(self.api)
        (self.sandbox.bin / "bwrap").unlink()

        # When
        result = self.review()

        # Then
        self.assertPrinted(result, NOTHING_TO_REVIEW)
        self.assertNothingReviewed()

    def test_given_last_activities_when_ordered_then_the_expiring_ones_come_first_and_ties_go_by_id(self):
        # Given
        order = loop_function(self, "loop.runner", "order")
        now, day = 1_800_000_000.0, 86400
        activities = {"new": now - 60, "b-tie": now - 3600, "a-tie": now - 3600, "six-days": now - 6 * day,
                      "just-inside": now - 6 * day + 1, "oldest": now - 6.5 * day}

        # When / Then
        self.assertEqual(order(activities, now), ["oldest", "six-days", "new", "a-tie", "b-tie", "just-inside"])


class ReviewOneSessionTests(ManualReviewTestCase):
    """A2."""

    def test_given_a_session_without_commits_when_named_in_any_form_then_only_it_is_reviewed(self):
        for form in ("short", "whole", "upper case"):
            with self.in_new_world(form):
                # Given
                transcript = self.agent_writes(self.saved_session(self.api))
                self.agent_writes(self.saved_session(self.api))
                argument = {"short": transcript.short_id, "whole": transcript.session_id,
                            "upper case": transcript.short_id.upper()}[form]

                # When
                result = self.review(argument)

                # Then
                self.assertPrinted(result, "Reviewing 1 session; Ctrl+C stops.", self.start_line(transcript),
                                   f"{transcript.short_id}  done: nothing found", "Reviewed 1 session.")
                self.assertEqual(self.runs(), [transcript.session_id])

    def test_given_a_session_in_no_configured_repo_when_named_then_it_is_reviewed(self):
        """Rule 4 of 7.2 is skipped too."""
        # Given
        transcript = self.agent_writes(self.saved_session(self.new_repo("elsewhere")))

        # When
        result = self.review(transcript.short_id)

        # Then
        self.assertSucceeded(result)
        self.assertIn(self.start_line(transcript, project="elsewhere"), result.stdout.splitlines())

    def follow_up_due(self):
        """A reviewed session with nothing new, whose model commit was changed again after the review."""
        transcript = self.session(self.api)
        sha = self.commit(self.api, "By the model", self.ago(hours=4), files={"app.py": "one\n"})
        self.print_commit(transcript, self.api, sha, self.ago(hours=4))
        self.save(transcript)
        self.write_notes(self.note(transcript, self.ago(hours=2), reviewed_through=self.end.isoformat()))
        self.commit(self.api, "Rework", self.ago(minutes=30), email=OTHER, files={"app.py": "two\n"})
        return self.agent_writes(transcript)

    def test_given_a_follow_up_that_is_due_when_reviewed_then_it_runs_once_and_is_marked(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                transcript = self.follow_up_due()

                # When
                result = self.run_path(path, transcript)
                again = self.review(transcript.short_id)

                # Then
                self.assertPrinted(result, "Reviewing 1 session; Ctrl+C stops.",
                                   self.start_line(transcript, follow_up=True),
                                   f"{transcript.short_id}  done: nothing found", "Reviewed 1 session.")
                self.assertEqual([note["run"] for note in self.notes()], ["review", "follow-up"])
                self.assertEqual([each["mode"] for each in self.inputs()], ["follow-up"])
                self.assertPrinted(again, f"nothing new to review in {transcript.short_id}")

    def test_given_a_reviewed_session_with_nothing_new_when_named_then_it_says_so(self):
        # Given
        transcript = self.saved_session(self.api)
        self.write_notes(self.note(transcript, self.ago(hours=2)))

        # When
        result = self.review(transcript.short_id)

        # Then
        self.assertPrinted(result, f"nothing new to review in {transcript.short_id}")
        self.assertEqual(self.runs(), [])

    def assertRefused(self, argument, message, code=2):
        result = self.review(argument)
        self.assertRefusedWith(result, message, code)
        self.assertNothingReviewed()

    def test_given_an_argument_that_is_no_session_id_when_reviewed_then_it_is_refused(self):
        self.session_with_work()
        for argument in ("abc", "0b6c2f1", "0b6c2f1e0", "0b6c2f1g", "0b6c2f1e-0000-4000-8000-00000000000g",
                         "0b6c2f1e000040008000000000000001", "../../../etc/passwd"):
            with self.subTest(argument=argument):
                self.assertRefused(argument, f"improve: {argument} isn't a session id; give the whole id or its first "
                                             "8 characters")

    def test_given_an_id_no_recent_session_has_when_reviewed_then_it_is_refused(self):
        # Given a session idle for more than seven days, and an id nothing has.
        self.session_with_work()
        idle = self.saved_session(self.api, start=self.ago(days=9), end=self.ago(days=8))
        unknown = Transcript(self.claude_dir)

        for argument in (idle.short_id, idle.session_id, unknown.short_id, unknown.session_id):
            with self.subTest(argument=argument):
                self.assertRefused(argument, f"improve: no session {argument} was active in the last seven days")

    def test_given_two_sessions_with_the_same_first_characters_when_named_then_only_the_whole_id_works(self):
        # Given
        one, two = [self.saved_session(self.api, session_id=f"0b6c2f1e-0000-4000-8000-00000000000{number}")
                    for number in (1, 2)]
        self.agent_writes(two)

        # When / Then
        self.assertRefused(one.short_id, "improve: 0b6c2f1e matches more than one session; give the whole id")
        self.assertSucceeded(self.review(two.session_id))
        self.assertEqual(self.runs(), [two.session_id])

    def test_given_a_session_the_loop_may_not_review_when_named_then_it_is_refused(self):
        # Given
        self.configure(self.api, installed=self.ago(days=2))
        own = self.saved_session(self.sandbox.state / "runs" / "r1")
        early = self.saved_session(self.api, start=self.ago(days=3, hours=1), end=self.ago(days=3))

        # When / Then
        self.assertRefused(own.short_id, f"improve: session {own.short_id} is one of the loop's own runs")
        self.assertRefused(early.short_id,
                           f"improve: session {early.short_id} was last active before the loop was installed")

    def test_given_a_transcript_that_cannot_be_read_when_named_then_it_exits_1_with_the_reason(self):
        # Given
        transcript = Transcript(self.claude_dir)
        transcript.raw(b"not json")
        transcript.write(self.end)

        # When / Then
        self.assertRefused(
            transcript.short_id,
            f"improve: can't read session {transcript.short_id}: no line with a time and a folder", code=1)


class RunLockTests(ManualReviewTestCase):
    """A3."""

    def setUp(self):
        super().setUp()
        # A time zone in which it is about noon now, so that "today" can't change while a test runs.
        self.west = datetime.now(timezone.utc).hour - 12
        self.transcript = self.agent_writes(self.session_with_work())

    def here(self, moment):
        return moment - timedelta(hours=self.west)

    def held_message(self, what, starter, time):
        return f"A {what} started at {time} by {starter} is running. Try again when it ends; run improve to see it."

    def refusal(self, arguments, message):
        """Run the command, check that it exits 3 with the message on stderr, and return that."""
        result = self.improve(*arguments, **self.agent_environment(TZ=f"LOC{self.west}"))
        self.assertRefusedWith(result, message, 3)
        return result.stderr

    def assertTurnedAway(self, arguments, message):
        self.assertNotIn("may still hold the lock", self.refusal(arguments, message))
        self.assertNothingReviewed()

    def test_given_a_run_that_holds_the_lock_when_another_starts_then_it_names_the_holder_and_exits_3(self):
        started = datetime.now(timezone.utc) - timedelta(minutes=10)
        today, yesterday = f"{self.here(started):%H:%M}", started - timedelta(days=1)
        holders = {
            "the timer's review": ("review", "timer", started, self.held_message("review", "the timer", today)),
            "the user's ship": ("ship", "user", started, self.held_message("ship", "you", today)),
            "a 0.4.1 worker": ("review", "session-end", started,
                           self.held_message("review", "a session that ended", today)),
            "a run from yesterday": ("review", "timer", yesterday, self.held_message(
                "review", "the timer", f"{self.here(yesterday):%Y-%m-%d %H:%M}")),
        }
        for name, (what, starter, moment, message) in holders.items():
            for arguments in (("review",), ("review", self.transcript.short_id), ("ship",)):
                with self.subTest(holder=name, command=arguments), held_worker_lock(
                        self.sandbox, lock_content(what, starter, moment.isoformat())) as lock:
                    held = lock.read_text(encoding="utf-8")
                    self.assertTurnedAway(arguments, message)
                    self.assertEqual(lock.read_text(encoding="utf-8"), held)

    def test_given_a_killed_holder_whose_stray_process_keeps_the_lock_when_another_starts_then_it_says_so(self):
        # Given a run whose agent left a process outside its group, which outlives the run and the agent.
        stray = self.sandbox.root / "stray.pid"
        holder, _ = self.start_gated(IMPROVE, "review", on=self.transcript,
                                     STUB_CLAUDE_ESCAPED_CHILD_PID_FILE=str(stray))
        self.addCleanup(stop_process, int(stray.read_text(encoding="utf-8")))
        holder.kill()
        (agent,) = self.sandbox.claude_runs()
        stop_process(agent["pid"])
        holder.communicate(timeout=PROCESS_SECONDS)
        self.assertTrue(wait_until(lambda: not process_alive(agent["pid"]), 5), "the agent still runs")
        lock = self.sandbox.state / "worker.lock"
        self.assertFalse(lock_is_free(lock), "the stray process did not keep the lock")
        held = json.loads(lock.read_text(encoding="utf-8"))
        self.assertEqual(held["pid"], holder.pid)
        started = datetime.fromisoformat(held["started_at"]).astimezone(timezone.utc)
        message = (self.held_message("review", "you", f"{self.here(started):%H:%M}")
                   + " A process started by the agent may still hold the lock.")

        # When / Then
        for arguments in (("review",), ("review", self.transcript.short_id), ("ship",)):
            with self.subTest(command=arguments):
                self.refusal(arguments, message)
        self.assertEqual((self.runs(), self.notes()), ([self.transcript.session_id], []))

    def test_given_a_held_lock_that_names_no_run_when_another_starts_then_it_says_so(self):
        """R3-4: the file of an agent's process that outlived a finished run."""
        message = "A process started by an earlier run still holds the run lock. Try again when it ends."
        for content in ("", "{"):
            with self.subTest(content=content), held_worker_lock(self.sandbox, content):
                self.assertNotIn("is running", self.refusal(("review",), message))
        self.assertNothingReviewed()

    def test_given_a_cleanup_that_ends_when_reviewing_then_the_review_waits_for_it(self):
        # Given
        with held_worker_lock(self.sandbox, lock_content("cleanup", "user")) as lock:
            process = self.launch(IMPROVE, "review")
            # Outliving this wait shows that review did not refuse at once; the lock is let go inside five seconds.
            with self.assertRaises(subprocess.TimeoutExpired, msg="review did not wait for the cleanup"):
                process.wait(timeout=1)
            self.assertEqual(self.runs(), [])
            lock.write_text("", encoding="utf-8")

        # When / Then
        self.assertSucceeded(self.finish(process))
        self.assertEqual(self.runs(), [self.transcript.session_id])

    def test_given_a_cleanup_that_does_not_end_when_reviewing_then_it_gives_up_after_five_seconds(self):
        """Takes over five seconds, which is the wait R3-5 sets."""
        started = datetime.now(timezone.utc)
        with held_worker_lock(self.sandbox, lock_content("cleanup", "user", started.isoformat())):
            self.assertTurnedAway(("review",), self.held_message("cleanup", "you", f"{self.here(started):%H:%M}"))

    def test_given_each_command_when_it_reviews_then_the_lock_names_who_started_it(self):
        """R3-4."""
        for path, starter in ((REVIEW, "user"), (REVIEW_SESSION, "user"), (AUTO, "timer")):
            with self.in_new_world(path):
                # Given
                transcript = self.agent_writes(self.session_with_work())
                self.turn_timer_on()

                # When
                result = self.run_path(path, transcript)

                # Then
                self.assertSucceeded(result)
                (run,) = self.sandbox.claude_runs()
                self.assertEqual((run["lock"]["what"], run["lock"]["started_by"], run["lock"]["pid"]),
                                 ("review", starter, run["ppid"]))


class AgentSessionTests(ManualReviewTestCase):
    """A4."""

    def files(self):
        """What the loop keeps under HOME and in its state directory, without its logs."""
        kept = {name: content for name, content in self.sandbox.snapshot(self.sandbox.state).items()
                if not name.startswith("logs/")}
        return kept, self.sandbox.snapshot(self.sandbox.home)

    def test_given_an_agent_session_when_a_command_would_act_then_it_is_refused_and_nothing_changes(self):
        # Given
        transcript = self.agent_writes(self.session_with_work())
        service = self.turn_timer_on()
        paused = self.sandbox.state / "paused"
        reads_only = "in your own terminal; agent sessions only read the loop's state"
        timer = "run improve timer in your own terminal; it installs or removes a background service"
        cases = {("review",): AGENT_REFUSAL, ("review", transcript.short_id): AGENT_REFUSAL,
                 ("review", "--auto"): AGENT_REFUSAL, ("pause",): f"run improve pause {reads_only}",
                 ("resume",): f"run improve resume {reads_only}", ("timer", "on"): timer, ("timer", "off"): timer}
        for arguments, refusal in cases.items():
            with self.subTest(arguments=arguments):
                # Given what the command would change: a pause to end, and a timer to install or remove.
                paused.unlink(missing_ok=True)
                service.unlink(missing_ok=True)
                if arguments == ("resume",):
                    paused.write_text('{"at": "2026-12-24T10:00:00+00:00", "via": "terminal"}', encoding="utf-8")
                if arguments != ("timer", "on"):
                    service.touch()
                before = self.files()

                # When
                result = self.improve(*arguments, **self.agent_environment(CLAUDECODE="1"))

                # Then
                self.assertRefusedWith(result, refusal)
                self.assertNothingReviewed()
                self.assertEqual(self.files(), before)
                self.assertEqual(self.sandbox.systemctl_calls(), [])

    def test_given_an_agent_session_when_a_review_is_previewed_then_it_works(self):
        # Given
        transcript = self.agent_writes(self.session_with_work())

        # When
        preview = self.review("--dry-run", CLAUDECODE="1")

        # Then
        self.assertSucceeded(preview)
        self.assertIn(f"{transcript.short_id}  api", preview.stdout)
        self.assertNothingReviewed()


class RepeatedFailureTests(ManualReviewTestCase):
    """A6: 6.5's rule 1, with the starts that left no note (R3-7)."""

    def setUp(self):
        super().setUp()
        self.transcript = self.agent_writes(self.session_with_work())

    def verdict(self):
        """What the dry run says of the session."""
        lines = self.review("--dry-run").stdout.splitlines()
        (line,) = [line for line in lines if line.startswith(self.transcript.short_id)]
        return line.split("  ")[-1]

    def failed(self, **distance):
        return self.note(self.transcript, self.ago(**distance), "failed")

    def test_given_two_failed_tries_of_any_kind_when_reviewed_by_hand_then_only_naming_the_session_runs_it(self):
        kinds = {"two failed notes": ([self.failed(hours=2), self.failed(hours=1)], []),
                 "two starts": ([], [self.ago(hours=2), self.ago(hours=1)]),
                 "one of each": ([self.failed(hours=2)], [self.ago(hours=1)])}
        for kind, (notes, starts) in kinds.items():
            with self.subTest(kind=kind):
                # Given
                self.write_notes(*notes)
                self.write_starts(self.transcript, *starts)
                runs = len(self.runs())
                self.assertEqual((self.verdict(), self.failed_runs()), (TWICE_FAILED, 2))

                # When
                every = self.review()
                named = self.review(self.transcript.short_id)

                # Then
                self.assertPrinted(every, NOTHING_TO_REVIEW)
                self.assertSucceeded(named)
                self.assertIn(f"{self.transcript.short_id}  done: nothing found", named.stdout.splitlines())
                self.assertEqual(self.runs()[runs:], [self.transcript.session_id])

                # And that review ends the skip.
                self.assertEqual(self.verdict(), "skipped: nothing new since its review")

    def test_given_fewer_than_two_failed_tries_when_listed_then_the_session_would_be_reviewed(self):
        # Given an earlier review that covered none of the work that qualifies the session.
        good = self.note(self.transcript, self.ago(hours=4), reviewed_through=self.ago(hours=4).isoformat())
        unapplied = {**good, "verdict": "changed", "unapplied": "ValueError: bad"}
        cases = {
            "one start": ([], [self.ago(hours=1)]),
            "a failed note and its own start": ([self.failed(hours=1)], [self.ago(hours=1)]),
            "one start before the last good note": ([good], [self.ago(hours=5), self.ago(hours=1)]),
            "a failed note before the last good note": ([self.failed(hours=5), good], [self.ago(hours=1)]),
            "two starts before a note that wasn't applied": ([unapplied], [self.ago(hours=6), self.ago(hours=5)]),
        }
        for name, (notes, starts) in cases.items():
            with self.subTest(case=name):
                self.write_notes(*notes)
                self.write_starts(self.transcript, *starts)

                # When / Then
                self.assertEqual(self.verdict(), "would review")

    def test_given_starts_around_the_time_the_lock_was_taken_when_listed_then_only_earlier_ones_are_failed(self):
        # Given a run that holds the lock, and a start of an earlier run.
        taken, earlier = self.ago(hours=1), self.ago(hours=2)
        cases = {"a millisecond before": (timedelta(milliseconds=-1), TWICE_FAILED),
                 "at the same time": (timedelta(0), "would review"),
                 "a millisecond after": (timedelta(milliseconds=1), "would review")}
        for name, (distance, verdict) in cases.items():
            with self.subTest(start=name):
                self.write_starts(self.transcript, earlier, taken + distance)
                with held_worker_lock(self.sandbox, lock_content(
                        "review", "timer", taken.isoformat(timespec="microseconds"))):
                    # When / Then
                    self.assertEqual(self.verdict(), verdict)

    def test_given_starts_and_notes_when_counted_then_each_session_has_its_own_failed_tries(self):
        """selection.failed_tries(starts, notes, lock_started) -> dict[str, int]."""
        # Given a time zone of its own for the lock, so that only times, and not their texts, compare rightly.
        failed_tries = loop_function(self, "loop.selection", "failed_tries")
        other = Transcript(self.claude_dir)
        taken = self.ago(hours=1)
        lock_started = taken.astimezone(timezone(timedelta(hours=-8))).isoformat(timespec="microseconds")

        def start(transcript, at):
            text = at.isoformat(timespec="microseconds")
            return {"session": transcript.session_id, "run_started": text, "at": text}

        starts = [start(self.transcript, self.ago(hours=3)), start(other, self.ago(hours=2)),
                  start(self.transcript, taken - timedelta(milliseconds=1)), start(self.transcript, taken)]
        notes = [self.note(other, self.ago(hours=2))]

        # When / Then
        for given, expected in ((lock_started, 2), (None, 3)):
            with self.subTest(lock_started=given):
                counts = failed_tries(starts, notes, given)
                self.assertEqual((counts.get(self.transcript.session_id, 0), counts.get(other.session_id, 0)),
                                 (expected, 0))


class StartRecordTests(ManualReviewTestCase):
    """A7."""

    MICROSECONDS = r"T\d\d:\d\d:\d\d\.\d{6}[+-]\d\d:\d\d$"

    def test_given_a_line_cut_short_when_an_agent_starts_then_its_start_is_already_on_a_line_of_its_own(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given what a power loss left.
                cut_short = '{"session": "0b6c2f1e-0000-4000'
                self.starts_file.write_text(cut_short, encoding="utf-8")
                transcript = self.agent_writes(self.session_with_work())
                before = datetime.now(timezone.utc)

                # When
                self.assertSucceeded(self.run_path(path, transcript))

                # Then the agent found the start there.
                (run,) = self.sandbox.claude_runs()
                first, *rest = [line for line in run["starts"] if line]
                self.assertEqual((first, len(rest)), (cut_short, 1), run["starts"])
                start = json.loads(rest[0])
                self.assertEqual({name: start[name] for name in start if name != "at"},
                                 {"session": transcript.session_id, "run_started": self.only_note()["run_started"]})
                self.assertLessEqual(before.timestamp(), seconds_of(start["at"]))
                self.assertLessEqual(seconds_of(start["at"]), datetime.now(timezone.utc).timestamp())
                for text in (start["at"], start["run_started"], run["lock"]["started_at"]):
                    self.assertRegex(text, self.MICROSECONDS)

                # And a review that was noted isn't a failed try.
                self.assertEqual(self.failed_runs(), 0)

    @unittest.skipIf(os.geteuid() == 0, "root can write to a read-only file")
    def test_given_a_start_that_cannot_be_recorded_when_reviewed_then_no_agent_starts_and_the_run_ends(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                first = self.agent_writes(self.session_with_work())
                self.agent_writes(self.saved_session(self.api, end=self.ago(hours=4)))
                self.starts_file.touch(mode=0o400)

                # When
                result = self.run_path(path, first)

                # Then
                count = "2 sessions" if path == REVIEW else "1 session"
                self.assertPrinted(result, f"Reviewing {count}; Ctrl+C stops.", self.start_line(first), code=1)
                self.assertRegex(result.stderr.splitlines()[-1],
                                 rf"^improve: couldn't record the start in {re.escape(str(self.starts_file))}: \S")
                self.assertNothingReviewed()
                self.assertCleanedUp()


class KilledRunTests(ManualReviewTestCase):
    """A9."""

    def kill_a_review(self, transcript):
        """SIGKILL `improve` while its agent runs, and end the agent, which would hold the lock."""
        process, _ = self.start_gated(IMPROVE, "review", on=transcript)
        process.kill()
        process.wait(timeout=PROCESS_SECONDS)
        stop_process(self.sandbox.claude_runs()[-1]["pid"])
        lock = self.sandbox.state / "worker.lock"
        self.assertTrue(wait_until(lambda: lock_is_free(lock), 5), "the agent still holds the lock")

    def test_given_a_killed_review_when_the_next_runs_start_then_it_counts_as_a_try_and_a_start_of_the_day(self):
        # Given a time zone in which it is about noon, so that the day can't change while the test runs.
        noon = {"TZ": f"LOC{datetime.now(timezone.utc).hour - 12}"}
        self.turn_timer_on()
        transcript = self.agent_writes(self.session_with_work())

        # When
        self.kill_a_review(transcript)

        # Then nothing but its start says it ran, and what it left is still there.
        self.assertEqual((self.notes(), len(self.starts()), self.failed_runs()), ([], 1, 1))
        self.assertNotEqual(list((self.sandbox.state / "runs").iterdir()), [])
        preview = self.improve("review", "--dry-run", **noon).stdout
        self.assertNotIn(TWICE_FAILED, preview)
        self.assertEqual(preview.splitlines()[-1], "Automatic reviews: 1 of today's 10 have started, and at most 2 "
                                                   "start each time the timer runs.")

        # And after a second one the session is skipped, by a run that writes no note for either and cleans up.
        self.kill_a_review(transcript)
        self.assertIn(TWICE_FAILED, self.improve("review", "--dry-run", **noon).stdout)
        self.assertPrinted(self.review(), NOTHING_TO_REVIEW)
        self.assertEqual((self.notes(), self.failed_runs()), ([], 2))
        self.assertCleanedUp()

        # And naming it still reviews it.
        self.assertSucceeded(self.review(transcript.short_id))
        self.assertEqual(self.only_note()["verdict"], "clean")
        self.assertEqual([start["session"] for start in self.starts()], [transcript.session_id] * 3)


class SignalTests(ManualReviewTestCase):
    """A8."""

    STOPS = ((signal.SIGTERM, REVIEW), (signal.SIGTERM, REVIEW_SESSION), (signal.SIGINT, REVIEW),
             (signal.SIGINT, REVIEW_SESSION), (signal.SIGHUP, REVIEW))

    def stop_a_review(self, transcript, number=signal.SIGTERM, path=REVIEW_SESSION, **env):
        """Signal the loop while its agent, which has written its note, still runs."""
        arguments = [transcript.short_id] if path == REVIEW_SESSION else []
        process, _ = self.start_gated(IMPROVE, "review", *arguments, on=transcript, **env)
        process.send_signal(number)
        return self.finish(process)

    def test_given_a_running_review_when_stopped_then_its_agent_is_killed_and_no_note_is_kept(self):
        for number, path in self.STOPS:
            with self.in_new_world(number, path):
                # Given an agent with a child, and an older session that waits for its review.
                transcript = self.agent_writes(self.session_with_work(), self.noted())
                self.agent_writes(self.saved_session(self.api, end=self.ago(hours=4)))
                child = self.sandbox.root / "agent-child.pid"

                # When
                result = self.stop_a_review(transcript, number, path, STUB_CLAUDE_CHILD_PID_FILE=str(child))

                # Then
                pids = [self.sandbox.claude_runs()[0]["pid"], int(child.read_text(encoding="utf-8"))]
                self.addCleanup(stop_process, pids[1])
                self.assertPrinted(
                    result, f"Reviewing {'2 sessions' if path == REVIEW else '1 session'}; Ctrl+C stops.",
                    self.start_line(transcript), f"stopped; {transcript.short_id} wasn't reviewed", code=1)
                self.assertTrue(wait_until(lambda: not any(map(process_alive, pids)), 5),
                                "the agent's group still runs")
                self.assertEqual((self.runs(), self.notes()), ([transcript.session_id], []))
                self.assertItemCauses()
                self.assertNoLastRun()
                self.assertCleanedUp()

    def test_given_stopped_reviews_when_counted_then_each_is_a_try_and_automatic_reviews_go_on(self):
        # Given the last two reviews, of two sessions, were stopped.
        self.turn_timer_on()
        twice = self.agent_writes(self.session_with_work())
        once = self.agent_writes(self.saved_session(self.api, end=self.ago(hours=4)))
        for transcript in (twice, twice, once):
            self.assertEqual(self.stop_a_review(transcript).returncode, 1)
        self.assertEqual((self.notes(), self.failed_runs()), ([], 3))

        # When
        preview = self.dry_run_result().stdout
        automatic = self.review("--auto")

        # Then
        self.assertRegex(preview, rf"(?m)^{twice.short_id}  .*  {TWICE_FAILED}$")
        self.assertRegex(preview, rf"(?m)^{once.short_id}  .*  would review$")
        self.assertSucceeded(automatic)
        self.assertEqual(self.runs()[3:], [once.session_id])
        self.assertEqual(self.only_note()["session"], once.session_id)

    def test_given_a_note_being_applied_when_interrupted_then_no_note_is_kept_and_the_session_is_reviewed_again(self):
        """R3-8: Ctrl+C after the agent ended."""
        # Given an import that waits for a FIFO.
        transcript = self.session_with_work()
        settings, log = install_git_call_logger(self.sandbox)
        blocked = {**self.block_the_import_of(transcript), "IMPROVEMENT_LOOP_IMPORT_TIMEOUT": "30"}
        self.addCleanup(self.stop_git)
        process = self.launch(IMPROVE, "review", **settings, **blocked)
        reading = wait_until(lambda: process.poll() is not None or any(
            "pack-objects" in call["argv"] for call in read_json_lines(log)), 20)
        self.assertTrue(reading and process.poll() is None, "the review never read the agent's branch")

        # When
        process.send_signal(signal.SIGINT)
        result = self.finish(process)

        # Then
        self.assertPrinted(result, "Reviewing 1 session; Ctrl+C stops.", self.start_line(transcript),
                           f"stopped; {transcript.short_id} wasn't reviewed", code=1)
        self.assertEqual((self.notes(), self.failed_runs()), ([], 1))
        self.agent_commits.clear()
        self.agent_writes(transcript)
        self.assertSucceeded(self.review(**settings))
        self.assertEqual(self.only_note()["verdict"], "clean")

    def stop_git(self):
        listing = subprocess.run(["ps", "-axww", "-o", "pid=,args="], capture_output=True, text=True, timeout=30,
                                 check=True).stdout
        for line in listing.splitlines():
            pid, _, command = line.strip().partition(" ")
            if str(self.sandbox.root) in command and "git" in command.split(" ")[0]:
                stop_process(int(pid))


class FinishReviewTests(ManualReviewTestCase):
    """A10, the unit half: `worker.finish_review`."""

    def setUp(self):
        super().setUp()
        self.transcript = self.session_with_work()
        (self.sandbox.state / "logs").mkdir()
        self.given = self.note(self.transcript, self.ago(minutes=20))

    def finish_with(self, error=None):
        applied = []

        def apply(note):
            applied.append(dict(note))
            if error is not None:
                raise error

        try:
            return loop_function(self, "loop.worker", "finish_review")(self.sandbox.state, dict(self.given), apply)
        finally:
            self.assertIn(applied, ([], [self.given]))

    def test_given_a_note_that_applies_when_finished_then_it_is_kept_as_it_is(self):
        self.assertEqual(self.finish_with(), self.given)
        self.assertEqual(self.notes(), [self.given])

    def test_given_an_apply_that_fails_when_finished_then_the_note_says_so_and_the_traceback_is_logged(self):
        long = "x" * 400
        for error, unapplied in ((ValueError("bad\nmore"), "ValueError: bad"), (RuntimeError(), "RuntimeError"),
                                 (OSError(long), f"OSError: {long}"[:300])):
            with self.subTest(unapplied=unapplied[:20]):
                # Given
                self.write_notes()

                # When
                returned = self.finish_with(error)

                # Then
                self.assertEqual(self.notes(), [{**self.given, "unapplied": unapplied}])
                self.assertEqual(returned, self.notes()[0])
                self.assertRegex(self.worker_log(), rf"(?s)Traceback .*{type(error).__name__}")

    def test_given_an_apply_the_user_stops_when_finished_then_nothing_is_kept_and_the_stop_goes_on(self):
        with self.assertRaises(KeyboardInterrupt):
            self.finish_with(KeyboardInterrupt())
        self.assertEqual(self.notes(), [])

    def test_given_notes_that_cannot_be_written_when_finished_then_the_error_is_raised(self):
        self.replace_notes_with_a_directory()
        with self.assertRaises(OSError):
            self.finish_with()


class UnappliedNoteTests(ManualReviewTestCase):
    """A10, the command half, and A11's write failures."""

    def test_given_a_note_that_cannot_be_applied_when_reviewed_then_it_is_kept_and_not_reviewed_again(self):
        # Given
        transcript = self.session_with_work()
        blocked = self.block_the_import_of(transcript)

        # When
        result = self.review(**blocked)

        # Then
        state = self.sandbox.state
        self.assertPrinted(
            result, "Reviewing 1 session; Ctrl+C stops.", self.start_line(transcript),
            f"{transcript.short_id}  failed: its note couldn't be applied; see {state}/logs/worker.log; it is kept in "
            f"{state}/notes.jsonl", "Reviewed 1 session; 1 failed.", code=1)
        note = self.only_note()
        self.assertEqual((note["verdict"], note["findings"][0]["cause"]), ("changed", "The guide repeats a step."))
        self.assertTrue(note["unapplied"])
        self.assertIn("Traceback", self.worker_log())
        self.assertEqual(self.failed_runs(), 1)
        self.assertCleanedUp()

        # And the work it covered isn't reviewed again.
        self.assertPrinted(self.review(), NOTHING_TO_REVIEW)
        self.assertPrinted(self.review(transcript.short_id), f"nothing new to review in {transcript.short_id}")
        self.assertEqual(self.runs(), [transcript.session_id])

    def two_sessions(self):
        self.ends = [self.ago(hours=2), self.ago(hours=3)]
        first, second = (self.agent_writes(self.saved_session(self.api, end=end)) for end in self.ends)
        self.commit(self.api, "By hand", self.ago(minutes=40))
        return first, second

    def assertFailedWith(self, result, lines):
        """The command exited 1 and printed exactly these lines, the one that ends in ": " followed by an error."""
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        printed = result.stdout.splitlines()
        self.assertEqual(len(printed), len(lines), result.stdout)
        for line, expected in zip(printed, lines):
            if expected.endswith(": "):
                self.assertRegex(line, rf"^{re.escape(expected)}\S")
            else:
                self.assertEqual(line, expected)

    def test_given_a_run_log_that_cannot_be_opened_when_reviewed_then_only_that_session_fails(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given a folder where the first session's log belongs.
                first, second = self.two_sessions()
                log = self.sandbox.state / "logs" / f"{first.session_id}.log"
                log.mkdir(parents=True)
                failure = [self.start_line(first, end=self.ends[0]),
                           f"{first.short_id}  failed: couldn't open its log {log}: "]

                # When
                result = self.run_path(path, first)

                # Then it has no note, and the run goes on.
                if path == REVIEW:
                    self.assertFailedWith(result, [
                        "Reviewing 2 sessions; Ctrl+C stops.", *failure, self.start_line(second, end=self.ends[1]),
                        f"{second.short_id}  done: nothing found", "Reviewed 2 sessions; 1 failed."])
                else:
                    self.assertFailedWith(result, ["Reviewing 1 session; Ctrl+C stops.", *failure,
                                                   "Reviewed 1 session; 1 failed."])
                reviewed = [second.session_id] if path == REVIEW else []
                self.assertEqual([self.runs(), *([entry["session"] for entry in entries]
                                                 for entries in (self.notes(), self.starts()))], [reviewed] * 3)
                self.assertCleanedUp()

                # And once its log can be opened, the session is reviewed.
                log.rmdir()
                self.assertSucceeded(self.review(first.short_id))
                self.assertEqual(self.runs(), [*reviewed, first.session_id])

    def test_given_a_note_that_cannot_be_kept_when_reviewed_then_the_run_ends_and_the_next_writes_none_for_it(self):
        # Given
        first, second = self.two_sessions()
        process, release = self.start_gated(IMPROVE, "review", on=first)
        notes = self.replace_notes_with_a_directory()

        # When
        release()
        result = self.finish(process)

        # Then
        self.assertFailedWith(result, [
            "Reviewing 2 sessions; Ctrl+C stops.", self.start_line(first, end=self.ends[0]),
            f"{first.short_id}  failed: couldn't record the note: ", "Reviewed 1 session; 1 failed."])
        self.assertEqual(self.runs(), [first.session_id])
        notes.rmdir()
        self.assertSucceeded(self.review(second.short_id))
        self.assertEqual(self.only_note()["session"], second.session_id)
        self.assertEqual(self.failed_runs(), 1)

class InputFileTests(ManualReviewTestCase):
    """A16."""

    FIELDS = {"session_id", "transcript_path", "cwd", "mode", "since", "notes_path", "repos", "user_repos",
              "marketplace", "kinds", "plugin_root", "post_mortem", "exclude", "commits", "open_items", "reasons",
              "left_out"}

    def test_given_repos_of_each_kind_when_reviewed_then_the_input_gives_each_kind_in_the_order_of_the_repos(self):
        """R4-A38, K9: the base decides, and a repo the review has no clone of has no kind either."""
        # Given
        skill = {"SKILL.md": "---\nname: s\n---\n"}
        plugin = self.new_repo("a-plugin", {**fixtures.manifests("a-plugin", "1.0.0"), **skill})
        gone = self.new_repo("gone")
        a_skill = self.new_repo("a-skill", skill)
        self.commit(self.api, "Not in the base", self.ago(minutes=45), files=skill)
        self.configure(plugin, gone, a_skill, self.api)
        gone.rename(gone.with_name("moved"))
        transcript = self.agent_writes(self.session_with_work())

        # When
        self.assertSucceeded(self.review(transcript.short_id))

        # Then
        (given,) = self.inputs()
        self.assertEqual([Path(clone).name for clone in given["repos"]], ["a-plugin", "a-skill", "api"])
        self.assertEqual(given.get("kinds"), ["plugin", "skill", "ordinary"])

    def test_given_a_review_when_its_agent_starts_then_the_input_is_a_file_that_the_prompt_names(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                transcript = self.agent_writes(self.session_with_work())

                # When
                self.assertSucceeded(self.run_path(path, transcript))

                # Then
                (run,) = self.sandbox.claude_runs()
                self.assertTrue(run["input_file"], "there was no input.json in the run directory")
                self.assertEqual(set(run["input"]), self.FIELDS)
                self.assertEqual([run["input"][name] for name in ("session_id", "transcript_path", "cwd", "mode")],
                                 [transcript.session_id, str(transcript.path), str(self.api), "review"])
                instructions = (PLUGIN_ROOT / "loop" / "prompt.md").read_text(encoding="utf-8").rstrip("\n")
                named = re.fullmatch(r"\n\nThe review's input is the JSON file (.+/input\.json)\.\n?",
                                     run["prompt"].removeprefix(instructions))
                self.assertTrue(named, run["prompt"][-300:])
                self.assertEqual(os.path.realpath(named.group(1)), os.path.realpath(f"{run['cwd']}/input.json"))
                self.assertCleanedUp()


class InputLimitTests(ManualReviewTestCase):
    """A17."""

    def add_history(self, name, count, first, step, subject):
        """A plain repo with this many commits by the user, `step` seconds apart from `first` on, made in one import."""
        repo = self.sandbox.root / "src" / name
        repo.mkdir(parents=True)
        self.git(repo, "init", "-q", "-b", "main")
        lines = []
        for number in range(count):
            message = subject.format(number=number).encode("utf-8")
            when = int(first.timestamp()) + number * step
            lines.append(f"commit refs/heads/main\nauthor T <tester@example.com> {when} +0000\n"
                         f"committer T <tester@example.com> {when} +0000\ndata {len(message)}\n".encode()
                         + message + b"\n")
        subprocess.run([REAL_GIT, "fast-import", "--quiet"], input=b"".join(lines), cwd=repo, env=self.sandbox.env(),
                       capture_output=True, timeout=60, check=True)
        return repo

    def commits_of(self, *repos):
        """The input's entries for every commit of the repos, latest author first."""
        found = []
        for repo in repos:
            listing = self.git(repo, "log", "--format=%at %H %s")
            for line in listing.splitlines():
                when, sha, subject = line.split(" ", 2)
                found.append((int(when), {"sha": sha, "repo": str(repo), "by": "user", "subject": subject[:100]}))
        return [entry for _, entry in sorted(found, key=lambda pair: -pair[0])]

    def test_given_5000_commits_and_300_items_when_reviewed_then_the_input_keeps_the_newest_and_says_so(self):
        # Given five repos with 1,000 commits each, 300 listed items and 60 dismissed ones with reasons.
        first = self.start + timedelta(minutes=1)
        repos = [self.add_history(f"r{number}", 1000, first + timedelta(seconds=number), 5, "Change {number}")
                 for number in range(5)]
        transcript = self.agent_writes(self.saved_session(self.api, *repos))

        def moment(number):
            return (self.ago(days=20) + timedelta(minutes=number)).isoformat()

        listed = [item_document(number, repo="api", updated=moment(number)) for number in range(1, 301)]
        dismissed = [item_document(number, "dismissed", repo="api", updated=moment(number), replies=[
            {"at": moment(number), "via": "dismiss", "text": f"Reason {number}"}]) for number in range(301, 361)]
        write_state(self.sandbox, *listed, *dismissed)

        # When
        result = self.review(transcript.short_id)

        # Then
        self.assertSucceeded(result)
        (data,) = self.inputs()
        self.assertEqual(data["commits"], self.commits_of(*repos)[:100])
        self.assertEqual([entry["id"] for entry in data["open_items"]], list(range(300, 250, -1)))
        self.assertEqual(data["open_items"][0], {"id": 300, "repo": "api", "source": "skills/x/SKILL.md",
                                                 "cause": "Finding number 300", "fix_due": True})
        self.assertEqual(data["reasons"], [{"id": number, "via": "dismiss", "text": f"Reason {number}"}
                                           for number in range(360, 310, -1)])
        self.assertEqual(data["left_out"], {"commits": 4900, "open_items": 310, "reasons": 10})
        self.assertRegex(result.stdout, rf"(?m)^{transcript.short_id}  note: 4,?900 commits, 310 items and 10 reasons "
                                        "were left out of the review's input$")
        self.assertEqual(self.only_note()["commits"],
                         [{name: entry[name] for name in ("sha", "repo", "by")} for entry in data["commits"]])

    def entry(self, number, fix_due, repo="api"):
        """What `open_items` says about an item of item_document."""
        return {"id": number, "repo": repo, "source": "skills/x/SKILL.md", "cause": f"Finding number {number}",
                "fix_due": fix_due}

    def test_given_items_of_every_kind_when_reviewed_then_the_listed_ones_come_first_and_then_the_dismissed_ones(self):
        """R4-A1, C1."""
        # Given two configured repos and one that isn't, and dismissed items newer than every listed one.
        docs = self.new_repo("docs")
        self.configure(self.api, docs)
        transcript = self.agent_writes(self.session_with_work())
        moments = [f"2026-12-{day}T10:00:00+00:00" for day in range(10, 20)]
        reply = [{"at": moments[0], "via": "dismiss", "text": "No."}]
        change = {"branch": "auto-improve/api-20261217120050", "head": "5" * 40, "check": None, "shown": None,
                  "tests": None, "gate": None}
        own = [session_entry(transcript.session_id, "api")]
        write_state(
            self.sandbox,
            item_document(1, repo="api", updated=moments[1], summary="First line.\nSecond line."),
            item_document(2, "dismissed", repo="api", updated=moments[8], replies=reply),
            item_document(3, "done", repo="api", updated=moments[9], reason="shipped", replies=reply),
            item_document(4, repo="other", updated=moments[9], replies=reply),
            item_document(5, repo=None, updated=moments[9]),
            item_document(6, "dismissed", repo="other", updated=moments[9], replies=reply),
            item_document(7, repo="docs", updated=moments[3]),
            item_document(8, repo="api", updated=moments[2], sessions=own),
            item_document(9, repo="api", updated=moments[2], sessions=[*own, session_entry("session-x", "api")]),
            item_document(10, "merged", repo="api", updated=moments[4], reason="marketplace-not-updated",
                          change=change),
            item_document(11, "dismissed", repo="docs", updated=moments[7]),
            item_document(12, "dismissed", repo="api", updated=moments[8]),
            item_document(13, repo="api", updated=moments[0], sessions=[]))

        # When
        self.assertSucceeded(self.review(transcript.short_id))

        # Then: equal times go by the higher id, and only an open item another session showed has a fix due.
        (data,) = self.inputs()
        self.assertEqual(data["open_items"], [
            self.entry(10, False), self.entry(7, True, "docs"), self.entry(9, True), self.entry(8, False),
            {**self.entry(1, True), "cause": "First line."}, self.entry(13, False),
            self.entry(12, False), self.entry(2, False), self.entry(11, False, "docs")])
        self.assertEqual(data["reasons"], [{"id": 2, "via": "dismiss", "text": "No."}])
        self.assertEqual(data["left_out"], {"commits": 0, "open_items": 0, "reasons": 0})

    def test_given_40_listed_and_20_dismissed_items_when_reviewed_then_the_oldest_10_dismissed_are_left_out(self):
        """R4-A1: the dismissed items are the newer ones, and are cut all the same."""
        # Given
        transcript = self.agent_writes(self.session_with_work())
        first = self.ago(days=20)

        def moment(number):
            return (first + timedelta(minutes=number)).isoformat()

        write_state(self.sandbox,
                    *(item_document(number, repo="api", updated=moment(number)) for number in range(1, 41)),
                    *(item_document(number, "dismissed", repo="api", updated=moment(number))
                      for number in range(41, 61)))

        # When
        result = self.review(transcript.short_id)

        # Then
        self.assertSucceeded(result)
        (data,) = self.inputs()
        self.assertEqual(data["open_items"], [self.entry(number, True) for number in range(40, 0, -1)]
                         + [self.entry(number, False) for number in range(60, 50, -1)])
        self.assertEqual(data["left_out"], {"commits": 0, "open_items": 10, "reasons": 0})
        self.assertIn(f"{transcript.short_id}  note: 0 commits, 10 items and 0 reasons were left out of the review's "
                      "input", result.stdout.splitlines())

    def test_given_every_text_long_and_wide_when_reviewed_then_each_is_cut_and_claude_starts(self):
        """The whole input passes Linux's limit for one argument, 131,072 bytes (R3-12)."""
        # Given
        wide = "\U0001f600" * 400
        updated = self.ago(days=1).isoformat()
        write_state(self.sandbox, *(item_document(
            number, repo="api", source=wide, summary=f"{wide}\nSecond line.", updated=updated,
            replies=[{"at": updated, "via": "terminal", "text": wide}]) for number in range(1, 51)))
        transcript = self.agent_writes(self.session_with_work(cause=wide))

        # When
        self.assertSucceeded(self.review(transcript.short_id))

        # Then: equal times go by the higher id.
        (data,) = self.inputs()
        numbers = range(50, 0, -1)
        self.assertEqual(data["open_items"], [{"id": number, "repo": "api", "source": wide[:200], "cause": wide[:200],
                                               "fix_due": True} for number in numbers])
        self.assertEqual(data["reasons"], [{"id": number, "via": "terminal", "text": wide[:300]} for number in numbers])
        self.assertEqual([commit["subject"] for commit in data["commits"]], [wide[:100]])
        self.assertEqual(data["left_out"], {"commits": 0, "open_items": 0, "reasons": 0})
        self.assertGreater(len(json.dumps(data, indent=2)), 131072)

    def test_given_one_entry_of_a_list_left_out_when_reviewed_then_the_note_counts_it_in_the_singular(self):
        # Given
        repo = self.add_history("r1", 101, self.start + timedelta(minutes=1), 5, "Change {number}")
        transcript = self.agent_writes(self.saved_session(self.api, repo))
        reply = {"at": self.ago(days=2).isoformat(), "via": "dismiss", "text": "No."}
        write_state(self.sandbox, *(item_document(number, "dismissed", repo="api", replies=[reply])
                                    for number in range(1, 52)))

        # When
        result = self.review(transcript.short_id)

        # Then
        self.assertEqual(self.inputs()[0]["left_out"], {"commits": 1, "open_items": 1, "reasons": 1})
        self.assertIn(f"{transcript.short_id}  note: 1 commit, 1 item and 1 reason were left out of the review's "
                      "input", result.stdout.splitlines())

    def test_given_lone_surrogates_in_the_state_when_reviewed_then_claude_starts_and_reads_them(self):
        """Only the escape \\ud800 in input.json gives the agent the same text back."""
        # Given
        transcript = self.agent_writes(self.session_with_work())
        reply = {"at": "2026-12-20T10:00:00+00:00", "via": "dismiss", "text": "Not \ud800 now"}
        write_state(self.sandbox, item_document(1, repo="api", summary="Bad \ud800 text"),
                    item_document(2, "dismissed", repo="api", replies=[reply]))

        # When
        self.assertSucceeded(self.review(transcript.short_id))

        # Then
        (data,) = self.inputs()
        self.assertEqual(data["open_items"][0]["cause"], "Bad \ud800 text")
        self.assertEqual(data["reasons"][0]["text"], "Not \ud800 now")


class NewWorkTests(ManualReviewTestCase):
    """A13."""

    def commit_entry(self, short_sha):
        return {"sha": self.git(self.api, "rev-parse", short_sha), "repo": "api", "by": "user"}

    def test_given_a_reviewed_session_that_goes_on_when_reviewed_again_then_only_the_new_part_is_passed(self):
        # Given a session whose last line isn't work.
        transcript = self.session(self.api)
        transcript.assistant("Done.", self.end, self.api)
        transcript.attachment({"type": "todo"}, self.end + timedelta(minutes=5), self.api)
        transcript.write(self.end + timedelta(minutes=5))
        first = self.commit_entry(self.commit(self.api, "First", self.ago(hours=2)))
        self.agent_writes(transcript)

        # When
        self.assertSucceeded(self.review())

        # Then
        note = self.only_note()
        self.assertEqual((note["run"], note["commits"]), ("review", [first]))
        self.assertEqual(seconds_of(note["reviewed_through"]), self.end.timestamp())
        self.assertEqual((self.inputs()[0]["since"], self.inputs()[0]["mode"]), (None, "review"))
        self.assertEqual(self.inputs()[0]["commits"], [{**first, "subject": "First"}])

        # And without a later line of work there is nothing new, even with a new commit.
        second = self.commit_entry(self.commit(self.api, "Second", self.ago(minutes=50)))
        transcript.attachment({"type": "todo"}, self.ago(minutes=45), self.api)
        transcript.write(self.ago(minutes=45))
        self.assertPrinted(self.review(), NOTHING_TO_REVIEW)
        self.assertPrinted(self.review(transcript.short_id), f"nothing new to review in {transcript.short_id}")

        # And after one, a review gets the time the first read to and the commit it didn't cover.
        transcript.user("One more thing.", self.ago(minutes=40), self.api)
        transcript.write(self.ago(minutes=40))
        self.assertSucceeded(self.review())
        self.assertEqual(self.inputs()[1]["since"], note["reviewed_through"])
        self.assertEqual(self.inputs()[1]["commits"], [{**second, "subject": "Second"}])
        self.assertEqual(self.notes()[1]["commits"], [second])

    def test_given_a_failed_review_when_retried_then_it_gets_the_same_start_and_commits(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given a review that covered part of the session, then new work, and an agent that leaves no note.
                covered = self.commit_entry(self.commit(self.api, "Covered", self.ago(hours=4)))
                new = self.commit_entry(self.commit(self.api, "New", self.ago(hours=1)))
                transcript = self.saved_session(self.api)
                through = self.ago(hours=4).isoformat()
                self.write_notes(self.note(transcript, self.ago(hours=4), reviewed_through=through, commits=[covered]))

                # When
                self.review()
                self.agent_writes(transcript)
                self.run_path(path, transcript)

                # Then
                self.assertEqual([note["verdict"] for note in self.notes()], ["clean", "failed", "clean"])
                failed, retried = self.inputs()
                self.assertEqual((failed["since"], failed["commits"]), (through, [{**new, "subject": "New"}]))
                self.assertEqual((retried["since"], retried["commits"]), (failed["since"], failed["commits"]))
                self.assertEqual(self.notes()[2]["commits"], [new])


class OwnTranscriptTests(ManualReviewTestCase):
    """A21."""

    def test_given_the_transcript_a_review_leaves_when_reviewing_again_then_it_is_never_selected(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                transcript = self.agent_writes(self.session_with_work())
                self.assertSucceeded(self.run_path(path, transcript, STUB_CLAUDE_TRANSCRIPT="1"))
                written = Path(f"{self.sandbox.claude_record}.transcripts")
                self.assertTrue(written.exists(), "no agent ran")
                (own,) = map(Path, written.read_text(encoding="utf-8").splitlines())
                self.assertTrue(own.is_relative_to(self.claude_dir / "projects"), own)
                self.commit(self.api, "Later", self.ago(minutes=1))

                # When
                every, named = self.review(), self.review(own.stem)

                # Then
                self.assertPrinted(every, NOTHING_TO_REVIEW)
                self.assertRefusedWith(named, f"improve: session {own.stem[:8]} is one of the loop's own runs")
                self.assertEqual(self.runs(), [transcript.session_id])


class LowDiskTests(ManualReviewTestCase):
    """A14."""

    def test_given_too_little_free_disk_when_reviewed_then_no_review_starts(self):
        # Given
        transcript = self.agent_writes(self.session_with_work())

        for arguments in ((), (transcript.short_id,)):
            with self.subTest(arguments=arguments):
                # When
                result = self.review(*arguments, IMPROVEMENT_LOOP_MIN_FREE=MORE_THAN_ANY_DISK)

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                found = re.search(rf"improve: {LOW_DISK.pattern}", result.stderr)
                self.assertTrue(found, result.stderr)
                self.assertEqual(found.group(1), str(self.sandbox.state))
                self.assertNothingReviewed()

        # And with enough, the same session is reviewed.
        self.assertSucceeded(self.review(IMPROVEMENT_LOOP_MIN_FREE="1"))


class PrintedTextTests(ManualReviewTestCase):
    """A2: control and bidirectional characters."""

    ODD = "od\x1b[31md\u202ename\u2066x\x07"
    PLAIN = "od[31mdnamex"

    def assertPlain(self, result):
        self.assertIsNone(CONTROL_TEXT.search(result.stdout + result.stderr), ascii(result.stdout + result.stderr))

    def test_given_a_folder_name_with_control_characters_when_reviewed_then_its_line_is_plain(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                self.configure(self.api, self.new_repo("widget", {"plugin.json": "{}\n"}))
                elsewhere = self.sandbox.root / "src" / self.ODD
                elsewhere.mkdir(parents=True)
                self.git(elsewhere, "init", "-q", "-b", "main")
                transcript = self.agent_writes(self.session_with_work(repo=elsewhere))

                # When
                result = self.run_path(path, transcript)

                # Then
                self.assertSucceeded(result)
                self.assertPlain(result)
                self.assertIn(self.start_line(transcript, project=self.PLAIN), result.stdout.splitlines())

    def test_given_a_session_argument_with_control_characters_when_refused_then_the_message_is_plain(self):
        # When
        result = self.review(self.ODD)

        # Then
        self.assertRefusedWith(
            result, f"improve: {self.PLAIN} isn't a session id; give the whole id or its first 8 characters")
        self.assertPlain(result)


class MissingToolTests(ManualReviewTestCase):
    """A14."""

    def test_given_a_missing_tool_when_reviewed_then_it_is_named_and_no_note_is_written(self):
        for tool in ("bwrap", "socat", "claude"):
            with self.in_new_world(tool):
                # Given
                if tool != "claude" and not sys.platform.startswith("linux"):
                    self.skipTest("Claude Code's sandbox needs bwrap and socat on Linux only")
                transcript = self.agent_writes(self.session_with_work())
                (self.sandbox.bin / tool).unlink()
                environment = self.agent_environment()
                if tool == "claude":
                    del environment["IMPROVEMENT_LOOP_CLAUDE"]

                for arguments in (("review",), ("review", transcript.short_id)):
                    # When
                    result = self.improve(*arguments, **environment)

                    # Then
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn(f"missing required tools: {tool}", result.stderr)
                    self.assertNothingReviewed()

    def test_given_no_git_when_reviewed_then_only_that_is_said_and_no_last_run_is_written(self):
        """R3-5 step 2: git is looked for before anything runs it, also when nothing would qualify."""
        for qualifies, path in itertools.product((True, False), BY_HAND):
            with self.in_new_world(f"qualifies: {qualifies}", path):
                # Given no bwrap either: the sandbox is checked only once there is a session to review.
                transcript = self.agent_writes(self.session_with_work() if qualifies else self.saved_session(self.api))
                for tool in ("git", "bwrap"):
                    (self.sandbox.bin / tool).unlink()

                # When
                result = self.run_path(path, transcript)

                # Then
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, "", "missing required tools: git\n"))
                self.assertNothingReviewed()
                self.assertNoLastRun()
                self.assertCleanedUp()

    def test_given_a_command_to_run_when_claude_is_not_on_path_then_the_review_runs(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given IMPROVEMENT_LOOP_CLAUDE, which every review here sets.
                transcript = self.agent_writes(self.session_with_work())
                (self.sandbox.bin / "claude").unlink()

                # When / Then
                self.assertSucceeded(self.run_path(path, transcript))
                self.assertEqual(self.runs(), [transcript.session_id])

    @unittest.skipUnless(sys.platform.startswith("linux"), "bwrap is checked on Linux only")
    def test_given_a_sandbox_that_cannot_start_when_reviewed_then_it_says_why_and_writes_no_note(self):
        # Given
        self.agent_writes(self.session_with_work())

        # When
        result = self.review(STUB_SANDBOX_FAIL="1")

        # Then
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertRegex(result.stderr, r"improve: the review sandbox can't start: \S")
        self.assertNothingReviewed()


class AgentExitTests(ManualReviewTestCase):
    """A12."""

    CASES = {"exit 3": "claude exited with status 3; its note was applied",
             "no time left": "claude ran out of time; its note was applied"}

    def settings(self, case, transcript):
        if case == "exit 3":
            return {"STUB_CLAUDE_EXIT_CODES": json.dumps({transcript.session_id: 3})}
        return {"IMPROVEMENT_LOOP_TIMEOUT": "2", "STUB_CLAUDE_SLEEP": "30"}

    def test_given_a_valid_note_from_an_agent_that_ends_badly_when_reviewed_then_the_note_is_applied(self):
        for case, path in itertools.product(self.CASES, BY_HAND):
            with self.in_new_world(case, path):
                # Given
                transcript = self.agent_writes(self.session_with_work(), self.noted())

                # When
                result = self.run_path(path, transcript, **self.settings(case, transcript))

                # Then
                self.assertItemCauses("The guide repeats a step.")
                self.assertEqual(self.only_note()["verdict"], "note-only")
                self.assertCleanedUp()
                self.assertPrinted(
                    result, "Reviewing 1 session; Ctrl+C stops.", self.start_line(transcript),
                    f"{transcript.short_id}  note: {self.CASES[case]}", f"{transcript.short_id}  done: item #1",
                    "Reviewed 1 session.")

    def test_given_notes_of_the_selection_and_of_the_review_when_printed_then_the_selections_come_first(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given a session with more folders than are read, whose agent ends badly.
                gone = [self.sandbox.root / "gone" / str(number) for number in range(64)]
                transcript = self.agent_writes(self.session(self.api, *gone))
                self.save(transcript)
                self.commit(self.api, "By hand", self.ago(minutes=40))

                # When
                result = self.run_path(path, transcript, **self.settings("exit 3", transcript))

                # Then
                self.assertPrinted(
                    result, "Reviewing 1 session; Ctrl+C stops.", self.start_line(transcript),
                    f"{transcript.short_id}  note: only the first 64 folders were read",
                    f"{transcript.short_id}  note: {self.CASES['exit 3']}",
                    f"{transcript.short_id}  done: nothing found", "Reviewed 1 session.")


class CloneStepTests(ManualReviewTestCase):
    """What happens to a session after the selection and before its agent starts, while the clones are made."""

    def in_the_clone_step(self, program, **values):
        """Run a Python program, with these values as `given`, when the first repo is cloned."""
        script = self.sandbox.root / "clone_step.py"
        script.write_text("import json, os, pathlib, subprocess, time\n"
                          "from datetime import datetime, timezone\n"
                          f"given = json.loads({json.dumps(json.dumps(values))})\n{textwrap.dedent(program)}"
                          "pathlib.Path(__file__ + '.done').write_text(str(time.time()))\n",
                          encoding="utf-8")
        self.step_ended = Path(f"{script}.done")
        install_stub_git(self.sandbox.bin, self.sandbox.root, {
            "words": [CLONE_REFSPEC], "once": str(self.sandbox.root / "clone-step-began"),
            "run": [sys.executable, str(script)]})

    def step_time(self):
        self.assertTrue(self.step_ended.exists(), "no repo was cloned")
        return float(self.step_ended.read_text(encoding="utf-8"))

    GO_ON = """
        with open(given["transcript"], "a") as transcript:
            transcript.write(given["lines"])
        os.utime(given["transcript"], (given["at"], given["at"]))
        # The user's own commit, so with their configuration, which the clone step leaves out.
        environment = {key: value for key, value in os.environ.items() if key != "GIT_CONFIG_GLOBAL"}
        subprocess.run([given["git"], "-C", given["repo"], "commit", "-q", "--allow-empty", "-m", "Late"], check=True,
                       env=environment)
    """

    def test_given_a_session_that_goes_on_in_the_clone_step_when_reviewed_again_then_only_the_rest_is_passed(self):
        """A13."""
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                transcript = self.agent_writes(self.session_with_work("Early"))
                later = self.ago(minutes=3)
                count = transcript.user("One more thing.", later, self.api)
                self.in_the_clone_step(
                    self.GO_ON, git=REAL_GIT, transcript=str(transcript.path), repo=str(self.api),
                    lines=transcript.lines[count - 1].decode("utf-8") + "\n", at=later.timestamp())

                # When
                for _ in range(2):
                    self.assertSucceeded(self.run_path(path, transcript))

                # Then the first note covers what its selection read.
                self.assertEqual(self.runs(), [transcript.session_id] * 2, self.worker_log())
                early, late = (self.git(self.api, "rev-parse", ref) for ref in ("HEAD~1", "HEAD"))
                first, second = self.notes()
                self.assertLess(seconds_of(first["run_started"]), self.step_time())
                self.assertEqual(seconds_of(first["reviewed_through"]), self.end.timestamp())
                self.assertEqual([entry["sha"] for entry in first["commits"]], [early])

                # And the second starts there.
                self.assertEqual(self.inputs()[1]["since"], first["reviewed_through"])
                self.assertEqual([entry["sha"] for entry in second["commits"]], [late])
                self.assertEqual(seconds_of(second["reviewed_through"]), later.timestamp())

    def test_given_a_review_that_fails_when_it_is_noted_then_its_start_is_the_selections_time(self):
        """A13."""
        # Given an agent that leaves no note.
        transcript = self.session_with_work()
        self.in_the_clone_step("")

        # When
        self.review(transcript.short_id)

        # Then
        note = self.only_note()
        self.assertEqual((note["verdict"], note["cause"]), ("failed", "no valid note"))
        self.assertLess(seconds_of(note["run_started"]), self.step_time())

    def test_given_state_that_breaks_in_a_review_when_it_is_read_then_the_run_ends_without_a_note(self):
        """A11: a StateFileError."""
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                transcript = self.agent_writes(self.session_with_work())
                self.in_the_clone_step("""
                    pathlib.Path(given["state"]).write_text("{broken")
                """, state=str(self.sandbox.state / "state.json"))

                # When
                result = self.run_path(path, transcript)

                # Then
                self.assertGreater(self.step_time(), 0)
                self.assertNothingReviewed()
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("state.json", result.stderr)


class FailingRunTests(ManualReviewTestCase):
    """A11: an OSError in a review (R3-6)."""

    def two_failing(self, path, **env):
        """Review two sessions, the first active last. Return them and the result."""
        ends = [self.ago(hours=2), self.ago(hours=3)]
        sessions = [self.agent_writes(self.saved_session(self.api, end=end)) for end in ends]
        self.commit(self.api, "By hand", self.ago(minutes=40))
        words = [sessions[0].short_id] if path == REVIEW_SESSION else []
        environment = self.sandbox.env(**self.agent_environment(**env))
        result = run(patched_command(self.patches, IMPROVE, "review", *words), env=environment,
                     cwd=self.sandbox.root)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return (sessions if path != REVIEW_SESSION else sessions[:1]), ends, result

    def assertEachFailed(self, sessions, ends, result, errors):
        causes = [f"couldn't run the review: {error}" for error in errors]
        self.assertEqual([(note["session"], note["verdict"], note["cause"]) for note in self.notes()],
                         [(transcript.session_id, "failed", cause) for transcript, cause in zip(sessions, causes)],
                         result.stdout + result.stderr + self.worker_log())
        self.assertEqual(self.runs(), [])
        self.assertTrue(lock_is_free(self.sandbox.state / "worker.lock"))
        logs = [self.sandbox.state / "logs" / f"{transcript.session_id}.log" for transcript in sessions]
        for log in logs:
            self.assertIn("Traceback", log.read_text(encoding="utf-8"))
        lines = [line for transcript, end, cause, log in zip(sessions, ends, causes, logs) for line in (
            self.start_line(transcript, end=end), f"{transcript.short_id}  failed: {cause}; see {log}")]
        count = "2 sessions" if len(sessions) == 2 else "1 session"
        self.assertPrinted(result, f"Reviewing {count}; Ctrl+C stops.", *lines,
                           f"Reviewed {count}; {len(sessions)} failed.", code=1)

    def test_given_a_prompt_that_is_gone_when_reviewed_then_each_session_fails_and_the_run_goes_on(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                gone = self.sandbox.root / "gone" / "prompt.md"
                self.patches = {"loop.worker.PROMPT_FILE": gone}

                # When
                sessions, ends, result = self.two_failing(path)

                # Then
                self.assertEachFailed(sessions, ends, result,
                                      [f"[Errno 2] No such file or directory: '{gone}'"] * len(sessions))

    @unittest.skipIf(os.geteuid() == 0, "root can write in a read-only folder")
    def test_given_a_run_directory_that_cannot_be_made_when_reviewed_then_each_session_fails_and_the_run_goes_on(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given runs/ on a disk that is mounted read-only.
                disk = self.sandbox.root.resolve() / "read-only"
                disk.mkdir(mode=0o500)
                self.addCleanup(disk.chmod, 0o700)
                (self.sandbox.state / "runs").symlink_to(disk, target_is_directory=True)
                self.patches = {}

                # When
                sessions, ends, result = self.two_failing(path)

                # Then
                self.assertEachFailed(sessions, ends, result, [
                    f"[Errno 13] Permission denied: '{disk / transcript.session_id}'" for transcript in sessions])


class ConfigurationReadAgainTests(ManualReviewTestCase):
    """A15."""

    NOT_CONFIGURED = "improvement loop not configured; run install.py (see the guide)"

    @contextmanager
    def waiting_for_a_cleanup(self, *arguments):
        """A review that has read its configuration and waits for the run lock. The lock is let go afterwards."""
        with held_worker_lock(self.sandbox, lock_content("cleanup", "user")) as lock:
            process = self.launch(IMPROVE, "review", *arguments)
            # Outliving this wait shows that review waits for the lock; it gives up after five seconds.
            with self.assertRaises(subprocess.TimeoutExpired, msg="review did not wait for the cleanup"):
                process.wait(timeout=1)
            yield process
            lock.write_text("", encoding="utf-8")

    def test_given_a_repo_added_while_a_review_waits_when_it_goes_on_then_it_selects_and_clones_with_it(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given a session that qualifies only when its repo is configured.
                docs = self.new_repo("docs")
                transcript = self.agent_writes(self.session_with_work(repo=docs))

                # When
                with self.waiting_for_a_cleanup(*([transcript.short_id] if path == REVIEW_SESSION else [])) as process:
                    self.configure(self.api, docs)

                # Then
                self.assertSucceeded(self.finish(process))
                self.assertEqual(self.runs(), [transcript.session_id])
                (data,) = self.inputs()
                self.assertEqual(sorted(Path(clone).name for clone in data["repos"]), ["api", "docs"])
                self.assertIn(str(docs), data["user_repos"])

    def test_given_a_configuration_lost_while_a_review_waits_when_it_goes_on_then_it_exits_2(self):
        cases = {"removed": lambda: self.config.unlink(),
                 "broken": lambda: self.config.write_text("repos = [", encoding="utf-8")}
        for (name, lose), path in itertools.product(cases.items(), (REVIEW, REVIEW_SESSION)):
            with self.in_new_world(name, path):
                # Given
                transcript = self.agent_writes(self.session_with_work())

                # When
                with self.waiting_for_a_cleanup(*([transcript.short_id] if path == REVIEW_SESSION else [])) as process:
                    lose()

                # Then
                result = self.finish(process)
                self.assertRefusedWith(result, self.NOT_CONFIGURED if name == "removed" else "config.toml")
                self.assertNothingReviewed()
                self.assertTrue(lock_is_free(self.sandbox.state / "worker.lock"))

class LastLineTests(ManualReviewTestCase):
    """A11 and A14: the closing line of a run that ends early."""

    def two_sessions(self):
        first, second = (self.agent_writes(self.saved_session(self.api, end=self.ago(hours=hours)))
                         for hours in (2, 3))
        self.commit(self.api, "By hand", self.ago(minutes=40))
        return first, second

    def test_given_low_disk_before_the_first_review_when_reviewed_then_the_last_line_counts_none(self):
        # Given
        self.two_sessions()

        # When
        result = self.review(IMPROVEMENT_LOOP_MIN_FREE=MORE_THAN_ANY_DISK)

        # Then
        self.assertPrinted(result, "Reviewing 2 sessions; Ctrl+C stops.", "Reviewed 0 sessions.", code=1)

    def test_given_state_that_breaks_during_a_review_when_it_ends_then_the_last_line_is_printed(self):
        # Given
        first, _ = self.two_sessions()
        process, release = self.start_gated(IMPROVE, "review", on=first)
        (self.sandbox.state / "state.json").write_text("{broken", encoding="utf-8")

        # When
        release()
        result = self.finish(process)

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertRegex(result.stdout.splitlines()[-1], r"^Reviewed 1 session(; 1 failed)?\.$")
        self.assertIn("state.json", result.stderr)
        self.assertEqual(self.runs(), [first.session_id])


class KeptLogTests(ManualReviewTestCase):
    """A31, the command half: every run keeps the logs small (R3-5 step 2, R3-13)."""

    def test_given_a_large_log_and_an_old_one_when_any_run_starts_then_one_is_renamed_and_the_other_deleted(self):
        for path in (*BY_HAND, AUTO):
            with self.in_new_world(path):
                # Given
                self.turn_timer_on()
                transcript = self.agent_writes(self.session_with_work())
                logs = self.sandbox.state / "logs"
                logs.mkdir()
                large = "x" * (1024 * 1024 + 1)
                (logs / "worker.log").write_text(large, encoding="utf-8")
                old = logs / "0b6c2f1e-1111-4222-8333-444455556666.log"
                old.write_text("Old.\n", encoding="utf-8")
                set_mtime(old, self.ago(days=15))

                # When
                self.assertSucceeded(self.run_path(path, transcript))

                # Then
                self.assertTrue((logs / "worker.log.1").is_file(), "worker.log wasn't renamed")
                self.assertEqual((logs / "worker.log.1").read_text(encoding="utf-8"), large)
                self.assertFalse(old.exists(), "the old run log wasn't deleted")


class LockFileTests(ManualReviewTestCase):
    """A3: a worker.lock that can't be opened."""

    def test_given_a_directory_for_the_lock_when_reviewed_then_it_says_so_and_exits_1(self):
        # Given
        transcript = self.agent_writes(self.session_with_work())
        lock = self.sandbox.state / "worker.lock"
        lock.unlink(missing_ok=True)
        lock.mkdir()

        for arguments in ((), (transcript.short_id,)):
            with self.subTest(arguments=arguments):
                # When
                result = self.improve("review", *arguments, **self.agent_environment())

                # Then
                self.assertRefusedWith(result, f"improve: can't open {lock}: [Errno 21] Is a directory: '{lock}'", 1)
                self.assertNothingReviewed()


if __name__ == "__main__":
    unittest.main()
