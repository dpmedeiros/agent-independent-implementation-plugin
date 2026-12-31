"""Black-box regressions for the improvement loop when something goes wrong part way: a note that can't be applied, refs
git refuses to change, a dismissal in the middle of a ship, one bad repo or ref, and state files nobody can use.

They run the loop's commands as subprocesses, like tests/test_loop_items_acceptance.py. R1-n names a
choice in section 14 of docs/design/improvement-loop-redesign.md; C and R4-A numbers are rules and acceptance cases of
Release 4.1 in docs/design/improvement-loop-release-4.md.
"""

from contextlib import contextmanager
import fcntl
import itertools
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, REAL_GIT, read_json_lines, write_executable  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, EARLIER_SESSION, HOOK_START, IMPROVE, PLUGIN, calls_named, item_document, lock_is_free, loop_branch,
    session_entry, session_id, status_document, status_items, stop_process, wait_until, write_state, write_status,
)
from test_loop_items_acceptance import (  # noqa: E402
    AGENT_CHANGE, FOUND_OUTSIDE, OTHER_PLUGIN, REFUSED, S1, S2, S3, ReviewTestCase, commit, finding, fix_key,
)

UNREACHABLE_PATH_HOOK = Path(__file__).resolve().parent / "loop_acceptance_support" / "unreachable_path"
CLEAN = {"verdict": "clean"}
# The committer time git prints as 9999-12-31T23:59:59-12:00, which has no UTC equivalent Python can hold.
UNCONVERTIBLE_DATE = {"GIT_COMMITTER_DATE": "@253402343999 -1200"}
# Git allows U+2028 in a ref name; str.splitlines() ends a line there.
LINE_SEPARATOR_BRANCH = f"{loop_branch(PLUGIN, 9)}a\u2028b"
BREAK_FILE = "import sys; open(sys.argv[1], 'w').write('{\"broken')"
DROP_ITEM_STATE = (
    "import json, sys; path = sys.argv[1]; document = json.load(open(path)); del document['items']['1']['state']; "
    "json.dump(document, open(path, 'w'))"
)
# Dismisses item 1 at the last moment ship holds the run lock, after its last sweep.
SHIP_DISMISSED_BEFORE_THE_LOCK_IS_FREE = """
import subprocess, sys
plugin_root, improve_script = sys.argv[1:]
sys.path.insert(0, plugin_root)
sys.dont_write_bytecode = True
from loop import common, improve
release, dismissed = common.release_worker_lock, []

def dismiss_then_release(lock):
    if not dismissed:
        dismissed.append(subprocess.run([sys.executable, improve_script, "dismiss", "1"], check=True))
    release(lock)

common.release_worker_lock = dismiss_then_release
sys.exit(improve.main(["ship"]))
"""


class RecoveryTestCase(ReviewTestCase):

    def sessions_run(self):
        return [entry["session"] for entry in self.sandbox.claude_runs()]

    def noted_sessions(self):
        return [note["session"] for note in read_json_lines(self.sandbox.state / "notes.jsonl")]

    def assertReviewRefused(self, result, message, ran=(), code=2):
        """`improve review` said this and exited, and no session but these had an agent or a note."""
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertIn(message, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual((self.sessions_run(), self.noted_sessions()), (list(ran), list(ran)))

    def ref(self, branch, name=PLUGIN):
        return fixtures.quarantine_ref(name, branch)

    def lock_ref(self, branch):
        """Make git refuse every change of a branch's quarantine ref until the returned file is deleted."""
        lock = self.repo / ".git" / f"{self.ref(branch)}.lock"
        lock.touch()
        return lock

    def assertStaged(self, branch, name=PLUGIN):
        """Wait until the running review has staged this commit of its agent in the checkout."""
        self.assertTrue(wait_until(lambda: self.committed(branch) in fixtures.refs_under(
            self.sandbox, name, fixtures.INCOMING).values(), 20), f"the review never staged {branch}")

    def make_unreachable(self, path):
        """Take every permission from a directory. Return the environment in which pathlib raises for it."""
        path.chmod(0)
        self.addCleanup(path.chmod, 0o700)
        return {"PYTHONPATH": str(UNREACHABLE_PATH_HOOK), "STUB_UNREACHABLE_PATH": str(path)}

    def pull_request_heads(self):
        return [pull_request["head"] for pull_request in self.sandbox.prs()]

    def pinned_sha(self):
        return self.marketplace_document()["plugins"][0]["source"]["sha"]

    def ship_with_hook(self, command, argv):
        """Ship while argv runs just before the first `gh <command>` acts."""
        result = self.improve("ship", STUB_GH_HOOK=json.dumps({"on": command, "argv": argv}))
        output = self.sandbox.gh_log.with_suffix(".hook.json")
        self.assertTrue(output.exists(), f"ship never ran gh {command}: {result.stdout}{result.stderr}")
        outcome = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(outcome["returncode"], 0, outcome)
        return result

    def run_after_push(self, argv):
        """Make the plugin's origin run argv once it has accepted a push, before the pushing command returns."""
        # Git sets variables such as GIT_DIR for a hook, so argv gets only the sandbox's environment.
        settings = [f"{name}={value}" for name, value in self.sandbox.env().items()]
        hook = fixtures.bare_path(self.sandbox, PLUGIN) / "hooks" / "post-receive"
        hook.parent.mkdir(exist_ok=True)
        write_executable(hook, f"#!/bin/sh\nexec {shlex.join(['/usr/bin/env', '-i', *settings, *argv])}\n")

    def improve_command(self, *arguments):
        return [sys.executable, str(PLUGIN_ROOT / IMPROVE), *arguments]

    def python_command(self, code):
        return [sys.executable, "-c", code, str(self.sandbox.state / "state.json")]


class FailedApplicationTests(RecoveryTestCase):
    """R1-29 and R4-A15: a review's note that can't be applied is recorded all the same, so a session never runs twice.
    A fix run whose note can't be applied fails, and the user may ask again."""

    def setUp(self):
        """Item 1 is a finding an earlier session showed."""
        super().setUp()
        self.status()
        self.seed()

    @contextmanager
    def broken(self, break_state, repair):
        break_state()
        try:
            yield
        finally:
            repair()

    def review_while_broken(self, note, commits, break_state, repair):
        """Review session s1, with the state broken from the end of the agent's work until the review ends."""
        review, release = self.start_gated_review(S1, note, commits)
        with self.broken(break_state, repair):
            release()
            result = self.finish(review)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def assertFixFailsWhileBroken(self, break_state, repair):
        """A fix run for item 1, with the state broken in the same way, fails and leaves nothing. The next one works."""
        # When
        failed, new = loop_branch(PLUGIN, 3), loop_branch(PLUGIN, 4)
        before = self.item(1)
        running, release = self.start_gated_fix(1, failed)
        with self.broken(break_state, repair):
            release()
            result = self.finish_fix(1, running, code=1)

        # Then
        self.assertIn("fix: failed", result.stdout.splitlines())
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        ignored = {"last_fix": None, "updated": None, "last_seen": None}
        self.assertEqual({**self.item(1), **ignored}, {**before, **ignored})

        # And when
        self.prepare_fix(1, new)

        # Then
        self.assertEqual(self.quarantined(), {self.ref(new): self.committed(new)})
        self.assertItem(self.only_listed_item(), id=1, label="approval", state="waiting", head=self.committed(new))

    def assertFailedOnce(self):
        """Session s1 has its note, which says why it wasn't applied, and nothing of the note reached item 1."""
        (note,) = read_json_lines(self.sandbox.state / "notes.jsonl")
        self.assertEqual((note["session"], note["verdict"]), (S1, "changed"))
        self.assertTrue(note["unapplied"])
        self.assertEqual(self.status()["warnings"]["failed_runs"], 1)
        self.assertItem(self.item(1), state="open", change=None)
        self.assertSessions(1, EARLIER_SESSION)
        self.assertNoStagingRefs()

    def assertFailedOnceAndNextIsCounted(self):
        """The log names the commit of s1's branch, and the next session is counted, without its branch."""
        self.assertFailedOnce()
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(set(self.items()), {"1"})
        self.assertNotKept((BRANCH, PLUGIN, self.committed(BRANCH)))
        new = loop_branch(PLUGIN, 2)
        self.review(S3, self.changed(self.repeat(1, new)), [commit(new)])
        self.assertEqual(self.sessions_run(), [S1, S3])
        self.assertEqual(self.noted_sessions(), [S1, S3])
        self.assertSessions(1, EARLIER_SESSION, S3)
        self.assertItem(self.only_listed_item(), id=1, label="finding", state="open", head=None)
        self.assertEqual(self.quarantined(), {})
        self.assertNotKept(*((branch, PLUGIN, self.committed(branch)) for branch in (BRANCH, new)))

    def note_with_a_branch(self):
        return self.changed(self.repeat(1, BRANCH))

    def test_given_a_config_that_breaks_during_a_run_when_it_ends_then_it_fails_once_and_later_runs_work(self):
        # Given
        path = self.state_file("config.toml")
        config = path.read_text(encoding="utf-8")
        unnamed = commit(loop_branch(PLUGIN, 1), {"docs/unnamed.md": "Unnamed.\n"})
        breaking = (lambda: path.write_text(config + "\nmodel = \n", encoding="utf-8"),
                    lambda: path.write_text(config, encoding="utf-8"))

        # When
        self.review_while_broken(self.note_with_a_branch(), [commit(BRANCH), unnamed], *breaking)

        # Then
        self.assertFailedOnceAndNextIsCounted()
        self.assertIn("config.toml", self.state_file("logs/worker.log").read_text(encoding="utf-8"))
        self.assertFixFailsWhileBroken(*breaking)

    @unittest.skipIf(os.geteuid() == 0, "root can write to a read-only directory")
    def test_given_state_that_cannot_be_saved_when_a_fix_run_ends_then_its_fix_is_listed_outside_the_item(self):
        """The accepted risk of R4-A15: the ref was made, and the item doesn't know of it."""
        # Given
        running, release = self.start_gated_fix(1)

        # When
        with self.broken(lambda: self.sandbox.state.chmod(0o500), lambda: self.sandbox.state.chmod(0o700)):
            release()
            result = running.finish()

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        head = self.committed(BRANCH)
        listed = self.listed()
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): head})
        self.assertNoStagingRefs()
        self.assertEqual(set(listed), {1, 2})
        self.assertItem(listed[1], label="finding", state="open", head=None, sessions=[EARLIER_SESSION])
        self.assertItem(listed[2], label="approval", state="waiting", head=head, sessions=[])
        self.assertEqual(self.item(2)["summary"], FOUND_OUTSIDE)
        self.assertNotKept()

    def test_given_published_json_that_breaks_during_a_run_when_it_ends_then_it_fails_once_and_later_runs_work(self):
        """R1-34."""
        # Given
        published = fixtures.published_file(self.sandbox)
        breaking = lambda: published.write_text("{broken", encoding="utf-8"), published.unlink

        # When
        self.review_while_broken(self.note_with_a_branch(), [commit(BRANCH)], *breaking)

        # Then
        self.assertFailedOnceAndNextIsCounted()
        self.assertFixFailsWhileBroken(*breaking)

    def test_given_a_checkout_that_goes_away_after_the_branch_was_staged_when_applied_then_the_log_names_the_commit(self):
        """C4: the user finds the commit there once the checkout is back."""
        # Given a review that staged its branch and can't apply its note before it gets the state lock.
        review, release = self.start_gated_review(S1, self.note_with_a_branch(), [commit(BRANCH)])
        away = self.repo.with_name("away")
        with open(self.sandbox.state / "state.lock", "a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            release()
            self.assertStaged(BRANCH)

            # When
            self.repo.rename(away)
            self.assertIsNone(review.poll(), "the review ended without the state lock")
        try:
            result = self.finish(review)
        finally:
            away.rename(self.repo)

        # Then
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.quarantined(), {})
        self.assertItem(self.item(1), state="open", change=None)
        self.assertSessions(1, EARLIER_SESSION, S1)
        self.assertTrue(fixtures.has_commit(self.sandbox, self.repo, self.committed(BRANCH)))
        self.assertNotKept((BRANCH, PLUGIN, self.committed(BRANCH)))

    def test_given_a_repo_removed_from_the_config_during_a_run_when_it_ends_then_its_fix_is_not_kept(self):
        """C4: the run staged the branch, and the note applies without the repo."""
        # Given
        path = self.state_file("config.toml")
        config = path.read_text(encoding="utf-8")
        before = self.item(1)
        review, release = self.start_gated_review(S1, self.note_with_a_branch(), [commit(BRANCH)])

        # When
        self.sandbox.write_config([], self.marketplace)
        release()
        self.assertSucceeded(self.finish(review))
        path.write_text(config, encoding="utf-8")

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        # And the finding, whose repo isn't configured now, makes no item (K34, O48 of Release 4.3).
        self.assertEqual(self.items(), {"1": before})
        noted = read_json_lines(self.sandbox.state / "notes.jsonl")[-1]
        self.assertEqual((noted["session"], len(noted["findings"])), (S1, 1))
        self.assertRegex(self.worker_log(), rf"1 finding of session {S1[:8]} made no item: no configured repo")
        self.assertNotKept((BRANCH, PLUGIN, self.committed(BRANCH)))

    def test_given_a_branch_whose_ref_exists_when_applying_fails_then_that_ref_is_not_replaced(self):
        # Given
        existing = self.prepared_branch()
        self.status()
        before = self.items()
        path = self.state_file("config.toml")
        config = path.read_text(encoding="utf-8")

        # When
        self.review_while_broken(self.note_with_a_branch(), [commit(BRANCH, {"docs/clash.md": "Clash.\n"})],
                                 lambda: path.write_text("repos = [", encoding="utf-8"),
                                 lambda: path.write_text(config, encoding="utf-8"))

        # Then
        self.assertEqual(self.noted_sessions(), [S1])
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): existing})
        self.status()
        self.assertEqual(self.items(), before)

    def test_given_a_session_directory_that_cannot_be_read_when_reviewed_then_its_finding_is_counted_in_one_run(self):
        # Given
        directory = self.sandbox.root / "private" / "project"
        directory.mkdir(parents=True)
        unreachable = self.make_unreachable(directory.parent)

        # When
        self.review(S1, self.note_with_a_branch(), [commit(BRANCH)], cwd=directory, **unreachable)
        self.review(S2, CLEAN, **unreachable)

        # Then
        self.assertEqual(self.sessions_run(), [S1, S2])
        self.assertEqual(self.noted_sessions(), [S1, S2])
        self.assertEqual(self.quarantined(), {})
        self.assertItem(self.only_listed_item(), id=1, label="finding", state="open", head=None)
        self.assertSessions(1, EARLIER_SESSION, S1)
        self.assertNotKept((BRANCH, PLUGIN, self.committed(BRANCH)))

    def test_given_published_json_that_does_not_parse_when_first_loaded_then_no_review_starts(self):
        """R1-34: a first load would number items without knowing which fixes were published."""
        # Given
        for name in ("state.json", "status.json"):
            self.state_file(name).unlink()
        published = fixtures.published_file(self.sandbox)
        published.write_text("{broken", encoding="utf-8")
        self.add_session(S1, self.repo)

        # When
        result = self.review_command(S1)

        # Then
        self.assertReviewRefused(result, "published.json does not parse; fix or move it away")
        published.unlink()
        self.review(S1, self.noted(finding("The cause to keep.", target=str(self.repo))))
        self.assertEqual(self.sessions_run(), [S1])
        self.assertIn("The cause to keep.", self.item(1)["summary"])


class DismissedFixTests(RecoveryTestCase):
    """R1-30, R4-A3: a dismissed fix is never published, and whatever a later review says about the same problem is only
    counted on the dismissed item, which gets no new fix."""

    def setUp(self):
        """Item 1 is a fix for a problem an earlier session showed."""
        super().setUp()
        self.head = self.prepared_branch()
        self.status()
        self.edit_item(1, sessions=[session_entry(EARLIER_SESSION)])

    def dismiss_fix(self):
        """Dismiss item 1 with a reason, and remember it as the dismissal left it."""
        self.dismiss(1, "wrong fix")
        self.dismissed = self.item(1)
        self.assertItem(self.dismissed, state="dismissed", count=1)
        self.assertItem(self.dismissed["change"], branch=BRANCH, head=self.head)

    def assertOnlyCountedOnTheDismissedFix(self):
        """Session s1 was added to item 1, which is otherwise as the dismissal left it, and nothing else is there."""
        self.assertOnlyCounted(self.dismissed, S1)
        self.assertEqual(self.item(1)["count"], 2)
        self.assertEqual(set(self.items()), {"1"})
        self.assertEqual(self.listed(), {})
        self.assertNoStagingRefs()

    def review_during_dismissal(self, note, commits=(), lock=False):
        """Dismiss item 1 while s1 is reviewed, so no sweep has deleted its ref when the note is applied."""
        review, release = self.start_gated_review(S1, note, commits)
        self.dismiss_fix()
        ref_lock = self.lock_ref(BRANCH) if lock else None
        release()
        self.assertSucceeded(self.finish(review))
        return ref_lock

    def assertStaysDismissed(self, ref_lock):
        """Item 1 and its ref are as the dismissal left them, ship leaves them alone, and a later sweep works."""
        item = self.item(1)
        self.assertItem(item, state="dismissed")
        self.assertItem(item["change"], branch=BRANCH, head=self.head)
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): self.head})
        self.improve("ship")
        self.assertNotShipped(sha=self.head)
        ref_lock.unlink()
        self.assertSucceeded(self.improve())
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(self.item(1)["state"], "dismissed")

    def test_given_a_dismissed_ref_git_will_not_delete_when_the_problem_recurs_then_it_is_only_counted(self):
        # When
        ref_lock = self.review_during_dismissal(self.noted(self.repeat(1)), lock=True)

        # Then
        self.assertOnlyCountedOnTheDismissedFix()
        self.assertStaysDismissed(ref_lock)

    def test_given_a_dismissed_ref_git_will_not_delete_when_a_new_fix_comes_then_it_is_not_kept(self):
        # Given
        new = loop_branch(PLUGIN, 1)

        # When
        ref_lock = self.review_during_dismissal(self.changed(self.repeat(1, new)), [commit(new)], lock=True)

        # Then
        self.assertOnlyCountedOnTheDismissedFix()
        self.assertNotKept((new, PLUGIN, self.committed(new)))
        self.assertStaysDismissed(ref_lock)

    def test_given_two_findings_that_name_a_dismissed_fix_when_applied_then_they_count_once_and_nothing_ships(self):
        # Given
        new = loop_branch(PLUGIN, 1)

        # When
        self.review_during_dismissal(self.changed(self.repeat(1, new), self.repeat(1)),
                                     [commit(new, {"docs/new.md": "New.\n"})])

        # Then
        self.assertOnlyCountedOnTheDismissedFix()
        self.assertEqual(self.quarantined(), {})
        self.assertNotKept((new, PLUGIN, self.committed(new)))
        self.assertSucceeded(self.improve("ship"))
        self.assertNotShipped()
        self.assertNotShipped(branch=new)

    def assertNeverPublished(self, main, pin):
        """No pull request was ever opened, and neither origin main nor the marketplace moved."""
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr create"), [])
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [])
        self.assertEqual(fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main"), main)
        self.assertEqual(self.pinned_sha(), pin)

    def test_given_a_fix_dismissed_during_its_push_when_the_problem_recurs_then_the_fix_never_ships(self):
        """R1-38: published.json still holds the branch, so its old work isn't gone."""
        # Given
        main, pin = fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main"), self.pinned_sha()
        self.run_after_push(self.improve_command("dismiss", "1", "wrong fix"))
        self.improve("ship")
        (fixtures.bare_path(self.sandbox, PLUGIN) / "hooks" / "post-receive").unlink()
        self.assertIsNotNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))
        self.assertEqual(self.quarantined(), {})

        # When
        self.dismissed = self.item(1)
        self.review(S1, self.noted(self.repeat(1)))
        self.assertOnlyCountedOnTheDismissedFix()
        first, second = self.improve("ship"), self.improve("ship")

        # Then
        self.assertNeverPublished(main, pin)
        self.assertItem(self.item(1), state="dismissed", count=2)
        self.assertEqual(set(self.items()), {"1"})
        for result in (first, second):
            self.assertNotIn("Traceback", result.stderr)

    def test_given_a_published_fix_that_was_dismissed_when_a_new_fix_comes_then_neither_ships(self):
        """R1-38."""
        # Given
        main, pin = fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main"), self.pinned_sha()
        new = loop_branch(PLUGIN, 1)
        fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        self.dismiss_fix()
        self.assertEqual(self.quarantined(), {})

        # When
        self.review(S1, self.changed(self.repeat(1, new)), [commit(new, {"docs/new.md": "New.\n"})])
        self.assertOnlyCountedOnTheDismissedFix()
        self.improve("ship")

        # Then
        self.assertNeverPublished(main, pin)
        self.assertEqual(self.quarantined(), {})
        self.assertNotKept((new, PLUGIN, self.committed(new)))
        self.assertItem(self.item(1), state="dismissed", count=2)
        self.assertItem(self.item(1)["change"], branch=BRANCH, head=self.head)
        self.assertEqual(set(self.items()), {"1"})

    def test_given_a_checkout_that_is_away_when_the_problem_recurs_then_the_dismissed_fix_never_ships(self):
        """R1-38: a ref that can't be read isn't a ref that is gone."""
        # Given
        main, pin = fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main"), self.pinned_sha()
        review, release = self.start_gated_review(S1, self.noted(self.repeat(1)))
        self.dismiss_fix()
        away = self.repo.with_name("away")

        # When
        self.repo.rename(away)
        try:
            release()
            self.assertSucceeded(self.finish(review))
        finally:
            away.rename(self.repo)

        # Then
        self.assertOnlyCountedOnTheDismissedFix()
        self.improve("ship")
        self.assertNeverPublished(main, pin)
        self.assertNotShipped()
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(self.item(1)["state"], "dismissed")


class UnparseablePublishedTests(RecoveryTestCase):
    """R1-39: while published.json doesn't parse, no review starts and ship neither ships nor replaces it."""

    BROKEN = '{"other-plugin/auto-improve/x": {"branch": "auto-improve/x"},}'

    def setUp(self):
        super().setUp()
        self.published = fixtures.published_file(self.sandbox)

    def break_published(self):
        self.published.write_text(self.BROKEN, encoding="utf-8")

    def assertBrokenFileKept(self):
        self.assertEqual(self.published.read_text(encoding="utf-8"), self.BROKEN)

    def test_given_items_and_a_broken_file_when_reviewed_then_no_review_starts_until_it_is_repaired(self):
        # Given
        self.prepared_branch()
        self.status()
        items = self.items()
        self.add_session(S1, self.repo)
        self.break_published()

        # When
        result = self.review_command(S1)

        # Then
        self.assertReviewRefused(result, "published.json does not parse; fix or move it away")
        self.assertEqual(self.items(), items)
        self.assertBrokenFileKept()
        self.published.unlink()
        self.assertSucceeded(self.review_command(S1))

    def test_given_a_file_that_breaks_during_a_review_when_it_ends_then_no_other_review_starts(self):
        # Given
        self.status()
        review, release = self.start_gated_review(S1, self.noted(finding(target=str(self.repo))))
        self.add_session(S2, self.repo)

        # When
        self.break_published()
        release()
        first = self.finish(review)
        second = self.review_command(S2)

        # Then
        self.assertEqual(first.returncode, 1, first.stdout + first.stderr)
        self.assertReviewRefused(second, "published.json does not parse; fix or move it away", ran=[S1])
        self.assertBrokenFileKept()

    def assertCannotShip(self, result):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("cannot ship", result.stderr)
        self.assertIn("published.json", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def assertNothingPublished(self, head):
        self.assertBrokenFileKept()
        self.assertEqual(self.sandbox.prs(), [])
        self.assertIsNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): head})

    def test_given_items_and_a_broken_file_when_shipped_then_ship_stops_and_keeps_the_file(self):
        # Given
        head = self.prepared_branch()
        self.status()
        self.break_published()

        # When
        result = self.improve("ship")

        # Then
        self.assertCannotShip(result)
        self.assertNothingPublished(head)

    def test_given_no_state_and_a_broken_file_when_listed_then_the_file_is_named(self):
        """Without it, "No items." would hide a prepared fix."""
        # Given
        self.prepared_branch()
        self.break_published()

        # When
        result = self.improve()

        # Then
        self.assertIn("published.json", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertBrokenFileKept()

    def test_given_no_state_and_a_broken_file_when_dismissing_then_the_file_is_named_too(self):
        # Given
        self.prepared_branch()
        self.break_published()

        # When
        result = self.improve("dismiss", "1")

        # Then
        self.assertRefusedWith(result, "no item 1")
        self.assertIn("published.json", result.stderr)
        self.assertBrokenFileKept()

    def test_given_no_state_and_a_broken_file_when_shipped_then_no_first_state_is_written(self):
        # Given
        head = self.prepared_branch()
        self.break_published()

        # When
        result = self.improve("ship")

        # Then
        self.assertFalse((self.sandbox.state / "state.json").exists(), "ship wrote a first state.json")
        self.assertCannotShip(result)
        self.assertNothingPublished(head)

    def test_given_a_file_that_breaks_during_a_ship_when_it_would_be_recorded_then_it_is_not_replaced(self):
        # Given
        head = self.prepared_branch()
        self.status()
        code = f"import sys; open(sys.argv[2], 'w').write({self.BROKEN!r})"

        # When
        result = self.ship_with_hook("pr list", [*self.python_command(code), str(self.published)])

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNothingPublished(head)


class DismissedPublishedFixTests(RecoveryTestCase):
    """R1-40: a dismissed fix's code isn't run, not even in the test sandbox."""

    def test_given_a_pushed_fix_that_was_dismissed_when_shipped_then_its_tests_do_not_run(self):
        # Given
        self.prepared_branch()
        fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        self.status()
        self.dismiss(1, "wrong fix")

        # When
        result = self.improve("ship")

        # Then
        calls = [call["command"] for call in self.sandbox.sandbox_calls()]
        self.assertTrue(calls, "the stub recorded no sandboxed command, not even ship's own checks")
        self.assertEqual([command for command in calls if "unittest" in command], [])
        self.assertIn(f"{PLUGIN} {BRANCH}: ", result.stdout)
        self.assertEqual(self.sandbox.prs(), [])
        self.assertEqual(self.item(1)["state"], "dismissed")

    def test_given_a_dismissed_fix_whose_push_never_arrived_when_shipped_then_it_is_skipped(self):
        """R1-30: the dismissal is the outcome, not a failed read of the ref it deleted."""
        # Given what a ship that was stopped before its push left.
        head = self.prepared_branch()
        self.status()
        fixtures.write_published_entry(self.sandbox, self.repo, BRANCH, head, pending=True)
        self.dismiss(1, "wrong fix")
        self.assertEqual(self.quarantined(), {})

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertRegex(result.stdout, rf"(?m)^{PLUGIN} {BRANCH}: .*dismissed")
        self.assertIsNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))
        self.assertEqual(self.sandbox.prs(), [])


class ReusedBranchNameTests(RecoveryTestCase):
    """R1-48: a branch name that was pushed is never used again, so a dismissed commit can't ship under a new item."""

    OTHER_FILES = {"docs/other.md": "Other.\n"}

    def setUp(self):
        super().setUp()
        self.prepared_branch()
        self.status()
        self.before = fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main"), self.pinned_sha()
        self.run_after_push(self.improve_command("dismiss", "1", "wrong fix"))
        self.improve("ship")
        (fixtures.bare_path(self.sandbox, PLUGIN) / "hooks" / "post-receive").unlink()
        self.assertEqual(self.item(1)["state"], "dismissed")
        self.assertEqual(self.quarantined(), {})
        self.pushed = fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}")
        self.assertIsNotNone(self.pushed)

    def assertDismissedFixNeverShips(self):
        for _ in range(2):
            self.assertNotIn("Traceback", self.improve("ship").stderr)
        self.assertEqual(self.sandbox.prs(), [])
        self.assertEqual((fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main"), self.pinned_sha()), self.before)
        self.assertEqual(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"), self.pushed)
        self.assertEqual(self.item(1)["state"], "dismissed")

    def test_given_a_fix_note_that_names_a_pushed_branch_when_applied_then_the_fix_is_refused(self):
        # Given another problem.
        self.seed()

        # When
        self.prepare_fix(2, BRANCH, self.OTHER_FILES, code=1)

        # Then
        self.assertLastFix(2, REFUSED)
        self.assertDismissedFixNeverShips()
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertSessions(2, EARLIER_SESSION)

    def test_given_a_second_item_that_holds_a_dismissed_branch_when_shipped_then_the_old_commit_stays(self):
        # Given what a version that let a branch name be used twice left.
        other = loop_branch(PLUGIN, 1)
        head = self.prepared_branch(other, self.OTHER_FILES)
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, other)
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, BRANCH, head)
        document = self.stored_state()
        first = document["items"]["1"]
        document["items"]["2"] = {**first, "id": 2, "token": "f" * len(first["token"]), "state": "waiting",
                                  "reason": "not-checked", "replies": [],
                                  "change": {**first["change"], "head": head, "check": None}}
        document["next_id"] = 3
        self.state_file("state.json").write_text(json.dumps(document), encoding="utf-8")

        # When / Then
        self.assertDismissedFixNeverShips()


class DismissedNameTests(RecoveryTestCase):
    """R1-53: a dismissed item never holds back a fix that isn't its own."""

    def test_given_a_dismissed_unpublished_fix_when_a_review_and_a_fix_run_reuse_its_name_then_neither_is_kept(self):
        """R4-A14."""
        # Given
        self.prepared_branch()
        self.status()
        self.dismiss(1, "wrong fix")
        self.seed()
        dismissed = self.item(1)

        # When
        self.review(S1, self.changed(self.repeat(2, BRANCH)), [commit(BRANCH, {"docs/other.md": "Other.\n"})])

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertItem(self.item(2), state="open", change=None, count=2)
        self.assertSessions(2, EARLIER_SESSION, S1)
        self.assertNotKept((BRANCH, PLUGIN, self.committed(BRANCH)))

        # And when
        self.prepare_fix(2, BRANCH, {"docs/another.md": "Another.\n"}, code=1)
        result = self.improve("ship")

        # Then
        self.assertLastFix(2, REFUSED)
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertEqual(self.item(1), dismissed)
        self.assertEqual(set(self.items()), {"1", "2"})
        self.assertNotIn("dismissed while it shipped", result.stdout)
        self.assertNotShipped()

    def test_given_a_note_that_joins_a_dismissed_fix_and_reuses_its_name_when_applied_then_no_later_fix_ships(self):
        """R4-A3, R1-53."""
        # Given
        self.prepared_branch()
        self.status()
        self.edit_item(1, sessions=[session_entry(EARLIER_SESSION)])
        self.dismiss(1, "wrong fix")
        dismissed, new = self.item(1), loop_branch(PLUGIN, 1)

        # When
        self.review(S1, self.changed(self.repeat(1, BRANCH)), [commit(BRANCH, {"docs/other.md": "Other.\n"})])
        self.assertOnlyCounted(dismissed, S1)
        counted = self.item(1)
        self.review(S2, self.changed(self.repeat(1, new)), [commit(new, {"docs/new.md": "New.\n"})])

        # Then
        self.assertOnlyCounted(counted, S2)
        self.assertSessions(1, EARLIER_SESSION, S1, S2)
        self.assertEqual(set(self.items()), {"1"})
        self.assertEqual(self.quarantined(), {})
        self.assertNotKept(*((branch, PLUGIN, self.committed(branch)) for branch in (BRANCH, new)))
        self.assertSucceeded(self.improve("ship"))
        self.assertNotShipped()
        self.assertEqual(self.item(1)["state"], "dismissed")

    def test_given_a_fix_that_came_back_when_its_old_number_is_dismissed_then_the_new_item_still_ships(self):
        # Given
        head = self.prepared_branch()
        self.status()
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)
        self.status()
        self.assertState(1, "done", "gone")
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, BRANCH, head)
        self.assertEqual(set(self.listed()), {2})

        # When
        self.dismiss(1, "about the old one")
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertEqual([pull_request["state"] for pull_request in self.sandbox.prs()], ["MERGED"])
        self.assertState(2, "done", "shipped")
        self.assertItem(self.item(1), state="dismissed", change=None)


class BlockedImportTests(RecoveryTestCase):
    """R1-60: a file in the agent's clone that never ends can't stop the loop. Since K17 of Release 4.3 the import reads
    only the branch's ref and the clone's objects (R4-A46)."""

    HUNG_SECONDS = 10
    ALTERNATES = "objects/info/alternates"

    def git_processes(self):
        """The ids of running git processes that name a path of this test's sandbox."""
        listing = subprocess.run(["ps", "-axww", "-o", "pid=,args="], capture_output=True, text=True, timeout=30,
                                 check=True).stdout
        lines = [line.split(None, 1) for line in listing.splitlines() if str(self.sandbox.root) in line]
        return [int(pid) for pid, command in lines if re.search(r"(^|/)git\b", command.split(" ")[0])]

    def stop_git(self):
        for pid in self.git_processes():
            stop_process(pid)

    def fix_with_a_fifo(self, relative, limit, code):
        """Prepare a fix for item 1 in a clone that holds a FIFO in place of this file under .git, with this limit on
        the import. The run ends in time with the exit code and leaves no git process."""
        # Given
        self.status()
        self.seed()
        self.addCleanup(self.stop_git)
        running, release = self.start_gated_fix(1, IMPROVEMENT_LOOP_IMPORT_TIMEOUT=str(limit))
        (clone,) = self.sandbox.claude_runs()[0]["clones"]
        path = Path(clone) / ".git" / relative
        path.unlink(missing_ok=True)
        os.mkfifo(path)

        # When
        release()
        try:
            self.finish_fix(1, running, code, timeout=self.HUNG_SECONDS)
        except subprocess.TimeoutExpired:
            self.fail(f"the fix run still waits for the import after {self.HUNG_SECONDS} seconds")

        # Then
        self.assertTrue(wait_until(lambda: not self.git_processes(), 5), "a git process was left running")

    def assertNotImported(self):
        """Nothing is staged or kept, the item says that its fix run made none, and the next session is reviewed."""
        self.review(S2, CLEAN)
        self.assertEqual(self.noted_sessions(), [S2])
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertItem(self.item(1), state="open", change=None)
        self.assertIn(self.item(1)["last_fix"]["result"], ("failed", REFUSED))

    def test_given_fixes_for_two_repos_when_one_clone_never_ends_then_neither_is_kept_and_the_log_names_the_staged_one(
            self):
        """C4 when applying a note fails: the other repo's branch was staged, and its commit is in that checkout."""
        # Given
        other = self.add_other_plugin()
        self.status()
        self.seed()
        self.seed(OTHER_PLUGIN)
        before, staged = self.items(), loop_branch(OTHER_PLUGIN)
        self.addCleanup(self.stop_git)
        review, release = self.start_gated_review(
            S1, self.changed(self.repeat(1, BRANCH), self.repeat(2, staged, target=str(other))),
            [commit(BRANCH, repo=PLUGIN), commit(staged, repo=OTHER_PLUGIN)], IMPROVEMENT_LOOP_IMPORT_TIMEOUT="1")
        clone = next(Path(path) for path in self.sandbox.claude_runs()[0]["clones"] if Path(path).name == PLUGIN)
        os.mkfifo(clone / ".git" / self.ALTERNATES)

        # When
        release()
        result = self.finish(review)

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for name in (PLUGIN, OTHER_PLUGIN):
            self.assertEqual(self.quarantined(name), {})
            self.assertNoStagingRefs(name)
        self.status()
        self.assertEqual(self.items(), before)
        self.assertNotKept((staged, OTHER_PLUGIN, self.committed(staged)))
        self.assertTrue(fixtures.has_commit(self.sandbox, other, self.committed(staged)))

    def test_given_a_staged_checkout_that_goes_away_when_another_clone_never_ends_then_the_log_names_its_commit(self):
        """C4: applying the note fails, and the checkout that has the commit can't be read either."""
        # Given a review that has staged the plugin's branch and waits for the other clone.
        other = self.add_other_plugin()
        self.status()
        self.seed()
        self.seed(OTHER_PLUGIN)
        before, hung = self.items(), loop_branch(OTHER_PLUGIN)
        self.addCleanup(self.stop_git)
        review, release = self.start_gated_review(
            S1, self.changed(self.repeat(1, BRANCH), self.repeat(2, hung, target=str(other))),
            [commit(BRANCH, repo=PLUGIN), commit(hung, repo=OTHER_PLUGIN)], IMPROVEMENT_LOOP_IMPORT_TIMEOUT="5")
        clone = next(Path(path) for path in self.sandbox.claude_runs()[0]["clones"] if Path(path).name == OTHER_PLUGIN)
        os.mkfifo(clone / ".git" / self.ALTERNATES)
        release()
        self.assertStaged(BRANCH)
        away = self.repo.with_name("away")

        # When
        self.repo.rename(away)
        try:
            self.assertIsNone(review.poll(), "the review ended before the checkout went away")
            result = self.finish(review)
        finally:
            away.rename(self.repo)

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        for name in (PLUGIN, OTHER_PLUGIN):
            self.assertEqual(self.quarantined(name), {})
        self.status()
        self.assertEqual(self.items(), before)
        self.assertTrue(fixtures.has_commit(self.sandbox, self.repo, self.committed(BRANCH)))
        self.assertNotKept((BRANCH, PLUGIN, self.committed(BRANCH)))

    def test_given_an_alternates_file_that_never_ends_when_a_fix_is_imported_then_the_import_gives_up(self):
        self.fix_with_a_fifo(self.ALTERNATES, limit=1, code=1)
        self.assertNotImported()

    def test_given_a_branch_file_that_never_ends_when_a_fix_is_imported_then_the_branch_is_not_waited_for(self):
        """The limit is longer than the time the run gets."""
        self.fix_with_a_fifo(f"refs/heads/{BRANCH}", limit=60, code=1)
        self.assertNotImported()

    def assertKeptWithAFifo(self, relative):
        """The import doesn't read this file of the clone, so the fix is kept."""
        self.fix_with_a_fifo(relative, limit=60, code=0)
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): self.committed(BRANCH)})
        self.assertNoStagingRefs()

    def test_given_a_head_file_that_never_ends_when_a_fix_is_imported_then_it_is_kept(self):
        self.assertKeptWithAFifo("HEAD")

    def test_given_a_config_file_that_never_ends_when_a_fix_is_imported_then_it_is_kept(self):
        self.assertKeptWithAFifo("config")

    def test_given_packed_refs_that_never_end_beside_the_branch_file_when_a_fix_is_imported_then_it_is_kept(self):
        self.assertKeptWithAFifo("packed-refs")


class FailedSessionTests(RecoveryTestCase):
    """R1-66: one session never holds up the others."""

    def setUp(self):
        super().setUp()
        self.runs = self.sandbox.state / "runs"
        self.addCleanup(self.remove_runs)

    def remove_runs(self):
        for command in (["chmod", "-R", "u+rwX"], ["rm", "-rf"]):
            subprocess.run([*command, str(self.runs)], capture_output=True, timeout=60)

    def test_given_a_read_only_run_directory_when_its_session_goes_on_then_every_later_review_ends(self):
        # Given an agent that deletes its clones and makes its run directory read-only.
        review, release = self.start_gated_review(S1, CLEAN)
        shutil.rmtree(self.runs / S1 / "clones")
        (self.runs / S1).chmod(0o500)
        release()
        self.assertEqual(self.finish(review).returncode, 0)
        self.assertEqual(self.noted_sessions(), [S1])
        self.add_session(S1, self.repo)

        # When
        again = self.review_command(S1)
        self.review(S2, CLEAN)

        # Then
        self.assertIn(again.returncode, (0, 1), again.stderr)
        self.assertNotIn("Traceback", again.stderr)
        self.assertEqual(self.sessions_run()[-1], S2)

    def test_given_a_session_whose_log_cannot_be_made_when_reviewed_then_it_fails_and_the_next_one_runs(self):
        # Given a directory where the session's log belongs.
        (self.sandbox.state / "logs" / f"{S1}.log").mkdir(parents=True)
        self.add_session(S1, self.repo)

        # When
        failed = self.review_command(S1)
        self.review(S2, CLEAN)

        # Then
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        self.assertNotIn("Traceback", failed.stderr)
        self.assertEqual(self.sessions_run(), [S2])

    def link_runs(self):
        """Make runs/ a link to a directory on another disk, which isn't there yet. Return that directory."""
        target = self.sandbox.root / "other-disk" / "runs"
        target.parent.mkdir()
        self.runs.symlink_to(target, target_is_directory=True)
        return target

    def test_given_a_linked_runs_directory_when_a_session_completes_then_only_its_own_run_directory_goes(self):
        """R1-81: the directory may hold files the loop never made."""
        # Given
        target = self.link_runs()
        fixtures.write_files(target, {"notes.txt": "mine\n", "photos/one.txt": "1\n", "photos/two/two.txt": "2\n",
                                      "0a1b2c3d-0000-4000-8000-000000000000/clones/x.txt": "left\n"})
        before = self.sandbox.snapshot(target)

        # When
        self.review(S1, CLEAN)

        # Then
        self.assertTrue(self.runs.is_symlink(), "the link was replaced")
        self.assertEqual(self.sandbox.snapshot(target), before)
        self.assertFalse((target / S1).exists(), "the run directory was left")

    def test_given_a_linked_runs_directory_with_a_leftover_of_the_session_when_it_runs_then_nothing_is_reused(self):
        """R1-81."""
        # Given
        target = self.link_runs()
        stale = json.dumps({"session": S1, "verdict": "note-only", "cause": "stale"}) + "\n"
        fixtures.write_files(target, {"notes.txt": "mine\n", f"{S1}/note.jsonl": stale, f"{S1}/clones/x.txt": "left\n"})

        # When
        self.review(S1, CLEAN)

        # Then
        notes = read_json_lines(self.sandbox.state / "notes.jsonl")
        self.assertEqual([(note["session"], note["verdict"]) for note in notes], [(S1, "clean")])
        self.assertTrue((target / "notes.txt").is_file(), "a file the loop never made was deleted")

    def test_given_an_ordinary_runs_directory_when_a_session_is_reviewed_then_it_is_emptied(self):
        # Given
        fixtures.write_files(self.runs, {"old/clones/x.txt": "left\n", "notes.txt": "left\n"})

        # When
        self.review(S1, CLEAN)

        # Then
        self.assertEqual(list(self.runs.iterdir()), [])

    def test_given_a_runs_link_without_its_target_when_reviewed_then_it_says_so_and_no_review_starts(self):
        """R1-81: the other disk may only be unplugged."""
        # Given
        target = self.link_runs()
        self.add_session(S1, self.repo)

        # When
        result = self.review_command(S1)

        # Then
        self.assertReviewRefused(result, str(self.runs), code=1)
        self.assertTrue(self.runs.is_symlink(), "the link was replaced")
        self.assertFalse(target.exists(), "the target was made")
        target.mkdir()
        self.review(S1, CLEAN)
        self.assertTrue(self.runs.is_symlink(), "the link was replaced")

    def test_given_a_very_deep_run_directory_when_reviewed_then_the_session_still_runs(self):
        """R1-67: deeper than Python's recursion limit, which some versions' own removal reaches."""
        # Given
        here = self.runs / S1
        here.mkdir(parents=True)
        descriptor = os.open(here, os.O_RDONLY)
        for _ in range(1500):
            os.mkdir("d", dir_fd=descriptor)
            below = os.open("d", os.O_RDONLY, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = below
        os.close(descriptor)

        # When
        self.review(S1, CLEAN)

        # Then
        self.assertEqual(self.noted_sessions(), [S1])


class HelpAndMistypedOptionTests(RecoveryTestCase):
    """R1-47: asking for help, or mistyping an option, changes nothing."""

    def setUp(self):
        super().setUp()
        self.prepared_branch()
        self.status()

    def observed(self):
        return (self.sandbox.snapshot(self.sandbox.state), fixtures.refs_under(self.sandbox, PLUGIN, "refs"),
                self.sandbox.gh_calls())

    def test_given_help_among_a_commands_arguments_when_run_then_it_is_printed_and_nothing_changes(self):
        cases = {
            "--help": (("dismiss", "1", "{}"), ("dismiss", "{}", "1"), ("dismiss", "1", "a reason", "{}"),
                       ("dismiss", "1", "{}", "a reason"), ("show", "1", "{}"), ("show", "{}", "1"),
                       ("show", "1", "--json", "{}")),
            "ship --help": (("ship", "{}", "extra"), ("ship", "extra", "{}")),
        }
        before = self.observed()
        for reference, forms in cases.items():
            expected = self.improve(*reference.split()).stdout
            for form, flag in ((form, flag) for form in forms for flag in ("-h", "--help")):
                arguments = [argument.format(flag) for argument in form]
                with self.subTest(arguments=arguments):
                    # When
                    result = self.improve(*arguments)

                    # Then
                    self.assertSucceeded(result)
                    self.assertEqual((result.stdout, result.stderr), (expected, ""))
                    self.assertEqual(self.observed(), before)

    def test_given_an_option_where_a_reason_belongs_when_dismissed_then_it_is_a_usage_error(self):
        before = self.observed()
        for option in ("--json", "--dry-run"):
            with self.subTest(option=option):
                # When
                result = self.improve("dismiss", "1", option)

                # Then
                self.assertRefusedWith(result, option)
                self.assertEqual(self.observed(), before)


class RestoredRefTests(RecoveryTestCase):
    """R1-31."""

    def test_given_a_fix_removed_by_hand_when_its_ref_comes_back_then_it_is_a_new_item(self):
        # Given
        head = self.prepared_branch()
        self.status()
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)
        self.status()
        gone = self.item(1)
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, BRANCH, head)

        # When
        listed = self.listed()

        # Then
        self.assertItem(gone, state="done", reason="gone")
        self.assertEqual(set(listed), {2})
        self.assertItem(listed[2], label="approval", state="waiting", reason="ready-to-ship", head=head)
        self.assertEqual(self.item(1), gone)

    def test_given_a_shipped_fix_when_its_ref_comes_back_at_the_same_commit_then_no_item_is_made(self):
        # Given
        head = self.prepared_branch()
        self.assertSucceeded(self.improve("ship"))
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, BRANCH, head)

        # When / Then
        self.assertEqual(self.listed(), {})
        self.assertState(1, "done", "shipped")


class DismissalDuringShipTests(RecoveryTestCase):
    """R1-32: ship asks about a dismissal before each step that publishes, and says what was already published."""

    def setUp(self):
        super().setUp()
        self.prepared_branch()

    def assertStoppedAfterThePush(self, result):
        self.assertIsNotNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr create"), [])
        self.assertEqual(self.item(1)["state"], "dismissed")
        self.assertNotIn("nothing was published", result.stdout)
        self.assertRegex(result.stdout, rf"(?m)^{PLUGIN} {BRANCH}: .*(pushed|origin)")

    def test_given_a_dismissal_during_the_push_when_shipping_then_no_pull_request_is_opened(self):
        # Given
        self.status()
        self.run_after_push(self.improve_command("dismiss", "1"))

        # When
        result = self.improve("ship")

        # Then
        self.assertStoppedAfterThePush(result)
        self.improve("ship")
        self.assertEqual(self.sandbox.prs(), [])

    def test_given_a_fix_pushed_earlier_when_dismissed_before_its_pull_request_then_ship_says_it_was_pushed(self):
        # Given
        fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        self.status()

        # When
        result = self.ship_with_hook("pr list", self.improve_command("dismiss", "1"))

        # Then
        self.assertStoppedAfterThePush(result)

    def test_given_state_that_breaks_before_the_push_when_shipping_then_nothing_is_published(self):
        # Given
        self.status()

        # When
        result = self.ship_with_hook("pr list", self.python_command(BREAK_FILE))

        # Then
        self.assertNotShipped()
        self.assertNotIn("Traceback", result.stderr)

    def test_given_state_that_breaks_during_the_push_when_shipping_then_no_pull_request_is_opened(self):
        # Given
        self.status()
        self.run_after_push(self.python_command(BREAK_FILE))

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(self.sandbox.prs(), [])
        self.assertNotIn("nothing was published", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_given_state_that_breaks_before_the_merge_when_shipping_then_the_pull_request_stays_open(self):
        # Given
        self.status()

        # When
        result = self.ship_with_hook("pr create", self.python_command(BREAK_FILE))

        # Then
        self.assertEqual([pull_request["state"] for pull_request in self.sandbox.prs()], ["OPEN"])
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [])
        self.assertNotIn("Traceback", result.stderr)

    def test_given_an_item_that_breaks_during_the_merge_when_shipping_then_the_merge_is_still_pinned(self):
        """R1-10: a merged fix without its pin would fail again on every later ship."""
        # Given
        self.status()

        # When
        result = self.ship_with_hook("pr merge", self.python_command(DROP_ITEM_STATE))

        # Then
        (pull_request,) = self.sandbox.prs()
        self.assertEqual(pull_request["state"], "MERGED")
        self.assertEqual(self.pinned_sha(), pull_request["mergeCommit"])
        self.assertNotIn("Traceback", result.stderr)


class RunLockTests(RecoveryTestCase):
    """R1-33."""

    def test_given_no_dismissed_ref_when_dismissed_then_the_run_lock_is_not_taken(self):
        # Given
        write_state(self.sandbox, item_document(1))

        # When
        self.dismiss(1)

        # Then
        self.assertEqual(self.item(1)["state"], "dismissed")
        self.assertFalse((self.sandbox.state / "worker.lock").exists(), "dismiss took the run lock")

    def test_given_a_dismissal_after_the_last_sweep_when_ship_ends_then_it_deletes_the_ref(self):
        # Given
        self.prepared_branch(files=AGENT_CHANGE)
        self.status()

        # When
        command = [sys.executable, "-c", SHIP_DISMISSED_BEFORE_THE_LOCK_IS_FREE, str(PLUGIN_ROOT),
                   str(PLUGIN_ROOT / IMPROVE)]
        result = subprocess.run(command, env=self.sandbox.env(), cwd=self.sandbox.root, capture_output=True, text=True,
                                timeout=60, check=False)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.item(1)["state"], "dismissed")
        self.assertEqual(self.quarantined(), {})
        self.assertTrue(lock_is_free(self.sandbox.state / "worker.lock"))

    def test_given_a_dismissed_ref_git_will_not_delete_when_shipped_then_ship_still_ends(self):
        """The recheck runs once, as R1-18 says for a review."""
        # Given
        head = self.prepared_branch()
        self.status()
        self.lock_ref(BRANCH)
        self.dismiss(1)

        # When
        self.improve("ship")

        # Then
        self.assertNotShipped(sha=head)


class UnreachableRepoTests(RecoveryTestCase):
    """R1-35: a checkout that can't be reached is listed as unreadable, and nothing else is affected."""

    def setUp(self):
        super().setUp()
        other = self.add_other_plugin()
        self.prepared_branch()
        self.prepare_other_branch()
        self.numbers = {item["repo"]: item["id"] for item in self.status()["items"]}
        self.kept = self.item(self.numbers[OTHER_PLUGIN])
        self.unreachable = self.make_unreachable(other)

    def assertOtherKept(self):
        self.assertEqual(self.item(self.numbers[OTHER_PLUGIN]), self.kept)

    def test_given_an_unreachable_checkout_when_commands_run_then_the_other_repo_can_be_listed_and_shipped(self):
        # When
        status = self.status(**self.unreachable)
        listing = self.improve(**self.unreachable)
        shown = self.improve("show", str(self.numbers[PLUGIN]), **self.unreachable)
        shipped = self.improve("ship", **self.unreachable)

        # Then
        self.assertIn("repo-unreadable", status["warnings"]["messages"])
        self.assertEqual({item["repo"] for item in status["items"]}, {PLUGIN, OTHER_PLUGIN})
        for result in (listing, shown, shipped):
            self.assertSucceeded(result)
        self.assertIn(f"can't read {OTHER_PLUGIN}; their items are shown as last seen", listing.stdout)
        self.assertState(self.numbers[PLUGIN], "done", "shipped")
        self.assertOtherKept()

    def test_given_an_unreachable_checkout_when_reviewed_then_the_other_repo_is_reviewed(self):
        # When
        self.review(S1, self.noted(finding("The cause to keep.", target=str(self.repo))), **self.unreachable)

        # Then
        self.assertItem(self.item(3), repo=PLUGIN, state="open")
        self.assertIn("The cause to keep.", self.item(3)["summary"])
        self.assertOtherKept()


class UnusualRefTests(RecoveryTestCase):
    """R1-35: one ref the loop can't fully read never stops the others."""

    def assertLaterReviewWorks(self, other):
        """After the fix run, a review handles its session for another repo, and nothing is left in staging."""
        self.review(S2, self.noted(finding("A later cause.", target=str(other))))
        self.assertEqual(self.sessions_run(), [fix_key(1), S2])
        self.assertNoStagingRefs()
        self.assertTrue([item for item in self.items().values()
                         if item["repo"] == OTHER_PLUGIN and "A later cause." in item["summary"]])

    def test_given_a_commit_date_without_a_utc_form_when_a_fix_is_kept_then_it_is_listed_without_a_date(self):
        # Given
        other = self.add_other_plugin()
        self.seed()

        # When
        self.prepare_fix(1, **UNCONVERTIBLE_DATE)

        # Then
        head = self.committed(BRANCH)
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): head})
        self.assertNoStagingRefs()
        self.assertItem(self.only_listed_item(), id=1, state="waiting", head=head, sessions=[EARLIER_SESSION])
        self.assertLaterReviewWorks(other)

    def test_given_a_ref_whose_date_has_no_utc_form_when_commands_run_then_every_item_still_works(self):
        # Given
        self.prepared_branch(extra_env=UNCONVERTIBLE_DATE)
        self.prepared_branch(loop_branch(PLUGIN, 1), {"docs/second.md": "Second.\n"})

        # When
        listed = self.listed()

        # Then
        dates = {self.item(number)["change"]["branch"]: item["date"] for number, item in listed.items()}
        self.assertIsNone(dates[BRANCH])
        self.assertIsNotNone(dates[loop_branch(PLUGIN, 1)])
        self.assertSucceeded(self.improve())
        self.assertSucceeded(self.improve("show", "1"))
        self.dismiss(1)
        self.assertEqual(set(self.listed()), {2})

    def test_given_a_branch_name_with_a_line_separator_when_a_fix_run_ends_then_the_named_fix_is_kept(self):
        # Given
        other = self.add_other_plugin()
        self.seed()

        # When
        self.prepare_fix(1, commits=[commit(BRANCH), commit(LINE_SEPARATOR_BRANCH, {"docs/odd.md": "Odd.\n"})])

        # Then
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): self.committed(BRANCH)})
        self.assertNoStagingRefs()
        self.assertItem(self.only_listed_item(), id=1, state="waiting", sessions=[EARLIER_SESSION])
        self.assertLaterReviewWorks(other)

    def quarantine_line_separator_branch(self):
        """Leave a normal fix and one whose ref name holds U+2028, as 0.2.81 could. Return both commits."""
        head = self.prepared_branch()
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, LINE_SEPARATOR_BRANCH, head)
        return head

    def test_given_a_quarantined_name_with_a_line_separator_when_dismissed_then_only_its_ref_is_deleted(self):
        # Given
        head = self.quarantine_line_separator_branch()

        # When
        self.assertEqual(set(self.listed()), {1, 2})
        self.assertSucceeded(self.improve())
        numbers = {item["change"]["branch"]: item["id"] for item in self.items().values()}
        self.assertEqual(set(numbers), {BRANCH, LINE_SEPARATOR_BRANCH})
        self.dismiss(numbers[LINE_SEPARATOR_BRANCH])

        # Then
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): head})
        self.assertEqual(set(self.listed()), {numbers[BRANCH]})

    def test_given_a_quarantined_name_with_a_line_separator_when_used_then_review_and_ship_still_work(self):
        # Given
        self.quarantine_line_separator_branch()

        # When
        self.review(S1, self.noted(finding("A later cause.", target=str(self.repo))))
        self.improve("ship")

        # Then
        self.assertIn(BRANCH, self.pull_request_heads())
        shipped = next(item for item in self.items().values() if (item["change"] or {}).get("branch") == BRANCH)
        self.assertItem(shipped, state="done", reason="shipped")
        self.assertTrue([item for item in self.items().values() if "A later cause." in item["summary"]])


class PrintedTextTests(RecoveryTestCase):
    def test_given_a_very_long_change_when_shown_then_its_last_line_is_printed(self):
        """R1-36: a cut diff would hide what the user is asked to approve."""
        # Given
        self.prepared_branch(files={"aaa.txt": "filler line\n" * 20000, "zzz.md": "The last line of the change.\n"})

        # When
        result = self.improve("show", "1")

        # Then
        self.assertSucceeded(result)
        self.assertIn("+The last line of the change.", result.stdout)

    def test_given_lone_surrogates_in_a_note_when_shown_then_the_rest_of_the_text_is_printed(self):
        """R1-36."""
        # Given a finding, and then its fix.
        self.review(S1, self.noted(finding("Cause \ud800start.", target=str(self.repo), source="docs/\udfffa.md")))
        self.prepare_fix(1, note={"tests": "42 \udc80passed"})

        # When
        listing, shown = self.improve(), self.improve("show", "1")

        # Then
        self.assertSucceeded(listing)
        self.assertSucceeded(shown)
        for text in ("Cause start.", "docs/a.md", "42 passed"):
            self.assertIn(text, shown.stdout)

    def test_given_control_characters_in_a_fetch_error_when_ship_cannot_start_then_they_are_not_printed(self):
        # Given a fix for GitHub, without which ship doesn't read the marketplace (H9 of Release 4.2).
        self.prepared_branch()
        self.status()
        write_executable(self.sandbox.bin / "git", f"""#!/bin/sh
if [ "$2" = {shlex.quote(str(self.marketplace))} ]; then
    case " $* " in
        *" fetch "*) printf '\\033]0;title\\007\\033[2J\\342\\200\\256fetch refused\\n' >&2; exit 128 ;;
    esac
fi
exec {shlex.quote(REAL_GIT)} "$@"
""")

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("cannot ship:", result.stderr)
        self.assertIn("fetch refused", result.stderr)
        for character in ("\x1b", "\x07", "\u202e"):
            self.assertNotIn(character, result.stdout + result.stderr)

    # A remote's URL with a token as its user name, as its password and in its query.
    TOKEN_URLS = ("https://{token}@{path}", "https://user:{token}@{path}", "https://{path}?private_token={token}")

    def refuse(self, checkout, subcommand, url):
        """Make the sandbox's git refuse this command in the checkout as git does, naming the remote's URL, and serve
        the plugin's origin from its local repository for every other command. `git remote get-url` still prints it."""
        local = f"url.{fixtures.bare_path(self.sandbox, PLUGIN).as_uri()}.insteadOf={url}"
        write_executable(self.sandbox.bin / "git", f"""#!/bin/sh
case " $* " in
    *" {subcommand} "*)
        if [ "$2" = {shlex.quote(str(checkout))} ]; then
            printf '%s\\n' {shlex.quote(f"fatal: unable to access '{url}': refused for the test")} >&2; exit 128
        fi ;;
esac
case " $* " in
    *" fetch "*|*" push "*|*" ls-remote "*) exec {shlex.quote(REAL_GIT)} -c {shlex.quote(local)} "$@" ;;
esac
exec {shlex.quote(REAL_GIT)} "$@"
""")

    def assertNoToken(self, token, *results):
        for result in results:
            self.assertNotIn(token, result.stdout + result.stderr)
            self.assertNotIn("Traceback", result.stderr)

    @contextmanager
    def in_token_world(self, form, host="github.com", **case):
        """A subtest with a sandbox of its own, whose plugin checkout has one prepared fix. Give the token, the URL's
        host and path, and the URL, which the caller gives to a remote."""
        with self.subTest(host=host, form=form, **case):
            self.sandbox = self.new_sandbox()
            self.repo, self.marketplace = self.build_world(self.sandbox)
            self.clone = fixtures.clone_path(self.sandbox, PLUGIN)
            self.prepared_branch()
            # Without the rule that serves https://github.com/, `git remote get-url` prints the URL as it is set.
            for scope in ("--global", "--local"):
                fixtures.git(self.sandbox, self.repo, "config", scope, "--remove-section",
                             f"url.{self.sandbox.remotes.as_uri()}/")
            token, path = "tok" + "en-SECRET-1", f"{host}/{fixtures.OWNER}/{PLUGIN}.git"
            yield token, path, form.format(token=token, path=path)

    def test_given_a_token_in_origins_url_when_a_push_or_fetch_fails_then_only_the_host_and_path_are_printed(self):
        """R4-A28, H10."""
        hosts = ("github.com", "git.example.invalid")
        for subcommand, host, form in itertools.product(("fetch", "push"), hosts, self.TOKEN_URLS):
            with self.in_token_world(form, host, command=subcommand) as (token, path, url):
                # Given
                fixtures.git(self.sandbox, self.repo, "remote", "set-url", "origin", url)
                self.refuse(self.repo, subcommand, url)

                # When
                result = self.improve("ship")

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNoToken(token, result, self.improve("show", "1"))
                self.assertIn("refused for the test", result.stdout + result.stderr)
                self.assertIn(path, result.stdout + result.stderr)

    def test_given_a_token_in_the_marketplaces_url_when_its_fetch_fails_then_it_is_not_printed(self):
        """R4-A28, H10."""
        for form in self.TOKEN_URLS:
            with self.in_token_world(form) as (token, path, url):
                # Given
                self.refuse(self.marketplace, "fetch", url)

                # When
                result = self.improve("ship")

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNoToken(token, result)
                self.assertIn("refused for the test", result.stderr)
                self.assertIn(path, result.stderr)

    def test_given_a_token_in_origins_url_when_no_marketplace_entry_matches_then_only_owner_and_name_are_printed(self):
        """R4-A28, H10."""
        for form in self.TOKEN_URLS:
            with self.in_token_world(form) as (token, _path, url):
                # Given a marketplace that lists another plugin only.
                entry = fixtures.marketplace_entry("other", f"https://github.com/{fixtures.OWNER}/other-plugin.git")
                text = json.dumps(fixtures.marketplace_document([entry]))
                fixtures.push_upstream_commit(self.sandbox, fixtures.MARKETPLACE_NAME,
                                              {".claude-plugin/marketplace.json": text})
                fixtures.git(self.sandbox, self.repo, "remote", "set-url", "origin", url)
                self.refuse(self.repo, "nothing", url)

                # When
                result = self.improve("ship")

                # Then
                self.assertEqual([entry["state"] for entry in self.sandbox.prs()], ["MERGED"], result.stdout)
                self.assertNoToken(token, result)
                self.assertRegex(result.stdout, rf"no marketplace entry matches (?:{fixtures.OWNER}/{PLUGIN}|origin)\b")

    def test_given_tests_that_fail_when_shipped_then_the_report_keeps_their_lines(self):
        # Given
        failing = fixtures.FAILING_TEST.replace("'broken'", "'first\\n\\x1b[31msecond'")
        self.prepared_branch(files={"tests/test_bad.py": failing})

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stderr)
        lines = result.stdout.splitlines()
        self.assertTrue(lines[0].startswith(f"{PLUGIN} {BRANCH}: failed: tests failed"), lines[0])
        for line in ("AssertionError: first", "[31msecond"):
            self.assertRegex(result.stdout, rf"(?m)^ +{re.escape(line)}$")
        self.assertNotIn("\x1b", result.stdout)

    def test_given_test_output_that_imitates_an_outcome_when_shipped_then_only_the_real_one_starts_a_line(self):
        """R1-52."""
        # Given
        forged = f"{PLUGIN} {loop_branch(PLUGIN, 1)}: merged"
        self.prepared_branch(files={"tests/test_bad.py": fixtures.FAILING_TEST.replace("broken", f"x\\n{forged}")})

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(forged, result.stdout)
        outcomes = [line.split(": ")[0] for line in result.stdout.split("\n") if line.startswith(PLUGIN)]
        self.assertEqual(outcomes, [f"{PLUGIN} {BRANCH}"])


class HandEditedStateTests(RecoveryTestCase):
    """R1-37."""

    def write_items(self, items, next_id):
        document = {**self.stored_state(), "items": items, "next_id": next_id}
        self.state_file("state.json").write_text(json.dumps(document), encoding="utf-8")

    def test_given_an_item_of_the_wrong_shape_when_a_command_runs_then_it_names_the_file_and_keeps_it(self):
        # Given
        self.prepared_branch()
        self.status()
        item = self.item(1)
        shapes = {
            "no state": {name: value for name, value in item.items() if name != "state"},
            "a list as state": {**item, "state": ["open"]},
            "a list as reason": {**item, "reason": ["ready-to-ship"]},
            "text for an item": "a fix",
        }
        for name, shape in shapes.items():
            self.write_items({"1": shape}, 2)
            before = self.state_file("state.json").read_bytes()
            for arguments in ((), ("show", "1"), ("dismiss", "1"), ("ship",)):
                with self.subTest(shape=name, arguments=arguments):
                    # When
                    result = self.improve(*arguments)

                    # Then
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn("state.json", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertEqual(self.state_file("state.json").read_bytes(), before)
        self.assertNotShipped()

    def test_given_a_repo_that_is_not_text_when_a_command_runs_then_it_names_the_file_and_keeps_it(self):
        # Given
        self.prepared_branch()
        self.status()
        for repo in ([PLUGIN], {"key": PLUGIN}, 7):
            self.write_items({"1": {**self.item(1), "repo": repo}}, 2)
            before = self.state_file("state.json").read_bytes()
            for arguments in ((), ("show", "1"), ("dismiss", "1"), ("ship",)):
                with self.subTest(repo=repo, arguments=arguments):
                    # When
                    result = self.improve(*arguments)

                    # Then
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn("state.json", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                    self.assertEqual(self.state_file("state.json").read_bytes(), before)
        self.assertNotShipped()

    def test_given_an_item_of_the_wrong_shape_when_reviewed_then_no_review_starts(self):
        # Given
        write_state(self.sandbox, item_document(1, reason=["odd"]))
        self.add_session(S1, self.repo)

        # When / Then
        self.assertReviewRefused(self.review_command(S1), "state.json")

    def test_given_a_next_id_already_used_when_an_item_is_added_then_no_item_is_replaced(self):
        # Given
        for next_id in (1, 5):
            with self.subTest(next_id=next_id):
                write_state(self.sandbox, item_document(1), item_document(5))
                kept = self.items()
                self.write_items(kept, next_id)

                # When
                self.review(session_id(f"s{next_id}"), self.noted(finding("A new cause.", target=str(self.repo))))

                # Then
                items = self.items()
                self.assertEqual(set(items), {"1", "5", "6"})
                self.assertEqual({number: items[number] for number in kept}, kept)
                self.assertIn("A new cause.", items["6"]["summary"])
                self.assertEqual(self.stored_state()["next_id"], 7)


class SessionStartTests(RecoveryTestCase):
    def test_given_an_item_with_an_unusable_label_when_a_session_starts_then_the_others_are_counted(self):
        # Given
        odd, *others = status_items(finding=1, approval=1, question=1)
        odd["label"] = ["finding"]
        write_status(self.sandbox, status_document([odd, *others], failed_runs=1))

        # When
        result = self.run_command(HOOK_START, stdin="{}", env=self.hook_env())

        # Then
        self.assertSucceeded(result)
        message = json.loads(result.stdout or "{}").get("systemMessage", "")
        self.assertIn("Improvement loop: 1 fix needs your OK, 1 question - run `improve` to see them", message)
        self.assertIn("1 loop run(s) failed", message)

    def message_for(self, document):
        write_status(self.sandbox, document)
        result = self.run_command(HOOK_START, stdin="{}", env=self.hook_env())
        self.assertSucceeded(result)
        return json.loads(result.stdout or "{}").get("systemMessage", "")

    def test_given_expired_findings_when_a_session_starts_then_their_count_joins_the_others(self):
        """R4-A63, K18."""
        for label, items, others in (("alone", [], ()), ("with a finding", status_items(finding=1), ("1 finding",))):
            with self.subTest(label):
                # When
                message = self.message_for({**status_document(items), "expired": 5})

                # Then
                for part in ("5 findings expired", *others):
                    self.assertRegex(message, rf"(?<!\w){part}(?!\w)")

    def test_given_no_usable_count_of_expired_findings_when_a_session_starts_then_nothing_is_said(self):
        """An earlier version's status.json has no count."""
        for expired in (None, 0, -1, True, "5", [5]):
            with self.subTest(expired=expired):
                # When / Then
                document = status_document() if expired is None else {**status_document(), "expired": expired}
                self.assertEqual(self.message_for(document), "")


if __name__ == "__main__":
    unittest.main()
