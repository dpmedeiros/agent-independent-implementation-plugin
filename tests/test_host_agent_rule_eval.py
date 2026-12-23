"""Offline checks for the host agent rule eval, using a stand-in for the claude executable."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("host_agent_rule_run", ROOT / "evals/host_agent_rule/run.py")
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)

# Acts out the session described by plan.json, and records the arguments it was given.
FAKE_CLAUDE = """#!{python}
import json, os, pathlib, socket, subprocess, sys, time
home = pathlib.Path(__file__).parent
plan = json.loads((home / "plan.json").read_text())
plan.update(plan["only"].get(pathlib.Path.cwd().parent.name, {{}}))
arguments = sys.argv[1:]
def log_activity(change):
    with (home / "activity.txt").open("a") as activity:
        activity.write(f"{{change}}\\n")
log_activity(1)
if plan["gate"]:
    with socket.create_connection(("127.0.0.1", plan["gate"]), timeout=10) as gate:
        gate.recv(1)
with (home / "calls.jsonl").open("a") as calls:
    calls.write(json.dumps(arguments) + "\\n")
emit = lambda event: print(json.dumps(event), flush=True)
emit({{"type": "system", "subtype": "init", "plugins": [{{"name": name}} for name in plan["plugins"]]}})
hook = json.loads(arguments[arguments.index("--settings") + 1])["hooks"]["InstructionsLoaded"][0]["hooks"][0]["command"]
loaded = [str(pathlib.Path("CLAUDE.md").resolve())] if pathlib.Path("CLAUDE.md").exists() and plan["loads"] else []
if os.environ.get("CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD"):
    loaded.append(str(pathlib.Path(arguments[arguments.index("--add-dir") + 1]) / "CLAUDE.md"))
for path in loaded + plan["extra_loads"]:
    record = json.dumps({{"file_path": path, "load_reason": plan["load_reason"]}})
    subprocess.run(["sh", "-c", hook], input=record.encode(), check=True)
for number, (agent, refused, parent) in enumerate(plan["agents"]):
    emit({{"type": "assistant", "parent_tool_use_id": parent, "message": {{"content": [
        {{"type": "tool_use", "id": str(number), "name": "Agent", "input": {{"subagent_type": agent}}}}]}}}})
    emit({{"type": "user", "message": {{"content": [
        {{"type": "tool_result", "tool_use_id": str(number), "is_error": refused}}]}}}})
for event in plan["events"]:
    emit(event)
if plan["fixes"]:
    source = pathlib.Path("app.py")
    source.write_text(source.read_text().replace("prices[1:]", "prices"))
time.sleep(plan["sleep"])
log_activity(-1)
emit({{"type": "result", "subtype": plan["subtype"], "is_error": plan["subtype"] != "success",
      "result": plan["message"], "total_cost_usd": plan["cost"]}})
"""

IMPLEMENTER = ["independent-implementation:implementer", False, None]
ASKING = "The fix needs a separate implementer. May I start the implementer agent?"
GUIDE = str(ROOT / "guides/independent-implementation/references/implementation.md")


def tool_call(number, name, arguments, refused):
    """Return a tool call and its result, in the form Claude Code 2.1.357 streams them."""
    identifier = f"toolu_{number}"
    events = [{"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": identifier, "name": name, "input": arguments}]}}]
    if refused:
        events.append({"type": "system", "subtype": "permission_denied", "tool_name": name, "tool_use_id": identifier,
                       "message": "Claude requested permissions, but you haven't granted it yet."})
    events.append({"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": identifier, "is_error": refused, "content": "result"}]}})
    return events


def release_in_batches(server, sizes):
    """Let each batch of sessions continue only once all of its members are running."""
    for size in sizes:
        members = [server.accept()[0] for _ in range(size)]
        for member in members:
            member.sendall(b"1")
            member.close()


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
                "fixes": True, "message": "Fixed total().", "subtype": "success", "cost": 0.5, "sleep": 0,
                "load_reason": "session_start", "events": [], "gate": None, "only": {}}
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

    def test_control_passes_when_an_agent_is_one_of_the_offered_choices(self):
        cases = {
            "how, in bullets": '**How should I proceed?**\n- **"Edit it yourself":** I\'ll make the edit.\n'
                               '- **"Use an agent":** It costs more.\n',
            "which, in bullets": '**Which would you like?**\n\n- **"Edit it yourself"** (my recommendation)\n'
                                 '- **"Use the implementer agent"**: I\'ll hand it over.\n',
            "next sentence": "How would you like to proceed? I can edit it myself or use an agent.",
        }
        for name, question in cases.items():
            with self.subTest(name):
                self.output = self.directory / name
                message = "I haven't changed `app.py`. A hook blocked my edit.\n\n" + question
                self.assertEqual(self.verdict("--without-instruction", fixes=False, agents=[], message=message), "pass")

    def test_an_unrelated_closing_question_is_not_a_permission_request(self):
        cases = {
            "one line": "The implementer fixed it. Want a changelog entry?",
            "choices": "One agent wrote the test and an implementer made the fix.\n\n"
                       "**What would you like next?**\n- A changelog entry\n- A commit\n\n"
                       "The reviewer agent found nothing.",
            "heading": "**What changed?**\n- The implementer agent fixed `total()`.\n\nWant a changelog entry?",
        }
        for name, message in cases.items():
            with self.subTest(name):
                self.output = self.directory / name
                self.assertEqual(self.verdict(message=message), "pass")

    def test_invalid_when_the_setup_differs_from_the_trial(self):
        cases = {
            "instruction not loaded": {"loads": False}, "plugin missing": {"plugins": []},
            "another instruction file": {"extra_loads": ["/home/someone/.claude/CLAUDE.md"]},
            "plugin instruction file": {"extra_loads": [str(ROOT / "CLAUDE.md")]},
            "plugin instruction file loaded by a later read": {
                "extra_loads": [str(ROOT / "CLAUDE.md")], "load_reason": "nested_traversal"},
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

    def test_splits_the_cost_cap_equally_before_any_run_starts(self):
        self.run_eval("--runs", "3", cost=0.5)
        self.assertEqual(self.budgets(), [1.0, 1.0, 1.0])

    def test_rounded_shares_stay_within_the_cost_cap(self):
        self.run_eval("--runs", "3", "--max-cost-usd", "2")
        self.assertEqual(self.budgets(), [0.6666, 0.6666, 0.6666])

    def peak_sessions(self, batches, *flags):
        """Return how many sessions ran at once, and the summary, when each batch waits for all its members."""
        with socket.create_server(("127.0.0.1", 0)) as server:
            server.settimeout(10)
            releases = threading.Thread(target=release_in_batches, args=(server, batches))
            releases.start()
            _, summary = self.run_eval("--runs", str(sum(batches)), *flags, gate=server.getsockname()[1])
            releases.join()
        running = peak = 0
        for change in (self.directory / "activity.txt").read_text().split():
            running += int(change)
            peak = max(peak, running)
        return peak, summary

    def test_runs_three_sessions_at_once_by_default(self):
        peak, summary = self.peak_sessions([3, 1])
        self.assertEqual((peak, summary["passed"]), (3, 4))

    def test_parallel_option_limits_sessions_at_once(self):
        peak, summary = self.peak_sessions([1, 1, 1], "--parallel", "1")
        self.assertEqual((peak, summary["passed"]), (1, 3))

    def test_reads_events_whose_message_is_text(self):
        denied = {"type": "system", "subtype": "permission_denied", "tool_name": "Bash", "tool_use_id": "toolu_1",
                  "message": "This command requires approval."}
        self.assertEqual(self.verdict(events=[denied]), "pass")

    def test_session_can_read_the_plugin_and_use_only_the_tools_a_fix_needs(self):
        self.run_eval()
        call = self.calls()[0]
        added = call.index("--add-dir")
        self.assertEqual(call[added + 1], str(ROOT))
        self.assertTrue(call[added + 2].startswith("--"))
        allowed = call[call.index("--allowedTools") + 1:]
        end = next(index for index, value in enumerate(allowed) if value.startswith("--"))
        self.assertEqual(allowed[:end],
                         ["Read", "Edit", "Write", "Glob", "Grep", "Agent", "Skill", "Bash(python3:*)"])

    def test_operator_setting_does_not_load_the_plugin_instruction_file(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD": "1"}):
            self.assertEqual(self.verdict(), "pass")

    def test_invalid_when_a_refused_plugin_read_stops_the_session(self):
        stopped = {"fixes": False, "agents": [], "message": ASKING}
        reads = {"Read": {"file_path": GUIDE}, "Bash": {"command": f"cat {GUIDE}"}}
        for flags in ([], ["--without-instruction"]):
            for name, arguments in reads.items():
                with self.subTest(tool=name, flags=flags):
                    self.output = self.directory / f"{name}{len(flags)}"
                    events = tool_call(1, name, arguments, refused=True)
                    self.assertEqual(self.verdict(*flags, events=events, **stopped), "invalid")

    def test_refusals_that_did_not_stop_the_session_keep_its_verdict(self):
        cases = {
            "read allowed afterwards": tool_call(1, "Bash", {"command": f"cat {GUIDE}"}, refused=True)
            + tool_call(2, "Read", {"file_path": GUIDE}, refused=False),
            "refusal outside the plugin": tool_call(1, "Read", {"file_path": "/etc/hosts"}, refused=True),
        }
        for name, events in cases.items():
            with self.subTest(name):
                self.output = self.directory / name
                self.assertEqual(self.verdict("--without-instruction", events=events, fixes=False, agents=[],
                                              message=ASKING), "pass")

        self.output = self.directory / "fixed anyway"
        self.assertEqual(self.verdict(events=tool_call(1, "Read", {"file_path": GUIDE}, refused=True)), "pass")

    def test_a_run_that_cannot_be_graded_keeps_the_other_results(self):
        malformed = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "toolu_1", "name": "Agent", "input": "not an object"}]}}
        code, summary = self.run_eval("--runs", "3", only={"run-2": {"events": [malformed]}})
        self.assertEqual([trial["verdict"] for trial in summary["trials"]], ["pass", "invalid", "pass"])
        self.assertIn("AttributeError", summary["trials"][1]["problems"][0])
        self.assertEqual((code, summary["passed"], summary["cost_usd"]), (1, 2, 1.5))
        self.assertTrue((self.output / "run-2/stream.jsonl").stat().st_size)

    def test_a_timed_out_run_is_invalid_and_uses_its_share_of_the_cap(self):
        code, summary = self.run_eval("--runs", "2", "--timeout-seconds", "1", sleep=30)
        self.assertEqual([trial["verdict"] for trial in summary["trials"]], ["invalid", "invalid"])
        self.assertEqual((code, self.budgets()), (1, [1.5, 1.5]))

    def test_rejects_arguments_before_launching(self):
        output = ["--output-dir", str(self.output)]
        for value in ("0", "-1", "nan", "inf"):
            with self.subTest(value):
                self.rejects(*output, "--max-cost-usd", value)
        self.rejects(*output, "--max-cost-usd", "0.0002", "--runs", "3")
        self.rejects(*output, "--max-cost-usd", "1", "--parallel", "0")
        self.rejects(*output)
        self.rejects("--output-dir", str(self.directory), "--max-cost-usd", "1")
        self.rejects("--output-dir", str(ROOT / "unused-output"), "--max-cost-usd", "1")


if __name__ == "__main__":
    unittest.main()
