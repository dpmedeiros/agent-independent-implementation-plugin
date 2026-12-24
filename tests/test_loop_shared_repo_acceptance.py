"""Acceptance tests for repos that several sessions share, and for the selection's limits (Release 3a).

They run `improve review --dry-run`, `improve review`, `improve review <session>` and the worker as subprocesses, with
`claude`, `gh` and GitHub stubbed. The requirements are section 14's Release 3 choices in
docs/design/improvement-loop-redesign.md; R3-n names one of them, and A-n a row of its acceptance table.
"""

from datetime import timedelta
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import REAL_GIT, read_json_lines, write_executable  # noqa: E402
from session_fixtures import set_mtime, transcript_time  # noqa: E402
from test_loop_acceptance import WORKER  # noqa: E402
from test_loop_sessions_acceptance import (  # noqa: E402
    CLAUDE_TRAILER, FOLLOW_UP, NO_COMMITS, NOTHING_NEW, OTHER, USER, WOULD_REVIEW, SessionsTestCase, commit_counts,
)
from test_loop_units import load  # noqa: E402

FENCED_JSON = re.compile(r"```json\s*\n(.*?)\n\s*```", re.DOTALL)
UNREAD_REASON = ": a run reads the 1,000 most recently active within 10 minutes."
ONE_UNREAD = f"1 session active in the last seven days wasn't read{UNREAD_REASON}"
TWO_UNREAD = f"2 sessions active in the last seven days weren't read{UNREAD_REASON}"
NO_TRANSCRIPT_ID = "11111111-2222-4333-8444-555555555555"
WEB_SESSION = "https://claude.ai/code/session_01AbCdEfGhIjKlMnOpQrStUv"


def shared_counts(repo, others, **counts):
    """A repo's line when `others` of its commits are other sessions' (R3-5)."""
    suffix = "1 by another session" if others == 1 else f"{others} by other sessions"
    return f"{commit_counts(repo, **counts)}, {suffix}"


def prompt_input(run):
    """The JSON block that ends the prompt of a recorded claude run."""
    prompt = run["argv"][run["argv"].index("-p") + 1]
    return json.loads(FENCED_JSON.findall(prompt)[-1])


class ReviewedSessionsTestCase(SessionsTestCase):
    """Adds the three ways to start a review of these sessions: `review`, `review <session>` and the queue."""

    def publish(self, *repos):
        """Give each repo a GitHub origin that a local bare repository serves, and push its main there."""
        for repo in repos:
            fixtures.create_origin(self.sandbox, repo.name)
            fixtures.serve_github_from(self.sandbox, repo)
            self.git(repo, "remote", "add", "origin", fixtures.ssh_url(repo.name))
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

    def queue(self, transcript):
        queue = self.sandbox.state / "queue"
        queue.mkdir(exist_ok=True)
        item = {"session_id": transcript.session_id, "transcript_path": str(transcript.path), "cwd": str(self.api),
                "reason": "exit", "queued_at": self.now.isoformat()}
        (queue / f"{transcript.session_id}.json").write_text(json.dumps(item), encoding="utf-8")

    def drain(self, transcript, **env):
        """Queue the session as its end would, and run the worker."""
        self.queue(transcript)
        result = self.run_command(WORKER, env=self.sandbox.env(**self.review_environment(transcript, **env)))
        self.assertSucceeded(result)
        return result

    def queue_files(self):
        queue = self.sandbox.state / "queue"
        return sorted(str(path.relative_to(queue)) for path in queue.rglob("*.json"))

    def reviewed(self):
        """The sessions the stub claude was started for, in order."""
        return [run["session"] for run in self.sandbox.claude_runs()]

    def notes_written(self, transcript):
        return [note for note in read_json_lines(self.sandbox.state / "notes.jsonl")
                if note["session"] == transcript.session_id]

    def worker_log(self):
        path = self.sandbox.state / "logs" / "worker.log"
        return path.read_text(encoding="utf-8") if path.is_file() else ""


class AttributionTests(SessionsTestCase):
    """A13 as the dry run shows it: R3-3's steps, for each of two sessions that used the same repo."""

    def setUp(self):
        super().setUp()
        self.at = self.start + timedelta(hours=1)
        self.cases = {}

    def add_case(self, name, message, expected, printed=(), email=USER):
        """Commit in a repo of its own that sessions `ours` and `theirs` both used. `printed` names the ones whose
        transcripts show the commit's output, and `expected` gives the commit's label for each one."""
        repo = self.new_repo(name)
        sessions = {"ours": self.session(repo), "theirs": self.session(repo)}
        ids = {who: session.session_id for who, session in sessions.items()}
        sha = self.commit(repo, message.format(**ids), self.at, email=email)
        for who, session in sessions.items():
            if who in printed:
                self.print_commit(session, repo, sha, self.at)
            self.save(session)
        self.cases[name] = (repo, sessions, dict(zip(("ours", "theirs"), expected)))

    def assertCases(self):
        self.configure(*(repo for repo, _, _ in self.cases.values()))
        lines, verdicts, expected_lines, expected_verdicts = {}, {}, {}, {}
        listing = self.dry_run()
        for name, (_, sessions, labels) in self.cases.items():
            for who, session in sessions.items():
                by = labels[who]
                expected_lines[name, who] = [shared_counts(name, 1) if by == "another-session"
                                             else commit_counts(name, **{by: 1})]
                expected_verdicts[name, who] = WOULD_REVIEW if by in ("model", "user") else NO_COMMITS
                lines[name, who] = self.details(listing, session)
                verdicts[name, who] = listing.sessions[session.short_id].verdict
        self.assertEqual(lines, expected_lines)
        self.assertEqual(verdicts, expected_verdicts)
        return listing

    def test_given_printed_shas_when_listed_then_a_commit_is_the_models_only_where_its_output_is(self):
        # Given
        self.add_case("theirs-alone", "A change", ("another-session", "model"), printed=("theirs",))
        self.add_case("printed-twice", "A change", ("model", "model"), printed=("ours", "theirs"))
        self.add_case("with-co-author", f"A change\n\n{CLAUDE_TRAILER}", ("another-session", "model"),
                      printed=("theirs",))
        self.add_case("by-pat", "A change", ("another-session", "model"), printed=("theirs",), email=OTHER)

        # When / Then the same, whether each transcript is read or taken from scan.json.
        listing = self.assertCases()
        self.assertEqual(self.dry_run().text, listing.text)

    def test_given_session_trailers_when_listed_then_the_named_session_has_the_commit(self):
        # Given
        self.add_case("names-theirs", "A change\n\nClaude-Session: {theirs}", ("another-session", "model"))
        self.add_case("names-ours", "A change\n\nClaude-Session: {ours}", ("model", "another-session"))
        self.add_case("names-both", "A change\n\nClaude-Session: {ours}\nClaude-Session: {theirs}",
                      ("model", "model"))

        # When / Then
        self.assertCases()

    def test_given_a_session_trailer_in_capitals_when_listed_then_it_names_the_session_all_the_same(self):
        # Given
        repo = self.new_repo("capitals")
        ours, theirs = self.session(repo), self.session(repo)
        self.commit(repo, f"A change\n\nClaude-Session: {theirs.session_id.upper()}", self.at)
        self.save(ours)
        self.save(theirs)
        self.configure(repo)

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdicts(listing, {"ours": (ours, NO_COMMITS), "theirs": (theirs, WOULD_REVIEW)})

    def test_given_a_trailer_and_printed_output_when_they_disagree_then_the_trailer_decides(self):
        """R3-4."""
        # Given
        self.add_case("printed-by-ours", "A change\n\nClaude-Session: {theirs}", ("another-session", "model"),
                      printed=("ours",))
        self.add_case("printed-by-both", "A change\n\nClaude-Session: {theirs}", ("another-session", "model"),
                      printed=("ours", "theirs"))

        # When / Then
        self.assertCases()

    def test_given_trailers_that_name_no_transcript_when_listed_then_the_later_steps_decide(self):
        # Given
        for name, value in (("web", WEB_SESSION), ("unknown", NO_TRANSCRIPT_ID)):
            trailer = f"A change\n\nClaude-Session: {value}"
            self.add_case(f"{name}-printed", trailer, ("another-session", "model"), printed=("theirs",))
            self.add_case(f"{name}-co-author", f"{trailer}\n{CLAUDE_TRAILER}", ("model", "model"))
            self.add_case(f"{name}-user", trailer, ("user", "user"))
            self.add_case(f"{name}-other", trailer, ("other", "other"), email=OTHER)

        # When / Then
        self.assertCases()

    def test_given_no_other_sessions_evidence_when_listed_then_the_lines_are_release_2s(self):
        """R3-5: no suffix at 0, and a user's commit qualifies every session that used the repo."""
        # Given
        self.add_case("user", "By hand", ("user", "user"))
        self.add_case("co-author", f"A change\n\n{CLAUDE_TRAILER}", ("model", "model"))
        self.add_case("other", "A change", ("other", "other"), email=OTHER)

        # When / Then
        self.assertNotIn("another session", self.assertCases().text)

    def test_given_several_commits_of_other_sessions_when_listed_then_the_suffix_counts_them(self):
        # Given
        ours, theirs = self.session(self.api), self.session(self.api)
        for subject in ("One", "Two", "Three"):
            self.print_commit(theirs, self.api, self.commit(self.api, subject, self.at), self.at)
        self.commit(self.api, "By hand", self.at)
        self.save(ours)
        self.save(theirs)

        # When
        listing = self.dry_run()

        # Then
        self.assertEqual(self.details(listing, ours),
                         ["api: 0 by the model, 1 by you, 0 by others, 3 by other sessions"])
        self.assertEqual(self.details(listing, theirs), [commit_counts("api", model=3, user=1)])

    def test_given_transcripts_that_are_not_read_when_listed_then_what_they_printed_decides_nothing(self):
        """R3-3: idle for more than seven days, unreadable, and a subagent's."""
        # Given each prints a commit the user made in a repo of its own.
        repos = {name: self.new_repo(name) for name in ("idle", "unreadable", "subagent")}
        ours = {name: self.saved_session(repo) for name, repo in repos.items()}
        printers = {}
        for name, repo in repos.items():
            printers[name] = self.session(repo)
            self.print_commit(printers[name], repo, self.commit(repo, "By hand", self.at), self.at)
        self.save(printers["idle"], self.ago(days=8))
        # Without a line that has both a time and a folder, a transcript can't be read.
        unusable = [{key: value for key, value in json.loads(line).items() if key != "cwd"}
                    for line in printers["unreadable"].lines]
        printers["unreadable"].lines = [json.dumps(line).encode() for line in unusable]
        printers["unreadable"].write(self.end)
        path = ours["subagent"].subagent("a1", self.end)
        path.write_bytes(b"".join(line + b"\n" for line in printers["subagent"].lines))
        set_mtime(path, self.end)
        self.configure(*repos.values())

        # When
        listing = self.dry_run()

        # Then
        self.assertEqual({name: self.details(listing, session) for name, session in ours.items()},
                         {name: [commit_counts(name, user=1)] for name in repos})

    def test_given_one_of_the_loops_own_runs_when_it_printed_a_commit_then_that_is_evidence_too(self):
        """R3-3: the loop's own runs are read, though never listed."""
        # Given
        run_folder = self.sandbox.state / "runs" / "earlier"
        own_run = self.session(run_folder)
        self.print_commit(own_run, run_folder, self.commit(self.api, "A change", self.at), self.at)
        self.save(own_run)
        ours = self.saved_session(self.api)

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdicts(listing, {"ours": (ours, NO_COMMITS)})
        self.assertEqual(self.details(listing, ours), [shared_counts("api", 1)])


class AttributeUnitTests(unittest.TestCase):
    """A13: selection.attribute(commit, session_id, printed, email, elsewhere, others) -> str, in R3-3's order."""

    SHA = "0123456789" * 4
    OURS, THEIRS = "AAAAAAAA-1111-4222-8333-444455556666", "bbbbbbbb-1111-4222-8333-444455556666"

    def label(self, trailers=(), ours=(), theirs=(), claude=False, email=USER, others=(THEIRS,)):
        selection, sessiongit = load("selection"), load("sessiongit")
        commit = sessiongit.Commit(sha=self.SHA, email=email, authored=0, claude=claude,
                                   sessions=tuple(value.lower() for value in trailers), subject="A change")
        return selection.attribute(commit, self.OURS, selection.by_length(list(ours)), USER,
                                   selection.by_length(list(theirs)), set(others))

    def test_given_each_kind_of_evidence_when_attributed_then_the_first_step_that_applies_decides(self):
        short, long = self.SHA[:7], self.SHA[:12]
        cases = {
            "trailer names ours": ({"trailers": [self.OURS]}, "model"),
            "trailer names theirs": ({"trailers": [self.THEIRS]}, "another-session"),
            "trailers name both": ({"trailers": [self.THEIRS, self.OURS]}, "model"),
            "trailer over printed output": ({"trailers": [self.THEIRS], "ours": [short]}, "another-session"),
            "our trailer over their output": ({"trailers": [self.OURS], "theirs": [short]}, "model"),
            "trailer over the co-author": ({"trailers": [self.THEIRS], "claude": True}, "another-session"),
            "printed by ours": ({"ours": [short]}, "model"),
            "printed by theirs": ({"theirs": [long]}, "another-session"),
            "printed by both": ({"ours": [short], "theirs": [long]}, "model"),
            "their output over the co-author": ({"theirs": [short], "claude": True}, "another-session"),
            "another sha printed": ({"theirs": ["fffffff"]}, "user"),
            "trailer for no transcript": ({"trailers": [NO_TRANSCRIPT_ID]}, "user"),
            "trailer for the web, printed by theirs": ({"trailers": [WEB_SESSION], "theirs": [short]},
                                                       "another-session"),
            "trailer for a transcript not read": ({"trailers": [self.THEIRS], "others": ()}, "user"),
            "co-author": ({"claude": True, "email": OTHER}, "model"),
            "the user's address": ({}, "user"),
            "anybody else": ({"email": OTHER}, "other"),
        }
        for name, (evidence, expected) in cases.items():
            with self.subTest(evidence=name):
                # When / Then
                self.assertEqual(self.label(**evidence), expected)


class AnotherSessionsWorkTests(ReviewedSessionsTestCase):
    """A14: another session's commits neither qualify a session nor count as its model's."""

    def setUp(self):
        super().setUp()
        self.at = self.start + timedelta(hours=1)
        self.publish(self.api)
        self.ours, self.theirs = self.session(self.api), self.session(self.api)

    def commit_by_theirs(self, message="A change", at=None, files=None):
        sha = self.commit(self.api, message, at or self.at, files=files)
        self.print_commit(self.theirs, self.api, sha, at or self.at)
        return self.git(self.api, "rev-parse", "HEAD")

    def labels(self, transcript):
        """Each commit of the session's latest note, as (repo, sha, by)."""
        self.assertTrue(self.notes_written(transcript), "no note was written")
        return {(commit["repo"], commit["sha"], commit["by"])
                for commit in self.notes_written(transcript)[-1].get("commits", ())}

    def test_given_only_another_sessions_commits_when_reviewed_then_only_a_user_commit_qualifies_the_session(self):
        # Given
        shas = [self.commit_by_theirs(message) for message in ("One", "Two")]
        self.save(self.ours)
        self.save(self.theirs)
        listing = self.dry_run()
        self.assertVerdicts(listing, {"ours": (self.ours, NO_COMMITS), "theirs": (self.theirs, WOULD_REVIEW)})
        self.assertEqual(self.details(listing, self.ours), [shared_counts("api", 2)])

        # When / Then only the session whose commits they are is reviewed.
        result = self.review(sessions=(self.ours, self.theirs))
        self.assertSucceeded(result)
        self.assertEqual(self.reviewed(), [self.theirs.session_id])
        self.assertEqual(self.labels(self.theirs), {("api", sha, "model") for sha in shas})

        # When / Then a user commit in the same repo makes the other one qualify.
        self.commit(self.api, "By hand", self.at + timedelta(minutes=5))
        by_hand = self.git(self.api, "rev-parse", "HEAD")
        self.assertEqual(self.dry_run().sessions[self.ours.short_id].verdict, WOULD_REVIEW)
        self.assertSucceeded(self.review(sessions=(self.ours, self.theirs)))
        self.assertEqual(self.reviewed(), [self.theirs.session_id, self.ours.session_id])
        expected = {("api", by_hand, "user"), *(("api", sha, "another-session") for sha in shas)}
        self.assertEqual(self.labels(self.ours), expected)
        given = prompt_input(self.sandbox.claude_runs()[-1])["commits"]
        self.assertEqual({(commit["repo"], commit["sha"], commit["by"]) for commit in given}, expected)

    def test_given_only_another_sessions_commits_when_the_session_is_named_or_queued_then_the_note_says_so(self):
        """`review <session>` and the queue skip the rules a commit satisfies; the label stays (R3-2)."""
        for path in ("review <session>", "queue"):
            with self.subTest(path=path):
                # Given
                self.ours, self.theirs = self.session(self.api), self.session(self.api)
                sha = self.commit_by_theirs(path)
                self.save(self.ours)
                self.save(self.theirs)

                # When
                if path == "queue":
                    self.drain(self.ours)
                else:
                    self.assertSucceeded(self.review(self.ours.short_id, sessions=(self.ours,)))

                # Then
                self.assertEqual(self.reviewed()[-1:], [self.ours.session_id])
                self.assertIn(("api", sha, "another-session"), self.labels(self.ours))

    def test_given_rework_of_another_sessions_commit_when_looked_for_then_only_that_session_is_followed_up(self):
        # Given the model's commit, which a trailer alone would give to both sessions, and a later change of its file.
        start = self.ago(days=3)
        self.ours, self.theirs = (self.session(self.api, start=start) for _ in range(2))
        self.commit_by_theirs(f"The model's change\n\n{CLAUDE_TRAILER}", start + timedelta(minutes=20),
                              {"shared.py": "one = 1\n"})
        for session in (self.ours, self.theirs):
            self.save(session, start + timedelta(hours=1))
        self.commit(self.api, "Rework it", self.ago(days=1), email=OTHER, files={"shared.py": "two = 2\n"})
        self.write_notes(*(self.note(session, start + timedelta(hours=2)) for session in (self.ours, self.theirs)))
        nothing_new = f"nothing new to review in {self.ours.short_id}"

        # When / Then
        self.assertVerdicts(self.dry_run(), {"ours": (self.ours, NOTHING_NEW), "theirs": (self.theirs, FOLLOW_UP)})

        named = self.review(self.ours.session_id, sessions=(self.ours,))
        self.assertSucceeded(named)
        self.assertIn(nothing_new, named.stdout.splitlines())
        self.drain(self.ours)
        self.assertEqual(self.queue_files(), [])
        self.assertIn(f"{self.ours.short_id}: nothing new to review", self.worker_log())
        self.assertEqual(self.reviewed(), [])

        every = self.review(sessions=(self.ours, self.theirs))
        self.assertSucceeded(every)
        self.assertEqual(self.reviewed(), [self.theirs.session_id])
        self.assertRegex(every.stdout, rf"(?m)^{self.theirs.short_id}  api  .*  reviewing \(follow-up\)$")


class SelectionTimeTests(ReviewedSessionsTestCase):
    """A23: the whole selection has a time budget (R3-21)."""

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
        # use no protocol either (R3-44). One command outlasts the budget.
        sleep = shlex.quote(shutil.which("sleep"))
        write_executable(self.sandbox.bin / "git", "#!/bin/sh\n"
                         f'case "$GIT_ALLOW_PROTOCOL $*" in "none "*--git-common-dir*) {sleep} 1.5;; esac\n'
                         f'exec {shlex.quote(REAL_GIT)} "$@"\n')

    @staticmethod
    def note_for(name):
        return f"note: the selection ran out of time before {name} was read; its commits weren't read"

    def test_given_a_budget_one_command_uses_up_when_listed_then_each_repo_not_read_has_its_note(self):
        # When
        listing = self.dry_run(IMPROVEMENT_LOOP_SELECT_TIMEOUT="1")

        # Then only the repo asked when the time ran out can say something else.
        noted = [name for name, session in self.sessions.items()
                 if self.note_for(name) in self.details(listing, session)]
        self.assertGreaterEqual(len(noted), len(self.NAMES) - 1, listing.text)

    def test_given_a_budget_one_command_uses_up_when_a_session_is_reviewed_then_its_note_is_printed(self):
        # Given a session that used all four repos, so at least three of them are left.
        everywhere = self.saved_session(*self.repos.values())

        # When
        result = self.review(everywhere.short_id, sessions=(everywhere,), IMPROVEMENT_LOOP_SELECT_TIMEOUT="1")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.reviewed(), [everywhere.session_id])
        printed = result.stdout.splitlines()
        noted = [name for name in self.NAMES if f"{everywhere.short_id}  {self.note_for(name)}" in printed]
        self.assertGreaterEqual(len(noted), len(self.NAMES) - 1, result.stdout)


class TranscriptLimitTests(ReviewedSessionsTestCase):
    """A23: a run reads the 1,000 most recently active transcripts (R3-21)."""

    def setUp(self):
        super().setUp()
        self.publish(self.api)
        at = self.start + timedelta(hours=1)
        sha = self.commit(self.api, "By hand", at)
        # The newest qualifies. So would the oldest two, whose output would also take the commit from the newest.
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

    def test_given_1002_transcripts_when_listed_then_the_oldest_two_are_counted_in_the_last_block(self):
        # When
        text = self.dry_run_result().stdout

        # Then
        blocks = text.rstrip("\n").split("\n\n")
        self.assertEqual(blocks[-1], TWO_UNREAD)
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

    def test_given_1002_transcripts_when_the_oldest_is_queued_then_it_is_reviewed(self):
        # When
        self.drain(self.oldest)

        # Then
        self.assertEqual(self.reviewed(), [self.oldest.session_id])
        self.assertEqual(len(self.notes_written(self.oldest)[-1].get("commits", ())), 1)
        self.assertEqual(self.queue_files(), [])


if __name__ == "__main__":
    unittest.main()
