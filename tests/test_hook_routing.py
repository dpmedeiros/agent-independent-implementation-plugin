"""Exercise the packaged commands from a project unrelated to the installed plugin."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
REVIEW = "skills/code-review/SKILL.md"
EVENT = "UserPromptExpansion"


class Routing(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name).resolve()
        self.plugin = self.project / "installed plugin"
        for directory in ("hooks", "skills"):
            shutil.copytree(ROOT / directory, self.plugin / directory)
        self.routes = json.loads((self.plugin / "hooks/hooks.json").read_text())["hooks"]
        # The improvement loop's SessionStart hook is no routing hook; test_loop_hook_registration.py covers it.
        self.routes.pop("SessionStart", None)

    def execute(self, handler, stdin):
        env = {"CLAUDE_PLUGIN_ROOT": str(self.plugin), "PATH": os.defpath, "PYTHONSAFEPATH": "1",
               "TMPDIR": str(self.project)}
        return subprocess.run(
            ["/bin/sh", "-c", handler["command"]], cwd=self.project, env=env, text=True, capture_output=True,
            input=stdin, timeout=handler["timeout"],
        )

    def invoke(self, event=EVENT, raw=None, **fields):
        group, = self.routes[EVENT]
        handler, = group["hooks"]
        result = self.execute(
            handler, raw if raw is not None else json.dumps(dict(hook_event_name=event, **fields)))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout) if result.stdout else {}

    def context(self, *, long_path=False, **fields):
        result = self.invoke(**fields)
        self.assertEqual(set(result), {"hookSpecificOutput"})
        output = result["hookSpecificOutput"]
        self.assertEqual(set(output), {"additionalContext", "hookEventName"})
        self.assertEqual(output["hookEventName"], EVENT)
        context = output["additionalContext"]
        if long_path:
            self.assertIn("independent-implementation:code-review", context)
            self.assertNotIn(str(self.plugin), context)
        else:
            self.assertIn(str(self.plugin / REVIEW), context)
        self.assertLessEqual(len(context), 768)
        return context

    def test_only_typed_review_commands_are_registered_and_codex_is_pointed_at_an_empty_hook_file(self):
        self.assertEqual(set(self.routes), {EVENT})
        # Without a manifest entry Codex would load hooks/hooks.json, which is written for Claude Code.
        codex = json.loads((ROOT / "plugin.json").read_text())["extensions"]["com.openai"]["hooks"]
        self.assertEqual(json.loads((ROOT / codex).read_text()), {"hooks": {}})

    def test_typed_commands_reach_the_review_procedure_without_affecting_unrelated_expansions(self):
        matcher = self.routes[EVENT][0]["matcher"]
        for name in ("review", "code-review", "independent-implementation:code-review"):
            self.assertIsNotNone(re.search(matcher, name))
            text = self.context(command_name=name, expansion_type="slash_command")
            self.assertIn("assigned", text)
            self.assertIn("format", text)
            self.assertIn("keep a required review pending", text)
            self.assertNotIn("CODE_STYLE.md", text)
        for name in ("preview", "review-sources", "other:code-review", "review:lint", "performance-review"):
            self.assertIsNone(re.search(matcher, name))
            self.assertEqual({}, self.invoke(command_name=name, expansion_type="slash_command"))
        self.assertEqual({}, self.invoke(command_name="review", expansion_type="mcp_prompt"))

    def test_an_ordinary_prompt_gets_no_reminder(self):
        for text in ("Add a comment to app.py.", "Fix the hook.", None, 42):
            with self.subTest(prompt=text):
                self.assertEqual({}, self.invoke("UserPromptSubmit", prompt=text))

    def test_installed_skill_is_a_fallback_only_when_the_project_selects_no_revision(self):
        deeper = self.project.joinpath(*(["x" * 120] * 6))
        deeper.parent.mkdir(parents=True)
        for long_path in (False, True):
            if long_path:
                self.plugin.rename(deeper)
                self.plugin = deeper
            with self.subTest(long_path=long_path):
                text = self.context(long_path=long_path, command_name="review",
                                    expansion_type="slash_command").lower()
                # A missing or stale checkout still has a project selection.
                self.assertIn("project", text)
                self.assertRegex(text, r"\b(?:pin(?:ned)?|revision|selection|selected)\b")
                self.assertRegex(
                    text,
                    r"\b(?:otherwise|(?:if|when) [^.]*?\b(?:no|none|not)|"
                    r"without (?:a |any )?(?:project[- ])?(?:pin|selection|selected revision))\b",
                )

    def test_missing_script_or_plugin_folder_warns_without_blocking_the_prompt(self):
        # Exit status 2 from a prompt event would discard what the user typed.
        handler, = self.routes[EVENT][0]["hooks"]
        stdin = json.dumps(dict(hook_event_name=EVENT, command_name="review", expansion_type="slash_command"))
        for missing, remove in (("script", (self.plugin / "hooks/routing.py").unlink),
                                ("plugin folder", lambda: shutil.rmtree(self.plugin))):
            remove()
            with self.subTest(missing=missing):
                result = self.execute(handler, stdin)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = json.loads(result.stdout)
                self.assertEqual(set(output), {"systemMessage"})
                self.assertIn("Independent Implementation", output["systemMessage"])

    def test_malformed_input_or_missing_skill_warns_without_leaking_input_or_claiming_permission(self):
        (self.plugin / REVIEW).unlink()
        review = json.dumps(dict(hook_event_name=EVENT, command_name="review", expansion_type="slash_command",
                                 prompt="PRIVATE"))
        for raw in (review, "PRIVATE", "[]"):
            output = self.invoke(raw=raw)
            self.assertEqual(set(output), {"systemMessage"})
            self.assertNotIn("PRIVATE", output["systemMessage"])
            self.assertNotIn("allowed", output["systemMessage"])
