"""Tests for `review_command`: a typed review command gets the review guides' paths as extra context.

Typing a slash command produces no Skill tool event, so rule 5 never sees it. The `UserPromptExpansion` hook gives the
review agent the instruction to read the style guide, for the commands rule 5 would gate as skills.
"""
import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

REVIEW_GUIDES = ("CODE_STYLE.md",)
REAL_DOCS_ROOT = os.path.realpath(os.path.join(support.REPO_ROOT, support.DOCS_DIR_NAME))
# The script finds its guides next to `hooks/`, and the ledger it must not touch is the default one under TMPDIR.
LEDGER_DIR_NAME = "llm-independent-implementation"

SPEC_REVIEW_COMMANDS = (
    "code-review",
    "security-review",
    "independent-implementation:code-review",
    "off-platform-core:code-review",
    "mattpocock-skills:Code-Review",
    "review-pr",
    "plugin:preview",
)
SPEC_OTHER_COMMANDS = ("simplify", "plugin:issue-tracking", "review-tools:simplify", "overview")
EVERY_REVIEW_COMMAND = tuple(dict.fromkeys(SPEC_REVIEW_COMMANDS + support.EVERY_REVIEW_SKILL))
EVERY_OTHER_COMMAND = tuple(dict.fromkeys(SPEC_OTHER_COMMANDS + support.UNGATED_SKILLS))

OTHER_EVENT_NAMES = ("PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop")
ARGS_FOR_A_REVIEW_COMMAND = ("", "low", "--comment 42 high", "simplify")
ARGS_THAT_MENTION_REVIEW = ("review", "code-review high", "security-review", "--include-nits review the diff")
SOURCES = ("bundled", "user", "plugin", "project")
EXPANSION_TYPES = ("slash_command", "mcp_prompt", "other_type")


class ReviewCommandTestCase(support.ScriptTestCase):
    def setUp(self):
        super().setUp()
        for guide in REVIEW_GUIDES:
            self.add_docs_file(guide)

    def review_output(self, event):
        return support.load_module("review_command").handle_review_command(event, self.docs_root)

    def guide_paths(self, docs_root):
        return [os.path.join(docs_root, guide) for guide in REVIEW_GUIDES]

    def assert_review_context(self, output, docs_root):
        """Exactly one UserPromptExpansion context, with no decision, that names the style guide, says to read it in full
        and apply it, and names no skill."""
        self.assertIsNotNone(output, "a review command produced no output")
        self.assertEqual({"hookSpecificOutput"}, set(output))
        hook_output = output["hookSpecificOutput"]
        self.assertEqual({"hookEventName", "additionalContext"}, set(hook_output))
        self.assertEqual("UserPromptExpansion", hook_output["hookEventName"])
        context = hook_output["additionalContext"]
        self.assertIsInstance(context, str)
        prose = context
        for path in self.guide_paths(docs_root):
            self.assertIn(path, context)
            prose = prose.replace(path, "")
        self.assertNotIn("CLEAN_CODE.md", context)
        self.assertRegex(prose.lower(), r"\bread\b")
        self.assertRegex(prose.lower(), r"\bapply\b")
        self.assertRegex(prose.lower(), r"\b(if|when|applicable|relevant|where|only|as needed)\b")
        self.assertIn("architecture", prose.lower())
        self.assert_prose_names_no_skill(prose)


class ReviewCommandHandleTest(ReviewCommandTestCase):
    def assert_same_output_for_each(self, command_name, field, values):
        expected = self.review_output(support.expansion_event(command_name))
        self.assert_review_context(expected, self.docs_root)
        for value in values:
            with self.subTest(**{field: value}):
                event = support.expansion_event(command_name, **{field: value})

                # When
                output = self.review_output(event)

                # Then
                self.assertEqual(expected, output)

    def assert_no_output_for_each(self, command_name, field, values):
        for value in values:
            with self.subTest(**{field: value}):
                event = support.expansion_event(command_name, **{field: value})

                # When
                output = self.review_output(event)

                # Then
                self.assertIsNone(output)

    def test_given_a_review_command_when_handled_then_the_output_is_one_context_that_names_code_style(self):
        # Given each command whose last segment contains "review", in any letter case
        for command_name in EVERY_REVIEW_COMMAND:
            with self.subTest(command_name=command_name):
                event = support.expansion_event(command_name)

                # When
                output = self.review_output(event)

                # Then
                self.assert_review_context(output, self.docs_root)

    def test_given_a_command_that_is_not_a_review_when_handled_then_there_is_no_output(self):
        # Given commands with no "review" in the last segment, or with it only in the plugin prefix or a middle segment
        for command_name in EVERY_OTHER_COMMAND:
            with self.subTest(command_name=command_name):
                event = support.expansion_event(command_name)

                # When
                output = self.review_output(event)

                # Then
                self.assertIsNone(output)

    def test_given_every_known_name_when_handled_then_the_hook_gives_context_exactly_when_rule_5_gates_the_name(self):
        # Given every name in the shared tables and the rule 5 predicate that decides which of them are reviews
        is_review_skill = support.load_module("gate_rules").is_review_skill

        for command_name in EVERY_REVIEW_COMMAND + EVERY_OTHER_COMMAND:
            with self.subTest(command_name=command_name):
                event = support.expansion_event(command_name)

                # When
                output = self.review_output(event)

                # Then
                self.assertEqual(is_review_skill(command_name), output is not None)

    def test_given_an_empty_command_name_when_the_prompt_names_a_review_then_there_is_no_output(self):
        # Given the typed prompt still reads "/code-review low", so only the command name can decide
        event = support.expansion_event("code-review")
        event["command_name"] = ""

        # When
        output = self.review_output(event)

        # Then
        self.assertIsNone(output)

    def test_given_a_missing_command_name_when_the_prompt_names_a_review_then_there_is_no_output(self):
        # Given the typed prompt still reads "/code-review low", so only the command name can decide
        event = support.expansion_event("code-review")
        del event["command_name"]

        # When
        output = self.review_output(event)

        # Then
        self.assertIsNone(output)

    def test_given_an_event_for_another_hook_when_it_names_a_review_command_then_there_is_no_output(self):
        # Given the same fields under each other event name
        for event_name in OTHER_EVENT_NAMES:
            with self.subTest(hook_event_name=event_name):
                event = support.expansion_event("code-review", hook_event_name=event_name)

                # When
                output = self.review_output(event)

                # Then
                self.assertIsNone(output)

    def test_given_a_skill_call_event_for_a_review_skill_when_handled_then_there_is_no_output(self):
        # Given the PreToolUse Skill event that rule 5 gates
        event = support.pre_skill("code-review")

        # When
        output = self.review_output(event)

        # Then
        self.assertIsNone(output)

    def test_given_a_review_command_when_command_args_vary_then_the_output_is_the_same(self):
        self.assert_same_output_for_each("code-review", "command_args", ARGS_FOR_A_REVIEW_COMMAND)

    def test_given_a_non_review_command_when_command_args_mention_review_then_there_is_no_output(self):
        self.assert_no_output_for_each("simplify", "command_args", ARGS_THAT_MENTION_REVIEW)

    def test_given_a_review_command_when_command_source_varies_then_the_output_is_the_same(self):
        self.assert_same_output_for_each("code-review", "command_source", SOURCES)

    def test_given_a_non_review_command_when_command_source_varies_then_there_is_no_output(self):
        self.assert_no_output_for_each("simplify", "command_source", SOURCES)

    def test_given_a_review_command_when_expansion_type_varies_then_the_output_is_the_same(self):
        self.assert_same_output_for_each("code-review", "expansion_type", EXPANSION_TYPES)

    def test_given_a_non_review_command_when_expansion_type_varies_then_there_is_no_output(self):
        self.assert_no_output_for_each("simplify", "expansion_type", EXPANSION_TYPES)

    def test_given_an_event_with_only_an_event_name_and_a_review_command_when_handled_then_it_gets_the_context(self):
        # Given none of the optional fields
        event = {"hook_event_name": "UserPromptExpansion", "command_name": "code-review"}

        # When
        output = self.review_output(event)

        # Then
        self.assert_review_context(output, self.docs_root)

    def test_given_an_event_with_only_an_event_name_and_another_command_when_handled_then_there_is_no_output(self):
        # Given none of the optional fields
        event = {"hook_event_name": "UserPromptExpansion", "command_name": "simplify"}

        # When
        output = self.review_output(event)

        # Then
        self.assertIsNone(output)


class ReviewCommandScriptTest(ReviewCommandTestCase):
    def run_review_command(self, event):
        return self.run_script_on("review_command.py", event)

    def record_guide_reads(self):
        for guide in REVIEW_GUIDES:
            read = support.post_read(os.path.join(REAL_DOCS_ROOT, guide))
            self.assert_silent(self.run_script_on("record.py", read))

    def ledger_dir(self):
        return os.path.join(self.workdir, LEDGER_DIR_NAME)

    def test_given_a_review_command_on_stdin_when_the_script_runs_then_it_prints_one_context_naming_code_style(self):
        # Given each example of a review command
        for command_name in SPEC_REVIEW_COMMANDS:
            with self.subTest(command_name=command_name):
                event = support.expansion_event(command_name)

                # When
                result = self.run_review_command(event)

                # Then
                self.assert_review_context(self.output_of(result), REAL_DOCS_ROOT)

    def test_given_a_command_that_is_not_a_review_on_stdin_when_the_script_runs_then_it_prints_nothing(self):
        # Given each example of a command that is not a review
        for command_name in SPEC_OTHER_COMMANDS:
            with self.subTest(command_name=command_name):
                event = support.expansion_event(command_name)

                # When
                result = self.run_review_command(event)

                # Then
                self.assert_silent(result)

    def test_given_an_empty_or_missing_command_name_on_stdin_when_the_script_runs_then_it_prints_nothing(self):
        # Given a prompt that reads "/code-review low" but a command name that is empty, then missing
        empty_name = support.expansion_event("code-review")
        empty_name["command_name"] = ""
        missing_name = support.expansion_event("code-review")
        del missing_name["command_name"]

        for label, event in (("empty", empty_name), ("missing", missing_name)):
            with self.subTest(command_name=label):
                # When
                result = self.run_review_command(event)

                # Then
                self.assert_silent(result)

    def test_given_another_hook_event_on_stdin_when_it_names_a_review_command_then_the_script_prints_nothing(self):
        # Given the same fields under each other event name
        for event_name in OTHER_EVENT_NAMES:
            with self.subTest(hook_event_name=event_name):
                event = support.expansion_event("code-review", hook_event_name=event_name)

                # When
                result = self.run_review_command(event)

                # Then
                self.assert_silent(result)

    def test_given_a_review_command_when_args_source_and_type_vary_then_the_script_prints_the_same_output(self):
        # Given the output for the default fields
        baseline = self.run_review_command(support.expansion_event("code-review"))
        self.assert_review_context(self.output_of(baseline), REAL_DOCS_ROOT)
        varied = (
            support.expansion_event("code-review", command_args=""),
            support.expansion_event("code-review", command_source="user"),
            support.expansion_event("code-review", expansion_type="mcp_prompt"),
        )

        for event in varied:
            with self.subTest(prompt=event["prompt"], source=event["command_source"], type=event["expansion_type"]):
                # When
                result = self.run_review_command(event)

                # Then
                self.assertEqual(baseline.stdout, result.stdout)

    def test_given_no_ledger_when_the_script_runs_then_it_creates_none(self):
        # Given a review command and a command that is not one
        for command_name in ("code-review", "simplify"):
            with self.subTest(command_name=command_name):
                event = support.expansion_event(command_name)

                # When
                self.run_review_command(event)

                # Then
                self.assertFalse(os.path.exists(self.ledger_dir()))

    def test_given_code_style_was_recorded_when_a_review_command_runs_then_the_output_and_ledger_do_not_change(self):
        # Given the output of a run with an empty ledger
        event = support.expansion_event("code-review")
        run_without_reads = self.run_review_command(event)
        self.assert_review_context(self.output_of(run_without_reads), REAL_DOCS_ROOT)
        self.record_guide_reads()
        entries_before = self.logged_entries("main")

        # When the guides are already in the ledger
        result = self.run_review_command(event)

        # Then the context is still added, and the ledger holds what it held
        self.assertEqual(run_without_reads.stdout, result.stdout)
        self.assertEqual(entries_before, self.logged_entries("main"))


if __name__ == "__main__":
    unittest.main()
