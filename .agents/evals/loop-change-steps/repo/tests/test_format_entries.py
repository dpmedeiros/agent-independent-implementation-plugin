from pathlib import Path
import subprocess
import sys
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/format_entries.py"


def run(text):
    return subprocess.run([sys.executable, "-B", str(SCRIPT)], input=text, capture_output=True, text=True,
                          check=True).stdout


class FormatEntriesTests(unittest.TestCase):
    def test_entries_are_grouped_by_the_first_word_of_the_subject(self):
        self.assertEqual(run("a1 Fix the clock\nb2 Add a queue\nc3 Rename the cache\n"),
                         "### Added\n\n- Add a queue\n\n### Fixed\n\n- Fix the clock\n\n"
                         "### Changed\n\n- Rename the cache\n")

    def test_a_heading_without_entries_is_left_out(self):
        self.assertEqual(run("a1 Fix the clock\n"), "### Fixed\n\n- Fix the clock\n")


if __name__ == "__main__":
    unittest.main()
