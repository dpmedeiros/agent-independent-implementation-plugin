"""Exercise session context through the command registered by the portable Codex plugin."""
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


class CodexSessionStartTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        self.plugin_root = root / "installed plugin"
        shutil.copytree(REPO_ROOT, self.plugin_root, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        self.skill = self.plugin_root / SKILL_PATH

        self.project = root / "project"
        project_skill = self.project / SKILL_PATH
        project_skill.parent.mkdir(parents=True)
        self.project_skill_text = "# Unrelated project skill\n"
        project_skill.write_text(self.project_skill_text, encoding="utf-8")

    def session_start_command(self, source):
        manifest = json.loads((self.plugin_root / "plugin.json").read_text(encoding="utf-8"))
        hook_path = manifest["extensions"]["com.openai"]["hooks"]
        hook_config = json.loads((self.plugin_root / hook_path).read_text(encoding="utf-8"))
        groups = hook_config["hooks"].get("SessionStart", [])
        handlers = [
            handler
            for group in groups
            if self.matches_source(group.get("matcher"), source)
            for handler in group["hooks"]
        ]
        self.assertEqual(1, len(handlers), f"Expected one SessionStart hook for {source}")
        self.assertEqual("command", handlers[0]["type"])
        return handlers[0]["command"]

    @staticmethod
    def matches_source(matcher, source):
        return not matcher or matcher == "*" or re.search(matcher, source) is not None

    def session_context(self, source):
        event = {
            "hook_event_name": "SessionStart",
            "source": source,
            "session_id": "session-1",
            "cwd": str(self.project),
            "transcript_path": None,
            "model": "fixture-model",
            "permission_mode": "default",
        }
        result = subprocess.run(
            ["/bin/sh", "-c", self.session_start_command(source)],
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
        if result.stdout.lstrip().startswith("{"):
            output = json.loads(result.stdout)
            self.assertTrue(output.get("continue", True))
            self.assertNotEqual("block", output.get("decision"))
            hook_output = output["hookSpecificOutput"]
            self.assertEqual("SessionStart", hook_output["hookEventName"])
            self.assertNotIn("permissionDecision", hook_output)
            return hook_output["additionalContext"]
        return result.stdout

    def test_given_an_installed_plugin_when_codex_starts_resumes_or_compacts_then_it_supplies_the_full_skill(self):
        skill_text = self.skill.read_text(encoding="utf-8")

        for source in ("startup", "resume", "compact"):
            with self.subTest(source=source):
                context = self.session_context(source)

                self.assertIn(str(self.skill), context)
                self.assertIn(skill_text, context)
                self.assertNotIn(self.project_skill_text, context)

    def test_given_the_installed_skill_changes_when_codex_resumes_then_it_supplies_the_updated_skill(self):
        skill_text = self.skill.read_text(encoding="utf-8")
        updated_skill = skill_text + "\nFollow the updated instruction in this installed test fixture.\n"
        self.assertIn(skill_text, self.session_context("startup"))

        self.skill.write_text(updated_skill, encoding="utf-8")
        context = self.session_context("resume")

        self.assertIn(str(self.skill), context)
        self.assertIn(updated_skill, context)


if __name__ == "__main__":
    unittest.main()
