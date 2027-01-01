"""tools/run_tests.sh runs the named test files, keeps a git guard off PATH and supplies a runtime directory."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "tools/run_tests.sh"
SH = shutil.which("sh")
GUARD_LINE = "git guard taken off PATH"

# Records that it ran and what it saw, outside the script's own temporary directory.
PROBE = """import os, shutil, unittest
class ProbeTest(unittest.TestCase):
    def test_probe(self):
        runtime = os.environ["XDG_RUNTIME_DIR"]
        mode = oct(os.stat(runtime).st_mode & 0o777) if os.path.isdir(runtime) else "missing"
        seen = [os.environ["PATH"], shutil.which("git"), shutil.which("rm"), runtime, mode]
        with open(os.path.join({out!r}, {name!r}), "w") as record:
            record.write("\\n".join(map(str, seen)))
        self.assertTrue({passes})
"""


def has_parallel_xargs():
    if not (SH and shutil.which("xargs")):
        return False
    return subprocess.run(["xargs", "-P", "2", "true"], input="", capture_output=True, text=True).returncode == 0


@unittest.skipUnless(has_parallel_xargs(), "needs sh and xargs -P")
class RunTestsScriptTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name).resolve()
        for name in ("tools", "tests", "out", "python"):
            (self.folder / name).mkdir()
        shutil.copy(SCRIPT, self.folder / "tools")
        (self.folder / "python/python3").symlink_to(sys.executable)
        # The host's own guard, if any, must not reach these runs.
        self.system = [entry for entry in os.environ["PATH"].split(os.pathsep) if "/.claude/" not in entry]
        self.path = [str(self.folder / "python"), *self.system]

    def add_test_file(self, name, passes=True):
        source = PROBE.format(out=str(self.folder / "out"), name=name, passes=passes)
        (self.folder / "tests" / name).write_text(source, encoding="utf-8")

    def program(self, directory, name):
        path = self.folder / directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        path.chmod(0o755)
        return str(path)

    def run_script(self, *files, path=None, timeout=60, shell=SH, **extra):
        environment = {key: value for key, value in os.environ.items() if key not in ("XDG_RUNTIME_DIR", "JOBS")}
        # The stub rm leaves the script's work directory behind; TMPDIR keeps it inside this test's folder.
        environment.update(PATH=os.pathsep.join(path or self.path), TMPDIR=str(self.folder), **extra)
        return subprocess.run(
            [shell, self.folder / "tools/run_tests.sh", *files], env=environment,
            capture_output=True, text=True, timeout=timeout,
        )

    def ran(self):
        return sorted(record.name for record in (self.folder / "out").iterdir())

    def seen(self, name="test_a.py"):
        return (self.folder / "out" / name).read_text().split("\n")

    def test_given_passing_files_when_run_then_exit_is_zero(self):
        self.add_test_file("test_a.py")
        self.add_test_file("test_b.py")
        result = self.run_script()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(["test_a.py", "test_b.py"], self.ran())

    def test_given_one_failing_file_when_run_then_it_is_named_and_the_others_still_run(self):
        self.add_test_file("test_a.py", passes=False)
        self.add_test_file("test_b.py")
        result = self.run_script(JOBS="1")
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn("Failed test files:\ntest_a.py\n", result.stdout)
        self.assertNotIn("test_b.py", result.stdout)
        self.assertEqual(["test_a.py", "test_b.py"], self.ran())

    def test_given_a_missing_named_file_when_run_then_exit_is_two_and_nothing_runs(self):
        self.add_test_file("test_a.py")
        result = self.run_script("test_a.py", "test_missing.py")
        self.assertEqual(2, result.returncode, result.stdout + result.stderr)
        self.assertIn("test_missing.py", result.stderr)
        self.assertEqual([], self.ran())

    def test_given_selected_files_when_run_then_only_those_run(self):
        for name in ("test_a.py", "test_b.py", "test_c.py"):
            self.add_test_file(name)
        result = self.run_script("test_a.py", "tests/test_c.py")
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(["test_a.py", "test_c.py"], self.ran())

    def test_given_a_git_guard_when_run_then_only_its_directory_leaves_path(self):
        self.add_test_file("test_a.py")
        guard = self.program(".claude/guard", "git")
        other = self.program(".claude/other", "rm")
        real = self.program("real", "git")
        path = [str(Path(entry).parent) for entry in (guard, other, real)] + self.path
        result = self.run_script(path=path)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(1, result.stdout.count(GUARD_LINE), result.stdout)
        self.assertEqual([os.pathsep.join(path[1:]), real, other], self.seen()[:3])

    def test_given_the_guard_is_the_only_git_when_run_then_it_stops_before_any_test(self):
        self.add_test_file("test_a.py")
        guard = Path(self.program(".claude/guard", "git")).parent
        # Only the programs the script needs, so that no other git is reachable.
        (self.folder / "tools-only").mkdir()
        for name in ("sh", "dirname", "mktemp", "rm", "sed", "sort", "xargs"):
            (self.folder / "tools-only" / name).symlink_to(shutil.which(name, path=os.pathsep.join(self.system)))
        result = self.run_script(path=[str(guard), str(self.folder / "tools-only"), str(self.folder / "python")])
        self.assertNotEqual(0, result.returncode, result.stdout)
        self.assertEqual(f"no git on PATH besides the guard in {guard}: tests not run\n", result.stderr)
        self.assertEqual("", result.stdout)
        self.assertEqual([], self.ran())

    # bash drops the slash from what `command -v` prints, so the entry never matches; dash keeps it.
    @unittest.skipUnless(shutil.which("bash"), "needs bash")
    def test_given_a_guard_entry_with_a_trailing_slash_when_run_then_it_stops_instead_of_hanging(self):
        self.add_test_file("test_a.py")
        guard = str(Path(self.program(".claude/guard", "git")).parent) + os.sep
        result = self.run_script(path=[guard, *self.path], timeout=20, shell=shutil.which("bash"))
        self.assertNotEqual(0, result.returncode, result.stdout)
        self.assertEqual(1, len((result.stdout + result.stderr).strip().splitlines()), result.stderr)
        self.assertEqual([], self.ran())

    def test_given_no_guard_when_run_then_path_is_unchanged(self):
        self.add_test_file("test_a.py")
        result = self.run_script()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertNotIn(GUARD_LINE, result.stdout + result.stderr)
        self.assertEqual(os.pathsep.join(self.path), self.seen()[0])

    def test_given_no_runtime_directory_when_run_then_tests_get_a_private_one(self):
        self.add_test_file("test_a.py")
        result = self.run_script()
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(oct(stat.S_IRWXU), self.seen()[4])

    def test_given_a_runtime_directory_when_run_then_it_is_passed_through(self):
        self.add_test_file("test_a.py")
        runtime = str(self.folder / "runtime")
        result = self.run_script(XDG_RUNTIME_DIR=runtime)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertEqual(runtime, self.seen()[3])


if __name__ == "__main__":
    unittest.main()
