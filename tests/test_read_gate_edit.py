"""Tests for `read_gate` on file edits: the code guides, language guides and notebooks.

`decide_read_gate` pins the guide and language-guide lookups.
"""
import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

JAVA_FILE = "/work/project/src/Service.java"
PYTHON_FILE = "/work/project/tools/build.py"
MARKDOWN_FILE = "/work/project/docs/notes.md"
NOTEBOOK_PATH = "analysis.ipynb"

CODE_GUIDES = ("CODE_STYLE.md",)
CODE_EXTENSIONS = (
    ".java", ".kt", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".py", ".sh", ".go",
    ".rs", ".rb", ".c", ".cc", ".cpp", ".h", ".hpp", ".cs", ".swift", ".scala", ".php",
)
UPPERCASE_CODE_FILES = ("Main.JAVA", "script.Py", "app.TS")
NON_CODE_EXTENSIONS = (".md", ".json", ".yml", ".toml", ".txt")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
LANGUAGE_GUIDES = (
    (".js", "javascript"), (".jsx", "javascript"), (".mjs", "javascript"), (".cjs", "javascript"),
    (".ts", "javascript"), (".tsx", "javascript"), (".py", "python"), (".java", "java"), (".kt", "kotlin"),
    (".sh", "shell"), (".go", "go"), (".rs", "rust"),
)
LANGUAGE_GUIDE_STEMS = ("javascript", "python", "java", "kotlin", "shell", "go", "rust")
EXTENSIONS_WITHOUT_LANGUAGE_GUIDE = (".rb", ".c", ".cc", ".cpp", ".h", ".hpp", ".cs", ".swift", ".scala", ".php")

READ_PREFIXES = ("/home/user/.claude", "/home/user/.claude/plugins/cache/independent-implementation/1.0.0", "")


def reads_at(paths, actor=support.MAIN):
    return [support.post_read(path, actor) for path in paths]


class EditGateTest(support.GateTestCase):
    def add_language_guides(self):
        for _, stem in LANGUAGE_GUIDES:
            self.add_docs_file("code-style/" + stem + ".md")

    def test_given_a_main_thread_code_edit_when_no_guide_was_read_then_it_is_denied_not_asked(self):
        # Given
        event = support.pre_edit(JAVA_FILE)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_naming(decision, *self.docs_paths(*CODE_GUIDES))
        self.assert_reason_omits(decision, self.docs_path("CLEAN_ARCHITECTURE.md"))

    def test_given_a_main_thread_code_edit_when_code_style_was_read_then_it_asks_to_delegate(self):
        # Given
        reads = self.docs_reads(*CODE_GUIDES)
        event = support.pre_edit(JAVA_FILE)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_decision(decision, "ask")

    def test_given_an_empty_agent_id_when_code_style_was_read_then_the_edit_is_treated_as_main_thread(self):
        # Given
        reads = self.docs_reads(*CODE_GUIDES, actor=support.EMPTY_AGENT_ID)
        event = support.pre_edit(JAVA_FILE, actor=support.EMPTY_AGENT_ID)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_decision(decision, "ask")

    def test_given_a_subagent_code_edit_when_no_guide_was_read_then_it_is_denied_naming_code_style(self):
        # Given
        event = support.pre_edit(JAVA_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_naming(decision, *self.docs_paths(*CODE_GUIDES))

    def test_given_a_subagent_code_edit_when_code_style_was_read_then_it_is_allowed(self):
        # Given
        reads = self.docs_reads(*CODE_GUIDES, actor=support.SUBAGENT)
        event = support.pre_edit(JAVA_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assertIsNone(decision)

    def test_given_a_forked_agent_code_edit_when_code_style_was_read_then_it_is_allowed_without_asking(self):
        # Given
        reads = self.docs_reads(*CODE_GUIDES, actor=support.FORK)
        event = support.pre_edit(JAVA_FILE, actor=support.FORK)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assertIsNone(decision)

    def test_given_each_edit_tool_when_the_main_thread_edits_code_unread_then_each_is_denied(self):
        # Given each edit tool
        for tool_name in EDIT_TOOLS:
            with self.subTest(tool_name=tool_name):
                event = support.pre_edit(PYTHON_FILE, tool_name=tool_name)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, *self.docs_paths(*CODE_GUIDES))

    def test_given_each_allowlisted_code_extension_when_a_subagent_edits_unread_then_it_is_denied(self):
        # Given each allowlisted extension
        for extension in CODE_EXTENSIONS:
            with self.subTest(extension=extension):
                event = support.pre_edit("/work/project/src/file" + extension, actor=support.SUBAGENT)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, *self.docs_paths(*CODE_GUIDES))

    def test_given_uppercase_code_extensions_when_a_subagent_edits_unread_then_they_are_still_denied(self):
        # Given each uppercase or mixed-case file name
        for file_name in UPPERCASE_CODE_FILES:
            with self.subTest(file_name=file_name):
                event = support.pre_edit("/work/project/src/" + file_name, actor=support.SUBAGENT)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, *self.docs_paths(*CODE_GUIDES))

    def test_given_docs_and_config_files_when_the_main_thread_edits_them_unread_then_there_is_no_opinion(self):
        # Given each non-code extension
        for extension in NON_CODE_EXTENSIONS:
            with self.subTest(extension=extension):
                event = support.pre_edit("/work/project/docs/notes" + extension)

                # When
                decision = self.decide_read(event)

                # Then
                self.assertIsNone(decision)

    def test_given_a_wrong_guide_was_read_when_a_subagent_edits_code_then_the_edit_guides_are_still_required(self):
        # Given
        reads = self.docs_reads("CLEAN_CODE.md", "README.md", actor=support.SUBAGENT)
        event = support.pre_edit(JAVA_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_denied_naming(decision, *self.docs_paths(*CODE_GUIDES))

    def test_given_guides_read_through_other_install_paths_when_a_subagent_edits_then_the_reads_count(self):
        # Given each place the guides can be read from
        for prefix in READ_PREFIXES:
            with self.subTest(prefix=prefix):
                guide_paths = [os.path.join(prefix, support.DOCS_DIR_NAME, name) for name in CODE_GUIDES]
                reads = reads_at(guide_paths, support.SUBAGENT)
                event = support.pre_edit(JAVA_FILE, actor=support.SUBAGENT)

                # When
                decision = self.decide_read(event, after=reads)

                # Then
                self.assertIsNone(decision)

    def test_given_guide_names_under_a_different_directory_when_a_subagent_edits_then_the_reads_do_not_count(self):
        # Given
        look_alike_paths = ["/home/user/not-" + support.DOCS_DIR_NAME + "/" + name for name in CODE_GUIDES]
        reads = reads_at(look_alike_paths, support.SUBAGENT)
        event = support.pre_edit(JAVA_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_denied_naming(decision, *self.docs_paths(*CODE_GUIDES))

    def test_given_a_python_guide_exists_when_a_subagent_edits_python_without_reading_it_then_deny_names_it(self):
        # Given
        self.add_docs_file("code-style/python.md")
        reads = self.docs_reads(*CODE_GUIDES, actor=support.SUBAGENT)
        event = support.pre_edit(PYTHON_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_denied_naming(decision, self.docs_path("code-style/python.md"))
        self.assert_reason_omits(decision, *self.docs_paths(*CODE_GUIDES))

    def test_given_a_python_guide_exists_when_a_subagent_reads_code_style_and_the_python_guide_then_the_python_edit_is_allowed(self):
        # Given
        self.add_docs_file("code-style/python.md")
        reads = self.docs_reads(*CODE_GUIDES, "code-style/python.md", actor=support.SUBAGENT)
        event = support.pre_edit(PYTHON_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assertIsNone(decision)

    def test_given_no_python_guide_exists_when_a_subagent_edits_python_unread_then_deny_omits_the_python_guide(self):
        # Given
        event = support.pre_edit(PYTHON_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_naming(decision, *self.docs_paths(*CODE_GUIDES))
        self.assert_reason_omits(decision, self.docs_path("code-style/python.md"))

    def test_given_no_python_guide_exists_when_a_subagent_reads_code_style_then_the_python_edit_is_allowed(self):
        # Given
        reads = self.docs_reads(*CODE_GUIDES, actor=support.SUBAGENT)
        event = support.pre_edit(PYTHON_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assertIsNone(decision)

    def test_given_every_language_guide_exists_when_a_subagent_edits_each_language_then_deny_names_its_guide(self):
        # Given every language guide on disk
        self.add_language_guides()
        for extension, stem in LANGUAGE_GUIDES:
            with self.subTest(extension=extension):
                event = support.pre_edit("/work/project/src/file" + extension, actor=support.SUBAGENT)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, self.docs_path("code-style/" + stem + ".md"))

    def test_given_every_language_guide_exists_when_a_subagent_edits_an_unmapped_language_then_none_is_named(self):
        # Given every language guide on disk
        self.add_language_guides()
        for extension in EXTENSIONS_WITHOUT_LANGUAGE_GUIDE:
            with self.subTest(extension=extension):
                event = support.pre_edit("/work/project/src/file" + extension, actor=support.SUBAGENT)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_naming(decision, *self.docs_paths(*CODE_GUIDES))
                self.assert_reason_omits(decision, self.docs_path("code-style"))

    def test_given_a_non_code_edit_by_the_main_thread_when_nothing_was_read_then_there_is_no_opinion(self):
        # Given
        event = support.pre_edit(MARKDOWN_FILE)

        # When
        decision = self.decide_read(event)

        # Then
        self.assertIsNone(decision)


class NotebookEditTest(support.GateTestCase):
    def language_guide_files(self):
        return ["code-style/" + stem + ".md" for stem in LANGUAGE_GUIDE_STEMS]

    def add_language_guides(self):
        for relative in self.language_guide_files():
            self.add_docs_file(relative)

    def test_given_a_notebook_edit_on_the_main_thread_when_code_style_was_read_then_it_asks_to_delegate(self):
        # Given every language guide exists but only the code style guide was read
        self.add_language_guides()
        reads = self.docs_reads(*CODE_GUIDES)
        event = support.pre_edit(NOTEBOOK_PATH, tool_name="NotebookEdit")

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_decision(decision, "ask")

    def test_given_a_notebook_edit_by_a_subagent_when_no_guide_was_read_then_it_is_denied_naming_code_style(self):
        # Given every language guide exists and none was read
        self.add_language_guides()
        event = support.pre_edit(NOTEBOOK_PATH, tool_name="NotebookEdit", actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_naming(decision, *self.docs_paths(*CODE_GUIDES))
        self.assert_reason_omits(decision, *self.docs_paths(*self.language_guide_files()))

    def test_given_a_notebook_edit_by_a_subagent_when_code_style_was_read_then_it_is_allowed(self):
        # Given every language guide exists but only the code style guide was read
        self.add_language_guides()
        reads = self.docs_reads(*CODE_GUIDES, actor=support.SUBAGENT)
        event = support.pre_edit(NOTEBOOK_PATH, tool_name="NotebookEdit", actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assertIsNone(decision)


def defining_module(module, name):
    """The name of the module that defines the attribute, or None when the attribute is missing."""
    return getattr(getattr(module, name, None), "__module__", None)


if __name__ == "__main__":
    unittest.main()
