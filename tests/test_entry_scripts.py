"""Tests for the four entry scripts as the real files, run as subprocesses with TMPDIR in a temporary directory."""
import json
import os
import subprocess
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

JAVA_FILE = "/work/project/src/Service.java"
NOTES_FILE = "/work/project/docs/notes.md"

NAMES_GATED_BY_CONTAINING_REVIEW = (
    "independent-implementation:review-sources",
    "coding-agent-skills:reviewing-code",
    "independent-implementation:code-review-helper",
    "plugin:Code-Review",
    "plugin:preview",
    "review",
)
ENTRY_SCRIPTS = ("record.py", "read_gate.py", "shell_guard.py", "review_command.py")
UNUSABLE_STDIN = ("{not json", "", "[1, 2]")


class MalformedStdinTest(support.ScriptTestCase):
    def assert_fails_open_on_unusable_stdin(self, script_name):
        for stdin_text in UNUSABLE_STDIN:
            with self.subTest(script=script_name, stdin_text=stdin_text):
                # When
                result = self.run_script(script_name, stdin_text)

                # Then
                self.assert_failed_open(result)

    def test_given_unusable_stdin_when_record_runs_then_it_exits_zero_with_a_system_message_and_allows(self):
        self.assert_fails_open_on_unusable_stdin("record.py")

    def test_given_unusable_stdin_when_read_gate_runs_then_it_exits_zero_with_a_system_message_and_allows(self):
        self.assert_fails_open_on_unusable_stdin("read_gate.py")

    def test_given_unusable_stdin_when_shell_guard_runs_then_it_exits_zero_with_a_system_message_and_allows(self):
        self.assert_fails_open_on_unusable_stdin("shell_guard.py")

    def test_given_unusable_stdin_when_review_command_runs_then_it_exits_zero_with_a_system_message_and_allows(self):
        self.assert_fails_open_on_unusable_stdin("review_command.py")


class ImportTest(unittest.TestCase):
    def import_script(self, script_name):
        module_name = os.path.splitext(script_name)[0]
        support.load_module(module_name)
        code = "import sys; sys.path.insert(0, sys.argv[1]); import " + module_name
        return subprocess.run(
            [sys.executable, "-I", "-B", "-c", code, support.HOOKS_DIR],
            input="",
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_given_each_entry_script_when_it_is_imported_then_it_prints_nothing_and_runs_no_hook(self):
        for script_name in ENTRY_SCRIPTS:
            with self.subTest(script=script_name):
                # When
                result = self.import_script(script_name)

                # Then
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertEqual("", result.stdout)


class ScriptOutputTest(support.ScriptTestCase):
    def test_given_a_main_thread_code_edit_on_stdin_when_read_gate_runs_then_it_prints_a_deny_decision(self):
        # Given
        event = support.pre_edit(JAVA_FILE)

        # When
        result = self.run_script_on("read_gate.py", event)

        # Then
        self.assert_denied_by(result, support.DOCS_DIR_NAME + "/CODE_STYLE.md")

    def test_given_a_non_code_edit_on_stdin_when_read_gate_runs_then_it_prints_nothing(self):
        # Given
        event = support.pre_edit(NOTES_FILE)

        # When
        result = self.run_script_on("read_gate.py", event)

        # Then
        self.assert_silent(result)

    def test_given_bundled_code_review_on_stdin_when_read_gate_runs_with_no_reads_then_it_prints_a_deny(self):
        # Given
        event = support.pre_skill(support.BUNDLED_CODE_REVIEW)

        # When
        result = self.run_script_on("read_gate.py", event)

        # Then
        self.assert_denied_by(result, support.DOCS_DIR_NAME + "/CLEAN_CODE.md")
        self.assert_denied_by(result, support.DOCS_DIR_NAME + "/CLEAN_ARCHITECTURE.md")

    def test_given_code_review_and_security_review_names_on_stdin_when_read_gate_runs_then_it_prints_a_deny(self):
        # Given each name whose last segment is code-review or security-review, with the lookalikes of the bundled review skill
        for skill in support.CODE_OR_SECURITY_REVIEW_SKILLS:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                result = self.run_script_on("read_gate.py", event)

                # Then
                self.assert_denied_by(result, support.DOCS_DIR_NAME + "/CLEAN_CODE.md")
                self.assert_denied_by(result, support.DOCS_DIR_NAME + "/CLEAN_ARCHITECTURE.md")

    def test_given_names_that_contain_review_on_stdin_when_read_gate_runs_with_no_reads_then_it_prints_a_deny(self):
        # Given a name with "review" at the start, middle or end of its last segment, in mixed case or inside a word
        for skill in NAMES_GATED_BY_CONTAINING_REVIEW:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                result = self.run_script_on("read_gate.py", event)

                # Then
                self.assert_denied_by(result, support.DOCS_DIR_NAME + "/CLEAN_CODE.md")
                self.assert_denied_by(result, support.DOCS_DIR_NAME + "/CLEAN_ARCHITECTURE.md")

    def test_given_a_denied_review_skill_on_stdin_when_read_gate_runs_then_the_reason_points_to_no_skill(self):
        # Given a plain review skill and independent-implementation:code-review
        for skill in ("code-review", support.BUNDLED_CODE_REVIEW):
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                result = self.run_script_on("read_gate.py", event)

                # Then
                self.assert_denied_by(result, support.DOCS_DIR_NAME + "/CLEAN_CODE.md")
                self.assert_reason_points_to_no_skill(self.deny_reason_of(result))

    def test_given_ungated_names_on_stdin_when_read_gate_runs_with_no_reads_then_it_prints_nothing(self):
        # Given names with no "review" in the last segment, or with it only in the plugin prefix or a middle segment
        for skill in support.UNGATED_SKILLS:
            with self.subTest(skill=skill):
                event = support.pre_skill(skill)

                # When
                result = self.run_script_on("read_gate.py", event)

                # Then
                self.assert_silent(result)

    def test_given_a_harmless_command_on_stdin_when_shell_guard_runs_then_it_prints_nothing(self):
        # Given
        event = support.pre_bash("ls -l")

        # When
        result = self.run_script_on("shell_guard.py", event)

        # Then
        self.assert_silent(result)

    def test_given_a_read_on_stdin_when_record_runs_then_it_prints_nothing_and_logs_it_under_the_temp_directory(self):
        # Given
        event = support.post_read(NOTES_FILE)

        # When
        result = self.run_script_on("record.py", event)

        # Then
        self.assert_silent(result)
        self.assertEqual([{"kind": "read", "path": NOTES_FILE}], self.logged_entries("main"))

    def test_given_a_grep_event_on_stdin_when_record_runs_then_it_prints_nothing_and_creates_no_ledger(self):
        # Given
        event = support.post_other_tool("Grep")

        # When
        result = self.run_script_on("record.py", event)

        # Then
        self.assert_silent(result)
        self.assertFalse(os.path.exists(os.path.join(self.workdir, "llm-independent-implementation")))

class SafePathTest(support.ScriptTestCase):
    """The scripts must start when the interpreter leaves their directory off `sys.path`.

    `PYTHONSAFEPATH=1` does that from Python 3.11 on; earlier interpreters ignore it, so these tests also pass there.
    """

    def safe_path_env(self):
        env = self.script_env()
        # An inherited PYTHONPATH that names the hooks directory would hide a script that cannot find its modules.
        env.pop("PYTHONPATH", None)
        env["PYTHONSAFEPATH"] = "1"
        return env

    def run_without_script_directory(self, script_name, stdin_text):
        return self.run_script(script_name, stdin_text, env=self.safe_path_env())

    def run_event_without_script_directory(self, script_name, event):
        return self.run_without_script_directory(script_name, json.dumps(event))

    def test_given_no_script_directory_on_the_path_when_record_gets_a_read_then_it_prints_nothing_and_logs_it(self):
        # Given
        event = support.post_read(NOTES_FILE)

        # When
        result = self.run_event_without_script_directory("record.py", event)

        # Then
        self.assert_silent(result)
        self.assertEqual([{"kind": "read", "path": NOTES_FILE}], self.logged_entries("main"))

    def test_given_no_script_directory_on_the_path_when_read_gate_gets_a_code_edit_then_it_prints_a_deny(self):
        # Given
        event = support.pre_edit(JAVA_FILE)

        # When
        result = self.run_event_without_script_directory("read_gate.py", event)

        # Then
        self.assert_denied_by(result, support.DOCS_DIR_NAME + "/CODE_STYLE.md")

    def assert_fails_open_without_script_directory(self, script_name):
        for stdin_text in UNUSABLE_STDIN:
            with self.subTest(script=script_name, stdin_text=stdin_text):
                # When
                result = self.run_without_script_directory(script_name, stdin_text)

                # Then
                self.assert_failed_open(result)

    def test_given_no_script_directory_on_the_path_when_record_gets_unusable_stdin_then_it_fails_open(self):
        self.assert_fails_open_without_script_directory("record.py")

    def test_given_no_script_directory_on_the_path_when_read_gate_gets_unusable_stdin_then_it_fails_open(self):
        self.assert_fails_open_without_script_directory("read_gate.py")

    def test_given_no_script_directory_on_the_path_when_shell_guard_gets_unusable_stdin_then_it_fails_open(self):
        self.assert_fails_open_without_script_directory("shell_guard.py")

    def test_given_no_script_directory_on_the_path_when_review_command_gets_a_review_then_it_prints_the_context(self):
        # Given
        event = support.expansion_event("code-review")

        # When
        result = self.run_event_without_script_directory("review_command.py", event)

        # Then
        hook_output = self.output_of(result)["hookSpecificOutput"]
        self.assertEqual("UserPromptExpansion", hook_output["hookEventName"])
        self.assertIn("CLEAN_CODE.md", hook_output["additionalContext"])

    def test_given_no_script_directory_on_the_path_when_review_command_gets_unusable_stdin_then_it_fails_open(self):
        self.assert_fails_open_without_script_directory("review_command.py")


if __name__ == "__main__":
    unittest.main()
