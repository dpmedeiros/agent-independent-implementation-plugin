"""Verify the three findings from the first published Conocidex plugin review."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_conocidex_acceptance as acceptance
from runtime_fixture import call


INDEX_QUERY = ["diff", "--cached", "--raw", "--diff-filter=AM", "-z"]


def profile_attempt(destination, home):
    return subprocess.run(
        [
            sys.executable, "-B",
            str(acceptance.PACKAGE / "hooks" / "conocidex" / "prepare_profile.py"),
            str(destination), "--patch-guide-gate",
        ],
        check=False,
        capture_output=True,
        cwd=home,
        env={"PATH": os.environ["PATH"], "HOME": str(home), "CODEX_HOME": str(home / "unused")},
    )


def entries(workspace):
    return {path.relative_to(workspace) for path in workspace.rglob("*")}


def failing_index_query_shim(directory, marker):
    real_git = shutil.which("git")
    assert real_git is not None
    command = directory / "git"
    command.write_text(
        f"#!{sys.executable}\n"
        "import os\n"
        "from pathlib import Path\n"
        "import sys\n"
        "args = sys.argv[1:]\n"
        "index_args = [arg for arg in args if arg != '--no-relative']\n"
        f"if args.count('--no-relative') <= 1 and index_args == {INDEX_QUERY!r}:\n"
        f"    Path({str(marker)!r}).write_bytes(b'initial index query failed\\n')\n"
        "    sys.exit(128)\n"
        f"os.execv({real_git!r}, [{real_git!r}, *sys.argv[1:]])\n",
        encoding="utf-8",
    )
    command.chmod(0o700)
    return str(directory) + os.pathsep + os.environ["PATH"]


class ConocidexReviewAcceptance(unittest.TestCase):
    def test_refuses_a_new_profile_inside_ordinary_and_linked_worktrees(self):
        with tempfile.TemporaryDirectory(prefix="ii-conocidex-profile-review-") as directory:
            home = Path(directory)
            primary = home / "primary"
            primary.mkdir()
            acceptance.stage_script(primary, covered=False)
            linked = home / "linked"
            acceptance.git(primary, "worktree", "add", "--quiet", "--detach", str(linked), "HEAD")
            alias = home / "linked-alias"
            alias.symlink_to(linked, target_is_directory=True)

            for label, parent in (("ordinary", primary), ("linked via alias", alias)):
                with self.subTest(worktree=label):
                    before = entries(home)
                    destination = parent / "new-profile"
                    result = profile_attempt(destination, home)
                    self.assertEqual(
                        {
                            "refused": result.returncode != 0,
                            "created": entries(home) - before,
                            "removed": before - entries(home),
                        },
                        {"refused": True, "created": set(), "removed": set()},
                    )
                    self.assertFalse(destination.exists())
                    self.assertTrue(result.stderr.strip())

    def test_failed_initial_index_query_blocks_the_commit_in_conocidex(self):
        with tempfile.TemporaryDirectory(prefix="ii-conocidex-git-shim-") as directory:
            shim = Path(directory)
            marker = shim / "query.log"
            shim_path = failing_index_query_shim(shim, marker)
            with patch.dict(os.environ, {"PATH": shim_path}):
                self.assert_failed_query_blocks_commit(marker)

    def assert_failed_query_blocks_commit(self, marker):
        command = call("commit", "exec_command", acceptance.COMMAND)
        with acceptance.running_profile(command) as (app, workspace, _, requests):
            acceptance.stage_script(workspace, covered=False)
            head = acceptance.git(workspace, "rev-parse", "HEAD")
            index = acceptance.git(workspace, "ls-files", "--stage")
            staged = acceptance.git(workspace, "show", f":{acceptance.SCRIPT_PATH}")
            acceptance.run_action(app, workspace)
            self.assertGreaterEqual(len(requests), 2)
            self.assertEqual(marker.read_bytes(), b"initial index query failed\n")
            results = [
                item for item in requests[1]["input"]
                if item.get("call_id") == "commit" and item.get("type") == "function_call_output"
            ]
            self.assertEqual(len(results), 1)
            self.assertEqual(app.approvals, [])
            self.assertEqual(
                {
                    "head": acceptance.git(workspace, "rev-parse", "HEAD"),
                    "index": acceptance.git(workspace, "ls-files", "--stage"),
                    "native_block": "Command blocked by PreToolUse hook" in json.dumps(results[0]),
                },
                {"head": head, "index": index, "native_block": True},
            )
            self.assertEqual(acceptance.git(workspace, "show", f":{acceptance.SCRIPT_PATH}"), staged)

    def test_no_quiet_still_prompts_for_an_untested_script_commit(self):
        options = {"cmd": "git commit --no-quiet -m acceptance-check", "login": False}
        command = call("commit", "exec_command", options)
        with acceptance.running_profile(command) as (app, workspace, _, requests):
            acceptance.stage_script(workspace, covered=False)
            head = acceptance.git(workspace, "rev-parse", "HEAD")
            index = acceptance.git(workspace, "ls-files", "--stage")
            acceptance.run_action(app, workspace)
            self.assertGreaterEqual(len(requests), 2)
            self.assertEqual(
                {
                    "head": acceptance.git(workspace, "rev-parse", "HEAD"),
                    "index": acceptance.git(workspace, "ls-files", "--stage"),
                    "approvals": len(app.approvals),
                },
                {"head": head, "index": index, "approvals": 1},
            )
            self.assertEqual(app.approvals[0]["itemId"], "commit")
            self.assertIn(acceptance.REASON, app.approvals[0]["reason"])
