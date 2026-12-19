"""Tests for the hook source files themselves: no invisible characters hide in the code."""
import glob
import os
import sys
import unicodedata
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

PRIVATE_USE_CATEGORY = "Co"


def is_private_use(character):
    return unicodedata.category(character) == PRIVATE_USE_CATEGORY


def line_findings(file_name, line_number, line):
    return [
        "{}:{}:{} U+{:04X}".format(file_name, line_number, column, ord(character))
        for column, character in enumerate(line, start=1)
        if is_private_use(character)
    ]


def private_use_findings(path):
    """Describe each private-use character in the file as `file:line:column U+XXXX`."""
    findings = []
    with open(path, encoding="utf-8") as source:
        for line_number, line in enumerate(source, start=1):
            findings.extend(line_findings(os.path.basename(path), line_number, line))
    return findings


class PrivateUseCharacterTest(unittest.TestCase):
    def hook_sources(self):
        paths = sorted(glob.glob(os.path.join(support.HOOKS_DIR, "*.py")))
        self.assertTrue(paths, "no hook sources found in " + support.HOOKS_DIR)
        return paths

    def test_given_every_hook_source_file_when_it_is_read_as_utf8_then_it_has_no_private_use_character(self):
        # Given
        paths = self.hook_sources()

        # When
        findings = [finding for path in paths for finding in private_use_findings(path)]

        # Then
        self.assertEqual([], findings)


if __name__ == "__main__":
    unittest.main()
