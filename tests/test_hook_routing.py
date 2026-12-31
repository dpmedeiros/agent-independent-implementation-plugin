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
        # The improvement loop's SessionStart hook is no routing hook; test_loop_hook_registration.py covers it.
        self.routes["Claude"].pop("SessionStart", None)

    def execute(self, handler, stdin):
        env = {"CLAUDE_PLUGIN_ROOT": str(self.plugin), "PLUGIN_ROOT": str(self.plugin),
               "PATH": os.defpath, "PYTHONSAFEPATH": "1", "TMPDIR": str(self.project)}
        return subprocess.run(
            ["/bin/sh", "-c", handler["command"]], cwd=self.project, env=env, text=True, capture_output=True,
            input=stdin, timeout=handler["timeout"],
        )

    def invoke(self, host, event, raw=None, **fields):
        groups = self.routes[host][event]
        self.assertEqual(len(groups), 1)
        handler, = groups[0]["hooks"]
        result = self.execute(
            handler, raw if raw is not None else json.dumps(dict(hook_event_name=event, **fields)))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout) if result.stdout else {}

    def test_no_tool_interception_and_only_codex_context_is_capped_in_registration(self):
        self.assertEqual(set(self.routes["Claude"]), {"UserPromptSubmit", "UserPromptExpansion"})
        self.assertEqual(set(self.routes["Codex"]), {"UserPromptSubmit"})
        cap = self.routes["Codex"]["UserPromptSubmit"][0]["hooks"][0]["additionalContextLimit"]
        self.assertTrue(0 < cap <= 256)

    def context(self, host, event, target, *, long_path=False, **fields):
        result = self.invoke(host, event, **fields)
        self.assertEqual(set(result), {"hookSpecificOutput"})
        output = result["hookSpecificOutput"]
        self.assertEqual(set(output), {"additionalContext", "hookEventName"})
        self.assertEqual(output["hookEventName"], event)
        context = output["additionalContext"]
        if long_path:
            self.assertIn(f"independent-implementation:{Path(target).parent.name}", context)
            self.assertNotIn(str(self.plugin), context)
        else:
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

    def test_internal_blank_lines_do_not_exhaust_the_registered_prompt_timeout(self):
        # Each newline could start a request. Scanning every remaining suffix is quadratic.
        for lines in (2, 100_000):
            with self.subTest(lines=lines):
                prompt = "Here is the log." + "\n" * lines + "Nothing to report."
                self.assertEqual({}, self.invoke("Codex", "UserPromptSubmit", prompt=prompt))

    def test_indented_request_after_a_line_break_still_routes(self):
        self.context("Claude", "UserPromptSubmit", COORDINATOR,
                     prompt="The parser drops a record\n\n    Please fix parser.py.")

    def test_installed_skill_is_a_fallback_only_when_the_project_selects_no_revision(self):
        deeper = self.project.joinpath(*(["x" * 120] * 6))
        deeper.parent.mkdir(parents=True)
        cases = (
            ("Codex", "UserPromptSubmit", COORDINATOR, dict(prompt="Fix the hook.")),
            ("Claude", "UserPromptSubmit", COORDINATOR, dict(prompt="Fix the hook.")),
            ("Claude", "UserPromptExpansion", REVIEW, dict(command_name="review", expansion_type="slash_command")),
        )
        for long_path in (False, True):
            if long_path:
                self.plugin.rename(deeper)
                self.plugin = deeper
            for host, event, target, fields in cases:
                with self.subTest(host=host, event=event, long_path=long_path):
                    text = self.context(host, event, target, long_path=long_path, **fields).lower()
                    # A missing or stale checkout still has a project selection.
                    self.assertIn("project", text)
                    self.assertRegex(text, r"\b(?:pin(?:ned)?|revision|selection|selected)\b")
                    self.assertRegex(
                        text,
                        r"\b(?:otherwise|(?:if|when) [^.]*?\b(?:no|none|not)|"
                        r"without (?:a |any )?(?:project[- ])?(?:pin|selection|selected revision))\b",
                    )

    def test_missing_script_or_plugin_folder_warns_without_blocking_the_prompt(self):
        # Exit status 2 from either prompt event would discard what the user typed.
        fields = {"UserPromptSubmit": {"prompt": "Fix the hook."},
                  "UserPromptExpansion": {"command_name": "review", "expansion_type": "slash_command"}}
        handlers = [(host, event, handler) for host, events in self.routes.items()
                    for event, groups in events.items() for group in groups for handler in group["hooks"]]
        self.assertEqual({(host, event) for host, event, _ in handlers},
                         {("Claude", "UserPromptSubmit"), ("Claude", "UserPromptExpansion"),
                          ("Codex", "UserPromptSubmit")})
        for missing, remove in (("script", (self.plugin / "hooks/routing.py").unlink),
                                ("plugin folder", lambda: shutil.rmtree(self.plugin))):
            remove()
            for host, event, handler in handlers:
                with self.subTest(missing=missing, host=host, event=event):
                    result = self.execute(handler, json.dumps(dict(hook_event_name=event, **fields[event])))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    output = json.loads(result.stdout)
                    self.assertEqual(set(output), {"systemMessage"})
                    self.assertIn("Independent Implementation", output["systemMessage"])

    def test_malformed_input_or_missing_skill_warns_without_leaking_prompt_or_claiming_permission(self):
        (self.plugin / COORDINATOR).unlink()
        for raw in ('{"prompt": "Fix the hook PRIVATE", "hook_event_name":"UserPromptSubmit"}', 'PRIVATE', '[]'):
            output = self.invoke("Codex", "UserPromptSubmit", raw=raw)
            self.assertEqual(set(output), {"systemMessage"})
            self.assertNotIn("PRIVATE", output["systemMessage"])
            self.assertNotIn("allowed", output["systemMessage"])
