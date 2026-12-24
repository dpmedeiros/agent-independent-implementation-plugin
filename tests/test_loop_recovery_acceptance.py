"""Black-box regressions for the improvement loop when something goes wrong part way: a note that can't be applied, refs
git refuses to change, a dismissal in the middle of a ship, one bad repo or ref, and state files nobody can use.

They run the loop's commands and its worker as subprocesses, like tests/test_loop_items_acceptance.py. R1-n names a
choice in section 14 of docs/design/improvement-loop-redesign.md.
"""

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
    BRANCH, HOOK_START, IMPROVE, PLUGIN, WORKER, calls_named, item_document, lock_is_free, loop_branch, process_alive,
    status_document, status_items, stop_process, wait_until, write_state, write_status,
)
from test_loop_items_acceptance import (  # noqa: E402
    AGENT_CHANGE, FOUND_OUTSIDE, OTHER_PLUGIN, SPAWN_LOG_HOOK, ReviewTestCase, commit, finding,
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
# Loaded by Python at its start: a rename from queue/processing/ to queue/failed/ fails as between two disks.
RENAMES_TO_FAILED_CROSS_DISKS = """
import errno, os
from pathlib import Path

def between_disks(rename):
    def renamed(source, target, **options):
        if (Path(source).parent.name, Path(target).parent.name) == ("processing", "failed"):
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV), str(source), None, str(target))
        return rename(source, target, **options)
    return renamed

os.rename, os.replace = between_disks(os.rename), between_disks(os.replace)
"""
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
    def queue_files(self):
        """Every queued session file, by its path under queue/."""
        queue = self.sandbox.state / "queue"
        return {str(path.relative_to(queue)) for path in queue.rglob("*.json")}

    def sessions_run(self):
        return [entry["session"] for entry in self.sandbox.claude_runs()]

    def noted_sessions(self):
        return [note["session"] for note in read_json_lines(self.sandbox.state / "notes.jsonl")]

    def ref(self, branch, name=PLUGIN):
        return fixtures.quarantine_ref(name, branch)

    def lock_ref(self, branch):
        """Make git refuse every change of a branch's quarantine ref until the returned file is deleted."""
        lock = self.repo / ".git" / f"{self.ref(branch)}.lock"
        lock.touch()
        return lock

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
    """R1-29: a note is recorded before it is applied, so a session never runs twice."""

    def setUp(self):
        super().setUp()
        self.status()

    def review_while_broken(self, note, commits, break_state, repair):
        """Review session s1, with the state broken from the end of the agent's work until the worker ends."""
        worker, release = self.start_gated_review("s1", note, commits)
        break_state()
        try:
            release()
            self.finish(worker)
        finally:
            repair()

    def assertFailedOnceAndFixKept(self):
        """The next worker doesn't run s1 again, and the fix it prepared is listed."""
        self.assertEqual(self.noted_sessions(), ["s1"])
        self.assertEqual(self.queue_files(), {"failed/s1.json"})
        self.review("s2", CLEAN)
        self.assertEqual(self.sessions_run(), ["s1", "s2"])
        self.assertEqual(self.noted_sessions(), ["s1", "s2"])
        head = self.committed(BRANCH)
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): head})
        self.assertNoStagingRefs()
        status = self.status()
        (item,) = status["items"]
        self.assertItem(item, label="approval", state="waiting", head=head)
        self.assertEqual(self.item(item["id"])["summary"], FOUND_OUTSIDE)
        self.assertEqual(status["warnings"]["failed_runs"], 1)

    def fix(self, cause="The guide repeats a step."):
        return self.changed(finding(cause, target=str(self.repo), branch=BRANCH))

    def test_given_a_config_that_breaks_during_a_run_when_it_ends_then_the_session_fails_once_and_its_fix_is_kept(self):
        # Given
        path = self.state_file("config.toml")
        config = path.read_text(encoding="utf-8")
        unnamed = commit(loop_branch(PLUGIN, 1), {"docs/unnamed.md": "Unnamed.\n"})

        # When
        self.review_while_broken(self.fix(), [commit(BRANCH), unnamed],
                                 lambda: path.write_text(config + "\nmodel = \n", encoding="utf-8"),
                                 lambda: path.write_text(config, encoding="utf-8"))

        # Then
        self.assertFailedOnceAndFixKept()
        self.assertIn("config.toml", self.state_file("logs/worker.log").read_text(encoding="utf-8"))

    @unittest.skipIf(os.geteuid() == 0, "root can write to a read-only directory")
    def test_given_state_that_cannot_be_saved_when_a_run_ends_then_the_session_fails_once_and_its_fix_is_kept(self):
        # When
        self.review_while_broken(self.fix(), [commit(BRANCH)], lambda: self.sandbox.state.chmod(0o500),
                                 lambda: self.sandbox.state.chmod(0o700))

        # Then
        self.assertFailedOnceAndFixKept()

    def test_given_published_json_that_breaks_during_a_run_when_it_ends_then_the_session_fails_once(self):
        """R1-34."""
        # Given
        published = fixtures.published_file(self.sandbox)

        # When
        self.review_while_broken(self.fix(), [commit(BRANCH)],
                                 lambda: published.write_text("{broken", encoding="utf-8"), published.unlink)

        # Then
        self.assertFailedOnceAndFixKept()

    def test_given_a_branch_whose_ref_exists_when_applying_fails_then_that_ref_is_not_replaced(self):
        # Given
        existing = self.prepared_branch()
        self.status()
        before = self.item(1)
        path = self.state_file("config.toml")
        config = path.read_text(encoding="utf-8")

        # When
        self.review_while_broken(self.fix(), [commit(BRANCH, {"docs/clash.md": "Clash.\n"})],
                                 lambda: path.write_text("repos = [", encoding="utf-8"),
                                 lambda: path.write_text(config, encoding="utf-8"))

        # Then
        self.assertEqual(self.noted_sessions(), ["s1"])
        self.assertEqual(self.queue_files(), {"failed/s1.json"})
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): existing})
        self.status()
        self.assertEqual(self.items(), {"1": before})

    def test_given_a_session_directory_that_cannot_be_read_when_reviewed_then_its_finding_is_kept_in_one_run(self):
        # Given
        directory = self.sandbox.root / "private" / "project"
        directory.mkdir(parents=True)
        unreachable = self.make_unreachable(directory.parent)

        # When
        self.review("s1", self.fix("The cause to keep."), [commit(BRANCH)], cwd=directory, **unreachable)
        self.review("s2", CLEAN, **unreachable)

        # Then
        self.assertEqual(self.sessions_run(), ["s1", "s2"])
        self.assertEqual(self.noted_sessions(), ["s1", "s2"])
        self.assertEqual(self.queue_files(), set())
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): self.committed(BRANCH)})
        self.assertItem(self.only_listed_item(), label="approval", state="waiting", sessions=["s1"])
        self.assertIn("The cause to keep.", self.item(1)["summary"])

    def test_given_published_json_that_does_not_parse_when_first_loaded_then_the_worker_runs_no_claude(self):
        """R1-34: a first load would number items without knowing which fixes were published."""
        # Given
        for name in ("state.json", "status.json"):
            self.state_file(name).unlink()
        published = fixtures.published_file(self.sandbox)
        published.write_text("{broken", encoding="utf-8")
        self.queue_session("s1")
        environment = self.review_environment("s1", self.fix("The cause to keep."), [commit(BRANCH)])

        # When
        self.assertSucceeded(self.run_command(WORKER, env=self.sandbox.env(**environment)))

        # Then
        self.assertEqual(self.sessions_run(), [])
        self.assertEqual(self.queue_files(), {"s1.json"})
        self.assertIn("published.json", self.state_file("logs/worker.log").read_text(encoding="utf-8"))
        published.unlink()
        self.assertSucceeded(self.run_command(WORKER, env=self.sandbox.env(**environment)))
        self.assertEqual(self.sessions_run(), ["s1"])
        self.assertIn("The cause to keep.", self.item(1)["summary"])


class DismissedFixTests(RecoveryTestCase):
    """R1-30: a dismissed fix is never published, whatever a later review says about the same problem."""

    def setUp(self):
        super().setUp()
        self.head = self.prepared_branch()
        self.status()

    def review_during_dismissal(self, note, commits=(), lock=False):
        """Dismiss item 1 while s1 is reviewed, so no sweep has deleted its ref when the note is applied."""
        worker, release = self.start_gated_review("s1", note, commits)
        self.dismiss(1, "wrong fix")
        ref_lock = self.lock_ref(BRANCH) if lock else None
        release()
        self.assertSucceeded(self.finish(worker))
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

    def test_given_a_dismissed_ref_git_will_not_delete_when_the_problem_recurs_then_a_related_finding_is_made(self):
        # When
        ref_lock = self.review_during_dismissal(
            self.noted(finding("It came back.", target=str(self.repo), same_as=1)), lock=True)

        # Then
        self.assertStaysDismissed(ref_lock)
        self.assertItem(self.item(2), state="open", related=1, change=None)
        self.assertIn("It came back.", self.item(2)["summary"])
        self.assertEqual(set(self.listed()), {2})

    def test_given_a_dismissed_ref_git_will_not_delete_when_a_new_fix_comes_then_the_finding_has_no_change(self):
        """Git refuses the whole transaction, the new branch's ref included."""
        # Given
        new = loop_branch(PLUGIN, 1)

        # When
        ref_lock = self.review_during_dismissal(
            self.changed(finding(target=str(self.repo), same_as=1, branch=new)), [commit(new)], lock=True)

        # Then
        self.assertStaysDismissed(ref_lock)
        self.assertItem(self.item(2), state="open", related=1, change=None)

    def test_given_two_findings_that_name_a_dismissed_fix_when_applied_then_only_the_new_fix_can_ship(self):
        # Given
        new, target = loop_branch(PLUGIN, 1), str(self.repo)

        # When
        self.review_during_dismissal(
            self.changed(finding(target=target, same_as=1, branch=new), finding(target=target, same_as=1)),
            [commit(new, {"docs/new.md": "New.\n"})])

        # Then
        self.assertEqual(self.quarantined(), {self.ref(new): self.committed(new)})
        self.assertItem(self.item(1), state="waiting", reason="ready-to-ship")
        self.assertItem(self.item(1)["change"], branch=new)
        self.assertSucceeded(self.improve("ship"))
        self.assertEqual(self.pull_request_heads(), [new])
        self.assertIsNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))

    def assertOnlyRelated(self, summary):
        """Item 1 stays dismissed with its change, and the finding is a separate item that relates to it."""
        self.assertItem(self.item(1), state="dismissed")
        self.assertItem(self.item(1)["change"], branch=BRANCH, head=self.head)
        self.assertItem(self.item(2), state="open", related=1, change=None)
        self.assertIn(summary, self.item(2)["summary"])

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
        self.review("s1", self.noted(finding("It came back.", target=str(self.repo), same_as=1)))
        first, second = self.improve("ship"), self.improve("ship")

        # Then
        self.assertNeverPublished(main, pin)
        self.assertOnlyRelated("It came back.")
        for result in (first, second):
            self.assertNotIn("Traceback", result.stderr)

    def test_given_a_published_fix_that_was_dismissed_when_a_new_fix_comes_then_only_the_new_one_can_ship(self):
        """R1-38."""
        # Given
        new = loop_branch(PLUGIN, 1)
        fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        self.dismiss(1, "wrong fix")
        self.assertEqual(self.quarantined(), {})

        # When
        self.review("s1", self.changed(finding(target=str(self.repo), same_as=1, branch=new)),
                    [commit(new, {"docs/new.md": "New.\n"})])
        self.improve("ship")

        # Then
        self.assertNotIn(BRANCH, self.pull_request_heads())
        self.assertItem(self.item(1), state="dismissed")
        self.assertItem(self.item(1)["change"], branch=BRANCH, head=self.head)
        self.assertItem(self.item(2), related=1)

    def test_given_a_checkout_that_is_away_when_the_problem_recurs_then_the_dismissed_fix_never_ships(self):
        """R1-38: a ref that can't be read isn't a ref that is gone."""
        # Given
        main, pin = fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main"), self.pinned_sha()
        worker, release = self.start_gated_review(
            "s1", self.noted(finding("It came back.", target=str(self.repo), same_as=1)))
        self.dismiss(1, "wrong fix")
        away = self.repo.with_name("away")

        # When
        self.repo.rename(away)
        try:
            release()
            self.assertSucceeded(self.finish(worker))
        finally:
            away.rename(self.repo)

        # Then
        self.assertOnlyRelated("It came back.")
        self.assertEqual(set(self.listed()), {2})
        self.improve("ship")
        self.assertNeverPublished(main, pin)
        self.assertNotShipped()
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(self.item(1)["state"], "dismissed")


class UnparseablePublishedTests(RecoveryTestCase):
    """R1-39: while published.json doesn't parse, the worker runs nothing and ship neither ships nor replaces it."""

    BROKEN = '{"other-plugin/auto-improve/x": {"branch": "auto-improve/x"},}'

    def setUp(self):
        super().setUp()
        self.published = fixtures.published_file(self.sandbox)

    def break_published(self):
        self.published.write_text(self.BROKEN, encoding="utf-8")

    def assertBrokenFileKept(self):
        self.assertEqual(self.published.read_text(encoding="utf-8"), self.BROKEN)

    def queue_two_sessions(self):
        """Queue s1 and s2. Return the environment in which each one's agent reports a finding."""
        self.queue_session("s1")
        self.queue_session("s2", queued_at="2026-01-03T03:04:05+00:00")
        notes = {session: [{"session": session, **self.noted(finding(f"Cause {session}.", target=str(self.repo)))}]
                 for session in ("s1", "s2")}
        return self.review_environment("s1", None, STUB_CLAUDE_NOTE=json.dumps(notes))

    def run_worker(self, environment):
        self.assertSucceeded(self.run_command(WORKER, env=self.sandbox.env(**environment)))

    def test_given_items_and_a_broken_file_when_the_worker_runs_then_the_queue_waits_until_it_is_repaired(self):
        # Given
        self.prepared_branch()
        self.status()
        items = self.items()
        environment = self.queue_two_sessions()
        self.break_published()

        # When
        self.run_worker(environment)

        # Then
        self.assertEqual(self.sessions_run(), [])
        self.assertEqual(self.queue_files(), {"s1.json", "s2.json"})
        self.assertEqual(self.items(), items)
        self.assertBrokenFileKept()
        self.assertIn("published.json", self.state_file("logs/worker.log").read_text(encoding="utf-8"))
        self.published.unlink()
        self.run_worker(environment)
        self.assertEqual(self.sessions_run(), ["s1", "s2"])
        self.assertEqual(self.queue_files(), set())

    def test_given_a_file_that_breaks_during_a_session_when_it_ends_then_the_next_session_waits(self):
        # Given
        self.status()
        environment = self.queue_two_sessions()
        gate = {name: str(self.sandbox.root / f"gate.{name}") for name in ("ready", "release")}
        worker = self.start(WORKER, **environment, STUB_CLAUDE_GATE=json.dumps({**gate, "on": "s1"}))
        self.addCleanup(self.stop_agent_of, worker)
        self.assertTrue(wait_until(Path(gate["ready"]).exists, 20), "the agent did not start")

        # When
        self.break_published()
        Path(gate["release"]).touch()
        self.assertSucceeded(self.finish(worker))

        # Then
        self.assertEqual(self.sessions_run(), ["s1"])
        self.assertEqual(self.queue_files(), {"failed/s1.json", "s2.json"})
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

    def other_fix(self):
        return self.changed(finding("Another problem.", target=str(self.repo), branch=BRANCH))

    def assertDismissedFixNeverShips(self):
        for _ in range(2):
            self.assertNotIn("Traceback", self.improve("ship").stderr)
        self.assertEqual(self.sandbox.prs(), [])
        self.assertEqual((fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main"), self.pinned_sha()), self.before)
        self.assertEqual(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"), self.pushed)
        self.assertEqual(self.item(1)["state"], "dismissed")

    def test_given_a_note_that_names_a_pushed_branch_when_applied_then_only_its_finding_is_kept(self):
        # When
        self.review("s1", self.other_fix(), [commit(BRANCH, self.OTHER_FILES)])

        # Then
        self.assertDismissedFixNeverShips()
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertItem(self.item(2), state="open", change=None)
        self.assertIn("Another problem.", self.item(2)["summary"])

    def test_given_a_note_that_cannot_be_applied_when_it_names_a_pushed_branch_then_the_branch_is_not_kept(self):
        """R1-29's fallback gives a branch a quarantine ref without the item list."""
        # Given
        path = self.state_file("config.toml")
        config = path.read_text(encoding="utf-8")
        worker, release = self.start_gated_review("s1", self.other_fix(), [commit(BRANCH, self.OTHER_FILES)])

        # When
        path.write_text(config + "\nmodel = \n", encoding="utf-8")
        try:
            release()
            self.finish(worker)
        finally:
            path.write_text(config, encoding="utf-8")

        # Then
        self.assertEqual(self.queue_files(), {"failed/s1.json"})
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertDismissedFixNeverShips()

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

    def test_given_a_dismissed_unpublished_fix_when_a_note_reuses_its_name_then_only_the_finding_is_kept(self):
        # Given
        self.prepared_branch()
        self.status()
        self.dismiss(1, "wrong fix")

        # When
        self.review("s1", self.changed(finding("Another problem.", target=str(self.repo), branch=BRANCH)),
                    [commit(BRANCH, {"docs/other.md": "Other.\n"})])
        result = self.improve("ship")

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()
        self.assertItem(self.item(1), state="dismissed")
        self.assertItem(self.item(2), state="open", change=None)
        self.assertIn("Another problem.", self.item(2)["summary"])
        self.assertNotIn("dismissed while it shipped", result.stdout)

    def test_given_a_note_that_joins_a_dismissed_fix_and_reuses_its_name_when_applied_then_a_later_fix_ships(self):
        """R1-59: the branch is dropped, and the item the finding joins holds no name back."""
        # Given
        self.prepared_branch()
        self.status()
        self.dismiss(1, "wrong fix")
        new, target = loop_branch(PLUGIN, 1), str(self.repo)

        # When
        self.review("s1", self.changed(finding("It came back.", target=target, same_as=1, branch=BRANCH)),
                    [commit(BRANCH, {"docs/other.md": "Other.\n"})])

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(set(self.items()), {"1"})
        self.assertItem(self.item(1), state="open", change=None, count=2)
        self.review("s2", self.changed(finding("Again.", target=target, same_as=1, branch=new)),
                    [commit(new, {"docs/new.md": "New.\n"})])
        self.assertSucceeded(self.improve("ship"))
        self.assertEqual([(entry["head"], entry["state"]) for entry in self.sandbox.prs()], [(new, "MERGED")])
        self.assertState(1, "done", "shipped")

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
    """R1-60: a file in the agent's clone that never ends can't stop the worker."""

    HUNG_SECONDS = 10

    def git_processes(self):
        """The ids of running git processes that name a path of this test's sandbox."""
        listing = subprocess.run(["ps", "-axww", "-o", "pid=,args="], capture_output=True, text=True, timeout=30,
                                 check=True).stdout
        lines = [line.split(None, 1) for line in listing.splitlines() if str(self.sandbox.root) in line]
        return [int(pid) for pid, command in lines if re.search(r"(^|/)git\b", command.split(" ")[0])]

    def stop_git(self):
        for pid in self.git_processes():
            stop_process(pid)

    def assertImportGivesUp(self, relative):
        """Review s1, whose clone holds a FIFO in place of a file git reads, with s2 queued behind it."""
        # Given
        self.status()
        self.queue_session("s1")
        self.queue_session("s2", queued_at="2026-01-03T03:04:05+00:00")
        note = {"session": "s1", **self.changed(finding("The cause to keep.", target=str(self.repo), branch=BRANCH))}
        notes = {"s1": [note], "s2": [{"session": "s2", **CLEAN}]}
        gate = {name: str(self.sandbox.root / f"gate.{name}") for name in ("ready", "release")}
        self.addCleanup(self.stop_git)
        worker = self.start(WORKER, **self.review_environment(
            "s1", None, [commit(BRANCH, session="s1")], STUB_CLAUDE_NOTE=json.dumps(notes),
            STUB_CLAUDE_GATE=json.dumps({**gate, "on": "s1"}), IMPROVEMENT_LOOP_IMPORT_TIMEOUT="1"))
        self.addCleanup(self.stop_agent_of, worker)
        self.assertTrue(wait_until(Path(gate["ready"]).exists, 20), "the agent did not start")
        (clone,) = self.sandbox.claude_runs()[0]["clones"]
        path = Path(clone) / ".git" / relative
        path.unlink(missing_ok=True)
        os.mkfifo(path)

        # When
        Path(gate["release"]).touch()
        try:
            worker.communicate(timeout=self.HUNG_SECONDS)
        except subprocess.TimeoutExpired:
            self.fail(f"the worker still waits for the import after {self.HUNG_SECONDS} seconds")

        # Then
        self.assertEqual(worker.returncode, 0)
        self.assertTrue(wait_until(lambda: not self.git_processes(), 5), "a git process was left running")
        self.assertEqual(self.sessions_run(), ["s1", "s2"])
        self.assertEqual(self.noted_sessions(), ["s1", "s2"])
        self.assertEqual(self.queue_files() - {"failed/s1.json"}, set())
        self.assertEqual(self.quarantined(), {})
        self.assertNoStagingRefs()

    def test_given_a_head_file_that_never_ends_when_reviewed_then_the_import_fails_and_the_queue_moves_on(self):
        self.assertImportGivesUp("HEAD")

    def test_given_a_config_file_that_never_ends_when_reviewed_then_the_import_fails_and_the_queue_moves_on(self):
        self.assertImportGivesUp("config")

    def test_given_packed_refs_that_never_end_when_reviewed_then_the_import_fails_and_the_queue_moves_on(self):
        self.assertImportGivesUp("packed-refs")

    def test_given_a_branch_file_that_never_ends_when_reviewed_then_the_import_fails_and_the_queue_moves_on(self):
        self.assertImportGivesUp(f"refs/heads/{BRANCH}")


class FailedSessionTests(RecoveryTestCase):
    """R1-66: one session never holds up the queue."""

    def setUp(self):
        super().setUp()
        self.runs = self.sandbox.state / "runs"
        self.addCleanup(self.remove_runs)

    def remove_runs(self):
        for command in (["chmod", "-R", "u+rwX"], ["rm", "-rf"]):
            subprocess.run([*command, str(self.runs)], capture_output=True, timeout=60)

    def run_worker(self, **env):
        notes = {name: [{"session": name, **CLEAN}] for name in ("s1", "s2")}
        environment = self.review_environment("s1", None, STUB_CLAUDE_NOTE=json.dumps(notes), **env)
        self.assertSucceeded(self.run_command(WORKER, env=self.sandbox.env(**environment)))

    def assertSettled(self, *files):
        """The queue holds only these files, and a later worker finds nothing to run or move."""
        self.assertEqual(self.queue_files(), set(files))
        ran = self.sessions_run()
        self.run_worker()
        self.assertEqual((self.queue_files(), self.sessions_run()), (set(files), ran))

    def test_given_a_read_only_run_directory_when_its_session_is_queued_again_then_both_sessions_are_settled(self):
        # Given an agent that deletes its clones and makes its run directory read-only.
        worker, release = self.start_gated_review("s1", CLEAN)
        shutil.rmtree(self.runs / "s1" / "clones")
        (self.runs / "s1").chmod(0o500)
        release()
        self.assertEqual(self.finish(worker).returncode, 0)
        self.assertEqual(self.noted_sessions(), ["s1"])
        self.queue_session("s1", queued_at="2098-01-02T03:04:05+00:00")
        self.queue_session("s2", queued_at="2099-01-02T03:04:05+00:00")

        # When
        self.run_worker()

        # Then
        self.assertEqual(self.sessions_run()[-1], "s2")
        self.assertSettled(*self.queue_files() & {"failed/s1.json"})

    def test_given_an_unexpected_error_in_one_session_when_the_worker_runs_then_it_fails_and_the_next_one_runs(self):
        # Given a directory where the session's log belongs.
        (self.sandbox.state / "logs" / "s1.log").mkdir(parents=True)
        self.queue_session("s1")
        self.queue_session("s2", queued_at="2026-01-03T03:04:05+00:00")

        # When
        self.run_worker()

        # Then
        self.assertEqual(self.sessions_run(), ["s2"])
        self.assertSettled("failed/s1.json")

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
        self.queue_session("s1")

        # When
        self.run_worker()

        # Then
        self.assertEqual(self.sessions_run(), ["s1"])
        self.assertTrue(self.runs.is_symlink(), "the link was replaced")
        self.assertEqual(self.sandbox.snapshot(target), before)
        self.assertFalse((target / "s1").exists(), "the run directory was left")
        self.assertSettled()
        self.assertEqual(self.sandbox.snapshot(target), before)

    def test_given_a_linked_runs_directory_with_a_leftover_of_the_session_when_it_runs_then_nothing_is_reused(self):
        """R1-81."""
        # Given
        target = self.link_runs()
        stale = json.dumps({"session": "s1", "verdict": "note-only", "cause": "stale"}) + "\n"
        fixtures.write_files(target, {"notes.txt": "mine\n", "s1/note.jsonl": stale, "s1/clones/x.txt": "left\n"})
        self.queue_session("s1")

        # When
        self.run_worker()

        # Then
        notes = read_json_lines(self.sandbox.state / "notes.jsonl")
        self.assertEqual([(note["session"], note["verdict"]) for note in notes], [("s1", "clean")])
        self.assertTrue((target / "notes.txt").is_file(), "a file the loop never made was deleted")
        self.assertSettled()

    def test_given_an_ordinary_runs_directory_when_the_worker_starts_then_it_is_emptied(self):
        # Given
        fixtures.write_files(self.runs, {"old/clones/x.txt": "left\n", "notes.txt": "left\n"})

        # When
        self.run_worker()

        # Then
        self.assertEqual(list(self.runs.iterdir()), [])

    def test_given_a_runs_link_without_its_target_when_the_worker_starts_then_it_says_so_and_leaves_the_queue(self):
        """R1-81: the other disk may only be unplugged."""
        # Given
        target = self.link_runs()
        self.queue_session("s1")
        self.queue_session("s2", queued_at="2026-01-03T03:04:05+00:00")

        # When
        self.run_worker()

        # Then
        self.assertTrue(self.runs.is_symlink(), "the link was replaced")
        self.assertFalse(target.exists(), "the target was made")
        self.assertEqual((self.queue_files(), self.sessions_run()), ({"s1.json", "s2.json"}, []))
        self.assertIn(str(self.runs), (self.sandbox.state / "logs" / "worker.log").read_text(encoding="utf-8"))
        target.mkdir()
        self.run_worker()
        self.assertEqual(self.sessions_run(), ["s1", "s2"])
        self.assertTrue(self.runs.is_symlink(), "the link was replaced")
        self.assertSettled()

    def queue_a_failing_session(self):
        """Queue s1, which fails before its agent starts, and s2 behind it. Return the path of queue/failed."""
        (self.sandbox.state / "logs" / "s1.log").mkdir(parents=True)
        self.queue_session("s1")
        self.queue_session("s2", queued_at="2026-01-03T03:04:05+00:00")
        return self.sandbox.state / "queue" / "failed"

    def assertRepaired(self):
        """With queue/failed usable again, a later worker settles both sessions."""
        self.run_worker()
        self.assertEqual(self.sessions_run(), ["s2"])
        self.assertSettled("failed/s1.json")

    def test_given_a_file_where_failed_sessions_go_when_the_worker_runs_then_the_queue_is_untouched(self):
        """R1-78."""
        # Given
        failed = self.queue_a_failing_session()
        failed.write_text("", encoding="utf-8")

        # When
        self.run_worker()

        # Then
        self.assertEqual((self.queue_files(), self.sessions_run()), ({"s1.json", "s2.json"}, []))
        failed.unlink()
        self.assertRepaired()

    def test_given_failed_sessions_cannot_be_written_when_the_worker_runs_then_no_session_is_lost(self):
        """R1-78."""
        # Given
        failed = self.queue_a_failing_session()
        failed.mkdir(mode=0o500)
        self.addCleanup(failed.chmod, 0o700)

        # When
        self.run_worker()

        # Then
        self.assertEqual({Path(name).name for name in self.queue_files()}, {"s1.json", "s2.json"})
        self.assertEqual(self.sessions_run(), [])
        failed.chmod(0o700)
        self.assertRepaired()

    def test_given_failed_sessions_go_to_another_disk_when_the_worker_runs_then_the_queue_is_untouched(self):
        """R1-82: a file can be made there, but none can be renamed to it."""
        # Given
        failed = self.queue_a_failing_session()
        failed.mkdir()
        hook = self.sandbox.root / "other-disk-hook"
        hook.mkdir()
        (hook / "sitecustomize.py").write_text(RENAMES_TO_FAILED_CROSS_DISKS, encoding="utf-8")

        # When
        self.run_worker(PYTHONPATH=str(hook))

        # Then
        self.assertEqual((self.queue_files(), self.sessions_run()), ({"s1.json", "s2.json"}, []))
        processing = failed.with_name("processing")
        self.assertEqual([*failed.iterdir(), *(processing.iterdir() if processing.exists() else ())], [])
        self.assertRepaired()

    def test_given_a_claim_that_cannot_be_moved_when_the_worker_runs_then_it_stays_and_the_worker_ends(self):
        """R1-78."""
        # Given a directory in the claim's place, which shows only when the claim is moved.
        blocker = self.queue_a_failing_session() / "s1.json"
        (blocker / "inner").mkdir(parents=True)

        # When
        self.run_worker()

        # Then
        self.assertEqual(self.queue_files() - {"failed/s1.json"}, {"processing/s1.json", "s2.json"})
        self.assertEqual(self.sessions_run(), [])
        shutil.rmtree(blocker)
        self.assertRepaired()

    def test_given_a_very_deep_run_directory_when_the_worker_runs_then_the_sessions_still_run(self):
        """R1-67: deeper than Python's recursion limit, which some versions' own removal reaches."""
        # Given
        here = self.runs / "s1"
        here.mkdir(parents=True)
        descriptor = os.open(here, os.O_RDONLY)
        for _ in range(1500):
            os.mkdir("d", dir_fd=descriptor)
            below = os.open("d", os.O_RDONLY, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = below
        os.close(descriptor)
        self.queue_session("s1")
        self.queue_session("s2", queued_at="2026-01-03T03:04:05+00:00")

        # When
        self.run_worker()

        # Then
        self.assertEqual(self.sessions_run(), ["s1", "s2"])
        self.assertSettled()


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

    def setUp(self):
        super().setUp()
        self.spawns = self.sandbox.root / "spawns.jsonl"

    def spawn_environment(self):
        """Let commands start the worker, and log what they start."""
        return {"IMPROVEMENT_LOOP_SPAWN": "1", "IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(),
                "PYTHONPATH": str(SPAWN_LOG_HOOK), "STUB_SPAWN_LOG": str(self.spawns)}

    def started_workers(self):
        return [command for command in read_json_lines(self.spawns) if any(word.endswith(WORKER) for word in command)]

    def wait_for_detached_worker(self):
        if not self.started_workers():
            return
        wait_until(lambda: self.sandbox.claude_runs() and lock_is_free(self.sandbox.state / "worker.lock"), 20)
        for entry in self.sandbox.claude_runs():
            wait_until(lambda pid=entry["ppid"]: not process_alive(pid), 10)

    def test_given_a_queued_session_when_a_dismissal_sweeps_then_it_starts_the_worker(self):
        # Given
        self.prepared_branch()
        self.status()
        self.queue_session("s1")
        self.addCleanup(self.wait_for_detached_worker)

        # When
        self.dismiss(1, **self.spawn_environment())

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(len(self.started_workers()), 1)
        self.assertTrue(wait_until(self.sandbox.claude_runs, 20), "the started worker ran no session")
        self.assertEqual(self.sessions_run(), ["s1"])

    def test_given_no_dismissed_ref_when_dismissed_then_neither_the_run_lock_nor_a_worker_is_taken(self):
        # Given
        write_state(self.sandbox, item_document(1))
        self.queue_session("s1")
        self.addCleanup(self.wait_for_detached_worker)

        # When
        self.dismiss(1, **self.spawn_environment())

        # Then
        self.assertEqual(self.item(1)["state"], "dismissed")
        self.assertFalse((self.sandbox.state / "worker.lock").exists(), "dismiss took the run lock")
        self.assertTrue(read_json_lines(self.spawns), "the spawn log recorded nothing")
        self.assertEqual(self.started_workers(), [])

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
        """The recheck runs once, as R1-18 says for the worker."""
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

    def test_given_an_unreachable_checkout_when_the_worker_runs_then_the_other_repo_is_reviewed(self):
        # When
        self.review("s1", self.noted(finding("The cause to keep.", target=str(self.repo))), **self.unreachable)

        # Then
        self.assertEqual(self.queue_files(), set())
        self.assertItem(self.item(3), repo=PLUGIN, state="open")
        self.assertIn("The cause to keep.", self.item(3)["summary"])
        self.assertOtherKept()


class UnusualRefTests(RecoveryTestCase):
    """R1-35: one ref the loop can't fully read never stops the others."""

    def assertLaterReviewWorks(self, other):
        """A second worker run handles its session for another repo, and nothing is left in staging."""
        self.review("s2", self.noted(finding("A later cause.", target=str(other))))
        self.assertEqual(self.sessions_run(), ["s1", "s2"])
        self.assertEqual(self.queue_files(), set())
        self.assertNoStagingRefs()
        self.assertTrue([item for item in self.items().values()
                         if item["repo"] == OTHER_PLUGIN and "A later cause." in item["summary"]])

    def test_given_a_commit_date_without_a_utc_form_when_reviewed_then_the_fix_is_listed_without_a_date(self):
        # Given
        other = self.add_other_plugin()

        # When
        self.review("s1", self.changed(finding(target=str(self.repo), branch=BRANCH)), [commit(BRANCH)],
                    **UNCONVERTIBLE_DATE)

        # Then
        head = self.committed(BRANCH)
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): head})
        self.assertNoStagingRefs()
        self.assertItem(self.only_listed_item(), id=1, state="waiting", head=head, sessions=["s1"])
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

    def test_given_a_branch_name_with_a_line_separator_when_reviewed_then_the_named_fix_is_kept(self):
        # Given
        other = self.add_other_plugin()

        # When
        self.review("s1", self.changed(finding(target=str(self.repo), branch=BRANCH)),
                    [commit(BRANCH), commit(LINE_SEPARATOR_BRANCH, {"docs/odd.md": "Odd.\n"})])

        # Then
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): self.committed(BRANCH)})
        self.assertNoStagingRefs()
        self.assertItem(self.only_listed_item(), id=1, state="waiting", sessions=["s1"])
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
        self.review("s1", self.noted(finding("A later cause.", target=str(self.repo))))
        self.improve("ship")

        # Then
        self.assertEqual(self.queue_files(), set())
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
        # Given
        note = self.changed(finding("Cause \ud800start.", target=str(self.repo), branch=BRANCH,
                                    source="docs/\udfffa.md"))
        self.review("s1", {**note, "tests": "42 \udc80passed"}, [commit(BRANCH)])

        # When
        listing, shown = self.improve(), self.improve("show", "1")

        # Then
        self.assertSucceeded(listing)
        self.assertSucceeded(shown)
        for text in ("Cause start.", "docs/a.md", "42 passed"):
            self.assertIn(text, shown.stdout)

    def test_given_control_characters_in_a_fetch_error_when_ship_cannot_start_then_they_are_not_printed(self):
        # Given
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

    def test_given_an_item_of_the_wrong_shape_when_the_worker_runs_then_it_runs_no_claude(self):
        # Given
        write_state(self.sandbox, item_document(1, reason=["odd"]))
        self.queue_session("s1")

        # When
        result = self.run_command(WORKER, env=self.sandbox.env(**self.review_environment("s1", CLEAN)))

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.sessions_run(), [])
        self.assertEqual(self.queue_files(), {"s1.json"})
        self.assertIn("state.json", self.state_file("logs/worker.log").read_text(encoding="utf-8"))

    def test_given_a_next_id_already_used_when_an_item_is_added_then_no_item_is_replaced(self):
        # Given
        for next_id in (1, 5):
            with self.subTest(next_id=next_id):
                write_state(self.sandbox, item_document(1), item_document(5))
                kept = self.items()
                self.write_items(kept, next_id)

                # When
                self.review(f"s{next_id}", self.noted(finding("A new cause.", target=str(self.repo))))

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


if __name__ == "__main__":
    unittest.main()
