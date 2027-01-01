"""Acceptance tests for repos that several sessions share, and for the selection's limits (Release 3).

They run `improve review --dry-run`, `improve review` and `improve review <session>` as subprocesses, with `claude`,
`gh` and GitHub stubbed. The requirements are section 14's Release 3 choices in
docs/design/improvement-loop-redesign.md; R3-n names one of them, and A-n a row of its acceptance table.
"""

from datetime import timedelta
import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import REAL_GIT, install_stub_git, write_executable  # noqa: E402
from session_fixtures import set_mtime, transcript_time  # noqa: E402
from timer_fixtures import turn_timer_on  # noqa: E402
from test_loop_sessions_acceptance import (  # noqa: E402
    CLAUDE_TRAILER, NO_COMMITS, OTHER, USER, WOULD_REVIEW, SessionsTestCase, commit_counts,
)
from test_loop_units import load  # noqa: E402

UNREAD_REASON = ": a run reads the 1,000 most recently active within 10 minutes."
ONE_UNREAD = f"1 session active in the last seven days wasn't read{UNREAD_REASON}"
TWO_UNREAD = f"2 sessions active in the last seven days weren't read{UNREAD_REASON}"
FOUR_UNREAD = f"4 sessions active in the last seven days weren't read{UNREAD_REASON}"
# One second for the whole selection, and the note that sessions had before the corrected R3-2 counted them.
SHORT_SELECTION = {"IMPROVEMENT_LOOP_SELECT_TIMEOUT": "1"}
OLD_NOTE = "the selection ran out of time before"
NO_TIMER = "Automatic reviews need the timer: run improve timer on."


class ReviewedSessionsTestCase(SessionsTestCase):
    """Adds repos on the stub GitHub, and reviews whose agent finds nothing."""

    def publish(self, *repos):
        """Give each repo a GitHub origin that a local bare repository serves, and push its main there."""
        for repo in repos:
            fixtures.create_origin(self.sandbox, repo.name)
            fixtures.serve_github_from(self.sandbox, repo)
            self.git(repo, "config", "remote.origin.url", fixtures.ssh_url(repo.name))
            self.git(repo, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
            self.git(repo, "push", "-q", "-u", "origin", "main")

    def review_environment(self, *transcripts, **env):
        """The stub claude, writing a clean note for each of these sessions."""
        notes = {transcript.session_id: [{"session": transcript.session_id, "verdict": "clean"}]
                 for transcript in transcripts}
        return {"TZ": "UTC", "IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(),
                "STUB_CLAUDE_NOTE": json.dumps(notes), **env}

    def review(self, *arguments, sessions=(), **env):
        """Run `improve review [<session>]`, whose agent finds nothing in any of the sessions."""
        return self.improve("review", *arguments, **self.review_environment(*sessions, **env))

    def reviewed(self):
        """The sessions the stub claude was started for, in order."""
        return [run["session"] for run in self.sandbox.claude_runs()]

class AttributionTests(SessionsTestCase):
    """A19 as the dry run shows it: each of two sessions that used a repo has only its own evidence."""

    def test_given_a_commit_and_two_sessions_when_listed_then_each_ones_own_evidence_decides(self):
        # Given commits that `theirs` printed or a trailer names, and how each session is to count them.
        by_model, by_user, by_others = {"model": 1}, {"user": 1}, {"other": 1}
        cases = {
            "by-hand": ("A change", USER, True, by_user, by_model),
            "co-author": (f"A change\n\n{CLAUDE_TRAILER}", USER, True, by_model, by_model),
            "by-pat": ("A change", OTHER, True, by_others, by_model),
            "trailer-user": ("A change\n\nClaude-Session: {ours}", USER, False, by_user, by_user),
            "trailer-other": ("A change\n\nClaude-Session: {ours}", OTHER, False, by_others, by_others),
        }
        at = self.start + timedelta(hours=1)
        repos, sessions, expected = [], {}, {}
        for name, (message, email, printed, *counts) in cases.items():
            repo = self.new_repo(name)
            repos.append(repo)
            ours, theirs = self.session(repo), self.session(repo)
            sha = self.commit(repo, message.format(ours=ours.session_id), at, email=email)
            if printed:
                self.print_commit(theirs, repo, sha, at)
            for who, session, count in zip(("ours", "theirs"), (ours, theirs), counts):
                self.save(session)
                sessions[name, who] = session
                expected[name, who] = ([commit_counts(name, **count)], NO_COMMITS if "other" in count else WOULD_REVIEW)
        self.configure(*repos)

        # When
        listing = self.dry_run()

        # Then
        self.assertEqual({key: (self.details(listing, session), listing.sessions[session.short_id].verdict)
                          for key, session in sessions.items()}, expected)


class AttributeUnitTests(unittest.TestCase):
    """A19: selection.attribute(commit, session_id, printed, email) -> str, in 7.4's order."""

    SHA = "0123456789" * 4

    def label(self, printed=(), claude=False, email=USER):
        selection = load("selection")
        commit = load("sessiongit").Commit(sha=self.SHA, email=email, authored=0, claude=claude)
        return selection.attribute(commit, "aaaaaaaa-1111-4222-8333-444455556666", selection.by_length(list(printed)),
                                   USER)

    def test_given_each_kind_of_evidence_when_attributed_then_the_first_step_that_applies_decides(self):
        cases = {
            "printed": ({"printed": [self.SHA[:7]]}, "model"),
            "printed, of another address": ({"printed": [self.SHA[:12]], "email": OTHER}, "model"),
            "another sha printed": ({"printed": ["fffffff"]}, "user"),
            "co-author": ({"claude": True, "email": OTHER}, "model"),
            "the user's address": ({}, "user"),
            "anybody else": ({"email": OTHER}, "other"),
        }
        for name, (evidence, expected) in cases.items():
            with self.subTest(evidence=name):
                # When / Then
                self.assertEqual(self.label(**evidence), expected)


class SelectionTimeTests(ReviewedSessionsTestCase):
    """A20: the whole selection has a time budget, and the sessions it doesn't reach are counted (R3-2)."""

    NAMES = ("alpha", "bravo", "charlie", "delta")

    def setUp(self):
        super().setUp()
        self.repos = {name: self.new_repo(name) for name in self.NAMES}
        self.publish(*self.repos.values())
        self.sessions = {}
        for name, repo in self.repos.items():
            self.commit(repo, "By hand", self.start + timedelta(hours=1))
            self.sessions[name] = self.saved_session(repo)
        self.configure(*self.repos.values())
        # Only the selector's own git waits, when it asks which repo a folder is in. The other reads of a checkout may
        # use no protocol either (R3-19). One command outlasts the budget.
        sleep = shlex.quote(shutil.which("sleep"))
        write_executable(self.sandbox.bin / "git", "#!/bin/sh\n"
                         f'case "$GIT_ALLOW_PROTOCOL $*" in "{"/" * 4096} "*--git-common-dir*) {sleep} 2;; esac\n'
                         f'exec {shlex.quote(REAL_GIT)} "$@"\n')

    def last_run(self):
        return json.loads((self.sandbox.state / "state.json").read_text(encoding="utf-8")).get("last_run")

    def test_given_a_budget_one_command_uses_up_when_listed_then_the_sessions_are_counted_and_not_listed(self):
        # When
        listing = self.dry_run_result(**SHORT_SELECTION).stdout

        # Then
        self.assertIn(FOUR_UNREAD, listing.splitlines())
        for session in self.sessions.values():
            self.assertNotIn(session.short_id, listing)
        self.assertNotIn(OLD_NOTE, listing)

    def test_given_a_budget_one_command_uses_up_when_reviewed_then_the_first_line_counts_the_sessions(self):
        # When
        result = self.review(sessions=self.sessions.values(), **SHORT_SELECTION)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(result.stdout.splitlines()[0], FOUR_UNREAD)
        self.assertEqual(self.reviewed(), [])
        self.assertEqual(self.last_run()["not_read"], 4)

    def test_given_a_budget_one_command_uses_up_when_the_timer_runs_then_improve_says_how_many_were_not_read(self):
        # Given
        turn_timer_on(self.sandbox)

        # When
        result = self.review("--auto", sessions=self.sessions.values(), **SHORT_SELECTION)

        # Then
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))
        self.assertEqual(self.reviewed(), [])
        self.assertEqual(self.last_run()["not_read"], 4)
        self.assertIn(f"4 sessions weren't read{UNREAD_REASON}", self.improve().stdout.splitlines())

    def test_given_a_repo_that_outlasts_the_budget_when_listed_then_every_session_is_listed_or_counted(self):
        """The time runs out on one session's git, after another's may have been read."""
        # Given a git that only delta's session waits for, and older sessions behind it.
        install_stub_git(self.sandbox.bin, self.sandbox.root,
                         {"words": ["log"], "folder": str(self.repos["delta"]), "sleep": 20})
        for name, session in self.sessions.items():
            set_mtime(session.path, self.end + timedelta(minutes=1) if name == "delta" else self.end)

        # When
        text = self.dry_run_result(IMPROVEMENT_LOOP_SELECT_TIMEOUT="3").stdout

        # Then
        listed = [name for name, session in self.sessions.items() if session.short_id in text]
        self.assertNotIn("delta", listed)
        left = len(self.sessions) - len(listed)
        self.assertIn(f"{left} session{'s' if left > 1 else ''} active in the last seven days "
                      f"{'weren' if left > 1 else 'wasn'}'t read{UNREAD_REASON}", text.splitlines())
        self.assertNotIn(OLD_NOTE, text)

    def test_given_a_budget_one_command_uses_up_when_a_session_is_named_then_it_is_judged_and_reviewed(self):
        """Its git gets the session's own time only, so its commits are read."""
        # Given
        named = self.sessions["alpha"]

        # When
        result = self.review(named.short_id, sessions=(named,), **SHORT_SELECTION)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.reviewed(), [named.session_id])
        self.assertEqual([commit["by"] for commit in self.sandbox.claude_runs()[0]["input"]["commits"]], ["user"])
        self.assertNotIn(OLD_NOTE, result.stdout)


class TranscriptLimitTests(ReviewedSessionsTestCase):
    """A20: a run reads the 1,000 most recently active transcripts (R3-2)."""

    def setUp(self):
        super().setUp()
        self.publish(self.api)
        at = self.start + timedelta(hours=1)
        sha = self.commit(self.api, "By hand", at)
        # The newest qualifies. So would the oldest two.
        self.newest = self.saved_session(self.api, end=self.end + timedelta(minutes=1))
        self.oldest = self.session(self.api)
        self.print_commit(self.oldest, self.api, sha, at)
        self.save(self.oldest, self.ago(days=2, minutes=1))
        self.next_oldest = self.saved_session(self.api, end=self.ago(days=2))
        self.fill(999)

    def fill(self, count):
        """Write this many one-line transcripts, last active between the newest session and the oldest two."""
        folder = self.claude_dir / "projects" / "-many"
        folder.mkdir(parents=True)
        at = self.end - timedelta(hours=1)
        for number in range(count):
            session = f"{number:08x}-1111-4222-8333-444455556666"
            line = {"type": "user", "timestamp": transcript_time(at), "cwd": "/nonexistent/many", "sessionId": session,
                    "message": {"role": "user", "content": "Hello."}}
            path = folder / f"{session}.jsonl"
            path.write_text(json.dumps(line) + "\n", encoding="utf-8")
            os.utime(path, (at.timestamp(), at.timestamp()))

    def test_given_1002_transcripts_when_listed_then_the_oldest_two_are_counted_near_the_end(self):
        # When
        text = self.dry_run_result().stdout

        # Then
        self.assertEqual([line for line in text.splitlines() if line][-2:], [TWO_UNREAD, NO_TIMER])
        self.assertIn(f"{self.newest.short_id}  api  {self.end + timedelta(minutes=1):%Y-%m-%d %H:%M}  {WOULD_REVIEW}\n"
                      f"    {commit_counts('api', user=1)}\n", text)
        for unread in (self.oldest, self.next_oldest):
            self.assertNotIn(unread.short_id, text)

    def test_given_1002_transcripts_when_reviewed_then_the_first_line_counts_two_and_the_newest_is_reviewed(self):
        # When
        result = self.review(sessions=(self.newest, self.oldest, self.next_oldest))

        # Then
        self.assertSucceeded(result)
        self.assertEqual(result.stdout.splitlines()[:2], [TWO_UNREAD, "Reviewing 1 session; Ctrl+C stops."])
        self.assertEqual(self.reviewed(), [self.newest.session_id])

    def test_given_1002_transcripts_when_the_oldest_is_named_then_it_is_reviewed_and_one_other_is_counted(self):
        # When
        result = self.review(self.oldest.session_id, sessions=(self.oldest,))

        # Then
        self.assertSucceeded(result)
        self.assertEqual(result.stdout.splitlines()[0], ONE_UNREAD)
        self.assertEqual(self.reviewed(), [self.oldest.session_id])

if __name__ == "__main__":
    unittest.main()
