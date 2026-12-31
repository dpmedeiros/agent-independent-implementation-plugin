"""No git command the loop runs may run a program of the repository it reads. Its writer controls the files and config.

Set LOOP_TEST_OLD_GIT to an older git's `git` to run the tests that need one. The fsmonitor tests need a git before
2.36, which reads `core.fsmonitor` as a program's name. The partial-clone test needs a git without the CVE-2024-32465
fix (2.32.0 or 2.45.0, say), whose upload-pack fetches a missing object with the program the checkout's config names. On
a git with the fix, GIT_NO_LAZY_FETCH=0 in the loop's environment makes upload-pack do the same, which stands in for it.
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loop_sandbox import REAL_GIT, write_executable  # noqa: E402
from test_loop_units import isolated_environment, load, make_temp_dir  # noqa: E402

OLD_GIT_VARIABLE = "LOOP_TEST_OLD_GIT"
OLD_GIT = os.environ.get(OLD_GIT_VARIABLE)


class CheckoutTestCase(unittest.TestCase):
    """A hostile checkout, and a marker file that its programs write when they run."""

    git_under_test = REAL_GIT

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.marker = self.root / "ran"
        # The loop finds `git` on PATH.
        self.set_path()

    def set_path(self, *first):
        directories = [*first, os.path.dirname(os.path.abspath(self.git_under_test)), "/usr/bin", "/bin"]
        patcher = mock.patch.dict(os.environ, {"PATH": os.pathsep.join(directories)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def git(self, folder, *arguments):
        """Run the system git, for fixtures and for looking at what the loop did."""
        identity = ("-c", "user.name=Tester", "-c", "user.email=tester@example.com", "-c", "commit.gpgsign=false")
        return subprocess.run([REAL_GIT, "-C", str(folder), *identity, *arguments], check=True, capture_output=True,
                              text=True, timeout=30).stdout.strip()

    def identify(self, checkout):
        self.git(checkout, "config", "user.name", "Tester")
        self.git(checkout, "config", "user.email", "tester@example.com")

    def marker_program(self, path, then="exit 1"):
        write_executable(path, f"#!/bin/sh\necho ran >> '{self.marker}'\n{then}\n")
        return path

    def create_clone(self, checkout, name="clone"):
        """Call worker.create_clone with the environment worker.prepare_clones builds. Return its result and clone."""
        common, clone = load("common"), self.root / name
        environment = {**common.no_push_environment(os.environ), "GIT_CONFIG_GLOBAL": "/dev/null",
                       "GIT_ALLOW_PROTOCOL": "file", "GIT_DEFAULT_REF_FORMAT": "files"}
        self.addCleanup(shutil.rmtree, environment["GH_CONFIG_DIR"], ignore_errors=True)
        return load("worker").create_clone(checkout, clone, environment), clone


class CloneTests(CheckoutTestCase):
    """worker.create_clone, on the system git."""

    # What a git without the CVE-2024-32465 fix does by itself.
    lazy_fetch_environment = {"GIT_NO_LAZY_FETCH": "0"}

    def upstream(self):
        """A bare repository whose main has two versions of notes.md and a file in each of two folders."""
        upstream, work = self.root / "upstream", self.root / "work"
        if not upstream.exists():
            self.git(self.root, "init", "-q", "--bare", "-b", "main", str(upstream))
            self.git(upstream, "config", "uploadpack.allowFilter", "true")
            self.git(self.root, "init", "-q", "-b", "main", str(work))
            for folder in ("docs", "src"):
                (work / folder).mkdir()
                (work / folder / "file.txt").write_text(f"{folder}\n", encoding="utf-8")
            for version in ("old", "new"):
                (work / "notes.md").write_text(f"{version}\n", encoding="utf-8")
                self.git(work, "add", "-A")
                self.git(work, "commit", "-q", "-m", version)
            self.git(work, "push", "-q", str(upstream), "HEAD:refs/heads/main")
        return upstream

    def checkout(self, name, *options, remote="origin"):
        checkout = self.root / name
        self.git(self.root, "clone", "-q", "-o", remote, *options, self.upstream().as_uri(), str(checkout))
        self.identify(checkout)
        self.git(checkout, "update-ref", "refs/remotes/origin/main", "HEAD")
        return checkout

    def name_upload_pack(self, checkout, remote="origin"):
        """Name, in the checkout's config, a program that serves what a partial clone lacks."""
        program = self.marker_program(self.root / "serve", then='exec git-upload-pack "$@"')
        self.git(checkout, "config", f"remote.{remote}.uploadpack", str(program))

    def missing(self, checkout):
        listed = self.git(checkout, "rev-list", "--objects", "--all", "--missing=print").splitlines()
        return {line for line in listed if line.startswith("?")}

    def require_that_a_fetch_runs_the_program(self, checkout):
        """The fixture can fire: with the git under test, a plain fetch from a copy of the checkout runs the program."""
        copy, sink = self.root / "control-checkout", self.root / "control-sink"
        shutil.copytree(checkout, copy, symlinks=True)
        self.git(self.root, "init", "-q", "--bare", str(sink))
        subprocess.run([self.git_under_test, "-C", str(sink), "fetch", "-q", str(copy),
                        "+refs/remotes/origin/*:refs/remotes/origin/*"],
                       capture_output=True, timeout=60, check=False,
                       env={**os.environ, "GIT_ALLOW_PROTOCOL": "file"})
        ran = self.marker.exists()
        self.marker.unlink(missing_ok=True)
        shutil.rmtree(copy)
        shutil.rmtree(sink)
        self.check_control(ran)

    def check_control(self, ran):
        self.assertTrue(ran, "a plain fetch didn't run the checkout's program, so this test would prove nothing")

    def test_given_a_partial_clone_that_lacks_objects_when_cloned_then_its_program_never_runs(self):
        for kind, remote in (("blob:none", "origin"), ("tree:0", "upstream")):
            with self.subTest(filter=kind, remote=remote), mock.patch.dict(os.environ, self.lazy_fetch_environment):
                if not self.lazy_fetch_environment:
                    os.environ.pop("GIT_NO_LAZY_FETCH", None)
                # Given
                name = kind.replace(":", "-")
                checkout = self.checkout(name, f"--filter={kind}", remote=remote)
                self.name_upload_pack(checkout, remote)
                lacking = self.missing(checkout)
                self.assertTrue(lacking, "the checkout lacks nothing")
                self.require_that_a_fetch_runs_the_program(checkout)

                # When
                problem, _clone = self.create_clone(checkout, f"{name}-made")

                # Then
                self.assertFalse(self.marker.exists(), "the program the checkout's config names ran")
                self.assertIsInstance(problem, str)
                self.assertTrue(problem)
                self.assertEqual(self.missing(checkout), lacking, "objects were fetched into the checkout")

    def test_given_a_checkout_that_has_what_the_fetches_need_when_cloned_then_it_is_cloned(self):
        def sparse():
            checkout = self.checkout("sparse")
            self.git(checkout, "sparse-checkout", "set", "docs")
            self.assertFalse((checkout / "src").exists())
            return checkout

        def complete_partial():
            # A blob filter on a history that was checked out at each commit: nothing is missing any more.
            checkout = self.checkout("complete", "--filter=blob:none")
            self.git(checkout, "checkout", "-q", "--detach", "HEAD~1")
            self.git(checkout, "checkout", "-q", "main")
            self.assertEqual(self.missing(checkout), set())
            self.assertEqual(self.git(checkout, "config", "remote.origin.promisor"), "true")
            self.name_upload_pack(checkout)
            return checkout

        for label, make in (("ordinary", lambda: self.checkout("ordinary")), ("sparse-checkout", sparse),
                            ("partial clone that lacks nothing", complete_partial)):
            with self.subTest(label), mock.patch.dict(os.environ, self.lazy_fetch_environment):
                # Given
                checkout = make()

                # When
                problem, clone = self.create_clone(checkout, f"{checkout.name}-made")

                # Then
                self.assertIsNone(problem)
                self.assertEqual(self.git(clone, "rev-parse", "HEAD"),
                                 self.git(checkout, "rev-parse", "refs/remotes/origin/main"))
                self.assertEqual((clone / "src" / "file.txt").read_text(encoding="utf-8"), "src\n")
                self.assertFalse(self.marker.exists(), "the program the checkout's config names ran")


@unittest.skipUnless(OLD_GIT, f"set {OLD_GIT_VARIABLE} to a git without the CVE-2024-32465 fix (2.32.0 or 2.45.0, say)")
class OldGitCloneTests(CloneTests):
    """The same, on the git LOOP_TEST_OLD_GIT names, with nothing standing in for its behaviour."""

    git_under_test = OLD_GIT
    lazy_fetch_environment = {}

    def check_control(self, ran):
        if not ran:
            self.skipTest(f"the git {OLD_GIT_VARIABLE} names doesn't lazy-fetch in upload-pack: it has the CVE fix")


@unittest.skipUnless(OLD_GIT, f"set {OLD_GIT_VARIABLE} to a git before 2.36, which runs core.fsmonitor as a program")
class OldGitFsmonitorTests(CheckoutTestCase):
    """The loop's reads and clone, on a git before 2.36."""

    git_under_test = OLD_GIT

    def setUp(self):
        super().setUp()
        printed = subprocess.run([OLD_GIT, "--version"], capture_output=True, text=True, timeout=30, check=True).stdout
        version = tuple(map(int, re.search(r"(\d+)\.(\d+)", printed).groups()))
        if version >= (2, 36):
            self.skipTest(f"{printed.strip()} reads core.fsmonitor=false as a boolean; a git before 2.36 is needed")

    def checkout(self, *tracked_programs):
        checkout = self.root / "checkout"
        self.git(self.root, "init", "-q", "-b", "main", str(checkout))
        self.identify(checkout)
        (checkout / "notes.md").write_text("Notes.\n", encoding="utf-8")
        for name in tracked_programs:
            self.marker_program(checkout / name)
        self.git(checkout, "add", "-A")
        self.git(checkout, "commit", "-q", "-m", "Start")
        self.git(checkout, "update-ref", "refs/remotes/origin/main", "HEAD")
        return checkout

    def assert_the_loop_runs_nothing(self, checkout):
        common, folders = load("common"), load("folders")

        def cloned():
            problem, clone = self.create_clone(checkout)
            self.assertIsNone(problem)
            return clone

        for label, use in (
                ("folder read", lambda: folders.read_folder(checkout)),
                ("read of a checkout", lambda: common.checkout_git(checkout, "status", "--porcelain")),
                ("clone, then a read of it", lambda: common.checkout_git(cloned(), "status", "--porcelain"))):
            with self.subTest(label):
                self.marker.unlink(missing_ok=True)
                use()
                self.assertFalse(self.marker.exists(), "a program of the repository's ran")

    def test_given_a_false_at_the_repository_root_and_a_relative_path_entry_when_read_then_it_never_runs(self):
        # Given a `false` that is tracked, so that a clone holds it too.
        checkout = self.checkout("false")
        for entry in ("", "."):
            with self.subTest(path_entry=entry):
                shutil.rmtree(self.root / "clone", ignore_errors=True)
                self.set_path(entry)
                # The fixture can fire: this git looks `false` up as a program.
                self.marker.unlink(missing_ok=True)
                subprocess.run(["git", "-C", str(checkout), "-c", "core.fsmonitor=false", "status"],
                               capture_output=True, timeout=30, check=False)
                self.assertTrue(self.marker.exists(), "this git didn't run the root's false")

                # When and then
                self.assert_the_loop_runs_nothing(checkout)

    def test_given_a_config_that_names_a_program_as_fsmonitor_when_read_then_it_never_runs(self):
        # Given
        checkout = self.checkout()
        program = self.marker_program(self.root / "monitor")
        self.git(checkout, "config", "core.fsmonitor", str(program))

        # When and then
        self.assert_the_loop_runs_nothing(checkout)


if __name__ == "__main__":
    unittest.main()
