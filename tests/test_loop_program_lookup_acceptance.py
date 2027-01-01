"""The loop never runs a program that an empty or relative PATH entry finds in a checkout or a branch's worktree.

Each planted file records that it ran, then hands over to the sandbox's own tool, so that it lets the command go on.
"""

import os
from pathlib import Path
import shlex
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import run, write_executable  # noqa: E402
import test_loop_acceptance as acceptance  # noqa: E402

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
            return text.replace(str(sandbox.root), "<root>")

        return {
            "exit": result.returncode,
            "stdout": located(result.stdout),
            "stderr": located(result.stderr),
            "branch pushed": fixtures.origin_ref(sandbox, acceptance.PLUGIN,
                                                 f"refs/heads/{acceptance.BRANCH}") is not None,
            "pull requests": [(pr["head"], pr["state"]) for pr in sandbox.prs()],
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


if __name__ == "__main__":
    unittest.main()
