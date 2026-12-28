"""Test the version 1 formal mode through the existing receipt command.

Exit   Status       Meaning
0      pass         A clean review with matching supplied identities and selections.
1      nonpassing   Valid review or verification with an unmet prerequisite.
2      invalid      Malformed evidence or mismatched input identities.

Each issue names the affected field or requirement. References in the context
stand for native records already resolved and verified by the caller.
"""

from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_acceptance_fixture import ACCEPTANCE, correct, run_cases
from test_review_receipt import CANDIDATE, CHECKER, CRITERIA, PASS, QUALIFIED


class FormalReviewReceiptTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.paths = {
            name: Path(directory.name) / f"{name}.json"
            for name in ("qualified", "observed", "receipt", "context")
        }
        self.bindings = {
            "role": "implementation-review",
            "scope": PASS["scope"],
            "session": PASS["session"],
            "request": "request@21",
        }
        self.qualified = {**QUALIFIED, **self.bindings, "candidate": CANDIDATE, "criteria": CRITERIA}
        self.observed = {**self.qualified, "reviewer": "reviewer@21"}
        self.qualified.update(review_mode="full", whole_scope=self.bindings["scope"], corrective=False)
        self.verification = {
            "candidate": CANDIDATE,
            "baseline": "code@40",
            "authorship": "acceptance-author@4",
            "suite": "tests@8",
            "protection": {"mode": "cooperative", "source": "comparisons@8", "required": "cooperative"},
            "inventory": "inventory@8",
            "run": "run@92",
            "run_candidate": CANDIDATE,
            "run_suite": "tests@8",
            "effectiveness": "baseline-vs-candidate@9",
            "review_coverage": {"mode": "full", "scope": self.bindings["scope"]},
            "required_findings": [],
            "corrections": [],
            "frozen_cases": {"AC-2": ["first"], "AC-7": ["lost_reply", "lookup_unavailable"]},
            "requirements": {
                "AC-2": {"expected": ["first"], "passed": ["first"]},
                "AC-7": {"expected": ["lost_reply", "lookup_unavailable"], "passed": ["lost_reply", "lookup_unavailable"]},
            },
        }
        self.context = {"v": 1, **self.bindings, "verification": self.verification}

    def check(self, *, qualified=None, observed=None, receipt=None, context=None, raw_context=None,
              effort_optional=False):
        records = {
            "qualified": self.qualified if qualified is None else qualified,
            "observed": self.observed if observed is None else observed,
            "receipt": PASS if receipt is None else receipt,
            "context": self.context if context is None else context,
        }
        for name, record in records.items():
            self.paths[name].write_text(json.dumps(record), encoding="utf-8")
        if raw_context is not None:
            self.paths["context"].write_text(raw_context, encoding="utf-8")
        return subprocess.run(
            [
                sys.executable, str(CHECKER), self.paths["qualified"], self.paths["observed"],
                self.paths["receipt"], "--candidate", CANDIDATE, "--criteria", CRITERIA,
                "--formal-context", self.paths["context"], *(["--effort-optional"] if effort_optional else []),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )

    def assert_status(self, result, code, status, **issue_identity):
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        self.assertTrue(result.stdout, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], status, report)
        if issue_identity:
            self.assertTrue(
                any(all(issue.get(key) == value for key, value in issue_identity.items()) for issue in report["issues"]),
                report,
            )
        elif status == "pass":
            self.assertEqual(report["issues"], [])

    def test_formal_review_may_omit_effort_only_with_opt_in_and_no_effort_evidence(self):
        receipt = PASS.copy()
        del self.qualified["effort"], self.observed["effort"], receipt["effort"]

        self.assert_status(self.check(receipt=receipt), 2, "invalid")
        self.assert_status(self.check(receipt=receipt, effort_optional=True), 0, "pass")
        self.context["effort"] = "high"
        self.assert_status(self.check(receipt=receipt, effort_optional=True), 2, "invalid")

    def test_optional_effort_preserves_formal_request_checks_when_effort_is_declared(self):
        self.assert_status(self.check(effort_optional=True), 0, "pass")
        self.assert_status(self.check(effort_optional=True, context={**self.context, "effort": "low"}), 2, "invalid")
        for name, record in (("qualified", self.qualified), ("observed", self.observed), ("receipt", PASS)):
            with self.subTest(missing_from=name):
                partial = record.copy()
                del partial["effort"]
                self.assert_status(self.check(effort_optional=True, **{name: partial}), 2, "invalid")

    def test_cooperative_protection_qualifies_when_permitted(self):
        observed = self.observed.copy()
        del observed["reviewer"]
        self.assert_status(self.check(observed=observed), 0, "pass")

    def test_enforced_protection_qualifies_when_required(self):
        self.verification["protection"] = {"mode": "enforced", "source": "permissions@8", "required": "enforced"}
        self.assert_status(self.check(), 0, "pass")

    def test_a_pass_cannot_substitute_cooperative_protection_for_required_enforcement(self):
        self.verification["protection"]["required"] = "enforced"
        self.assert_status(self.check(), 1, "nonpassing", field="verification.protection")

    def test_observed_bindings_must_match_the_trusted_context(self):
        for field in (*self.bindings, "candidate", "criteria"):
            with self.subTest(field=field):
                changed = {**self.observed, field: "different@1"}
                # Scope and session assertions can agree with one another and still be stale.
                receipt = {**PASS, field: changed[field]} if field in ("scope", "session") else PASS
                self.assert_status(self.check(observed=changed, receipt=receipt), 2, "invalid", field=f"observed.{field}")

    def test_qualification_must_bind_each_formal_identity(self):
        for field in (*self.bindings, "candidate", "criteria"):
            with self.subTest(field=field):
                qualification = {**self.qualified, field: "different@1"}
                self.assert_status(self.check(qualified=qualification), 2, "invalid", field=f"qualified.{field}")
        self.assert_status(self.check(qualified=QUALIFIED), 2, "invalid", field="qualified.role")

    def test_qualification_must_declare_review_mode_and_whole_required_scope(self):
        for field in ("review_mode", "whole_scope"):
            with self.subTest(field=field):
                qualification = self.qualified.copy()
                del qualification[field]
                self.assert_status(self.check(qualified=qualification), 2, "invalid", field=f"qualified.{field}")

    def test_corrective_qualification_requires_an_explicit_json_boolean(self):
        missing = self.qualified.copy()
        del missing["corrective"]
        with self.subTest(corrective="absent"):
            self.assert_status(self.check(qualified=missing), 2, "invalid", field="qualified.corrective")
        for value in (None, 0, 1, "false"):
            with self.subTest(corrective=value):
                qualification = {**self.qualified, "corrective": value}
                self.assert_status(self.check(qualified=qualification), 2, "invalid", field="qualified.corrective")

    def test_optional_corrective_indicators_cannot_override_the_qualification(self):
        for record_name, path, field in (
            ("observed", (), "observed.corrective"),
            ("receipt", (), "receipt.corrective"),
            ("context", (), "context.corrective"),
            ("context", ("verification",), "verification.corrective"),
            ("context", ("verification", "review_coverage"), "verification.review_coverage.corrective"),
        ):
            with self.subTest(field=field):
                records = {"observed": self.observed, "receipt": PASS, "context": self.context}
                root = deepcopy(records[record_name])
                record = root
                for key in path:
                    record = record[key]
                record["corrective"] = False
                self.assert_status(self.check(**{record_name: root}), 0, "pass")
                record["corrective"] = True
                self.assert_status(self.check(**{record_name: root}), 2, "invalid", field=field)

    def test_receipt_bindings_must_match_the_request_even_when_observation_matches(self):
        for field in ("candidate", "criteria", "scope", "session", "role", "request"):
            with self.subTest(field=field):
                self.assert_status(
                    self.check(receipt={**PASS, field: "different@1"}), 2, "invalid", field=f"receipt.{field}",
                )

        explicit_receipt = {**PASS, "role": self.bindings["role"], "request": self.bindings["request"]}
        self.assert_status(self.check(receipt=explicit_receipt), 0, "pass")

    def test_formal_context_rejects_bad_versions_and_duplicate_fields(self):
        for version in (True, "1", 2):
            with self.subTest(version=version):
                self.assert_status(self.check(context={**self.context, "v": version}), 2, "invalid", field="context.v")
        duplicate = json.dumps(self.context).replace('"v": 1', '"v": 2, "v": 1', 1)
        self.assert_status(self.check(raw_context=duplicate), 2, "invalid", field="context")
        self.assert_status(self.check(raw_context="{"), 2, "invalid", field="context")

    def test_native_verification_links_must_be_present(self):
        for field in ("baseline", "authorship", "suite", "protection", "inventory", "run", "effectiveness"):
            with self.subTest(field=field):
                context = deepcopy(self.context)
                del context["verification"][field]
                self.assert_status(self.check(context=context), 2, "invalid", field=f"verification.{field}")
        self.verification["protection"]["source"] = " "
        self.assert_status(self.check(), 2, "invalid", field="verification.protection.source")

    def test_run_must_identify_the_same_candidate_and_suite(self):
        for field in ("candidate", "run_candidate", "run_suite"):
            with self.subTest(field=field):
                context = deepcopy(self.context)
                context["verification"][field] = "different@1"
                self.assert_status(self.check(context=context), 2, "invalid", field=f"verification.{field}")

    def test_partial_native_outcomes_identify_the_unmet_requirement(self):
        self.verification["requirements"]["AC-7"]["passed"] = ["lost_reply"]
        self.assert_status(self.check(), 1, "nonpassing", requirement="AC-7")

    def test_a_skipped_native_case_cannot_be_omitted_from_both_report_selections(self):
        skipped_case = ACCEPTANCE[1]
        native_result = run_cases(correct, names=ACCEPTANCE, skipped=(skipped_case,))
        self.assertTrue(native_result.wasSuccessful())
        self.assertEqual(len(native_result.skipped), 1)
        executed_passes = [case for case in ACCEPTANCE if case != skipped_case]
        self.verification["frozen_cases"]["AC-7"] = list(ACCEPTANCE)
        self.verification["requirements"]["AC-7"] = {"expected": list(ACCEPTANCE), "passed": executed_passes}
        self.assert_status(self.check(), 1, "nonpassing", requirement="AC-7")

        self.verification["requirements"]["AC-7"]["expected"] = list(executed_passes)
        self.assert_status(self.check(), 2, "invalid", field="verification.requirements.AC-7.expected")

    def test_review_results_must_address_every_frozen_requirement(self):
        del self.verification["requirements"]["AC-2"]
        self.assert_status(self.check(), 2, "invalid", field="verification.requirements")

    def test_empty_or_duplicate_expected_cases_and_duplicate_passes_are_invalid(self):
        for field, cases in (
            ("expected", []),
            ("expected", ["lost_reply", "lost_reply"]),
            ("passed", ["lost_reply", "lost_reply"]),
            ("passed", ["lost_reply", "unselected"]),
        ):
            with self.subTest(field=field, cases=cases):
                context = deepcopy(self.context)
                context["verification"]["requirements"]["AC-7"][field] = cases
                self.assert_status(
                    self.check(context=context), 2, "invalid", field=f"verification.requirements.AC-7.{field}",
                )
        self.verification["requirements"] = {}
        self.assert_status(self.check(), 2, "invalid", field="verification.requirements")

    def test_adverse_review_remains_distinguishable_from_invalid_evidence(self):
        finding = {"severity": "major", "location": "export.py:2", "description": "Lookup failure writes again"}
        adverse = {**PASS, "verdict": "changes required", "findings": [finding]}
        self.assert_status(self.check(receipt=adverse), 1, "nonpassing", field="receipt.verdict")
        malformed = {**adverse, "findings": "unstructured"}
        self.assert_status(self.check(receipt=malformed), 2, "invalid", field="receipt.findings")

    def test_a_correction_must_be_closed_and_bound_to_the_current_candidate(self):
        correction = {"finding": "F3", "candidate": CANDIDATE, "check": "closure@21", "status": "closed"}
        self.verification["required_findings"] = ["F3"]
        self.verification["corrections"] = [correction]
        self.verification["review_coverage"].update(reviewer=self.observed["reviewer"], prior_reviewer="reviewer@20")
        self.assert_status(self.check(), 0, "pass")

        with self.subTest(disposition="still open"):
            correction["status"] = "open"
            self.assert_status(self.check(), 1, "nonpassing", field="verification.corrections.0")

        correction["status"] = "closed"
        with self.subTest(disposition="wrong candidate"):
            correction["candidate"] = "previous-candidate"
            self.assert_status(self.check(), 2, "invalid", field="verification.corrections.0.candidate")

        correction["candidate"] = CANDIDATE
        with self.subTest(disposition="missing check"):
            del correction["check"]
            self.assert_status(self.check(), 2, "invalid", field="verification.corrections.0.check")

    def test_every_required_finding_has_exactly_one_disposition(self):
        first = {"finding": "F3", "candidate": CANDIDATE, "check": "closure@21", "status": "closed"}
        second = {"finding": "F8", "candidate": CANDIDATE, "check": "closure@22", "status": "closed"}
        self.verification["required_findings"] = ["F3", "F8"]
        self.verification["corrections"] = [first]
        self.verification["review_coverage"].update(reviewer=self.observed["reviewer"], prior_reviewer="reviewer@20")
        with self.subTest(disposition="missing second"):
            self.assert_status(self.check(), 1, "nonpassing", field="verification.corrections", finding="F8")

        self.verification["corrections"].append(second)
        self.assert_status(self.check(), 0, "pass")

        for label, extra in (("duplicate", second), ("unexpected", {**second, "finding": "F9"})):
            with self.subTest(disposition=label):
                context = deepcopy(self.context)
                context["verification"]["corrections"].append(extra)
                self.assert_status(self.check(context=context), 2, "invalid", field="verification.corrections.2.finding")

    def test_formal_input_must_explicitly_declare_findings_and_coverage(self):
        for field in ("required_findings", "corrections", "review_coverage", "frozen_cases"):
            with self.subTest(field=field):
                context = deepcopy(self.context)
                del context["verification"][field]
                self.assert_status(self.check(context=context), 2, "invalid", field=f"verification.{field}")

    def test_full_review_scope_must_agree_with_the_observed_request(self):
        self.verification["review_coverage"]["scope"] = "old-scope@1"
        self.assert_status(self.check(), 2, "invalid", field="verification.review_coverage.scope")

    def test_a_full_review_must_use_the_mode_qualified_in_its_request(self):
        self.qualified["review_mode"] = "focused"
        self.assert_status(self.check(), 2, "invalid", field="verification.review_coverage.mode")

    def test_a_full_corrective_review_cannot_relabel_a_narrow_assignment(self):
        narrow_scope = "retry-correction-only@21"
        self.qualified["scope"] = narrow_scope
        self.observed["scope"] = narrow_scope
        self.context["scope"] = narrow_scope
        self.verification["review_coverage"].update(
            scope=narrow_scope, reviewer=self.observed["reviewer"], prior_reviewer="reviewer@20",
        )
        self.verification["required_findings"] = ["F3"]
        self.verification["corrections"] = [
            {"finding": "F3", "candidate": CANDIDATE, "check": "closure@21", "status": "closed"},
        ]
        self.assert_status(self.check(receipt={**PASS, "scope": narrow_scope}), 2, "invalid", field="observed.scope")

    def test_full_corrective_review_requires_a_fresh_observed_reviewer(self):
        self.verification["required_findings"] = ["F3"]
        self.verification["corrections"] = [
            {"finding": "F3", "candidate": CANDIDATE, "check": "closure@21", "status": "closed"},
        ]
        coverage = self.verification["review_coverage"]
        coverage.update(reviewer=self.observed["reviewer"], prior_reviewer="reviewer@20")
        self.assert_status(self.check(), 0, "pass")

        with self.subTest(reviewer="same as prior"):
            coverage["prior_reviewer"] = self.observed["reviewer"]
            self.assert_status(self.check(), 1, "nonpassing", field="verification.review_coverage.prior_reviewer")
        with self.subTest(reviewer="prior unidentified"):
            del coverage["prior_reviewer"]
            self.assert_status(self.check(), 1, "nonpassing", field="verification.review_coverage.prior_reviewer")

        coverage["prior_reviewer"] = "reviewer@20"
        with self.subTest(reviewer="current unidentified in coverage"):
            del coverage["reviewer"]
            self.assert_status(self.check(), 2, "invalid", field="verification.review_coverage.reviewer")
        with self.subTest(reviewer="current disagrees with observation"):
            coverage["reviewer"] = "other-reviewer@21"
            self.assert_status(self.check(), 2, "invalid", field="verification.review_coverage.reviewer")

    def test_correction_after_a_failed_run_requires_fresh_review_even_without_findings(self):
        self.qualified["corrective"] = True
        coverage = self.verification["review_coverage"]
        coverage.update(reviewer=self.observed["reviewer"], prior_reviewer="reviewer@20")
        self.assert_status(self.check(), 0, "pass")

        with self.subTest(prior="same reviewer"):
            coverage["prior_reviewer"] = self.observed["reviewer"]
            self.assert_status(self.check(), 1, "nonpassing", field="verification.review_coverage.prior_reviewer")
        with self.subTest(prior="missing reviewer"):
            del coverage["prior_reviewer"]
            self.assert_status(self.check(), 1, "nonpassing", field="verification.review_coverage.prior_reviewer")

    def test_disclosed_prior_reviewer_requires_freshness_without_other_correction_indicators(self):
        coverage = self.verification["review_coverage"]
        coverage.update(reviewer=self.observed["reviewer"], prior_reviewer="reviewer@20")
        self.assert_status(self.check(), 0, "pass")

        coverage["prior_reviewer"] = self.observed["reviewer"]
        self.assert_status(self.check(), 1, "nonpassing", field="verification.review_coverage.prior_reviewer")

    def test_focused_review_requires_verified_reuse_evidence_and_a_fresh_reviewer(self):
        self.qualified.update(review_mode="focused", whole_scope="complete-retry-review@21")
        focused_coverage = {
            "mode": "focused",
            "scope": self.bindings["scope"],
            "criteria": CRITERIA,
            "reviewer": self.observed["reviewer"],
            "prior_reviewer": "reviewer@20",
            "prior_scope": "review-scope@20",
            "prior_criteria": CRITERIA,
            "unchanged_dependencies": "dependency-comparison@21",
            "comparison": "combined-scope@21",
        }
        self.verification["review_coverage"] = focused_coverage
        self.assert_status(self.check(), 0, "pass")
        for field in ("prior_scope", "prior_criteria", "unchanged_dependencies", "comparison"):
            with self.subTest(missing=field):
                context = deepcopy(self.context)
                del context["verification"]["review_coverage"][field]
                self.assert_status(
                    self.check(context=context), 1, "nonpassing", field=f"verification.review_coverage.{field}",
                )
        for field in ("scope", "criteria", "reviewer"):
            with self.subTest(stale=field):
                context = deepcopy(self.context)
                context["verification"]["review_coverage"][field] = "different@1"
                self.assert_status(self.check(context=context), 2, "invalid", field=f"verification.review_coverage.{field}")
        for field, unsupported in (("prior_reviewer", focused_coverage["reviewer"]), ("prior_criteria", "old-criteria")):
            with self.subTest(reuse_ineligible=field):
                context = deepcopy(self.context)
                context["verification"]["review_coverage"][field] = unsupported
                self.assert_status(
                    self.check(context=context), 1, "nonpassing", field=f"verification.review_coverage.{field}",
                )


if __name__ == "__main__":
    unittest.main()
