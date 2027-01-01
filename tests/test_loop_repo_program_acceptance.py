"""No git command the loop runs may run a program of the repository it reads. Its writer controls the files and config.

Set LOOP_TEST_OLD_GIT to an older git's `git` to run the tests that need one. The fsmonitor tests need a git before
2.36, which reads `core.fsmonitor` as a program's name. The partial-clone tests need a git without the CVE-2024-32465
fix (2.32.0 or 2.45.0, say), which fetches a missing object from the promisor remote whatever GIT_NO_LAZY_FETCH says. On
a git with the fix, GIT_NO_LAZY_FETCH=0 in the loop's bounded environment and in its upload-pack command stands in for
it, so that only the blocked transport stops the fetch.
"""

import contextlib
import errno
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from loop_sandbox import REAL_GIT, write_executable  # noqa: E402
from test_loop_units import isolated_environment, load, make_temp_dir  # noqa: E402

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
OLD_GIT_VARIABLE = "LOOP_TEST_OLD_GIT"
OLD_GIT = os.environ.get(OLD_GIT_VARIABLE)


def old_git_problem():
    """Say why the named binary can't be the `git` these cases run, or None. The loop finds `git` on PATH, so a binary
    that is missing or has another name would leave the cases passing on another git."""
    if not OLD_GIT:
        return f"{OLD_GIT_VARIABLE} is not set"
    if os.path.basename(OLD_GIT) != "git" or not os.path.isfile(OLD_GIT) or not os.access(OLD_GIT, os.X_OK):
        return f"{OLD_GIT_VARIABLE} must name an executable file called git, not {OLD_GIT}"
    return None


OLD_GIT_PROBLEM = old_git_problem()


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


class PartialCloneTestCase(CheckoutTestCase):
    """A partial clone, which lacks objects that git can fetch on demand."""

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
            (work / "src" / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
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

    @contextlib.contextmanager
    def lazy_fetches(self):
        """Stand in, on a git with the CVE-2024-32465 fix, for one without it: GIT_NO_LAZY_FETCH=0 wherever the loop
        sets it. A git named by LOOP_TEST_OLD_GIT gets no stand-in."""
        common, worker = load("common"), load("worker")
        with mock.patch.dict(os.environ, self.lazy_fetch_environment):
            if not self.lazy_fetch_environment:
                os.environ.pop("GIT_NO_LAZY_FETCH", None)
                yield
                return
            upload_pack = worker.CHECKOUT_UPLOAD_PACK.replace("GIT_NO_LAZY_FETCH=1", "GIT_NO_LAZY_FETCH=0")
            self.assertIn("GIT_NO_LAZY_FETCH=0", upload_pack)
            with mock.patch.dict(common.BOUNDED_ENVIRONMENT, self.lazy_fetch_environment), \
                    mock.patch.object(worker, "CHECKOUT_UPLOAD_PACK", upload_pack):
                yield

    def piped(self, folder, text, *arguments):
        return subprocess.run([REAL_GIT, "-C", str(folder), *arguments], input=text, check=True, capture_output=True,
                              text=True, timeout=30).stdout.strip()

    def fix_head(self, checkout):
        """A commit on HEAD~1 that changes notes.md, made without the old notes.md, which the checkout may lack. Its
        diff from the default branch needs that blob."""
        blob = self.piped(checkout, "fixed\n", "hash-object", "-w", "--stdin")
        entries = [f"100644 blob {blob}\tnotes.md" if line.endswith("\tnotes.md") else line
                   for line in self.git(checkout, "ls-tree", "HEAD~1").splitlines()]
        tree = self.piped(checkout, "".join(f"{entry}\n" for entry in entries), "mktree")
        return self.git(checkout, "commit-tree", tree, "-p", "HEAD~1", "-m", "fix")


class CloneTests(PartialCloneTestCase):
    """worker.create_clone, on the system git."""

    def test_given_a_partial_clone_that_lacks_objects_when_cloned_then_its_program_never_runs(self):
        for kind, remote in (("blob:none", "origin"), ("tree:0", "upstream")):
            with self.subTest(filter=kind, remote=remote), self.lazy_fetches():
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


class TransportTests(PartialCloneTestCase):
    """A partial clone can name a transport of its own, which git runs as `git-remote-<name>`. The name the loop allows
    must be one that no alias or file of the repository can stand for, `help.autocorrect` included."""

    def allowed_names(self):
        """The one protocol name the loop's reads allow, and the one its upload-pack command allows."""
        common, worker = load("common"), load("worker")
        upload_pack = dict(word.split("=", 1) for word in shlex.split(worker.CHECKOUT_UPLOAD_PACK) if "=" in word)
        return common.BOUNDED_ENVIRONMENT["GIT_ALLOW_PROTOCOL"], upload_pack["GIT_ALLOW_PROTOCOL"]

    def test_the_loop_allows_only_a_name_too_long_for_any_program(self):
        common = load("common")
        self.assertEqual(common.NO_TRANSPORT, "/" * 4096)
        self.assertEqual(self.allowed_names(), (common.NO_TRANSPORT, common.NO_TRANSPORT))
        # git runs no alias in place of a program whose name is too long, as it would for one that isn't there.
        with self.assertRaises(OSError) as raised:
            os.stat(f"git-remote-{self.allowed_names()[0]}")
        self.assertEqual(raised.exception.errno, errno.ENAMETOOLONG)

    def attacks(self, name):
        """Each way to have git run a program as the transport `name`: a label, a protocol name under which it is
        known to fire, for the control, then the URL, the lines added to the config, the program file and the PATH
        entry."""
        run = f'"!{self.marker_program(self.root / "program")}"'
        vcs = f'[remote "origin"]\n\tvcs = "{name}"\n'
        aliases = f'[alias "remote-{name}"]\n\tcommand = {run}\n'
        if name.replace("-", "a").isalnum():
            aliases += f"[alias]\n\tremote-{name} = {run}\n"
        autocorrect = vcs + "[help]\n\tautocorrect = -1\n"
        program = None if "/" in name else f"git-remote-{name}"  # A name with a slash can't be a file's.
        return (
            ("URL name::address", "none", f"{name}::x", aliases, None, None),
            ("URL name://address", "none", f"{name}://x", aliases, None, None),
            ("remote.origin.vcs", "none", None, vcs + aliases, None, None),
            ("a program on an empty PATH entry", "none", None, vcs, program, ""),
            ("a program on a . PATH entry", "none", None, vcs, program, "."),
            ("autocorrect to an alias named after it", "none", None,
             autocorrect + f'[alias "remote-{name}"]\n\tx = {run}\n', None, None),
            # These two run when the allowed name is short enough to be taken for a like one, such as "/".
            ("autocorrect to a like-named alias", "/", None, autocorrect + f"[alias]\n\tremote-a = {run}\n",
             None, None),
            ("autocorrect to a like-named program", "/", None, autocorrect, "git-remote-a", "."),
        )

    def set_up(self, base, attack):
        """Return a fresh copy of the base checkout with the attack in it, and put its PATH entry first."""
        _label, _control, url, config, program, entry = attack
        self.set_path(*([] if entry is None else [entry]))
        checkout = self.root / "attacked"
        shutil.rmtree(checkout, ignore_errors=True)
        shutil.copytree(base, checkout, symlinks=True)
        if url:
            self.git(checkout, "config", "remote.origin.url", url)
        with (checkout / ".git" / "config").open("a", encoding="utf-8") as file:
            file.write(config)
        if program:  # git's directory is the checkout for a read, and its .git for upload-pack.
            for folder in (checkout, checkout / ".git"):
                self.marker_program(folder / program)
        self.marker.unlink(missing_ok=True)
        return checkout

    def require_that_the_attack_fires(self, checkout, blob, allowed):
        """The control: a plain lazy fetch that allows this protocol name runs the program."""
        subprocess.run([self.git_under_test, "-C", str(checkout), "cat-file", "-p", blob], capture_output=True,
                       timeout=60, check=False,
                       env={**os.environ, "GIT_ALLOW_PROTOCOL": allowed, "GIT_NO_LAZY_FETCH": "0"})
        ran = self.marker.exists()
        self.marker.unlink(missing_ok=True)
        self.check_control(ran)

    def test_given_a_partial_clone_that_names_a_transport_when_the_loop_reads_it_then_nothing_runs(self):
        common, folders, listing = load("common"), load("folders"), load("listing")
        complete = self.checkout("complete", "--filter=blob:none")
        sparse = self.checkout("sparse", "--filter=blob:none", "--sparse")
        self.git(sparse, "sparse-checkout", "set", "docs")
        head = self.fix_head(complete)
        old_notes = self.git(complete, "rev-parse", "HEAD~1:notes.md")
        ignore_file = self.git(sparse, "rev-parse", "HEAD:src/.gitignore")
        self.assertIn(f"?{old_notes}", self.missing(complete))
        self.assertIn(f"?{ignore_file}", self.missing(sparse))

        def read(checkout):
            self.assertNotEqual(common.checkout_git(checkout, "cat-file", "-p", old_notes).returncode, 0)

        def list_folder(checkout):
            with contextlib.suppress(folders.Unreadable):
                folders.listed_paths(checkout)

        def clone(checkout):
            shutil.rmtree(self.root / "clone", ignore_errors=True)
            self.assertTrue(self.create_clone(checkout)[0], "a clone without the objects was made")

        def show(checkout):
            self.assertIn("can't be read", "\n".join(listing.diff_of({"change": {"head": head}}, checkout)))

        operations = (("read", complete, old_notes, read), ("folder listing", sparse, ignore_file, list_folder),
                      ("clone", complete, old_notes, clone), ("show", complete, old_notes, show))
        for operation, base, blob, use in operations:
            # The attacks use the name the loop allows for this operation, as the code has it.
            name = self.allowed_names()[1 if operation == "clone" else 0]
            for index, (label, control, *_rest) in enumerate(self.attacks(name)):
                with self.subTest(operation=operation, attack=label), self.lazy_fetches():
                    checkout = self.set_up(base, self.attacks(control)[index])
                    self.require_that_the_attack_fires(checkout, blob, control)

                    use(self.set_up(base, self.attacks(name)[index]))
                    self.assertFalse(self.marker.exists(), "a program of the repository's ran")


class ShowTests(PartialCloneTestCase):
    """`improve show`, which diffs a fix in the configured checkout."""

    def show(self, checkout, head):
        """Record an item whose change is this commit and run `improve show` on it, as its own process."""
        state, state_home = load("state"), self.root / "state-home"
        folder = state_home / "improvement-loop"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        (folder / "config.toml").write_text(
            f'installed_at = "2026-01-01T00:00:00+00:00"\nrepos = {json.dumps([str(checkout)])}\n\n'
            f'[repo.{json.dumps(str(checkout))}]\nkey = "api"\nship = "prepare"\n', encoding="utf-8")
        document = state.new_document()
        state.new_item(document, state="dismissed", repo="api", summary="A change to show",
                       change=state.new_change("auto-improve/api-1", head, None))
        (folder / "state.json").write_text(json.dumps(document), encoding="utf-8")
        if self.lazy_fetch_environment:
            # Stand in for a git that ignores GIT_NO_LAZY_FETCH, however the loop's command sets its environment.
            stand_in = self.root / "stand-in" / "git"
            stand_in.parent.mkdir(exist_ok=True)
            write_executable(stand_in, f'#!/bin/sh\nGIT_NO_LAZY_FETCH=0 exec {shlex.quote(REAL_GIT)} "$@"\n')
            self.set_path(str(stand_in.parent))
        result = subprocess.run(
            [sys.executable, "-B", str(PLUGIN_ROOT / "loop" / "improve.py"), "show", "1"], capture_output=True,
            text=True, timeout=60, check=False,
            env={**os.environ, "XDG_STATE_HOME": str(state_home), load("common").ALLOW_TEMP_STATE: "1"})
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_given_a_diff_that_needs_a_missing_object_when_shown_then_it_says_so_and_nothing_is_fetched(self):
        # Given
        checkout = self.checkout("partial", "--filter=blob:none")
        head = self.fix_head(checkout)
        self.name_upload_pack(checkout)
        lacking = self.missing(checkout)
        self.assertTrue(lacking, "the checkout lacks nothing")
        with self.lazy_fetches():
            self.require_that_a_fetch_runs_the_program(checkout)

        # When
        output = self.show(checkout, head)

        # Then
        self.assertFalse(self.marker.exists(), "the program the checkout's config names ran")
        self.assertIn("the change can't be read: ", output)
        self.assertIn("A change to show", output)
        self.assertNotIn("diff --git", output)
        self.assertEqual(self.missing(checkout), lacking, "objects were fetched into the checkout")

    def test_given_a_checkout_that_has_what_the_diff_needs_when_shown_then_the_diff_is_printed(self):
        for label, options in (("ordinary clone", ()), ("partial clone that lacks nothing", ("--filter=blob:none",))):
            with self.subTest(label):
                # Given
                checkout = self.checkout(label.replace(" ", "-"), *options)
                self.git(checkout, "checkout", "-q", "--detach", "HEAD~1")
                self.git(checkout, "checkout", "-q", "main")
                head = self.fix_head(checkout)
                self.assertEqual(self.missing(checkout), set())
                if options:
                    self.name_upload_pack(checkout)

                # When
                output = self.show(checkout, head)

                # Then
                self.assertIn("diff --git a/notes.md b/notes.md", output)
                self.assertIn("-old\n+fixed", output)
                self.assertFalse(self.marker.exists(), "the program the checkout's config names ran")


class OldGit:
    """Runs on the git LOOP_TEST_OLD_GIT names, with nothing standing in for its behaviour."""

    git_under_test = OLD_GIT
    lazy_fetch_environment = {}

    def check_control(self, ran):
        if not ran:
            self.skipTest(f"the git {OLD_GIT_VARIABLE} names doesn't run the program here: nothing to prove on it")


NEEDS_OLD_GIT = f"set {OLD_GIT_VARIABLE} to a git without the CVE-2024-32465 fix (2.32.0 or 2.45.0, say)"


@unittest.skipIf(OLD_GIT_PROBLEM, f"{OLD_GIT_PROBLEM}; {NEEDS_OLD_GIT}")
class OldGitCloneTests(OldGit, CloneTests):
    pass


@unittest.skipIf(OLD_GIT_PROBLEM, f"{OLD_GIT_PROBLEM}; {NEEDS_OLD_GIT}")
class OldGitTransportTests(OldGit, TransportTests):
    pass


@unittest.skipIf(OLD_GIT_PROBLEM, f"{OLD_GIT_PROBLEM}; {NEEDS_OLD_GIT}")
class OldGitShowTests(OldGit, ShowTests):
    pass


class SshTests(CheckoutTestCase):
    """common.no_push_environment turns ssh off without naming a program that PATH or the checkout can supply."""

    COMMANDS = (("fetch", "origin"), ("ls-remote", "origin"))

    def checkout(self):
        checkout = self.root / "checkout"
        self.git(self.root, "init", "-q", "-b", "main", str(checkout))
        self.git(checkout, "remote", "add", "origin", "git@host.invalid:acme/widget.git")
        self.marker_program(checkout / "false")
        return checkout

    def environment(self):
        environment = {**load("common").no_push_environment(os.environ), "GIT_CONFIG_GLOBAL": "/dev/null"}
        self.addCleanup(shutil.rmtree, environment["GH_CONFIG_DIR"], ignore_errors=True)
        return environment

    def run_git(self, checkout, environment, command):
        return subprocess.run([REAL_GIT, "-C", str(checkout), *command], env=environment, capture_output=True,
                              text=True, timeout=30, check=False)

    def test_given_a_false_in_the_checkout_and_a_relative_path_entry_when_ssh_is_used_then_it_fails_and_never_runs(
            self):
        checkout = self.checkout()
        for entry in ("", "."):
            self.set_path(entry)
            environment = self.environment()
            for command in self.COMMANDS:
                with self.subTest(path_entry=entry, command=command[0]):
                    # Given: the fixture can fire, since git looks a bare `false` up on this PATH.
                    self.marker.unlink(missing_ok=True)
                    self.run_git(checkout, {**environment, "GIT_SSH_COMMAND": "false"}, command)
                    self.assertTrue(self.marker.exists(), "a bare `false` didn't run the checkout's program")
                    self.marker.unlink()

                    # When
                    result = self.run_git(checkout, environment, command)

                    # Then
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertFalse(self.marker.exists(), "the checkout's `false` ran")


@unittest.skipIf(OLD_GIT_PROBLEM,
                 f"{OLD_GIT_PROBLEM}; set {OLD_GIT_VARIABLE} to a git before 2.36, "
                 "which runs core.fsmonitor as a program")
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
