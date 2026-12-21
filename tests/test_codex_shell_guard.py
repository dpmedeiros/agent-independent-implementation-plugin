"""Exercise the Codex plugin registration and the Bash hook it runs."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

TESTS_DIR = str(Path(__file__).resolve().parent)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

REPO_ROOT = Path(support.REPO_ROOT)
HOOK_CONFIG = "./hooks/codex/hooks.json"
HOOK_SCRIPT = "hooks/codex/shell_guard.py"


def codex_bash_event(command, cwd):
    return {
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_use_id": "call-7",
        "session_id": "session-1",
        "turn_id": "turn-1",
        "cwd": cwd,
        "transcript_path": None,
        "model": "fixture-model",
        "permission_mode": "default",
    }


class CodexPluginRegistrationTest(unittest.TestCase):
    def read_json(self, path):
        self.assertTrue(path.is_file(), f"Missing Codex plugin file: {path.relative_to(REPO_ROOT)}")
        return json.loads(path.read_text(encoding="utf-8"))

    def test_given_the_plugin_checkout_when_inspected_then_it_contains_no_marketplace_catalogs(self):
        # Given
        marketplace_paths = (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json")

        # When
        present_paths = [path for path in marketplace_paths if (REPO_ROOT / path).exists()]

        # Then
        self.assertEqual([], present_paths)

    def test_given_the_portable_manifest_when_hooks_are_resolved_then_the_bash_guard_is_the_only_pre_tool_hook(self):
        # Given
        manifest = self.read_json(REPO_ROOT / "plugin.json")

        # When
        hook_path = manifest["extensions"]["com.openai"]["hooks"]
        config = self.read_json(REPO_ROOT / hook_path)

        # Then
        self.assertEqual("independent-implementation", manifest["name"])
        self.assertEqual(HOOK_CONFIG, hook_path)
        self.assertEqual({"PreToolUse"}, set(config["hooks"]) - {"SessionStart"})
        groups = config["hooks"]["PreToolUse"]
        self.assertEqual(1, len(groups))
        self.assertEqual("Bash", groups[0]["matcher"])
        self.assertEqual(1, len(groups[0]["hooks"]))
        handler = groups[0]["hooks"][0]
        self.assertEqual("command", handler["type"])
        self.assertEqual(10, handler["timeout"])
        self.assertEqual(f'python3 "${{PLUGIN_ROOT}}/{HOOK_SCRIPT}"', handler["command"])
        self.assertTrue((REPO_ROOT / HOOK_SCRIPT).is_file())


class CodexShellGuardTest(support.ScriptTestCase):
    def run_codex_hook(self, stdin_text, env=None):
        script = REPO_ROOT / HOOK_SCRIPT
        self.assertTrue(script.is_file(), f"Missing Codex entry script: {HOOK_SCRIPT}")
        return subprocess.run(
            [sys.executable, "-B", script],
            input=stdin_text,
            capture_output=True,
            text=True,
            cwd=self.workdir,
            timeout=30,
            env=self.script_env() if env is None else env,
        )

    def run_command_event(self, command, env=None):
        event = codex_bash_event(command, self.workdir)
        return self.run_codex_hook(json.dumps(event), env)

    def test_given_a_javap_segment_when_codex_checks_it_then_the_hook_returns_the_source_jar_guidance(self):
        # Given
        commands = ("javap -c Foo", "echo before && javap -c Foo")

        for command in commands:
            with self.subTest(command=command):
                # When
                result = self.run_command_event(command)

                # Then
                output = self.output_of(result)
                self.assert_pre_tool_use_output(output, "deny")
                reason = output["hookSpecificOutput"]["permissionDecisionReason"]
                self.assertIn("mvn dependency:get -Dartifact=<groupId>:<artifactId>:<version>:jar:sources", reason)

    def test_given_javap_is_only_a_search_term_when_codex_checks_the_command_then_the_hook_outputs_nothing(self):
        # Given
        command = "grep -n javap notes.txt"

        # When
        result = self.run_command_event(command)

        # Then
        self.assert_silent(result)

    def test_given_git_would_report_a_new_script_when_codex_checks_a_commit_then_the_hook_never_queries_git(self):
        # Given
        fake_git = Path(self.workdir) / "git"
        marker = Path(self.workdir) / "git-was-called"
        fake_git.write_text(
            '#!/bin/sh\n: > "$II_GIT_MARKER"\nprintf \'A\\tnew_script.py\\n\'\n', encoding="utf-8"
        )
        fake_git.chmod(0o755)
        env = self.script_env()
        env["PATH"] = self.workdir + os.pathsep + os.defpath
        env["II_GIT_MARKER"] = str(marker)

        # When
        result = self.run_command_event("git commit -m fixture", env)

        # Then
        self.assert_silent(result)
        self.assertFalse(marker.exists())

    def test_given_malformed_json_when_codex_runs_the_hook_then_it_warns_and_allows_the_call(self):
        # Given
        stdin_text = "{not json"

        # When
        result = self.run_codex_hook(stdin_text)

        # Then
        self.assert_failed_open(result)

    def test_given_a_malformed_bash_command_when_codex_runs_the_hook_then_it_warns_and_allows_the_call(self):
        # Given
        event = codex_bash_event(["javap"], self.workdir)

        # When
        result = self.run_codex_hook(json.dumps(event))

        # Then
        self.assert_failed_open(result)


if __name__ == "__main__":
    unittest.main()
