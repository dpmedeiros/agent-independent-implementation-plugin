"""Exercise the Claude routes shipped by the Independent Implementation package."""
import json
from pathlib import Path
import subprocess

import gate_test_support as support
from test_hooks_registration import load_config, registrations_of


class HookPackageOwnershipTest(support.ScriptTestCase):
    def test_review_skills_ship_in_the_package_and_hooks_are_claude_only(self):
        root = Path(support.REPO_ROOT)
        for name in ("code-review", "review-sources"):
            with self.subTest(skill=name):
                definition = (root / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn(f"name: {name}", definition.split("---", 2)[1].splitlines())

        manifest = json.loads((root / "plugin.json").read_text(encoding="utf-8"))
        self.assertNotIn("hooks", manifest["extensions"]["com.openai"])

    def decisions(self, event):
        env = dict(self.script_env(), CLAUDE_PLUGIN_ROOT=support.REPO_ROOT, PYTHONSAFEPATH="1", PYTHONDONTWRITEBYTECODE="1")
        env.pop("PYTHONPATH", None)
        outputs = []
        for route in registrations_of(load_config()):
            if route.event != event["hook_event_name"]:
                continue
            if route.matcher and event.get("tool_name") not in route.matcher.split("|"):
                continue
            result = subprocess.run(
                ["sh", "-c", route.command],
                input=json.dumps(event),
                capture_output=True,
                text=True,
                cwd=self.workdir,
                env=env,
                timeout=route.timeout,
                check=True,
            )
            if result.stdout.strip():
                outputs.append(json.loads(result.stdout))
        return outputs

    def guide(self, name):
        path = Path(support.REPO_ROOT, support.DOCS_DIR_NAME, name)
        self.assertTrue(path.is_file(), path)
        return str(path)

    def assert_denial(self, event, *guides):
        [output] = self.decisions(event)
        self.assert_pre_tool_use_output(output, "deny")
        reason = output["hookSpecificOutput"]["permissionDecisionReason"]
        for guide in guides:
            self.assertIn(self.guide(guide), reason)
        self.assertNotIn("SKILL_AUTHORING.md", reason)

    def read_guides(self, *guides, actor=support.MAIN):
        for guide in guides:
            read = support.post_read(self.guide(guide), actor)
            self.assertEqual([], self.decisions(read))

    def test_code_edit_uses_packaged_guide_and_the_calling_agents_reads(self):
        file_path = "/work/project/skills/sample/tools/run.rb"
        edit = support.pre_edit(file_path, actor=support.SUBAGENT)
        self.assert_denial(edit, "CODE_STYLE.md")

        self.read_guides("CODE_STYLE.md")
        self.assert_denial(edit, "CODE_STYLE.md")
        [output] = self.decisions(support.pre_edit(file_path))
        self.assert_pre_tool_use_output(output, "ask")

        self.read_guides("CODE_STYLE.md", actor=support.SUBAGENT)
        self.assertEqual([], self.decisions(edit))

    def test_dispatch_retries_after_reading_the_packaged_implementation_procedure(self):
        call = support.pre_agent("general-purpose")
        self.assert_denial(call, "references/implementation.md")
        self.read_guides("references/implementation.md")
        self.assertEqual([], self.decisions(call))

    def test_review_skill_and_typed_review_use_packaged_review_guides(self):
        guides = ("CLEAN_CODE.md", "CLEAN_ARCHITECTURE.md")
        call = support.pre_skill("independent-implementation:code-review")
        self.assert_denial(call, *guides)

        [output] = self.decisions(support.expansion_event("code-review"))
        context = output["hookSpecificOutput"]
        self.assertEqual("UserPromptExpansion", context["hookEventName"])
        for guide in guides:
            self.assertIn(self.guide(guide), context["additionalContext"])
        self.assertEqual([], self.decisions(support.expansion_event("simplify")))

        self.read_guides(*guides)
        self.assertEqual([], self.decisions(call))

    def test_instruction_edit_and_javap_have_no_implementation_decision(self):
        events = (
            support.pre_edit("/work/project/AGENTS.md"),
            support.pre_edit("/work/project/skills/sample/SKILL.md"),
            support.pre_bash("javap -c Foo"),
        )
        for event in events:
            with self.subTest(event=event):
                self.assertEqual([], self.decisions(event))

    def test_new_script_commit_asks_until_a_matching_test_is_staged(self):
        env = self.script_env()
        subprocess.run(["git", "init", "-q"], cwd=self.workdir, env=env, check=True)
        Path(self.workdir, "deploy.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        subprocess.run(["git", "add", "deploy.sh"], cwd=self.workdir, env=env, check=True)
        event = support.pre_bash("git commit -m sample")
        event["cwd"] = self.workdir
        [output] = self.decisions(event)
        self.assert_pre_tool_use_output(output, "ask")
        self.assertIn("deploy.sh", output["hookSpecificOutput"]["permissionDecisionReason"])

        Path(self.workdir, "tests").mkdir()
        Path(self.workdir, "tests", "deploy_test.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        subprocess.run(["git", "add", "tests/deploy_test.sh"], cwd=self.workdir, env=env, check=True)
        self.assertEqual([], self.decisions(event))

    def test_harness_gate_read_log_does_not_satisfy_implementation_prerequisite(self):
        # Seed the sibling plugin's ledger as if only its recorder saw this event.
        guide = self.guide("CODE_STYLE.md")
        harness_ledger = Path(self.workdir, "llm-harness-gate", support.SESSION_ID, "main.jsonl")
        harness_ledger.parent.mkdir(parents=True)
        entry = json.dumps({"kind": "read", "path": guide}) + "\n"
        harness_ledger.write_text(entry, encoding="utf-8")

        edit = support.pre_edit("/work/project/src/service.rb")
        self.assert_denial(edit, "CODE_STYLE.md")
        self.read_guides("CODE_STYLE.md")
        [output] = self.decisions(edit)
        self.assert_pre_tool_use_output(output, "ask")
        self.assertEqual(entry, harness_ledger.read_text(encoding="utf-8"))
