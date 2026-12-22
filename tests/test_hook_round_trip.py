"""Round trips through the real scripts: `record.py` logs an event, and a gate script reads the log in a new process.

Every script runs as a subprocess with TMPDIR pointed at a temporary directory, so they find the shared package ledger the
way they do when Claude Code starts them.
"""
import json
import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402
from test_hooks_registration import load_config, registrations_of, script_of  # noqa: E402

JAVA_FILE = "/work/project/src/Service.java"
RUBY_FILE = "/work/project/src/service.rb"
REAL_DOCS_ROOT = os.path.join(support.REPO_ROOT, support.DOCS_DIR_NAME)
CODE_GUIDES = ("CODE_STYLE.md",)
def guide_reads(*names, actor=support.MAIN):
    return [support.post_read(os.path.join(REAL_DOCS_ROOT, name), actor) for name in names]


class RecordThenGateTest(support.ScriptTestCase):
    def record_all(self, events):
        for event in events:
            self.assert_silent(self.run_script_on("record.py", event))

    def test_given_a_main_thread_code_edit_denied_before_the_guide_read_when_the_read_is_recorded_then_it_asks(self):
        # Given a main-thread edit of a Java file, denied while code style is unread
        edit = support.pre_edit(JAVA_FILE)
        denied = self.run_script_on("read_gate.py", edit)
        self.assert_denied_by(denied, "CODE_STYLE.md")

        # When the read is recorded and the edit is tried again
        self.record_all(guide_reads(*CODE_GUIDES))
        asked = self.run_script_on("read_gate.py", edit)

        # Then the retry asks, and the deny that came first began with the sentence the ask carries
        ask = self.output_of(asked)["hookSpecificOutput"]
        self.assertEqual("ask", ask["permissionDecision"])
        sentence = ask["permissionDecisionReason"]
        self.assertEqual(sentence, self.deny_reason_of(denied)[:len(sentence)])

    def test_given_a_subagent_edit_denied_before_the_code_guides_when_they_are_recorded_then_it_is_allowed(self):
        # Given a subagent edit of a Ruby file, denied while the code guides are unread
        edit = support.pre_edit(RUBY_FILE, actor=support.SUBAGENT)
        self.assert_denied_by(self.run_script_on("read_gate.py", edit), "CODE_STYLE.md")

        # When the subagent's reads are recorded and the edit is tried again
        self.record_all(guide_reads(*CODE_GUIDES, actor=support.SUBAGENT))
        result = self.run_script_on("read_gate.py", edit)

        # Then
        self.assert_silent(result)

    def test_given_bundled_code_review_denied_before_the_guides_when_they_are_recorded_then_it_is_allowed(self):
        # Given the skill that tells the agent to read the guides, called before it read them
        call = support.pre_skill(support.BUNDLED_CODE_REVIEW)
        self.assert_denied_by(self.run_script_on("read_gate.py", call), "CLEAN_CODE.md")

        # When both guide reads are recorded and the call is tried again
        self.record_all(guide_reads("CLEAN_CODE.md", "CLEAN_ARCHITECTURE.md"))
        result = self.run_script_on("read_gate.py", call)

        # Then
        self.assert_silent(result)

    def registered_decisions(self, event):
        decisions = []
        for route in registrations_of(load_config()):
            if route.event != event["hook_event_name"]:
                continue
            if route.matcher and event.get("tool_name") not in route.matcher.split("|"):
                continue
            result = self.run_script_on(script_of(route.command), event)
            self.assertEqual(0, result.returncode, result.stderr)
            if result.stdout.strip():
                decisions.append(json.loads(result.stdout))
        return decisions

    def test_given_a_review_with_required_reads_when_the_turn_finishes_then_its_reply_can_use_any_format(self):
        for reply in ('{"verdict":"pass","findings":[]}', "The tracker update is complete."):
            with self.subTest(reply=reply):
                # Given both standards were read and the review ran in this session.
                for read in guide_reads("CLEAN_CODE.md", "CLEAN_ARCHITECTURE.md"):
                    self.assertEqual([], self.registered_decisions(read))
                self.assertEqual([], self.registered_decisions(support.pre_skill("code-review")))
                self.assertEqual([], self.registered_decisions(support.post_skill("code-review")))
                stop = support.stop_event(reply)

                # When
                decisions = self.registered_decisions(stop)

                # Then
                self.assertEqual([], decisions)

    def test_given_a_typed_review_command_when_the_registered_hooks_run_then_one_context_names_the_guides(self):
        # Given the event a typed `/code-review low` produces, which has no Skill tool event behind it
        event = support.expansion_event("code-review")

        # When
        decisions = self.registered_decisions(event)

        # Then
        self.assertEqual(1, len(decisions))
        hook_output = decisions[0]["hookSpecificOutput"]
        self.assertEqual("UserPromptExpansion", hook_output["hookEventName"])
        for guide in ("CLEAN_CODE.md", "CLEAN_ARCHITECTURE.md"):
            self.assertIn(os.path.join(os.path.realpath(REAL_DOCS_ROOT), guide), hook_output["additionalContext"])

    def test_given_a_typed_command_that_is_not_a_review_when_the_registered_hooks_run_then_nothing_is_added(self):
        # Given
        event = support.expansion_event("simplify")

        # When
        decisions = self.registered_decisions(event)

        # Then
        self.assertEqual([], decisions)

if __name__ == "__main__":
    unittest.main()
