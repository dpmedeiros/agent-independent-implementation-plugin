"""Acceptance tests: `read_gate` requires SKILL_AUTHORING.md before an edit of any agent instruction file.

An agent instruction file is a skill file, an `AGENTS.md` or `CLAUDE.md`, a `.md` directly under `agents` or
`commands`, or a `.md` at any depth below `hooks` or the Independent Implementation guides directory.
"""
import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

AUTHORING_GUIDE = "SKILL_AUTHORING.md"
CODE_GUIDES = ("CODE_STYLE.md",)
CODE_SKILL_HINT = "The independent-implementation skill covers code changes."
INSTRUCTION_SKILL_HINT = "The independent-implementation:skill-authoring skill covers instruction changes."
SKILL_SCRIPT_FILE = "/work/project/skills/review/scripts/check.py"
SKILL_FILE = "/work/project/skills/review/SKILL.md"
AGENTS_FILE = "/work/project/AGENTS.md"

INSTRUCTION_FILES = (
    SKILL_FILE,
    "/work/project/plugins/review/SKILL.md",
    "/work/project/skills/review/references/checklist.md",
    AGENTS_FILE,
    "/work/project/plugin/nested/CLAUDE.md",
    "/work/project/plugin/agents/reviewer.md",
    "/work/project/commands/ship.md",
    "/work/project/hooks/inject.md",
    "/work/project/plugin/hooks/text/deep/reminder.md",
    "/work/project/guides/independent-implementation/code-style/testing.md",
    "/work/project/agents/reviewer.MD",
    "/work/project/hooks/inject.Md",
)

UNGATED_FILES = (
    "/work/project/docs/notes.md",
    "/work/project/README.md",
    "/work/project/skills/README.md",
    "/work/project/agents/sub/x.md",
    "/work/project/commands/sub/x.md",
    "/work/project/agents/reviewer.json",
    "/work/project/hooks/hooks.json",
    "/work/project/agents.md",
    "/work/project/Claude.md",
    "/work/project/Agents/reviewer.md",
    "/work/project/Hooks/inject.md",
    "/work/project/AGENTS.md.bak",
    "/work/project/guides/other-plugin/notes.md",
)

ACTORS = (support.MAIN, support.SUBAGENT)
EDIT_TOOLS = ("Edit", "Write", "MultiEdit")


class InstructionFileGateAcceptanceTest(support.GateTestCase):
    def test_given_each_instruction_file_when_authoring_guide_unread_then_each_actor_is_denied_naming_it(self):
        for path in INSTRUCTION_FILES:
            for actor in ACTORS:
                with self.subTest(path=path, actor=actor):
                    decision = self.decide_read(support.pre_edit(path, actor=actor))

                    self.assert_denied_naming(decision, self.docs_path(AUTHORING_GUIDE))

    def test_given_each_instruction_file_when_authoring_guide_unread_then_the_main_deny_has_no_sentence(self):
        # Given the delegate sentence, which only a main-thread edit of a code file earns
        sentence = self.delegate_sentence()

        for path in INSTRUCTION_FILES:
            with self.subTest(path=path):
                # When the main thread and a subagent edit the same instruction file
                main_decision = self.decide_read(support.pre_edit(path))
                subagent_decision = self.decide_read(support.pre_edit(path, actor=support.SUBAGENT))

                # Then the main thread's deny has no sentence and equals the subagent's deny
                self.assert_denied_without(main_decision, sentence, self.docs_path(AUTHORING_GUIDE))
                self.assert_decision(subagent_decision, "deny")
                self.assertEqual(subagent_decision.reason, main_decision.reason)
                self.assertTrue(main_decision.reason.startswith("Read these files in full before editing " + path))

    def test_given_each_edit_tool_when_authoring_guide_unread_then_an_agents_md_edit_is_denied(self):
        sentence = self.delegate_sentence()

        for tool_name in EDIT_TOOLS:
            with self.subTest(tool_name=tool_name):
                decision = self.decide_read(support.pre_edit(AGENTS_FILE, tool_name=tool_name))

                self.assert_denied_without(decision, sentence, self.docs_path(AUTHORING_GUIDE))

    def test_given_each_instruction_file_when_authoring_guide_read_then_there_is_no_opinion_and_no_delegate_ask(self):
        for path in INSTRUCTION_FILES:
            for actor in ACTORS:
                with self.subTest(path=path, actor=actor):
                    reads = self.docs_reads(AUTHORING_GUIDE, actor=actor)

                    decision = self.decide_read(support.pre_edit(path, actor=actor), after=reads)

                    self.assertIsNone(decision)

    def test_given_an_unread_guide_when_an_instruction_file_is_denied_then_the_reason_matches_the_skill_file_format(self):
        skill_reason = self.decide_read(support.pre_edit(SKILL_FILE)).reason

        decision = self.decide_read(support.pre_edit(AGENTS_FILE))

        self.assert_decision(decision, "deny")
        self.assertEqual(skill_reason.replace(SKILL_FILE, "<path>"), decision.reason.replace(AGENTS_FILE, "<path>"))

    def test_given_each_ungated_file_when_nothing_was_read_then_there_is_no_opinion(self):
        for path in UNGATED_FILES:
            for actor in ACTORS:
                with self.subTest(path=path, actor=actor):
                    decision = self.decide_read(support.pre_edit(path, actor=actor))

                    self.assertIsNone(decision)

    def test_given_the_recorded_ledger_when_agents_md_is_edited_before_and_after_reading_the_guide_then_only_the_first_is_denied(self):
        event = support.pre_edit(AGENTS_FILE)

        before = self.handle_read(event)
        self.record(*self.docs_reads(AUTHORING_GUIDE))
        after = self.handle_read(event)

        self.assert_pre_tool_use_output(before, "deny")
        reason = before["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn(self.docs_path(AUTHORING_GUIDE), reason)
        self.assertIn("independent-implementation:skill-authoring", reason)
        self.assertIsNone(after)


class SkillScriptPrerequisitesTest(support.GateTestCase):
    def test_given_a_skill_script_when_the_main_thread_edits_unread_then_one_deny_leads_with_the_sentence(self):
        # Given the sentence the same edit's ask carries once both guide sets were read
        event = support.pre_edit(SKILL_SCRIPT_FILE)
        sentence = self.ask_reason_after(event, *CODE_GUIDES, AUTHORING_GUIDE)

        # When
        decision = self.decide_read(event)

        # Then
        guide_paths = self.docs_paths(*CODE_GUIDES, AUTHORING_GUIDE)
        self.assert_denied_leading_with(decision, sentence, SKILL_SCRIPT_FILE, *guide_paths)
        self.assertIn(CODE_SKILL_HINT, decision.reason)
        self.assertIn(INSTRUCTION_SKILL_HINT, decision.reason)

    def test_given_a_skill_script_when_only_code_guides_were_read_then_the_main_deny_leads_and_names_authoring(self):
        # Given the sentence the same edit's ask carries once both guide sets were read
        event = support.pre_edit(SKILL_SCRIPT_FILE)
        sentence = self.ask_reason_after(event, *CODE_GUIDES, AUTHORING_GUIDE)
        reads = self.docs_reads(*CODE_GUIDES)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_denied_leading_with(decision, sentence, SKILL_SCRIPT_FILE, self.docs_path(AUTHORING_GUIDE))
        self.assertIn(INSTRUCTION_SKILL_HINT, decision.reason)
        self.assert_reason_omits(decision, *self.docs_paths(*CODE_GUIDES))

    def test_given_a_skill_script_when_only_authoring_was_read_then_the_main_deny_leads_and_names_code_guides(self):
        # Given the sentence the same edit's ask carries once both guide sets were read
        event = support.pre_edit(SKILL_SCRIPT_FILE)
        sentence = self.ask_reason_after(event, *CODE_GUIDES, AUTHORING_GUIDE)
        reads = self.docs_reads(AUTHORING_GUIDE)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_denied_leading_with(decision, sentence, SKILL_SCRIPT_FILE, *self.docs_paths(*CODE_GUIDES))
        self.assertIn(CODE_SKILL_HINT, decision.reason)
        self.assert_reason_omits(decision, self.docs_path(AUTHORING_GUIDE))

    def test_given_a_skill_script_when_only_the_authoring_guide_was_read_then_deny_names_only_the_code_guides(self):
        # Given
        reads = self.docs_reads(AUTHORING_GUIDE, actor=support.SUBAGENT)
        event = support.pre_edit(SKILL_SCRIPT_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_denied_without(decision, self.delegate_sentence(), *self.docs_paths(*CODE_GUIDES))
        self.assert_reason_omits(decision, self.docs_path(AUTHORING_GUIDE))

    def test_given_a_skill_script_when_nothing_was_read_then_a_subagent_deny_has_no_delegate_sentence(self):
        # Given
        event = support.pre_edit(SKILL_SCRIPT_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event)

        # Then
        guide_paths = self.docs_paths(*CODE_GUIDES, AUTHORING_GUIDE)
        self.assert_denied_without(decision, self.delegate_sentence(), *guide_paths)

    def test_given_a_skill_script_when_both_guide_sets_were_read_then_the_main_thread_asks(self):
        # Given
        reads = self.docs_reads(*CODE_GUIDES, AUTHORING_GUIDE)
        event = support.pre_edit(SKILL_SCRIPT_FILE)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_decision(decision, "ask")

    def test_given_a_skill_script_when_both_guide_sets_were_read_then_a_subagent_is_allowed(self):
        # Given
        reads = self.docs_reads(*CODE_GUIDES, AUTHORING_GUIDE, actor=support.SUBAGENT)
        event = support.pre_edit(SKILL_SCRIPT_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assertIsNone(decision)


if __name__ == "__main__":
    unittest.main()
