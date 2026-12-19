"""Exercise the Claude routes shipped by the Independent Implementation package."""
import json
from pathlib import Path
import subprocess

import gate_test_support as support
from test_hooks_registration import load_config, registrations_of


class HookPackageOwnershipTest(support.ScriptTestCase):
    def test_review_authoring_and_java_inspection_skills_ship_in_the_package(self):
        root = Path(support.REPO_ROOT)
        for name in ("code-review", "review-sources", "skill-authoring", "inspect-java-dependencies"):
            with self.subTest(skill=name):
                definition = (root / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
                self.assertIn(f"name: {name}", definition.split("---", 2)[1].splitlines())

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
        required = [line[2:] for line in reason.splitlines() if line.startswith("- ")]
        self.assertEqual([self.guide(guide) for guide in guides], required)
        return reason

    def read_guides(self, *guides, actor=support.MAIN):
        for guide in guides:
            read = support.post_read(self.guide(guide), actor)
            self.assertEqual([], self.decisions(read))

    def test_code_edit_uses_packaged_guide_and_the_calling_agents_reads(self):
        file_path = "/work/project/src/service.rb"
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

    def test_instruction_edits_require_the_packaged_authoring_guide(self):
        edits = (
            support.pre_edit("/work/project/AGENTS.md"),
            support.pre_edit("/work/project/skills/sample/SKILL.md"),
            support.pre_edit("/work/project/guides/independent-implementation/CLEAN_CODE.md"),
        )
        for edit in edits:
            with self.subTest(edit=edit):
                reason = self.assert_denial(edit, "SKILL_AUTHORING.md")
                self.assertIn("independent-implementation:skill-authoring", reason)
                self.assertNotIn("harness-gate:", reason)

        self.read_guides("SKILL_AUTHORING.md")
        for edit in edits:
            with self.subTest(edit=edit):
                self.assertEqual([], self.decisions(edit))

    def test_skill_script_requires_both_guides_before_the_main_thread_is_asked_to_delegate(self):
        edit = support.pre_edit("/work/project/skills/sample/tools/run.rb")
        self.assert_denial(edit, "CODE_STYLE.md", "SKILL_AUTHORING.md")

        self.read_guides("CODE_STYLE.md")
        self.assert_denial(edit, "SKILL_AUTHORING.md")

        self.read_guides("SKILL_AUTHORING.md")
        [output] = self.decisions(edit)
        self.assert_pre_tool_use_output(output, "ask")

    def stage_new_script(self):
        env = self.script_env()
        subprocess.run(["git", "init", "-q"], cwd=self.workdir, env=env, check=True)
        Path(self.workdir, "deploy.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        subprocess.run(["git", "add", "deploy.sh"], cwd=self.workdir, env=env, check=True)

    def test_javap_takes_precedence_over_a_new_script_commit_in_either_command_order(self):
        self.stage_new_script()

        commands = ("javap -c Foo && git commit -m sample", "git commit -m sample && javap -c Foo")
        for command in commands:
            with self.subTest(command=command):
                event = support.pre_bash(command)
                event["cwd"] = self.workdir
                outputs = self.decisions(event)
                self.assertEqual(1, len(outputs), outputs)
                [output] = outputs
                self.assert_pre_tool_use_output(output, "deny")
                reason = output["hookSpecificOutput"]["permissionDecisionReason"]
                self.assertIn("mvn dependency:get -Dartifact=<groupId>:<artifactId>:<version>:jar:sources", reason)

    def test_new_script_commit_asks_until_a_matching_test_is_staged(self):
        self.stage_new_script()
        env = self.script_env()
        event = support.pre_bash("git commit -m sample")
        event["cwd"] = self.workdir
        [output] = self.decisions(event)
        self.assert_pre_tool_use_output(output, "ask")
        self.assertIn("deploy.sh", output["hookSpecificOutput"]["permissionDecisionReason"])

        Path(self.workdir, "tests").mkdir()
        Path(self.workdir, "tests", "deploy_test.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        subprocess.run(["git", "add", "tests/deploy_test.sh"], cwd=self.workdir, env=env, check=True)
        self.assertEqual([], self.decisions(event))
