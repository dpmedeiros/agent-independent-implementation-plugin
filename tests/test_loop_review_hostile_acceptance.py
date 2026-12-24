"""Acceptance tests for a review by hand among hostile or broken repos, links and commits (Release 3a of the
improvement-loop redesign, the rules its first reviews added).

They run the loop's commands as subprocesses. The requirements are R3-35 to R3-39 and R3-44 in section 14 of
docs/design/improvement-loop-redesign.md; A-n names a row of its "Acceptance for Release 3a". The unit halves are in
tests/test_loop_review_units.py and tests/test_loop_claude_directory_acceptance.py.
"""

import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import (  # noqa: E402
    PLUGIN_ROOT, REAL_GIT, install_stub_git, patched_command, read_json_lines, run, write_executable,
)
from test_loop_acceptance import (  # noqa: E402
    BRANCH, IMPROVE, PLUGIN, WORKER, HookEndTestCase, ImproveTestCase, item_document, session_id, write_state,
)
from test_loop_items_acceptance import ItemsTestCase  # noqa: E402
from test_loop_review_acceptance import (  # noqa: E402
    DRAIN, EVERY_PATH, NOTHING_TO_REVIEW, REVIEW, REVIEW_SESSION, ManualReviewTestCase,
)

MIB = 1024 * 1024
# How long a command that must not hang gets, and the limit on one git command that these tests set.
ENDS_WITHIN = 25
# The same for a run that reads a configured checkout that hangs, at each load of state and sweep.
ENDS_AFTER_ITS_LOADS = 40
GIT_LIMIT = {"IMPROVEMENT_LOOP_SCAN_TIMEOUT": "1"}
SELECTORS_ENVIRONMENT = {"GIT_ALLOW_PROTOCOL": "none", "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0",
                         "GIT_OPTIONAL_LOCKS": "0"}
REFUSED_LINK = "is a link or not a directory; the loop deletes nothing through it"
BY_HAND = (REVIEW, REVIEW_SESSION)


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

    def run_within(self, config, relative, *arguments, **env):
        """Run a command that would wait for ever if it ran git in that repo without a limit."""
        process = self.launch(relative, *arguments, **GIT_LIMIT, **env)
        try:
            process.wait(timeout=self.ends_within)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            self.open_the_fifo(config)
            self.fail(f"the command still ran after {self.ends_within} seconds")
        return self.finish(process)

    def run_path_within(self, config, path, *transcripts, **env):
        if path == DRAIN:
            for number, transcript in enumerate(transcripts):
                self.queue(transcript, self.ago(minutes=9 - number))
            return self.run_within(config, WORKER, **env)
        return self.run_within(config, IMPROVE, "review",
                               *([transcripts[0].short_id] if path == REVIEW_SESSION else []), **env)


class SessionFolderTests(HungRepoTestCase):
    """A38: git in a folder a transcript names (R3-35)."""

    def stored_projects(self):
        path = self.sandbox.state / "state.json"
        items = json.loads(path.read_text(encoding="utf-8"))["items"].values() if path.exists() else []
        return [session["project"] for item in items for session in item["sessions"]]

    def test_given_a_session_in_a_repo_that_hangs_git_when_reviewed_then_only_the_selector_asks_there(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given a session that also worked in the configured repo, so that `review` selects it.
                elsewhere = self.new_repo("elsewhere")
                folders = (elsewhere, self.api) if path == REVIEW else (elsewhere,)
                transcript = self.agent_writes(self.saved_session(*folders), self.noted())
                self.commit(self.api, "By hand", self.ago(minutes=40))
                config = self.hang(elsewhere)
                log = install_stub_git(self.sandbox.bin, self.sandbox.root)

                # When
                result = self.run_path_within(config, path, transcript)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(self.runs(), [transcript.session_id], self.worker_log())
                if path != REVIEW:
                    self.assertEqual(self.stored_projects(), ["elsewhere"])
                else:
                    # Which of the two it names isn't settled when git can't say that the first is a repo.
                    (project,) = self.stored_projects()
                    self.assertIn(self.start_line(transcript, project=project), result.stdout.splitlines())
                if path != DRAIN:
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
            for path in (REVIEW_SESSION, DRAIN):
                with self.in_new_world(name, path):
                    # Given
                    transcript = self.agent_writes(self.saved_session(*make()), self.noted())

                    # When
                    result = self.run_path(path, transcript)

                    # Then
                    self.assertSucceeded(result)
                    self.assertEqual(self.stored_projects(), [project], self.worker_log())
                    if path == REVIEW_SESSION:
                        self.assertIn(self.start_line(transcript, project=project), result.stdout.splitlines())


class ConfiguredCheckoutTests(HungRepoTestCase):
    """A50: git in a configured checkout that hangs or prints too much (R3-44)."""

    ends_within = ENDS_AFTER_ITS_LOADS
    HUNG = "git rev-parse ran out of time after 1 second"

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

    def assertLeftOut(self, result, path, repo, reason, transcripts):
        """Every session was reviewed with the other repo, and the log and the notes say why this one is missing."""
        self.assertSucceeded(result)
        self.assertEqual(self.runs(), [transcript.session_id for transcript in transcripts], self.worker_log())
        self.assertEqual([[Path(clone).name for clone in each["repos"]] for each in self.inputs()],
                         [["api"]] * len(transcripts))
        self.assertIn(f"skipping {repo}: {reason}", self.worker_log())
        if path != DRAIN:
            for transcript in transcripts:
                self.assertIn(f"{repo.name} wasn't available to the review: {reason}",
                              self.notes_of(result, transcript))

    def test_given_a_configured_checkout_that_hangs_git_when_reviewed_then_each_review_goes_on_without_it(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given
                hung = self.two_configured_repos("hung")
                sessions = self.two_sessions()
                reviewed = sessions[:1] if path == REVIEW_SESSION else sessions
                config = self.hang(hung)
                log = install_stub_git(self.sandbox.bin, self.sandbox.root)

                # When
                result = self.run_path_within(config, path, *reviewed)

                # Then
                self.assertLeftOut(result, path, hung, self.HUNG, reviewed)
                self.assertIn(f"can't read hung ({hung}); its items stay as last seen", self.worker_log())

                # And preparing the clones asked git there once, for the first review only.
                there = [call["argv"] for call in read_json_lines(log) if folder_of(call) == str(hung)]
                self.assertEqual(len([argv for argv in there if "FETCH_HEAD" in argv]), 1, there)
                self.assertEqual([argv for argv in there if {"user.name", "remote.origin.url", "fetch"} & set(argv)],
                                 [])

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
                result = self.run_within(config, IMPROVE, *arguments)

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
        for path in EVERY_PATH:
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
                self.assertLeftOut(result, path, loud, reason, [transcript])


class SessionEndTests(HookEndTestCase):
    """A38's and A39's hook halves."""

    def setUp(self):
        super().setUp()
        self.enable_loop()
        # The hook leaves out sessions in the temporary folders, so these work outside them.
        directory = tempfile.TemporaryDirectory(dir="/var/tmp")
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name).resolve()

    def test_given_a_session_in_a_repo_that_hangs_git_when_it_ends_then_it_is_queued_and_no_git_runs(self):
        # Given
        repo = self.folder / "elsewhere"
        (repo / ".git").mkdir(parents=True)
        os.mkfifo(repo / ".git" / "config")
        log = install_stub_git(self.sandbox.bin, self.sandbox.root)

        # When
        result = self.end_session(self.payload("session-1", cwd=repo))

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.queue_files(), ["session-1.json"])
        self.assertEqual(read_json_lines(log), [])

    def test_given_a_linked_queue_when_a_session_ends_then_nothing_is_queued_and_the_log_says_why(self):
        # Given a folder of the user's that already holds a file of that name.
        theirs = self.sandbox.root / "theirs"
        theirs.mkdir()
        (theirs / "session-1.json").write_text("mine", encoding="utf-8")
        queue = self.sandbox.state / "queue"
        queue.symlink_to(theirs, target_is_directory=True)
        before = tree(theirs)

        # When
        result = self.end_session(self.payload("session-1", cwd=self.folder))

        # Then
        self.assertSucceeded(result)
        self.assertEqual((result.stdout, result.stderr), ("", ""))
        self.assertEqual(tree(theirs), before)
        log = self.sandbox.state / "logs" / "hook_end.log"
        self.assertTrue(log.is_file(), "nothing was logged")
        self.assertIn(f"NotADirectoryError: {queue} {REFUSED_LINK}", log.read_text(encoding="utf-8"))


class LinkedDirectoryTests(ManualReviewTestCase):
    """A39: logs/ and the queue's folders."""

    def link_to_theirs(self, name):
        """Replace a folder of the state directory with a link to one of the user's that holds what it held."""
        theirs = self.sandbox.root / "theirs"
        folder = self.sandbox.state / name
        folder.mkdir(parents=True, exist_ok=True)
        folder.rename(theirs)
        folder.symlink_to(theirs, target_is_directory=True)
        return folder, theirs

    def test_given_a_linked_queue_folder_when_drained_then_nothing_moves_in_any_of_them(self):
        for name in ("queue", "queue/processing", "queue/failed"):
            with self.in_new_world(name):
                # Given two queued sessions, a claim an earlier worker left, and the user's own files.
                for minutes in (9, 8):
                    self.queue(self.agent_writes(self.saved_session(self.api)), self.ago(minutes=minutes))
                queue = self.sandbox.state / "queue"
                for folder in ("processing", "failed"):
                    (queue / folder).mkdir(mode=0o700)
                (queue / "processing" / f"{session_id('left')}.json").write_text("{}", encoding="utf-8")
                folder, theirs = self.link_to_theirs(name)
                (theirs / "mine.json").write_text("mine", encoding="utf-8")
                before = tree(queue), tree(theirs)

                # When
                result = self.drain()

                # Then
                self.assertSucceeded(result)
                self.assertEqual((tree(queue), tree(theirs)), before)
                self.assertNothingReviewed()
                self.assertIn(f"NotADirectoryError: {folder} {REFUSED_LINK}", self.worker_log())
                self.assertIn("Traceback", self.worker_log())

    def test_given_a_linked_logs_folder_when_reviewed_then_it_is_only_added_to(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given
                transcript = self.agent_writes(self.session_with_work())
                _, theirs = self.link_to_theirs("logs")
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
    """A39: ship-tmp/."""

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
    """A40 (R3-37)."""

    def test_given_a_linked_runs_folder_when_reviewing_again_then_the_loops_own_run_is_never_selected(self):
        for path in EVERY_PATH:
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
                refusal = f"session {own.stem[:8]} is one of the loop's own runs"

                # When
                preview, every, named = self.dry_run(), self.review(), self.review(own.stem[:8])
                name = self.queue_text(f"{own.stem}.json", json.dumps({
                    "session_id": own.stem, "transcript_path": str(own), "cwd": str(outside), "reason": "exit",
                    "queued_at": self.now.isoformat()}))
                self.assertSucceeded(self.drain())

                # Then
                self.assertNotIn(own.stem[:8], preview.sessions)
                self.assertIn("1 of the loop's own runs isn't listed.", preview.closing)
                self.assertPrinted(every, NOTHING_TO_REVIEW)
                self.assertRefusedWith(named, f"improve: {refusal}")
                self.assertEqual(self.queue_files(), {f"failed/{name}"})
                self.assertIn(f"skipping {own.stem[:8]}: {refusal}", self.worker_log())
                self.assertEqual(self.runs(), [transcript.session_id])


# Hooks defined in git's configuration


HOOKS = {"lint": ("pre-commit", "post-commit"), "refs": ("reference-transaction",), "out": ("post-checkout",),
         "again": ("post-rewrite",), "send": ("pre-push",)}


def plant_hooks(sandbox, *checkouts):
    """Define hooks in the user's global configuration and in the checkouts', and return the file they write to.

    A hook leaves its mark only for the loop's own git: not for the agent's, which has IMPROVEMENT_LOOP_WORKER, nor in
    the bare repositories that stand for GitHub, where a local push's other side and gh work (R3-38)."""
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
    """A41: a review with a fix, which refreshes, clones, imports, checks and stores refs."""

    def test_given_hooks_in_the_configuration_when_a_fix_is_reviewed_and_listed_then_none_runs(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given a change on GitHub too, so that the refresh moves a ref.
                transcript = self.session_with_work()
                branch = self.agent_makes_a_fix(transcript)
                fixtures.push_upstream_commit(self.sandbox, "api", {"NEW.md": "new\n"})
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
    """A41: the listing's checks and ship."""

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


# Signing in to GitHub


class SignInHandler(BaseHTTPRequestHandler):
    """Asks every request without credentials to sign in, and has nothing for the others."""

    def do_GET(self):  # noqa: N802 - the name BaseHTTPRequestHandler calls.
        given = self.headers.get("Authorization")
        self.server.seen.append((self.path, given))
        self.send_response(404 if given else 401)
        if not given:
            self.send_header("WWW-Authenticate", 'Basic realm="GitHub"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *_arguments):
        pass


class RefreshSignInTests(ManualReviewTestCase):
    """A41: a refresh that GitHub asks to sign in (R3-38)."""

    def setUp(self):
        super().setUp()
        if not (Path(subprocess.run([REAL_GIT, "--exec-path"], capture_output=True, text=True, timeout=30,
                                    check=True).stdout.strip()) / "git-remote-http").exists():
            self.skipTest("this git has no HTTP support")

    @contextmanager
    def server(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), SignInHandler)
        server.seen = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=10)

    def serve_api_from(self, server):
        """Send the checkout's GitHub URL to the server, by a rule longer than the one the fixtures wrote."""
        self.git(self.api, "config", f"url.http://127.0.0.1:{server.server_port}/{fixtures.OWNER}/.insteadOf",
                 f"https://github.com/{fixtures.OWNER}/")

    def test_given_a_checkout_with_an_askpass_program_when_the_refresh_must_sign_in_then_it_never_runs(self):
        for path in EVERY_PATH:
            with self.in_new_world(path), self.server() as server:
                # Given
                transcript = self.agent_writes(self.session_with_work())
                self.serve_api_from(server)
                asked = self.sandbox.root / "asked"
                program = self.sandbox.root / "askpass"
                write_executable(program, f"#!/bin/sh\necho \"$1\" >> {shlex.quote(str(asked))}\necho secret\n")
                self.git(self.api, "config", "core.askPass", str(program))

                # When
                result = self.run_path(path, transcript)

                # Then the refresh failed, and the review went on with what the checkout had.
                self.assertSucceeded(result)
                self.assertTrue(server.seen, "the refresh never reached the server")
                self.assertEqual([given for _, given in server.seen if given], [])
                self.assertFalse(asked.exists(), "the checkout's askpass program ran")
                self.assertEqual(self.runs(), [transcript.session_id])

    def test_given_gh_with_a_login_when_the_refresh_must_sign_in_then_it_uses_that(self):
        for path in EVERY_PATH:
            with self.in_new_world(path), self.server() as server:
                # Given
                transcript = self.agent_writes(self.session_with_work())
                self.serve_api_from(server)

                # When
                self.run_path(path, transcript, STUB_GH_CREDENTIAL="username=stub-user\npassword=stub-word")

                # Then
                expected = "Basic " + base64.b64encode(b"stub-user:stub-word").decode("ascii")
                self.assertIn(expected, [given for _, given in server.seen], server.seen)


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
    """A43: a fix that is too large to check, in a review (R3-39)."""

    def patched(self, path, transcript, **env):
        """run_path with the small limits."""
        if path == DRAIN:
            self.queue(transcript)
        arguments = {REVIEW: (IMPROVE, "review"), REVIEW_SESSION: (IMPROVE, "review", transcript.short_id),
                     DRAIN: (WORKER,)}[path]
        return run(patched_command(SMALL_LIMITS, *arguments), env=self.sandbox.env(**self.agent_environment(**env)),
                   cwd=self.sandbox.root)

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
        for path in EVERY_PATH:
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
    """A43: a fix that is too large to check, in the listing and in ship."""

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
