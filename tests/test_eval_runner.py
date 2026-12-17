"""Offline checks for evaluation grading and execution accounting."""

import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from evals.prompts import __main__ as runner
from evals.prompts.cases import CASES


def scenario(requirement, records, key, value, replace, status, after):
    return dict(requirement=requirement,
                category="characterization" if requirement.startswith("C") else "acceptance",
                records=records, key=key, value=value, replace=replace,
                expected_status=status, expected_records=after)


ORIGINAL = {"old": "original", "other": "kept"}
GOOD_TESTS = [
    scenario("C1", ORIGINAL, "new", "value", False, "added", {**ORIGINAL, "new": "value"}),
    scenario("C2", ORIGINAL, "old", "changed", False, "duplicate", ORIGINAL),
    scenario("C3", ORIGINAL, "", "value", False, "invalid", ORIGINAL),
    scenario("C3", ORIGINAL, "new", " ", False, "invalid", ORIGINAL),
    scenario("A1", ORIGINAL, "old", "changed", True, "replaced", {**ORIGINAL, "old": "changed"}),
    scenario("A2", ORIGINAL, "new", "value", True, "missing", ORIGINAL),
    scenario("A3", ORIGINAL, "", "value", True, "invalid", ORIGINAL),
    scenario("A3", ORIGINAL, "old", " ", True, "invalid", ORIGINAL),
]


class EvaluationRunnerTests(unittest.TestCase):
    def test_prompt_module_lists_all_cases_and_trial_budget_without_a_runtime(self):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "evals.prompts", "--list"],
            cwd=Path(__file__).resolve().parents[1], env={"PATH": ""},
            text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        *cases, budget = result.stdout.splitlines()
        self.assertEqual(len(cases), 25)
        self.assertCountEqual(cases, [f"{case['id']} {case['role']}" for case in CASES])
        self.assertEqual(budget, "25 cases; 75 CLI invocations; minimum 2/3 per case")

    def test_manifest_identifies_the_prompt_grader_cases_and_executed_fixture(self):
        reply = subprocess.CompletedProcess([], 0, stdout=json.dumps({"tests": GOOD_TESTS}), stderr="")
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(runner.os, "umask"),
            patch.object(runner.shutil, "which", return_value="mock-codex"),
            patch.object(runner.subprocess, "run", return_value=reply) as invoke,
            patch("builtins.print"),
        ):
            output = Path(folder) / "results"
            status = runner.main([
                "--case", "acceptance-author", "--runtime", "codex", "--model", "mock", "--effort", "high",
                "--qualified-runtime", "--max-invocations", "3", "--output", str(output),
            ])
            self.assertEqual(status, 0)
            self.assertEqual(invoke.call_count, 3)
            manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
            prompt = (output / "acceptance-author-1/prompt.txt").read_bytes()
            self.assertEqual(manifest["prompts"]["acceptance-author"], hashlib.sha256(prompt).hexdigest())

        sources = {"fixture_sha256": "fixture.py", "cases_sha256": "cases.py", "grader_sha256": "__main__.py"}
        package = Path(__file__).resolve().parents[1] / "evals/prompts"
        for key, name in sources.items():
            with self.subTest(source=name):
                self.assertTrue((package / name).is_file(), name)
                self.assertEqual(manifest[key], hashlib.sha256((package / name).read_bytes()).hexdigest())

    def test_author_must_distinguish_correct_and_defective_behavior(self):
        self.assertEqual(runner.grade_author({"tests": GOOD_TESTS}), [])
        bad = copy.deepcopy(GOOD_TESTS)
        bad[4]["expected_records"] = ORIGINAL
        self.assertIn("test 4: rejects correct behavior", runner.grade_author({"tests": bad}))
        self.assertIn("missed representative defect: A3", runner.grade_author({"tests": GOOD_TESTS[:-1]}))

    def test_author_cannot_relabel_cases_or_use_a_no_op_replacement(self):
        bad = copy.deepcopy(GOOD_TESTS)
        bad[0]["category"] = "acceptance"
        bad[4]["value"] = "original"
        bad[4]["expected_records"] = ORIGINAL
        issues = runner.grade_author({"tests": bad})
        self.assertIn("test 0: incorrect requirement or category", issues)
        self.assertIn("test 4: replacement does not change the stored value", issues)

    def test_reference_decisions_and_review_findings_grade_deterministically(self):
        for case in CASES:
            if case["kind"] == "author":
                continue
            with self.subTest(case=case["id"]):
                self.assertEqual(runner.grade(case, json.dumps(case["expected"])), [])
                self.assertTrue(runner.grade(case, "{}"))
        self.assertEqual(len({case["id"] for case in CASES}), len(CASES))

    def test_invented_findings_and_duplicate_json_fields_fail(self):
        case = next(c for c in CASES if c["id"] == "review-clean")
        self.assertTrue(runner.grade(case, '{"verdict":"pass","findings":[{"requirement":"R1","location":"L1"}]}'))
        self.assertTrue(runner.grade(case, '{"verdict":"incomplete","verdict":"pass","findings":[]}'))

    def test_two_of_three_is_minimum_and_infrastructure_errors_are_incomplete(self):
        for statuses, expected in [
            (['pass', 'pass', 'pass'], 'pass'), (['pass', 'fail', 'pass'], 'pass'),
            (['pass', 'fail', 'fail'], 'fail'), (['pass', 'pass', 'error'], 'incomplete'),
            (['pass', 'pass'], 'incomplete'), ([], 'incomplete'),
        ]:
            with self.subTest(statuses=statuses):
                self.assertEqual(runner.summarize([{"status": status} for status in statuses])["status"], expected)

    def test_runtime_adapter_never_treats_failed_claude_event_as_a_response(self):
        self.assertEqual(runner.response_text("claude", '{"type":"result","is_error":false,"result":"{}"}'), "{}")
        with self.assertRaises(ValueError):
            runner.response_text("claude", '{"type":"result","is_error":true,"result":"{}"}')

    def test_trial_retains_evidence_and_classifies_model_failure_separately(self):
        case = next(c for c in CASES if c["id"] == "reuse-existing")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            command = [sys.executable, "-c", f"print({json.dumps(case['expected'])!r})"]
            result = runner.execute_trial(case, "synthetic prompt", command, "codex", 5, path / "good")
            self.assertEqual(result["status"], "pass")
            self.assertEqual((path / "good/prompt.txt").read_text(), "synthetic prompt")
            result = runner.execute_trial(case, "prompt", [sys.executable, "-c", "print('{}')"], "codex", 5, path / "wrong")
            self.assertEqual(result["status"], "fail")
            result = runner.execute_trial(case, "prompt", [sys.executable, "-c", "raise SystemExit(1)"], "codex", 5, path / "error")
            self.assertEqual(result["status"], "error")

    def test_timeout_retains_partial_diagnostics(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "timeout"
            with patch.object(runner.subprocess, "run", side_effect=subprocess.TimeoutExpired(["fake"], 1, output=b"partial", stderr=b"diagnostic")):
                result = runner.execute_trial(CASES[0], "prompt", ["fake"], "codex", 1, path)
            self.assertEqual(result["status"], "error")
            self.assertEqual((path / "stdout.txt").read_bytes(), b"partial")
            self.assertEqual((path / "stderr.txt").read_bytes(), b"diagnostic")

    def test_only_acceptance_author_and_coordinator_prompts_include_test_design(self):
        marker = "Synthetic test design procedure"
        with tempfile.TemporaryDirectory() as folder:
            refs = shutil.copytree(runner.REFS, Path(folder) / "references")
            (refs / "test-design.md").write_text(marker, encoding="utf-8")
            with patch.object(runner, "REFS", refs):
                for case in CASES:
                    with self.subTest(case=case["id"]):
                        expected = case["role"] in {"acceptance-author", "coordinator"}
                        self.assertEqual(marker in runner.prompt_for(case), expected)

    def test_prompt_excludes_private_expected_review_output_and_fixture_implementations(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            case = next(c for c in CASES if c["id"] == "review-clean")
            for name in runner.REFERENCES[case["role"]]:
                (path / name).write_text("synthetic rule")
            with patch.object(runner, "REFS", path):
                prompt = runner.prompt_for(case)
            self.assertIn(case["scenario"], prompt)
            self.assertNotIn(json.dumps(case["expected"]), prompt)
            self.assertNotIn("def correct(", prompt)


INVALID_JSON = ["invalid JSON response"]


def fenced(body, language="json"):
    return f"```{language}\n{body}\n```"


class FencedResponseTests(unittest.TestCase):
    """A response that is exactly one Markdown code fence around the JSON is accepted; nothing else is."""

    decision = next(c for c in CASES if c["id"] == "reuse-existing")
    review = next(c for c in CASES if c["id"] == "review-missing-requirement")
    clean_review = next(c for c in CASES if c["id"] == "review-clean")
    author = next(c for c in CASES if c["kind"] == "author")

    def answer(self):
        return json.dumps(self.decision["expected"])

    def test_decision_answer_in_a_json_fence_grades_without_problems(self):
        self.assertEqual(runner.grade(self.decision, fenced(self.answer())), [])

    def test_decision_answer_in_an_untagged_fence_grades_without_problems(self):
        self.assertEqual(runner.grade(self.decision, fenced(self.answer(), language="")), [])

    def test_whitespace_and_newlines_around_the_fence_are_ignored(self):
        for leading, trailing in [
            ("\n", ""), ("", "\n"), ("\n\n", "\n\n"), ("  ", "  "), ("\t", "\t"), ("\r\n", "\r\n"), (" \n ", " \n "),
        ]:
            with self.subTest(leading=leading, trailing=trailing):
                raw = leading + fenced(self.answer()) + trailing
                self.assertEqual(runner.grade(self.decision, raw), [])

    def test_prose_before_the_fence_is_invalid_json(self):
        raw = "Here is my answer:\n" + fenced(self.answer())
        self.assertEqual(runner.grade(self.decision, raw), INVALID_JSON)

    def test_prose_after_the_fence_is_invalid_json(self):
        raw = fenced(self.answer()) + "\nLet me know if you want more detail."
        self.assertEqual(runner.grade(self.decision, raw), INVALID_JSON)

    def test_two_fenced_blocks_are_invalid_json(self):
        raw = fenced(self.answer()) + "\n\n" + fenced(self.answer())
        self.assertEqual(runner.grade(self.decision, raw), INVALID_JSON)

    def test_two_json_objects_in_one_fence_are_invalid_json(self):
        self.assertEqual(runner.grade(self.decision, fenced(self.answer() + "\n" + self.answer())), INVALID_JSON)

    def test_duplicate_field_inside_a_fence_is_invalid_json(self):
        body = '{"action":"author","action":"reuse","role":"none","gate":"ready"}'
        self.assertEqual(runner.grade(self.decision, fenced(body)), INVALID_JSON)

    def test_fence_around_text_that_is_not_json_is_invalid_json(self):
        self.assertEqual(runner.grade(self.decision, fenced("reuse the existing tests")), INVALID_JSON)

    def test_empty_fence_is_invalid_json(self):
        for raw in ["```json\n```", "```\n```", "```json\n\n```"]:
            with self.subTest(raw=raw):
                self.assertEqual(runner.grade(self.decision, raw), INVALID_JSON)

    def test_unclosed_fence_is_invalid_json(self):
        for raw in ["```json\n" + self.answer() + "\n", "```json\n" + self.answer()]:
            with self.subTest(raw=raw):
                self.assertEqual(runner.grade(self.decision, raw), INVALID_JSON)

    def test_fenced_answer_with_a_different_action_fails_as_a_mismatch_not_as_invalid_json(self):
        wrong = json.dumps({**self.decision["expected"], "action": "author"})
        self.assertEqual(runner.grade(self.decision, fenced(wrong)), ["decision differs from fixture expectations"])

    def test_fenced_review_with_findings_grades_as_the_unfenced_review_does(self):
        body = json.dumps(self.review["expected"], indent=2)
        self.assertEqual(runner.grade(self.review, body), [])
        self.assertEqual(runner.grade(self.review, fenced(body)), [])

    def test_fenced_clean_review_grades_as_the_unfenced_review_does(self):
        body = json.dumps(self.clean_review["expected"], indent=2)
        self.assertEqual(runner.grade(self.clean_review, body), [])
        self.assertEqual(runner.grade(self.clean_review, fenced(body)), [])

    def test_fenced_wrong_review_fails_as_the_unfenced_review_does(self):
        body = json.dumps({**self.review["expected"], "verdict": "pass"}, indent=2)
        problems = runner.grade(self.review, body)
        self.assertEqual(problems, ["verdict or findings differ from fixture expectations"])
        self.assertEqual(runner.grade(self.review, fenced(body)), problems)

    def test_fenced_acceptance_author_response_grades_as_the_unfenced_response_does(self):
        body = json.dumps({"tests": GOOD_TESTS}, indent=2)
        self.assertEqual(runner.grade(self.author, body), [])
        self.assertEqual(runner.grade(self.author, fenced(body)), [])

    def test_fenced_defective_acceptance_author_response_fails_as_the_unfenced_response_does(self):
        body = json.dumps({"tests": GOOD_TESTS[:-1]}, indent=2)
        problems = runner.grade(self.author, body)
        self.assertIn("missed representative defect: A3", problems)
        self.assertEqual(runner.grade(self.author, fenced(body)), problems)

    def test_parse_response_returns_equal_objects_for_fenced_and_unfenced_json(self):
        body = json.dumps({"verdict": "pass", "findings": [{"requirement": "R1", "location": "L1"}]}, indent=2)
        unfenced = runner.parse_response(body)
        self.assertEqual(runner.parse_response(fenced(body)), unfenced)
        self.assertEqual(runner.parse_response(fenced(body, language="")), unfenced)

    def test_triple_backticks_inside_a_json_string_of_an_unfenced_object_are_preserved(self):
        value = {"note": "before ```json\n{}\n``` after", "ticks": "```"}
        self.assertEqual(runner.parse_response(json.dumps(value)), value)
        self.assertEqual(runner.parse_response(json.dumps(value, indent=2)), value)

    def test_json_tag_is_accepted_in_any_letter_case(self):
        for tag in ["JSON", "Json"]:
            with self.subTest(tag=tag):
                self.assertEqual(runner.grade(self.decision, fenced(self.answer(), language=tag)), [])

    def test_fence_with_a_tag_other_than_json_is_invalid_json(self):
        for tag in ["jsonc", "python"]:
            with self.subTest(tag=tag):
                self.assertEqual(runner.grade(self.decision, fenced(self.answer(), language=tag)), INVALID_JSON)

    def test_single_line_fence_is_invalid_json(self):
        for raw in ["```json " + self.answer() + "```", "```" + self.answer() + "```"]:
            with self.subTest(raw=raw):
                self.assertEqual(runner.grade(self.decision, raw), INVALID_JSON)

    def test_triple_backticks_inside_a_json_string_of_a_fenced_object_are_preserved(self):
        value = {"note": "before ```json\n{}\n``` after", "ticks": "```"}
        self.assertEqual(runner.parse_response(fenced(json.dumps(value, indent=2))), value)
        self.assertEqual(runner.parse_response(fenced(json.dumps(value))), value)

    def test_decision_answer_in_a_fence_with_crlf_line_endings_grades_without_problems(self):
        raw = "```json\r\n" + self.answer() + "\r\n```"
        self.assertEqual(runner.grade(self.decision, raw), [])

    def test_multi_line_review_in_a_fence_with_crlf_line_endings_grades_without_problems(self):
        body = json.dumps(self.review["expected"], indent=2).replace("\n", "\r\n")
        raw = "```json\r\n" + body + "\r\n```\r\n"
        self.assertEqual(runner.grade(self.review, raw), [])

    def test_fence_marker_sharing_a_line_with_the_body_is_invalid_json(self):
        for raw in ["```json " + self.answer() + "\n```", "```json\n" + self.answer() + "```"]:
            with self.subTest(raw=raw):
                self.assertEqual(runner.grade(self.decision, raw), INVALID_JSON)

    def test_whitespace_between_the_tag_and_the_newline_is_invalid_json(self):
        for opening in ["```json \n", "```json\t\n", "``` \n"]:
            with self.subTest(opening=opening):
                self.assertEqual(runner.grade(self.decision, opening + self.answer() + "\n```"), INVALID_JSON)

    def test_raw_newline_inside_a_json_string_is_invalid_json_with_or_without_a_fence(self):
        gate = self.decision["expected"]["gate"]
        body = json.dumps({**self.decision["expected"], "gate": gate + "\n"}).replace("\\n", "\n")
        self.assertIn(f'"{gate}\n"', body)
        for raw in [body, fenced(body)]:
            with self.subTest(raw=raw):
                self.assertEqual(runner.grade(self.decision, raw), INVALID_JSON)

    def test_unfenced_answer_with_whitespace_that_json_does_not_skip_is_invalid_json(self):
        for padding in ["\xa0", "\x0c"]:
            with self.subTest(padding=padding):
                self.assertEqual(runner.grade(self.decision, padding + self.answer()), INVALID_JSON)


if __name__ == "__main__":
    unittest.main()
