"""Tests for `read_gate.decide_read_gate` on agent dispatch, review skill and plan exit calls."""
import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

CODE_GUIDES = ("CODE_STYLE.md", "CLEAN_ARCHITECTURE.md")
REVIEW_GUIDES = ("CLEAN_CODE.md", "CLEAN_ARCHITECTURE.md")
IMPLEMENTATION_PROCEDURE = "references/implementation.md"

CODING_CAPABLE_TYPES = (
    None, "general-purpose", "claude", "fork", "custom-implementer",
    "independent-implementation:implementer", "agile-workflow:administrative-agent",
)
READ_ONLY_TYPES = ("Explore", "Plan", "claude-code-guide", "statusline-setup", "web-fetch")
PLUGIN_REVIEWER_TYPE = "independent-implementation:code-reviewer"
# Names that resemble the plugin's read-only reviewer. Each is a different agent that keeps the dispatch gate.
REVIEWER_LOOKALIKE_TYPES = (
    "code-reviewer",
    "other:code-reviewer",
    "evil-independent-implementation:code-reviewer",
    "other:independent-implementation:code-reviewer",
    "independent-implementation:code-reviewer-helper",
)
PLUGIN_ANALYST_TYPE = "independent-implementation:post-mortem-analyst"
# Names that resemble the plugin's post-mortem analyst. Each is a different agent that keeps the dispatch gate.
ANALYST_LOOKALIKE_TYPES = (
    "post-mortem-analyst",
    "other:post-mortem-analyst",
    "evil-independent-implementation:post-mortem-analyst",
    "other:independent-implementation:post-mortem-analyst",
    "independent-implementation:post-mortem-analyst-helper",
)

REVIEW_SKILLS = (
    "code-review",
    "security-review",
    "engineering:code-review",
    "off-platform-core:code-review",
    "mattpocock-skills:code-review",
    "plugin:security-review",
)
NON_REVIEW_SKILLS = (
    "engineering:architecture",
    "tdd",
    "mattpocock-skills:tdd",
) + support.UNGATED_SKILLS

# One empty read state over every kind of name: code-review and security-review names, other names that contain
# "review" and names that do not.
OUTCOMES_ACROSS_EVERY_KIND_OF_NAME = (
    ("review-tools:simplify", None),
    ("independent-implementation:review-sources", "deny"),
    (support.BUNDLED_CODE_REVIEW, "deny"),
    ("security-review", "deny"),
    ("overview", None),
    ("plugin:issue-tracking", None),
    ("coding-agent-skills:reviewing-code", "deny"),
    ("plugin:preview", "deny"),
    ("reviewer-plugin:deploy", None),
    (support.BUNDLED_CODE_REVIEW, "deny"),
    ("independent-implementation:code-review-helper", "deny"),
    ("simplify", None),
    ("plugin:Code-Review", "deny"),
)


def outcome_kind(decision):
    return None if decision is None else decision.kind


class AgentDispatchGateTest(support.GateTestCase):
    def test_given_coding_capable_agent_types_when_dispatched_unread_then_deny_names_the_procedure(self):
        # Given each coding-capable type, including a missing one
        for subagent_type in CODING_CAPABLE_TYPES:
            with self.subTest(subagent_type=subagent_type):
                event = support.pre_agent(subagent_type)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, self.docs_path(IMPLEMENTATION_PROCEDURE))

    def test_given_read_only_agent_types_when_dispatched_unread_then_there_is_no_opinion(self):
        # Given each read-only type
        for subagent_type in READ_ONLY_TYPES:
            with self.subTest(subagent_type=subagent_type):
                event = support.pre_agent(subagent_type)

                # When
                decision = self.decide_read(event)

                # Then
                self.assertIsNone(decision)

    def test_given_the_plugin_reviewer_when_dispatched_unread_then_there_is_no_opinion(self):
        # Given
        event = support.pre_agent(PLUGIN_REVIEWER_TYPE)

        # When
        decision = self.decide_read(event)

        # Then
        self.assertIsNone(decision)

    def test_given_reviewer_lookalike_types_when_dispatched_unread_then_deny_names_the_procedure(self):
        # Given each name that resembles the plugin's reviewer
        for subagent_type in REVIEWER_LOOKALIKE_TYPES:
            with self.subTest(subagent_type=subagent_type):
                event = support.pre_agent(subagent_type)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, self.docs_path(IMPLEMENTATION_PROCEDURE))

    def test_given_the_plugin_analyst_when_dispatched_unread_then_there_is_no_opinion(self):
        # Given
        event = support.pre_agent(PLUGIN_ANALYST_TYPE)

        # When
        decision = self.decide_read(event)

        # Then
        self.assertIsNone(decision)

    def test_given_analyst_lookalike_types_when_dispatched_unread_then_deny_names_the_procedure(self):
        # Given each name that resembles the plugin's analyst
        for subagent_type in ANALYST_LOOKALIKE_TYPES:
            with self.subTest(subagent_type=subagent_type):
                event = support.pre_agent(subagent_type)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, self.docs_path(IMPLEMENTATION_PROCEDURE))

    def test_given_the_procedure_was_read_when_a_coding_agent_is_dispatched_then_it_is_allowed(self):
        # Given
        reads = self.docs_reads(IMPLEMENTATION_PROCEDURE)
        event = support.pre_agent("general-purpose")

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assertIsNone(decision)

    def test_given_a_different_guide_was_read_when_a_coding_agent_is_dispatched_then_it_is_denied(self):
        # Given
        reads = self.docs_reads(*CODE_GUIDES)
        event = support.pre_agent("general-purpose")

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_denied_naming(decision, self.docs_path(IMPLEMENTATION_PROCEDURE))

    def test_given_the_main_thread_dispatching_a_coding_agent_unread_then_the_deny_has_no_delegate_sentence(self):
        # Given
        event = support.pre_agent("general-purpose")

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_without(decision, self.delegate_sentence(), self.docs_path(IMPLEMENTATION_PROCEDURE))

    def test_given_a_subagent_when_it_dispatches_a_coding_agent_unread_then_it_is_denied(self):
        # Given
        event = support.pre_agent("general-purpose", actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_naming(decision, self.docs_path(IMPLEMENTATION_PROCEDURE))


class ReviewSkillGateTest(support.GateTestCase):
    def test_given_review_skills_when_called_with_no_guide_read_then_deny_names_both_review_guides(self):
        # Given each review skill name
        for skill in REVIEW_SKILLS:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, *self.docs_paths(*REVIEW_GUIDES))

    def test_given_the_main_thread_when_it_calls_a_review_skill_unread_then_the_deny_has_no_delegate_sentence(self):
        # Given
        event = support.pre_skill("code-review")

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_without(decision, self.delegate_sentence(), *self.docs_paths(*REVIEW_GUIDES))

    def test_given_review_skills_when_both_review_guides_were_read_then_they_are_allowed(self):
        # Given
        reads = self.docs_reads(*REVIEW_GUIDES)

        for skill in REVIEW_SKILLS:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                decision = self.decide_read(event, after=reads)

                # Then
                self.assertIsNone(decision)

    def test_given_only_clean_architecture_was_read_when_a_review_skill_is_called_then_deny_names_clean_code(self):
        # Given
        reads = self.docs_reads("CLEAN_ARCHITECTURE.md")
        event = support.pre_skill("engineering:code-review")

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_denied_naming(decision, self.docs_path("CLEAN_CODE.md"))
        self.assert_reason_omits(decision, self.docs_path("CLEAN_ARCHITECTURE.md"))

    def test_given_skills_with_no_review_in_the_last_segment_when_called_unread_then_no_opinion(self):
        # Given each non-review skill name
        for skill in NON_REVIEW_SKILLS:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                decision = self.decide_read(event)

                # Then
                self.assertIsNone(decision)

    def test_given_a_namespaced_review_skill_when_called_unread_then_it_requires_both_review_guides(self):
        # Given
        event = support.pre_skill("mattpocock-skills:code-review")

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_naming(decision, *self.docs_paths(*REVIEW_GUIDES))


class ReviewNameMatchGateTest(support.GateTestCase):
    def test_given_unread_guides_when_bundled_code_review_is_called_then_deny_names_the_unread_ones(self):
        # Given each read state short of both guides: nothing, only CLEAN_CODE.md and only CLEAN_ARCHITECTURE.md
        for guides_read in ((), ("CLEAN_CODE.md",), ("CLEAN_ARCHITECTURE.md",)):
            with self.subTest(guides_read=guides_read):
                reads = self.docs_reads(*guides_read)
                unread = [guide for guide in REVIEW_GUIDES if guide not in guides_read]
                event = support.pre_skill(support.BUNDLED_CODE_REVIEW)

                # When
                decision = self.decide_read(event, after=reads)

                # Then
                self.assert_denied_naming(decision, *self.docs_paths(*unread))
                self.assert_reason_omits(decision, *self.docs_paths(*guides_read))

    def test_given_both_guides_were_read_when_bundled_code_review_is_called_then_it_is_allowed(self):
        # Given
        reads = self.docs_reads(*REVIEW_GUIDES)
        event = support.pre_skill(support.BUNDLED_CODE_REVIEW)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assertIsNone(decision)

    def test_given_nothing_read_when_code_review_and_security_review_names_are_called_then_each_is_denied(self):
        # Given each name whose last segment is code-review or security-review, with the lookalikes of the bundled review skill
        for skill in support.CODE_OR_SECURITY_REVIEW_SKILLS:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, *self.docs_paths(*REVIEW_GUIDES))

    def test_given_one_guide_read_when_code_review_and_security_review_names_are_called_then_deny_names_the_other(self):
        # Given
        reads = self.docs_reads("CLEAN_CODE.md")

        for skill in support.CODE_OR_SECURITY_REVIEW_SKILLS:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                decision = self.decide_read(event, after=reads)

                # Then
                self.assert_denied_naming(decision, self.docs_path("CLEAN_ARCHITECTURE.md"))
                self.assert_reason_omits(decision, self.docs_path("CLEAN_CODE.md"))

    def test_given_nothing_read_when_a_last_segment_contains_review_then_deny_names_both_review_guides(self):
        # Given each other name whose last segment contains "review", in any letter case and at any position
        for skill in support.OTHER_SKILLS_CONTAINING_REVIEW:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, *self.docs_paths(*REVIEW_GUIDES))

    def test_given_nothing_read_when_review_is_inside_a_longer_word_then_deny_names_both_review_guides(self):
        # Given each name such as "preview", where "review" is not a word or hyphen-separated token of its own
        for skill in support.REVIEW_INSIDE_A_LONGER_WORD:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, *self.docs_paths(*REVIEW_GUIDES))

    def test_given_one_guide_read_when_a_last_segment_contains_review_then_deny_names_the_other_guide(self):
        # Given
        reads = self.docs_reads("CLEAN_CODE.md")

        for skill in support.OTHER_SKILLS_CONTAINING_REVIEW:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                decision = self.decide_read(event, after=reads)

                # Then
                self.assert_denied_naming(decision, self.docs_path("CLEAN_ARCHITECTURE.md"))
                self.assert_reason_omits(decision, self.docs_path("CLEAN_CODE.md"))

    def test_given_both_review_guides_were_read_when_every_review_skill_is_called_then_all_are_allowed(self):
        # Given every name that is gated, including independent-implementation:code-review
        reads = self.docs_reads(*REVIEW_GUIDES)

        for skill in support.EVERY_REVIEW_SKILL:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                decision = self.decide_read(event, after=reads)

                # Then
                self.assertIsNone(decision)

    def test_given_review_only_outside_the_last_segment_when_called_unread_then_there_is_no_opinion(self):
        # Given each name with "review" in its plugin prefix or a middle segment only
        for skill in support.REVIEW_ONLY_OUTSIDE_THE_LAST_SEGMENT:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                decision = self.decide_read(event)

                # Then
                self.assertIsNone(decision)

    def test_given_nothing_read_when_every_kind_of_name_is_called_then_only_the_review_names_are_denied(self):
        # Given one empty read state and review names of every kind interleaved with names that are not review skills
        skills = [skill for skill, _ in OUTCOMES_ACROSS_EVERY_KIND_OF_NAME]

        # When
        outcomes = [(skill, outcome_kind(self.decide_read(support.pre_skill(skill)))) for skill in skills]

        # Then
        self.assertEqual(list(OUTCOMES_ACROSS_EVERY_KIND_OF_NAME), outcomes)

    def test_given_nothing_read_when_a_gated_name_is_denied_then_the_reason_points_to_no_skill(self):
        # Given each name whose last segment is code-review or security-review
        for skill in support.CODE_OR_SECURITY_REVIEW_SKILLS:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, *self.docs_paths(*REVIEW_GUIDES))
                self.assert_reason_points_to_no_skill(decision.reason)


class ExitPlanModeGateTest(support.GateTestCase):
    def test_given_a_tracker_plan_when_exiting_plan_mode_without_a_design_review_then_there_is_no_opinion(self):
        # Given
        event = support.pre_exit_plan_mode()
        event["tool_input"]["plan"] = "Read the project tracker and summarize overdue stories."

        # When
        decision = self.decide_read(event)

        # Then
        self.assertIsNone(decision)


class UnrelatedToolTest(support.GateTestCase):
    def test_given_an_unrelated_tool_when_nothing_was_read_then_there_is_no_opinion(self):
        # Given
        event = support.pre_other_tool("Grep")

        # When
        decision = self.decide_read(event)

        # Then
        self.assertIsNone(decision)


if __name__ == "__main__":
    unittest.main()
