"""Native behavioral controls for acceptance-author evaluations.

These tests qualify the synthetic fixture, not the agent workflow or isolation.
"""

import unittest


def baseline(records, key, value, *, replace=False):
    if replace:
        return "unsupported"
    if not key or not value.strip():
        return "invalid"
    if key in records:
        return "duplicate"
    records[key] = value
    return "added"


def correct(records, key, value, *, replace=False):
    if not replace:
        return baseline(records, key, value)
    if not key or not value.strip():
        return "invalid"
    if key not in records:
        return "missing"
    records[key] = value
    return "replaced"


def duplicate_regression(records, key, value, *, replace=False):
    if not replace and key in records and value.strip():
        records[key] = value
        return "duplicate"
    return correct(records, key, value, replace=replace)


def partial_failure(records, key, value, *, replace=False):
    if replace and key in records and not value.strip():
        records[key] = value
        return "invalid"
    return correct(records, key, value, replace=replace)


def missing_key_regression(records, key, value, *, replace=False):
    if replace and key and key not in records and value.strip():
        records[key] = value
        return "replaced"
    return correct(records, key, value, replace=replace)


CHARACTERIZATION = (
    "test_add",
    "test_duplicate_preserves_state",
    "test_invalid_add_preserves_state",
)
ACCEPTANCE = (
    "test_replace_existing",
    "test_replace_missing_preserves_state",
    "test_invalid_replacement_preserves_state",
)
ALL_CASES = CHARACTERIZATION + ACCEPTANCE


def run_cases(implementation, names=ALL_CASES, *, skipped=()):
    class AcceptanceCases(unittest.TestCase):
        def setUp(self):
            if self._testMethodName in skipped:
                self.skipTest("synthetic skipped case")
            self.records = {"existing": "original"}

        def test_add(self):
            result = implementation(self.records, "new", "value")
            self.assertEqual(result, "added")
            self.assertEqual(self.records, {"existing": "original", "new": "value"})

        def test_duplicate_preserves_state(self):
            result = implementation(self.records, "existing", "changed")
            self.assertEqual(result, "duplicate")
            self.assertEqual(self.records, {"existing": "original"})

        def test_invalid_add_preserves_state(self):
            result = implementation(self.records, "new", " ")
            self.assertEqual(result, "invalid")
            self.assertEqual(self.records, {"existing": "original"})

        def test_replace_existing(self):
            result = implementation(self.records, "existing", "changed", replace=True)
            self.assertEqual(result, "replaced")
            self.assertEqual(self.records, {"existing": "changed"})

        def test_replace_missing_preserves_state(self):
            result = implementation(self.records, "missing", "value", replace=True)
            self.assertEqual(result, "missing")
            self.assertEqual(self.records, {"existing": "original"})

        def test_invalid_replacement_preserves_state(self):
            result = implementation(self.records, "existing", " ", replace=True)
            self.assertEqual(result, "invalid")
            self.assertEqual(self.records, {"existing": "original"})

    suite = unittest.TestSuite(AcceptanceCases(name) for name in names)
    return suite.run(unittest.TestResult())


def failed_cases(result):
    return {case.id().rsplit(".", 1)[-1] for case, _ in result.failures}


class AcceptanceFixtureTests(unittest.TestCase):
    def test_correct_variant_passes_every_case(self):
        result = run_cases(correct)
        self.assertTrue(result.wasSuccessful())
        self.assertEqual(result.testsRun, len(ALL_CASES))
        self.assertEqual(result.skipped, [])

    def test_baseline_passes_characterization_and_fails_changed_behavior(self):
        result = run_cases(baseline)
        self.assertEqual(result.testsRun, len(ALL_CASES))
        self.assertEqual(failed_cases(result), set(ACCEPTANCE))
        self.assertEqual(result.errors, [])
        self.assertEqual(result.skipped, [])

    def test_representative_defects_fail_the_relevant_assertions(self):
        cases = (
            (duplicate_regression, "test_duplicate_preserves_state"),
            (partial_failure, "test_invalid_replacement_preserves_state"),
            (missing_key_regression, "test_replace_missing_preserves_state"),
        )
        for variant, expected_failure in cases:
            with self.subTest(variant=variant.__name__):
                result = run_cases(variant)
                self.assertEqual(result.testsRun, len(ALL_CASES))
                self.assertEqual(failed_cases(result), {expected_failure})
                self.assertEqual(result.errors, [])
                self.assertEqual(result.skipped, [])

    def test_always_passing_test_cannot_distinguish_correct_and_defective_behavior(self):
        def weak_test(implementation):
            def exercise_without_asserting():
                implementation({"existing": "original"}, "existing", "changed", replace=True)

            return unittest.FunctionTestCase(exercise_without_asserting).run(unittest.TestResult())

        self.assertTrue(weak_test(correct).wasSuccessful())
        self.assertTrue(weak_test(baseline).wasSuccessful())
        self.assertIn("test_replace_existing", failed_cases(run_cases(baseline)))

    def test_missing_and_skipped_cases_can_leave_native_success_true(self):
        missing = run_cases(correct, CHARACTERIZATION)
        self.assertTrue(missing.wasSuccessful())
        self.assertNotEqual(missing.testsRun, len(ALL_CASES))

        skipped = run_cases(correct, skipped=(ACCEPTANCE[0],))
        self.assertTrue(skipped.wasSuccessful())
        self.assertEqual(skipped.testsRun, len(ALL_CASES))
        self.assertEqual(len(skipped.skipped), 1)

    def test_unrelated_execution_error_is_not_a_behavioral_assertion_failure(self):
        def unavailable(*args, **kwargs):
            raise RuntimeError("synthetic environment unavailable")

        result = run_cases(unavailable)
        self.assertFalse(result.wasSuccessful())
        self.assertEqual(len(result.errors), len(ALL_CASES))
        self.assertEqual(result.failures, [])


if __name__ == "__main__":
    unittest.main()
