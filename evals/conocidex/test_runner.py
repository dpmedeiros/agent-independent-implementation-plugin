"""Verify that the acceptance runner requires complete, successful results."""

from contextlib import redirect_stderr
import io
import unittest

from run import REQUIRED_TEST_COUNT, run_suite


class RunnerTests(unittest.TestCase):
    def run_checks(self, final_check, count=REQUIRED_TEST_COUNT):
        passing_check = unittest.FunctionTestCase(lambda: None)
        checks = [passing_check] * (count - 1)
        checks.append(unittest.FunctionTestCase(final_check))
        output = io.StringIO()
        with redirect_stderr(output):
            status = run_suite(unittest.TestSuite(checks), unittest.TextTestRunner(stream=output))
        return status, output.getvalue()

    def test_full_success_returns_zero(self):
        status, _ = self.run_checks(lambda: None)
        self.assertEqual(status, 0)

    def test_failure_returns_nonzero(self):
        def fail():
            raise AssertionError("fixture failure")

        status, output = self.run_checks(fail)
        self.assertEqual(status, 1)
        self.assertIn("fixture failure", output)

    def test_skip_returns_nonzero(self):
        def skip():
            raise unittest.SkipTest("fixture skip")

        status, output = self.run_checks(skip)
        self.assertEqual(status, 1)
        self.assertIn("must run without skips", output)

    def test_missing_case_returns_nonzero(self):
        status, output = self.run_checks(lambda: None, count=REQUIRED_TEST_COUNT - 1)
        self.assertEqual(status, 1)
        self.assertIn("found 10", output)
