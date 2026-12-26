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
COORDINATOR = "skills/independent-implementation/SKILL.md"
REVIEW = "skills/code-review/SKILL.md"


class Routing(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name).resolve()
        self.plugin = self.project / "installed plugin"
        for directory in ("hooks", "skills"):
            shutil.copytree(ROOT / directory, self.plugin / directory)
        manifest = json.loads((ROOT / "plugin.json").read_text())
        codex = manifest["extensions"]["com.openai"]["hooks"]
        self.routes = {
            host: json.loads((self.plugin / path).read_text())["hooks"]
            for host, path in (("Claude", "hooks/hooks.json"), ("Codex", codex))
        }

    def invoke(self, host, event, raw=None, **fields):
        groups = self.routes[host][event]
        self.assertEqual(len(groups), 1)
        handler, = groups[0]["hooks"]
        env = {"CLAUDE_PLUGIN_ROOT": str(self.plugin), "PLUGIN_ROOT": str(self.plugin),
               "PATH": os.defpath, "PYTHONSAFEPATH": "1", "TMPDIR": str(self.project)}
        result = subprocess.run(
            ["/bin/sh", "-c", handler["command"]], cwd=self.project, env=env, text=True, capture_output=True,
            input=raw if raw is not None else json.dumps(dict(hook_event_name=event, **fields)),
            timeout=handler["timeout"], check=True,
        )
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout) if result.stdout else {}

    def test_no_tool_interception_and_only_codex_context_is_capped_in_registration(self):
        self.assertEqual(set(self.routes["Claude"]), {"UserPromptSubmit", "UserPromptExpansion"})
        self.assertEqual(set(self.routes["Codex"]), {"UserPromptSubmit"})
        cap = self.routes["Codex"]["UserPromptSubmit"][0]["hooks"][0]["additionalContextLimit"]
        self.assertTrue(0 < cap <= 256)

    def context(self, host, event, target, **fields):
        result = self.invoke(host, event, **fields)
        self.assertEqual(set(result), {"hookSpecificOutput"})
        output = result["hookSpecificOutput"]
        self.assertEqual(set(output), {"additionalContext", "hookEventName"})
        self.assertEqual(output["hookEventName"], event)
        context = output["additionalContext"]
        self.assertIn(str(self.plugin / target), context)
        self.assertLessEqual(len(context), 768)
        return context

    def test_both_hosts_route_a_coding_request_before_any_edit_without_deciding_permissions(self):
        for host in self.routes:
            context = self.context(host, "UserPromptSubmit", COORDINATOR, prompt="Add a comment to app.py.")
            self.assertIn("coordinator", context.lower())
            self.assertIn("assigned", context.lower())
            self.assertFalse((self.project / "llm-independent-implementation").exists())

    def test_typed_commands_reach_the_review_procedure_without_affecting_unrelated_expansions(self):
        event = "UserPromptExpansion"
        matcher = self.routes["Claude"][event][0]["matcher"]
        for name in ("review", "code-review", "independent-implementation:code-review"):
            self.assertIsNotNone(re.search(matcher, name))
            text = self.context("Claude", event, REVIEW, command_name=name, expansion_type="slash_command")
            self.assertIn("assigned", text)
            self.assertIn("format", text)
            self.assertNotIn("CODE_STYLE.md", text)
        for name in ("preview", "review-sources", "other:code-review", "review:lint", "performance-review"):
            self.assertIsNone(re.search(matcher, name))
            self.assertEqual({}, self.invoke("Claude", event, command_name=name, expansion_type="slash_command"))
        self.assertEqual({}, self.invoke("Claude", event, command_name="review", expansion_type="mcp_prompt"))

    def test_missing_inputs_and_read_only_tasks_are_quiet(self):
        for host in self.routes:
            for text in (None, 42, "Add a wall hook", "Fix app.py. Do not make changes.",
                         "Update README.md", "Run tests", "Review the plugin", "Fix it", "/review app.py", "Add a coat hook",
                         "The hook should exit 2. Why does it fail?", "Fix it. Can I inspect app.py?"):
                with self.subTest(host=host, prompt=text):
                    self.assertEqual({}, self.invoke(host, "UserPromptSubmit", prompt=text))

    def test_long_install_path_preserves_the_skill_name_and_the_context_limit(self):
        deeper = self.project.joinpath(*(["x" * 120] * 6))
        deeper.parent.mkdir(parents=True)
        self.plugin.rename(deeper)
        self.plugin = deeper
        response = self.invoke("Codex", "UserPromptSubmit", prompt="Fix the hook.")
        text = response["hookSpecificOutput"]["additionalContext"]
        self.assertLessEqual(len(text), 768)
        self.assertIn("independent-implementation:independent-implementation", text)
        self.assertNotIn(str(deeper), text)

    def test_malformed_input_or_missing_skill_warns_without_leaking_prompt_or_claiming_permission(self):
        (self.plugin / COORDINATOR).unlink()
        for raw in ('{"prompt": "Fix the hook PRIVATE", "hook_event_name":"UserPromptSubmit"}', 'PRIVATE', '[]'):
            output = self.invoke("Codex", "UserPromptSubmit", raw=raw)
            self.assertEqual(set(output), {"systemMessage"})
            self.assertNotIn("PRIVATE", output["systemMessage"])
            self.assertNotIn("allowed", output["systemMessage"])
