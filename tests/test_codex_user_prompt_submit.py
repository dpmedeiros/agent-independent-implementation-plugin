"""Exercise the prompt context delivered by the installed Codex plugin's registered commands."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_PATH = Path("skills/independent-implementation/SKILL.md")
INCIDENT_PROMPT = (
    "when the hook's dependencies fail it should notify the session, interrupt the current turn "
    "and tell the user to install node"
)
DIAGNOSIS_PROMPT = "the hook just failed. what went wrong?"
FIX_PROMPT = "Fix the Codex UserPromptSubmit hook"
UNRELATED_PROMPT = "Summarize the release notes."


class CodexUserPromptSubmitTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.plugin_root = root / "installed plugin"
        shutil.copytree(REPO_ROOT, self.plugin_root, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        self.skill = self.plugin_root / SKILL_PATH
        self.skill_text = self.skill.read_bytes().decode("utf-8")

        self.project = root / "project"
        project_skill = self.project / SKILL_PATH
        project_skill.parent.mkdir(parents=True)
        self.project_skill_text = "# Unrelated project skill\n"
        project_skill.write_text(self.project_skill_text, encoding="utf-8")

        manifest = json.loads((self.plugin_root / "plugin.json").read_text(encoding="utf-8"))
        hook_path = manifest["extensions"]["com.openai"]["hooks"]
        config = json.loads((self.plugin_root / hook_path).read_text(encoding="utf-8"))
        self.hooks = config["hooks"]

    def event_context(self, event_name, **event_fields):
        event = {
            "hook_event_name": event_name,
            "session_id": "session-1",
            "cwd": str(self.project),
            "transcript_path": None,
            "model": "fixture-model",
            "permission_mode": "default",
            **event_fields,
        }
        handlers = [
            handler
            for group in self.hooks.get(event_name, [])
            if self.matches_source(group.get("matcher"), event_fields.get("source"))
            for handler in group["hooks"]
        ]
        return "\n".join(self.command_context(handler, event) for handler in handlers)

    @staticmethod
    def matches_source(matcher, source):
        return source is None or not matcher or matcher == "*" or re.search(matcher, source) is not None

    def command_context(self, handler, event):
        self.assertEqual("command", handler["type"])
        result = subprocess.run(
            ["/bin/sh", "-c", handler["command"]],
            input=json.dumps(event),
            capture_output=True,
            encoding="utf-8",
            cwd=self.project,
            timeout=10,
            env={
                "PATH": os.environ.get("PATH", os.defpath),
                "PLUGIN_ROOT": str(self.plugin_root),
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUTF8": "1",
            },
        )
        self.assertEqual(0, result.returncode, result.stderr)
        if not result.stdout.lstrip().startswith("{"):
            return result.stdout

        output = json.loads(result.stdout)
        self.assertTrue(output.get("continue", True))
        self.assertNotEqual("block", output.get("decision"))
        hook_output = output.get("hookSpecificOutput") or {}
        if hook_output:
            self.assertEqual(event["hook_event_name"], hook_output["hookEventName"])
        return hook_output.get("additionalContext") or ""

    def prompt_context(self, prompt, turn_id="turn-1"):
        return self.event_context("UserPromptSubmit", prompt=prompt, turn_id=turn_id)

    def assert_skill_pointer(self, context, skill_text):
        self.assertIn(str(self.skill), context, "Expected the absolute installed skill path in Codex context")
        self.assertNotIn(skill_text, context)
        self.assertLessEqual(len(context), 768)
        self.assertNotIn(self.project_skill_text, context)

    def test_when_the_user_requests_a_hook_change_then_codex_points_at_the_installed_skill(self):
        prompts = (
            INCIDENT_PROMPT,
            FIX_PROMPT,
            "Fix the hook when Node is missing",
            "Fix the hook if Node is missing",
            "Fix the docs pre-commit hook when Node is missing",
            "Fix the plugin's pre-commit hook for docs",
            "Add a hook to check the profile",
            "Update the plugin's pre-commit hook so failed tests stop the commit",
        )

        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.assert_skill_pointer(self.prompt_context(prompt), self.skill_text)

    def test_when_the_user_does_not_request_a_hook_change_then_the_prompt_hook_supplies_no_context(self):
        prompts = (
            DIAGNOSIS_PROMPT,
            "The hook should notify the session. Explain why it doesn't. Keep this read-only.",
            "The hook should notify the session. Keep this read-only and explain why it doesn't.",
            "Review the plugin hook and stay read-only",
            "Install Node so the existing hook can run",
            "Add the plugin to Codex settings",
            "Add the plugin to Claude Code settings",
            "Add the plugin to my Codex profile",
            "Add the plugin to my Codex profile so the existing hook can run",
            "Update the plugin's README",
            "Update hooks/README.md",
            "Update hooks/how-to-use.md",
            "Update hooks/docs/using-the-hook.md",
            UNRELATED_PROMPT,
        )

        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.assertEqual("", self.prompt_context(prompt).strip())

    def test_when_diagnosis_leads_to_a_hook_fix_then_only_the_fix_prompt_receives_new_skill_context(self):
        self.assertEqual("", self.prompt_context(DIAGNOSIS_PROMPT, "turn-1").strip())
        self.assert_skill_pointer(self.prompt_context(FIX_PROMPT, "turn-2"), self.skill_text)
        self.assertEqual("", self.prompt_context(UNRELATED_PROMPT, "turn-3").strip())

    def test_when_the_installed_skill_changes_the_pointer_stays_bounded(self):
        original = self.prompt_context(FIX_PROMPT, "turn-1")
        self.assert_skill_pointer(original, self.skill_text)
        refreshed_skill = self.skill_text + "\nFollow the refreshed instruction in this installed test fixture.\n"
        self.skill.write_text(refreshed_skill, encoding="utf-8")

        context = self.prompt_context(FIX_PROMPT, "turn-2")

        self.assert_skill_pointer(context, refreshed_skill)
        self.assertEqual(context, original)

    def test_when_codex_starts_resumes_or_compacts_then_it_supplies_no_skill_context(self):
        for source in ("startup", "resume", "compact"):
            with self.subTest(source=source):
                context = self.event_context("SessionStart", source=source)

                self.assertFalse(self.skill_text in context, "SessionStart supplied the full installed skill")
                self.assertFalse(str(self.skill) in context, "SessionStart supplied the installed skill path")


if __name__ == "__main__":
    unittest.main()
