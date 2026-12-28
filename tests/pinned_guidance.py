"""Run python3 -B -m unittest discover -s tests -p pinned_guidance.py with the pinned commit available."""

import subprocess
import unittest

from test_guidance_comparison import BASELINE, ROOT, command


class PinnedGuidanceTest(unittest.TestCase):
    def test_condition_a_supplies_the_pinned_coding_and_testing_guides(self):
        for case, guide in (("zero", "guides/independent-implementation/CODE_STYLE.md"),
                            ("acceptance-author", "skills/independent-implementation/references/acceptance-testing.md")):
            with self.subTest(case=case):
                expected = subprocess.check_output(["git", "--no-replace-objects", "show", f"{BASELINE}:{guide}"],
                                                   cwd=ROOT, text=True)
                result = command("--case", case, "--condition", "A", "--prompt")
                self.assertEqual(0, result.returncode, result.stderr)
                self.assertIn(expected, result.stdout)
