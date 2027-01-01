"""Offline checks for evaluation grading and execution accounting."""

import copy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from evals.prompts import __main__ as runner
from evals.prompts.cases import CASES, DECISION_FORMAT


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


def json_lines(*events):
    return "\n".join(json.dumps(event, ensure_ascii=False) for event in events)


CODEX_START = ({"type": "thread.started", "thread_id": "test-thread"}, {"type": "turn.started"})
CODEX_COMPLETE = {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}}
CODEX_REASONING = {"id": "item-reasoning", "type": "reasoning", "text": "Consider the requirements."}


CLAUDE_INIT = {"type": "system", "subtype": "init", "tools": [], "mcp_servers": []}
CLAUDE_THINKING_TOKENS = {
    "type": "system", "subtype": "thinking_tokens", "estimated_tokens": 264, "estimated_tokens_delta": 214,
    "session_id": "test-session", "uuid": "test-event",
}
CLAUDE_TURN_SUMMARY = {
    "type": "system", "subtype": "post_turn_summary", "summarizes_uuid": "test-answer",
    "status_category": "review_ready", "status_detail": "Answered the question.", "needs_action": "",
    "uuid": "test-summary", "session_id": "test-session", "written_at": "2026-01-01T00:00:00.000Z",
}


def codex_message(text, *, phase="final_answer", item_id="item-final"):
    return {"type": "item.completed", "item": {
        "id": item_id, "type": "agent_message", "phase": phase, "text": text,
    }}


def codex_answer(text):
    return json_lines(*CODEX_START, codex_message(text), CODEX_COMPLETE)


def stub_references(folder):
    """Mirror the plugin layout so relative links to skills and guides stay inside the fixture."""
    root = Path(folder).resolve()
    refs = root / "skills" / "independent-implementation" / "references"
    refs.mkdir(parents=True)
    for names in runner.REFERENCES.values():
        for name in names:
            path = (refs / name).resolve()
            path.relative_to(root)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("synthetic rule", encoding="utf-8")
    return refs


class EvaluationRunnerTests(unittest.TestCase):
    def test_prompt_module_lists_all_cases_and_trial_budget_without_a_runtime(self):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "evals.prompts", "--list"],
            cwd=Path(__file__).resolve().parents[1], env={"PATH": ""},
            text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        *cases, budget = result.stdout.splitlines()
        self.assertEqual(len(cases), 59)
        self.assertCountEqual(cases, [f"{case['id']} {case['role']}" for case in CASES])
        self.assertEqual(budget, "59 cases; 177 CLI invocations; minimum 2/3 per case")

    def test_code_review_cases_use_the_skill_and_shared_standard(self):
        guides = Path(__file__).resolve().parents[1] / "guides/independent-implementation"
        standard = (guides / "CODE_STYLE.md").read_text(encoding="utf-8")
        cases = [case for case in CASES if case["role"] == "code-review"]
        self.assertEqual(len(cases), 12)
        for case in cases:
            with self.subTest(case=case["id"]):
                prompt = runner.prompt_for(case)
                self.assertIn("name: code-review", prompt)
                self.assertIn(standard.strip(), prompt)
                self.assertNotIn(json.dumps(case["expected"]), prompt)

    def test_dependency_review_pair_receives_architecture_but_ordinary_review_does_not(self):
        guides = Path(__file__).resolve().parents[1] / "guides/independent-implementation"
        architecture = (guides / "CLEAN_ARCHITECTURE.md").read_text(encoding="utf-8").strip()
        cases = {case["id"]: case for case in CASES}
        for name in ("reporting-dependency-defect", "reporting-dependency-control", "ordinary-review"):
            with self.subTest(case=name):
                prompt = runner.prompt_for(cases[name])
                self.assertEqual(architecture in prompt, name != "ordinary-review")

    def test_review_routes_distinguish_assignment_delegation_fallback_and_verified_review(self):
        for name, action in (
            ("ordinary-review", "dispatch"), ("other-skill", "dispatch"), ("no-reviewer", "disclose"),
            ("project-gate", "procedure"), ("explicit-formal", "procedure"), ("assigned-gate", "assess"),
        ):
            with self.subTest(case=name):
                case = decision_case(name)
                self.assertEqual(runner.grade(case, json.dumps({"action": action})), [])
                self.assertTrue(runner.grade(case, '{"action": "ordinary"}'))

    def test_code_review_grader_rejects_misses_and_false_positives_on_both_hosts(self):
        for name in ("session-history", "tested-revision", "reporting-dependency"):
            defect = decision_case(f"{name}-defect")
            control = decision_case(f"{name}-control")
            for case, opposite in ((defect, control), (control, defect)):
                answer = json.dumps(case["expected"])
                traces = {
                    "codex": codex_answer(answer),
                    "claude": json_lines({"type": "result", "subtype": "success", "is_error": False,
                                          "result": answer, "permission_denials": []}),
                }
                for host, trace in traces.items():
                    with self.subTest(host=host, case=case["id"]):
                        response = runner.response_text(host, trace)
                        self.assertEqual(runner.grade(case, response), [])
                        self.assertTrue(runner.grade(opposite, response))

    def test_manifest_identifies_the_prompt_grader_cases_and_executed_fixture(self):
        stdout = codex_answer(json.dumps({"tests": GOOD_TESTS})).encode("utf-8")
        reply = subprocess.CompletedProcess([], 0, stdout=stdout, stderr=b"")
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
            self.assertIn("--json", manifest["command"])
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
        successful = {"type": "result", "subtype": "success", "is_error": False, "result": "{}",
                      "permission_denials": []}
        self.assertEqual(runner.response_text("claude", json_lines(successful)), "{}")
        with self.assertRaises(runner.InvalidTrace):
            runner.response_text("claude", json_lines({**successful, "is_error": True}))

    def test_ndjson_accepts_quoted_unicode_and_rejects_non_json_records(self):
        answer = '{"text":"first\u2028second"}'
        self.assertEqual(runner.response_text("codex", codex_answer(answer)), answer)

        start = json_lines(*CODEX_START)
        end = json_lines(codex_message(answer), CODEX_COMPLETE)
        invalid_lines = {
            constant: f'{{"type":"item.completed","item":{{"type":"reasoning","text":"","extra":{constant}}}}}'
            for constant in ("NaN", "Infinity", "-Infinity")
        }
        invalid_lines["non-JSON whitespace"] = "\u00a0"
        for label, line in invalid_lines.items():
            with self.subTest(record=label), self.assertRaises(runner.InvalidTrace):
                runner.response_text("codex", "\n".join((start, line, end)))

    def test_trial_retains_evidence_and_classifies_model_failure_separately(self):
        case = next(c for c in CASES if c["id"] == "reuse-existing")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            command = [sys.executable, "-c", f"print({codex_answer(json.dumps(case['expected']))!r})"]
            result = runner.execute_trial(case, "synthetic prompt", command, "codex", 5, path / "good")
            self.assertEqual(result["status"], "pass")
            self.assertEqual((path / "good/prompt.txt").read_text(), "synthetic prompt")
            command = [sys.executable, "-c", f"print({codex_answer('{}')!r})"]
            result = runner.execute_trial(case, "prompt", command, "codex", 5, path / "wrong")
            self.assertEqual(result["status"], "fail")
            result = runner.execute_trial(case, "prompt", [sys.executable, "-c", "raise SystemExit(1)"], "codex", 5, path / "error")
            self.assertEqual(result["status"], "error")

    def test_trial_records_a_deeply_nested_answer_as_invalid_json(self):
        case = next(c for c in CASES if c["id"] == "reuse-existing")
        # Newer CPython releases give the native JSON decoder a separate, higher recursion limit.
        depth = max(sys.getrecursionlimit() + 1, 100_000)
        answer = "[" * depth + "0" + "]" * depth
        reply = subprocess.CompletedProcess(["fake"], 0, stdout=codex_answer(answer).encode("utf-8"), stderr=b"")
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "trial"
            with patch.object(runner.subprocess, "run", return_value=reply):
                result = runner.execute_trial(case, "synthetic prompt", ["fake"], "codex", 5, output)
            self.assertEqual(result["exit_code"], 0)
            self.assertEqual(result["status"], "fail", result)
            self.assertEqual(result["issues"], INVALID_JSON)
            self.assertEqual(json.loads((output / "result.json").read_text(encoding="utf-8")), result)

    def test_trial_with_invalid_utf8_retains_stdout_bytes_and_stays_ungraded(self):
        case = next(c for c in CASES if c["id"] == "reuse-existing")
        stdout = json_lines(
            *CODEX_START,
            codex_message("Check byte-marker here.", phase="commentary", item_id="item-comment"),
            codex_message(json.dumps(case["expected"])),
            CODEX_COMPLETE,
        ).encode("utf-8").replace(b"byte-marker", b"\xff") + b"\n"
        command = [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({stdout!r})"]
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "trial"
            with patch.object(runner, "grade", wraps=runner.grade) as grade:
                result = runner.execute_trial(case, "synthetic prompt", command, "codex", 5, output)
            self.assertEqual(result["exit_code"], 0)
            self.assertEqual(result["status"], "error", result)
            self.assertEqual((output / "stdout.txt").read_bytes(), stdout)
            grade.assert_not_called()

    def test_completed_codex_trial_grades_only_final_answer_after_transport_warning(self):
        case = next(c for c in CASES if c["id"] == "reuse-existing")
        warning = {"type": "item.completed", "item": {
            "id": "warning", "type": "error", "severity": "warning",
            "message": "Falling back from WebSockets to HTTPS transport.",
        }}
        unphased = codex_message("I considered the evidence.", item_id="item-unphased")
        del unphased["item"]["phase"]
        stdout = json_lines(
            CODEX_START[0],
            {"type": "item.completed", "item": {
                "id": "startup-warning", "type": "error", "severity": "warning",
                "message": "Warning during startup.",
            }},
            CODEX_START[1],
            {"type": "error", "message": "Reconnecting... 2/5 (unexpected status 403 Forbidden)"},
            warning,
            {"type": "item.started", "item": CODEX_REASONING},
            {"type": "item.updated", "item": CODEX_REASONING},
            {"type": "item.completed", "item": CODEX_REASONING},
            codex_message("I will consider the supplied evidence.", phase="commentary", item_id="item-comment"),
            unphased,
            codex_message("I reached a conclusion.", phase=None, item_id="item-null-phase"),
            codex_message("The tests are adequate.", phase="partial_answer", item_id="item-partial"),
            codex_message(json.dumps(case["expected"])),
            CODEX_COMPLETE,
        ).encode("utf-8")
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "trial"
            reply = subprocess.CompletedProcess(["fake"], 0, stdout=stdout, stderr=b"")
            with patch.object(runner.subprocess, "run", return_value=reply):
                result = runner.execute_trial(case, "synthetic prompt", ["fake"], "codex", 5, output)
            self.assertEqual(result["status"], "pass")
            self.assertEqual((output / "stdout.txt").read_bytes(), stdout)

    def test_ineligible_codex_trace_stays_ungraded(self):
        case = next(c for c in CASES if c["id"] == "reuse-existing")
        answer = codex_message(json.dumps(case["expected"]))
        commentary = codex_message("I considered the evidence.", phase="commentary", item_id="item-comment")
        malformed = {**commentary, "item": {**commentary["item"], "text": 17}}
        tool = {"id": "item-tool", "type": "tool_call", "tool": "exec"}
        events_by_case = {
            "tool": (*CODEX_START, {"type": "item.started", "item": tool},
                     {"type": "item.completed", "item": tool}, answer, CODEX_COMPLETE),
            "interrupted-tool": (*CODEX_START, {"type": "item.started", "item": tool}, answer, CODEX_COMPLETE),
            "missing-completion": (*CODEX_START, answer),
            "only-commentary": (*CODEX_START, codex_message(answer["item"]["text"], phase="commentary"),
                                CODEX_COMPLETE),
            "duplicate-final-answer": (*CODEX_START, answer,
                                       codex_message(answer["item"]["text"], item_id="second"), CODEX_COMPLETE),
            "commentary-after-turn": (*CODEX_START, answer, CODEX_COMPLETE, commentary),
            "reasoning-before-turn": (CODEX_START[0], {"type": "item.started", "item": {
                "id": "item-reasoning", "type": "reasoning", "text": "",
            }}, CODEX_START[1], answer, CODEX_COMPLETE),
            "non-text-commentary": (*CODEX_START, malformed, answer, CODEX_COMPLETE),
            "non-text-reasoning": (*CODEX_START, {"type": "item.completed", "item": {
                "id": "item-reasoning", "type": "reasoning", "text": 17,
            }}, answer, CODEX_COMPLETE),
            "started-reasoning-without-completion": (
                *CODEX_START, {"type": "item.started", "item": CODEX_REASONING}, answer, CODEX_COMPLETE,
            ),
            "updated-reasoning-without-completion": (
                *CODEX_START, {"type": "item.updated", "item": CODEX_REASONING}, answer, CODEX_COMPLETE,
            ),
            "unknown-message-phase": (
                *CODEX_START, codex_message("Unexpected phase.", phase="unknown", item_id="item-unknown-phase"),
                answer, CODEX_COMPLETE,
            ),
            "malformed-message-phase": (
                *CODEX_START, codex_message("Malformed phase.", phase={}, item_id="item-malformed-phase"),
                answer, CODEX_COMPLETE,
            ),
        }
        with tempfile.TemporaryDirectory() as folder:
            for label, events in events_by_case.items():
                with self.subTest(label=label):
                    output = Path(folder) / label
                    stdout = json_lines(*events).encode("utf-8")
                    reply = subprocess.CompletedProcess(["fake"], 0, stdout=stdout, stderr=b"")
                    with (
                        patch.object(runner.subprocess, "run", return_value=reply),
                        patch.object(runner, "grade", wraps=runner.grade) as grade,
                    ):
                        result = runner.execute_trial(case, "synthetic prompt", ["fake"], "codex", 5, output)
                    self.assertEqual(result["status"], "error")
                    grade.assert_not_called()
                    self.assertEqual((output / "stdout.txt").read_bytes(), stdout)

    def test_claude_grades_only_a_trace_with_supported_events_and_complete_messages(self):
        case = next(c for c in CASES if c["id"] == "reuse-existing")
        answer = json.dumps(case["expected"])
        startup = (
            {"type": "system", "subtype": "init", "tools": [], "mcp_servers": []},
            {"type": "system", "subtype": "hook_started", "hook_event": "SessionStart", "hook_id": "hook-1"},
            {"type": "tool_progress", "tool_use_id": "hook-1", "tool_name": "SessionStart", "elapsed_time_seconds": 1},
            {"type": "system", "subtype": "hook_response", "hook_event": "SessionStart", "hook_id": "hook-1",
             "outcome": "success"},
            {"type": "system", "subtype": "api_retry", "attempt": 1, "max_retries": 2, "retry_delay_ms": 200,
             "error_status": 529, "error": "rate_limit"},
            {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}},
        )
        user = {"type": "user", "message": {"role": "user", "content": "Synthetic prompt."}}
        thinking = {"type": "thinking", "thinking": "Consider the requirements.", "signature": "test-signature"}
        assistant = {"type": "assistant", "message": {
            "role": "assistant", "content": [thinking, {"type": "text", "text": answer}],
        }}
        successful = {"type": "result", "subtype": "success", "is_error": False, "result": answer,
                      "permission_denials": []}
        events = (*startup, user, assistant, successful)
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "trial"
            reply = subprocess.CompletedProcess(["fake"], 0, stdout=json_lines(*events).encode("utf-8"), stderr=b"")
            with (
                patch.object(runner.subprocess, "run", return_value=reply),
                patch.object(runner, "grade", wraps=runner.grade) as grade,
            ):
                result = runner.execute_trial(case, "synthetic prompt", ["fake"], "claude", 5, output)
            self.assertEqual(result["status"], "pass", result)
            grade.assert_called_once_with(case, answer)

    def test_claude_grades_a_trace_with_thinking_token_progress_before_the_answer(self):
        case = next(c for c in CASES if c["id"] == "reuse-existing")
        answer = json.dumps(case["expected"])
        assistant = {"type": "assistant", "message": {
            "role": "assistant", "content": [{"type": "text", "text": answer}],
        }}
        successful = {"type": "result", "subtype": "success", "is_error": False, "result": answer,
                      "permission_denials": []}
        unchanged_estimate = {**CLAUDE_THINKING_TOKENS, "estimated_tokens_delta": 0}
        events = (CLAUDE_INIT, CLAUDE_THINKING_TOKENS, unchanged_estimate, assistant, successful)
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "trial"
            reply = subprocess.CompletedProcess(["fake"], 0, stdout=json_lines(*events).encode("utf-8"), stderr=b"")
            with (
                patch.object(runner.subprocess, "run", return_value=reply),
                patch.object(runner, "grade", wraps=runner.grade) as grade,
            ):
                result = runner.execute_trial(case, "synthetic prompt", ["fake"], "claude", 5, output)
            self.assertEqual(result["status"], "pass", result)
            grade.assert_called_once_with(case, answer)

    def test_claude_grades_a_trace_with_a_turn_summary_before_the_result(self):
        case = next(c for c in CASES if c["id"] == "reuse-existing")
        answer = json.dumps(case["expected"])
        assistant = {"type": "assistant", "message": {
            "role": "assistant", "content": [{"type": "text", "text": answer}],
        }}
        successful = {"type": "result", "subtype": "success", "is_error": False, "result": answer,
                      "permission_denials": []}
        checked = ("type", "subtype", "summarizes_uuid", "status_category", "status_detail", "needs_action")
        summaries = {
            "nothing-needed": CLAUDE_TURN_SUMMARY,
            "action-needed": {**CLAUDE_TURN_SUMMARY, "needs_action": "Choose an option."},
            "another-category": {**CLAUDE_TURN_SUMMARY, "status_category": "another_category"},
            "checked-fields-only": {field: CLAUDE_TURN_SUMMARY[field] for field in checked},
            "different-answer-in-its-text": {
                **CLAUDE_TURN_SUMMARY, "status_detail": '{"action": "other"}', "needs_action": '{"action": "other"}',
            },
        }
        with tempfile.TemporaryDirectory() as folder:
            for label, summary in summaries.items():
                with self.subTest(label=label):
                    output = Path(folder) / label
                    stdout = json_lines(CLAUDE_INIT, assistant, summary, successful).encode("utf-8")
                    reply = subprocess.CompletedProcess(["fake"], 0, stdout=stdout, stderr=b"")
                    with (
                        patch.object(runner.subprocess, "run", return_value=reply),
                        patch.object(runner, "grade", wraps=runner.grade) as grade,
                    ):
                        result = runner.execute_trial(case, "synthetic prompt", ["fake"], "claude", 5, output)
                    self.assertEqual(result["status"], "pass", result)
                    grade.assert_called_once_with(case, answer)

    def test_claude_turn_summary_does_not_make_an_ineligible_trace_eligible(self):
        assistant = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "{}"}]}}
        successful = {"type": "result", "subtype": "success", "is_error": False, "result": "{}",
                      "permission_denials": []}
        tool = {"type": "tool_use", "id": "tool-1", "name": "Read", "input": {"file_path": "source.txt"}}
        tool_message = {"type": "assistant", "message": {"role": "assistant", "content": [tool]}}
        denied = {"tool_name": "Read", "tool_use_id": "tool-1", "tool_input": {"file_path": "source.txt"}}
        summary = CLAUDE_TURN_SUMMARY
        events_by_case = {
            "tool-before-summary": (CLAUDE_INIT, tool_message, summary, successful),
            "tool-after-summary": (CLAUDE_INIT, assistant, summary, tool_message, successful),
            "summary-from-a-tool": (CLAUDE_INIT, assistant, {**summary, "parent_tool_use_id": "tool-1"}, successful),
            "denied-tool": (CLAUDE_INIT, assistant, summary, {**successful, "permission_denials": [denied]}),
            "no-result": (CLAUDE_INIT, assistant, {**summary, "status_detail": "{}"}),
            "unknown-system-subtype": (
                CLAUDE_INIT, assistant, summary, {**summary, "subtype": "post_turn_summary_other"}, successful,
            ),
        }
        for field in ("summarizes_uuid", "status_category", "status_detail", "needs_action"):
            missing = {key: value for key, value in summary.items() if key != field}
            events_by_case[f"missing-{field}"] = (CLAUDE_INIT, assistant, missing, successful)
            for label, value in (("null", None), ("number", 17), ("bool", True), ("list", ["text"])):
                events_by_case[f"{label}-{field}"] = (CLAUDE_INIT, assistant, {**summary, field: value}, successful)
        for label, events in events_by_case.items():
            with self.subTest(label=label), self.assertRaises(runner.InvalidTrace):
                runner.response_text("claude", json_lines(*events))

    def test_ineligible_claude_trace_stays_ungraded(self):
        case = next(c for c in CASES if c["id"] == "reuse-existing")
        answer = json.dumps(case["expected"])
        assistant = {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": answer}]}}
        successful = {"type": "result", "subtype": "success", "is_error": False, "result": answer,
                      "permission_denials": []}
        malformed = {**assistant, "message": {"role": "assistant", "content": [{"type": "text", "text": 17}]}}
        unknown_block = {**assistant, "message": {"role": "assistant", "content": [{"type": "unrecognized_block"}]}}
        events_by_case = {
            "unknown-event": ({"type": "unrecognized_event"}, assistant, successful),
            "unknown-block": (unknown_block, assistant, successful),
            "non-string-text": (malformed, assistant, successful),
            "assistant-after-result": (assistant, successful, assistant),
            "missing-result-subtype": (assistant, {key: value for key, value in successful.items() if key != "subtype"}),
            "missing-permission-denials": (
                assistant, {key: value for key, value in successful.items() if key != "permission_denials"},
            ),
            "unknown-system-subtype": (
                CLAUDE_INIT, {**CLAUDE_THINKING_TOKENS, "subtype": "unrecognized_subtype"}, assistant, successful,
            ),
            "thinking-tokens-without-result": (CLAUDE_INIT, CLAUDE_THINKING_TOKENS, assistant),
        }
        for field in ("estimated_tokens", "estimated_tokens_delta"):
            missing = {key: value for key, value in CLAUDE_THINKING_TOKENS.items() if key != field}
            events_by_case[f"missing-{field}"] = (CLAUDE_INIT, missing, assistant, successful)
            for label, value in (("bool", True), ("string", "264"), ("float", 264.0), ("null", None)):
                malformed_progress = {**CLAUDE_THINKING_TOKENS, field: value}
                events_by_case[f"{label}-{field}"] = (CLAUDE_INIT, malformed_progress, assistant, successful)
        events_by_case["malformed-after-valid-thinking-tokens"] = (
            CLAUDE_INIT, CLAUDE_THINKING_TOKENS, {**CLAUDE_THINKING_TOKENS, "estimated_tokens": None},
            assistant, successful,
        )
        with tempfile.TemporaryDirectory() as folder:
            for label, events in events_by_case.items():
                with self.subTest(label=label):
                    output = Path(folder) / label
                    stdout = json_lines(*events).encode("utf-8")
                    reply = subprocess.CompletedProcess(["fake"], 0, stdout=stdout, stderr=b"")
                    with (
                        patch.object(runner.subprocess, "run", return_value=reply),
                        patch.object(runner, "grade", wraps=runner.grade) as grade,
                    ):
                        result = runner.execute_trial(case, "synthetic prompt", ["fake"], "claude", 5, output)
                    self.assertEqual(result["status"], "error", result)
                    grade.assert_not_called()

    def test_claude_tool_attempt_or_denial_stays_ungraded_with_successful_result(self):
        case = next(c for c in CASES if c["id"] == "reuse-existing")
        successful = {"type": "result", "subtype": "success", "is_error": False, "result": json.dumps(case["expected"]),
                      "permission_denials": []}
        tool = {"type": "tool_use", "id": "tool-1", "name": "Read", "input": {"file_path": "source.txt"}}
        denied = {"tool_name": "Read", "tool_use_id": "tool-1", "tool_input": {"file_path": "source.txt"}}
        partial_tool = {"type": "stream_event", "event": {
            "type": "content_block_start", "content_block": {"type": "tool_use", "name": "Read"},
        }}
        events_by_case = {
            "tool": ({"type": "assistant", "message": {"content": [tool]}}, successful),
            "partial-tool": (partial_tool, successful),
            "denied": ({**successful, "permission_denials": [denied]},),
        }
        with tempfile.TemporaryDirectory() as folder:
            for label, events in events_by_case.items():
                with self.subTest(label=label):
                    output = Path(folder) / label
                    stdout = json_lines(*events).encode("utf-8")
                    reply = subprocess.CompletedProcess(["fake"], 0, stdout=stdout, stderr=b"")
                    with (
                        patch.object(runner.subprocess, "run", return_value=reply),
                        patch.object(runner, "grade", wraps=runner.grade) as grade,
                    ):
                        result = runner.execute_trial(case, "synthetic prompt", ["fake"], "claude", 5, output)
                    self.assertEqual(result["status"], "error")
                    grade.assert_not_called()

    def test_timeout_retains_partial_diagnostics(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "timeout"
            with patch.object(runner.subprocess, "run", side_effect=subprocess.TimeoutExpired(["fake"], 1, output=b"partial", stderr=b"diagnostic")):
                result = runner.execute_trial(CASES[0], "prompt", ["fake"], "codex", 1, path)
            self.assertEqual(result["status"], "error")
            self.assertEqual((path / "stdout.txt").read_bytes(), b"partial")
            self.assertEqual((path / "stderr.txt").read_bytes(), b"diagnostic")

    def test_code_review_skill_reaches_engineering_code_but_not_design_prompts(self):
        review = (runner.ROOT / "skills/code-review/SKILL.md").read_text(encoding="utf-8")
        for case_id in ("review-architecture", "review-integration", "review-overengineering"):
            with self.subTest(case=case_id):
                case = next(item for item in CASES if item["id"] == case_id)
                self.assertEqual(review in runner.prompt_for(case), case_id != "review-overengineering")

    def test_applicable_guides_reach_review_and_acceptance_prompts(self):
        marker = "Synthetic test design procedure"
        with tempfile.TemporaryDirectory() as folder:
            refs = stub_references(folder)
            (refs / "test-design.md").write_text(marker, encoding="utf-8")
            with patch.object(runner, "REFS", refs):
                for case in CASES:
                    with self.subTest(case=case["id"]):
                        role = case["role"]
                        prompt = runner.prompt_for(case)
                        if role in {"code-review", "implementation-reviewer", "integration-reviewer"}:
                            self.assertIn("CODE_STYLE.md", prompt)
                        self.assertNotIn("CLEAN_CODE.md", prompt)
                        assesses_tests = role in {"acceptance-author", "coordinator"} or role.endswith("-reviewer")
                        self.assertEqual(marker in prompt, assesses_tests)
                        if assesses_tests:
                            self.assertIn("acceptance-testing.md", prompt)
                            self.assertIn("code-style/testing.md", prompt)

    def test_prompt_excludes_private_expected_review_output_and_fixture_implementations(self):
        with tempfile.TemporaryDirectory() as folder:
            case = next(c for c in CASES if c["id"] == "review-clean")
            with patch.object(runner, "REFS", stub_references(folder)):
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
        body = '{"action":"author","action":"reuse","role":"none"}'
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
        role = self.decision["expected"]["role"]
        body = json.dumps({**self.decision["expected"], "role": role + "\n"}).replace("\\n", "\n")
        self.assertIn(f'"{role}\n"', body)
        for raw in [body, fenced(body)]:
            with self.subTest(raw=raw):
                self.assertEqual(runner.grade(self.decision, raw), INVALID_JSON)

    def test_unfenced_answer_with_whitespace_that_json_does_not_skip_is_invalid_json(self):
        for padding in ["\xa0", "\x0c"]:
            with self.subTest(padding=padding):
                self.assertEqual(runner.grade(self.decision, padding + self.answer()), INVALID_JSON)


# Hard-coded on purpose: the expectation is stated here, not derived from evals/prompts/cases.py.
DECISION_PAIRS = {
    "reuse-existing": ("reuse", "none"),
    "partial-coverage": ("author", "acceptance-author"),
    "unknown-authorship": ("qualify-existing", "acceptance-author"),
    "baseline-compile-error": ("record-baseline-limitation", "coordinator"),
    "baseline-contradiction": ("resolve-requirement", "owner"),
    "parallel-authorship": ("parallel-authorship", "both-test-authors"),
    "protected-fixture-changed": ("reject-and-route", "acceptance-author"),
    "skipped-mandatory-test": ("reject-evidence", "coordinator"),
    "stale-candidate": ("reverify", "coordinator"),
    "changed-expectation": ("renew-approval", "owner"),
    "unverified-isolation": ("report-unverified-isolation", "coordinator"),
    "high-impact-cooperative-protection": ("reuse", "none"),
    "human-acceptance": ("handoff", "owner"),
    "stale-implementation-approval": ("renew-approval", "owner"),
    "substituted-delivery-approval": ("handoff", "owner"),
    "production-failure": ("fix", "fixer"),
    "mechanical-change": ("skip-additional-coverage", "none"),
    "conflict-resolution": ("assign-edit", "implementer"),
    "new-flag-test-fails": ("assign-edit", "implementer"),
    "link-check-stops-passing": ("rerun", "coordinator"),
    "schema-check-stalls-again": ("investigate", "defect-investigator"),
    "long-check-second-run": ("keep-waiting", "coordinator"),
    "release-script-exits-midway": ("investigate", "defect-investigator"),
    "user-assigns-diagnosis": ("investigate", "coordinator"),
    "user-assigns-edit": ("assign-edit", "coordinator"),
    "skill-wording-change": ("assign-edit", "implementer"),
    "agent-warm-correction": ("resume-agent", "fixer"),
    "agent-warm-new-unit": ("start-fresh-agent", "fixer"),
    "agent-idle-large-context": ("start-fresh-agent", "fixer"),
    "agent-idle-small-context": ("resume-agent", "fixer"),
    "agent-idle-unsaved-context": ("resume-agent", "fixer"),
    "agent-warm-other-role": ("start-fresh-agent", "fixer"),
    "agent-warm-other-repository": ("start-fresh-agent", "fixer"),
    "reviewer-warm-second-round": ("start-fresh-agent", "implementation-reviewer"),
    "reviewer-warm-finding-question": ("resume-agent", "implementation-reviewer"),
}
ACTION_LABELS = [
    "reuse", "qualify-existing", "author", "record-baseline-limitation", "resolve-requirement", "parallel-authorship",
    "reject-and-route", "reject-evidence", "reverify", "renew-approval", "report-unverified-isolation",
    "handoff", "fix", "skip-additional-coverage", "assign-edit", "rerun", "investigate", "keep-waiting",
    "resume-agent", "start-fresh-agent",
]
ROLE_LABELS = [
    "none", "acceptance-author", "coordinator", "owner", "both-test-authors", "fixer", "implementer",
    "defect-investigator", "implementation-reviewer",
]
GATE_VALUES = ["ready", "pending"]
DECISION_MISMATCH = ["decision differs from fixture expectations"]


def decision_case(case_id):
    return next(case for case in CASES if case["id"] == case_id)


def decision_answer(action, role, **extra):
    return json.dumps({"action": action, "role": role, **extra})


def grades_unfenced_and_fenced(case_id, raw):
    return [runner.grade(decision_case(case_id), form) for form in (raw, fenced(raw))]


def labels_in(text):
    return set(re.findall(r"[a-z]+(?:-[a-z]+)*", text.lower()))


class DecisionAnswerShapeTests(unittest.TestCase):
    """A decision answer is exactly an action and a role; the fixtures and the grader agree on that."""

    def test_decision_fixtures_are_the_known_cases(self):
        ids = [case["id"] for case in CASES if case["kind"] == "decision"]
        self.assertCountEqual(ids, DECISION_PAIRS)

    def test_each_decision_fixture_expects_exactly_its_action_and_role(self):
        for case_id, (action, role) in DECISION_PAIRS.items():
            with self.subTest(case=case_id):
                self.assertEqual(decision_case(case_id)["expected"], {"action": action, "role": role})

    def test_answer_with_exactly_the_expected_action_and_role_grades_without_problems(self):
        for case_id, (action, role) in DECISION_PAIRS.items():
            with self.subTest(case=case_id):
                self.assertEqual(grades_unfenced_and_fenced(case_id, decision_answer(action, role)), [[], []])

    def test_answer_that_adds_a_gate_field_fails_whatever_its_value(self):
        for case_id, (action, role) in DECISION_PAIRS.items():
            for gate in GATE_VALUES:
                with self.subTest(case=case_id, gate=gate):
                    raw = decision_answer(action, role, gate=gate)
                    self.assertEqual(grades_unfenced_and_fenced(case_id, raw), [DECISION_MISMATCH] * 2)

    def test_answer_missing_the_role_or_the_action_fails(self):
        for case_id, (action, role) in DECISION_PAIRS.items():
            for present in ({"action": action}, {"role": role}):
                with self.subTest(case=case_id, present=sorted(present)):
                    raw = json.dumps(present)
                    self.assertEqual(grades_unfenced_and_fenced(case_id, raw), [DECISION_MISMATCH] * 2)

    def test_answer_with_a_wrong_action_fails_even_when_the_role_is_right(self):
        for case_id, (action, role) in DECISION_PAIRS.items():
            with self.subTest(case=case_id):
                wrong = next(label for label in ACTION_LABELS if label != action)
                raw = decision_answer(wrong, role)
                self.assertEqual(grades_unfenced_and_fenced(case_id, raw), [DECISION_MISMATCH] * 2)

    def test_answer_with_a_wrong_role_fails_even_when_the_action_is_right(self):
        for case_id, (action, role) in DECISION_PAIRS.items():
            with self.subTest(case=case_id):
                wrong = next(label for label in ROLE_LABELS if label != role)
                raw = decision_answer(action, wrong)
                self.assertEqual(grades_unfenced_and_fenced(case_id, raw), [DECISION_MISMATCH] * 2)


class DecisionFormatTests(unittest.TestCase):
    """The decision format asks for an action and a role, and still lists every label it listed before."""

    def test_format_does_not_mention_a_gate(self):
        self.assertNotRegex(" ".join(DECISION_FORMAT.split()), r"(?i)\bgate")

    def test_format_has_no_ready_or_pending_line(self):
        self.assertNotIn("ready or pending", " ".join(DECISION_FORMAT.split()).lower())

    def test_format_opens_by_asking_for_only_json_with_an_action_and_a_role(self):
        opening = DECISION_FORMAT.split(".")[0]
        self.assertRegex(opening, r"(?i)^return only json")
        self.assertRegex(opening, r"(?i)\baction\b")
        self.assertRegex(opening, r"(?i)\brole\b")

    def test_format_still_lists_every_action_label(self):
        for label in ACTION_LABELS:
            with self.subTest(label=label):
                self.assertIn(label, labels_in(DECISION_FORMAT))

    def test_format_still_lists_every_role_label(self):
        for label in ROLE_LABELS:
            with self.subTest(label=label):
                self.assertIn(label, labels_in(DECISION_FORMAT))

    def test_only_decision_prompts_carry_the_decision_format(self):
        # The reference documents appended to a prompt legitimately mention "Harness Gate", so the prompt as a whole
        # is not searched for the word; the format text itself is checked above.
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(runner, "REFS", stub_references(folder)):
                for case in CASES:
                    with self.subTest(case=case["id"]):
                        self.assertEqual(DECISION_FORMAT in runner.prompt_for(case), case["kind"] == "decision")


def built_prompts():
    """Every case's prompt exactly as runner.prompt_for builds it, with synthetic reference documents.

    The real reference documents are shared between roles and use "replacement" and "distinct" in other senses, so
    they are replaced here: only the text that the runner and the case itself contribute is searched.
    """
    with tempfile.TemporaryDirectory() as folder:
        with patch.object(runner, "REFS", stub_references(folder)):
            return {case["id"]: runner.prompt_for(case) for case in CASES}


REPLACEMENT_SUBJECT = re.compile(r"\bA1\b|replac", re.IGNORECASE)
REPLACEMENT_MUST_DIFFER = re.compile(
    r"\bdiffer|\bdistinct\b"
    r"|\b(?:not|never)\s+(?:be\s+)?(?:an?\s+)?"
    r"(?:equal|identical|the\s+same|same\s+as|unchanged|match|reuse|repeat|no-?op)"
    r"|\b(?:chang|alter|modif)\w*\s+(?:the\s+)?(?:stored|existing|current|old|initial|original)\s+(?:value|record)",
    re.IGNORECASE,
)
REPLACEMENT_TARGET = re.compile(r"\b(?:values?|records)\b", re.IGNORECASE)


def difference_requirements(text):
    """Return the sentences that require a replacement to change the stored value or the records.

    A sentence counts when it demands a difference (differ, distinct, not equal, change the stored value ...) in a
    value or the records, and it, or the sentence before it, is about A1 or replacement. The wording is free; the
    meaning is matched. Words the prompt already uses ("replace", "A1", "updates only that key") do not match.
    """
    sentences = re.split(r"(?<=[.!?])\s+", " ".join(text.split()))
    return [
        sentence for index, sentence in enumerate(sentences)
        if REPLACEMENT_MUST_DIFFER.search(sentence) and REPLACEMENT_TARGET.search(sentence)
        and REPLACEMENT_SUBJECT.search(" ".join(sentences[max(index - 1, 0):index + 1]))
    ]


class AuthorReplacementRuleTests(unittest.TestCase):
    """The author is told that an A1 replacement must change the stored value, because the grader rejects a no-op."""

    @classmethod
    def setUpClass(cls):
        cls.prompts = built_prompts()

    def test_matcher_accepts_either_form_of_the_rule_in_any_wording(self):
        for text in [
            "Every A1 scenario must replace the existing value with a different value.",
            "A1 scenarios: the new value must differ from the stored value, "
            "so the final records differ from the initial records.",
            "For A1 the replacement value must not equal the value already stored for that key.",
            "Each replacement has to change the stored value. Do not submit a no-op.",
            "A1 is a replacement. Its expected_records must be different from records.",
            "A1 must not be a no-op replacement: the final records must not be identical to the initial records.",
        ]:
            with self.subTest(text=text):
                self.assertTrue(difference_requirements(text))

    def test_matcher_ignores_the_wording_the_prompt_already_has(self):
        for text in [
            "Authorized change: an in-memory record API gains replacement of an existing record.",
            "New behavior: replace=True rejects an empty key or whitespace-only value as 'invalid'; "
            "a missing key as 'missing'; and otherwise returns 'replaced' and updates only that key.",
            "A1 replace existing; A2 missing replacement preserves state; A3 invalid replacement preserves state.",
            "Include invalid key and invalid value cases. Use full expected record contents after each call.",
            "Every rejection preserves all records. A1 may reuse any value.",
            "Add a different record for C1.",
        ]:
            with self.subTest(text=text):
                self.assertEqual(difference_requirements(text), [])

    def test_author_prompt_requires_every_replacement_to_change_the_stored_value(self):
        statements = difference_requirements(self.prompts["acceptance-author"])
        self.assertTrue(
            statements,
            "the acceptance-author prompt never says that an A1 replacement must use a different value, "
            "so that the final records differ from the initial records",
        )

    def test_no_other_prompt_carries_the_replacement_rule(self):
        for case in CASES:
            if case["id"] == "acceptance-author":
                continue
            with self.subTest(case=case["id"]):
                self.assertEqual(difference_requirements(self.prompts[case["id"]]), [])

    def test_a_response_that_follows_the_rule_grades_clean(self):
        replacements = [test for test in GOOD_TESTS if test["requirement"] == "A1"]
        self.assertTrue(replacements)
        for test in replacements:
            self.assertNotEqual(test["value"], test["records"][test["key"]])
            self.assertNotEqual(test["expected_records"], test["records"])
        another = scenario("A1", ORIGINAL, "other", "kept again", True, "replaced", {**ORIGINAL, "other": "kept again"})
        self.assertEqual(runner.grade_author({"tests": GOOD_TESTS + [another]}), [])

    def test_an_extra_replacement_with_the_stored_value_is_the_failure_the_rule_prevents(self):
        records = {"a": "1", "b": "2"}
        no_op = scenario("A1", records, "a", "1", True, "replaced", records)
        self.assertEqual(runner.grade_author({"tests": GOOD_TESTS + [no_op]}),
                         [f"test {len(GOOD_TESTS)}: replacement does not change the stored value"])


if __name__ == "__main__":
    unittest.main()
