"""Tests for `shell_commands.bash_segments`: how a command line becomes segments of words."""
import itertools
import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

SEPARATORS = (";", "|", "&", "&&", "||", "\n")

HEREDOC_COMMANDS = (
    "cat <<EOF\nbodyword one\nEOF\nls -l",
    "cat <<-EOF\n\tbodyword one\n\tEOF\nls -l",
    "cat <<'EOF'\nbodyword one; bodyword two && bodyword three\nEOF\nls -l",
    'cat <<"EOF"\nbodyword one | bodyword two\nEOF\nls -l',
    "cat <<END_OF_TEXT\nbodyword one\nEND_OF_TEXT\nls -l",
)

PREFIXED_COMMANDS = (
    ("sudo javap Foo", [["javap", "Foo"]]),
    ("env javap Foo", [["javap", "Foo"]]),
    ("FOO=bar javap Foo", [["javap", "Foo"]]),
    ("FOO=bar BAZ=1 javap Foo", [["javap", "Foo"]]),
    ("command javap Foo", [["javap", "Foo"]]),
    ("/usr/bin/javap Foo", [["javap", "Foo"]]),
    ("sudo env FOO=1 command /usr/bin/javap -c Foo", [["javap", "-c", "Foo"]]),
)

CONTINUED_JAVAP_COMMAND = "cd x && \\\n javap Foo"
COMMENT_HIDING_JAVAP = "ls # note; javap"


def words_of(segments):
    return list(itertools.chain.from_iterable(segments))


def command_words_of(segments):
    return [segment[0] for segment in segments]


class ShellCommandsTestCase(unittest.TestCase):
    def segments_of(self, command):
        segments = support.load_module("shell_commands").bash_segments(command)
        return [segment for segment in segments if segment]


class SegmentationTest(ShellCommandsTestCase):
    def test_given_two_commands_joined_by_each_separator_when_segmented_then_each_command_is_its_own_segment(self):
        for separator in SEPARATORS:
            with self.subTest(separator=separator):
                # Given
                command = "first one" + separator + "second two"

                # When
                segments = self.segments_of(command)

                # Then
                self.assertEqual([["first", "one"], ["second", "two"]], segments)

    def test_given_separators_inside_quotes_when_segmented_then_the_quoted_words_stay_whole(self):
        # Given
        command = "echo \"a;b\" 'c|d && e' \"it's; fine\" 'say \"hi\" & bye'"

        # When
        segments = self.segments_of(command)

        # Then
        self.assertEqual([["echo", "a;b", "c|d && e", "it's; fine", 'say "hi" & bye']], segments)

    def test_given_quoted_words_with_spaces_when_segmented_then_each_is_one_word_without_quotes(self):
        # Given
        command = "echo \"hello world\" 'x y'"

        # When
        segments = self.segments_of(command)

        # Then
        self.assertEqual([["echo", "hello world", "x y"]], segments)

    def test_given_an_empty_command_when_segmented_then_there_are_no_words(self):
        # Given
        command = ""

        # When
        segments = self.segments_of(command)

        # Then
        self.assertEqual([], segments)

    def test_given_trailing_separators_when_segmented_then_no_extra_words_appear(self):
        # Given
        command = "ls -l;\n"

        # When
        segments = self.segments_of(command)

        # Then
        self.assertEqual([["ls", "-l"]], segments)


class HeredocTest(ShellCommandsTestCase):
    def test_given_heredoc_forms_when_segmented_then_body_words_are_dropped_and_later_commands_survive(self):
        # Given each heredoc form
        for command in HEREDOC_COMMANDS:
            with self.subTest(command=command):
                # When
                segments = self.segments_of(command)

                # Then
                self.assertIn("cat", [segment[0] for segment in segments])
                self.assertNotIn("bodyword", words_of(segments))
                self.assertIn(["ls", "-l"], segments)


class PrefixTest(ShellCommandsTestCase):
    def test_given_leading_prefixes_and_a_full_path_when_segmented_then_the_command_word_is_a_bare_name(self):
        # Given each prefixed command
        for command, expected in PREFIXED_COMMANDS:
            with self.subTest(command=command):
                # When
                segments = self.segments_of(command)

                # Then
                self.assertEqual(expected, segments)

    def test_given_prefix_words_after_the_command_word_when_segmented_then_they_are_kept_as_arguments(self):
        # Given
        command = "echo sudo FOO=bar /usr/bin/javap"

        # When
        segments = self.segments_of(command)

        # Then
        self.assertEqual([["echo", "sudo", "FOO=bar", "/usr/bin/javap"]], segments)


class LineContinuationTest(ShellCommandsTestCase):
    def test_given_a_line_continuation_before_javap_when_segmented_then_javap_is_the_command_word_of_a_segment(self):
        # Given
        command = CONTINUED_JAVAP_COMMAND

        # When
        segments = self.segments_of(command)

        # Then
        self.assertEqual(["cd", "javap"], command_words_of(segments))

    def test_given_a_line_continuation_inside_a_git_command_when_segmented_then_the_words_join_into_one_segment(self):
        # Given
        command = "git \\\n commit -m x"

        # When
        segments = self.segments_of(command)

        # Then
        self.assertEqual([["git", "commit", "-m", "x"]], segments)


class CommentTest(ShellCommandsTestCase):
    def test_given_javap_after_a_hash_that_starts_a_word_when_segmented_then_it_is_comment_text_not_a_command(self):
        # Given
        command = COMMENT_HIDING_JAVAP

        # When
        segments = self.segments_of(command)

        # Then
        self.assertEqual([["ls"]], segments)

    def test_given_a_hash_inside_a_word_when_segmented_then_the_word_is_kept_whole(self):
        # Given
        command = "echo foo#bar"

        # When
        segments = self.segments_of(command)

        # Then
        self.assertEqual([["echo", "foo#bar"]], segments)


class RedirectionTest(ShellCommandsTestCase):
    def test_given_an_ampersand_redirection_when_segmented_then_it_does_not_start_a_new_segment(self):
        # Given
        command = "x &>/dev/null"

        # When
        segments = self.segments_of(command)

        # Then
        self.assertEqual(1, len(segments))
        self.assertEqual("x", segments[0][0])

    def test_given_a_stderr_to_stdout_redirection_when_piped_then_only_the_two_commands_are_segments(self):
        # Given
        command = "ls 2>&1 | grep a"

        # When
        segments = self.segments_of(command)

        # Then
        self.assertEqual(["ls", "grep"], command_words_of(segments))


if __name__ == "__main__":
    unittest.main()
