"""The cases that need an old git, gated by LOOP_TEST_OLD_GIT, must not pass when the binary it names can't be the `git`
they run: they fail or skip visibly."""

import os
from pathlib import Path
import shlex
import subprocess
import sys
import unittest

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS / "loop_acceptance_support"))
sys.path.insert(0, str(TESTS.parent))

from loop_sandbox import REAL_GIT, write_executable  # noqa: E402
from test_loop_units import make_temp_dir  # noqa: E402


class OldGitGateTests(unittest.TestCase):
    def passing_old_git_cases(self, named):
        """Run the gated cases with the variable naming this path. Return the lines of those reported as passed."""
        result = subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "-v", "-k", "OldGit", "test_loop_repo_program_acceptance"],
            cwd=TESTS, env={**os.environ, "LOOP_TEST_OLD_GIT": str(named)}, capture_output=True, text=True,
            timeout=300, check=False)
        self.assertRegex(result.stderr, r"Ran [1-9]|OK \(skipped|FAILED", result.stderr[-2000:])
        return [line for line in result.stderr.splitlines() if line.endswith(" ok")]

    def test_given_a_path_with_nothing_there_when_run_then_no_gated_case_passes(self):
        self.assertEqual(self.passing_old_git_cases(make_temp_dir(self) / "missing" / "git"), [])

    def test_given_a_binary_not_named_git_when_run_then_no_gated_case_passes_on_another_git(self):
        folder = make_temp_dir(self)
        used = folder / "used"
        named = folder / "git-old"
        write_executable(named, "#!/bin/sh\n"
                         f"echo \"$*\" >> {shlex.quote(str(used))}\nexec {shlex.quote(REAL_GIT)} \"$@\"\n")

        passed = self.passing_old_git_cases(named)

        # Passing is right only if the loop's own `git` was the named binary: the fixtures ask it for its version and
        # run a control fetch into `control-sink` by its path, and neither shows that.
        ran = used.read_text(encoding="utf-8").splitlines() if used.exists() else []
        if not [line for line in ran if line != "--version" and "control-sink" not in line]:
            self.assertEqual(passed, [])


if __name__ == "__main__":
    unittest.main()
