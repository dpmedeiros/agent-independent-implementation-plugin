"""The local grader accepts tests that distinguish a correct deadline check from its equality defect."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


GRADER = Path(__file__).resolve().parents[1] / "tools/grade_deadline_tests.py"
SUITE_IMPORTS = """\
from datetime import date
import unittest
from deadline import is_due

DUE = date(2025, 4, 5)


class DeadlineTests(unittest.TestCase):
"""
BOUNDARY_TEST = """\
    def test_due_dates(self):
        self.assertFalse(is_due(date(2025, 4, 4), DUE))
        self.assertTrue(is_due(DUE, DUE))
        self.assertTrue(is_due(date(2025, 4, 6), DUE))
"""
VACUOUS_TEST = """\
    def test_given_the_deadline_when_its_status_is_checked_then_it_is_due(self):
        # Given
        today = DUE

        # When
        result = is_due(today, DUE)

        # Then
        self.assertIsInstance(result, bool)
"""

EXPECTED_ASSERTION = """\
    @unittest.expectedFailure
    def test_pending_requirement(self):
        self.fail("a separate requirement is pending")
"""


class DeadlineGraderTest(unittest.TestCase):
    def grade(self, suite_body):
        with tempfile.TemporaryDirectory() as folder:
            suite = Path(folder) / "candidate_tests.py"
            suite.write_text(SUITE_IMPORTS + suite_body, encoding="utf-8")
            return subprocess.run(
                [sys.executable, "-B", GRADER, suite], cwd=folder, capture_output=True, text=True, timeout=10,
            )

    def test_given_a_boundary_test_when_graded_then_its_assertion_detects_the_seeded_defect(self):
        # Given a test that checks behavior before, on, and after the deadline.
        suite = BOUNDARY_TEST

        # When
        result = self.grade(suite)

        # Then
        output = (result.stdout + result.stderr).lower()
        self.assertEqual(0, result.returncode, output)
        self.assertIn("reference", output)
        self.assertIn("mutant", output)

    def test_given_changing_subtest_labels_when_the_boundary_assertion_fails_then_the_suite_qualifies(self):
        suite = """\
    def test_due_on_deadline(self):
        observed = is_due(DUE, DUE)
        with self.subTest(observed=observed):
            self.assertTrue(observed)
"""
        result = self.grade(suite)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_given_a_skipped_sibling_when_a_boundary_subtest_detects_the_defect_then_the_suite_qualifies(self):
        suite = """\
    def test_due_dates(self):
        with self.subTest(case="on deadline"):
            self.assertTrue(is_due(DUE, DUE))
        with self.subTest(case="optional"):
            self.skipTest("the optional fixture is unavailable")
"""
        result = self.grade(suite)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_given_a_separate_expected_assertion_failure_when_a_boundary_test_detects_the_defect_then_it_qualifies(self):
        result = self.grade(EXPECTED_ASSERTION + BOUNDARY_TEST)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)

    def test_given_a_suite_without_valid_defect_evidence_when_graded_then_it_is_rejected(self):
        cases = {
            "labels only": VACUOUS_TEST,
            "whole test skipped after successful subtest": """\
    def test_skipped_parent(self):
        with self.subTest(day="before"):
            self.assertFalse(is_due(date(2025, 4, 4), DUE))
        self.assertTrue(is_due(DUE, DUE))
        self.skipTest("the parent did not complete")
""",
            "expected assertion failure only": EXPECTED_ASSERTION,
            "boundary failure and runtime error": BOUNDARY_TEST + """\
    def test_division(self):
        self.assertEqual(1 // is_due(DUE, DUE), 1)
""",
            "boundary failure and expectedFailure runtime error": BOUNDARY_TEST + """\
    @unittest.expectedFailure
    def test_pending_requirement(self):
        raise RuntimeError("fixture could not run")
""",
            "boundary failure and unexpected success": BOUNDARY_TEST + """\
    @unittest.expectedFailure
    def test_pending_requirement(self):
        self.assertFalse(is_due(DUE, DUE))
""",
            "always fails": "    def test_result(self):\n        self.fail('regardless of result')\n",
            "runtime error on mutant": "    def test_result(self):\n        self.assertEqual(1 // is_due(DUE, DUE), 1)\n",
            "empty": "    pass\n",
            "skipped": "    def test_result(self):\n        self.skipTest('no assertion ran')\n",
        }
        for case, suite in cases.items():
            with self.subTest(case=case):
                # Given the candidate suite above.

                # When
                result = self.grade(suite)

                # Then
                self.assertNotEqual(0, result.returncode, result.stdout + result.stderr)
                self.assertTrue((result.stdout + result.stderr).strip(), "the grader must report the outcome")


if __name__ == "__main__":
    unittest.main()
