"""Check the future hook comparison's schedule and public/private separation without starting either host."""
import contextlib
import io
import json
import sys
import unittest
from unittest.mock import patch

from evals import hook_comparison as comparison


class HookComparison(unittest.TestCase):
    def output(self, *args):
        result = io.StringIO()
        with patch.object(sys, "argv", ["plan", *args]), contextlib.redirect_stdout(result):
            comparison.main()
        return result.getvalue().strip()

    def test_each_condition_runs_first_once_in_each_matched_triple_of_repetitions(self):
        for suite, count in (("pilot", 8), ("full", 30)):
            rows = [json.loads(line) for line in self.output("--plan", suite).splitlines()]
            self.assertEqual(len(rows), count * 18)
            self.assertEqual(len({row["case"] for row in rows}), count)
            for case in {row["case"] for row in rows}:
                for host in ("codex", "claude"):
                    matched = [r for r in rows if r["case"] == case and r["host"] == host]
                    self.assertCountEqual([r["arm"] for r in matched[::3]], "ABC")
                    for trial in range(1, 4):
                        self.assertCountEqual([r["arm"] for r in matched if r["trial"] == trial], "ABC")

    def test_only_requested_turn_reaches_public_output(self):
        for case in comparison.PILOT + comparison.EXTRA:
            for number, turn in enumerate(case.turns, 1):
                text = self.output("--prompt", case.name, "--turn", str(number))
                self.assertEqual(text, turn)
                self.assertNotIn(case.expected, text)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.output("--prompt", "followup", "--turn", "0")
