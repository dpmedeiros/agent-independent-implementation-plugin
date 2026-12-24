"""Black-box acceptance tests for session selection (Release 2 of the improvement-loop redesign).

They run `improve review --dry-run` and the SessionStart hook as subprocesses against synthetic transcripts and real
git repos. The requirements are sections 5.1, 5.2, 7 and 14 of docs/design/improvement-loop-redesign.md; R2-n names a
choice listed in section 14.
"""

from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import NamedTuple
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import REAL_GIT, read_json_lines  # noqa: E402
from session_fixtures import Transcript, set_mtime, transcript_time, typed_command  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    HOOK_START, IMPROVE, LoopCommandTestCase, directory_entries, plain_message, status_document,
    status_items, write_status,
)

SPAWN_LOG_HOOK = Path(__file__).resolve().parent / "loop_acceptance_support" / "spawn_log"
USER = "tester@example.com"  # What Sandbox.write_git_identity configures.
OTHER = "pat@example.com"
HEADER = ("Dry run: nothing is reviewed. Run improve review to review these now; a session is also reviewed when it "
          "ends.")
NOTHING_LISTED = "No sessions were active in the last seven days."
WOULD_REVIEW = "would review"
FOLLOW_UP = "would review: follow-up"
ACTIVE = " (active in the last two hours)"
BEFORE_INSTALL = "skipped: last active before the loop was installed"
TWICE_FAILED = "skipped: its last two reviews failed"
NOTHING_NEW = "skipped: nothing new since its review"
NO_REPO = "skipped: no git repo found in its folders"
NO_COMMITS = "skipped: no commits by you or the model since it started"
NOT_CONFIGURED = "skipped: no configured repo involved"
NEWER_SCHEMA = "the loop was updated by a newer plugin version; run improve from a session started after the update"
NO_INSTALL_TIME = "the loop hasn't recorded when it was installed; run improve once, then try again"
CLAUDE_TRAILER = "Co-Authored-By: Claude <noreply@anthropic.com>"
SKILL = "implementation-post-mortem"
ANALYST = "post-mortem-analyst"
PREFIX = "independent-implementation:"
ROW = re.compile(r"(\S{8})  (.+?)  (\d{4}-\d\d-\d\d \d\d:\d\d)  (\S.*)")


class Row(NamedTuple):
    """One listed session: its project, its time as printed, its verdict and the lines indented under it."""

    project: str
    time: str
    verdict: str
    details: list


class Listing:
    """What a dry run printed. A line that doesn't fit R2-15's form raises AssertionError."""

    def __init__(self, text):
        self.text = text
        self.sessions = {}
        self.unreadable = []
        self.closing = []
        lines = text.splitlines()
        if lines[:2] != [HEADER, ""]:
            raise AssertionError(f"the listing doesn't start with its header:\n{text}")
        section = self.read_session_line
        for line in lines[2:]:
            if line == "Can't read:":
                section = self.read_unreadable_line
            elif not line:
                section = self.closing.append if self.unreadable else section
            elif line.endswith(" listed.") or line == NOTHING_LISTED:
                self.closing.append(line)
            else:
                section(line)

    def read_session_line(self, line):
        match = ROW.fullmatch(line)
        if match:
            short_id, project, time, verdict = match.groups()
            self.sessions[short_id] = Row(project, time, verdict, [])
        elif re.match(r" {4}\S", line) and self.sessions:
            list(self.sessions.values())[-1].details.append(line.strip())
        else:
            raise AssertionError(f"unexpected line {line!r} in:\n{self.text}")

    def read_unreadable_line(self, line):
        name, separator, reason = line.partition("  ")
        if not separator:
            raise AssertionError(f"unexpected line {line!r} in:\n{self.text}")
        self.unreadable.append((name, reason))


def commit_counts(repo, model=0, user=0, other=0):
    return f"{repo}: {model} by the model, {user} by you, {other} by others"


class SessionsTestCase(LoopCommandTestCase):
    """Repos, transcripts and review notes at fixed distances from now, with one configured repo, `api`."""

    maxDiff = None

    def setUp(self):
        super().setUp()
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.claude_dir = self.sandbox.home / ".claude"
        self.start, self.end = self.ago(hours=5), self.ago(hours=3)
        self.api = self.new_repo("api")
        self.configure(self.api)

    def ago(self, **distance):
        return self.now - timedelta(**distance)

    # Repos

    def git(self, repo, *arguments, **env):
        return fixtures.git(self.sandbox, repo, *arguments, extra_env=env)

    def new_repo(self, name, files=None, commits=True):
        """A repo whose only commit is older than any session here."""
        repo = self.sandbox.root / "src" / name
        repo.mkdir(parents=True)
        self.git(repo, "init", "-q", "-b", "main")
        if commits:
            self.commit(repo, "Start", self.ago(days=60), files={"README.md": f"{name}\n", **(files or {})})
        return repo

    @staticmethod
    def commit_environment(at, email, committed_at):
        return {"GIT_AUTHOR_NAME": "Somebody", "GIT_AUTHOR_EMAIL": email, "GIT_AUTHOR_DATE": at.isoformat(),
                "GIT_COMMITTER_DATE": (committed_at or at).isoformat()}

    def commit(self, repo, message, at, email=USER, files=None, committed_at=None):
        """Commit on the checked-out branch and return the short sha. The committer is always the user."""
        fixtures.write_files(repo, files or {})
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "--allow-empty", "-m", message,
                 **self.commit_environment(at, email, committed_at))
        return self.git(repo, "rev-parse", "--short", "HEAD")

    def commit_at_ref(self, repo, ref, message, at):
        """Make a commit by the user that only this ref reaches."""
        sha = self.git(repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", message,
                       **self.commit_environment(at, USER, None))
        self.git(repo, "update-ref", ref, sha)

    def configure(self, *repos, installed=None, keys=None):
        tables = "".join(f"\n[repo.{json.dumps(str(repo))}]\nkey = {json.dumps((keys or {}).get(repo, repo.name))}\n"
                         'ship = "prepare"\n' for repo in repos)
        self.sandbox.state.mkdir(parents=True, exist_ok=True)
        self.sandbox.state.chmod(0o700)
        self.config = self.sandbox.state / "config.toml"
        self.config.write_text(
            f"installed_at = {json.dumps((installed or self.ago(days=30)).isoformat())}\n"
            f"repos = {json.dumps([str(repo) for repo in repos])}\n"
            f"marketplace = {json.dumps(str(self.sandbox.root / 'marketplace'))}\n{tables}", encoding="utf-8")

    # Sessions

    def session(self, *folders, start=None, **options):
        """An unwritten transcript that starts with one user line in each folder."""
        transcript = Transcript(options.pop("claude_dir", self.claude_dir), **options)
        for folder in folders:
            transcript.user("Please continue.", start or self.start, folder)
        transcript.folder_used = folders[0]
        return transcript

    def save(self, transcript, end=None):
        """End the session with an assistant line, and write it with that time as its last activity."""
        end = end or self.end
        transcript.assistant("Done.", end, transcript.folder_used)
        transcript.write(end)
        return transcript

    def saved_session(self, *folders, start=None, end=None, **options):
        return self.save(self.session(*folders, start=start, **options), end)

    def print_commit(self, transcript, repo, sha, at, output="[main {sha}] A change\n 1 file changed"):
        transcript.tool_use("Bash", {"command": "git commit -m 'A change'"}, at, repo)
        transcript.tool_result(output.format(sha=sha), at, repo)

    def write_notes(self, *notes):
        lines = [note if isinstance(note, str) else json.dumps(note) for note in notes]
        (self.sandbox.state / "notes.jsonl").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")

    @staticmethod
    def note(transcript, run_started, verdict="clean", run="review", **fields):
        return {"session": transcript.session_id, "run": run, "verdict": verdict, "findings": [],
                "run_started": run_started.isoformat(), "at": (run_started + timedelta(minutes=5)).isoformat(),
                **fields}

    # Running and checking

    def improve(self, *arguments, **env):
        return self.run_command(IMPROVE, arguments, env=self.sandbox.env(**{"TZ": "UTC", **env}))

    def dry_run_result(self, **env):
        result = self.improve("review", "--dry-run", **env)
        self.assertSucceeded(result)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def dry_run(self, **env):
        return Listing(self.dry_run_result(**env).stdout)

    def assertVerdicts(self, listing, expected):
        """The listing holds exactly these sessions, given as {label: (transcript, verdict)}, with these verdicts."""
        labels = {transcript.short_id: label for label, (transcript, _) in expected.items()}
        listed = {labels.get(short_id, short_id): row.verdict for short_id, row in listing.sessions.items()}
        self.assertEqual(listed, {label: verdict for label, (_, verdict) in expected.items()}, listing.text)

    def details(self, listing, transcript):
        self.assertIn(transcript.short_id, listing.sessions, listing.text)
        return listing.sessions[transcript.short_id].details


class QualificationTests(SessionsTestCase):
    def test_given_sessions_around_each_rule_when_listed_then_only_the_one_with_the_users_work_qualifies(self):
        # Given a session idle for two hours, whose user committed 40 minutes after its last line on another branch.
        start, end = self.ago(hours=3), self.ago(hours=2, minutes=10)
        self.git(self.api, "switch", "-q", "-c", "feature/later")
        self.commit(self.api, "By hand", end + timedelta(minutes=40))
        self.git(self.api, "switch", "-q", "main")
        qualifies = self.session(self.api, start=start)
        # gitBranch must not matter, even when it names a branch the loop would own.
        qualifies.lines = [line.replace(b'"gitBranch": "main"', b'"gitBranch": "auto-improve/x"')
                           for line in qualifies.lines]
        self.save(qualifies, end)
        theirs = self.new_repo("theirs")
        self.commit(theirs, "By somebody else", end + timedelta(minutes=40), email=OTHER)
        self.configure(self.api, theirs)
        only_others = self.saved_session(theirs, start=start, end=end)
        for number in range(2):
            self.saved_session(self.sandbox.state / "runs" / f"run-{number}", self.api, start=start, end=end)
        for _ in range(3):
            self.saved_session(self.api, start=self.ago(days=8, hours=1), end=self.ago(days=8))

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdicts(listing, {"user commit": (qualifies, WOULD_REVIEW),
                                      "only others": (only_others, NO_COMMITS)})
        self.assertEqual(self.details(listing, qualifies), [commit_counts("api", user=1)])
        self.assertEqual(self.details(listing, only_others), [commit_counts("theirs", other=1)])
        self.assertEqual(listing.closing, ["3 sessions idle for more than seven days aren't listed.",
                                           "2 of the loop's own runs aren't listed."])

    def test_given_folders_in_and_beside_the_state_directory_when_listed_then_only_the_first_folder_decides(self):
        """R2-6."""
        # Given
        self.commit(self.api, "By hand", self.end)
        state = self.sandbox.state
        beside = state.with_name("improvement-loop-notes")
        looked_later = self.saved_session(self.api, state / "runs" / "r1")
        named_alike = self.saved_session(beside)
        for folder in (state / "runs" / "gone", state / "discussions" / "7-1"):
            self.saved_session(folder, self.api)

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdicts(listing, {"looked in there later": (looked_later, WOULD_REVIEW),
                                      "a folder with a longer name": (named_alike, NO_REPO)})
        self.assertIn("2 of the loop's own runs aren't listed.", listing.closing)

    def test_given_a_subagent_that_wrote_last_when_listed_then_its_time_is_the_last_activity(self):
        # Given
        old = {"start": self.ago(days=8, hours=1), "end": self.ago(days=8)}
        self.commit(self.api, "By hand", self.end)
        worked_on, recent = self.saved_session(self.api, **old), self.saved_session(self.api)
        worked_on.subagent("a1", self.ago(days=7, hours=20))
        worked_on.subagent("b2", self.ago(days=2))
        recent.subagent("c3", self.ago(days=2))
        for _ in range(2):
            self.saved_session(self.api, **old).subagent("d4", self.ago(days=7, hours=20))

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdicts(listing, {"subagent wrote last": (worked_on, WOULD_REVIEW),
                                      "session wrote last": (recent, WOULD_REVIEW)})
        times = [listing.sessions[session.short_id].time for session in (worked_on, recent)]
        self.assertEqual(times, [f"{moment:%Y-%m-%d %H:%M}" for moment in (self.ago(days=2), self.end)])
        self.assertIn("2 sessions idle for more than seven days aren't listed.", listing.closing)

    def test_given_sessions_used_within_two_hours_when_listed_then_those_that_qualify_say_so(self):
        """R2-5."""
        # Given
        recently = self.ago(hours=1, minutes=50)
        self.commit(self.api, "By hand", self.ago(minutes=30))
        quiet = self.new_repo("quiet")
        active = self.saved_session(self.api, end=recently)
        idle = self.saved_session(self.api, end=self.ago(hours=2, minutes=10))
        skipped = self.saved_session(quiet, end=recently)

        # When / Then
        self.assertVerdicts(self.dry_run(), {"active": (active, WOULD_REVIEW + ACTIVE), "idle": (idle, WOULD_REVIEW),
                                             "active but skipped": (skipped, NO_COMMITS)})

    def test_given_sessions_that_several_reasons_skip_when_listed_then_the_first_reason_is_shown(self):
        # Given each session also meets the condition of a later reason in the table.
        self.configure(self.api, installed=self.ago(days=3))
        self.commit(self.api, "By hand", self.ago(minutes=30))
        docs, idle_docs = self.new_repo("docs"), self.new_repo("idle-docs")
        self.commit(docs, "By hand", self.ago(minutes=30))
        gone = self.sandbox.root / "gone"
        early = self.saved_session(self.api, start=self.ago(days=4, hours=1), end=self.ago(days=4))
        failed, reviewed, lost = self.saved_session(self.api), self.saved_session(gone), self.saved_session(gone)
        no_commits, elsewhere = self.saved_session(idle_docs), self.saved_session(docs)
        qualifies = self.saved_session(self.api)
        after = self.end + timedelta(minutes=10)
        self.write_notes(
            self.note(early, self.ago(days=3, hours=12), "failed"),
            self.note(early, self.ago(days=3, hours=11), "failed"),
            self.note(failed, after), self.note(failed, after, "failed"), self.note(failed, after, "failed"),
            self.note(reviewed, after))

        # When / Then
        self.assertVerdicts(self.dry_run(), {
            "before the install, and failed twice": (early, BEFORE_INSTALL),
            "failed twice, with nothing new": (failed, TWICE_FAILED),
            "nothing new, and no repo": (reviewed, NOTHING_NEW),
            "no repo, so no commits": (lost, NO_REPO),
            "no commits, in a repo that isn't configured": (no_commits, NO_COMMITS),
            "commits in a repo that isn't configured": (elsewhere, NOT_CONFIGURED),
            "control": (qualifies, WOULD_REVIEW),
        })

    def test_given_a_repo_that_is_not_configured_when_a_plugin_or_skill_is_then_the_session_qualifies(self):
        """Rule 4 of 7.2, and R2-8's three files."""
        # Given
        docs = self.new_repo("docs")
        self.commit(docs, "By hand", self.end)
        session = self.saved_session(docs)
        cases = {
            "plain": ({}, NOT_CONFIGURED),
            "nested": ({"skills/x/SKILL.md": "x\n", "plugins/x/plugin.json": "{}\n"}, NOT_CONFIGURED),
            "manifest": ({"plugin.json": "{}\n"}, WOULD_REVIEW),
            "claude-manifest": ({".claude-plugin/plugin.json": "{}\n"}, WOULD_REVIEW),
            "skill": ({"SKILL.md": "x\n"}, WOULD_REVIEW),
        }
        for name, (files, verdict) in cases.items():
            with self.subTest(configured=name):
                self.configure(self.api, self.new_repo(name, files))

                # When
                listing = self.dry_run()

                # Then
                self.assertVerdicts(listing, {name: (session, verdict)})
                self.assertEqual(self.details(listing, session), [commit_counts("docs (not configured)", user=1)])

    def test_given_a_configured_repo_without_commits_when_listed_then_it_counts_only_after_a_review(self):
        """R2-8."""
        # Given both sessions used a configured repo, but only another repo has commits.
        docs = self.new_repo("docs")
        self.commit(docs, "By hand", self.end)
        never, reviewed = self.saved_session(self.api, docs), self.saved_session(self.api, docs)
        self.write_notes(self.note(reviewed, self.end - timedelta(minutes=30)))

        # When / Then
        self.assertVerdicts(self.dry_run(), {"never reviewed": (never, NOT_CONFIGURED),
                                             "reviewed, with new work": (reviewed, WOULD_REVIEW)})


class RepoTests(SessionsTestCase):
    def test_given_linked_worktrees_and_subfolders_of_one_repo_when_listed_then_it_is_one_repo(self):
        """R2-9."""
        # Given a configured repo whose key isn't its folder's name, and one that isn't configured.
        docs = self.new_repo("docs")
        self.configure(self.api, keys={self.api: "service"})
        for repo in (self.api, docs):
            self.git(repo, "worktree", "add", "-q", "-b", "side", str(repo.with_name(f"{repo.name}-side")))
            (repo / "deep" / "er").mkdir(parents=True)
            self.commit(repo, "By hand", self.end)
        folders = [folder for repo in (self.api, docs)
                   for folder in (repo, repo / "deep" / "er", repo.with_name(f"{repo.name}-side"))]
        everywhere = self.saved_session(*folders)
        only_linked = self.saved_session(self.api.with_name("api-side"))

        # When
        listing = self.dry_run()

        # Then
        expected = [commit_counts("service", user=1), commit_counts("docs (not configured)", user=1)]
        self.assertCountEqual(self.details(listing, everywhere), expected)
        self.assertEqual(self.details(listing, only_linked), expected[:1])

    def test_given_folders_that_are_gone_or_in_no_repo_when_listed_then_they_give_no_repo(self):
        """R2-10."""
        # Given
        self.commit(self.api, "By hand", self.end)
        plain, gone = self.sandbox.root / "plain", self.sandbox.root / "gone"
        plain.mkdir()
        sessions = {
            "gone": (self.saved_session(gone), NO_REPO),
            "gone inside a repo": (self.saved_session(self.api / "gone"), NO_REPO),
            "not a repo": (self.saved_session(plain), NO_REPO),
            "moved on to a repo": (self.saved_session(gone, plain, self.api), WOULD_REVIEW),
        }

        # When / Then
        self.assertVerdicts(self.dry_run(), sessions)

    def test_given_folders_reached_through_links_when_listed_then_the_repo_is_the_one_they_are_really_in(self):
        """R2-29."""
        # Given two repos whose commits differ in number, and links into docs from outside any repo and from api.
        docs = self.new_repo("docs")
        self.configure(self.api, docs)
        (docs / "guide" / "deep").mkdir(parents=True)
        for repo, count in ((self.api, 1), (docs, 2)):
            for _ in range(count):
                self.commit(repo, "By hand", self.end)
        outside, inside = self.sandbox.root / "shortcut", self.api / "vendor"
        for link in (outside, inside):
            link.symlink_to(docs / "guide", target_is_directory=True)
        folders = {"from outside": outside, "below a link from outside": outside / "deep", "from api": inside,
                   "below a link from api": inside / "deep", "control: docs": docs / "guide" / "deep"}
        sessions = {label: self.saved_session(folder) for label, folder in folders.items()}
        sessions["control: api"] = self.saved_session(self.api)

        # When
        listing = self.dry_run()

        # Then
        self.assertEqual({label: (listing.sessions[session.short_id].project, self.details(listing, session))
                          for label, session in sessions.items()},
                         {**{label: ("docs", [commit_counts("docs", user=2)]) for label in folders},
                          "control: api": ("api", [commit_counts("api", user=1)])})

    def test_given_a_key_that_is_not_the_folders_name_when_listed_then_the_project_is_the_key(self):
        # Given
        self.configure(self.api, keys={self.api: "service"})
        linked = self.api.with_name("api-side")
        self.git(self.api, "worktree", "add", "-q", "-b", "side", str(linked))
        (self.api / "deep").mkdir()
        sessions = [self.saved_session(folder) for folder in (self.api, self.api / "deep", linked)]

        # When
        listing = self.dry_run()

        # Then
        self.assertEqual([listing.sessions[session.short_id].project for session in sessions], ["service"] * 3)

    def test_given_two_repos_when_only_one_has_commits_in_the_window_then_only_that_one_has_a_line(self):
        # Given
        quiet = self.new_repo("quiet")
        self.commit(self.api, "By hand", self.end)
        session = self.saved_session(quiet, self.api)

        # When / Then
        self.assertEqual(self.details(self.dry_run(), session), [commit_counts("api", user=1)])


class AttributionTests(SessionsTestCase):
    """7.4. Each case has a repo of its own, since sessions in one repo at one time share its commits."""

    def setUp(self):
        super().setUp()
        self.cases = {}
        self.at = self.start + timedelta(hours=1)

    def add_case(self, name, by, message="A change", output=None, email=USER, session_id=None):
        """A repo with one commit, and a session in it whose tool output is the given text about that commit."""
        repo = self.new_repo(name)
        session = self.session(repo)
        sha = self.commit(repo, message.format(session=session.session_id), self.at, email=email)
        if output is not None:
            self.print_commit(session, repo, sha, self.at, output)
        self.cases[name] = (repo, self.save(session), by)
        return session, sha

    def assertCases(self):
        self.configure(*(repo for repo, _, _ in self.cases.values()))
        listing = self.dry_run()
        actual = {name: self.details(listing, session) for name, (_, session, _) in self.cases.items()}
        self.assertEqual(actual, {name: [commit_counts(name, **{by: 1})] for name, (_, _, by) in self.cases.items()})

    def test_given_commit_output_in_the_session_when_listed_then_only_real_output_makes_a_commit_the_models(self):
        # Given
        self.add_case("printed", "model", output="[main {sha}] A change\n 1 file changed")
        self.add_case("printed-later", "model", output="Tests pass.\n[feature/a-b {sha}] A change\n")
        self.add_case("detached", "model", output="[detached HEAD {sha}] A change\n")
        self.add_case("blocks", "model", output="")
        self.add_case("printed-by-pat", "model", email=OTHER, output="[main {sha}] A change\n")
        self.add_case("not-printed", "user")
        self.add_case("log-output", "user", output="{sha} A change\n")
        self.add_case("other-sha", "user", output="[main 0123abc] A change\n")
        self.add_case("prose", "user")
        repo, session, _ = self.cases["blocks"]
        sha = self.git(repo, "rev-parse", "--short", "HEAD")
        session.tool_result([{"type": "text", "text": "ok"}, {"type": "text", "text": f"[main {sha}] A change\n"}],
                            self.at, repo)
        session.write(self.end)
        repo, session, _ = self.cases["prose"]
        sha = self.git(repo, "rev-parse", "--short", "HEAD")
        session.assistant(f"It printed:\n[main {sha}] A change\n", self.at, repo)
        session.write(self.end)

        # When / Then
        self.assertCases()

    def test_given_a_repos_first_commit_when_its_output_is_in_the_session_then_it_is_the_models(self):
        # Given
        repo = self.new_repo("fresh", commits=False)
        session = self.session(repo)
        sha = self.commit(repo, "A change", self.at)
        self.print_commit(session, repo, sha, self.at, "[main (root-commit) {sha}] A change\n 1 file changed")
        self.cases["fresh"] = (repo, self.save(session), "model")

        # When / Then
        self.assertCases()

    def test_given_trailers_when_listed_then_claude_and_this_session_mark_the_model(self):
        # Given
        self.add_case("claude", "model", f"A change\n\n{CLAUDE_TRAILER}")
        self.add_case("claude-by-name", "model", "A change\n\nCo-Authored-By: Claude Opus <bot@example.com>")
        self.add_case("claude-by-address", "model", "A change\n\nCo-Authored-By: Helper <noreply@anthropic.com>")
        self.add_case("claude-for-pat", "model", f"A change\n\n{CLAUDE_TRAILER}", email=OTHER)
        self.add_case("this-session", "model", "A change\n\nClaude-Session: {session}")
        self.add_case("github-squash", "model", "A change\n\nCo-authored-by: Claude <noreply@anthropic.com>")
        self.add_case("lower-case-session", "model", "A change\n\nclaude-session: {session}")
        self.add_case("another-session", "user",
                      "A change\n\nClaude-Session: 11111111-2222-4333-8444-555555555555")
        self.add_case("human-pair", "user", f"A change\n\nCo-Authored-By: Pat <{OTHER}>")
        self.add_case("mentioned", "user", f"A change\n\nDrop the {CLAUDE_TRAILER} line\nfrom the template.")
        self.add_case("by-pat", "other", email=OTHER)

        # When / Then
        self.assertCases()

    def test_given_an_email_set_in_the_repo_when_listed_then_that_email_is_the_users(self):
        # Given
        repo = self.new_repo("work")
        self.git(repo, "config", "user.email", "me@work.example")
        self.configure(repo)
        self.commit(repo, "At work", self.at, email="me@work.example")
        self.commit(repo, "At home", self.at, email=USER)
        self.commit(repo, "At home again", self.at, email=USER)
        session = self.saved_session(repo)

        # When / Then
        self.assertEqual(self.details(self.dry_run(), session), [commit_counts("work", user=1, other=2)])

    def test_given_commits_of_each_kind_in_one_repo_when_listed_then_each_is_counted_once(self):
        # Given a commit with two kinds of evidence among them.
        session = self.session(self.api)
        for message in (f"One\n\n{CLAUDE_TRAILER}", "Two"):
            self.print_commit(session, self.api, self.commit(self.api, message, self.at), self.at)
        self.commit(self.api, "Three", self.at)
        for subject in ("Four", "Five", "Six"):
            self.commit(self.api, subject, self.at, email=OTHER)
        self.save(session)

        # When / Then
        self.assertEqual(self.details(self.dry_run(), session), [commit_counts("api", model=2, user=1, other=3)])

    def test_given_commits_around_the_window_when_listed_then_the_authors_date_decides(self):
        """R2-12."""
        # Given
        minute = timedelta(minutes=1)
        far_east = timezone(timedelta(hours=14))
        cases = {
            "before": (self.start - 5 * minute, None, 0),
            "rebased-inside": (self.start - 5 * minute, self.at, 0),
            "future": (self.now + timedelta(days=1), None, 0),
            "future-but-committed-inside": (self.now + timedelta(days=1), self.at, 0),
            "inside": (self.start + 5 * minute, None, 1),
            "after-the-last-line": (self.end + 60 * minute, None, 1),
            "inside-committed-in-the-future": (self.at, self.now + timedelta(days=1), 1),
            "inside-in-another-zone": ((self.start + 5 * minute).astimezone(far_east), None, 1),
        }
        sessions = {}
        repos = {name: self.new_repo(name) for name in cases}
        for name, (authored, committed, _) in cases.items():
            self.commit(repos[name], "A change", authored, committed_at=committed)
            sessions[name] = self.saved_session(repos[name])
        self.configure(*repos.values())

        # When / Then
        self.assertVerdicts(self.dry_run(), {name: (sessions[name], WOULD_REVIEW if counted else NO_COMMITS)
                                             for name, (_, _, counted) in cases.items()})


    def test_given_sessions_that_share_a_repo_when_listed_then_each_gets_its_own_full_window(self):
        # Given a wide and a narrow window on each repo. Which one is listed, found and named first varies.
        repos, expected, sessions = [], {}, {}
        for number, (wide_is_newer, wide_is_named_first) in enumerate(
                ((True, True), (True, False), (False, True), (False, False))):
            repo = self.new_repo(f"shared-{number}")
            repos.append(repo)
            self.commit(repo, "Early", self.ago(hours=20))
            self.commit(repo, "Late", self.ago(hours=4))
            for wide in (True, False):
                name = "a" if wide == wide_is_named_first else "f"
                case = (number, "wide" if wide else "narrow")
                sessions[case] = self.saved_session(
                    repo, start=self.ago(hours=30 if wide else 5),
                    end=self.ago(hours=3, minutes=0 if wide == wide_is_newer else 20), project=f"-{name}",
                    session_id=f"{name}{number}{'11' if wide else '22'}0000-1111-4222-8333-444455556666")
                expected[case] = [commit_counts(repo.name, user=2 if wide else 1)]
        self.configure(*repos)

        # When
        listing = self.dry_run()

        # Then
        self.assertEqual({case: self.details(listing, session) for case, session in sessions.items()}, expected)

    def test_given_a_line_from_before_1973_when_listed_then_no_session_in_the_repo_loses_its_commits(self):
        """R2-27. Git reads the seconds of these early times as now, whatever the day of the month."""
        # Given each repo has an ordinary session and one with a line that old.
        repos, expected = [], {}
        for year in (1970, 1971, 1980):
            repo = self.new_repo(f"from-{year}")
            repos.append(repo)
            self.commit(repo, "By hand", self.ago(hours=4))
            old = self.saved_session(repo, start=datetime(year, 6, 1, tzinfo=timezone.utc))
            expected[f"{year}: with the old line"] = (old, WOULD_REVIEW)
            expected[f"{year}: ordinary"] = (self.saved_session(repo), WOULD_REVIEW)
        self.configure(*repos)

        # When / Then
        self.assertVerdicts(self.dry_run(), expected)

    def add_commits(self, repo, first, count):
        """Add commits by the user, a second apart, on a branch of their own."""
        stream = "".join(
            f"commit refs/heads/many\ncommitter Somebody <{USER}> {int(first.timestamp()) + number} +0000\n"
            "data 9\nA change\n\n" for number in range(count))
        subprocess.run([REAL_GIT, "fast-import", "--quiet"], cwd=repo, env=self.sandbox.env(), input=stream,
                       text=True, capture_output=True, timeout=60, check=True)
        self.assertEqual(self.git(repo, "rev-list", "--count", "many"), str(count))

    def test_given_more_than_1000_commits_when_listed_then_every_session_that_used_the_repo_has_a_note(self):
        """R2-14 and R2-31."""
        # Given two sessions in each repo: one window starts before its commits, the other among them.
        first = self.ago(hours=4)
        full = self.new_repo("full")
        self.configure(self.api, full)
        sessions = {}
        for repo, count in ((self.api, 1001), (full, 1000)):
            self.add_commits(repo, first, count)
            sessions[f"{count}, from before them"] = self.saved_session(repo)
            sessions[f"{count}, from among them"] = self.saved_session(repo, start=first + timedelta(seconds=600.5))

        # When
        listing = self.dry_run()

        # Then
        shown = {}
        for label, session in sessions.items():
            counts, *notes = self.details(listing, session)
            shown[label] = (counts, [note.partition(":")[0] for note in notes])
        self.assertEqual(shown, {
            "1001, from before them": (commit_counts("api", user=1000), ["note"]),
            "1001, from among them": (commit_counts("api", user=400), ["note"]),
            "1000, from before them": (commit_counts("full", user=1000), []),
            "1000, from among them": (commit_counts("full", user=399), []),
        })

    def test_given_lines_out_of_order_when_listed_then_the_window_starts_at_the_earliest_time(self):
        """R2-17."""
        # Given sessions whose first line is an hour later than their second.
        inside, before = self.new_repo("inside"), self.new_repo("before")
        self.configure(inside, before)
        self.commit(inside, "A change", self.start + timedelta(minutes=30))
        self.commit(before, "A change", self.start - timedelta(minutes=5))
        sessions = []
        for repo in (inside, before):
            session = self.session(repo, start=self.start + timedelta(hours=1))
            session.user("Written late.", self.start, repo)
            sessions.append(self.save(session))

        # When / Then
        self.assertVerdicts(self.dry_run(), {"after the earliest line": (sessions[0], WOULD_REVIEW),
                                             "before every line": (sessions[1], NO_COMMITS)})


class LoopWorkTests(SessionsTestCase):
    """The loop's own refs and commits, stashes and git notes are never the user's work (7.2, R2-13)."""

    def setUp(self):
        super().setUp()
        self.at = self.start + timedelta(hours=1)
        self.repos = {}
        self.expected = {}

    def add_case(self, name, counted):
        repo = self.new_repo(name)
        self.repos[name] = repo
        self.expected[name] = (self.saved_session(repo), WOULD_REVIEW if counted else NO_COMMITS)
        return repo

    def assertCases(self):
        self.configure(*self.repos.values())
        self.assertVerdicts(self.dry_run(), self.expected)

    def test_given_a_commit_on_one_ref_when_listed_then_only_the_users_refs_count(self):
        # Given
        refs = {
            "refs/improvement-loop/quarantine/api/api-20261217120000": False,
            "refs/improvement-loop/incoming/r1/api/api-20261217120000": False,
            "refs/heads/auto-improve/api-20261217120000": False,
            "refs/heads/auto-improve/a/b": False,
            "refs/remotes/origin/auto-improve/a": False,
            "refs/remotes/origin/auto-improve/a/b": False,
            "refs/remotes/upstream/auto-improve/a/b": False,
            "refs/heads/feature": True,
            "refs/heads/feature/auto-improve/x": True,
            "refs/heads/my-auto-improve": True,
            "refs/remotes/origin/feature": True,
        }
        for number, (ref, counted) in enumerate(refs.items()):
            repo = self.add_case(f"repo-{number}", counted)
            self.commit_at_ref(repo, ref, "A change", self.at)
            self.assertIn(ref, self.git(repo, "for-each-ref", "--format=%(refname)", "--contains",
                                        self.git(repo, "rev-parse", ref)))

        # When / Then
        self.assertCases()

    def test_given_a_commit_only_a_copied_ref_holds_when_listed_then_it_does_not_count_and_a_tagged_one_does(self):
        """R2-20: only branches and tags are searched."""
        # Given what `git maintenance` prefetches, what `git filter-branch` keeps, and a tag.
        refs = {"prefetched": ("refs/prefetch/remotes/origin/auto-improve/x", False),
                "original": ("refs/original/refs/heads/x", False), "tagged": ("refs/tags/v1", True)}
        for name, (ref, counted) in refs.items():
            repo = self.add_case(name, counted)
            self.commit_at_ref(repo, ref, "A change", self.at)
            self.assertEqual(self.git(repo, "for-each-ref", "--format=%(refname)", "--contains", ref), ref)

        # When / Then
        self.assertCases()

    def test_given_a_head_on_the_loops_commit_when_listed_then_the_commit_still_does_not_count(self):
        """R2-20. A linked worktree is what `improve ship` makes; a user may also check a loop branch out."""
        # Given each commit is on one ref, and a HEAD of the repo is on that commit.
        quarantine = "refs/improvement-loop/quarantine/api/api-20261217120000"
        branch = "auto-improve/api-20261217120000"
        cases = {
            "held-in-linked-worktree": (quarantine, ("worktree", "add", "--detach"), quarantine, False),
            "held-in-main-checkout": (quarantine, ("switch", "--detach"), quarantine, False),
            "branch-in-linked-worktree": (f"refs/heads/{branch}", ("worktree", "add"), branch, False),
            "branch-in-main-checkout": (f"refs/heads/{branch}", ("switch",), branch, False),
            "users-in-linked-worktree": ("refs/heads/feature", ("worktree", "add"), "feature", True),
            "users-in-main-checkout": ("refs/heads/feature", ("switch",), "feature", True),
        }
        for name, (ref, command, target, counted) in cases.items():
            repo = self.add_case(name, counted)
            self.commit_at_ref(repo, ref, "A change", self.at)
            linked = command[0] == "worktree"
            checkout = self.sandbox.root / "linked" / name if linked else repo
            self.git(repo, *command, "-q", *([str(checkout)] if linked else []), target)
            self.assertEqual(self.git(checkout, "rev-parse", "HEAD"), self.git(repo, "rev-parse", ref))

        # When / Then
        self.assertCases()

    def test_given_a_stash_and_a_git_note_when_listed_then_neither_is_work(self):
        # Given
        when = self.commit_environment(self.at, USER, None)
        stashed, noted = self.add_case("stashed", False), self.add_case("noted", False)
        self.commit(self.add_case("committed", True), "A change", self.at)
        (stashed / "README.md").write_text("Edited.\n", encoding="utf-8")
        self.git(stashed, "stash", "push", "-q", **when)
        self.git(noted, "notes", "add", "-m", "Reviewed", "HEAD", **when)
        for repo, ref in ((stashed, "refs/stash"), (noted, "refs/notes/commits")):
            self.assertEqual(self.git(repo, "log", "-1", "--format=%ae", ref), USER)

        # When / Then
        self.assertCases()

    def test_given_the_loops_trailers_when_listed_then_only_a_line_that_starts_with_one_marks_a_loop_commit(self):
        # Given
        messages = {
            "item": ("Fix it\n\nImprovement-Loop-Item: 7-abc", False),
            "pin": ("Move the pin\n\nImprovement-Loop: pin", False),
            "trailer-then-more": ("Fix it (#4)\n\nImprovement-Loop-Item: 7-abc\n\nSquashed from two commits.", False),
            "lower-case-item": ("Fix it\n\nimprovement-loop-item: 7-abc", False),
            "lower-case-pin": ("Move the pin\n\nimprovement-loop: pin", False),
            "mid-line": ("Document it\n\nSay what the Improvement-Loop: pin trailer means.", True),
            "longer-word": ("Improvement-Loop docs\n\nImprovement-Loops are explained.", True),
        }
        for name, (message, counted) in messages.items():
            self.commit(self.add_case(name, counted), message, self.at)

        # When / Then
        self.assertCases()

    def test_given_grep_settings_when_listed_then_the_loops_commits_are_still_recognized(self):
        """R2-13: a repo's or the user's grep.* settings change nothing."""
        # Given
        for kind in ("fixed", "perl", "basic"):
            for name, message, counted in (("loop", "Fix\n\nImprovement-Loop-Item: 7-abc", False),
                                           ("user", "Fix", True)):
                repo = self.add_case(f"{kind}-{name}", counted)
                self.git(repo, "config", "grep.patternType", kind)
                self.git(repo, "config", "grep.extendedRegexp", "true")
                self.commit(repo, message, self.at)

        # When / Then
        self.assertCases()


class ReviewedSessionTests(SessionsTestCase):
    """7.5 and R2-7: what counts as reviewed, and as new work."""

    def setUp(self):
        super().setUp()
        self.commit(self.api, "By hand", self.end)
        self.before, self.after = self.end - timedelta(minutes=30), self.end + timedelta(minutes=30)

    def test_given_reviews_before_and_after_the_last_line_when_listed_then_only_later_lines_are_new_work(self):
        # Given
        last = transcript_time(self.end)
        started_after, started_before, read_less, read_all, no_run_field = (
            self.saved_session(self.api) for _ in range(5))
        old = {name: value for name, value in self.note(no_run_field, self.after).items()
               if name not in ("run", "findings")}
        self.write_notes(
            self.note(started_after, self.after), self.note(started_before, self.before),
            self.note(read_less, self.after, reviewed_through=transcript_time(self.before)),
            self.note(read_all, self.before, reviewed_through=last), old)

        # When / Then
        self.assertVerdicts(self.dry_run(), {
            "review started after the last line": (started_after, NOTHING_NEW),
            "review started before the last line": (started_before, WOULD_REVIEW),
            "review read less than it could": (read_less, WOULD_REVIEW),
            "review read the last line": (read_all, NOTHING_NEW),
            "a 0.2.81 note": (no_run_field, NOTHING_NEW),
        })

    def test_given_only_bookkeeping_after_a_review_when_listed_then_it_is_not_new_work(self):
        # Given
        closed, went_on = self.saved_session(self.api), self.saved_session(self.api)
        later = self.after + timedelta(minutes=5)
        for session in (closed, went_on):
            session.attachment({"type": "task_reminder", "content": []}, later, self.api)
            session.add(session.stamped("system", later, self.api, subtype="turn_duration", durationMs=5))
            session.bookkeeping("mode", mode="normal")
        went_on.user("One more thing.", later, self.api)
        for session in (closed, went_on):
            session.write(later)
        self.write_notes(self.note(closed, self.after), self.note(went_on, self.after))

        # When / Then
        self.assertVerdicts(self.dry_run(), {"only bookkeeping": (closed, NOTHING_NEW),
                                             "a new prompt": (went_on, WOULD_REVIEW)})

    def test_given_failed_reviews_when_listed_then_two_since_the_last_good_one_skip_the_session(self):
        # Given each history in order, with every run after the last line except the ones marked early.
        histories = {
            "one failure": (("failed",), WOULD_REVIEW),
            "two failures": (("failed", "failed"), TWICE_FAILED),
            "early review, one failure": (("early", "failed"), WOULD_REVIEW),
            "early review, two failures": (("early", "failed", "failed"), TWICE_FAILED),
            "two failures, early review": (("failed", "failed", "early"), WOULD_REVIEW),
            "failures around an early review": (("failed", "early", "failed"), WOULD_REVIEW),
            "review, one failure": (("clean", "failed"), NOTHING_NEW),
        }
        notes, expected = [], {}
        for label, (runs, verdict) in histories.items():
            session = self.saved_session(self.api)
            expected[label] = (session, verdict)
            notes += [self.note(session, self.before if run == "early" else self.after,
                                "failed" if run == "failed" else "clean") for run in runs]
        self.write_notes(*notes)

        # When / Then
        self.assertVerdicts(self.dry_run(), expected)

    def test_given_new_lines_without_the_users_commits_when_reviewed_before_then_it_qualifies(self):
        """Rule 3 of 7.2 applies only to a session that was never reviewed."""
        # Given
        quiet = self.new_repo("quiet")
        self.configure(self.api, quiet)
        reviewed, never = self.saved_session(quiet), self.saved_session(quiet)
        self.write_notes(self.note(reviewed, self.before))

        # When / Then
        self.assertVerdicts(self.dry_run(), {"reviewed": (reviewed, WOULD_REVIEW), "never": (never, NO_COMMITS)})

    def test_given_damaged_notes_when_listed_then_the_others_still_apply(self):
        # Given
        session = self.saved_session(self.api)
        self.write_notes("{not json", "[]", "7", {"session": 7}, {"session": session.session_id, "run_started": 5},
                         self.note(session, self.after))

        # When / Then
        self.assertVerdicts(self.dry_run(), {"reviewed": (session, NOTHING_NEW)})


class FollowUpTests(SessionsTestCase):
    """7.6. In each repo the model committed shared.py and the user notes.md before the review."""

    def setUp(self):
        super().setUp()
        self.notes = []
        self.repos = []
        self.expected = {}

    def add_case(self, name, verdict, later=None, start=None, reviewed=None, **session_options):
        """`later` is the (file, message) that somebody else commits on a branch a day ago."""
        start = start or self.ago(days=3)
        reviewed = reviewed or start + timedelta(hours=2)
        repo = self.new_repo(name)
        session = self.session(repo, start=start)
        at = start + timedelta(minutes=20)
        sha = self.commit(repo, "The model's change", at, files={"shared.py": "one = 1\n"})
        self.print_commit(session, repo, sha, at)
        self.commit(repo, "The user's change", at, files={"notes.md": "One.\n"})
        session.assistant("Done.", start + timedelta(hours=1), repo)
        session.write(session_options.get("last_activity", start + timedelta(hours=1)))
        if later:
            self.git(repo, "switch", "-q", "-c", "rework")
            path, message = later
            self.commit(repo, message, self.ago(days=1), email=OTHER, files={path: "Reworked.\n"})
            self.git(repo, "switch", "-q", "main")
        self.repos.append(repo)
        self.notes.append(self.note(session, reviewed))
        self.expected[name] = (session, verdict)
        return session

    def assertCases(self):
        self.configure(*self.repos)
        self.write_notes(*self.notes)
        self.assertVerdicts(self.dry_run(), self.expected)

    def test_given_later_commits_when_listed_then_only_a_change_to_the_models_files_is_followed_up(self):
        # Given
        rework = ("shared.py", "Rework it")
        self.add_case("reworked", FOLLOW_UP, rework)
        self.add_case("untouched", NOTHING_NEW)
        self.add_case("another-file", NOTHING_NEW, ("other.py", "Something else"))
        self.add_case("the-users-file", NOTHING_NEW, ("notes.md", "Reword it"))
        self.add_case("by-the-loop", NOTHING_NEW, ("shared.py", "Fix\n\nImprovement-Loop-Item: 7-abc"))
        self.add_case("active", FOLLOW_UP + ACTIVE, rework, last_activity=self.ago(hours=1))
        had_one = self.add_case("had-one", NOTHING_NEW, rework)
        self.notes.append(self.note(had_one, self.ago(days=1, hours=12), run="follow-up"))
        with_new_work = self.add_case("with-new-work", WOULD_REVIEW, rework)
        with_new_work.user("One more thing.", self.ago(days=1), self.repos[-1])
        with_new_work.write(self.ago(days=1))

        # When / Then
        self.assertCases()

    def test_given_rework_by_claude_in_another_session_when_listed_then_it_is_followed_up_too(self):
        """7.6 counts a later commit by anyone. The two cases differ only in the later commit's trailer."""
        # Given
        self.add_case("by-pat", FOLLOW_UP, ("shared.py", "Rework it"))
        self.add_case("by-claude", FOLLOW_UP, ("shared.py", f"Rework it\n\n{CLAUDE_TRAILER}"))

        # When / Then
        self.assertCases()

    def test_given_rework_committed_during_the_review_when_listed_then_it_is_followed_up(self):
        """7.6: later than `run_started`, which stands in for `reviewed_through`, and not than the note's `at`."""
        # Given the rework, a day ago, falls before, during or after a review of five minutes.
        rework = ("shared.py", "Rework it")
        self.add_case("before", NOTHING_NEW, rework, reviewed=self.ago(days=1) + timedelta(minutes=2))
        self.add_case("during", FOLLOW_UP, rework, reviewed=self.ago(days=1, minutes=2))
        self.add_case("after", FOLLOW_UP, rework, reviewed=self.ago(days=1, minutes=20))

        # When / Then
        self.assertCases()

    def test_given_reviewed_through_and_run_started_when_listed_then_reviewed_through_decides_what_is_later(self):
        # Given the rework, a day ago, is between the two times, in either order; and controls with run_started alone.
        rework = ("shared.py", "Rework it")
        earlier, later = self.ago(days=1, minutes=20), self.ago(days=1) + timedelta(minutes=2)
        self.add_case("read-to-before-it", FOLLOW_UP, rework, reviewed=later)
        self.notes[-1]["reviewed_through"] = transcript_time(earlier)
        self.add_case("read-to-after-it", NOTHING_NEW, rework, reviewed=earlier)
        self.notes[-1]["reviewed_through"] = transcript_time(later)
        self.add_case("only-started-after-it", NOTHING_NEW, rework, reviewed=later)
        self.add_case("only-started-before-it", FOLLOW_UP, rework, reviewed=earlier)

        # When / Then
        self.assertCases()

    def test_given_a_model_commit_made_after_the_review_read_when_reworked_then_it_is_not_the_sessions_own(self):
        # Given Claude adds both.py, before or after the time the review read to, and somebody else changes it later.
        start = self.ago(days=3)
        for name, added, verdict in (("added-before", start + timedelta(minutes=90), FOLLOW_UP),
                                     ("added-after", start + timedelta(minutes=150), NOTHING_NEW)):
            self.add_case(name, verdict, start=start, reviewed=start + timedelta(hours=2))
            self.commit(self.repos[-1], f"Add it\n\n{CLAUDE_TRAILER}", added, files={"both.py": "one = 1\n"})
            self.commit(self.repos[-1], "Rework it", self.ago(days=1), email=OTHER, files={"both.py": "two = 2\n"})

        # When / Then
        self.assertCases()

    def test_given_a_commit_at_the_second_the_review_read_to_when_listed_then_it_is_not_later(self):
        # Given
        rework = ("shared.py", "Rework it")
        self.add_case("at-that-second", NOTHING_NEW, rework, reviewed=self.ago(days=1))
        self.add_case("a-second-later", FOLLOW_UP, rework, reviewed=self.ago(days=1, seconds=1))

        # When / Then
        self.assertCases()

    def test_given_a_failed_follow_up_when_listed_then_the_session_still_gets_its_one_follow_up(self):
        # Given
        for name, verdict_of_follow_up, expected in (("failed", "failed", FOLLOW_UP), ("done", "clean", NOTHING_NEW)):
            session = self.add_case(name, expected, ("shared.py", "Rework it"))
            self.notes.append(self.note(session, self.ago(hours=20), verdict_of_follow_up, run="follow-up"))

        # When / Then
        self.assertCases()

    def test_given_a_long_review_when_reworked_then_the_seven_days_count_from_its_end(self):
        # Given both reviews started more than seven days ago, and only one also ended then.
        for name, ended, verdict in (("ended-in-time", self.ago(days=6, hours=22), FOLLOW_UP),
                                     ("ended-too-early", self.ago(days=7, hours=1), NOTHING_NEW)):
            self.add_case(name, verdict, ("shared.py", "Rework it"), start=self.ago(days=9),
                          reviewed=self.ago(days=7, hours=2), last_activity=self.ago(days=1))
            self.notes[-1]["at"] = ended.isoformat()

        # When / Then
        self.assertCases()

    def test_given_a_review_more_than_seven_days_ago_when_reworked_then_there_is_no_follow_up(self):
        # Given both sessions were touched yesterday, and nothing but the time of the review differs.
        options = {"later": ("shared.py", "Rework it"), "start": self.ago(days=9), "last_activity": self.ago(days=1)}
        self.add_case("too-late", NOTHING_NEW, reviewed=self.ago(days=7, hours=2), **options)
        self.add_case("in-time", FOLLOW_UP, reviewed=self.ago(days=6, hours=22), **options)

        # When / Then
        self.assertCases()


class MarkerTests(SessionsTestCase):
    """7.8: post-mortems and Discuss turns, by the line numbers a review would get."""

    def setUp(self):
        super().setUp()
        self.commit(self.api, "By hand", self.end)
        self.counts = commit_counts("api", user=1)
        self.at = self.start + timedelta(minutes=10)

    def use(self, session, name, **tool_input):
        return session.tool_use(name, tool_input, self.at, self.api)

    def say(self, session, text):
        return session.user(text, self.at, self.api)

    def test_given_each_way_to_run_a_post_mortem_when_listed_then_its_lines_are_named(self):
        # Given two runs per session, after lines that can't be parsed but still count.
        sessions = {name: self.session(self.api) for name in ("skill", "typed", "agent")}
        for session in sessions.values():
            session.raw(b"{not json")
            session.raw(b"")
        lines = {
            "skill": [self.use(sessions["skill"], "Skill", skill=name) for name in (PREFIX + SKILL, SKILL)],
            "typed": [self.say(sessions["typed"], typed_command(SKILL, "the last unit")),
                      self.say(sessions["typed"], f"<command-message>{PREFIX}{SKILL}</command-message>\n"
                                                  f"<command-name>/{PREFIX}{SKILL}</command-name>")],
            "agent": [self.use(sessions["agent"], "Agent", subagent_type=name, prompt="Diagnose it.",
                               description="Post-mortem") for name in (PREFIX + ANALYST, ANALYST)],
        }
        for session in sessions.values():
            self.save(session)

        # When
        listing = self.dry_run()

        # Then
        self.assertEqual({name: self.details(listing, session) for name, session in sessions.items()},
                         {name: [self.counts, f"post-mortem: lines {first}, {second}"]
                          for name, (first, second) in lines.items()})

    def test_given_a_prompt_that_quotes_a_typed_command_when_listed_then_only_one_that_starts_with_it_ran(self):
        """R2-25."""
        # Given the same two tag orders, at the start of a prompt and after other text.
        name, message = f"<command-name>/{SKILL}</command-name>", f"<command-message>{SKILL}</command-message>"
        typed, quoted = self.session(self.api), self.session(self.api)
        ran = [self.say(typed, text) for text in (f"{name}\n{message}", f"{message}\n{name}")]
        for text in (f"{name}\n{message}", f"{message}\n{name}"):
            self.say(quoted, f"What does this line in my transcript mean?\n{text}")
        for session in (typed, quoted):
            self.save(session)

        # When
        listing = self.dry_run()

        # Then
        self.assertEqual({"typed": self.details(listing, typed), "quoted": self.details(listing, quoted)},
                         {"typed": [self.counts, f"post-mortem: lines {ran[0]}, {ran[1]}"], "quoted": [self.counts]})

    def test_given_lines_that_only_mention_a_post_mortem_when_listed_then_none_is_named(self):
        # Given a session that names one in every other way, and a control that ran one twice.
        mentions, control = self.session(self.api), self.session(self.api)
        listed = f"- {PREFIX}{SKILL}: Use when a unit ends with rework.\n- {PREFIX}{ANALYST}: Diagnose a session."
        mentions.attachment({"type": "skill_listing", "content": listed}, self.at, self.api)
        self.say(mentions, f"Should I run /{SKILL} now, or the {ANALYST} agent?")
        self.say(mentions, typed_command("help", SKILL))
        self.say(mentions, typed_command(f"{SKILL}-notes"))
        mentions.assistant(f"You can type /{PREFIX}{SKILL}.", self.at, self.api)
        self.use(mentions, "Bash", command=f"grep -rn {SKILL} skills")
        mentions.tool_result(f"{typed_command(SKILL)}\n{{\"skill\": \"{PREFIX}{SKILL}\"}}", self.at, self.api)
        self.use(mentions, "Skill", skill=f"{PREFIX}code-review", args=f"skills/{SKILL}")
        self.use(mentions, "Skill", skill=f"{SKILL}-notes")
        self.use(mentions, "Agent", subagent_type="general-purpose", description=ANALYST,
                 prompt=f"Read the {PREFIX}{ANALYST} role.")
        self.use(mentions, "Read", file_path=f"/src/skills/{SKILL}/SKILL.md")
        ran = [self.use(control, "Skill", skill=SKILL) for _ in range(2)]
        for session in (mentions, control):
            self.save(session)

        # When
        listing = self.dry_run()

        # Then
        self.assertEqual(self.details(listing, mentions), [self.counts])
        self.assertEqual(self.details(listing, control),
                         [self.counts, f"post-mortem: lines {ran[0]}, {ran[1]}"])

    def test_given_discussions_of_items_when_listed_then_their_ranges_are_left_out(self):
        # Given
        prompt = "Improvement loop discussion of item 7. The fix shortens a guide."
        answered, unanswered, mentioned = (self.session(self.api) for _ in range(3))
        ranges = {}
        for session in (answered, unanswered):
            ranges[session.short_id] = [self.say(session, prompt)]
            session.assistant("Run improve answer 7 yes when you agree.", self.at, self.api)
            for other in (8, 70):
                self.use(session, "Bash", command=f"improve answer {other} 'keep it'")
            session.tool_result("saved: improve answer 7", self.at, self.api)
        ranges[answered.short_id].append(self.use(answered, "Bash", command="improve answer 7 'keep the old name'"))
        self.say(answered, "Now back to work.")
        self.use(answered, "Bash", command="improve answer 7 'and the new one'")
        self.say(mentioned, f"What does this mean: {prompt}")
        for session in (answered, unanswered, mentioned):
            self.save(session)
        ranges[unanswered.short_id].append(len(unanswered.lines))

        # When
        listing = self.dry_run()

        # Then
        for session in (answered, unanswered):
            first, last = ranges[session.short_id]
            self.assertEqual(self.details(listing, session),
                             [self.counts, f"left out: lines {first}-{last} (discussion of an item)"])
        self.assertEqual(self.details(listing, mentioned), [self.counts])


    def test_given_two_discussions_in_one_session_when_listed_then_their_ranges_share_a_line(self):
        """R2-17."""
        # Given
        session = self.session(self.api)
        ranges = []
        for item in (7, 9):
            first = self.say(session, f"Improvement loop discussion of item {item}. Why?")
            session.assistant("It repeats a step.", self.at, self.api)
            ranges.append(f"{first}-{self.use(session, 'Bash', command=f'improve answer {item} yes')}")
            self.say(session, "Now back to work.")
        self.save(session)

        # When / Then
        self.assertEqual(self.details(self.dry_run(), session),
                         [self.counts, f"left out: lines {ranges[0]}, {ranges[1]} (discussion of an item)"])


class UnreadableSessionTests(SessionsTestCase):
    def setUp(self):
        super().setUp()
        self.commit(self.api, "By hand", self.end)
        self.control = self.saved_session(self.api)

    def assertUnreadable(self, *expected):
        listing = self.dry_run()
        self.assertVerdicts(listing, {"control": (self.control, WOULD_REVIEW)})
        self.assertCountEqual(listing.unreadable, expected)

    def test_given_transcripts_without_a_usable_line_when_listed_then_each_gives_that_reason(self):
        # Given
        reason = "no line with a time and a folder"
        empty, bookkeeping, damaged, apart = (self.session(self.api) for _ in range(4))
        stamped = json.loads(apart.lines[0])
        empty.lines, bookkeeping.lines, damaged.lines, apart.lines = [], [], [damaged.lines[0][:-9]], []
        bookkeeping.bookkeeping("mode", mode="normal")
        for missing in ("timestamp", "cwd"):
            apart.add({name: value for name, value in stamped.items() if name != missing})
        sessions = (empty, bookkeeping, damaged, apart)
        for session in sessions:
            session.write(self.end)

        # When / Then
        self.assertUnreadable(*((session.short_id, reason) for session in sessions))

    @unittest.skipIf(os.geteuid() == 0, "root can read every file")
    def test_given_a_transcript_the_user_may_not_read_when_listed_then_permission_denied_is_the_reason(self):
        # Given
        closed = self.saved_session(self.api)
        closed.path.chmod(0)

        # When / Then
        self.assertUnreadable((closed.short_id, "permission denied"))

    def test_given_a_folder_named_like_a_transcript_when_listed_then_it_is_not_a_regular_file(self):
        # Given
        folder = self.session(self.api)
        folder.path.mkdir(parents=True)

        # When / Then
        self.assertUnreadable((folder.short_id, "not a regular file"))

    def test_given_a_file_name_that_is_no_session_id_when_listed_then_it_is_unexpected(self):
        # Given
        self.saved_session(self.api, session_id="notes")

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdicts(listing, {"control": (self.control, WOULD_REVIEW)})
        self.assertEqual([reason for _, reason in listing.unreadable], ["unexpected file name"])
        self.assertTrue(listing.unreadable[0][0].startswith("notes"), listing.text)


class OutputTests(SessionsTestCase):
    def test_given_one_of_everything_when_listed_then_the_output_is_exact(self):
        """R2-15."""
        # Given
        docs, skein = self.new_repo("docs"), self.new_repo("skein")
        self.configure(self.api, skein)
        at = self.start + timedelta(hours=1)
        first = self.session(self.api, docs, session_id="0b6c2f1e-1111-4222-8333-444455556666")
        for subject in ("One", "Two"):
            self.print_commit(first, self.api, self.commit(self.api, subject, at), at)
        self.commit(self.api, "Three", at)
        self.commit(docs, "By hand", at)
        for subject in ("Four", "Five", "Six"):
            self.commit(docs, subject, at, email=OTHER)
        ran = [first.tool_use("Skill", {"skill": SKILL}, at, self.api) for _ in range(2)]
        asked = first.user("Improvement loop discussion of item 3. Why?", at, self.api)
        answered = first.tool_use("Bash", {"command": "improve answer 3 'keep it'"}, at, self.api)
        self.save(first)
        earlier = self.ago(hours=4)
        self.saved_session(skein, end=earlier, session_id="77aa0d12-1111-4222-8333-444455556666")
        broken = Transcript(self.claude_dir, session_id="91bcd001-1111-4222-8333-444455556666")
        broken.bookkeeping("mode", mode="normal")
        broken.write(self.end)
        for number in range(12):
            self.saved_session(self.api, start=self.ago(days=9), end=self.ago(days=8, minutes=number))
        for number in range(4):
            self.saved_session(self.sandbox.state / "runs" / f"r{number}")

        # When
        result = self.dry_run_result()

        # Then
        self.assertEqual(result.stderr, "")
        self.assertEqual(result.stdout, f"""\
{HEADER}

0b6c2f1e  api  {self.end:%Y-%m-%d %H:%M}  would review
    api: 2 by the model, 1 by you, 0 by others
    docs (not configured): 0 by the model, 1 by you, 3 by others
    post-mortem: lines {ran[0]}, {ran[1]}
    left out: lines {asked}-{answered} (discussion of an item)
77aa0d12  skein  {earlier:%Y-%m-%d %H:%M}  skipped: no commits by you or the model since it started

Can't read:
91bcd001  no line with a time and a folder

12 sessions idle for more than seven days aren't listed.
4 of the loop's own runs aren't listed.
""")

    def test_given_one_of_something_when_listed_then_it_reads_as_one(self):
        """R2-17."""
        # Given
        self.commit(self.api, "By hand", self.end)
        session = self.session(self.api)
        ran = session.tool_use("Skill", {"skill": SKILL}, self.start, self.api)
        self.save(session)
        self.saved_session(self.api, start=self.ago(days=9), end=self.ago(days=8))
        self.saved_session(self.sandbox.state / "runs" / "r1")

        # When
        listing = self.dry_run()

        # Then
        self.assertEqual(self.details(listing, session), [commit_counts("api", user=1), f"post-mortem: line {ran}"])
        self.assertEqual(listing.closing, ["1 session idle for more than seven days isn't listed.",
                                           "1 of the loop's own runs isn't listed."])

    def test_given_sessions_of_different_ages_when_listed_then_the_newest_comes_first_in_local_time(self):
        # Given sessions written in an order that is neither their age's nor their folders'.
        ends = {hours: self.ago(hours=hours) for hours in (30, 3, 100, 12)}
        sessions = {hours: self.saved_session(self.api, start=self.ago(days=6), end=end, project=f"-p-{hours % 7}")
                    for hours, end in ends.items()}

        # When
        listing = self.dry_run(TZ="<+0530>-5:30")

        # Then
        local = timezone(timedelta(hours=5, minutes=30))
        self.assertEqual([(short_id, row.time) for short_id, row in listing.sessions.items()],
                         [(sessions[hours].short_id, f"{ends[hours].astimezone(local):%Y-%m-%d %H:%M}")
                          for hours in sorted(ends)])

    def test_given_nothing_to_list_when_run_then_it_says_so(self):
        old = "2 sessions idle for more than seven days aren't listed."
        for label in ("no projects folder", "an empty one", "only old sessions"):
            with self.subTest(case=label):
                # Given
                if label == "an empty one":
                    (self.claude_dir / "projects").mkdir(parents=True)
                elif label == "only old sessions":
                    for _ in range(2):
                        self.saved_session(self.api, start=self.ago(days=9), end=self.ago(days=8))

                # When
                lines = self.dry_run_result().stdout.splitlines()

                # Then
                self.assertIn(NOTHING_LISTED, lines)
                self.assertEqual([line for line in lines if ROW.fullmatch(line)], [])
                self.assertEqual(old in lines, label == "only old sessions")


class ScanCacheTests(SessionsTestCase):
    """7.3 and R2-1: scan.json saves rereading, and is never trusted blindly or needed."""

    def setUp(self):
        super().setUp()
        self.cache = self.sandbox.state / "scan.json"
        self.other = self.new_repo("ipa")
        self.configure(self.api, self.other)
        at = self.start + timedelta(hours=1)
        self.commit(self.api, "By hand", at)
        self.commit(self.other, "By hand", at)
        self.session_in_api = self.session(self.api)
        for _ in range(2):
            self.session_in_api.tool_use("Skill", {"skill": SKILL}, at, self.api)
        self.session_in_api.user("Improvement loop discussion of item 3. Why?", at, self.api)
        self.print_commit(self.session_in_api, self.api, self.commit(self.api, "Printed", at), at)
        self.save(self.session_in_api)

    def move_session(self, mtime_ns):
        """Rewrite the transcript, at the same size, as if the session had worked in the other repo."""
        path = self.session_in_api.path
        content = path.read_bytes()
        path.write_bytes(content.replace(str(self.api).encode(), str(self.other).encode()))
        self.assertEqual(path.stat().st_size, len(content))
        os.utime(path, ns=(mtime_ns, mtime_ns))

    def listed_repos(self):
        return [line.partition(":")[0] for line in self.details(self.dry_run(), self.session_in_api)
                if " by the model, " in line]

    def test_given_an_unchanged_size_and_time_when_listed_again_then_the_transcript_is_not_reread(self):
        # Given
        self.assertEqual(self.listed_repos(), ["api"])
        mtime = self.session_in_api.path.stat().st_mtime_ns

        # When only the content differs, then the time does too.
        self.move_session(mtime)
        same_time = self.listed_repos()
        self.move_session(mtime + 1_000_000_000)
        other_time = self.listed_repos()

        # Then
        self.assertEqual((same_time, other_time), (["api"], ["ipa"]))

    def test_given_a_longer_transcript_with_the_same_time_when_listed_again_then_it_is_reread(self):
        # Given
        self.assertEqual(self.listed_repos(), ["api"])

        # When
        self.session_in_api.user("Look here too.", self.end, self.other)
        self.session_in_api.write(self.end)

        # Then
        self.assertCountEqual(self.listed_repos(), ["api", "ipa"])

    def test_given_a_cached_session_when_a_commit_is_made_then_the_next_listing_counts_it(self):
        # Given
        before = self.details(self.dry_run(), self.session_in_api)
        self.commit(self.api, "Later", self.ago(minutes=30))

        # When
        after = self.details(self.dry_run(), self.session_in_api)

        # Then
        self.assertEqual((before[0], after[0]), (commit_counts("api", model=1, user=1),
                                                 commit_counts("api", model=1, user=2)))

    def test_given_a_used_or_damaged_cache_when_listed_then_the_result_is_the_same(self):
        # Given
        first = self.dry_run_result().stdout
        good = self.cache.read_bytes()
        self.assertEqual(self.cache.stat().st_mode & 0o777, 0o600)
        document = json.loads(good)
        path = self.session_in_api.path
        identity = (path.stat().st_size, path.stat().st_mtime_ns, path.stat().st_mtime)
        cases = {
            "used": good, "empty": b"", "cut short": good[:-5], "not UTF-8": b"\xff\xfe", "a list": b"[]",
            "a number": b"7", "nested too deeply": b"[" * 200_000,
            **{f"every value {value!r}": json.dumps(with_leaves(document, value)).encode()
               for value in (None, -1, "x", [], {})},
            **{f"entries are {value!r}": json.dumps(with_entries(document, str(path), value)).encode()
               for value in (None, 7, "x", [], {})},
            **{f"current entries hold only {value!r}": json.dumps(with_fields(document, identity, value)).encode()
               for value in (None, 7, "x", [None], {"x": None})},
        }
        for label, content in cases.items():
            with self.subTest(cache=label):
                self.cache.write_bytes(content)

                # When
                result = self.dry_run_result()

                # Then
                self.assertEqual(result.stdout, first)

    @unittest.skipIf(os.geteuid() == 0, "root can write everywhere")
    def test_given_a_cache_that_cannot_be_saved_when_listed_then_the_list_is_printed_and_stderr_says_so(self):
        # Given
        expected = self.dry_run_result().stdout
        self.cache.unlink()
        self.addCleanup(self.sandbox.state.chmod, 0o700)
        self.sandbox.state.chmod(0o500)

        # When
        result = self.dry_run_result()

        # Then
        self.assertEqual(result.stdout, expected)
        self.assertIn("scan.json", result.stderr)
        self.assertFalse(self.cache.exists())


def with_leaves(value, leaf):
    """The same document with every value that isn't a container replaced."""
    if isinstance(value, dict):
        return {key: with_leaves(item, leaf) for key, item in value.items()}
    if isinstance(value, list):
        return [with_leaves(item, leaf) for item in value]
    return leaf


def with_entries(value, path, entry):
    """The same document with what it holds for one transcript path replaced."""
    if not isinstance(value, dict):
        return value
    return {key: entry if key == path else with_entries(item, path, entry) for key, item in value.items()}


def with_fields(value, identity, field):
    """The same document where each record that names a transcript's size or time keeps those, and loses the rest."""
    if not isinstance(value, dict):
        return value
    if any(item in identity for item in value.values()):
        return {key: item if item in identity else field for key, item in value.items()}
    return {key: with_fields(item, identity, field) for key, item in value.items()}


def tree_state(root):
    """Every entry under a directory with its content, mode and modification time."""
    entries = {}
    for path in sorted(root.rglob("*")):
        status = path.lstat()
        content = path.read_bytes() if path.is_file() else None
        entries[str(path)] = (content, status.st_mode, status.st_mtime_ns)
    return entries


class DryRunEffectTests(SessionsTestCase):
    """R2-2: a dry run writes scan.json and nothing else, and starts nothing but git."""

    def setUp(self):
        super().setUp()
        self.commit(self.api, "By hand", self.end)
        self.session_in_api = self.saved_session(self.api)

    def assertRefusedUnchanged(self, message):
        """The dry run exits 2 with the message and leaves the state directory as it was."""
        before = directory_entries(self.sandbox.state_home)
        self.assertRefusedWith(self.improve("review", "--dry-run"), message)
        self.assertEqual(directory_entries(self.sandbox.state_home), before)

    def test_given_a_used_loop_with_a_queued_session_when_listed_then_only_scan_json_is_new(self):
        # Given state the loop wrote, a queued session, a loop ref, and an index that git would like to refresh.
        self.commit_at_ref(self.api, "refs/improvement-loop/quarantine/api/api-20261217120000", "A fix", self.end)
        self.assertSucceeded(self.improve("--json"))
        queue = self.sandbox.state / "queue"
        queue.mkdir(exist_ok=True)
        queued = {"session_id": self.session_in_api.session_id, "cwd": str(self.api), "reason": "exit",
                  "transcript_path": str(self.session_in_api.path), "queued_at": self.now.isoformat()}
        (queue / f"{self.session_in_api.session_id}.json").write_text(json.dumps(queued), encoding="utf-8")
        set_mtime(self.api / "README.md", self.ago(minutes=1))
        roots = (self.sandbox.state, self.api, self.claude_dir)
        before = [tree_state(root) for root in roots]
        spawns = self.sandbox.root / "spawns.jsonl"

        # When the environment allows the worker to start, and logs what the command starts.
        listing = self.dry_run(IMPROVEMENT_LOOP_SPAWN="1", PYTHONPATH=str(SPAWN_LOG_HOOK), STUB_SPAWN_LOG=str(spawns),
                               IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command())

        # Then
        self.assertVerdicts(listing, {"control": (self.session_in_api, WOULD_REVIEW)})
        after = [tree_state(root) for root in roots]
        self.assertIsNotNone(after[0].pop(str(self.sandbox.state / "scan.json"), None), "no scan.json was written")
        self.assertEqual(after, before)
        programs = {Path(command[0]).name for command in read_json_lines(spawns)}
        self.assertEqual(programs, {"git"})
        self.assertEqual((self.sandbox.claude_runs(), self.sandbox.gh_calls()), ([], []))

    def test_given_held_locks_or_an_agent_session_when_listed_then_the_result_is_the_same(self):
        # Given
        expected = self.dry_run_result().stdout

        # When / Then
        self.assertEqual(self.dry_run_result(CLAUDECODE="1").stdout, expected)
        for name in ("worker.lock", "state.lock"):
            with self.subTest(held=name), open(self.sandbox.state / name, "a", encoding="utf-8") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertEqual(self.dry_run_result().stdout, expected)

    def test_given_state_or_settings_it_cannot_use_when_listed_then_it_exits_2_and_changes_nothing(self):
        state_file = self.sandbox.state / "state.json"
        self.assertSucceeded(self.improve("--json"))
        document = json.loads(state_file.read_text(encoding="utf-8"))
        config = self.config.read_text(encoding="utf-8")
        for label, (path, content, message) in {
            "newer schema": (state_file, json.dumps({**document, "schema": 99}), NEWER_SCHEMA),
            "damaged state": (state_file, '{"schema": 1, "items"', str(state_file)),
            "damaged settings": (self.config, "repos = [", "config.toml"),
        }.items():
            with self.subTest(case=label):
                # Given
                good = path.read_bytes()
                path.write_text(content, encoding="utf-8")

                # When / Then
                try:
                    self.assertRefusedUnchanged(message)
                finally:
                    path.write_bytes(good)
        self.assertEqual(self.config.read_text(encoding="utf-8"), config)
        self.assertVerdicts(self.dry_run(), {"control": (self.session_in_api, WOULD_REVIEW)})

    def test_given_no_usable_install_time_when_listed_then_it_exits_2_until_improve_has_run(self):
        # Given
        good = self.config.read_text(encoding="utf-8")
        rest = good.partition("\n")[2]
        cases = {"a word": 'installed_at = "soon"\n', "a number": "installed_at = 5\n", "missing": ""}
        for label, line in cases.items():
            with self.subTest(installed_at=label):
                self.config.write_text(line + rest, encoding="utf-8")

                # When / Then
                self.assertRefusedUnchanged(NO_INSTALL_TIME)

        # When the last case, a 0.2.81 configuration, is migrated as the message says.
        self.assertSucceeded(self.improve())

        # Then the session is older than the install time just recorded.
        self.assertVerdicts(self.dry_run(), {"control": (self.session_in_api, BEFORE_INSTALL)})

    def test_given_no_configuration_when_listed_then_it_exits_2_and_creates_nothing(self):
        # Given
        self.config.unlink()

        # When / Then
        self.assertRefusedUnchanged("improvement loop not configured; run install.py (see the guide)")


class UsageTests(SessionsTestCase):
    def test_given_review_without_dry_run_when_not_allowed_then_it_says_why_and_reviews_nothing(self):
        """Release 3's arguments and agent-session refusal, which replace R2-16's (R3-1)."""
        session = self.saved_session(self.api)
        in_agent = ("run improve review in your own terminal; it spends tokens, and agent sessions only preview it "
                    "with --dry-run")
        cases = [((), {"CLAUDECODE": "1"}, in_agent), ((session.session_id,), {"CLAUDECODE": "1"}, in_agent),
                 ((session.short_id,), {"CLAUDECODE": "1"}, in_agent)]
        for argument in ("--auto", "--bogus"):
            unknown = f"improve: unknown argument: {argument}; run improve --help for usage"
            cases += [((argument,), variables, unknown) for variables in ({}, {"CLAUDECODE": "1"})]
        for arguments, variables, expected in cases:
            with self.subTest(arguments=arguments, environment=variables):
                # When
                result = self.improve("review", *arguments, **variables)

                # Then
                self.assertEqual((result.returncode, result.stdout), (2, ""))
                self.assertIn(expected, plain_message(result))
        self.assertEqual(self.sandbox.claude_runs(), [])

    def test_given_an_unknown_argument_with_dry_run_when_run_then_it_is_named(self):
        cases = {("--dry-run", "x"): "x", ("--dry-run", "--auto"): "--auto",
                 ("--dry-run", "--json"): "--json", ("--dry-run", "--bogus"): "--bogus"}
        for arguments, unknown in cases.items():
            with self.subTest(arguments=arguments):
                # When / Then
                self.assertRefusedWith(self.improve("review", *arguments),
                                       f"improve: unknown argument: {unknown}; run `improve --help` for usage")

    def test_given_a_session_before_dry_run_when_run_then_the_pair_is_refused(self):
        """R3-1 allows one argument. The design doesn't settle which of the two the message names."""
        result = self.improve("review", "x", "--dry-run")
        self.assertEqual((result.returncode, result.stdout), (2, ""))
        self.assertRegex(plain_message(result),
                         r"^improve: unknown argument: (x|--dry-run); run improve --help for usage$")


class ClaudeDirectoryTests(SessionsTestCase):
    """R2-4: the hook records the Claude directory a session saw. R3-6: the selector uses only the installer's."""

    def setUp(self):
        super().setUp()
        self.record = self.sandbox.state / "claude_config_dir"
        self.commit(self.api, "By hand", self.end)

    def start_session(self, **env):
        payload = json.dumps({"session_id": "s", "source": "startup", "cwd": str(self.api)})
        result = self.run_command(HOOK_START, stdin=payload, env=self.hook_env(**env))
        self.assertSucceeded(result)
        return result

    def recorded(self):
        return self.record.read_text(encoding="utf-8").removesuffix("\n") if self.record.is_file() else None

    def test_given_each_claude_directory_when_a_session_starts_then_only_an_absolute_one_line_path_is_recorded(self):
        chosen, other = str(self.sandbox.root / "claude é"), str(self.sandbox.root / "other")
        steps = (
            ("relative, with no record", {"CLAUDE_CONFIG_DIR": "claude"}, None),
            ("line break, with no record", {"CLAUDE_CONFIG_DIR": f"{chosen}\n/x"}, None),
            ("absolute", {"CLAUDE_CONFIG_DIR": chosen}, chosen),
            ("relative", {"CLAUDE_CONFIG_DIR": "claude"}, chosen),
            ("line break", {"CLAUDE_CONFIG_DIR": f"{other}\n/x"}, chosen),
            ("ends in a line break", {"CLAUDE_CONFIG_DIR": f"{other}\n"}, chosen),
            ("another absolute one", {"CLAUDE_CONFIG_DIR": other}, other),
            ("unset", {}, ""),
        )
        for label, variables, expected in steps:
            with self.subTest(claude_config_dir=label):
                # When
                self.start_session(**variables)

                # Then
                self.assertEqual(self.recorded(), expected)
                if expected is not None:
                    self.assertEqual(self.record.stat().st_mode & 0o777, 0o600)

    def test_given_a_worker_session_or_no_configuration_when_a_session_starts_then_nothing_is_recorded(self):
        # Given
        variables = {"CLAUDE_CONFIG_DIR": str(self.claude_dir)}

        # When / Then
        self.start_session(IMPROVEMENT_LOOP_WORKER="1", **variables)
        self.assertIsNone(self.recorded())
        self.config.unlink()
        self.start_session(**variables)
        self.assertIsNone(self.recorded())
        self.enable_loop()
        self.start_session(**variables)
        self.assertEqual(self.recorded(), str(self.claude_dir))

    def test_given_a_record_that_cannot_be_written_when_a_session_starts_then_the_message_is_still_printed(self):
        # Given a folder where the file belongs, and a control that can be written.
        write_status(self.sandbox, status_document(status_items(finding=1)))
        message = {"systemMessage": "Improvement loop: 1 finding - run `improve` to see them"}
        self.start_session()
        self.assertEqual(self.recorded(), "")
        self.record.unlink()
        (self.record / "in-the-way").mkdir(parents=True)

        # When
        result = self.start_session(CLAUDE_CONFIG_DIR=str(self.claude_dir))

        # Then
        self.assertEqual(json.loads(result.stdout or "null"), message)

    def test_given_each_record_and_environment_when_listed_then_only_the_installers_record_counts(self):
        """R3-6."""
        # Given one session in each directory, and a hook's record and an environment that each name one.
        directories = {name: self.sandbox.root / name for name in ("installed", "recorded", "environment")}
        directories["home"] = self.claude_dir
        sessions = {name: self.saved_session(self.api, claude_dir=path) for name, path in directories.items()}
        installed = self.sandbox.state / "claude_dir"
        cases = (
            ("no installer's record", None, "home"),
            ("an installed path", f"{directories['installed']}\n", "installed"),
            ("an empty record", "", "home"),
            ("an empty line", "\n", "home"),
        )
        for label, content, expected in cases:
            for hook in (None, f"{directories['recorded']}\n"):
                for variables in ({}, {"CLAUDE_CONFIG_DIR": str(directories["environment"])}):
                    with self.subTest(case=label, hook=hook, environment=variables):
                        for path, text in ((installed, content), (self.record, hook)):
                            path.unlink(missing_ok=True)
                            if text is not None:
                                path.write_text(text, encoding="utf-8")

                        # When / Then
                        self.assertVerdicts(self.dry_run(**variables), {expected: (sessions[expected], WOULD_REVIEW)})

    def test_given_the_hook_recorded_a_directory_when_listed_then_it_is_not_used(self):
        """R3-6: a repo's settings may be able to set the hook's value."""
        # Given
        directory = self.sandbox.root / "claude-work"
        self.saved_session(self.api, claude_dir=directory)
        session = self.saved_session(self.api)
        self.start_session(CLAUDE_CONFIG_DIR=str(directory))
        self.assertEqual(self.recorded(), str(directory))

        # When / Then
        self.assertVerdicts(self.dry_run(), {"in ~/.claude": (session, WOULD_REVIEW)})


if __name__ == "__main__":
    unittest.main()
