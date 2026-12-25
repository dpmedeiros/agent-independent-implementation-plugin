"""Acceptance tests for a review among hostile or broken repos, links and commits (Release 3 of the improvement-loop
redesign).

They run the loop's commands as subprocesses. The requirements are R3-17 to R3-21 in section 14 of
docs/design/improvement-loop-redesign.md; A-n names a row of its "Acceptance for Release 3". The unit halves are in
tests/test_loop_review_units.py.
"""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import (  # noqa: E402
    PLUGIN_ROOT, install_stub_git, patched_command, read_json_lines, run, write_executable,
)
from test_loop_acceptance import (  # noqa: E402
    BRANCH, IMPROVE, PLUGIN, ImproveTestCase, item_document, write_state,
)
from test_loop_items_acceptance import ItemsTestCase  # noqa: E402
from test_loop_review_acceptance import (  # noqa: E402
    BY_HAND, NOTHING_TO_REVIEW, PROCESS_SECONDS, REVIEW, REVIEW_SESSION, ManualReviewTestCase,
)
from test_loop_sessions_acceptance import NO_REPO, WOULD_REVIEW, commit_counts  # noqa: E402

MIB = 1024 * 1024
# How long a command that must not hang gets, and the limit on one git command that these tests set.
ENDS_WITHIN = 25
# The same for a run that reads a configured checkout that hangs, at each load of state and sweep.
ENDS_AFTER_ITS_LOADS = 40
GIT_LIMIT = {"IMPROVEMENT_LOOP_SCAN_TIMEOUT": "1"}
SELECTORS_ENVIRONMENT = {"GIT_ALLOW_PROTOCOL": "none", "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0",
                         "GIT_OPTIONAL_LOCKS": "0"}
REFUSED_LINK = "is a link or not a directory; the loop deletes nothing through it"


def folder_of(call):
    argv = call["argv"]
    return argv[argv.index("-C") + 1] if "-C" in argv else call["cwd"]


def tree(folder):
    """Every entry below a folder by its path: a file's bytes, a link's target, or None for a folder."""
    return {str(path.relative_to(folder)): os.readlink(path) if path.is_symlink() else
            path.read_bytes() if path.is_file() else None for path in sorted(folder.rglob("*"))}


class HungRepoTestCase(ManualReviewTestCase):
    """Repos whose `.git/config` is a FIFO nobody writes to, so that git in them waits for ever."""

    ends_within = ENDS_WITHIN

    def hang(self, repo):
        config = repo / ".git" / "config"
        config.unlink()
        os.mkfifo(config)
        return config

    def open_the_fifo(self, config):
        """Let every git that still waits for the FIFO read an end of file."""
        try:
            os.close(os.open(config, os.O_WRONLY | os.O_NONBLOCK))
        except OSError:
            pass

    def run_within(self, config, *arguments, **env):
        """Run `improve`, which would wait for ever if it ran git in that repo without a limit."""
        process = self.launch(IMPROVE, *arguments, **GIT_LIMIT, **env)
        try:
            process.wait(timeout=self.ends_within)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            self.open_the_fifo(config)
            self.fail(f"the command still ran after {self.ends_within} seconds")
        return self.finish(process)

    def run_path_within(self, config, path, transcript):
        return self.run_within(config, "review", *([transcript.short_id] if path == REVIEW_SESSION else []))


class SessionFolderTests(HungRepoTestCase):
    """A29: git in a folder a transcript names (R3-18)."""

    def stored_projects(self):
        path = self.sandbox.state / "state.json"
        items = json.loads(path.read_text(encoding="utf-8"))["items"].values() if path.exists() else []
        return [session["project"] for item in items for session in item["sessions"]]

    def test_given_a_session_in_a_repo_that_hangs_git_when_reviewed_then_only_the_selector_asks_there(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given a session that also worked in the configured repo, so that `review` selects it. The folder that
                # hangs uses up its git time, so a newer session has the configured repo read (R3-2).
                elsewhere = self.new_repo("elsewhere")
                folders = (elsewhere, self.api) if path == REVIEW else (elsewhere,)
                transcript = self.agent_writes(self.saved_session(*folders), self.noted())
                earlier = [self.agent_writes(self.saved_session(self.api, end=self.ago(hours=2)))] \
                    if path == REVIEW else []
                self.commit(self.api, "By hand", self.ago(minutes=40))
                config = self.hang(elsewhere)
                log = install_stub_git(self.sandbox.bin, self.sandbox.root)

                # When
                result = self.run_path_within(config, path, transcript)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(self.runs(), [each.session_id for each in (*earlier, transcript)], self.worker_log())
                if path != REVIEW:
                    self.assertEqual(self.stored_projects(), ["elsewhere"])
                else:
                    # Which of the two it names isn't settled when git can't say that the first is a repo.
                    (project,) = self.stored_projects()
                    self.assertIn(self.start_line(transcript, project=project), result.stdout.splitlines())
                self.assertIn(f"{transcript.short_id}  note: git didn't answer in 1 seconds in elsewhere; its "
                              "commits weren't read", result.stdout.splitlines())
                there = [call for call in read_json_lines(log) if folder_of(call).startswith(str(elsewhere))]
                self.assertTrue(there, "the selector never asked git there")
                for call in there:
                    given = {name: call["env"].get(name) for name in SELECTORS_ENVIRONMENT}
                    self.assertEqual(given, SELECTORS_ENVIRONMENT, call["argv"])

    def test_given_sessions_in_each_kind_of_folder_when_reviewed_then_an_item_has_the_selections_project(self):
        long = "n" * 100

        def linked_worktree():
            self.git(self.api, "worktree", "add", "-q", "-b", "side", str(self.sandbox.root / "src" / "side"))
            return [self.sandbox.root / "src" / "side"]

        def below(*folders):
            for folder in folders:
                folder.mkdir(parents=True)
            return folders

        cases = {
            "a linked worktree of the configured repo": (linked_worktree, "api"),
            "below another repo's top": (lambda: below(self.new_repo("tools") / "deep" / "er"), "tools"),
            "no repo": (lambda: below(self.sandbox.root / "plain" / "notes"), "notes"),
            "no repo, then a repo": (lambda: [*below(self.sandbox.root / "plain" / "notes"), self.new_repo("tools")],
                                     "tools"),
            "another repo, then the configured one": (lambda: [self.new_repo("tools"), self.api], "tools"),
            "a folder that is gone": (lambda: [self.sandbox.root / "plain" / "gone"], "gone"),
            "a long name": (lambda: below(self.sandbox.root / "plain" / long), long[:80]),
        }
        for name, (make, project) in cases.items():
            with self.in_new_world(name):
                # Given
                transcript = self.agent_writes(self.saved_session(*make()), self.noted())

                # When
                result = self.review(transcript.short_id)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(self.stored_projects(), [project], self.worker_log())
                self.assertIn(self.start_line(transcript, project=project), result.stdout.splitlines())


class SessionShareTests(HungRepoTestCase):
    """A29: all of one session's git shares one time limit, so it can't use up the selection's (R3-2)."""

    LIMITS = {**GIT_LIMIT, "IMPROVEMENT_LOOP_SELECT_TIMEOUT": "10"}
    ELSEWHERE = "note: git didn't answer in 1 seconds in {}; its commits weren't read"
    UNREAD = "note: git didn't answer in 1 seconds for {}; its commits weren't read"

    def plain_repos(self, prefix, count):
        """Repos, each with one old commit, that git answers in."""
        first = self.sandbox.root / "src" / f"{prefix}-00"
        self.git(self.sandbox.root, "init", "-q", "-b", "main", str(first))
        self.commit(first, "Start", self.ago(days=60))
        repos = [first, *(first.with_name(f"{prefix}-{number:02d}") for number in range(1, count))]
        for repo in repos[1:]:
            shutil.copytree(first, repo)
        return repos

    def hung_repos(self, count):
        """Repos in which every git command hangs."""
        repos = self.plain_repos("hung", count)
        for repo in repos:
            self.addCleanup(self.open_the_fifo, self.hang(repo))
        return repos

    def worktrees_of_a_repo_whose_log_hangs(self, count):
        """A repo in which only `git log` hangs, and a worktree of it for each of `count` sessions."""
        repo, = self.plain_repos("shared", 1)
        worktrees = [self.sandbox.root / "src" / f"shared-tree-{number:02d}" for number in range(count)]
        for worktree in worktrees:
            self.git(repo, "worktree", "add", "-q", "--detach", str(worktree))
        packed_refs = repo / ".git" / "packed-refs"
        os.mkfifo(packed_refs)
        self.addCleanup(self.open_the_fifo, packed_refs)
        return repo, worktrees

    def user_commit(self, repo):
        self.commit(repo, "By hand", self.ago(minutes=40))

    def git_log(self):
        return install_stub_git(self.sandbox.bin, self.sandbox.root)

    def asked_in(self, log, repos):
        """The git commands the run started in these repos."""
        names = {str(repo) for repo in repos}
        return [call["argv"] for call in read_json_lines(log) if folder_of(call) in names]

    def many_hung_folders(self):
        """The newest session names 40 folders that hang, and an older one has a user commit in the configured repo."""
        hung = self.hung_repos(40)
        self.user_commit(self.api)
        return hung, self.saved_session(*hung), self.agent_writes(self.saved_session(self.api, end=self.ago(hours=4)))

    def test_given_40_hung_folders_in_one_session_when_listed_then_each_has_its_note_and_the_next_is_judged(self):
        # Given
        hung, stuck, healthy = self.many_hung_folders()
        log = self.git_log()

        # When
        listing = self.dry_run(**self.LIMITS)

        # Then
        self.assertVerdicts(listing, {"stuck": (stuck, NO_REPO), "healthy": (healthy, WOULD_REVIEW)})
        self.assertEqual(self.details(listing, stuck), [self.ELSEWHERE.format(repo.name) for repo in hung])
        self.assertEqual(self.details(listing, healthy), [commit_counts("api", user=1)])
        self.assertEqual(listing.closing, [])

        # And the first folder used up the session's time, so git was asked in no other.
        self.assertEqual(len(self.asked_in(log, hung)), 1)

    def test_given_40_hung_folders_in_one_session_when_the_timer_runs_then_the_other_session_is_reviewed(self):
        # Given
        self.turn_timer_on()
        _, _, healthy = self.many_hung_folders()

        # When
        result = self.review("--auto", **self.LIMITS)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.runs(), [healthy.session_id], self.worker_log())
        state = json.loads((self.sandbox.state / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["last_run"]["not_read"], 0)

    def test_given_a_hung_first_folder_when_another_session_needs_the_rest_then_the_hung_one_is_asked_once(self):
        # Given a session whose first folder hangs, before the configured repo and another one, and an older session in
        # the same three.
        hung, = self.hung_repos(1)
        other = self.new_repo("other")
        for repo in (self.api, other):
            self.user_commit(repo)
        first = self.saved_session(hung, self.api, other)
        second = self.saved_session(self.api, other, hung, end=self.ago(hours=4))
        log = self.git_log()

        # When
        listing = self.dry_run(**GIT_LIMIT)

        # Then the first has the configured repo's counts, which cost it no time, and a note for the folder that hung
        # and the one it had no time to ask.
        self.assertEqual(listing.sessions[first.short_id].verdict, WOULD_REVIEW)
        self.assertCountEqual(self.details(listing, first), [
            self.ELSEWHERE.format(hung.name), self.ELSEWHERE.format("other"), commit_counts("api", user=1)])

        # And the second has the two repos read, which the first never asked, and the hung folder isn't asked again.
        self.assertEqual(listing.sessions[second.short_id].verdict, WOULD_REVIEW)
        self.assertCountEqual(self.details(listing, second), [
            commit_counts("api", user=1), commit_counts("other (not configured)", user=1),
            self.ELSEWHERE.format(hung.name)])
        self.assertEqual(len(self.asked_in(log, [hung])), 1)

    def test_given_a_hung_first_folder_then_the_configured_repo_when_listed_then_the_session_is_still_reviewed(self):
        # Given
        hung, = self.hung_repos(1)
        self.user_commit(self.api)
        session = self.saved_session(hung, self.api)
        log = self.git_log()

        # When
        listing = self.dry_run(**self.LIMITS)

        # Then the configured repo's counts are there, and only the hung folder has a note.
        self.assertEqual(listing.sessions[session.short_id].verdict, WOULD_REVIEW)
        self.assertCountEqual(self.details(listing, session),
                              [self.ELSEWHERE.format(hung.name), commit_counts("api", user=1)])
        self.assertEqual(len(self.asked_in(log, [hung])), 1)

    def test_given_one_hung_folder_in_40_sessions_when_listed_then_it_is_asked_once_and_an_older_one_is_judged(self):
        # Given 40 sessions that each first ask git in a repo of their own and then name the folder, and an older one
        # in the configured repo, which the 10 seconds can't reach if each of the 40 waits for the folder.
        hung, = self.hung_repos(1)
        sessions = [self.saved_session(own, hung) for own in self.plain_repos("own", 40)]
        self.user_commit(self.api)
        healthy = self.saved_session(self.api, end=self.ago(hours=4))
        log = self.git_log()

        # When
        listing = self.dry_run(**self.LIMITS)

        # Then the folder was asked once, and the older session was judged.
        self.assertEqual(len(self.asked_in(log, [hung])), 1)
        self.assertEqual(listing.sessions[healthy.short_id].verdict, WOULD_REVIEW)
        self.assertEqual(self.details(listing, healthy), [commit_counts("api", user=1)])
        self.assertEqual(listing.closing, [])

        # And every session that names the folder says it didn't answer.
        for session in sessions:
            self.assertIn(self.ELSEWHERE.format(hung.name), self.details(listing, session))

    def test_given_a_hung_log_in_40_worktrees_when_listed_then_the_repo_is_asked_once_and_an_older_one_is_judged(self):
        # Given 40 sessions that each work in a worktree of their own of one repo, and an older one in the configured
        # repo.
        repo, worktrees = self.worktrees_of_a_repo_whose_log_hangs(40)
        for worktree in worktrees:
            self.saved_session(worktree)
        self.user_commit(self.api)
        healthy = self.saved_session(self.api, end=self.ago(hours=4))
        log = self.git_log()

        # When
        listing = self.dry_run(**self.LIMITS)

        # Then the hanging command ran once, whichever worktree asked.
        asked = self.asked_in(log, [repo, *worktrees])
        self.assertEqual(len([argv for argv in asked if "log" in argv]), 1)
        self.assertEqual(listing.sessions[healthy.short_id].verdict, WOULD_REVIEW)
        self.assertEqual(self.details(listing, healthy), [commit_counts("api", user=1)])
        self.assertEqual(listing.closing, [])

    def test_given_a_repo_already_read_when_a_session_has_used_up_its_time_then_it_still_has_the_answer(self):
        # Given
        hung, = self.hung_repos(1)
        self.user_commit(self.api)
        self.saved_session(self.api)
        later = self.saved_session(hung, self.api, end=self.ago(hours=4))

        # When
        listing = self.dry_run(**GIT_LIMIT)

        # Then
        self.assertEqual(listing.sessions[later.short_id].verdict, WOULD_REVIEW)
        self.assertCountEqual(self.details(listing, later),
                              [commit_counts("api", user=1), self.ELSEWHERE.format(hung.name)])

    def test_given_a_transcript_that_changes_once_a_configured_repo_is_asked_when_listed_then_the_new_one_is_read(self):
        """R3-2: the configured repos are identified before any transcript is read."""
        # Given a transcript that gains the configured repo's folder when git first says which repo that is.
        self.user_commit(self.api)
        transcript = self.saved_session(self.sandbox.root / "gone")
        changed = self.saved_session(self.api, session_id=transcript.session_id, claude_dir=self.sandbox.root / "new")
        install_stub_git(self.sandbox.bin, self.sandbox.root, {
            "words": ["--git-common-dir"], "folder": str(self.api), "once": str(self.sandbox.root / "asked"),
            "run": [shutil.which("cp"), "-p", str(changed.path), str(transcript.path)]})

        # When / Then
        self.assertVerdicts(self.dry_run(), {"changed": (transcript, WOULD_REVIEW)})


class ConfiguredCheckoutTests(HungRepoTestCase):
    """A29: git in a configured checkout that hangs or prints too much (R3-19)."""

    ends_within = ENDS_AFTER_ITS_LOADS
    HUNG = "git config ran out of time after 1 second"

    def two_configured_repos(self, name):
        repo = self.new_repo(name)
        self.configure(self.api, repo)
        return repo

    def two_sessions(self):
        """Two sessions that qualify, the one reviewed first first on every path."""
        first, second = (self.agent_writes(self.saved_session(self.api, end=self.ago(hours=hours)))
                         for hours in (3, 4))
        self.commit(self.api, "By hand", self.ago(minutes=40))
        return first, second

    def notes_of(self, result, transcript):
        start = f"{transcript.short_id}  note: "
        return [line.removeprefix(start) for line in result.stdout.splitlines() if line.startswith(start)]

    def assertLeftOut(self, result, repo, reason, transcripts):
        """Every session was reviewed with the other repo, and the log and the notes say why this one is missing."""
        self.assertSucceeded(result)
        self.assertEqual(self.runs(), [transcript.session_id for transcript in transcripts], self.worker_log())
        self.assertEqual([[Path(clone).name for clone in each["repos"]] for each in self.inputs()],
                         [["api"]] * len(transcripts))
        self.assertIn(f"skipping {repo}: {reason}", self.worker_log())
        for transcript in transcripts:
            self.assertIn(f"{repo.name} wasn't available to the review: {reason}", self.notes_of(result, transcript))

    def test_given_a_configured_checkout_that_hangs_git_when_reviewed_then_each_review_goes_on_without_it(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                hung = self.two_configured_repos("hung")
                sessions = self.two_sessions()
                reviewed = sessions[:1] if path == REVIEW_SESSION else sessions
                config = self.hang(hung)
                log = install_stub_git(self.sandbox.bin, self.sandbox.root)

                # When
                result = self.run_path_within(config, path, reviewed[0])

                # Then
                self.assertLeftOut(result, hung, self.HUNG, reviewed)
                self.assertIn(f"can't read hung ({hung}); its items stay as last seen", self.worker_log())

                # And preparing the clones asked git there once, for the first review only.
                there = [call["argv"] for call in read_json_lines(log) if folder_of(call) == str(hung)]
                self.assertEqual(len([argv for argv in there if "user.name" in argv]), 1, there)
                self.assertEqual([argv for argv in there if "fetch" in argv], [])

    def test_given_a_configured_checkout_that_hangs_git_when_state_is_loaded_then_it_is_listed_as_unreadable(self):
        # Given
        hung = self.two_configured_repos("hung")
        transcript = self.saved_session(self.api)
        write_state(self.sandbox, item_document(1, repo="api"), item_document(2, repo="hung"))
        config = self.hang(hung)
        unread = f"can't read hung ({hung}); its items stay as last seen"

        for arguments in ((), ("review", "--dry-run"), ("show", "1"), ("dismiss", "1")):
            with self.subTest(command=arguments):
                (self.sandbox.state / "logs" / "worker.log").unlink(missing_ok=True)

                # When
                result = self.run_within(config, *arguments)

                # Then
                self.assertSucceeded(result)
                if "--dry-run" not in arguments:  # It loads no state (R2-2).
                    self.assertIn(unread, self.worker_log())
                if not arguments:
                    self.assertIn("can't read hung; their items are shown as last seen", result.stdout.splitlines())
                    self.assertIn("#2", result.stdout)
                if arguments == ("review", "--dry-run"):
                    self.assertIn(transcript.short_id, result.stdout)

    def test_given_a_checkout_whose_settings_print_too_much_when_reviewed_then_the_review_goes_on_without_it(self):
        reason = "git config printed more than 64 MiB"
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                loud = self.two_configured_repos("loud")
                other, transcript = self.two_sessions()
                if path == REVIEW:
                    other.path.unlink()
                else:
                    transcript = other
                install_stub_git(self.sandbox.bin, self.sandbox.root,
                                 {"words": ["user.name"], "folder": str(loud), "stderr_bytes": 65 * MIB})

                # When
                result = self.run_path(path, transcript)

                # Then
                self.assertLeftOut(result, loud, reason, [transcript])


class HostileCloneTests(ManualReviewTestCase):
    """R4-A46: what an agent leaves in its clone's `.git` decides nothing but which fix is imported (K17 of Release
    4.3). The kinds of file are in tests/test_loop_review_units.py."""

    def reviewed_after(self, change, **env):
        """Review a session whose agent made a fix and then changed its clone with `change(.git, branch)`. Return the
        fix's branch and commit."""
        transcript = self.session_with_work()
        branch = self.agent_makes_a_fix(transcript)
        process, release = self.start_gated(IMPROVE, "review", on=transcript, **env)
        (clone,) = self.sandbox.claude_runs()[0]["clones"]
        tip = self.git(clone, "rev-parse", branch)
        change(Path(clone) / ".git", branch)
        release()
        self.assertSucceeded(self.finish(process))
        self.assertEqual(self.runs(), [transcript.session_id], self.worker_log())
        self.assertCleanedUp()
        return branch, tip

    def kept(self, branch):
        return fixtures.refs_under(self.sandbox, "api", fixtures.QUARANTINE).get(fixtures.quarantine_ref("api", branch))

    def test_given_a_clone_whose_settings_git_refuses_when_reviewed_then_the_fix_is_kept(self):
        """No git runs in the clone once its agent has ended, so none of its settings applies."""
        def refuse(dot_git, _branch):
            with open(dot_git / "config", "a", encoding="utf-8") as config:
                config.write("[core]\n\trepositoryFormatVersion = 99\n\tcompression = none\n\tbare = neither\n")

        branch, tip = self.reviewed_after(refuse)
        self.assertEqual(self.kept(branch), tip, self.worker_log())

    def test_given_a_ref_that_leads_elsewhere_when_reviewed_then_no_fix_is_kept_and_the_log_says_so(self):
        def link(dot_git, branch):
            path = dot_git / "refs" / "heads" / branch
            path.rename(dot_git / "elsewhere")
            path.symlink_to(dot_git / "elsewhere")

        def point(dot_git, branch):
            (dot_git / "refs" / "heads" / branch).write_text("ref: refs/remotes/origin/main\n", encoding="utf-8")

        for name, change in {"a link": link, "a symbolic ref": point}.items():
            with self.in_new_world(name):
                branch, _tip = self.reviewed_after(change)
                self.assertIsNone(self.kept(branch))
                self.assertIn(f"could not import {branch} into {self.api}: the branch can't be read\n",
                              self.worker_log())

    def test_given_a_state_path_with_a_colon_when_reviewed_then_the_fix_is_kept(self):
        # Given
        state_home = self.sandbox.root / "sta:te"
        self.sandbox.state_home.rename(state_home)
        self.sandbox.state_home, self.sandbox.state = state_home, state_home / self.sandbox.state.name

        # When / Then
        branch, tip = self.reviewed_after(lambda *_: None)
        self.assertEqual(self.kept(branch), tip, self.worker_log())


class LinkedNoteFileTests(ManualReviewTestCase):
    """R4-A81: notes.jsonl and starts.jsonl are regular files, or no review starts (K22 of Release 4.3)."""

    FILES = ("notes.jsonl", "starts.jsonl")
    WAITS = 15

    def put(self, kind, path):
        """Put this kind of entry at the path. Return the file a link leads to, or None."""
        target = self.sandbox.root / "theirs.jsonl"
        if kind == "fifo":
            os.mkfifo(path)
        elif kind == "folder":
            path.mkdir()
        else:
            if kind == "link":
                target.write_text("Theirs.\n", encoding="utf-8")
            path.symlink_to(target)
            return target
        return None

    def run_out(self, path, transcript):
        """Run the command and return its result; it must end by itself."""
        process = self.launch(IMPROVE, "review", *([transcript.short_id] if path == REVIEW_SESSION else []))
        try:
            process.wait(timeout=self.WAITS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=PROCESS_SECONDS)
            self.fail(f"the command still ran after {self.WAITS} seconds")
        return self.finish(process)

    def assertRefused(self, command, name, kind):
        # Given
        transcript = self.agent_writes(self.session_with_work())
        path = self.sandbox.state / name
        target = self.put(kind, path)

        # When
        result = self.run_out(command, transcript)

        # Then the run ends before any session, and the entry and what it leads to are as they were
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"improve: {path} is a link or not a regular file; move the file back",
                      result.stderr.splitlines())
        self.assertEqual(self.runs(), [])
        self.assertFalse(path.is_file() and not path.is_symlink())
        if kind == "link":
            self.assertEqual(target.read_text(encoding="utf-8"), "Theirs.\n")
        elif target:
            self.assertFalse(target.exists(), "a file was made through the link")

    def test_given_a_link_or_another_kind_of_file_in_place_of_one_when_reviewed_then_no_agent_starts(self):
        for name in self.FILES:
            for kind in ("link", "dangling link", "folder"):
                with self.in_new_world(name, kind):
                    self.assertRefused(REVIEW, name, kind)

    def test_given_a_fifo_in_place_of_one_when_reviewed_then_the_run_ends_and_no_agent_starts(self):
        for name in self.FILES:
            with self.in_new_world(name):
                self.assertRefused(REVIEW, name, "fifo")

    def test_given_a_linked_file_when_one_session_is_named_then_no_agent_starts(self):
        for name in self.FILES:
            with self.in_new_world(name):
                self.assertRefused(REVIEW_SESSION, name, "link")

    @unittest.skipIf(os.geteuid() == 0, "root can read any file")
    def test_given_a_file_that_can_only_be_written_when_reviewed_then_the_run_ends_and_no_agent_starts(self):
        for name in self.FILES:
            for command in (REVIEW, REVIEW_SESSION):
                with self.in_new_world(name, command):
                    # Given
                    transcript = self.agent_writes(self.session_with_work())
                    path = self.sandbox.state / name
                    path.touch()
                    path.chmod(0o200)

                    # When
                    result = self.run_out(command, transcript)

                    # Then
                    self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                    self.assertIn(f"improve: {path} can't be read", result.stderr.splitlines())
                    self.assertEqual(self.runs(), [])


class LinkedDirectoryTests(ManualReviewTestCase):
    """A31: logs/."""

    def link_logs_to_theirs(self):
        """Replace logs/ with a link to a folder of the user's that holds what it held."""
        theirs = self.sandbox.root / "theirs"
        folder = self.sandbox.state / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        folder.rename(theirs)
        folder.symlink_to(theirs, target_is_directory=True)
        return theirs

    def test_given_a_linked_logs_folder_when_reviewed_then_it_is_only_added_to(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                transcript = self.agent_writes(self.session_with_work())
                theirs = self.link_logs_to_theirs()
                old = self.ago(days=15).timestamp()
                kept = {"old.log": b"mine", "worker.log.1": b"mine too", "worker.log": b"n" * (2 * MIB)}
                for name, content in kept.items():
                    (theirs / name).write_bytes(content)
                    os.utime(theirs / name, (old, old))

                # When
                self.assertSucceeded(self.run_path(path, transcript))

                # Then
                self.assertEqual(self.runs(), [transcript.session_id])
                found = {name: (theirs / name).read_bytes() if (theirs / name).exists() else b"" for name in kept}
                self.assertEqual({name: found[name][:len(content)] == content for name, content in kept.items()},
                                 dict.fromkeys(kept, True))
                self.assertTrue((theirs / f"{transcript.session_id}.log").is_file(), "the run's log isn't there")


class LinkedShipFolderTests(ImproveTestCase):
    """A31: ship-tmp/."""

    def test_given_a_linked_ship_folder_when_shipped_then_it_stops_and_leaves_the_target_alone(self):
        # Given a folder of the user's with names that ship's own leftovers have.
        sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, {fixtures.GUIDE_PATH: "Clearer\n"})
        theirs = self.sandbox.root / "theirs"
        for name in ("left-behind-1", "run-1"):
            (theirs / name).mkdir(parents=True)
            (theirs / name / "mine.txt").write_text("mine", encoding="utf-8")
        area = self.sandbox.state / "ship-tmp"
        area.symlink_to(theirs, target_is_directory=True)
        before = tree(theirs)

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"improve: {area.parent.resolve() / area.name} {REFUSED_LINK}",
                      (result.stdout + result.stderr).splitlines())
        self.assertEqual(tree(theirs), before)
        self.assertTrue(area.is_symlink())
        self.assertNotShipped(sha=sha)


class LinkedRunsTests(ManualReviewTestCase):
    """A21."""

    def test_given_a_linked_runs_folder_when_reviewing_again_then_the_loops_own_run_is_never_selected(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given a run in a folder outside the state directory, and later work in the repo it read.
                outside = self.sandbox.root / "other-disk" / "runs"
                outside.mkdir(parents=True)
                (self.sandbox.state / "runs").symlink_to(outside, target_is_directory=True)
                transcript = self.agent_writes(self.session_with_work())
                self.assertSucceeded(self.run_path(path, transcript, STUB_CLAUDE_TRANSCRIPT="1"))
                written = Path(f"{self.sandbox.claude_record}.transcripts")
                (own,) = map(Path, written.read_text(encoding="utf-8").splitlines())
                self.assertIn(str(outside.resolve()), own.read_text(encoding="utf-8").splitlines()[0])
                self.commit(self.api, "Later", self.ago(minutes=1))

                # When
                preview, every, named = self.dry_run(), self.review(), self.review(own.stem[:8])

                # Then
                self.assertNotIn(own.stem[:8], preview.sessions)
                self.assertIn("1 of the loop's own runs isn't listed.", preview.closing)
                self.assertPrinted(every, NOTHING_TO_REVIEW)
                self.assertRefusedWith(named, f"improve: session {own.stem[:8]} is one of the loop's own runs")
                self.assertEqual(self.runs(), [transcript.session_id])


# Hooks defined in git's configuration


HOOKS = {"lint": ("pre-commit", "post-commit"), "refs": ("reference-transaction",), "out": ("post-checkout",),
         "again": ("post-rewrite",), "send": ("pre-push",)}


def plant_hooks(sandbox, *checkouts):
    """Define hooks in the user's global configuration and in the checkouts', and return the file they write to.

    A hook leaves its mark only for the loop's own git: not for the agent's, which has IMPROVEMENT_LOOP_WORKER, nor in
    the bare repositories that stand for GitHub, where a local push's other side and gh work (R3-17)."""
    marks = sandbox.root / "hook-marks"
    remotes = "|".join(f"{shlex.quote(str(form))}/*" for form in (sandbox.remotes, sandbox.remotes.resolve()))
    for scope in ("global", *checkouts):
        where = ("--global",) if scope == "global" else ()
        repo = checkouts[0] if scope == "global" else scope
        for name, events in HOOKS.items():
            label = f"{name} of {'the user' if scope == 'global' else scope.name}"
            script = sandbox.root / f"hook-{label.replace(' ', '-')}"
            write_executable(script, f"""#!/bin/sh
[ -z "$IMPROVEMENT_LOOP_WORKER" ] || exit 0
for where in "$PWD" "$GIT_DIR"; do
    case "$where" in {remotes}) exit 0;; esac
done
echo {shlex.quote(label)} >> {shlex.quote(str(marks))}
""")
            named = name if scope == "global" else f"{name}-{scope.name}"
            fixtures.git(sandbox, repo, "config", *where, f"hook.{named}.command", str(script))
            for event in events:
                fixtures.git(sandbox, repo, "config", *where, "--add", f"hook.{named}.event", event)
    for checkout in checkouts:
        # What a repo may set to turn its hooks back on.
        for key in (f"hook.lint-{checkout.name}.enabled", "hook.lint.enabled", "hook.pre-commit.enabled",
                    "hook.reference-transaction.enabled"):
            fixtures.git(sandbox, checkout, "config", key, "true")
    return marks


class ConfiguredHookMixin:
    """Needs a git that runs hooks defined in its configuration, which an older one doesn't."""

    def plant(self, *checkouts):
        marks = plant_hooks(self.sandbox, *checkouts)
        fixtures.git(self.sandbox, checkouts[0], "update-ref", "refs/heads/hook-check", "HEAD")
        if not marks.exists():
            self.skipTest("this git doesn't run hooks defined in its configuration")
        fixtures.git(self.sandbox, checkouts[0], "update-ref", "-d", "refs/heads/hook-check")
        marks.unlink()
        self.marks = marks

    def assertNoHookRan(self):
        found = self.marks.read_text(encoding="utf-8").splitlines() if self.marks.exists() else []
        self.assertEqual(sorted(set(found)), [])


class ReviewHookTests(ConfiguredHookMixin, ManualReviewTestCase):
    """A28: a review with a fix, which clones, imports, checks and stores refs."""

    def test_given_hooks_in_the_configuration_when_a_fix_is_reviewed_and_listed_then_none_runs(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                transcript = self.session_with_work()
                branch = self.agent_makes_a_fix(transcript)
                self.plant(self.api)

                # When
                result = self.run_path(path, transcript)
                listed = self.improve()

                # Then
                self.assertSucceeded(result)
                self.assertSucceeded(listed)
                self.assertIsNotNone(fixtures.quarantine_sha(self.sandbox, "api", branch), "no fix was staged")
                self.assertNoHookRan()


class ShipHookTests(ConfiguredHookMixin, ItemsTestCase):
    """A28: the listing's checks and ship."""

    def test_given_hooks_in_the_configuration_when_a_fix_is_listed_shipped_and_cleaned_up_then_none_runs(self):
        # Given a branch behind origin/main, which ship rebases.
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, {fixtures.GUIDE_PATH: "Clearer\n"})
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, {"docs/other.md": "Other.\n"})
        self.plant(self.repo, self.marketplace)

        # When / Then
        self.assertEqual(self.only_listed_item()["reason"], "ready-to-ship")
        self.assertNoHookRan()
        self.assertSucceeded(self.improve("ship"))
        self.assertEqual([each["state"] for each in self.sandbox.prs()], ["MERGED"])
        self.assertNoHookRan()


# Checks of a commit that is too large


# Smaller limits for a command run with loop_sandbox.patched_command.
SMALL_LIMITS = {"loop.checks.COMMAND_BYTES": 2 * MIB, "loop.checks.FIX_BYTES": 3 * MIB}
LOUD_LOG = {"words": ["log"], "stderr_bytes": 2 * MIB + 1}
PRINTED_TOO_MUCH = "git printed more than 2 MiB"
LIMITED_START = f"""
import os, resource, sys
soft, hard = resource.getrlimit(resource.RLIMIT_DATA)
resource.setrlimit(resource.RLIMIT_DATA, ({300 * MIB}, hard))
os.execv(sys.executable, [sys.executable, *sys.argv[1:]])
"""


class LargeFixReviewTests(ManualReviewTestCase):
    """A30: a fix that is too large to check, in a review (R3-20)."""

    def patched(self, path, transcript, **env):
        """run_path with the small limits."""
        words = [transcript.short_id] if path == REVIEW_SESSION else []
        return run(patched_command(SMALL_LIMITS, IMPROVE, "review", *words),
                   env=self.sandbox.env(**self.agent_environment(**env)), cwd=self.sandbox.root)

    def assertTooLarge(self, text):
        """The only item is blocked, says why, and keeps its fix."""
        listing = self.improve("--json")
        self.assertSucceeded(listing)
        (item,) = json.loads(listing.stdout)["items"]
        self.assertEqual((item["state"], item["reason"]), ("blocked", "too-large"))
        shown = self.improve("show", str(item["id"]))
        self.assertSucceeded(shown)
        self.assertIn("too large to check", shown.stdout)
        self.assertIn(text, shown.stdout)

    def test_given_a_fix_git_prints_too_much_for_when_reviewed_then_its_item_is_blocked(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                transcript = self.session_with_work()
                branch = self.agent_makes_a_fix(transcript)
                install_stub_git(self.sandbox.bin, self.sandbox.root, LOUD_LOG)

                # When
                result = self.patched(path, transcript)

                # Then
                self.assertSucceeded(result)
                self.assertIsNotNone(fixtures.quarantine_sha(self.sandbox, "api", branch), "no fix was staged")
                self.assertTooLarge(PRINTED_TOO_MUCH)

    def test_given_a_commit_with_a_70_mib_message_when_reviewed_then_its_item_is_blocked(self):
        # Given
        transcript = self.session_with_work()
        self.agent_makes_a_fix(transcript)
        self.agent_commits[-1]["message_mib"] = 70
        # On Linux, the loop gets 300 MiB of memory at first, so that a version without the limits fails here instead
        # of taking what the commit asks for. git_within sets its own limit for git.
        start = [sys.executable, "-c", LIMITED_START] if sys.platform.startswith("linux") else [sys.executable]

        # When
        run([*start, str(PLUGIN_ROOT / IMPROVE), "review"], env=self.sandbox.env(**self.agent_environment()),
            cwd=self.sandbox.root)

        # Then
        self.assertEqual(self.runs(), [transcript.session_id])
        path = self.sandbox.state / "state.json"
        items = list(json.loads(path.read_text(encoding="utf-8"))["items"].values())
        self.assertEqual([(item["state"], (item["change"]["check"] or {}).get("status"),
                           (item["change"]["check"] or {}).get("detail")) for item in items],
                         [("blocked", "too-large", "git printed more than 64 MiB")])


class LargeFixShipTests(ItemsTestCase):
    """A30: a fix that is too large to check, in the listing and in ship."""

    def setUp(self):
        super().setUp()
        self.sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, {fixtures.GUIDE_PATH: "Clearer\n"})

    def patched(self, *arguments):
        return run(patched_command(SMALL_LIMITS, IMPROVE, *arguments), env=self.sandbox.env(),
                   cwd=self.sandbox.root, timeout=120)

    def git_that(self, *rules):
        install_stub_git(self.sandbox.bin, self.sandbox.root, *rules)

    def assertStopped(self, result, text):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"the checks stopped: {text}", result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stdout + result.stderr)

    def test_given_a_fix_that_passes_a_limit_when_listed_then_it_is_blocked_and_not_checked_again(self):
        # Given
        self.git_that(LOUD_LOG)

        # When
        self.assertSucceeded(self.patched())

        # Then, also once git prints less.
        self.git_that()
        self.assertItem(self.only_listed_item(), state="blocked", reason="too-large")
        shown = self.improve("show", "1")
        self.assertIn("too large to check", shown.stdout)
        self.assertIn(PRINTED_TOO_MUCH, shown.stdout)

        # And it doesn't ship.
        self.git_that(LOUD_LOG)
        self.assertStopped(self.patched("ship"), PRINTED_TOO_MUCH)
        self.assertNotShipped(sha=self.sha)

    def test_given_a_ready_fix_that_passes_a_limit_when_shipped_then_nothing_leaves_the_machine(self):
        # Given
        self.assertEqual(self.only_listed_item()["reason"], "ready-to-ship")
        self.git_that(LOUD_LOG)

        # When
        result = self.patched("ship")

        # Then
        self.assertStopped(result, PRINTED_TOO_MUCH)
        self.assertNotShipped(sha=self.sha)

    def test_given_checks_that_pass_the_fixs_limit_together_when_shipped_then_nothing_leaves_the_machine(self):
        """One ship of a branch has one budget: no single check here prints 3 MiB."""
        # Given
        self.assertEqual(self.only_listed_item()["reason"], "ready-to-ship")
        self.git_that({"words": ["log"], "stderr_bytes": 1900000}, {"words": ["--name-status"], "stderr_bytes": 700000})

        # When
        result = self.patched("ship")

        # Then
        self.assertStopped(result, "the checks read more than 3 MiB from git")
        self.assertNotShipped(sha=self.sha)

    def test_given_a_pushed_fix_without_a_pull_request_when_its_checks_stop_then_none_is_opened(self):
        # Given what an earlier ship pushed before it was cut short.
        fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        self.improve()
        self.git_that(LOUD_LOG)

        # When
        result = self.patched("ship")

        # Then
        self.assertStopped(result, PRINTED_TOO_MUCH)
        self.assertEqual(self.sandbox.prs(), [])


if __name__ == "__main__":
    unittest.main()
