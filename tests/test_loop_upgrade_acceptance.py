"""Acceptance tests for the upgrade from 0.4.1: the no-timer text, the leftover `queue/`, and 0.4.1's own worker and
hook beside 0.5.0 (A45, A46 and A31's queue case of docs/design/improvement-loop-redesign.md).

0.4.1's code comes from this repository's history, by `git archive`; those tests are skipped where it is missing.
"""

import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, REAL_GIT, SUPPORT, read_json_lines, run  # noqa: E402
import timer_fixtures as timers  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    HOOK_END, INSTALL, WORKER, InstallTestCase, held_worker_lock, lock_content, lock_is_free,
    wait_until,
)
from test_loop_review_acceptance import ManualReviewTestCase  # noqa: E402
from test_loop_sessions_acceptance import NOTHING_NEW, WOULD_REVIEW  # noqa: E402

OLD_COMMIT = "f06fcef"  # Release 2, 0.4.1.
NEW_VERSION = "0.5.0"
FILE_LOG, SPAWN_LOG = SUPPORT / "file_log", SUPPORT / "spawn_log"
COULD_NOT_REPLACE = "warning: couldn't replace {queue}: "
NEXT_START_REPLACES = "; the next session start does"
HOOKS_TOGETHER = 4


def old_archive():
    """0.4.1's hooks and loop as a tar file, or None when this repository doesn't have the commit."""
    if REAL_GIT is None:
        return None
    result = subprocess.run([REAL_GIT, "-C", str(PLUGIN_ROOT), "archive", OLD_COMMIT], capture_output=True, timeout=60,
                            check=False)
    return result.stdout if result.returncode == 0 else None


class UpgradeTestCase(ManualReviewTestCase):
    """A configured state directory as 0.4.1 left it, and 0.5.0 installed as a marketplace plugin."""

    def setUp(self):
        super().setUp()
        self.leave_old_state()

    def new_world(self):
        super().new_world()
        self.leave_old_state()

    def leave_old_state(self):
        """The files 0.4.1 writes. It has no `claude_dir`, and here neither notes.jsonl nor queue/."""
        self.state = self.sandbox.state
        self.queue_path, self.recorded_root = self.state / "queue", self.state / "plugin_root"
        self.plugins = self.sandbox.home / ".claude" / "plugins"
        self.new_root = self.plugin_copy("new", NEW_VERSION)
        old_root = self.plugins / "old"
        fixtures.write_files(old_root, fixtures.manifests("independent-implementation", "0.4.1"))
        (self.state / "claude_dir").unlink()  # enable_loop writes it, as 0.5.0's installer does.
        (self.state / "claude_config_dir").write_text("\n", encoding="utf-8")
        (self.state / "python").write_text(f"{sys.executable}\n", encoding="utf-8")
        self.recorded_root.write_text(f"{old_root}\n", encoding="utf-8")
        (self.state / "state.json").write_text(json.dumps({
            "schema": 1, "next_id": 1, "items": {}, "repos": {}, "skipped_repos": [],
            "catalog": {"name": fixtures.MARKETPLACE_NAME, "seen": {}, "declined": []}}), encoding="utf-8")

    def plugin_copy(self, name, version):
        """This checkout's hooks and loop, installed under Claude Code's plugins directory at the version."""
        root = self.plugins / name
        for part in ("hooks", "loop"):
            shutil.copytree(PLUGIN_ROOT / part, root / part, ignore=shutil.ignore_patterns("__pycache__"))
        fixtures.write_files(root, fixtures.manifests("independent-implementation", version))
        return root

    def leave_queue(self, *transcripts):
        """0.4.1's queue/, with a file for each session, or for two sessions nobody has."""
        self.queue_path.mkdir(mode=0o700)
        (self.queue_path / "processing").mkdir()
        for transcript in transcripts:
            self.queue_file(transcript.session_id, transcript.path)
        for name in () if transcripts else ("one", "two"):
            self.queue_file(name, self.sandbox.root / "gone.jsonl")

    def queue_file(self, session, path):
        entry = {"session_id": session, "transcript_path": str(path), "cwd": str(self.api), "reason": "exit",
                 "queued_at": self.ago(minutes=5).isoformat()}
        (self.queue_path / f"{session}.json").write_text(json.dumps(entry), encoding="utf-8")

    def start_new_session(self, **env):
        result = timers.start_session(self.sandbox, self.new_root, **env)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        return timers.message_of(result)

    def install_again(self, **env):
        """Run 0.5.0's installer as the setup skill does on an existing install."""
        marketplace = fixtures.user_repo_path(self.sandbox, fixtures.MARKETPLACE_NAME)
        if not marketplace.exists():
            fixtures.create_marketplace(self.sandbox, [])
        return self.run_command(INSTALL, ["--repos", str(self.api), "--marketplace", str(marketplace), "--yes"],
                                env=self.sandbox.env(**env))

    def assertQueueIsEmptyFile(self):
        found = os.lstat(self.queue_path)
        self.assertTrue(stat.S_ISREG(found.st_mode), "queue isn't a regular file")
        self.assertEqual((found.st_size, stat.S_IMODE(found.st_mode)), (0, 0o600))

    def assertRootRecorded(self, root):
        self.assertEqual(self.recorded_root.read_text(encoding="utf-8"), f"{root}\n")


class NoTimerTextTests(UpgradeTestCase):
    """A45: who sees that automatic reviews now need the timer, and until when."""

    def assertTextShown(self, shown):
        """A session start and `improve` both show the text, or neither does."""
        message, listed = self.start_new_session(), self.improve()
        self.assertSucceeded(listed)
        self.assertEqual((timers.NO_TIMER_HOOK in message, timers.NO_TIMER_LISTED in listed.stdout.splitlines()),
                         (shown, shown), f"{message}\n{listed.stdout}")

    def test_given_an_upgrade_when_sessions_start_then_each_shows_the_text_with_no_improve_run_first(self):
        for label in ("with a queue", "with neither queue nor notes"):
            with self.in_new_world(label):
                # Given
                if label == "with a queue":
                    self.leave_queue()

                # When / Then
                for _ in range(2):
                    self.assertIn(timers.NO_TIMER_HOOK, self.start_new_session())
                for _ in range(2):
                    self.assertTextShown(True)

    def test_given_the_text_when_the_timer_is_on_or_the_installer_ran_then_it_ends(self):
        endings = {"service file": lambda: timers.leave_unit_files(self.sandbox, timers.SERVICE),
                   "install.py": lambda: self.assertSucceeded(self.install_again())}
        for label, end in endings.items():
            with self.in_new_world(label):
                # Given
                self.assertTextShown(True)

                # When
                end()

                # Then
                self.assertTextShown(False)

    def test_given_an_upgrade_when_commands_run_then_the_schema_stays_and_nothing_is_stored_about_the_text(self):
        # When
        self.start_new_session()
        for arguments in ((), ("review",), ("pause",), ("resume",)):
            self.assertSucceeded(self.improve(*arguments, **self.agent_environment()))

        # Then
        document = json.loads((self.state / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(document["schema"], 1)
        self.assertNotIn("notices", document)
        self.assertIsNotNone(document["last_run"])


class FreshInstallTests(InstallTestCase):
    """A45: a first install of 0.5.0."""

    def test_given_a_fresh_install_when_reviewed_first_then_no_text_about_the_upgrade_is_shown(self):
        # Given
        self.assertFalse(self.sandbox.state.exists())
        installed = self.run_command(INSTALL, self.install_arguments("--yes"))
        self.assertSucceeded(installed)

        # When
        environment = self.sandbox.env(IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command())
        reviewed = run([str(self.shim), "review"], env=environment, cwd=self.sandbox.root)
        listed = run([str(self.shim)], env=environment, cwd=self.sandbox.root)
        started = timers.start_session(self.sandbox)

        # Then
        for result in (reviewed, listed, started):
            self.assertSucceeded(result)
        self.assertNotIn("couldn't replace", installed.stdout + installed.stderr)
        self.assertNotIn("need the timer", reviewed.stdout + listed.stdout + started.stdout)
        found = os.lstat(self.sandbox.state / "queue")
        self.assertTrue(stat.S_ISREG(found.st_mode))
        self.assertEqual((found.st_size, stat.S_IMODE(found.st_mode)), (0, 0o600))


class LeftoverQueueTests(UpgradeTestCase):
    """A31's queue case, and A45's: what becomes of 0.4.1's queue/."""

    def replacers(self):
        """Each of the two programs that replace the queue, and the plugin root it then records."""
        return {"session start": (self.start_new_session, lambda: self.new_root),
                "install.py": (lambda **env: self.assertSucceeded(self.install_again(**env)), lambda: PLUGIN_ROOT)}

    def test_given_a_queue_and_a_running_old_worker_when_replaced_then_it_is_a_file_before_the_root_is_recorded(self):
        for label, (replace, root) in self.replacers().items():
            with self.in_new_world(label):
                # Given
                self.leave_queue()
                log = self.sandbox.root / "written.log"

                # When
                with held_worker_lock(self.sandbox, lock_content("review", "session-end")):
                    replace(PYTHONPATH=str(FILE_LOG), STUB_FILE_LOG=str(log))

                # Then
                self.assertQueueIsEmptyFile()
                self.assertRootRecorded(root())
                written = log.read_text(encoding="utf-8").splitlines()
                self.assertIn("queue", written)
                self.assertLess(written.index("queue"), written.index("plugin_root"))

    def test_given_a_link_at_the_queue_when_replaced_then_its_target_is_untouched(self):
        for label, (replace, _) in self.replacers().items():
            for target_exists in (True, False):
                with self.in_new_world(label, "to a folder" if target_exists else "dangling"):
                    # Given
                    target = self.sandbox.root / "elsewhere"
                    if target_exists:
                        fixtures.write_files(target, {"mine.json": "{}", "processing/also-mine.json": "{}"})
                    before = self.sandbox.snapshot(target)
                    self.queue_path.symlink_to(target)

                    # When
                    replace()

                    # Then
                    self.assertQueueIsEmptyFile()
                    self.assertEqual(self.sandbox.snapshot(target), before)

    def test_given_a_regular_file_at_the_queue_when_a_session_starts_or_the_installer_runs_then_it_stays(self):
        # Given
        self.queue_path.write_text("left alone", encoding="utf-8")
        before = os.lstat(self.queue_path)

        # When
        self.start_new_session()
        self.assertSucceeded(self.install_again())

        # Then
        after = os.lstat(self.queue_path)
        self.assertEqual((after.st_ino, after.st_mtime_ns, after.st_size),
                         (before.st_ino, before.st_mtime_ns, before.st_size))

    def test_given_a_queue_when_the_loops_commands_run_then_they_leave_it_alone(self):
        # Given
        session = self.agent_writes(self.session_with_work())
        self.leave_queue(session)
        timers.turn_timer_on(self.sandbox)
        before = self.sandbox.snapshot(self.queue_path)

        # When
        for arguments in (("review", "--auto"), ("review",), ("pause",), ("resume",), ()):
            self.assertSucceeded(self.improve(*arguments, **self.agent_environment()))

        # Then
        self.assertEqual(self.runs(), [session.session_id])
        self.assertTrue(self.queue_path.is_dir())
        self.assertEqual(self.sandbox.snapshot(self.queue_path), before)

    def test_given_a_queue_that_cannot_be_removed_when_a_session_starts_then_the_rest_works_and_the_next_replaces_it(
            self):
        # Given
        self.leave_queue()

        # When
        message = self.start_new_session(PYTHONPATH=str(FILE_LOG), STUB_KEPT_NAME="queue")

        # Then
        self.assertTrue(self.queue_path.is_dir())
        self.assertRootRecorded(self.new_root)
        self.assertIn(timers.NO_TIMER_HOOK, message)

        # When / Then
        self.start_new_session()
        self.assertQueueIsEmptyFile()

    def test_given_a_queue_that_cannot_be_removed_when_installed_then_it_warns_and_goes_on(self):
        # Given
        self.leave_queue()

        # When
        result = self.install_again(PYTHONPATH=str(FILE_LOG), STUB_KEPT_NAME="queue")

        # Then
        self.assertSucceeded(result)
        warnings = [line for line in (result.stdout + result.stderr).splitlines() if "couldn't replace" in line]
        self.assertEqual(len(warnings), 1, result.stdout + result.stderr)
        self.assertTrue(warnings[0].startswith(COULD_NOT_REPLACE.format(queue=self.queue_path)), warnings)
        self.assertTrue(warnings[0].endswith(NEXT_START_REPLACES), warnings)
        self.assertRootRecorded(PLUGIN_ROOT)
        self.assertTrue((self.state / "claude_dir").is_file())

    def test_given_sessions_that_start_together_when_each_replaces_the_queue_then_all_work_and_one_file_is_left(self):
        for attempt in range(3):
            with self.in_new_world(attempt):
                # Given
                self.leave_queue()
                command = [sys.executable, "-B", str(self.new_root / "hooks" / "hook_start.py")]

                # When
                hooks = [subprocess.Popen(command, env=self.sandbox.env(), cwd=self.sandbox.root, text=True,
                                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                         for _ in range(HOOKS_TOGETHER)]
                ended = [(hook.communicate(timeout=60), hook.returncode) for hook in hooks]

                # Then
                for (stdout, stderr), code in ended:
                    self.assertEqual((code, stderr), (0, ""))
                    self.assertIn(timers.NO_TIMER_HOOK, json.loads(stdout or "{}").get("systemMessage", ""))
                self.assertRootRecorded(self.new_root)
                self.assertQueueIsEmptyFile()

    def test_given_a_session_queued_before_the_upgrade_when_it_qualifies_then_it_is_selected(self):
        # Given
        session = self.agent_writes(self.session_with_work())
        self.leave_queue(session)
        self.start_new_session()
        self.assertQueueIsEmptyFile()

        # When
        result = self.review()

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.runs(), [session.session_id])


OLD_ARCHIVE = old_archive()


@unittest.skipIf(OLD_ARCHIVE is None, f"needs commit {OLD_COMMIT}, which this repository doesn't have")
class OldVersionBesideTheNewTests(UpgradeTestCase):
    """A46."""

    def setUp(self):
        super().setUp()
        self.old_root = self.sandbox.root / "plugin-0.4.1"
        with tarfile.open(fileobj=io.BytesIO(OLD_ARCHIVE)) as archive:
            archive.extractall(self.old_root, filter="data")

    def end_old_session(self, transcript, **env):
        """Run 0.4.1's SessionEnd hook for this session. It skips a session that ends in a temporary directory, where
        every folder of the sandbox is, so this one ends at the root."""
        payload = json.dumps({"session_id": transcript.session_id, "transcript_path": str(transcript.path), "cwd": "/",
                              "reason": "exit"})
        return run([sys.executable, "-B", str(self.old_root / HOOK_END)], stdin=payload, cwd=self.sandbox.root,
                   env=self.sandbox.env(**self.agent_environment(**env)))

    def two_turn_session(self):
        """A session that qualifies and has the two user turns 0.4.1's hook asks for."""
        transcript = self.session(self.api, self.api)
        self.commit(self.api, "By hand", self.ago(minutes=40))
        return self.save(transcript)

    def stored_state(self):
        return json.loads((self.state / "state.json").read_text(encoding="utf-8"))

    def log_text(self, name):
        path = self.state / "logs" / name
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def record_a_run(self):
        """Have 0.5.0 write `last_run`, with nothing to review yet."""
        self.assertSucceeded(self.review())
        last = self.stored_state().get("last_run")
        self.assertIsNotNone(last, "0.5.0 recorded no last_run")
        return last

    def test_given_an_old_worker_mid_review_when_the_queue_is_replaced_then_it_finishes_and_starts_no_other(self):
        # Given two sessions that 0.4.1's own hook queued, and its worker on the first.
        last_run = self.record_a_run()
        first, second = self.two_turn_session(), self.two_turn_session()
        self.agent_writes(first, self.noted())
        self.agent_writes(second)
        for transcript in (first, second):
            self.assertSucceeded(self.end_old_session(transcript))
            self.assertTrue((self.queue_path / f"{transcript.session_id}.json").is_file())
        worker, release = self.start_gated(self.old_root / WORKER, on=first)

        # When
        refused = self.review()
        self.start_new_session()

        # Then
        self.assertEqual((refused.returncode, refused.stdout), (3, ""), refused.stderr)
        self.assertRegex(refused.stderr, r"A review started at \S.* by a session that ended is running\.")
        self.assertQueueIsEmptyFile()

        # When
        release()
        ended = self.finish(worker)

        # Then the worker kept its note, and its claim failed.
        self.assertEqual((ended.returncode, ended.stdout), (0, ""), ended.stderr)
        self.assertEqual(self.runs(), [first.session_id])
        self.assertEqual(self.only_note()["session"], first.session_id)
        self.assertIn("UnsettledClaim", self.log_text("worker.log"))
        self.assertEqual((self.stored_state()["schema"], self.stored_state()["last_run"]), (1, last_run))
        self.assertQueueIsEmptyFile()

        # Then 0.5.0 lists the item and counts the session as reviewed.
        status = json.loads(self.improve("--json").stdout)
        self.assertEqual([(item["label"], item["repo"], item["sessions"]) for item in status["items"]],
                         [("finding", "api", [first.session_id])])
        preview = self.improve("review", "--dry-run").stdout.splitlines()
        verdicts = {line[:8]: line.rsplit("  ", 1)[-1] for line in preview}
        self.assertEqual((verdicts.get(first.short_id), verdicts.get(second.short_id)), (NOTHING_NEW, WOULD_REVIEW))

    def test_given_the_replaced_queue_when_an_old_session_ends_then_no_worker_or_claude_starts(self):
        # Given 0.4.1's hook, which starts a worker for this session while queue/ can be made.
        session = self.two_turn_session()
        spawned = self.sandbox.root / "spawned.jsonl"
        watched = {"PYTHONPATH": str(SPAWN_LOG), "STUB_SPAWN_LOG": str(spawned)}
        self.start_new_session()
        self.assertQueueIsEmptyFile()

        # A worker that starts after all must end before its folders go.
        self.addCleanup(lambda: wait_until(lambda: lock_is_free(self.state / "worker.lock"), 20))

        # When
        ended = self.end_old_session(session, IMPROVEMENT_LOOP_SPAWN="1", **watched)

        # Then
        self.assertEqual((ended.returncode, ended.stdout, ended.stderr), (0, "", ""))
        self.assertIn("FileExistsError", self.log_text("hook_end.log"))
        self.assertEqual([command for command in read_json_lines(spawned) if "worker.py" in " ".join(command)], [])

        # When
        worker = run([sys.executable, "-B", str(self.old_root / WORKER)], cwd=self.sandbox.root,
                     env=self.sandbox.env(**self.agent_environment()))

        # Then
        self.assertEqual((worker.returncode, worker.stdout, worker.stderr), (0, "", ""))
        self.assertEqual((self.runs(), self.notes()), ([], []))
        self.assertQueueIsEmptyFile()


if __name__ == "__main__":
    unittest.main()
