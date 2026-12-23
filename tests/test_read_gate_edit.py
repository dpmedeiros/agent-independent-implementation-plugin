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
IMPLEMENTATION_PROCEDURE = "references/implementation.md"

# The sentence a main-thread code edit's `ask` carries. This is the only place the tests spell it out; every other test
# reads it from the `ask` through `ask_reason_after` or `delegate_sentence`.
DELEGATE_SENTENCE = (
    "Code edits belong to an implementation agent. Delegate this edit instead of making it from the main thread."
)
CODE_SKILL_HINT = "The independent-implementation skill covers code changes."
# The skill section that holds the one exception: the user explicitly asked the main thread to make the edit itself.
# The main thread's deny names it in any letter case, so the tests spell out only the name.
COORDINATOR_BOUNDARY_NAME = r"(?i)coordinator boundary"

CODE_EXTENSIONS = (
    ".java", ".kt", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".py", ".sh", ".go",
    ".rs", ".rb", ".c", ".cc", ".cpp", ".h", ".hpp", ".cs", ".swift", ".scala", ".php", ".plist",
)
UPPERCASE_CODE_FILES = ("Main.JAVA", "script.Py", "app.TS", "Info.PLIST")
NON_CODE_EXTENSIONS = (".md", ".json", ".yml", ".toml", ".txt")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
PLIST_FILES = (
    "/work/project/launchd/com.example.job.plist",
    "/work/project/Info.PLIST",
    "/work/project/launchd/Job.Plist",
)
# Names that contain "plist" without ending in the `.plist` extension, so a substring or suffix match would take them.
NEAR_PLIST_NON_CODE_FILES = (
    "/work/project/launchd/com.example.job.plist.bak",
    "/work/project/launchd/com.example.job.plistx",
    "/work/project/launchd/plist",
    "/work/project/launchd/job.plist/notes.txt",
)
LANGUAGE_GUIDES = (
    (".js", "javascript"), (".jsx", "javascript"), (".mjs", "javascript"), (".cjs", "javascript"),
    (".ts", "javascript"), (".tsx", "javascript"), (".py", "python"), (".java", "java"), (".kt", "kotlin"),
    (".sh", "shell"), (".go", "go"), (".rs", "rust"),
)
LANGUAGE_GUIDE_STEMS = ("javascript", "python", "java", "kotlin", "shell", "go", "rust")
EXTENSIONS_WITHOUT_LANGUAGE_GUIDE = (
    ".rb", ".c", ".cc", ".cpp", ".h", ".hpp", ".cs", ".swift", ".scala", ".php", ".plist",
)

READ_PREFIXES = ("/home/user/.claude", "/home/user/.claude/plugins/cache/independent-implementation/1.0.0", "")


def reads_at(paths, actor=support.MAIN):
    return [support.post_read(path, actor) for path in paths]


class EditGateTest(support.GateTestCase):
    def add_language_guides(self):
        for _, stem in LANGUAGE_GUIDES:
            self.add_docs_file("code-style/" + stem + ".md")

    def subagent_code_deny(self, path):
        """The reason a subagent's unread code edit has always been denied with, spelled out to pin it exactly."""
        return "\n".join([
            "Read these files in full before editing " + path + ", then retry.",
            "- " + self.docs_path("CODE_STYLE.md"),
            CODE_SKILL_HINT + " If the skill is unavailable, " + self.docs_path(IMPLEMENTATION_PROCEDURE)
            + " links to its procedure.",
        ])

    def test_given_a_main_thread_code_edit_when_no_guide_was_read_then_it_is_denied_leading_with_the_sentence(self):
        # Given the sentence the same edit's ask carries once code style was read
        event = support.pre_edit(JAVA_FILE)
        sentence = self.ask_reason_after(event, *CODE_GUIDES)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_leading_with(decision, sentence, JAVA_FILE, *self.docs_paths(*CODE_GUIDES))
        self.assertIn(CODE_SKILL_HINT, decision.reason)
        self.assert_reason_omits(decision, self.docs_path("CLEAN_ARCHITECTURE.md"))

    def test_given_a_main_thread_code_edit_when_no_guide_was_read_then_the_read_request_needs_an_explicit_ask(self):
        # Given
        event = support.pre_edit(JAVA_FILE)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_read_request_needs_an_explicit_ask(decision)

    def test_given_each_edit_tool_when_main_thread_edits_code_unread_then_the_request_needs_an_explicit_ask(self):
        for tool_name in EDIT_TOOLS:
            with self.subTest(tool_name=tool_name):
                # Given
                event = support.pre_edit(PYTHON_FILE, tool_name=tool_name)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_read_request_needs_an_explicit_ask(decision)

    def test_given_a_main_thread_code_edit_when_code_style_was_read_then_it_asks_to_delegate(self):
        # Given
        reads = self.docs_reads(*CODE_GUIDES)
        event = support.pre_edit(JAVA_FILE)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_decision(decision, "ask")

    def test_given_a_main_thread_code_edit_when_code_style_was_read_then_the_ask_carries_the_delegate_sentence(self):
        # Given
        event = support.pre_edit(JAVA_FILE)

        # When
        reason = self.ask_reason_after(event, *CODE_GUIDES)

        # Then
        self.assertEqual(DELEGATE_SENTENCE, reason)

    def test_given_an_empty_agent_id_when_code_style_was_read_then_the_edit_is_treated_as_main_thread(self):
        # Given
        reads = self.docs_reads(*CODE_GUIDES, actor=support.EMPTY_AGENT_ID)
        event = support.pre_edit(JAVA_FILE, actor=support.EMPTY_AGENT_ID)

        # When
        decision = self.decide_read(event, after=reads)

        # Then
        self.assert_decision(decision, "ask")

    def test_given_an_empty_agent_id_when_no_guide_was_read_then_the_deny_leads_with_the_delegate_sentence(self):
        # Given the sentence the same empty-agent-id edit's ask carries once code style was read
        event = support.pre_edit(JAVA_FILE, actor=support.EMPTY_AGENT_ID)
        sentence = self.ask_reason_after(event, *CODE_GUIDES)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_leading_with(decision, sentence, JAVA_FILE, *self.docs_paths(*CODE_GUIDES))
        self.assertIn(CODE_SKILL_HINT, decision.reason)

    def test_given_a_subagent_code_edit_when_no_guide_was_read_then_it_is_denied_naming_code_style(self):
        # Given
        event = support.pre_edit(JAVA_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_naming(decision, *self.docs_paths(*CODE_GUIDES))

    def test_given_a_subagent_code_edit_when_no_guide_was_read_then_the_deny_omits_the_delegate_sentence(self):
        # Given
        event = support.pre_edit(JAVA_FILE, actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_without(decision, self.delegate_sentence(), *self.docs_paths(*CODE_GUIDES))
        self.assertEqual(self.subagent_code_deny(JAVA_FILE), decision.reason)

    def test_given_a_forked_agent_code_edit_when_no_guide_was_read_then_the_deny_omits_the_delegate_sentence(self):
        # Given
        event = support.pre_edit(JAVA_FILE, actor=support.FORK)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_without(decision, self.delegate_sentence(), *self.docs_paths(*CODE_GUIDES))
        self.assertEqual(self.subagent_code_deny(JAVA_FILE), decision.reason)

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

    def test_given_each_edit_tool_when_the_main_thread_edits_code_unread_then_each_deny_leads_with_the_sentence(self):
        # Given each edit tool, with the sentence that tool's own ask carries once code style was read
        for tool_name in EDIT_TOOLS:
            with self.subTest(tool_name=tool_name):
                event = support.pre_edit(PYTHON_FILE, tool_name=tool_name)
                sentence = self.ask_reason_after(event, *CODE_GUIDES)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_leading_with(decision, sentence, PYTHON_FILE, *self.docs_paths(*CODE_GUIDES))
                self.assertIn(CODE_SKILL_HINT, decision.reason)

    def test_given_a_main_thread_code_edit_when_no_guide_was_read_then_the_deny_names_the_coordinator_boundary(self):
        # Given each way the main thread is identified, and each edit tool, with the sentence that edit's ask carries
        for actor in (support.MAIN, support.EMPTY_AGENT_ID):
            for tool_name in EDIT_TOOLS:
                with self.subTest(agent_type=actor.agent_type, tool_name=tool_name):
                    event = support.pre_edit(PYTHON_FILE, tool_name=tool_name, actor=actor)
                    sentence = self.ask_reason_after(event, *CODE_GUIDES)

                    # When
                    decision = self.decide_read(event)

                    # Then the deny still leads with the sentence, still asks for the reads only on an explicit ask,
                    # and names the skill section that holds that exception after the sentence
                    self.assert_denied_leading_with(decision, sentence, PYTHON_FILE, *self.docs_paths(*CODE_GUIDES))
                    self.assert_read_request_needs_an_explicit_ask(decision)
                    self.assertRegex(decision.reason[len(sentence):], COORDINATOR_BOUNDARY_NAME)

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

    def test_given_a_main_thread_notebook_edit_when_no_guide_was_read_then_the_deny_leads_with_the_sentence(self):
        # Given every language guide exists and none was read, and the sentence the notebook edit's ask carries
        self.add_language_guides()
        event = support.pre_edit(NOTEBOOK_PATH, tool_name="NotebookEdit")
        sentence = self.ask_reason_after(event, *CODE_GUIDES)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_leading_with(decision, sentence, NOTEBOOK_PATH, *self.docs_paths(*CODE_GUIDES))
        self.assertIn(CODE_SKILL_HINT, decision.reason)
        self.assert_reason_omits(decision, *self.docs_paths(*self.language_guide_files()))

    def test_given_a_notebook_edit_by_a_subagent_when_no_guide_was_read_then_it_is_denied_naming_code_style(self):
        # Given every language guide exists and none was read
        self.add_language_guides()
        event = support.pre_edit(NOTEBOOK_PATH, tool_name="NotebookEdit", actor=support.SUBAGENT)

        # When
        decision = self.decide_read(event)

        # Then
        self.assert_denied_without(decision, self.delegate_sentence(), *self.docs_paths(*CODE_GUIDES))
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


class PlistGateTest(support.GateTestCase):
    """A `.plist` file is code for the gate, whatever its letter case, and needs only the general code guide."""

    def add_language_guides(self):
        for stem in LANGUAGE_GUIDE_STEMS:
            self.add_docs_file("code-style/" + stem + ".md")

    def test_given_a_main_thread_plist_edit_when_no_guide_was_read_then_the_deny_leads_with_the_sentence(self):
        # Given every language guide exists, so a deny that names one shows the plist was given a language guide
        self.add_language_guides()
        sentence = self.delegate_sentence()
        for path in PLIST_FILES:
            with self.subTest(path=path):
                event = support.pre_edit(path)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_leading_with(decision, sentence, path, *self.docs_paths(*CODE_GUIDES))
                self.assertIn(CODE_SKILL_HINT, decision.reason)
                self.assert_reason_omits(decision, self.docs_path("code-style"))

    def test_given_a_main_thread_plist_edit_when_code_style_was_read_then_it_asks_with_the_delegate_sentence(self):
        # Given every language guide exists but only the code style guide was read
        self.add_language_guides()
        for path in PLIST_FILES:
            with self.subTest(path=path):
                event = support.pre_edit(path)

                # When
                reason = self.ask_reason_after(event, *CODE_GUIDES)

                # Then
                self.assertEqual(self.delegate_sentence(), reason)

    def test_given_each_edit_tool_when_main_thread_edits_a_plist_unread_then_each_deny_leads_with_the_sentence(self):
        # Given each edit tool
        sentence = self.delegate_sentence()
        for tool_name in EDIT_TOOLS:
            with self.subTest(tool_name=tool_name):
                event = support.pre_edit(PLIST_FILES[0], tool_name=tool_name)

                # When
                decision = self.decide_read(event)

                # Then
                self.assert_denied_leading_with(decision, sentence, PLIST_FILES[0], *self.docs_paths(*CODE_GUIDES))
                self.assertIn(CODE_SKILL_HINT, decision.reason)

    def test_given_a_subagent_plist_edit_when_no_guide_was_read_then_the_deny_omits_the_delegate_sentence(self):
        # Given every language guide exists, and a subagent and a forked agent that read nothing
        self.add_language_guides()
        for path in PLIST_FILES:
            for actor in (support.SUBAGENT, support.FORK):
                with self.subTest(path=path, agent_type=actor.agent_type):
                    event = support.pre_edit(path, actor=actor)

                    # When
                    decision = self.decide_read(event)

                    # Then
                    self.assert_denied_without(decision, self.delegate_sentence(), *self.docs_paths(*CODE_GUIDES))
                    self.assertIn("Read these files in full before editing " + path, decision.reason)
                    self.assert_reason_omits(decision, self.docs_path("code-style"))

    def test_given_a_subagent_plist_edit_when_code_style_was_read_then_it_is_allowed(self):
        # Given every language guide exists but only the code style guide was read
        self.add_language_guides()
        for path in PLIST_FILES:
            for actor in (support.SUBAGENT, support.FORK):
                with self.subTest(path=path, agent_type=actor.agent_type):
                    reads = self.docs_reads(*CODE_GUIDES, actor=actor)
                    event = support.pre_edit(path, actor=actor)

                    # When
                    decision = self.decide_read(event, after=reads)

                    # Then
                    self.assertIsNone(decision)

    def test_given_names_that_only_resemble_plist_when_each_actor_edits_unread_then_there_is_no_opinion(self):
        # Given names that contain "plist" without having it as the extension
        for path in NEAR_PLIST_NON_CODE_FILES:
            for actor in (support.MAIN, support.SUBAGENT):
                with self.subTest(path=path, agent_type=actor.agent_type):
                    event = support.pre_edit(path, actor=actor)

                    # When
                    decision = self.decide_read(event)

                    # Then
                    self.assertIsNone(decision)


class LeadingDenyCheckTest(support.GateTestCase):
    """`assert_denied_leading_with` rejects the old unconditional read request that follows the delegate sentence.

    `assert_read_request_needs_an_explicit_ask` rejects a request whose condition lacks the word "explicitly".
    The reasons below are built here, not taken from the hook, so the checks are proven on text the hook may not
    produce.
    """

    def deny_of(self, reason):
        return support.load_module("hook_io").Decision("deny", reason)

    def reasons_after_the_sentence(self, request_lines):
        """Each reason is the delegate sentence, then the given lines, then the guide listing and its skill hint."""
        sentence = self.delegate_sentence()
        listing = ["- " + self.docs_path("CODE_STYLE.md"), CODE_SKILL_HINT]
        return {
            name: sentence + separator + "\n".join([*lines, *listing])
            for name, (separator, lines) in request_lines.items()
        }

    def assert_check_passes(self, reason):
        decision = self.deny_of(reason)

        self.assert_denied_leading_with(decision, self.delegate_sentence(), JAVA_FILE, self.docs_path("CODE_STYLE.md"))

    def assert_check_rejects_the_unconditional_request(self, reason):
        decision = self.deny_of(reason)

        with self.assertRaisesRegex(AssertionError, "asks for the reads unconditionally"):
            self.assert_denied_leading_with(
                decision, self.delegate_sentence(), JAVA_FILE, self.docs_path("CODE_STYLE.md")
            )

    def test_given_the_old_read_and_retry_line_after_the_sentence_when_checked_then_the_check_rejects_it(self):
        # Given the old deny: the sentence, then the unconditional read-and-retry line that caused the defect
        old_form = "Read these files in full before editing " + JAVA_FILE + ", then retry."
        reasons = self.reasons_after_the_sentence({
            "on the next line": ("\n", [old_form]),
            "on the same line": (" ", [old_form]),
            "indented": ("\n", ["    " + old_form]),
            "in lower case": ("\n", ["read these files in full before editing " + JAVA_FILE + ", then retry."]),
        })

        for name, reason in reasons.items():
            with self.subTest(old_form=name):
                # When and then
                self.assert_check_rejects_the_unconditional_request(reason)

    def test_given_a_conditional_read_request_after_the_sentence_when_checked_then_the_check_accepts_it(self):
        # Given a request that puts the condition first, and a request worded another way
        conditional = (
            "Only if the user explicitly asked you to edit this file yourself: read these files in full before editing "
            + JAVA_FILE + ", then retry."
        )
        reasons = self.reasons_after_the_sentence({
            "conditional first": ("\n", [conditional]),
            "reworded": ("\n", ["If the user insists on a main-thread edit, read " + JAVA_FILE + "'s guides first."]),
        })

        for name, reason in reasons.items():
            with self.subTest(request=name):
                # When and then
                self.assert_check_passes(reason)

    def assert_explicit_ask_check_passes(self, reason):
        self.assert_read_request_needs_an_explicit_ask(self.deny_of(reason))

    def assert_explicit_ask_check_rejects(self, reason, message_part):
        decision = self.deny_of(reason)

        with self.assertRaisesRegex(AssertionError, message_part):
            self.assert_read_request_needs_an_explicit_ask(decision)

    def test_given_a_read_request_that_needs_an_explicit_ask_when_checked_then_the_check_accepts_it(self):
        # Given the condition of the skill, and the same condition worded another way
        requests = {
            "explicitly asked": "Only if the user explicitly asked you to edit this file yourself: read these files in "
                                "full before editing " + JAVA_FILE + ", then retry.",
            "reworded": "If the user explicitly wants this edit made from the main thread, read these files in full "
                        "before editing " + JAVA_FILE + ", then retry.",
        }
        reasons = self.reasons_after_the_sentence({name: ("\n", [request]) for name, request in requests.items()})

        for name, reason in reasons.items():
            with self.subTest(request=name):
                # When and then
                self.assert_explicit_ask_check_passes(reason)

    def test_given_a_read_request_that_lacks_the_word_explicitly_when_checked_then_the_check_rejects_it(self):
        # Given the old condition, and a request that says "explicitly" only after the request to read
        requests = {
            "old condition": "Only if the user asked you to edit this file yourself: read these files in full before "
                             "editing " + JAVA_FILE + ", then retry.",
            "after the request": "Only if the user asked you to edit this file yourself: read these files in full "
                                 "before explicitly editing " + JAVA_FILE + ", then retry.",
        }
        reasons = self.reasons_after_the_sentence({name: ("\n", [request]) for name, request in requests.items()})

        for name, reason in reasons.items():
            with self.subTest(request=name):
                # When and then
                self.assert_explicit_ask_check_rejects(reason, "does not need an explicit ask")

    def test_given_a_deny_without_a_read_request_when_checked_then_the_explicit_ask_check_rejects_it(self):
        # Given the delegate sentence and the guide listing, with no request to read between them
        reason = self.reasons_after_the_sentence({"no request": ("\n", [])})["no request"]

        # When and then
        self.assert_explicit_ask_check_rejects(reason, "exactly one request to read the guides")


def defining_module(module, name):
    """The name of the module that defines the attribute, or None when the attribute is missing."""
    return getattr(getattr(module, name, None), "__module__", None)


if __name__ == "__main__":
    unittest.main()
