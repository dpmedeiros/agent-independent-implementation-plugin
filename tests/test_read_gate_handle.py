"""Tests for `read_gate.handle_read_gate`: loading the ledger, deciding and formatting the PreToolUse output.

Which entries an agent sees (isolation, fork inheritance) is pinned in `test_ledger_store.py`.
"""
import os
import re
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

JAVA_FILE = "/work/project/src/Service.java"
CODE_GUIDES = ("CODE_STYLE.md",)
REVIEW_GUIDES = ("CLEAN_CODE.md", "CLEAN_ARCHITECTURE.md")
BASH_COMMANDS_ABOUT_CODE = ("javap -c Foo", 'git commit -m "msg"')
SKILL_ID = re.compile(r"\b(?:[\w-]+(?::[\w-]+)+|independent-implementation)\b")


class HandleReadGateTest(support.GateTestCase):
    def test_given_unread_guides_when_a_call_is_denied_then_the_reason_names_the_paths_and_any_matching_skills(self):
        self.add_docs_file("code-style/javascript.md")
        cases = (
            (support.pre_edit(JAVA_FILE), CODE_GUIDES, {"independent-implementation"}),
            (support.pre_edit("AGENTS.md"), ("SKILL_AUTHORING.md",), {"independent-implementation:skill-authoring"}),
            (
                support.pre_edit("skills/example/scripts/build.js"),
                ("CODE_STYLE.md", "code-style/javascript.md", "SKILL_AUTHORING.md"),
                {"independent-implementation", "independent-implementation:skill-authoring"},
            ),
            (support.pre_agent("general-purpose"), ("references/implementation.md",), {"independent-implementation"}),
            (support.pre_skill("security-review"), ("CLEAN_CODE.md", "CLEAN_ARCHITECTURE.md"), set()),
        )
        guide_pattern = re.escape(self.docs_root) + r"/[\w./-]+\.md\b"
        required_guide = re.compile(r"^- (" + guide_pattern + r")$", re.MULTILINE)
        fallback = self.docs_path("references/implementation.md")

        for event, guides, skills in cases:
            with self.subTest(call=event["tool_input"]):
                output = self.handle_read(event)

                self.assert_pre_tool_use_output(output, "deny")
                reason = output["hookSpecificOutput"]["permissionDecisionReason"]
                required = set(required_guide.findall(reason))
                self.assertEqual(set(self.docs_paths(*guides)), required)
                optional = set(re.findall(guide_pattern, reason)) - required
                self.assertEqual({fallback} if "CODE_STYLE.md" in guides else set(), optional)
                prose = re.sub(guide_pattern, "", reason)
                self.assertEqual(skills, set(SKILL_ID.findall(prose)))

    def test_given_no_ledger_yet_when_a_main_thread_edits_code_then_the_edit_is_denied_with_the_hook_output(self):
        # Given
        event = support.pre_edit(JAVA_FILE)

        # When
        output = self.handle_read(event)

        # Then
        self.assert_pre_tool_use_output(output, "deny")
        reason = output["hookSpecificOutput"]["permissionDecisionReason"]
        for path in self.docs_paths(*CODE_GUIDES):
            self.assertIn(path, reason)

    def test_given_a_denied_code_edit_when_the_guide_is_read_and_retried_then_the_ask_sentence_led_the_deny(self):
        # Given the edit, denied while code style is unread
        event = support.pre_edit(JAVA_FILE)
        denied = self.handle_read(event)

        # When code style is read and recorded, and the same edit is retried
        self.record(*self.docs_reads(*CODE_GUIDES))
        asked = self.handle_read(event)

        # Then the retry asks, and the deny that came first began with the sentence the ask carries
        self.assert_pre_tool_use_output(denied, "deny")
        self.assert_pre_tool_use_output(asked, "ask")
        sentence = asked["hookSpecificOutput"]["permissionDecisionReason"]
        deny_reason = denied["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertEqual(sentence, deny_reason[:len(sentence)])

    def test_given_code_style_was_read_when_a_main_thread_edits_code_then_the_edit_asks(self):
        # Given
        self.record(*self.docs_reads(*CODE_GUIDES))
        event = support.pre_edit(JAVA_FILE)

        # When
        output = self.handle_read(event)

        # Then
        self.assert_pre_tool_use_output(output, "ask")

    def test_given_no_design_review_when_the_main_thread_exits_plan_mode_then_the_hook_stays_silent(self):
        # Given
        event = support.pre_exit_plan_mode()

        # When
        output = self.handle_read(event)

        # Then
        self.assertIsNone(output)

    def test_given_the_implementation_procedure_was_read_when_a_coding_agent_is_dispatched_then_it_is_allowed(self):
        # Given
        self.record(*self.docs_reads("references/implementation.md"))
        event = support.pre_agent("general-purpose")

        # When
        output = self.handle_read(event)

        # Then
        self.assertIsNone(output)

    def test_given_no_review_guides_read_when_a_review_skill_is_called_then_it_is_denied(self):
        # Given
        event = support.pre_skill("engineering:code-review")

        # When
        output = self.handle_read(event)

        # Then
        self.assert_pre_tool_use_output(output, "deny")

    def test_given_bash_commands_when_handled_then_they_are_ignored(self):
        # Given commands that the shell guard decides on, with nothing read
        for command in BASH_COMMANDS_ABOUT_CODE:
            with self.subTest(command=command):
                event = support.pre_bash(command)

                # When
                output = self.handle_read(event)

                # Then
                self.assertIsNone(output)


class ReviewNameMatchHandleTest(support.GateTestCase):
    def deny_reason_of(self, output):
        self.assert_pre_tool_use_output(output, "deny")
        return output["hookSpecificOutput"]["permissionDecisionReason"]

    def assert_bundled_code_review_is_denied_after_reading(self, *guides_read):
        # Given the recorded reads
        self.record(*self.docs_reads(*guides_read))
        unread = [guide for guide in REVIEW_GUIDES if guide not in guides_read]
        event = support.pre_skill(support.BUNDLED_CODE_REVIEW)

        # When
        output = self.handle_read(event)

        # Then
        reason = self.deny_reason_of(output)
        for path in self.docs_paths(*unread):
            self.assertIn(path, reason)
        for path in self.docs_paths(*guides_read):
            self.assertNotIn(path, reason)

    def test_given_no_reads_when_bundled_code_review_is_called_then_it_is_denied_naming_both_guides(self):
        self.assert_bundled_code_review_is_denied_after_reading()

    def test_given_only_clean_code_was_recorded_when_bundled_code_review_is_called_then_it_is_denied(self):
        self.assert_bundled_code_review_is_denied_after_reading("CLEAN_CODE.md")

    def test_given_only_clean_architecture_was_recorded_when_bundled_code_review_is_called_then_denied(self):
        self.assert_bundled_code_review_is_denied_after_reading("CLEAN_ARCHITECTURE.md")

    def test_given_both_guides_were_recorded_when_bundled_code_review_is_called_then_the_hook_stays_silent(self):
        # Given
        self.record(*self.docs_reads(*REVIEW_GUIDES))
        event = support.pre_skill(support.BUNDLED_CODE_REVIEW)

        # When
        output = self.handle_read(event)

        # Then
        self.assertIsNone(output)

    def test_given_any_calling_agent_with_no_reads_when_it_calls_bundled_code_review_then_it_is_denied(self):
        # Given a main thread, a subagent and a fork, none of which read a guide
        for actor in (support.MAIN, support.SUBAGENT, support.FORK):
            with self.subTest(agent_type=actor.agent_type):
                event = support.pre_skill(support.BUNDLED_CODE_REVIEW, actor=actor)

                # When
                output = self.handle_read(event)

                # Then
                self.assert_pre_tool_use_output(output, "deny")

    def test_given_an_empty_ledger_when_every_kind_of_name_is_called_then_only_the_review_names_are_denied(self):
        # Given one empty ledger and review names of every kind interleaved with names that are not review skills
        skills = (
            "review-tools:simplify",
            "evil-independent-implementation:code-review",
            support.BUNDLED_CODE_REVIEW,
            "overview",
            "plugin:issue-tracking",
            "coding-agent-skills:reviewing-code",
            "plugin:preview",
            "reviewer-plugin:deploy",
            "off-platform-core:code-review",
            "plugin:Code-Review",
            "simplify",
        )

        # When
        outputs = [self.handle_read(support.pre_skill(skill)) for skill in skills]

        # Then
        outcomes = [(skill, None if output is None else output["hookSpecificOutput"]["permissionDecision"])
                    for skill, output in zip(skills, outputs)]
        self.assertEqual(
            [
                ("review-tools:simplify", None),
                ("evil-independent-implementation:code-review", "deny"),
                (support.BUNDLED_CODE_REVIEW, "deny"),
                ("overview", None),
                ("plugin:issue-tracking", None),
                ("coding-agent-skills:reviewing-code", "deny"),
                ("plugin:preview", "deny"),
                ("reviewer-plugin:deploy", None),
                ("off-platform-core:code-review", "deny"),
                ("plugin:Code-Review", "deny"),
                ("simplify", None),
            ],
            outcomes,
        )

    def test_given_no_reads_when_gated_review_names_are_called_then_the_deny_message_is_the_same_for_all(self):
        # Given the message for the plain review skill, which does not depend on the name
        expected = self.deny_reason_of(self.handle_read(support.pre_skill("code-review")))

        for skill in support.EVERY_REVIEW_SKILL:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                output = self.handle_read(event)

                # Then
                self.assertEqual(expected, self.deny_reason_of(output))

    def test_given_no_reads_when_a_review_skill_is_denied_then_the_reason_lists_the_guides_and_points_to_no_skill(self):
        # Given every name that is gated, including independent-implementation:code-review
        for skill in support.EVERY_REVIEW_SKILL:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                output = self.handle_read(event)

                # Then
                reason = self.deny_reason_of(output)
                for path in self.docs_paths(*REVIEW_GUIDES):
                    self.assertIn(path, reason)
                self.assert_reason_points_to_no_skill(reason)

    def test_given_both_guides_were_recorded_when_every_review_skill_is_called_then_the_hook_stays_silent(self):
        # Given
        self.record(*self.docs_reads(*REVIEW_GUIDES))

        for skill in support.EVERY_REVIEW_SKILL:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                output = self.handle_read(event)

                # Then
                self.assertIsNone(output)

    def test_given_an_empty_ledger_when_ungated_names_are_called_then_the_hook_stays_silent(self):
        # Given names with no "review" in the last segment, or with it only in the plugin prefix or a middle segment
        for skill in support.UNGATED_SKILLS:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                output = self.handle_read(event)

                # Then
                self.assertIsNone(output)


class DefaultDocsRootTest(unittest.TestCase):
    def test_given_the_installed_plugin_when_the_default_docs_root_is_resolved_then_it_is_the_guides_directory(self):
        # Given
        expected = os.path.realpath(os.path.join(support.REPO_ROOT, support.DOCS_DIR_NAME))

        # When
        docs_root = support.load_module("read_gate").default_docs_root()

        # Then
        self.assertEqual(expected, os.path.realpath(docs_root))
        self.assertTrue(os.path.isdir(docs_root))


if __name__ == "__main__":
    unittest.main()
