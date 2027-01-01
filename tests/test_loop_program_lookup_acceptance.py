"""The loop never runs a program that an empty or relative PATH entry finds in a checkout or a branch's worktree.

Each planted file records that it ran, then hands over to the sandbox's own tool, so that it lets the command go on.
"""

import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import run, write_executable  # noqa: E402
import test_loop_acceptance as acceptance  # noqa: E402
from loop import install, launcher  # noqa: E402

# An empty entry and `.` both name the working directory; `tools` names a folder inside it.
ENTRIES = (("empty entry", "", ""), ("dot entry", ".", ""), ("relative folder", "tools", "tools"))
SANDBOX_TOOL = "sandbox-exec" if sys.platform == "darwin" else "bwrap"


class ProgramLookupTests(acceptance.ImproveTestCase):
    def setUp(self):
        # Each case builds its own world, since a ship changes it.
        acceptance.LoopCommandTestCase.setUp(self)

    def world(self):
        sandbox = self.new_sandbox()
        repo, _marketplace = self.build_world(sandbox)
        return sandbox, repo

    def planted(self, sandbox, path, tool, tools):
        """Write an executable at path that records its run, then runs the tool from the tools folder."""
        marker = sandbox.root / "planted-runs"
        script = (f'#!/bin/sh\necho "{tool} $1 $2 (in $PWD)" >> {shlex.quote(str(marker))}\n'
                  f'exec {shlex.quote(str(tools / tool))} "$@"\n')
        path.parent.mkdir(parents=True, exist_ok=True)
        write_executable(path, script)
        return script

    def ready_branch(self, sandbox, extra_files=()):
        clone = acceptance.clone_of(sandbox)
        files = {**acceptance.manifests_and_guide("1.2.4"), **dict(extra_files)}
        fixtures.create_branch(sandbox, clone, acceptance.BRANCH, files)

    def ship(self, sandbox, path, cwd):
        return self.run_command(acceptance.IMPROVE, ["ship"], sandbox=sandbox, env=sandbox.env(path=path), cwd=cwd,
                                timeout=180)

    def outcome(self, sandbox, result):
        """What the user and the remotes see of a ship, with the sandbox's own location taken out."""
        def located(text):
            # Each sandbox commits at its own time, so the id in ship's branch name differs between them.
            return re.sub(r"(auto-improve/\d+)-[0-9a-f]{12}", r"\1-<id>", text.replace(str(sandbox.root), "<root>"))

        pushed = fixtures.git(sandbox, fixtures.bare_path(sandbox, acceptance.PLUGIN), "for-each-ref",
                              "refs/heads/auto-improve/")
        return {
            "exit": result.returncode,
            "stdout": located(result.stdout),
            "stderr": located(result.stderr),
            "branch pushed": bool(pushed),
            "pull requests": [(located(pr["head"]), pr["state"]) for pr in sandbox.prs()],
        }

    def planted_runs(self, sandbox):
        marker = sandbox.root / "planted-runs"
        return marker.read_text(encoding="utf-8").splitlines() if marker.exists() else []

    def ship_with_planted(self, tool, entry, folder, place):
        """Ship one ready branch with the tool planted in the "branch" or the "checkout", the entry first on PATH."""
        sandbox, repo = self.world()
        name = str(Path(folder) / tool)
        if place == "branch":
            # The mode is set in the clone first; create_branch then commits the file with it.
            clone = acceptance.clone_of(sandbox)
            script = self.planted(sandbox, clone / name, tool, sandbox.bin)
            self.ready_branch(sandbox, {name: script})
        else:
            self.ready_branch(sandbox)
            self.planted(sandbox, repo / name, tool, sandbox.bin)
        path = str(sandbox.bin) if entry is None else os.pathsep.join([entry, str(sandbox.bin)])
        result = self.ship(sandbox, path, cwd=repo if place == "checkout" else sandbox.root)
        return sandbox, result

    def assertPlantedFileNeverRuns(self, tool, place):
        # Given what ships of the same content do on a PATH of absolute entries only, by the folder that holds the tool.
        expected = {}
        for folder in sorted({folder for _label, _entry, folder in ENTRIES}):
            clean_sandbox, clean_result = self.ship_with_planted(tool, None, folder, place)
            self.assertSucceeded(clean_result)
            expected[folder] = self.outcome(clean_sandbox, clean_result)
            self.assertTrue(expected[folder]["pull requests"], "the clean ship opened no pull request")

        for label, entry, folder in ENTRIES:
            with self.subTest(label):
                # When
                sandbox, result = self.ship_with_planted(tool, entry, folder, place)

                # Then
                self.assertEqual(self.planted_runs(sandbox), [], f"the planted {tool} ran")
                self.assertEqual(self.outcome(sandbox, result), expected[folder])

    def test_given_a_sandbox_tool_in_the_branch_when_shipped_with_a_relative_path_entry_then_it_never_runs(self):
        self.assertPlantedFileNeverRuns(SANDBOX_TOOL, "branch")

    def test_given_a_gh_in_the_checkout_when_shipped_with_a_relative_path_entry_then_it_never_runs(self):
        self.assertPlantedFileNeverRuns("gh", "checkout")

    def test_given_a_git_in_the_checkout_when_shipped_with_a_relative_path_entry_then_it_never_runs(self):
        self.assertPlantedFileNeverRuns("git", "checkout")

    def ship_without(self, tool, entry=None, folder=""):
        """Ship from the checkout with the tool on no absolute entry. With an entry, the checkout holds the tool where
        that entry names it."""
        sandbox, repo = self.world()
        self.ready_branch(sandbox)
        (sandbox.bin / tool).unlink()
        path = str(sandbox.bin)
        if entry is not None:
            elsewhere = sandbox.install_tools(directory=sandbox.root / "elsewhere")
            self.planted(sandbox, repo / folder / tool, tool, elsewhere)
            path = os.pathsep.join([entry, path])
        return sandbox, self.ship(sandbox, path, cwd=repo)

    def test_given_a_program_only_on_a_relative_path_entry_when_shipped_then_it_counts_as_missing(self):
        for tool in (SANDBOX_TOOL, "gh", "git"):
            # Given what ship does when the program is nowhere.
            missing_sandbox, missing_result = self.ship_without(tool)
            expected = self.outcome(missing_sandbox, missing_result)
            for label, entry, folder in ENTRIES:
                with self.subTest(tool=tool, path=label):
                    # When
                    sandbox, result = self.ship_without(tool, entry, folder)

                    # Then
                    self.assertEqual(self.planted_runs(sandbox), [], f"the planted {tool} ran")
                    self.assertEqual(self.outcome(sandbox, result), expected)


class ShimLookupTests(acceptance.InstallTestCase):
    def test_given_a_cat_in_the_working_directory_when_the_shim_runs_then_it_never_runs(self):
        # Given an installed loop, and what `improve` prints on a PATH of absolute entries only.
        repo, marketplace = self.create_installable_checkouts()
        self.assertSucceeded(self.install(repo, marketplace))
        clean = run([str(self.shim)], env=self.sandbox.env(), cwd=self.sandbox.root)
        self.assertSucceeded(clean)

        for label, entry, folder in ENTRIES:
            with self.subTest(label):
                cwd = self.sandbox.root / "cwd" / label
                marker = cwd / "planted-runs"
                (cwd / folder).mkdir(parents=True)
                write_executable(cwd / folder / "cat", f'#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\n'
                                 f'exec {shlex.quote(str(self.sandbox.bin / "cat"))} "$@"\n')

                # When
                path = os.pathsep.join([entry, str(self.sandbox.bin)])
                result = run([str(self.shim)], env=self.sandbox.env(path=path), cwd=cwd)

                # Then
                self.assertFalse(marker.exists(), "the planted cat ran")
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (clean.returncode, clean.stdout, clean.stderr))


# The launcher 0.2.77 to 0.16.4 installed; `python` and `root` are the two state files' paths, escaped for sh.
OLD_LAUNCHER = '#!/bin/sh\nexec "$(cat "{python}")" "$(cat "{root}")/loop/improve.py" "$@"\n'
ARGUMENTS = ["show", "two words", "", "$HOME *"]
# Stands in for the recorded copy's improve.py: it says which file ran, and with what.
RECORDING_IMPROVE = "import json, sys\nprint(json.dumps(sys.argv))\n"


def old_launcher(state):
    return OLD_LAUNCHER.format(python=launcher.shell_double_quoted(str(state / "python")),
                               root=launcher.shell_double_quoted(str(state / "plugin_root"))).encode("utf-8")


def binding_modes_prefix():
    """Return a command prefix under which a folder's mode keeps a write out, or None when there is none."""
    with tempfile.TemporaryDirectory() as directory:
        os.chmod(directory, 0o500)
        # A new name each time: a file the first attempt made could be opened again whatever the folder's mode.
        probe = [sys.executable, "-c", "import sys, tempfile; tempfile.mkstemp(dir=sys.argv[1])", directory]
        prefixes = [[]]
        if shutil.which("setpriv"):
            prefixes.append([shutil.which("setpriv"), "--bounding-set=-dac_override,-dac_read_search"])
        for prefix in prefixes:
            done = subprocess.run([*prefix, *probe], capture_output=True, text=True)
            if "PermissionError" in done.stderr:
                return prefix
    return None


class LauncherTestCase(acceptance.InstallTestCase):
    """A loop installed with the earlier launcher, and a copy of the plugin under Claude Code's plugins folder."""

    def setUp(self):
        super().setUp()
        self.install_world()

    def install_world(self, state_home=None):
        if state_home is not None:
            self.sandbox.state_home = state_home
            self.sandbox.state = state_home / "improvement-loop"
        self.state = self.sandbox.state
        self.enable_loop()
        self.plugins = self.sandbox.home / ".claude" / "plugins"
        (self.state / "python").write_text(f"{sys.executable}\n", encoding="utf-8")
        self.shim.parent.mkdir(parents=True, exist_ok=True)

    def new_case_world(self):
        self.sandbox = self.new_sandbox()
        self.shim = self.sandbox.home / ".local" / "bin" / "improve"
        self.install_world()

    def plugin_copy(self, directory, version="0.16.5"):
        for part in ("hooks", "loop"):
            shutil.copytree(acceptance.PLUGIN_ROOT / part, directory / part,
                            ignore=shutil.ignore_patterns("__pycache__"))
        fixtures.write_files(directory, fixtures.manifests("independent-implementation", version))
        return directory

    def record(self, root):
        (self.state / "plugin_root").write_text(f"{root}\n", encoding="utf-8")

    def write_launcher(self, content, mode=0o755):
        self.shim.write_bytes(content)
        self.shim.chmod(mode)

    def run_hook(self, root, prefix=(), **env):
        payload = json.dumps({"session_id": "session-start", "source": "startup", "cwd": str(self.sandbox.root)})
        return run([*prefix, sys.executable, "-B", str(root / acceptance.HOOK_START)], stdin=payload,
                   cwd=self.sandbox.root, env=self.sandbox.env(**env))

    def run_launcher(self, path=None, cwd=None, **env):
        return run([str(self.shim), *ARGUMENTS], env=self.sandbox.env(path=path, **env),
                   cwd=cwd or self.sandbox.root)

    def assertRuns(self, root, result):
        self.assertSucceeded(result)
        self.assertEqual(json.loads(result.stdout), [f"{root}/loop/improve.py", *ARGUMENTS])
        self.assertEqual(result.stderr, "")


class LauncherReplacementTests(LauncherTestCase):
    """SessionStart rewrites the launcher an earlier install left."""

    def test_given_the_earlier_launcher_when_the_recorded_copy_starts_a_session_then_it_is_renamed_over(self):
        for label, recorded in (("already recorded", True), ("recorded by this start", False)):
            with self.subTest(label):
                # Given
                self.new_case_world()
                own = self.plugin_copy(self.plugins / "own")
                self.record(own if recorded else self.plugins / "removed")
                self.write_launcher(old_launcher(self.state), mode=0o700)
                kept = self.sandbox.root / "kept"
                os.link(self.shim, kept)

                # When
                result = self.run_hook(own)
                again = self.run_hook(own)

                # Then the file is the new one, and an open copy of the earlier one was not written into.
                self.assertEqual(self.shim.read_bytes(), install.shim_text(self.state).encode("utf-8"))
                self.assertEqual(stat.S_IMODE(self.shim.lstat().st_mode), 0o700)
                self.assertEqual(kept.read_bytes(), old_launcher(self.state))
                self.assertEqual(os.listdir(self.shim.parent), ["improve"])
                # It said nothing about it: the start that replaced prints what the next one does.
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, again.stdout, ""))

    def test_given_the_state_lock_is_held_when_a_session_starts_then_the_launcher_is_still_replaced(self):
        # Given
        own = self.plugin_copy(self.plugins / "own")
        self.record(own)
        self.write_launcher(old_launcher(self.state))
        with open(self.state / "state.lock", "a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)

            # When
            result = self.run_hook(own)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.shim.read_bytes(), install.shim_text(self.state).encode("utf-8"))

    def test_given_a_state_path_the_shell_would_expand_when_replaced_then_the_launcher_runs_the_recorded_copy(self):
        # Given
        self.sandbox = self.new_sandbox()
        self.shim = self.sandbox.home / ".local" / "bin" / "improve"
        self.install_world(self.sandbox.root / 'state "$HOME" `x` \\ home')
        own = self.plugin_copy(self.plugins / "a \\ plugin copy")
        interpreter = self.sandbox.root / "the python" / "python3"
        interpreter.parent.mkdir()
        interpreter.symlink_to(sys.executable)
        (self.state / "python").write_text(f"{interpreter}\n", encoding="utf-8")
        self.record(own)
        self.write_launcher(old_launcher(self.state))

        # When
        self.assertSucceeded(self.run_hook(own))

        # Then
        self.assertEqual(self.shim.read_bytes(), install.shim_text(self.state).encode("utf-8"))
        (own / "loop" / "improve.py").write_text(RECORDING_IMPROVE, encoding="utf-8")
        self.assertRuns(own, self.run_launcher())

    def test_given_a_cat_on_a_relative_path_entry_when_the_replaced_launcher_runs_then_it_never_runs(self):
        # Given
        own = self.plugin_copy(self.plugins / "own")
        self.record(own)
        self.write_launcher(old_launcher(self.state))
        self.assertSucceeded(self.run_hook(own))
        (own / "loop" / "improve.py").write_text(RECORDING_IMPROVE, encoding="utf-8")

        for label, entry, folder in ENTRIES:
            with self.subTest(label):
                cwd = self.sandbox.root / "cwd" / label
                marker = cwd / "planted-runs"
                (cwd / folder).mkdir(parents=True)
                write_executable(cwd / folder / "cat", f'#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\n'
                                 f'exec {shlex.quote(shutil.which("cat"))} "$@"\n')

                # When
                result = self.run_launcher(path=os.pathsep.join([entry, str(self.sandbox.bin)]), cwd=cwd)

                # Then
                self.assertFalse(marker.exists(), "the planted cat ran")
                self.assertRuns(own, result)

    def test_given_anything_but_the_earlier_launcher_when_a_session_starts_then_it_is_left_alone(self):
        def a_file(content):
            return lambda: self.write_launcher(content)

        def a_link():
            target = self.sandbox.root / "linked-launcher"
            target.write_bytes(old_launcher(self.state))
            target.chmod(0o755)
            self.shim.symlink_to(target)

        def entry():
            if not os.path.lexists(self.shim):
                return None
            status = self.shim.lstat()
            link = os.readlink(self.shim) if stat.S_ISLNK(status.st_mode) else None
            content = self.shim.read_bytes() if stat.S_ISREG(status.st_mode) or link else None
            return (status.st_ino, status.st_mtime_ns, status.st_mode, link, content)

        cases = {
            "a link to the earlier text": lambda: a_link,
            "a user's own script": lambda: a_file(b'#!/bin/sh\necho mine\n'),
            "bytes that are no text": lambda: a_file(b"\xff\xfe\x00"),
            "one byte changed": lambda: a_file(old_launcher(self.state).replace(b'"$@"', b'"$*"')),
            "one byte added": lambda: a_file(old_launcher(self.state) + b"\n"),
            "another state directory's": lambda: a_file(old_launcher(self.sandbox.root / "other-state")),
            "the new text": lambda: a_file(install.shim_text(self.state).encode("utf-8")),
            "a pipe": lambda: lambda: os.mkfifo(self.shim),
            "missing": lambda: lambda: None,
        }
        for label, prepare in cases.items():
            with self.subTest(label):
                # Given
                self.new_case_world()
                own = self.plugin_copy(self.plugins / "own")
                self.record(own)
                prepare()()
                before = entry()

                # When
                result = self.run_hook(own)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(result.stderr, "")
                self.assertEqual(entry(), before)

    def test_given_a_hook_that_may_not_replace_it_when_a_session_starts_then_the_earlier_launcher_stays(self):
        def older_version():
            self.record(self.plugin_copy(self.plugins / "newer", "9.9.9"))
            return self.plugin_copy(self.plugins / "older"), {}

        def checkout():
            self.record(self.plugin_copy(self.plugins / "own"))
            return self.plugin_copy(self.sandbox.root / "checkout", "9.9.9"), {}

        def not_installed():
            own = self.plugin_copy(self.plugins / "own")
            self.record(own)
            (self.state / "config.toml").unlink()
            return own, {}

        def review_session():
            own = self.plugin_copy(self.plugins / "own")
            self.record(own)
            return own, {"IMPROVEMENT_LOOP_WORKER": "1"}

        for label, prepare in {"an older version's session": older_version, "a checkout": checkout,
                               "no config.toml": not_installed, "a review's session": review_session}.items():
            with self.subTest(label):
                # Given
                self.new_case_world()
                root, env = prepare()
                self.write_launcher(old_launcher(self.state))
                before = self.shim.stat()

                # When
                result = self.run_hook(root, **env)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(result.stderr, "")
                after = self.shim.stat()
                self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))
                self.assertEqual(self.shim.read_bytes(), old_launcher(self.state))

    def test_given_a_launcher_folder_that_cannot_be_written_when_a_session_starts_then_the_hook_goes_on(self):
        prefix = binding_modes_prefix()
        if prefix is None:
            self.skipTest("modes don't bind this process, and setpriv can't drop the capabilities that override them")
        # Given what a start prints when there is nothing to replace.
        own = self.plugin_copy(self.plugins / "own")
        self.record(own)
        clean = self.run_hook(own)
        self.assertTrue(clean.stdout.strip(), "the control start printed nothing")
        self.write_launcher(old_launcher(self.state))
        self.shim.parent.chmod(0o500)
        self.addCleanup(self.shim.parent.chmod, 0o755)

        # When
        result = self.run_hook(own, prefix=prefix)

        # Then
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, clean.stdout, ""))
        self.assertEqual(self.shim.read_bytes(), old_launcher(self.state))
        self.assertEqual(os.listdir(self.shim.parent), ["improve"])


# The launcher 0.16.5 to 0.17.3 installed, which leaves PYTHONPATH as it is.
PYTHONPATH_LAUNCHER = ('#!/bin/sh\n'
                       'python=\n'
                       'root=\n'
                       'IFS= read -r python < "{python}" || exit 1\n'
                       'IFS= read -r root < "{root}" || exit 1\n'
                       'exec "$python" "$root/loop/improve.py" "$@"\n')


def pythonpath_launcher(state):
    return PYTHONPATH_LAUNCHER.format(python=launcher.shell_double_quoted(str(state / "python")),
                                      root=launcher.shell_double_quoted(str(state / "plugin_root"))).encode("utf-8")


class PythonPathLauncherReplacementTests(LauncherTestCase):
    """SessionStart rewrites the launcher of 0.16.5 to 0.17.3 too."""

    def setUp(self):
        super().setUp()
        self.own = self.plugin_copy(self.plugins / "own", "0.17.4")
        self.record(self.own)
        self.current = install.shim_text(self.state).encode("utf-8")

    def test_given_the_0_17_3_launcher_when_a_session_starts_then_it_is_replaced_and_keeps_its_mode(self):
        # Given
        self.write_launcher(pythonpath_launcher(self.state), mode=0o700)

        # When
        result = self.run_hook(self.own)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(result.stderr, "")
        self.assertNotEqual(self.current, pythonpath_launcher(self.state))
        self.assertEqual(self.shim.read_bytes(), self.current)
        self.assertEqual(stat.S_IMODE(self.shim.lstat().st_mode), 0o700)
        self.assertEqual(os.listdir(self.shim.parent), ["improve"])
        (self.own / "loop" / "improve.py").write_text(RECORDING_IMPROVE, encoding="utf-8")
        self.assertRuns(self.own, self.run_launcher())

    def test_given_a_changed_or_current_launcher_when_a_session_starts_then_it_is_left_alone(self):
        old = pythonpath_launcher(self.state)
        for label, content in {"one byte changed": old.replace(b'"$@"', b'"$*"'), "one byte added": old + b"\n",
                               "one byte removed": old[:-1], "the current launcher": self.current}.items():
            with self.subTest(label):
                # Given
                self.write_launcher(content)
                before = self.shim.stat()

                # When
                result = self.run_hook(self.own)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(result.stderr, "")
                after = self.shim.stat()
                self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))
                self.assertEqual(self.shim.read_bytes(), content)


class LauncherTests(LauncherTestCase):
    """The new launcher starts no program by name before Python."""

    def setUp(self):
        super().setUp()
        self.own = self.plugin_copy(self.plugins / "own")
        (self.own / "loop" / "improve.py").write_text(RECORDING_IMPROVE, encoding="utf-8")
        self.record(self.own)
        self.write_launcher(install.shim_text(self.state).encode("utf-8"))

    def test_given_no_usable_path_entry_when_the_launcher_runs_then_improve_starts(self):
        for label, path in {"empty": "", "relative entries only": os.pathsep.join([".", "tools"]),
                            "a folder that is gone": str(self.sandbox.root / "gone")}.items():
            with self.subTest(label):
                self.assertRuns(self.own, self.run_launcher(path=path))

    def other_program_and_root(self):
        """An interpreter and a plugin copy that record that they ran, as the variables might name them."""
        marker = self.sandbox.root / "planted-runs"
        program = self.sandbox.root / "other-python"
        write_executable(program, f'#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\n')
        root = self.sandbox.root / "other-root"
        (root / "loop").mkdir(parents=True)
        (root / "loop" / "improve.py").write_text(
            f"open({str(marker)!r}, 'a').write('ran')\n", encoding="utf-8")
        return marker, {"python": str(program), "root": str(root)}

    def test_given_variables_named_python_and_root_when_the_launcher_runs_then_the_state_files_decide(self):
        # Given
        marker, variables = self.other_program_and_root()

        # When
        result = self.run_launcher(**variables)

        # Then
        self.assertRuns(self.own, result)
        self.assertFalse(marker.exists(), "what a variable named ran")

    def test_given_a_missing_state_file_when_the_launcher_runs_then_it_fails_and_runs_nothing(self):
        marker, variables = self.other_program_and_root()
        for name in ("python", "plugin_root"):
            with self.subTest(missing=name):
                # Given
                path = self.state / name
                content = path.read_bytes()
                path.unlink()

                # When
                result = self.run_launcher(**variables)

                # Then
                path.write_bytes(content)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertFalse(marker.exists(), "something ran")


if __name__ == "__main__":
    unittest.main()
