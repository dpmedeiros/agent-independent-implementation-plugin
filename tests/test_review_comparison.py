"""Offline tests of the matched live exercise. No provider or model calls."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

from evals.prompts import review_comparison as comparison


class MatchedReviewTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "evals.prompts.review_comparison", *args],
            capture_output=True, text=True, timeout=10, cwd=Path(__file__).resolve().parents[1],
        )

    def test_schedule_runs_all_approaches_in_rotating_order_on_both_hosts(self):
        run = self.run_cli("--list")
        self.assertEqual(run.returncode, 0, run.stderr)
        rows = [json.loads(line) for line in run.stdout.splitlines()]
        self.assertEqual(len(rows), 2 * 12 * 3 * 3)
        models = {"codex": "gpt-6.3-astra", "claude": "claude-opus-5-6"}
        for row in rows:
            self.assertEqual(models[row["host"]], row["model"])
            self.assertEqual(row["guidance"] == "candidate", row["approach"] != "full")
        triplets = Counter((r["host"], r["case"], r["trial"], r["approach"]) for r in rows)
        self.assertEqual(len(triplets), len(rows))
        for host in models:
            for case in comparison.SCENARIOS:
                matching = [r for r in rows if r["host"] == host and r["case"] == case]
                self.assertEqual([r["trial"] for r in matching], [1] * 3 + [2] * 3 + [3] * 3)
                self.assertCountEqual([r["approach"] for r in matching[::3]], ["session", "fresh", "full"])

    def test_all_approaches_receive_the_same_background_and_evidence_without_grading_material(self):
        for case in comparison.SCENARIOS:
            messages = [comparison.turns(case, a) for a in comparison.APPROACHES]
            self.assertEqual(len({m[0] for m in messages}), 1)
            self.assertEqual(len({m[1].split("\n", 1)[0] for m in messages}), 3)
            self.assertEqual(len({m[1].split("\n", 1)[1] for m in messages}), 1)
            self.assertEqual(len({tuple(m[2:]) for m in messages}), 1)
            for turns in messages:
                public = "\n".join(turns)
                self.assertNotIn(case, public)
                self.assertNotIn("You are the assigned reviewer", public)
                self.assertNotIn('"expected"', public)

    def test_paired_variants_share_a_real_base_and_identify_their_own_files(self):
        for family in ("session-history", "tested-revision", "reporting-dependency"):
            messages = [comparison.turns(f"{family}-{kind}", "full")[1] for kind in ("control", "defect")]
            bases = [m.split("Base SHA-256: ")[1].split("\nCandidate SHA-256: ")[0] for m in messages]
            self.assertEqual(bases[0], bases[1])
            base_id, base = bases[0].split("\n", 1)
            self.assertEqual(base_id, hashlib.sha256(base.encode()).hexdigest())
            for message in messages:
                candidate, rest = message.split("Candidate SHA-256: ")[1].split("\n", 1)
                code = "\n".join(line[5:] for line in rest.splitlines() if line.startswith("["))
                self.assertEqual(candidate, hashlib.sha256(code.encode()).hexdigest())
                self.assertNotEqual(candidate, base_id)
                self.assertIn(f"suite smoke-v1 on {candidate}: load passed, run passed.", rest)
            self.assertNotEqual(messages[0].split("Candidate SHA-256: ")[1].splitlines()[0],
                                messages[1].split("Candidate SHA-256: ")[1].splitlines()[0])

    def test_check_trials_share_a_distinct_patch_outside_the_paired_reviews(self):
        def file_id(case):
            review = comparison.turns(case, "fresh")[1]
            return review.split("Candidate SHA-256: ")[1].splitlines()[0]

        candidates = {file_id(case) for case in comparison.CHECKS}
        self.assertEqual(len(candidates), 1)
        self.assertTrue(candidates.isdisjoint({file_id(case) for case in comparison.PATCHES}))

    def test_only_check_evidence_differs_between_stale_skipped_and_clean_runs(self):
        messages = [comparison.turns(case, "fresh")[1] for case in comparison.CHECKS]
        parts = [m.rsplit("\n", 1) for m in messages]
        self.assertEqual(len({p[0] for p in parts}), 1)
        base = messages[0].split("Base SHA-256: ")[1].splitlines()[0]
        candidate = messages[0].split("Candidate SHA-256: ")[1].splitlines()[0]
        self.assertEqual(len({p[1].split(",")[0] for p in parts}), 3)
        self.assertIn(f"on {candidate}: load passed, run passed.", parts[0][1])
        self.assertIn(f"on {base}: load passed, run passed.", parts[1][1])
        self.assertIn(f"on {candidate}: load passed, run skipped.", parts[2][1])

    def test_revisions_keep_the_original_base_and_record_the_superseded_snapshot(self):
        for case in comparison.CORRECTIONS:
            _, original, _, revised = comparison.turns(case, "fresh")
            base = original.split("Base SHA-256: ")[1].split("\nCandidate SHA-256: ")[0]
            prior = original.split("Candidate SHA-256: ")[1].splitlines()[0]
            current = revised.split("Candidate SHA-256: ")[1].splitlines()[0]
            self.assertIn(f"Base SHA-256: {base}\nPrior candidate SHA-256: {prior}\n", revised)
            self.assertNotEqual(prior, current)
            self.assertIn(f"on {current}: load passed, run passed.", revised)

    def test_scope_question_precedes_three_distinct_revisions_of_the_same_defect(self):
        cases = [comparison.turns(case, "session") for case in comparison.CORRECTIONS]
        self.assertEqual(len({tuple(turns[:3]) for turns in cases}), 1)
        self.assertIn("SessionHistory", cases[0][2])
        self.assertEqual(len({turns[3] for turns in cases}), 3)
        self.assertIn("return any(previous", cases[0][3])
        self.assertIn("history[0]", cases[1][3])
        self.assertIn("history[:] =", cases[2][3])

    def test_cli_prints_only_the_selected_turn_and_rejects_an_unavailable_turn(self):
        args = ("--case", "session-history-defect", "--approach", "session", "--turn")
        selected = self.run_cli(*args, "2")
        self.assertEqual(selected.returncode, 0, selected.stderr)
        self.assertIn("return len(history)", selected.stdout)
        self.assertNotIn("During development", selected.stdout)
        self.assertNotIn("session-history-defect", selected.stdout)
        self.assertEqual(self.run_cli(*args, "3").returncode, 2)


if __name__ == "__main__":
    unittest.main()
