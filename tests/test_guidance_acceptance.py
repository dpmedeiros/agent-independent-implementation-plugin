"""Offline acceptance through exported assignments, Claude hook events and the comparison CLI."""

from itertools import product
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import gate_test_support as support
from guidance_history import use_fixture_history


ROOT = Path(__file__).resolve().parents[1]
GUIDES = Path("guides/independent-implementation")
STYLE = GUIDES / "CODE_STYLE.md"
TESTING = GUIDES / "code-style/testing.md"
DESIGN = Path("skills/independent-implementation/references/test-design.md")
MODELS = ("gpt-6.3-astra", "claude-opus-5-6")


def command(module, *args):
    return subprocess.run(
        [sys.executable, "-B", "-m", module, *args], cwd=ROOT, capture_output=True, text=True, timeout=15
    )


class ExportedGuidance(unittest.TestCase):
    def prepare(self, role, host, plugin=ROOT):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        work = Path(directory.name) / "work"
        result = command(
            "evals", "prepare", role, work, work.parent / "private", "--plugin", plugin,
            "--host", host, "--model", "offline", "--effort", "high",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return work, json.loads(result.stdout)

    def test_isolated_assignments_name_and_supply_the_selected_revision_guides(self):
        required = {
            "test-writer": (DESIGN, STYLE, TESTING),
            "implementer": (STYLE,),
            "fixer": (STYLE,),
            "implementation-tests": (DESIGN,),
        }
        for host, case in product(("codex", "claude"), required):
            with self.subTest(host=host, case=case):
                work, _ = self.prepare(case, host)
                task = (work / "task.md").read_text(encoding="utf-8")
                supplied = {file.name for file in work.iterdir()}
                self.assertEqual(set(), {path.name for path in required[case]} - supplied)
                for path in required[case]:
                    self.assertIn(path.name, task)
                    self.assertEqual((ROOT / path).read_bytes(), (work / path.name).read_bytes())

    def test_changing_only_a_nested_guide_changes_identity_and_assignment_but_preserves_the_task(self):
        with tempfile.TemporaryDirectory() as directory:
            plugin = Path(directory) / "plugin"
            plugin.mkdir()
            for folder in ("agents", "codex", "skills", "claude", ".claude-plugin", "guides"):
                shutil.copytree(ROOT / folder, plugin / folder)
            shutil.copyfile(ROOT / "plugin.json", plugin / "plugin.json")
            _, original = self.prepare("test-writer", "codex", plugin)
            guide = plugin / TESTING
            before = guide.read_bytes()
            guide.write_bytes(before + b"\nRecord the observed exit code.\n")
            work, changed = self.prepare("test-writer", "codex", plugin)
            self.assertEqual(original["candidate"], changed["candidate"])
            self.assertNotEqual(original["plugin"], changed["plugin"])
            self.assertNotEqual(original["criteria"], changed["criteria"])
            self.assertEqual(guide.read_bytes(), (work / TESTING.name).read_bytes())

            guide.write_bytes(before)
            _, restored = self.prepare("test-writer", "codex", plugin)
            self.assertEqual(original["plugin"], restored["plugin"])
            self.assertEqual(original["criteria"], restored["criteria"])


class ReviewGuidance(support.ScriptTestCase):
    def test_architecture_alone_cannot_unlock_review(self):
        read = support.post_read(str(ROOT / GUIDES / "CLEAN_ARCHITECTURE.md"))
        self.assert_silent(self.run_script_on("record.py", read))
        call = support.pre_skill(support.BUNDLED_CODE_REVIEW)
        self.assert_denied_by(self.run_script_on("read_gate.py", call), STYLE.name)

    def test_style_alone_unlocks_review(self):
        self.assert_silent(self.run_script_on("record.py", support.post_read(str(ROOT / STYLE))))
        call = support.pre_skill(support.BUNDLED_CODE_REVIEW)
        self.assert_silent(self.run_script_on("read_gate.py", call))


class ComparisonPlan(unittest.TestCase):
    def compare(self, *args):
        result = command("evals.prompts.guidance_comparison", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def rows(self, *args):
        return [json.loads(line) for line in self.compare("--list", *args).splitlines()]

    def test_default_pilot_pairs_every_case_once_per_condition_and_model(self):
        rows = self.rows()
        self.assertEqual({"coding", "testing", "authoring"}, {row["area"] for row in rows})
        self.assertEqual({"63758af30e53f6022b82478c450b1790732e9dd0"}, {row["baseline"] for row in rows})
        cases = {(row["case"], row["area"]) for row in rows}
        actual = [((row["case"], row["area"]), row["model"], row["condition"]) for row in rows]
        self.assertCountEqual(product(cases, MODELS, "ABC"), actual)

    def test_full_suite_filters_preserve_only_the_requested_trials(self):
        args = ("--suite", "full", "--area", "testing", "--model", MODELS[1], "--condition", "C")
        case = self.rows(*args)[0]["case"]
        rows = self.rows(*args, "--case", case, "--trials", "2")
        self.assertEqual(2, len(rows))
        self.assertEqual(2, len({row["trial"] for row in rows}))
        for row in rows:
            actual = tuple(row[k] for k in ("case", "area", "model", "condition"))
            self.assertEqual((case, "testing", MODELS[1], "C"), actual)

    def test_same_case_renders_three_distinct_public_prompts(self):
        use_fixture_history(self)
        case = self.rows("--area", "coding")[0]["case"]
        prompts = {self.compare("--case", case, "--condition", key, "--prompt").strip() for key in "ABC"}
        self.assertNotIn("", prompts)
        self.assertEqual(3, len(prompts))
        for prompt in prompts:
            self.assertNotRegex(prompt, r'(?i)"(?:private_answers|answer_key|expected_answer)"\s*:')
