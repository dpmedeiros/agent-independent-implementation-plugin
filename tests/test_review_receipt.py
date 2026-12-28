import json
from itertools import product
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHECKER = Path(__file__).resolve().parents[1] / "skills/independent-implementation/scripts/check_receipt.py"
CANDIDATE = "candidate-41"
CRITERIA = "implementation-review-6"
QUALIFIED = {
    "executable": "/example/bin/reviewer",
    "version": "1.0.0",
    "policy_digest": "policy-20",
    "tools_digest": "tools-12",
    "access_scope": "read-only",
    "provider": "provider-a",
    "auth_route": "team-a",
    "model": "review-model",
    "effort": "high",
}
PASS = {
    "candidate": CANDIDATE,
    "criteria": CRITERIA,
    "session": "session-19",
    "model": "review-model",
    "effort": "high",
    "provider": "provider-a",
    "auth_route": "team-a",
    "exit_code": 0,
    "verdict": "pass",
    "scope": "All files in the candidate diff",
    "findings": [],
}


class ReviewReceiptTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.paths = [Path(directory.name) / f"{name}.json" for name in ("qualified", "observed", "receipt")]
        self.write_inputs(QUALIFIED, QUALIFIED, PASS)

    def write_inputs(self, qualified, observed, receipt):
        for path, record in zip(self.paths, (qualified, observed, receipt)):
            path.write_text(json.dumps(record), encoding="utf-8")

    def check(self, candidate=CANDIDATE, criteria=CRITERIA, *, effort_optional=False):
        flags = ["--effort-optional"] if effort_optional else []
        return subprocess.run(
            [sys.executable, str(CHECKER), *self.paths, "--candidate", candidate, "--criteria", criteria, *flags],
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_given_a_complete_matching_pass_when_checked_then_the_review_passes(self):
        # Given the qualified configuration and matching receipt from setUp.

        # When
        result = self.check()

        # Then
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_missing_effort_requires_explicit_opt_in_and_a_matching_model(self):
        qualified, receipt = QUALIFIED.copy(), PASS.copy()
        del qualified["effort"], receipt["effort"]
        self.write_inputs(qualified, qualified, receipt)
        self.assertEqual(self.check().returncode, 1)
        self.assertEqual(self.check(effort_optional=True).returncode, 0)

        self.write_inputs(qualified, qualified, {**receipt, "model": "fallback"})
        self.assertEqual(self.check(effort_optional=True).returncode, 1)

    def test_optional_effort_cannot_hide_partial_or_conflicting_evidence(self):
        for changed in range(3):
            with self.subTest(missing_from=changed):
                records = [QUALIFIED.copy(), QUALIFIED.copy(), PASS.copy()]
                del records[changed]["effort"]
                self.write_inputs(*records)
                self.assertEqual(self.check(effort_optional=True).returncode, 1)

        self.write_inputs(QUALIFIED, {**QUALIFIED, "effort": "low"}, PASS)
        self.assertEqual(self.check(effort_optional=True).returncode, 1)
        self.write_inputs({**QUALIFIED, "effort": None}, {**QUALIFIED, "effort": None}, {**PASS, "effort": None})
        self.assertEqual(self.check(effort_optional=True).returncode, 1)

    def test_given_configuration_drift_when_checked_then_the_review_stays_pending(self):
        for field, value in QUALIFIED.items():
            with self.subTest(field=field):
                # Given the receipt even agrees with the changed request settings.
                observed = {**QUALIFIED, field: value + "-changed"}
                receipt = {**PASS, field: observed[field]} if field in PASS else PASS
                self.write_inputs(QUALIFIED, observed, receipt)

                # When
                result = self.check()

                # Then
                self.assertNotEqual(result.returncode, 0)

    def test_given_matching_configuration_records_with_a_gap_when_checked_then_the_review_stays_pending(self):
        for field in QUALIFIED:
            with self.subTest(field=field):
                # Given both configuration records omit the same field.
                partial = QUALIFIED.copy()
                del partial[field]
                self.write_inputs(partial, partial, PASS)

                # When
                result = self.check()

                # Then
                self.assertNotEqual(result.returncode, 0)

    def test_given_invalid_qualified_settings_when_checked_then_the_review_stays_pending(self):
        for value in (None, "", "   ", 1):
            with self.subTest(value=value):
                # Given the settings agree, but lack a usable executable.
                invalid = {**QUALIFIED, "executable": value}
                self.write_inputs(invalid, invalid, PASS)

                # When
                result = self.check()

                # Then
                self.assertNotEqual(result.returncode, 0)

    def test_given_a_stale_review_identity_when_checked_then_the_review_stays_pending(self):
        for candidate, criteria in (("next-candidate", CRITERIA), (CANDIDATE, "next-criteria")):
            with self.subTest(candidate=candidate, criteria=criteria):
                # Given a completed review of an older candidate or set of criteria.

                # When
                result = self.check(candidate, criteria)

                # Then
                self.assertNotEqual(result.returncode, 0)

    def test_given_fallback_request_settings_when_checked_then_the_review_stays_pending(self):
        for field in ("model", "effort", "provider", "auth_route"):
            with self.subTest(field=field):
                # Given the request used a different setting from the observed configuration.
                self.write_inputs(QUALIFIED, QUALIFIED, {**PASS, field: "fallback"})

                # When
                result = self.check()

                # Then
                self.assertNotEqual(result.returncode, 0)

    def test_given_incomplete_request_evidence_when_checked_then_the_review_stays_pending(self):
        for field in PASS:
            with self.subTest(field=field):
                # Given a receipt missing one required observation.
                partial = PASS.copy()
                del partial[field]
                self.write_inputs(QUALIFIED, QUALIFIED, partial)

                # When
                result = self.check()

                # Then
                self.assertNotEqual(result.returncode, 0)

    def test_given_failed_or_unconfirmed_execution_when_checked_then_the_review_stays_pending(self):
        for exit_code in (1, 124, None, False, True, 0.0, "0"):
            with self.subTest(exit_code=repr(exit_code)):
                # Given a reported pass paired with an unsuccessful or invalid process outcome.
                self.write_inputs(QUALIFIED, QUALIFIED, {**PASS, "exit_code": exit_code})

                # When
                result = self.check()

                # Then
                self.assertNotEqual(result.returncode, 0)

    def test_given_a_verdict_that_requires_followup_when_checked_then_the_review_stays_pending(self):
        finding = {"severity": "major", "location": "example.py:2", "description": "Required check missing"}
        cases = (("changes required", [finding]), ("incomplete", []), ("fail", []), ("pass", [finding]))
        for verdict, findings in cases:
            with self.subTest(verdict=verdict):
                # Given a completed process whose review still needs action.
                self.write_inputs(QUALIFIED, QUALIFIED, {**PASS, "verdict": verdict, "findings": findings})

                # When
                result = self.check()

                # Then
                self.assertNotEqual(result.returncode, 0)

    def test_given_unusable_evidence_values_when_checked_then_the_review_stays_pending(self):
        cases = (
            ("provider", None), ("session", "  "), ("scope", ""), ("scope", []),
            ("verdict", []), ("verdict", "[]"), ("findings", None), ("findings", {}),
        )
        for field, value in cases:
            with self.subTest(field=field, value=value):
                # Given a field without the evidence its name promises.
                self.write_inputs(QUALIFIED, QUALIFIED, {**PASS, field: value})

                # When
                result = self.check()

                # Then
                self.assertNotEqual(result.returncode, 0)

    def test_given_an_absent_or_unreadable_record_when_checked_then_the_review_stays_pending(self):
        for path, contents in product(self.paths, (None, "{", "null", "[]")):
            with self.subTest(record=path.name, contents=contents):
                # Given a missing file, malformed JSON, or a JSON value without any evidence fields.
                self.write_inputs(QUALIFIED, QUALIFIED, PASS)
                if contents is None:
                    path.unlink()
                else:
                    path.write_text(contents, encoding="utf-8")

                # When
                result = self.check()

                # Then
                self.assertNotEqual(result.returncode, 0)
