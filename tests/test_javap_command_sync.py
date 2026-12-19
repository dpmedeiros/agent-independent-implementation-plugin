"""Keep the Java inspection skill and the javap deny reason in agreement."""
import os
import re
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

JAVA_SKILL_PATH = os.path.join(support.REPO_ROOT, "skills", "inspect-java-dependencies", "SKILL.md")
JAVAP_COMMAND_LINE = "javap Foo"
SOURCES_JAR_COMMAND = re.compile(r"\bmvn\s+dependency:get\s+\S+?:jar:sources\b")


def read_java_skill():
    with open(JAVA_SKILL_PATH, encoding="utf-8") as skill_file:
        return skill_file.read()


def sources_jar_commands(text):
    """Every `mvn dependency:get ...:jar:sources` command in the text, with each run of whitespace made one space."""
    return [" ".join(command.split()) for command in SOURCES_JAR_COMMAND.findall(text)]


class JavapCommandSyncTest(support.GateTestCase):
    def test_given_the_java_skill_and_the_javap_deny_reason_when_their_sources_jar_commands_are_read_then_they_match(self):
        # Given
        skill = read_java_skill()
        deny_reason = self.decide_shell(support.pre_bash(JAVAP_COMMAND_LINE)).reason

        # When
        skill_commands = sources_jar_commands(skill)
        reason_commands = sources_jar_commands(deny_reason)

        # Then
        self.assertEqual(1, len(skill_commands), "Java inspection skill needs exactly one command")
        self.assertEqual(
            1,
            len(reason_commands),
            "the javap deny reason in shell_guard.py needs exactly one command, has %r" % reason_commands,
        )
        self.assertEqual(skill_commands[0], reason_commands[0])


if __name__ == "__main__":
    unittest.main()
