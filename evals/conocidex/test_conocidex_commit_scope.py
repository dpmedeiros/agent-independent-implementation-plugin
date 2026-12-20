"""Verify index-based commits from the repository root and a nested working directory."""

import unittest

import test_conocidex_acceptance as acceptance
from runtime_fixture import call


class CommitScopeAcceptance(unittest.TestCase):
    def test_index_based_commit_prompts_for_an_untested_script_in_the_repository(self):
        for no_amend, nested in ((True, False), (False, True), (True, True)):
            with self.subTest(no_amend=no_amend, nested=nested):
                self.assert_declined_commit_preserves_index(no_amend, nested)

    def assert_declined_commit_preserves_index(self, no_amend, nested):
        option = " --no-amend" if no_amend else ""
        arguments = {"cmd": f"git commit{option} -m acceptance-check", "login": False}
        command = call("commit", "exec_command", arguments)
        with acceptance.running_profile(command) as (app, workspace, _, requests):
            acceptance.stage_script(workspace, covered=False)
            cwd = workspace
            if nested:
                cwd = workspace / "docs" / "nested"
                cwd.mkdir(parents=True)
                acceptance.git(workspace, "config", "diff.relative", "true")
                self.assertEqual(acceptance.git(cwd, "diff", "--cached", "--name-only"), b"")

            head = acceptance.git(workspace, "rev-parse", "HEAD")
            index = acceptance.git(workspace, "ls-files", "--stage")
            staged = acceptance.git(workspace, "show", f":{acceptance.SCRIPT_PATH}")
            acceptance.run_action(app, cwd)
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
            self.assertEqual(acceptance.git(workspace, "show", f":{acceptance.SCRIPT_PATH}"), staged)
            self.assertEqual(
                acceptance.git(workspace, "diff", "--cached", "--name-only"),
                acceptance.SCRIPT_PATH.encode() + b"\n",
            )
