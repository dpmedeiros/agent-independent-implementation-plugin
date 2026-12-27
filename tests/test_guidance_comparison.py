"""Exercise the offline comparison command without a model runtime."""

from contextlib import redirect_stderr
from io import StringIO
from itertools import product
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from evals.prompts import guidance_comparison

from guidance_history import BASELINE, use_fixture_history
from test_eval_runner import GOOD_TESTS, codex_answer


ROOT = Path(__file__).resolve().parents[1]
MODELS = ("gpt-6.3-astra", "claude-opus-5-6")


def command(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", "evals.prompts.guidance_comparison", *args],
        cwd=ROOT, text=True, capture_output=True, timeout=15,
    )


class GuidanceComparisonTest(unittest.TestCase):
    def output(self, *args):
        result = command(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def rows(self, *filters):
        return [json.loads(line) for line in self.output("--list", *filters).splitlines()]

    def test_pilot_has_each_model_and_condition_once_per_case(self):
        rows = self.rows()
        self.assertEqual(rows, self.rows("--suite", "pilot"))
        self.assertEqual({r["baseline"] for r in rows}, {BASELINE})
        self.assertEqual({r["area"] for r in rows}, {"authoring", "coding", "testing"})
        cases = {r["case"] for r in rows}
        self.assertCountEqual(
            [(r["case"], r["model"], r["condition"], r["trial"]) for r in rows],
            product(cases, MODELS, "ABC", [1]),
        )
        self.assertLess(cases, {r["case"] for r in self.rows("--suite", "full")})

    def test_filters_apply_together_and_budget_uses_selected_model(self):
        sample = self.rows("--area", "coding")[0]
        for model, cost in zip(MODELS, (0.248, 0.124)):
            with self.subTest(model=model):
                filters = ("--area", "coding", "--case", sample["case"], "--condition", "C",
                           "--model", model, "--trials", "2")
                rows = self.rows(*filters)
                self.assertCountEqual(
                    [(r["case"], r["area"], r["condition"], r["model"], r["trial"]) for r in rows],
                    [(sample["case"], "coding", "C", model, trial) for trial in (1, 2)],
                )
                budget = json.loads(self.output("--budget", *filters))
                self.assertEqual(budget["calls"], 2)
                self.assertAlmostEqual(budget["estimated_usd"], cost)

    def test_bad_selectors_do_not_produce_a_plan(self):
        for option, value in (("--suite", "other"), ("--model", "other"), ("--case", "nonexistent"),
                              ("--area", "other"), ("--condition", "D"), ("--trials", "0"), ("--trials", "-1")):
            with self.subTest(option=option, value=value):
                result = command("--list", option, value)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(result.stdout.strip())
                self.assertNotIn("Traceback", result.stderr)

    def test_ready_coding_prompt_isolates_style_from_changes_to_testing_guidance(self):
        guides = ROOT / "guides/independent-implementation"
        prompt = self.output("--case", "ready", "--condition", "B", "--prompt")
        self.assertIn((guides / "CODE_STYLE.md").read_text(encoding="utf-8").strip(), prompt)
        self.assertNotIn((guides / "code-style/testing.md").read_text(encoding="utf-8").strip(), prompt)

    def test_public_assignments_exclude_private_keys_and_fixture_code(self):
        use_fixture_history(self)
        for condition in "ABC":
            with self.subTest(condition=condition):
                prompt = self.output("--case", "acceptance-author", "--condition", condition, "--prompt")
                self.assertIn("A1", prompt)
                self.assertIn("C3", prompt)
                for private in ("def correct(", "duplicate_regression", '"rubric"', BASELINE, json.dumps(GOOD_TESTS)):
                    self.assertNotIn(private, prompt)

    def test_grader_detects_missing_invalid_value_case_even_when_other_invalid_inputs_pass(self):
        with tempfile.TemporaryDirectory() as folder:
            response = Path(folder) / "answer.json"
            for scenarios, status in ((GOOD_TESTS, "pass"), (GOOD_TESTS[:-1], "fail")):
                with self.subTest(status=status):
                    response.write_text(json.dumps({"tests": scenarios}), encoding="utf-8")
                    result = command("--case", "acceptance-author", "--grade", response)
                    self.assertEqual(result.returncode == 0, status == "pass", result.stderr)
                    self.assertEqual(json.loads(result.stdout)["status"], status)

    def test_run_requires_qualified_runtime_before_creating_results(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "results"
            args = ["guidance_comparison", "--run", "--output", str(output), "--max-invocations", "36"]
            errors = StringIO()
            with (
                patch.object(sys, "argv", args),
                patch.object(guidance_comparison, "run_trial", create=True) as provider,
                patch.object(subprocess, "Popen") as launch,
                redirect_stderr(errors),
                self.assertRaises(SystemExit) as exit_status,
            ):
                guidance_comparison.main()
            provider.assert_not_called()
            launch.assert_not_called()
            self.assertNotEqual(exit_status.exception.code, 0)
            self.assertIn("--qualified-runtime", errors.getvalue())
            self.assertFalse(output.exists())

    def test_summary_separates_groups_and_leaves_unmeasured_totals_unknown(self):
        rows = self.rows("--trials", "3")
        first = rows[0]
        keys = ("area", "model", "condition")
        metrics = dict(input_tokens=10, output_tokens=4, usd=0.25, unnecessary_calls=1, delegations=2, reverification=0)
        sample = [dict(first, trial=trial, status=status, elapsed_seconds=trial, **metrics)
                  for trial, status in enumerate(("pass", "fail", "error"), 1)]
        del sample[-1]["delegations"]
        for key in keys:
            variant = next(r for r in rows if r[key] != first[key] and all(
                r[k] == first[k] for k in keys if k != key))
            sample.append(dict(variant, status="pass", elapsed_seconds=1))

        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "results.jsonl"
            source.write_text("".join(json.dumps(r) + "\n" for r in sample), encoding="utf-8")
            groups = json.loads(self.output("--summary", source))

        self.assertEqual(len(groups), 4)
        primary = next(g for g in groups if all(g[k] == first[k] for k in keys))
        self.assertEqual([primary[k] for k in ("calls", "passed", "failed", "incomplete", "elapsed_seconds")],
                         [3, 1, 1, 1, 6])
        self.assertIsNone(primary["delegations"])
        for key, amount in metrics.items():
            if key != "delegations":
                self.assertEqual(primary[key], 3 * amount)
        for group in groups:
            if group != primary:
                self.assertEqual(group["calls"], 1)
                self.assertIsNone(group["usd"])


class RuntimeCheckpointTest(unittest.TestCase):
    observation = dict(trial=1, model=MODELS[0], effort="medium", route="codex")
    answer = json.dumps({"tests": GOOD_TESTS})

    def provider(self, command, *, stdout, **kwargs):
        stdout.write(codex_answer(self.answer).encode())
        return subprocess.CompletedProcess(command, 0)

    def run_batch(self, observations, expected_statuses, *, invalid_json=False):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "results"
        args = ["--run", "--qualified-runtime", "--output", str(folder), "--max-invocations", "2",
                "--case", "acceptance-author", "--condition", "C", "--model", MODELS[0], "--trials", "2"]
        lines = [json.dumps(record) + "\n" for record in observations]
        records = StringIO("".join(lines))
        with (
            patch.object(sys, "stdin", records),
            patch("shutil.which", return_value="/unused/codex"),
            patch("subprocess.check_output", side_effect=[".git", b"", "a" * 40]),
            patch("subprocess.run", side_effect=self.provider) as launch,
            redirect_stderr(StringIO()),
        ):
            status = guidance_comparison.main(args)
        self.assertEqual(launch.call_count, len(expected_statuses))
        self.assertEqual(status == 0, "error" not in expected_statuses and not invalid_json)
        rows = [json.loads(line) for line in (folder / "results.jsonl").read_text().splitlines()]
        self.assertEqual([row["status"] for row in rows], expected_statuses)
        for index in range(1, len(rows) + 1):
            if invalid_json:
                self.assertIn("invalid JSON response", rows[index - 1]["issues"])
            evidence = folder / str(index)
            observation = lines[index - 1] if index <= len(lines) else ""
            self.assertEqual((evidence / "observation.jsonl").read_text(), observation)
            self.assertEqual((evidence / "answer.txt").read_text(), self.answer)
            self.assertEqual((evidence / "stdout").read_text(), codex_answer(self.answer))

    def test_unconfirmed_answer_stops_before_another_call_even_after_preflight(self):
        for key, wrong in (("model", "fallback"), ("effort", "low"), ("route", "claude"), ("trial", 2)):
            missing = self.observation.copy()
            del missing[key]
            for record in (missing, {**self.observation, key: wrong}):
                with self.subTest(record=record):
                    self.run_batch([record], ["error"])
        self.run_batch([], ["error"])

    def test_only_a_new_matching_observation_qualifies_the_next_answer(self):
        self.run_batch([self.observation, self.observation], ["pass", "error"])
        self.run_batch([self.observation, dict(self.observation, trial=2)], ["pass", "pass"])

    def test_non_json_constants_stop_collection_after_the_confirmed_answer(self):
        for constant in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(constant=constant):
                self.answer = '{"tests":' + constant + '}'
                self.run_batch([self.observation], ["fail"], invalid_json=True)

    def test_valid_json_missing_a_required_case_allows_the_next_trial(self):
        self.answer = json.dumps({"tests": GOOD_TESTS[:-1]})
        self.run_batch([self.observation, dict(self.observation, trial=2)], ["fail", "fail"])
