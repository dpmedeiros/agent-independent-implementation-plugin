"""Acceptance tests for reviews by hand (Release 3a of the improvement-loop redesign): what `improve review` does and
prints, the run lock, notes, signals and the queue drain.

Most cases run loop/improve.py or loop/worker.py as a process, with `claude` stubbed and GitHub served by local bare
repositories. The others call the functions that R3-33 names. The requirements are "Release 3a", "Choices made for
Release 3" and "Acceptance for Release 3a" in docs/design/improvement-loop-redesign.md; A-n names a case there. The
fetches, clones and git variables are in tests/test_loop_review_git_acceptance.py.
"""

from contextlib import contextmanager, nullcontext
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
import tempfile
import textwrap
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import (  # noqa: E402
    PLUGIN_ROOT, REAL_GIT, SUPPORT, install_git_call_logger, install_stub_git, patched_command, read_json_lines, run,
)
from session_fixtures import Transcript  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    IMPROVE, WORKER, held_worker_lock, item_document, lock_content, lock_is_free, process_alive, stop_process,
    wait_until, write_state,
)
from test_loop_sessions_acceptance import OTHER, SessionsTestCase  # noqa: E402

PROMPT_BLOCK = re.compile(r"```json\s*\n(.*?)\n\s*```", re.DOTALL)
CONTROL_TEXT = re.compile("[\x00-\x09\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
REVIEW, REVIEW_SESSION, DRAIN = "review", "review <session>", "queue drain"
EVERY_PATH = (REVIEW, REVIEW_SESSION, DRAIN)
NOTHING_TO_REVIEW = "Nothing to review. improve review --dry-run says why for each session."
AGENT_REFUSAL = ("run improve review in your own terminal; it spends tokens, and agent sessions only preview it with "
                 "--dry-run")
LOW_DISK = re.compile(r"only \d+\.\d GiB are free in (\S+); a review needs 2 GiB")
MORE_THAN_ANY_DISK = str(10 ** 18)
CAPS = {"commits": (100, 25000), "open_items": (50, 25000), "reasons": (50, 15000)}
PROCESS_SECONDS = 60
LINUX_ONLY = ("a missing tool", "a sandbox that can't start")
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


def json_bytes(entries):
    return len(json.dumps(entries, ensure_ascii=False).encode("utf-8"))


def fitting(name, entries):
    """How many of the entries, taken in order, stay within a list's caps (R3-22)."""
    most, limit = CAPS[name]
    count = 0
    while count < min(most, len(entries)) and json_bytes(entries[:count + 1]) <= limit:
        count += 1
    return count


def heed_stop_signals():
    """Undo, in a new child, the ignored SIGINT or SIGHUP that a background shell or nohup passes on."""
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGHUP, signal.SIG_DFL)


class ManualReviewTestCase(SessionsTestCase):
    """The configured repo `api`, now a checkout of a stub GitHub repo, and runs of every path that reviews."""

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
        """Have the agent commit a fix for api on a branch and name it in its note."""
        branch = f"auto-improve/api-202612171200{second:02d}"
        self.agent_commits.append({"branch": branch, "files": {"docs/fix.md": "Fixed.\n"},
                                   "session": transcript.session_id})
        self.agent_writes(transcript, {"verdict": "changed", "findings": [self.finding(cause, branch=branch)]})
        return branch

    def block_the_import_of(self, transcript):
        """Make applying this session's note fail: the fetch from its clone waits for a FIFO until its limit."""
        self.agent_makes_a_fix(transcript)
        return {"STUB_CLAUDE_FIFO": json.dumps({"on": transcript.session_id, "path": "HEAD"}),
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

    def queue(self, transcript, at=None):
        """Queue a session as the SessionEnd hook does."""
        document = {"session_id": transcript.session_id, "transcript_path": str(transcript.path),
                    "cwd": str(getattr(transcript, "folder_used", self.api)), "reason": "exit",
                    "queued_at": (at or self.ago(minutes=5)).isoformat()}
        return self.queue_text(f"{transcript.session_id}.json", json.dumps(document))

    def queue_text(self, name, text):
        queue = self.sandbox.state / "queue"
        queue.mkdir(mode=0o700, exist_ok=True)
        (queue / name).write_text(text, encoding="utf-8")
        return name

    def drain(self, **env):
        return self.run_command(WORKER, env=self.sandbox.env(**self.agent_environment(**env)))

    def run_path(self, path, transcript, **env):
        """Review one session on one of the paths that review. For the queue drain, the session ends now."""
        if path == DRAIN:
            self.queue(transcript, datetime.now(timezone.utc))
            return self.drain(**env)
        return self.review(*([transcript.short_id] if path == REVIEW_SESSION else []), **env)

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
        prompts = [run["argv"][run["argv"].index("-p") + 1] for run in self.sandbox.claude_runs()]
        return [json.loads(PROMPT_BLOCK.findall(prompt)[-1]) for prompt in prompts]

    def worker_log(self):
        path = self.sandbox.state / "logs" / "worker.log"
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def queue_files(self):
        """Every queued session file, by its path under queue/."""
        queue = self.sandbox.state / "queue"
        return {str(path.relative_to(queue)) for path in queue.rglob("*.json")}

    @property
    def active_run(self):
        return self.sandbox.state / "active_run.json"

    def leave_active_run(self, transcript, started=None):
        """What a killed review leaves."""
        started = (started or self.ago(minutes=20)).isoformat()
        self.active_run.write_text(json.dumps({"session": transcript.session_id, "run": "review",
                                               "run_started": started, "pid": 4242}), encoding="utf-8")
        return started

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

    def assertNothingReviewed(self):
        self.assertEqual(self.runs(), [])
        self.assertEqual(self.notes(), [])
        self.assertFalse(self.active_run.exists(), "active_run.json was left behind")

    def assertCleanedUp(self):
        """No review is recorded as running, and no run directory or held lock is left."""
        self.assertFalse(self.active_run.exists(), "active_run.json was left behind")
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
        """Also R3-11's order, and the exit code when one review fails."""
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
        """R3-15: such a session was never queued. Its last activity is on an earlier date."""
        for path in (REVIEW, REVIEW_SESSION):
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
        for path in (REVIEW, REVIEW_SESSION):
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
            "the worker": ("review", "session-end", started,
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
        for command, starter in ((IMPROVE, "you"), (WORKER, "a session that ended")):
            with self.in_new_world(command):
                # Given a run whose agent left a process outside its group, which outlives the run and the agent.
                self.transcript = self.agent_writes(self.session_with_work())
                stray = self.sandbox.root / "stray.pid"
                if command == WORKER:
                    self.queue(self.transcript, datetime.now(timezone.utc))
                holder, _ = self.start_gated(command, *(["review"] if command == IMPROVE else []), on=self.transcript,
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
                message = (self.held_message("review", starter, f"{self.here(started):%H:%M}")
                           + " A process started by the agent may still hold the lock.")

                # When / Then
                for arguments in (("review",), ("review", self.transcript.short_id), ("ship",)):
                    with self.subTest(command=arguments):
                        self.refusal(arguments, message)
                self.assertEqual((self.runs(), self.notes()), ([self.transcript.session_id], []))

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
        """Takes over five seconds, which is the wait R3-14 sets."""
        started = datetime.now(timezone.utc)
        with held_worker_lock(self.sandbox, lock_content("cleanup", "user", started.isoformat())):
            self.assertTurnedAway(("review",), self.held_message("cleanup", "you", f"{self.here(started):%H:%M}"))

    def test_given_each_path_when_it_reviews_then_the_lock_names_who_started_it(self):
        """R3-13."""
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given
                transcript = self.agent_writes(self.session_with_work())

                # When
                result = self.run_path(path, transcript)

                # Then
                self.assertSucceeded(result)
                (run,) = [run for run in self.sandbox.claude_runs() if run["session"] == transcript.session_id]
                self.assertEqual((run["lock"]["what"], run["lock"]["started_by"], run["lock"]["pid"]),
                                 ("review", "session-end" if path == DRAIN else "user", run["ppid"]))


class AgentSessionTests(ManualReviewTestCase):
    """A4."""

    def test_given_an_agent_session_when_reviewing_then_it_is_refused_and_only_the_dry_run_works(self):
        # Given
        transcript = self.agent_writes(self.session_with_work())

        # When / Then
        for arguments in ((), (transcript.short_id,)):
            with self.subTest(arguments=arguments):
                self.assertRefusedWith(self.review(*arguments, CLAUDECODE="1"), AGENT_REFUSAL)
                self.assertNothingReviewed()
        preview = self.review("--dry-run", CLAUDECODE="1")
        self.assertSucceeded(preview)
        self.assertIn(f"{transcript.short_id}  api", preview.stdout)
        self.assertNothingReviewed()


class RepeatedFailureTests(ManualReviewTestCase):
    """A9."""

    def setUp(self):
        super().setUp()
        self.transcript = self.agent_writes(self.session_with_work())
        failures = [self.note(self.transcript, self.ago(hours=hours), "failed") for hours in (2, 1)]
        self.write_notes(*failures)

    def test_given_two_failed_reviews_when_reviewed_by_hand_then_only_naming_the_session_runs_it(self):
        # When
        every = self.review()
        named = self.review(self.transcript.short_id)

        # Then
        self.assertPrinted(every, NOTHING_TO_REVIEW)
        self.assertSucceeded(named)
        self.assertIn(f"{self.transcript.short_id}  done: nothing found", named.stdout.splitlines())
        self.assertEqual([note["verdict"] for note in self.notes()], ["failed", "failed", "clean"])

    def test_given_two_failed_reviews_when_the_queue_drains_then_the_session_is_skipped(self):
        # Given
        name = self.queue(self.transcript)

        # When
        self.assertSucceeded(self.drain())

        # Then
        self.assertEqual((self.runs(), len(self.notes())), ([], 2))
        self.assertEqual(self.queue_files(), {f"failed/{name}"})
        self.assertIn(f"skipping {self.transcript.short_id}: its last two reviews failed", self.worker_log())


class KilledRunTests(ManualReviewTestCase):
    """A10."""

    def setUp(self):
        super().setUp()
        self.transcript = self.agent_writes(self.session_with_work())

    def interrupted(self, started):
        return {"session": self.transcript.session_id, "verdict": "failed", "cause": "interrupted", "run": "review",
                "run_started": started}

    def without_time(self, note):
        self.assertLess(abs(seconds_of(note["at"]) - datetime.now(timezone.utc).timestamp()), 120)
        return {name: value for name, value in note.items() if name != "at"}

    def recover(self):
        loop_function(self, "loop.runner", "recover_interrupted")(self.sandbox.state)

    def test_given_a_review_when_its_agent_runs_then_active_run_names_it_until_the_note_is_kept(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given
                self.transcript = self.agent_writes(self.session_with_work())

                # When
                self.assertSucceeded(self.run_path(path, self.transcript))

                # Then
                (run,), note = self.sandbox.claude_runs(), self.only_note()
                self.assertEqual(run["active_run"], {"session": self.transcript.session_id, "run": "review",
                                                     "run_started": note["run_started"], "pid": run["ppid"]})
                self.assertCleanedUp()

    def test_given_a_killed_run_when_the_next_one_starts_then_one_failure_is_recorded(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given
                self.transcript = self.agent_writes(self.session_with_work())
                started = self.leave_active_run(self.transcript)

                # When
                self.assertSucceeded(self.run_path(path, self.transcript))

                # Then: the killed run counts as a failure, not as a review, so the session is reviewed now.
                self.assertEqual([note["session"] for note in self.notes()], [self.transcript.session_id] * 2)
                interrupted, reviewed = self.notes()
                self.assertEqual(self.without_time(interrupted), self.interrupted(started))
                self.assertEqual(reviewed["verdict"], "clean")
                self.assertCleanedUp()

    def test_given_a_run_killed_after_its_note_was_kept_when_recovered_then_no_second_note_is_written(self):
        # Given a note of the same run, and one of another run of the same session.
        started = self.ago(minutes=20)
        noted = self.note(self.transcript, started)
        for notes, added in (([noted], 0), ([self.note(self.transcript, self.ago(hours=1))], 1)):
            with self.subTest(added=added):
                self.write_notes(*notes)
                text = self.leave_active_run(self.transcript, started)

                # When
                self.recover()

                # Then
                self.assertEqual(self.notes()[:1], notes)
                self.assertEqual([self.without_time(note) for note in self.notes()[1:]],
                                 [self.interrupted(text)] * added)
                self.assertFalse(self.active_run.exists())

    def test_given_an_active_run_nobody_can_use_when_the_next_run_starts_then_it_is_removed_without_a_note(self):
        valid = {"session": self.transcript.session_id, "run": "review", "run_started": self.end.isoformat(), "pid": 1}
        for text in ('{"session": ', "[]", json.dumps({**valid, "session": "../../notes"}),
                     json.dumps({**valid, "session": 7})):
            with self.subTest(text=text):
                # Given
                self.write_notes()
                self.active_run.write_text(text, encoding="utf-8")
                (self.sandbox.state / "logs").mkdir(exist_ok=True)

                # When
                self.recover()

                # Then
                self.assertEqual(self.notes(), [])
                self.assertFalse(self.active_run.exists())
                self.assertIn("active_run.json couldn't be read; removed", self.worker_log())

    def test_given_an_unusable_active_run_when_reviewed_then_the_review_goes_on(self):
        # Given
        self.active_run.write_text("{broken", encoding="utf-8")

        # When / Then
        self.assertSucceeded(self.review())
        self.assertEqual(self.only_note()["verdict"], "clean")
        self.assertIn("active_run.json couldn't be read; removed", self.worker_log())

    def test_given_notes_that_cannot_be_written_when_recovering_then_the_error_is_raised_and_the_file_stays(self):
        # Given
        self.leave_active_run(self.transcript)
        before = self.active_run.read_bytes()
        self.replace_notes_with_a_directory()

        # When / Then
        recover = loop_function(self, "loop.runner", "recover_interrupted")
        with self.assertRaises(OSError):
            recover(self.sandbox.state)
        self.assertEqual(self.active_run.read_bytes(), before)

    def test_given_notes_that_cannot_be_written_when_reviewed_then_it_stops_before_any_review(self):
        for arguments in ((), (self.transcript.short_id,)):
            with self.subTest(arguments=arguments):
                # Given
                self.leave_active_run(self.transcript)
                before = self.active_run.read_bytes()
                notes = self.replace_notes_with_a_directory()

                # When
                result = self.review(*arguments)

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertRegex(result.stderr, "improve: couldn't record the interrupted review of "
                                                rf"{self.transcript.short_id}: \S")
                self.assertEqual((self.runs(), self.active_run.read_bytes()), ([], before))
                notes.rmdir()


USER_STOPS = ((signal.SIGINT, REVIEW), (signal.SIGINT, REVIEW_SESSION), (signal.SIGHUP, REVIEW))


class SignalTests(ManualReviewTestCase):
    """A11."""

    def signal_a_review(self, number, path=REVIEW, **env):
        """Signal the loop while its agent, which has written a note and has a child, still runs."""
        self.transcript = self.agent_writes(self.session_with_work(), self.noted())
        self.child = self.sandbox.root / "agent-child.pid"
        self.spawned = self.sandbox.root / "spawned.jsonl"
        if path == DRAIN:
            self.queue(self.transcript)
        arguments = {REVIEW: (IMPROVE, "review"), REVIEW_SESSION: (IMPROVE, "review", self.transcript.short_id),
                     DRAIN: (WORKER,)}[path]
        process, _ = self.start_gated(
            *arguments, on=self.transcript, STUB_CLAUDE_CHILD_PID_FILE=str(self.child), IMPROVEMENT_LOOP_SPAWN="1",
            PYTHONPATH=str(SUPPORT / "spawn_log"), STUB_SPAWN_LOG=str(self.spawned), **env)
        self.addCleanup(stop_process, int(self.child.read_text(encoding="utf-8")))
        if path != DRAIN:
            self.waiting = self.agent_writes(self.saved_session(self.api))
            self.queue(self.waiting, datetime.now(timezone.utc))
        process.send_signal(number)
        return self.finish(process)

    def assertStopped(self, result):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"stopped; {self.transcript.short_id} wasn't reviewed", result.stdout)

    def assertAgentKilled(self):
        pids = [self.sandbox.claude_runs()[0]["pid"], int(self.child.read_text(encoding="utf-8"))]
        self.assertTrue(wait_until(lambda: not any(map(process_alive, pids)), 5), "the agent's group still runs")

    def assertNoWorkerStarted(self):
        started = [words for words in read_json_lines(self.spawned) if any("worker.py" in word for word in words)]
        self.assertEqual(started, [])
        self.assertEqual(self.queue_files(), {f"{self.waiting.session_id}.json"})

    def test_given_a_running_review_when_terminated_then_a_failed_note_is_kept_and_nothing_else_starts(self):
        for path in (REVIEW, REVIEW_SESSION):
            with self.in_new_world(path):
                # When
                result = self.signal_a_review(signal.SIGTERM, path)

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertAgentKilled()
                note = self.only_note()
                self.assertEqual((note["session"], note["verdict"], note["cause"], note["run"]),
                                 (self.transcript.session_id, "failed", "stopped by SIGTERM", "review"))
                self.assertItemCauses()
                self.assertFalse(self.active_run.exists())
                self.assertNoWorkerStarted()

    def test_given_a_running_review_when_the_user_stops_it_then_no_note_is_kept_and_it_is_reviewed_later(self):
        for number, path in USER_STOPS:
            with self.in_new_world(number, path):
                # When
                result = self.signal_a_review(number, path)

                # Then
                self.assertStopped(result)
                self.assertAgentKilled()
                self.assertEqual(self.notes(), [])
                self.assertItemCauses()
                self.assertFalse(self.active_run.exists())
                self.assertNoWorkerStarted()

                # And a later review covers it.
                self.assertSucceeded(self.review(self.transcript.short_id))
                self.assertEqual(self.only_note()["session"], self.transcript.session_id)

    def test_given_a_note_being_applied_when_interrupted_then_the_next_run_records_it_and_reviews_again(self):
        """R3-17: Ctrl+C after the agent ended."""
        # Given a staging fetch that waits for a FIFO.
        self.transcript = self.session_with_work()
        settings, log = install_git_call_logger(self.sandbox)
        blocked = {**self.block_the_import_of(self.transcript), "IMPROVEMENT_LOOP_IMPORT_TIMEOUT": "30"}
        self.addCleanup(self.stop_git)
        process = self.launch(IMPROVE, "review", **settings, **blocked)
        reading = wait_until(lambda: process.poll() is not None or any(
            "refs/improvement-loop/incoming/" in word for call in read_json_lines(log) for word in call["argv"]
            if "fetch" in call["argv"]), 20)
        self.assertTrue(reading and process.poll() is None, "the review never read the agent's branch")

        # When
        process.send_signal(signal.SIGINT)
        result = self.finish(process)

        # Then
        self.assertStopped(result)
        self.assertEqual(self.notes(), [])
        self.assertTrue(self.active_run.exists(), "active_run.json is gone, so nothing would record the run")
        self.agent_commits.clear()
        self.agent_writes(self.transcript)
        self.assertSucceeded(self.review(**settings))
        self.assertEqual([(note["verdict"], note["cause"] if note["verdict"] == "failed" else None)
                          for note in self.notes()], [("failed", "interrupted"), ("clean", None)])

    def stop_git(self):
        listing = subprocess.run(["ps", "-axww", "-o", "pid=,args="], capture_output=True, text=True, timeout=30,
                                 check=True).stdout
        for line in listing.splitlines():
            pid, _, command = line.strip().partition(" ")
            if str(self.sandbox.root) in command and "git" in command.split(" ")[0]:
                stop_process(int(pid))


class FinishReviewTests(ManualReviewTestCase):
    """A12, the unit half: `worker.finish_review`."""

    def setUp(self):
        super().setUp()
        self.transcript = self.session_with_work()
        (self.sandbox.state / "logs").mkdir()
        self.started = self.leave_active_run(self.transcript)
        self.given = {**self.note(self.transcript, self.ago(minutes=20)), "run_started": self.started}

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
        self.assertFalse(self.active_run.exists())

    def test_given_an_apply_that_fails_when_finished_then_the_note_says_so_and_the_traceback_is_logged(self):
        long = "x" * 400
        for error, unapplied in ((ValueError("bad\nmore"), "ValueError: bad"), (RuntimeError(), "RuntimeError"),
                                 (OSError(long), f"OSError: {long}"[:300])):
            with self.subTest(unapplied=unapplied[:20]):
                # Given
                self.write_notes()
                self.leave_active_run(self.transcript)

                # When
                returned = self.finish_with(error)

                # Then
                self.assertEqual(self.notes(), [{**self.given, "unapplied": unapplied}])
                self.assertEqual(returned, self.notes()[0])
                self.assertFalse(self.active_run.exists())
                self.assertRegex(self.worker_log(), rf"(?s)Traceback .*{type(error).__name__}")

    def test_given_an_apply_the_user_stops_when_finished_then_only_the_next_run_records_it(self):
        # When
        with self.assertRaises(KeyboardInterrupt):
            self.finish_with(KeyboardInterrupt())

        # Then
        self.assertEqual(self.notes(), [])
        self.assertTrue(self.active_run.exists())
        loop_function(self, "loop.runner", "recover_interrupted")(self.sandbox.state)
        note = self.only_note()
        self.assertEqual((note["verdict"], note["cause"], note["run_started"]), ("failed", "interrupted", self.started))

    def test_given_notes_that_cannot_be_written_when_finished_then_the_error_is_raised_and_the_run_stays(self):
        # Given
        self.replace_notes_with_a_directory()

        # When / Then
        finish = loop_function(self, "loop.worker", "finish_review")
        with self.assertRaises(OSError):
            finish(self.sandbox.state, self.given, lambda note: None)
        self.assertTrue(self.active_run.exists())


class UnappliedNoteTests(ManualReviewTestCase):
    """A12, the command half, and the write failures of R3-16 and R3-18."""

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
        for path in (REVIEW, REVIEW_SESSION):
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
                self.assertEqual((self.runs(), [note["session"] for note in self.notes()]), (reviewed, reviewed))
                self.assertCleanedUp()

                # And once its log can be opened, the session is reviewed.
                log.rmdir()
                self.assertSucceeded(self.review(first.short_id))
                self.assertEqual(self.runs(), [*reviewed, first.session_id])

    def test_given_a_note_that_cannot_be_kept_when_reviewed_then_the_run_ends_and_the_next_records_it(self):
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
        self.assertTrue(self.active_run.exists())
        notes.rmdir()
        self.assertSucceeded(self.review(second.short_id))
        self.assertEqual([(note["session"], note["verdict"]) for note in self.notes()],
                         [(first.session_id, "failed"), (second.session_id, "clean")])
        self.assertEqual(self.notes()[0]["cause"], "interrupted")

    def test_given_an_active_run_that_cannot_be_written_when_reviewed_then_no_agent_starts(self):
        for path in (REVIEW, REVIEW_SESSION):
            with self.in_new_world(path):
                # Given
                first, _ = self.two_sessions()

                # When
                result = self.run_path(path, first, PYTHONPATH=str(SUPPORT / "refused_rename"),
                                       STUB_REFUSED_FILE=str(self.active_run))

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertRegex(result.stderr, "improve: couldn't record the run in "
                                                rf"{re.escape(str(self.active_run))}: \S")
                self.assertNothingReviewed()


class InputLimitTests(ManualReviewTestCase):
    """A20."""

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

    def assertWithinCaps(self, data):
        for name, (entries, size) in CAPS.items():
            self.assertLessEqual(len(data[name]), entries, name)
            self.assertLessEqual(json_bytes(data[name]), size, name)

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
        self.assertWithinCaps(data)
        self.assertEqual(data["commits"], self.commits_of(*repos)[:100])
        self.assertEqual([entry["id"] for entry in data["open_items"]], list(range(300, 250, -1)))
        self.assertEqual(data["open_items"][0], {"id": 300, "repo": "api", "source": "skills/x/SKILL.md",
                                                 "cause": "Finding number 300"})
        self.assertEqual(data["reasons"], [{"id": number, "via": "dismiss", "text": f"Reason {number}"}
                                           for number in range(360, 310, -1)])
        self.assertEqual(data["left_out"], {"commits": 4900, "open_items": 250, "reasons": 10})
        self.assertRegex(result.stdout, rf"(?m)^{transcript.short_id}  note: 4,?900 commits, 250 items and 10 reasons "
                                        "were left out of the review's input$")
        argv = self.sandbox.claude_runs()[0]["argv"]
        self.assertLessEqual(len(argv[argv.index("-p") + 1].encode("utf-8")), 100000)
        self.assertEqual(self.only_note()["commits"],
                         [{name: entry[name] for name in ("sha", "repo", "by")} for entry in data["commits"]])

    def test_given_subjects_of_four_byte_characters_when_reviewed_then_the_byte_cap_decides(self):
        # Given
        repo = self.add_history("wide", 120, self.start + timedelta(minutes=1), 5, "{number} " + "\U0001f600" * 150)
        transcript = self.agent_writes(self.saved_session(self.api, repo))
        expected = self.commits_of(repo)
        count = fitting("commits", expected)
        self.assertLess(count, 100)

        # When
        self.assertSucceeded(self.review(transcript.short_id))

        # Then
        (data,) = self.inputs()
        self.assertEqual(data["commits"], expected[:count])
        self.assertEqual(data["left_out"], {"commits": 120 - count, "open_items": 0, "reasons": 0})
        self.assertEqual(len(self.only_note()["commits"]), count)

    def build(self, *items, keys=("api",)):
        document = {"schema": 1, "next_id": 1000, "items": {str(item["id"]): item for item in items}, "repos": {}}
        return loop_function(self, "loop.worker", "build_input")(self.fixed_input(), [], [], document, list(keys))

    def fixed_input(self, **fields):
        return {"session_id": "s", "transcript_path": "/t", "cwd": "/w", "mode": "review", "notes_path": "/n",
                "notes_history": "/h", "repos": [], "user_repos": [], "marketplace": "/m", "plugin_root": "/p",
                "stale_refs": [], "post_mortem": [], "exclude": [], **fields}

    def test_given_long_wide_texts_when_the_input_is_built_then_each_is_cut_and_the_byte_caps_hold(self):
        # Given
        wide = "\U0001f600" * 400
        items = [item_document(number, repo="api", source=wide, summary=f"{wide}\nSecond line.", replies=[
            {"at": f"2026-12-20T10:{number:02d}:00+00:00", "via": "terminal", "text": wide}],
            updated="2026-12-20T10:00:00+00:00") for number in range(1, 41)]

        # When
        data = self.build(*items)

        # Then: equal times go by the higher id.
        listed = [{"id": number, "repo": "api", "source": wide[:200], "cause": wide[:200]}
                  for number in range(40, 0, -1)]
        reasons = [{"id": number, "via": "terminal", "text": wide[:300]} for number in range(40, 0, -1)]
        kept = {"open_items": fitting("open_items", listed), "reasons": fitting("reasons", reasons)}
        self.assertEqual(data["open_items"], listed[:kept["open_items"]])
        self.assertEqual(data["reasons"], reasons[:kept["reasons"]])
        self.assertEqual(data["left_out"], {"commits": 0, **{name: 40 - count for name, count in kept.items()}})
        self.assertEqual((data["since"], data["commits"]), (None, []))

    def test_given_items_of_every_kind_when_the_input_is_built_then_only_those_of_the_configured_repos_are_in_it(self):
        # Given
        reply = [{"at": "2026-12-20T10:00:00+00:00", "via": "dismiss", "text": "No."}]
        items = [item_document(1, repo="api", summary="First line.\nSecond line."),
                 item_document(2, "dismissed", repo="api", replies=reply),
                 item_document(3, "done", repo="api", replies=reply), item_document(4, repo="other", replies=reply),
                 item_document(5, repo=None)]

        # When
        data = self.build(*items)

        # Then
        self.assertEqual(data["open_items"], [{"id": 1, "repo": "api", "source": "skills/x/SKILL.md",
                                               "cause": "First line."}])
        self.assertEqual(data["reasons"], [{"id": 2, "via": "dismiss", "text": "No."}])

    def test_given_a_prompt_around_its_limit_when_built_then_only_one_over_it_is_refused(self):
        # Given
        worker = loop_module(self, "loop.worker")
        build = loop_function(self, "loop.worker", "build_prompt")
        too_large = loop_function(self, "loop.worker", "InputTooLarge")
        base = {**self.fixed_input(), "since": None, "commits": [], "open_items": [], "reasons": [],
                "left_out": {"commits": 0, "open_items": 0, "reasons": 0}}
        room = 100000 - len(build(base).encode("utf-8"))

        # When / Then
        self.assertEqual(worker.PROMPT_BYTES, 100000)
        self.assertEqual(len(build({**base, "cwd": base["cwd"] + "x" * room}).encode("utf-8")), 100000)
        with self.assertRaises(too_large):
            build({**base, "cwd": base["cwd"] + "x" * (room + 1)})

    def test_given_one_entry_of_a_list_left_out_when_reviewed_then_the_note_counts_it_in_the_singular(self):
        """A48."""
        # Given
        repo = self.add_history("r1", 101, self.start + timedelta(minutes=1), 5, "Change {number}")
        transcript = self.agent_writes(self.saved_session(self.api, repo))
        reply = {"at": self.ago(days=2).isoformat(), "via": "dismiss", "text": "No."}
        write_state(self.sandbox, *(item_document(number, "dismissed", repo="api", replies=[reply])
                                    for number in range(1, 52)))

        # When
        result = self.review(transcript.short_id)

        # Then
        self.assertEqual(self.inputs()[0]["left_out"], {"commits": 1, "open_items": 0, "reasons": 1})
        self.assertIn(f"{transcript.short_id}  note: 1 commit, 0 items and 1 reason were left out of the review's "
                      "input", result.stdout.splitlines())

    def test_given_a_configuration_too_large_for_the_prompt_when_reviewed_then_the_review_fails_without_claude(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given
                transcript = self.agent_writes(self.session_with_work())
                config = self.config.read_text(encoding="utf-8")
                marketplace = json.dumps(str(self.sandbox.root / "marketplace"))
                self.config.write_text(config.replace(marketplace, json.dumps("/m" * 50000)), encoding="utf-8")

                # When
                result = self.run_path(path, transcript)

                # Then
                self.assertEqual(self.runs(), [])
                note = self.only_note()
                self.assertEqual((note["verdict"], note["cause"]), ("failed", "input too large"))
                self.assertCleanedUp()
                if path == DRAIN:
                    self.assertEqual(self.queue_files(), {f"failed/{transcript.session_id}.json"})
                    self.assertIn(f"{transcript.short_id}: review failed: input too large", self.worker_log())
                else:
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn(f"{transcript.short_id}  failed: input too large; see ", result.stdout)

    def test_given_lone_surrogates_when_the_input_is_built_then_each_is_one_replacement_character(self):
        # Given: a byte cap would count a surrogate as something else than U+FFFD's three bytes.
        items = [item_document(number, repo="api", source="\ud800" * 200, summary="\udfff" * 200,
                               updated="2026-12-20T10:00:00+00:00") for number in range(1, 41)]

        # When
        data = self.build(*items)

        # Then
        listed = [{"id": number, "repo": "api", "source": "\ufffd" * 200, "cause": "\ufffd" * 200}
                  for number in range(40, 0, -1)]
        self.assertEqual(data["open_items"], listed[:fitting("open_items", listed)])
        self.assertLess(len(data["open_items"]), 40)

    def test_given_nested_values_when_surrogates_are_replaced_then_every_string_is_and_nothing_else_changes(self):
        replace = loop_function(self, "loop.common", "replace_surrogates")
        kept = {"c": 7, "d": None, "e": True, "f": "\U0001f600\u00e9"}
        self.assertEqual(replace({"a": ["x\ud800y", {"b": "\udc00"}], **kept}),
                         {"a": ["x\ufffdy", {"b": "\ufffd"}], **kept})

    def test_given_lone_surrogates_in_the_state_when_reviewed_then_claude_starts_and_reads_replacements(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given
                transcript = self.agent_writes(self.session_with_work())
                reply = {"at": "2026-12-20T10:00:00+00:00", "via": "dismiss", "text": "Not \ud800 now"}
                write_state(self.sandbox, item_document(1, repo="api", summary="Bad \ud800 text"),
                            item_document(2, "dismissed", repo="api", replies=[reply]))

                # When
                self.assertSucceeded(self.run_path(path, transcript))

                # Then
                (data,) = self.inputs()
                self.assertLessEqual({"open_items", "reasons"}, set(data))
                self.assertEqual(data["open_items"][0]["cause"], "Bad \ufffd text")
                self.assertEqual(data["reasons"][0]["text"], "Not \ufffd now")


class NewWorkTests(ManualReviewTestCase):
    """A21."""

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
        for path in EVERY_PATH:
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
    """A22."""

    def test_given_the_transcript_a_review_leaves_when_reviewing_again_then_it_is_never_selected(self):
        for path in EVERY_PATH:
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
    """A24."""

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


class QueueDrainTests(ManualReviewTestCase):
    """A27: each row of R3-14's outcome table."""

    def drain_queue(self, **env):
        result = self.drain(**env)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def two_queued(self):
        """Two sessions that would be reviewed, the first queued first."""
        first, second = (self.agent_writes(self.saved_session(self.api)) for _ in range(2))
        self.queue(first, self.ago(minutes=9))
        self.queue(second, self.ago(minutes=8))
        return first, second

    def file_of(self, transcript):
        return f"{transcript.session_id}.json"

    def assertLogged(self, text):
        self.assertIn(text, self.worker_log())

    def test_given_a_queued_session_without_commits_when_drained_then_it_gets_the_input_a_named_review_gets(self):
        # Given a review by hand whose agent left no note, so that the drain covers the same work.
        transcript = self.saved_session(self.api)
        write_state(self.sandbox, item_document(1, repo="api"))
        self.assertEqual(self.review(transcript.short_id).returncode, 1)
        self.agent_writes(transcript)
        self.queue(transcript, datetime.now(timezone.utc))

        # When
        self.assertSucceeded(self.drain_queue())

        # Then
        self.assertEqual(self.runs(), [transcript.session_id] * 2)
        by_hand, drained = self.inputs()
        own = {"notes_path", "repos"}  # Paths in the run's own directory.
        self.assertEqual({name: value for name, value in drained.items() if name not in own},
                         {name: value for name, value in by_hand.items() if name not in own})
        self.assertEqual([Path(repo).name for repo in drained["repos"]], ["api"])
        self.assertEqual(set(drained), {
            "session_id", "transcript_path", "cwd", "mode", "since", "notes_path", "notes_history", "repos",
            "user_repos", "marketplace", "plugin_root", "stale_refs", "post_mortem", "exclude", "commits",
            "open_items", "reasons", "left_out"})
        self.assertEqual((drained["transcript_path"], drained["cwd"]), (str(transcript.path), str(self.api)))
        self.assertEqual(self.queue_files(), set())
        self.assertLogged(f"{transcript.short_id}: reviewed")

    def test_given_a_review_that_fails_when_drained_then_its_file_is_kept_and_the_next_session_runs(self):
        # Given
        first, second = self.two_queued()
        del self.agent_notes[first.session_id]

        # When
        self.assertSucceeded(self.drain_queue())

        # Then
        self.assertEqual(self.runs(), [first.session_id, second.session_id])
        self.assertEqual(self.queue_files(), {f"failed/{self.file_of(first)}"})
        self.assertLogged(f"{first.short_id}: review failed: no valid note")
        self.assertLogged(f"{second.short_id}: reviewed")

    def test_given_a_run_log_that_cannot_be_opened_when_drained_then_its_file_is_kept_without_a_note(self):
        # Given a folder where the first session's log belongs, and work that a later review by hand selects.
        first, second = self.two_queued()
        self.commit(self.api, "By hand", self.ago(minutes=40))
        log = self.sandbox.state / "logs" / f"{first.session_id}.log"
        log.mkdir(parents=True)

        # When
        self.assertSucceeded(self.drain_queue())

        # Then
        self.assertEqual((self.runs(), self.only_note()["session"]), ([second.session_id], second.session_id))
        self.assertEqual(self.queue_files(), {f"failed/{self.file_of(first)}"})
        self.assertRegex(self.worker_log(), rf"{first.short_id}: couldn't open its log {re.escape(str(log))}: \S")
        log.rmdir()
        self.assertSucceeded(self.review())
        self.assertEqual(self.runs(), [second.session_id, first.session_id])

    def test_given_a_note_that_cannot_be_applied_when_drained_then_its_file_is_kept_and_the_next_session_runs(self):
        # Given
        first, second = self.two_queued()
        blocked = self.block_the_import_of(first)

        # When
        self.assertSucceeded(self.drain_queue(**blocked))

        # Then
        self.assertEqual(self.runs(), [first.session_id, second.session_id])
        self.assertEqual(self.queue_files(), {f"failed/{self.file_of(first)}"})
        unapplied = self.notes()[0].get("unapplied")
        self.assertTrue(unapplied, self.notes())
        line = (f"{first.short_id}: its note couldn't be applied: {unapplied}; it is kept in "
                f"{self.sandbox.state}/notes.jsonl")
        log = self.worker_log()
        self.assertIn(line, log)
        self.assertIn("Traceback", log[:log.index(line)])

    def test_given_a_session_reviewed_since_it_was_queued_when_drained_then_its_file_just_goes(self):
        # Given a later run's note, and work that is newer than it.
        transcript = self.agent_writes(self.saved_session(self.api, end=self.ago(minutes=1)))
        self.queue(transcript, self.ago(minutes=9))
        self.write_notes(self.note(transcript, self.ago(minutes=8), reviewed_through=self.ago(hours=1).isoformat()))

        # When
        self.assertSucceeded(self.drain_queue())

        # Then
        self.assertEqual((self.runs(), self.queue_files()), ([], set()))
        self.assertNotIn(transcript.short_id, self.worker_log())

    def test_given_a_session_with_nothing_new_when_drained_then_its_file_goes_and_the_log_says_why(self):
        # Given
        transcript = self.agent_writes(self.saved_session(self.api))
        self.write_notes(self.note(transcript, self.ago(hours=1)))
        self.queue(transcript)

        # When
        self.assertSucceeded(self.drain_queue())

        # Then
        self.assertEqual((self.runs(), self.queue_files()), ([], set()))
        self.assertLogged(f"{transcript.short_id}: nothing new to review")

    def test_given_sessions_the_loop_will_not_review_when_drained_then_each_is_kept_with_its_reason(self):
        # Given
        self.configure(self.api, installed=self.ago(days=2))
        missing = Transcript(self.claude_dir)
        own = self.saved_session(self.sandbox.state / "runs" / "r1")
        early = self.saved_session(self.api, start=self.ago(days=3, hours=1), end=self.ago(days=3))
        damaged = Transcript(self.claude_dir)
        damaged.raw(b"not json")
        damaged.write(self.end)
        reasons = {
            missing: f"no session {missing.session_id} was active in the last seven days",
            own: f"session {own.short_id} is one of the loop's own runs",
            early: f"session {early.short_id} was last active before the loop was installed",
            damaged: f"can't read session {damaged.short_id}: no line with a time and a folder"}
        for transcript in reasons:
            self.agent_writes(transcript)
            self.queue(transcript)

        # When
        self.assertSucceeded(self.drain_queue())

        # Then
        self.assertNothingReviewed()
        self.assertEqual(self.queue_files(), {f"failed/{self.file_of(transcript)}" for transcript in reasons})
        for transcript, reason in reasons.items():
            self.assertRegex(self.worker_log(), rf"(?m)\bskipping {transcript.short_id}: {reason}$")

    def test_given_files_that_name_no_session_when_drained_then_they_are_kept_and_the_next_session_runs(self):
        # Given
        self.queue_text("broken.json", "{broken")
        self.queue_text("unsafe.json", json.dumps({"session_id": "../../notes", "transcript_path": "/t", "cwd": "/",
                                                   "queued_at": self.ago(minutes=9).isoformat()}))
        transcript = self.agent_writes(self.saved_session(self.api))
        self.queue(transcript)

        # When
        self.assertSucceeded(self.drain_queue())

        # Then
        self.assertEqual(self.runs(), [transcript.session_id])
        self.assertEqual(self.queue_files(), {"failed/broken.json", "failed/unsafe.json"})
        for name in ("broken.json", "unsafe.json"):
            self.assertLogged(f"skipping {name}: it names no session")

    def assertDrainEndedWithTheQueueKept(self, sessions, pattern):
        """No session ran, every file is still queued, and the line is there once, or twice with the one recheck."""
        self.assertNothingReviewed()
        self.assertEqual(self.queue_files(), {self.file_of(transcript) for transcript in sessions})
        self.assertIn(len(re.findall(pattern, self.worker_log())), (1, 2), self.worker_log())
        self.assertTrue(lock_is_free(self.sandbox.state / "worker.lock"))

    def test_given_a_failure_every_session_would_meet_when_drained_then_it_ends_with_the_queue_as_it_was(self):
        refused = {"PYTHONPATH": str(SUPPORT / "refused_rename"), "STUB_REFUSED_FILE": None}
        cases = {
            "a missing tool": ({}, r"missing required tools: bwrap\b"),
            "a sandbox that can't start": ({"STUB_SANDBOX_FAIL": "1"}, r"the review sandbox can't start: \S"),
            "low disk": ({"IMPROVEMENT_LOOP_MIN_FREE": MORE_THAN_ANY_DISK}, LOW_DISK.pattern),
            "an active run that can't be written": (refused, r"couldn't record the run in \S+/active_run\.json: \S"),
        }
        for name in cases:
            with self.in_new_world(name):
                if name in LINUX_ONLY and not sys.platform.startswith("linux"):
                    self.skipTest("Claude Code's sandbox needs bwrap and socat on Linux only")
                # Given
                sessions = self.two_queued()
                env, pattern = cases[name]
                if name == "a missing tool":
                    (self.sandbox.bin / "bwrap").unlink()
                if "STUB_REFUSED_FILE" in env:
                    env = {**env, "STUB_REFUSED_FILE": str(self.active_run)}

                # When
                self.drain_queue(**env)

                # Then
                self.assertDrainEndedWithTheQueueKept(sessions, pattern)

    def test_given_a_killed_run_that_cannot_be_recorded_when_drained_then_it_ends_with_the_queue_as_it_was(self):
        # Given
        sessions = self.two_queued()
        self.leave_active_run(sessions[0])
        before = self.active_run.read_bytes()
        self.replace_notes_with_a_directory()

        # When
        self.drain_queue()

        # Then
        self.assertEqual((self.runs(), self.active_run.read_bytes()), ([], before))
        self.assertEqual(self.queue_files(), {self.file_of(transcript) for transcript in sessions})
        self.assertRegex(self.worker_log(),
                         rf"couldn't record the interrupted review of {sessions[0].short_id}: \S")

    def test_given_a_note_that_cannot_be_kept_when_drained_then_the_next_run_records_it_and_goes_on(self):
        # Given
        first, second = self.two_queued()
        process, release = self.start_gated(WORKER, on=first)
        notes = self.replace_notes_with_a_directory()

        # When
        release()
        self.finish(process)

        # Then
        self.assertEqual(self.runs(), [first.session_id])
        self.assertEqual(self.queue_files(), {self.file_of(first), self.file_of(second)})
        self.assertRegex(self.worker_log(), rf"{first.short_id}: couldn't record the note: \S")
        self.assertTrue(self.active_run.exists())

        # And once notes can be written, the failure is recorded and counts as this file's review.
        notes.rmdir()
        self.assertSucceeded(self.drain_queue())
        self.assertEqual(self.runs(), [first.session_id, second.session_id])
        self.assertEqual([(note["session"], note.get("cause")) for note in self.notes()][0],
                         (first.session_id, "interrupted"))
        self.assertEqual(self.queue_files(), set())

    def test_given_a_running_drain_when_signalled_then_the_session_is_kept_as_failed(self):
        lines = {signal.SIGINT: "stopped; not reviewed", signal.SIGHUP: "stopped; not reviewed",
                 signal.SIGTERM: "review failed: stopped by SIGTERM"}
        for number in lines:
            with self.in_new_world(number):
                # Given
                transcript = self.agent_writes(self.session_with_work())
                self.queue(transcript)
                process, _ = self.start_gated(WORKER, on=transcript)

                # When
                process.send_signal(number)
                process.communicate(timeout=PROCESS_SECONDS)

                # Then
                self.assertEqual(process.returncode, 1)  # R3-43
                agent = self.sandbox.claude_runs()[0]["pid"]
                self.assertTrue(wait_until(lambda: not process_alive(agent), 5), "the agent still runs")
                self.assertEqual(self.queue_files(), {f"failed/{self.file_of(transcript)}"})
                self.assertLogged(f"{transcript.short_id}: {lines[number]}")
                self.assertEqual([note["cause"] for note in self.notes()],
                                 ["stopped by SIGTERM"] if number == signal.SIGTERM else [])
                self.assertFalse(self.active_run.exists())
                if number != signal.SIGTERM:
                    self.assertSucceeded(self.review())
                    self.assertEqual(self.only_note()["session"], transcript.session_id)

    def test_given_state_a_newer_version_wrote_when_drained_then_nothing_runs_and_the_queue_waits(self):
        # Given
        sessions = self.two_queued()
        write_state(self.sandbox, schema=99)

        # When
        self.drain_queue()

        # Then
        self.assertDrainEndedWithTheQueueKept(sessions, "the loop was updated by a newer plugin version")

    def test_given_state_that_breaks_during_a_review_when_drained_then_the_next_session_waits(self):
        # Given
        first, second = self.two_queued()
        self.agent_writes(first, self.noted())
        process, release = self.start_gated(WORKER, on=first)
        (self.sandbox.state / "state.json").write_text("{broken", encoding="utf-8")

        # When
        release()
        self.finish(process)

        # Then
        self.assertEqual(self.runs(), [first.session_id])
        self.assertTrue(self.only_note().get("unapplied"), self.notes())
        self.assertEqual(self.queue_files(), {f"failed/{self.file_of(first)}", self.file_of(second)})
        self.assertLogged("state.json")

    def test_given_a_held_run_lock_when_drained_then_the_worker_leaves_quietly(self):
        # Given
        sessions = self.two_queued()

        # When
        with held_worker_lock(self.sandbox, lock_content("review", "user")):
            result = self.drain_queue()

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.queue_files(), {self.file_of(transcript) for transcript in sessions})
        self.assertNothingReviewed()
        self.assertEqual(self.worker_log(), "")


class PrintedTextTests(ManualReviewTestCase):
    """A30."""

    ODD = "od\x1b[31md\u202ename\u2066x\x07"
    PLAIN = "od[31mdnamex"

    def assertPlain(self, result):
        self.assertIsNone(CONTROL_TEXT.search(result.stdout + result.stderr), ascii(result.stdout + result.stderr))

    def test_given_a_folder_name_with_control_characters_when_reviewed_then_its_line_is_plain(self):
        for path in (REVIEW, REVIEW_SESSION):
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
    """A31."""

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

    def test_given_a_command_to_run_when_claude_is_not_on_path_then_the_review_runs(self):
        for path in EVERY_PATH:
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
    """A34."""

    CASES = {"exit 3": "claude exited with status 3; its note was applied",
             "no time left": "claude ran out of time; its note was applied"}

    def settings(self, case, transcript):
        if case == "exit 3":
            return {"STUB_CLAUDE_EXIT_CODES": json.dumps({transcript.session_id: 3})}
        return {"IMPROVEMENT_LOOP_TIMEOUT": "2", "STUB_CLAUDE_SLEEP": "30"}

    def test_given_a_valid_note_from_an_agent_that_ends_badly_when_reviewed_then_the_note_is_applied(self):
        for case, path in itertools.product(self.CASES, EVERY_PATH):
            with self.in_new_world(case, path):
                # Given
                transcript = self.agent_writes(self.session_with_work(), self.noted())

                # When
                result = self.run_path(path, transcript, **self.settings(case, transcript))

                # Then
                self.assertItemCauses("The guide repeats a step.")
                self.assertEqual(self.only_note()["verdict"], "note-only")
                self.assertCleanedUp()
                if path == DRAIN:
                    self.assertSucceeded(result)
                    self.assertEqual(self.queue_files(), set())
                    self.assertIn(f"{transcript.short_id}: reviewed", self.worker_log())
                else:
                    self.assertPrinted(
                        result, "Reviewing 1 session; Ctrl+C stops.", self.start_line(transcript),
                        f"{transcript.short_id}  note: {self.CASES[case]}", f"{transcript.short_id}  done: item #1",
                        "Reviewed 1 session.")


class QueuedMeanwhileTests(ManualReviewTestCase):
    """A35."""

    def test_given_sessions_queued_during_a_review_when_it_ends_then_the_worker_reviews_only_what_is_left(self):
        # Given a review by hand, during which its own session and another one end.
        reviewed = self.agent_writes(self.session_with_work())
        waiting = self.agent_writes(self.saved_session(self.new_repo("quiet")))
        spawned = self.sandbox.root / "spawned.jsonl"
        process, release = self.start_gated(
            IMPROVE, "review", on=reviewed, IMPROVEMENT_LOOP_SPAWN="1", PYTHONPATH=str(SUPPORT / "spawn_log"),
            STUB_SPAWN_LOG=str(spawned))
        now = datetime.now(timezone.utc)
        self.queue(reviewed, now)
        self.queue(waiting, now + timedelta(seconds=1))
        turned_away = self.drain()

        # When
        release()
        result = self.finish(process)

        # Then
        self.assertSucceeded(turned_away)
        self.assertSucceeded(result)
        started = [words for words in read_json_lines(spawned) if any("worker.py" in word for word in words)]
        self.assertEqual(len(started), 1, started)
        lock = self.sandbox.state / "worker.lock"
        self.assertTrue(wait_until(lambda: not self.queue_files() and lock_is_free(lock), 20), self.worker_log())
        self.assertEqual(self.runs(), [reviewed.session_id, waiting.session_id])
        self.assertEqual([run["lock"]["started_by"] for run in self.sandbox.claude_runs()], ["user", "session-end"])
        self.assertIn(f"{reviewed.short_id}: nothing new to review", self.worker_log())


class ClaimTests(unittest.TestCase):
    """A44, the unit half: runner.put_back(claimed, queue) -> None (R3-40)."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.queue = Path(directory.name) / "queue"
        (self.queue / "processing").mkdir(parents=True)
        self.claimed = self.queue / "processing" / "s1.json"
        self.claimed.write_text("claimed", encoding="utf-8")

    def left(self):
        return {str(path.relative_to(self.queue)): path.read_text(encoding="utf-8")
                for path in self.queue.rglob("*") if path.is_file()}

    def test_given_a_claim_when_put_back_then_the_newer_file_of_the_session_wins(self):
        put_back = loop_function(self, "loop.runner", "put_back")
        no_links = {"with hard links": None, "refused": PermissionError(1, "Operation not permitted"),
                    "not supported": OSError(95, "Operation not supported")}
        for name, error in no_links.items():
            for newer, expected in ((None, "claimed"), ("newer", "newer")):
                with self.subTest(links=name, newer=newer):
                    # Given
                    (self.queue / "s1.json").unlink(missing_ok=True)
                    self.claimed.write_text("claimed", encoding="utf-8")
                    if newer:
                        (self.queue / "s1.json").write_text(newer, encoding="utf-8")

                    # When
                    with mock.patch("os.link", side_effect=error) if error else nullcontext():
                        self.assertIsNone(put_back(self.claimed, self.queue))

                    # Then
                    self.assertEqual(self.left(), {"s1.json": expected})


class CloneStepTests(ManualReviewTestCase):
    """What happens to a session after the selection and before its agent starts, while the clones are made."""

    def in_the_clone_step(self, program, **values):
        """Run a Python program, with these values as `given`, when the first repo is refreshed."""
        script = self.sandbox.root / "clone_step.py"
        script.write_text("import json, os, pathlib, subprocess, time\n"
                          "from datetime import datetime, timezone\n"
                          f"given = json.loads({json.dumps(json.dumps(values))})\n{textwrap.dedent(program)}"
                          "pathlib.Path(__file__ + '.done').write_text(str(time.time()))\n",
                          encoding="utf-8")
        self.step_ended = Path(f"{script}.done")
        install_stub_git(self.sandbox.bin, self.sandbox.root, {
            "words": ["+refs/heads/*:refs/remotes/origin/*"], "once": str(self.sandbox.root / "clone-step-began"),
            "run": [sys.executable, str(script)]})

    def step_time(self):
        self.assertTrue(self.step_ended.exists(), "no repo was refreshed")
        return float(self.step_ended.read_text(encoding="utf-8"))

    QUEUE_AGAIN = """
        document = {**given["item"], "queued_at": datetime.now(timezone.utc).isoformat()}
        target = pathlib.Path(given["queue"])
        target.mkdir(exist_ok=True)
        (target / ".new.tmp").write_text(json.dumps(document))
        os.replace(target / ".new.tmp", target / (given["item"]["session_id"] + ".json"))
    """
    GO_ON = """
        with open(given["transcript"], "a") as transcript:
            transcript.write(given["lines"])
        os.utime(given["transcript"], (given["at"], given["at"]))
        # The user's own commit, so with their configuration, which the refresh leaves out.
        environment = {key: value for key, value in os.environ.items() if key != "GIT_CONFIG_GLOBAL"}
        subprocess.run([given["git"], "-C", given["repo"], "commit", "-q", "--allow-empty", "-m", "Late"], check=True,
                       env=environment)
    """

    def queued_item(self, transcript, reason="exit"):
        return {"session_id": transcript.session_id, "transcript_path": str(transcript.path), "cwd": str(self.api),
                "reason": reason}

    def test_given_a_session_that_goes_on_and_ends_in_the_clone_step_when_drained_then_only_the_rest_is_reviewed(self):
        """A44."""
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given
                transcript = self.agent_writes(self.session_with_work("Early"))
                later = self.ago(minutes=3)
                count = transcript.user("One more thing.", later, self.api)
                self.in_the_clone_step(
                    self.GO_ON + self.QUEUE_AGAIN, item=self.queued_item(transcript), git=REAL_GIT,
                    queue=str(self.sandbox.state / "queue"), transcript=str(transcript.path), repo=str(self.api),
                    lines=transcript.lines[count - 1].decode("utf-8") + "\n", at=later.timestamp())

                # When
                self.assertSucceeded(self.run_path(path, transcript))
                self.assertSucceeded(self.drain())

                # Then the first note covers what its selection read.
                self.assertEqual(self.runs(), [transcript.session_id] * 2, self.worker_log())
                early, late = (self.git(self.api, "rev-parse", ref) for ref in ("HEAD~1", "HEAD"))
                first, second = self.notes()
                self.assertLess(seconds_of(first["run_started"]), self.step_time())
                self.assertEqual(seconds_of(first["reviewed_through"]), self.end.timestamp())
                self.assertEqual([entry["sha"] for entry in first["commits"]], [early])
                self.assertEqual(self.sandbox.claude_runs()[0]["active_run"]["run_started"], first["run_started"])

                # And the second starts there.
                self.assertEqual(self.inputs()[1]["since"], first["reviewed_through"])
                self.assertEqual([entry["sha"] for entry in second["commits"]], [late])
                self.assertEqual(seconds_of(second["reviewed_through"]), later.timestamp())
                self.assertEqual(self.queue_files(), set())

    def test_given_a_review_that_fails_when_it_is_noted_then_its_start_is_the_selections_time(self):
        """A44: a `failed` note of every kind."""
        for case, path in itertools.product(("no valid note", "input too large", "stopped by SIGTERM"), EVERY_PATH):
            with self.in_new_world(case, path):
                # Given
                transcript = self.session_with_work()
                if case == "input too large":
                    marketplace = json.dumps(str(self.sandbox.root / "marketplace"))
                    self.config.write_text(self.config.read_text(encoding="utf-8").replace(
                        marketplace, json.dumps("/m" * 50000)), encoding="utf-8")
                self.in_the_clone_step("")

                # When
                if case == "stopped by SIGTERM":
                    if path == DRAIN:
                        self.queue(transcript)
                    process, _ = self.start_gated(*{
                        REVIEW: (IMPROVE, "review"), REVIEW_SESSION: (IMPROVE, "review", transcript.short_id),
                        DRAIN: (WORKER,)}[path], on=transcript)
                    process.send_signal(signal.SIGTERM)
                    process.communicate(timeout=PROCESS_SECONDS)
                else:
                    self.run_path(path, transcript)

                # Then
                note = self.only_note()
                self.assertEqual((note["verdict"], note["cause"]), ("failed", case))
                self.assertLess(seconds_of(note["run_started"]), self.step_time())

    def test_given_a_claim_left_queued_when_the_session_was_queued_again_then_the_newer_file_stays(self):
        """A44: here the drain ends because active_run.json can't be written."""
        # Given
        transcript = self.agent_writes(self.session_with_work())
        name = self.queue(transcript)
        self.in_the_clone_step(self.QUEUE_AGAIN, item=self.queued_item(transcript, "newer"),
                               queue=str(self.sandbox.state / "queue"))

        # When
        self.assertSucceeded(self.drain(PYTHONPATH=str(SUPPORT / "refused_rename"),
                                        STUB_REFUSED_FILE=str(self.active_run)))

        # Then
        self.assertNothingReviewed()
        self.assertGreater(self.step_time(), 0)
        self.assertEqual(self.queue_files(), {name})
        kept = json.loads((self.sandbox.state / "queue" / name).read_text(encoding="utf-8"))
        self.assertEqual(kept["reason"], "newer")

    def test_given_an_abandoned_claim_when_the_session_was_queued_again_then_the_newer_file_stays(self):
        """A44: here the drain ends because the disk is low."""
        # Given
        transcript = self.agent_writes(self.session_with_work())
        processing = self.sandbox.state / "queue" / "processing"
        processing.mkdir(parents=True)
        name = f"{transcript.session_id}.json"
        for folder, reason in ((processing, "older"), (processing.parent, "newer")):
            (folder / name).write_text(json.dumps({**self.queued_item(transcript, reason),
                                                   "queued_at": self.ago(minutes=5).isoformat()}), encoding="utf-8")

        # When
        self.assertSucceeded(self.drain(IMPROVEMENT_LOOP_MIN_FREE=MORE_THAN_ANY_DISK))

        # Then
        self.assertEqual(self.queue_files(), {name})
        self.assertEqual(json.loads((processing.parent / name).read_text(encoding="utf-8"))["reason"], "newer")

    def test_given_state_that_breaks_in_a_review_when_it_is_read_then_the_run_ends_without_a_note(self):
        """A45: a StateFileError."""
        for path in EVERY_PATH:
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
                if path == DRAIN:
                    self.assertEqual(self.queue_files(), {f"{transcript.session_id}.json"}, self.worker_log())
                    self.assertIn("state.json", self.worker_log())
                    self.assertNotIn("review failed", self.worker_log())
                else:
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn("state.json", result.stderr)


class FailingRunTests(ManualReviewTestCase):
    """A45: an OSError in a review (R3-41)."""

    def two_failing(self, path, **env):
        """Review two sessions, the first queued or active last. Return them and the result."""
        ends = [self.ago(hours=2), self.ago(hours=3)]
        sessions = [self.agent_writes(self.saved_session(self.api, end=end)) for end in ends]
        self.commit(self.api, "By hand", self.ago(minutes=40))
        if path == DRAIN:
            for minutes, transcript in zip((9, 8), sessions):
                self.queue(transcript, self.ago(minutes=minutes))
        words = {REVIEW: (IMPROVE, "review"), REVIEW_SESSION: (IMPROVE, "review", sessions[0].short_id),
                 DRAIN: (WORKER,)}[path]
        result = run(patched_command(self.patches, *words), env=self.sandbox.env(**self.agent_environment(**env)),
                     cwd=self.sandbox.root)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return (sessions if path != REVIEW_SESSION else sessions[:1]), ends, result

    def assertEachFailed(self, path, sessions, ends, result, errors):
        causes = [f"couldn't run the review: {error}" for error in errors]
        self.assertEqual([(note["session"], note["verdict"], note["cause"]) for note in self.notes()],
                         [(transcript.session_id, "failed", cause) for transcript, cause in zip(sessions, causes)],
                         result.stdout + result.stderr + self.worker_log())
        self.assertEqual(self.runs(), [])
        self.assertFalse(self.active_run.exists())
        self.assertTrue(lock_is_free(self.sandbox.state / "worker.lock"))
        logs = [self.sandbox.state / "logs" / f"{transcript.session_id}.log" for transcript in sessions]
        for log in logs:
            self.assertIn("Traceback", log.read_text(encoding="utf-8"))
        if path == DRAIN:
            self.assertSucceeded(result)
            self.assertEqual(self.queue_files(), {f"failed/{transcript.session_id}.json" for transcript in sessions})
            for transcript, cause in zip(sessions, causes):
                self.assertIn(f"{transcript.short_id}: review failed: {cause}", self.worker_log())
            return
        lines = [line for transcript, end, cause, log in zip(sessions, ends, causes, logs) for line in (
            self.start_line(transcript, end=end), f"{transcript.short_id}  failed: {cause}; see {log}")]
        count = "2 sessions" if len(sessions) == 2 else "1 session"
        self.assertPrinted(result, f"Reviewing {count}; Ctrl+C stops.", *lines,
                           f"Reviewed {count}; {len(sessions)} failed.", code=1)

    def test_given_a_prompt_that_is_gone_when_reviewed_then_each_session_fails_and_the_run_goes_on(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given
                gone = self.sandbox.root / "gone" / "prompt.md"
                self.patches = {"loop.worker.PROMPT_FILE": gone}

                # When
                sessions, ends, result = self.two_failing(path)

                # Then
                self.assertEachFailed(path, sessions, ends, result,
                                      [f"[Errno 2] No such file or directory: '{gone}'"] * len(sessions))

    @unittest.skipIf(os.geteuid() == 0, "root can write in a read-only folder")
    def test_given_a_run_directory_that_cannot_be_made_when_reviewed_then_each_session_fails_and_the_run_goes_on(self):
        for path in EVERY_PATH:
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
                self.assertEachFailed(path, sessions, ends, result, [
                    f"[Errno 13] Permission denied: '{disk / transcript.session_id}'" for transcript in sessions])


class ConfigurationReadAgainTests(ManualReviewTestCase):
    """A46 (R3-42)."""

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
        for path in (REVIEW, REVIEW_SESSION):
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

    def test_given_a_configuration_lost_between_two_files_when_drained_then_the_second_stays_queued(self):
        for name, content in (("removed", None), ("broken", "repos = [")):
            with self.in_new_world(name):
                # Given a first session with nothing new, in a folder where only the selection runs git. The
                # configuration is lost while it is selected, after it was read for this file.
                elsewhere = self.new_repo("elsewhere")
                first = self.saved_session(elsewhere)
                self.write_notes(self.note(first, self.ago(hours=1)))
                second = self.agent_writes(self.saved_session(self.api))
                self.queue(first, self.ago(minutes=9))
                self.queue(second, self.ago(minutes=8))
                program = ("import pathlib, sys\nconfig = pathlib.Path(sys.argv[1])\n"
                           + ("config.unlink()" if content is None else f"config.write_text({content!r})"))
                install_stub_git(self.sandbox.bin, self.sandbox.root, {
                    "words": [], "folder": str(elsewhere), "once": str(self.sandbox.root / "lost"),
                    "run": [sys.executable, "-c", program, str(self.config)]})

                # When
                result = self.drain()

                # Then
                self.assertSucceeded(result)
                self.assertTrue((self.sandbox.root / "lost").exists(), "the first session was never selected")
                self.assertIn(f"{first.short_id}: nothing new to review", self.worker_log())
                self.assertNothingRun()
                self.assertEqual(self.queue_files(), {f"{second.session_id}.json"})
                self.assertIn(self.NOT_CONFIGURED if name == "removed" else "config.toml", self.worker_log())

    def assertNothingRun(self):
        self.assertEqual(self.runs(), [])
        self.assertFalse(self.active_run.exists())

    def test_given_a_repo_added_between_two_files_when_drained_then_the_second_review_has_it(self):
        # Given
        docs = self.new_repo("docs")
        first, second = (self.agent_writes(self.saved_session(self.api)) for _ in range(2))
        self.queue(first, self.ago(minutes=9))
        self.queue(second, self.ago(minutes=8))
        process, release = self.start_gated(WORKER, on=first)
        self.configure(self.api, docs)

        # When
        release()
        self.assertSucceeded(self.finish(process))

        # Then
        self.assertEqual([sorted(Path(clone).name for clone in each["repos"]) for each in self.inputs()],
                         [["api"], ["api", "docs"]])


class LastLineTests(ManualReviewTestCase):
    """A47 (R3-43)."""

    STOPS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

    def two_sessions(self):
        first, second = (self.agent_writes(self.saved_session(self.api, end=self.ago(hours=hours)))
                         for hours in (2, 3))
        self.commit(self.api, "By hand", self.ago(minutes=40))
        return first, second

    def test_given_a_running_drain_when_stopped_then_it_exits_1_and_leaves_the_rest_queued(self):
        for number in self.STOPS:
            with self.in_new_world(number):
                # Given
                first, second = self.two_sessions()
                self.queue(first, self.ago(minutes=9))
                self.queue(second, self.ago(minutes=8))
                process, _ = self.start_gated(WORKER, on=first)

                # When
                process.send_signal(number)
                result = self.finish(process)

                # Then
                self.assertEqual(result.returncode, 1, self.worker_log())
                self.assertEqual(self.runs(), [first.session_id])
                self.assertEqual(self.queue_files(), {f"failed/{first.session_id}.json", f"{second.session_id}.json"})

                # And a drain that nothing stops exits 0.
                self.assertSucceeded(self.drain())
                self.assertEqual(self.runs(), [first.session_id, second.session_id])

    def test_given_a_running_review_when_stopped_then_its_last_line_says_so(self):
        for number, path in itertools.product(self.STOPS, (REVIEW, REVIEW_SESSION)):
            with self.in_new_world(number, path):
                # Given
                first, _ = self.two_sessions()
                process, _ = self.start_gated(IMPROVE, "review", *([first.short_id] if path == REVIEW_SESSION else []),
                                              on=first)

                # When
                process.send_signal(number)
                result = self.finish(process)

                # Then
                log = self.sandbox.state / "logs" / f"{first.session_id}.log"
                last = (f"{first.short_id}  failed: stopped by SIGTERM; see {log}" if number == signal.SIGTERM
                        else f"stopped; {first.short_id} wasn't reviewed")
                self.assertPrinted(
                    result, f"Reviewing {'2 sessions' if path == REVIEW else '1 session'}; Ctrl+C stops.",
                    self.start_line(first, end=self.ago(hours=2)), last, code=1)

    def test_given_an_active_run_that_cannot_be_written_when_reviewed_then_there_is_no_last_line(self):
        # Given
        first, _ = self.two_sessions()

        # When
        result = self.review(PYTHONPATH=str(SUPPORT / "refused_rename"), STUB_REFUSED_FILE=str(self.active_run))

        # Then
        self.assertPrinted(result, "Reviewing 2 sessions; Ctrl+C stops.",
                           self.start_line(first, end=self.ago(hours=2)), code=1)
        self.assertRegex(result.stderr.splitlines()[-1],
                         rf"^improve: couldn't record the run in {re.escape(str(self.active_run))}: \S")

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


class LockFileTests(ManualReviewTestCase):
    """A48: a worker.lock that can't be opened (R2-17)."""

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
