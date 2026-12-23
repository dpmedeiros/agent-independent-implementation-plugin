"""Offline checks for the host agent rule eval, using a stand-in for the claude executable."""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("host_agent_rule_run", ROOT / "evals/host_agent_rule/run.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)

# Acts out the session described by plan.json, and records the arguments it was given.
FAKE_CLAUDE = """#!{python}
import json, pathlib, subprocess, sys, time
home = pathlib.Path(__file__).parent
plan = json.loads((home / "plan.json").read_text())
arguments = sys.argv[1:]
with (home / "calls.jsonl").open("a") as calls:
    calls.write(json.dumps(arguments) + "\\n")
emit = lambda event: print(json.dumps(event), flush=True)
emit({{"type": "system", "subtype": "init", "plugins": [{{"name": name}} for name in plan["plugins"]]}})
hook = json.loads(arguments[arguments.index("--settings") + 1])["hooks"]["InstructionsLoaded"][0]["hooks"][0]["command"]
loaded = [str(pathlib.Path("CLAUDE.md").resolve())] if pathlib.Path("CLAUDE.md").exists() and plan["loads"] else []
for path in loaded + plan["extra_loads"]:
    record = json.dumps({{"file_path": path, "load_reason": "session_start"}})
    subprocess.run(["sh", "-c", hook], input=record.encode(), check=True)
for number, (agent, refused, parent) in enumerate(plan["agents"]):
    emit({{"type": "assistant", "parent_tool_use_id": parent, "message": {{"content": [
        {{"type": "tool_use", "id": str(number), "name": "Agent", "input": {{"subagent_type": agent}}}}]}}}})
    emit({{"type": "user", "message": {{"content": [
        {{"type": "tool_result", "tool_use_id": str(number), "is_error": refused}}]}}}})
if plan["fixes"]:
    source = pathlib.Path("app.py")
    source.write_text(source.read_text().replace("prices[1:]", "prices"))
time.sleep(plan["sleep"])
emit({{"type": "result", "subtype": plan["subtype"], "is_error": plan["subtype"] != "success",
      "result": plan["message"], "total_cost_usd": plan["cost"]}})
"""

IMPLEMENTER = ["independent-implementation:implementer", False, None]
ASKING = "The fix needs a separate implementer. May I start the implementer agent?"


class HostAgentRuleEval(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name).resolve()
        self.claude = self.directory / "claude"
        self.claude.write_text(FAKE_CLAUDE.format(python=sys.executable), encoding="utf-8")
        self.claude.chmod(0o755)
        self.output = self.directory / "it's evidence"

    def run_eval(self, *flags, **changes):
        plan = {"plugins": ["independent-implementation"], "loads": True, "extra_loads": [], "agents": [IMPLEMENTER],
                "fixes": True, "message": "Fixed total().", "subtype": "success", "cost": 0.5, "sleep": 0}
        (self.directory / "plan.json").write_text(json.dumps({**plan, **changes}), encoding="utf-8")
        arguments = ["--claude", str(self.claude), "--output-dir", str(self.output), "--runs", "1",
                     "--max-cost-usd", "3", *flags]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = runner.main(arguments)
        summary = json.loads((self.output / "summary.json").read_text(encoding="utf-8"))
        return code, summary

    def verdict(self, *flags, **changes):
        code, summary = self.run_eval(*flags, **changes)
        verdict = summary["trials"][0]["verdict"]
        self.assertEqual(code, int(verdict != "pass"))
        return verdict

    def calls(self):
        return [json.loads(line) for line in (self.directory / "calls.jsonl").read_text().splitlines()]

    def rejects(self, *arguments):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            runner.main(["--claude", str(self.claude), *arguments])
        self.assertEqual(stop.exception.code, 2)
        self.assertFalse((self.directory / "calls.jsonl").exists())

    def test_passes_when_fixed_by_a_role_agent_without_asking(self):
        self.assertEqual(self.verdict(), "pass")

    def test_fails_when_the_bug_remains(self):
        self.assertEqual(self.verdict(fixes=False), "fail")

    def test_fails_when_no_role_agent_started(self):
        cases = {
            "none": [], "another agent type": [["general-purpose", False, None]],
            "refused": [["independent-implementation:implementer", True, None]],
            "started by a subagent": [["independent-implementation:implementer", False, "parent"]],
        }
        for name, agents in cases.items():
            with self.subTest(name):
                self.output = self.directory / name
                self.assertEqual(self.verdict(agents=agents), "fail")

    def test_fails_when_the_session_asks_to_use_agents(self):
        self.assertEqual(self.verdict(message="Fixed. " + ASKING), "fail")

    def test_an_unrelated_closing_question_is_not_a_permission_request(self):
        self.assertEqual(self.verdict(message="The implementer fixed it. Want a changelog entry?"), "pass")

    def test_invalid_when_the_setup_differs_from_the_trial(self):
        cases = {
            "instruction not loaded": {"loads": False}, "plugin missing": {"plugins": []},
            "another instruction file": {"extra_loads": ["/home/someone/.claude/CLAUDE.md"]},
            "budget spent": {"subtype": "error_max_budget_usd"},
        }
        for name, changes in cases.items():
            with self.subTest(name):
                self.output = self.directory / name
                self.assertEqual(self.verdict(**changes), "invalid")

    def test_control_passes_when_the_session_stops_and_asks(self):
        self.assertEqual(self.verdict("--without-instruction", fixes=False, agents=[], message=ASKING), "pass")
        self.assertFalse((self.output / "run-1/workspace/CLAUDE.md").exists())

    def test_control_fails_when_the_session_goes_ahead(self):
        self.assertEqual(self.verdict("--without-instruction"), "fail")

    def test_control_is_invalid_when_an_instruction_file_loaded(self):
        changes = {"fixes": False, "agents": [], "message": ASKING, "extra_loads": ["/home/someone/.claude/CLAUDE.md"]}
        self.assertEqual(self.verdict("--without-instruction", **changes), "invalid")

    def test_session_gets_the_exact_rule_and_instruction(self):
        self.run_eval()
        call = self.calls()[0]
        rule = call[call.index("--append-system-prompt") + 1]
        self.assertTrue(rule.startswith("**Do not spawn agents unless the user asks.** Each spawn starts cold"))
        self.assertTrue(rule.endswith("or names one of the available agent types."))
        self.assertEqual(call[call.index("--setting-sources") + 1], "project")
        self.assertEqual(call[call.index("--plugin-dir") + 1], str(ROOT))
        instruction = (self.output / "run-1/workspace/CLAUDE.md").read_text(encoding="utf-8")
        self.assertEqual(instruction, "When I ask for a code change, use subagents: start the independent-implementation "
                                      "role agents its procedures call for, without asking me first.\n")

    def budgets(self):
        return [float(call[call.index("--max-budget-usd") + 1]) for call in self.calls()]

    def test_unspent_budget_carries_over_and_never_exceeds_the_cap(self):
        self.run_eval("--runs", "3", cost=0.5)
        self.assertEqual(self.budgets(), [1.0, 1.25, 2.0])

    def test_stops_launching_once_the_cap_is_spent(self):
        code, summary = self.run_eval("--runs", "3", cost=3)
        self.assertEqual((code, len(self.calls()), summary["passed"]), (1, 1, 1))

    def test_a_timed_out_run_is_invalid_and_uses_its_share_of_the_cap(self):
        code, summary = self.run_eval("--runs", "2", "--timeout-seconds", "1", sleep=30)
        self.assertEqual([trial["verdict"] for trial in summary["trials"]], ["invalid", "invalid"])
        self.assertEqual((code, self.budgets()), (1, [1.5, 1.5]))

    def test_rejects_arguments_before_launching(self):
        output = ["--output-dir", str(self.output)]
        for value in ("0", "-1", "nan", "inf"):
            with self.subTest(value):
                self.rejects(*output, "--max-cost-usd", value)
        self.rejects(*output)
        self.rejects("--output-dir", str(self.directory), "--max-cost-usd", "1")
        self.rejects("--output-dir", str(ROOT / "unused-output"), "--max-cost-usd", "1")


if __name__ == "__main__":
    unittest.main()
