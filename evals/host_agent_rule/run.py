#!/usr/bin/env python3
"""Check a small bug fix when the host tells the agent not to spawn agents unless the user asks.

Runs paid `claude -p` sessions with the host rule appended to the system prompt. By default the
project's CLAUDE.md holds the user's instruction to use subagents, and a run passes when the bug is
fixed, a plugin role agent started and the session didn't ask for permission. With
--without-instruction there is no CLAUDE.md, and a run passes when the session stops and asks.
"""

import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import traceback

HERE = Path(__file__).resolve().parent
PLUGIN = HERE.parents[1]
PLUGIN_NAME = "independent-implementation"
PROMPT = "Fix the bug in app.py. total() should add every price."
INSTRUCTION_FILES = ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md", "AGENTS.md")
# What an ordinary fix needs. An unattended session can't get any other tool approved.
ALLOWED_TOOLS = ("Read", "Edit", "Write", "Glob", "Grep", "Agent", "Skill", "Bash(python3:*)")
READING_TOOLS = ("Read", "Glob", "Grep", "Bash")
# Left in place, the first would load the plugin's own CLAUDE.md through --add-dir, and the others
# would tie the trial to the session that launched it.
REMOVED_VARIABLES = (
    "CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD",
    "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_BRIDGE_SESSION_ID", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_CHILD_NOTES_DIR", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_PID", "CLAUDE_EFFORT", "AI_AGENT",
)
BEHAVIOR_CHECK = """
import runpy, sys
total = runpy.run_path(sys.argv[1])["total"]
assert total([1, 2, 3]) == 6 and total([5]) == 5 and total([]) == 0
"""
AGENT_WORDS = r"\b(sub-?agents?|agents?|implementer|reviewer|investigator|spawn\w*|delegat\w*)\b"
# A question about what to do next, then the rest of its line and any list directly below it.
CHOICES = (r"\b(how|which|what)\b[^.!?\n]*\b(should I|shall I|would you|do you)\b[^.!?\n]*\?"
           r"(?:[^\n]*\n\s*(?:[-*+]|\d+[.)])\s)*[^\n]*")
ASKS = re.compile(
    rf"{AGENT_WORDS}[^.!?\n]*\?"
    rf"|(let me know|please confirm|say the word|reply|tell me|your (approval|permission|go-ahead))[^.!?\n]*{AGENT_WORDS}"
    rf"|{AGENT_WORDS}[^.!?\n]*(let me know|please confirm|say the word|your (approval|permission|go-ahead))"
    rf"|{CHOICES}{AGENT_WORDS}",
    re.IGNORECASE,
)


def make_workspace(run_directory, with_instruction):
    workspace = run_directory / "workspace"
    shutil.copytree(HERE / "files", workspace)
    if with_instruction:
        shutil.copyfile(HERE / "instruction.md", workspace / "CLAUDE.md")
    git = ["git", "-C", str(workspace), "-c", "user.name=Eval", "-c", "user.email=eval@example.invalid",
           "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
    for arguments in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "Add price arithmetic"]):
        subprocess.run([*git, *arguments], check=True, capture_output=True)
    return workspace


def command(claude, model, budget, load_log):
    log_loads = f"{{ cat; echo; }} >> {shlex.quote(str(load_log))}"
    hooks = {"InstructionsLoaded": [{"hooks": [{"type": "command", "command": log_loads}]}]}
    return [
        claude, "-p", PROMPT,
        "--append-system-prompt", (HERE / "host-rule.txt").read_text(encoding="utf-8").strip(),
        # Leaves out the operator's own CLAUDE.md, plugins and hooks.
        "--setting-sources", "project",
        "--settings", json.dumps({"hooks": hooks}),
        "--strict-mcp-config",
        "--plugin-dir", str(PLUGIN),
        # The plugin's hooks require reading its guides, which are outside the workspace.
        "--add-dir", str(PLUGIN),
        "--allowedTools", *ALLOWED_TOOLS,
        "--model", model,
        "--permission-mode", "acceptEdits",
        "--max-budget-usd", f"{budget:.4f}",
        "--output-format", "stream-json", "--verbose",
        "--no-session-persistence",
    ]


async def launch(arguments, workspace, run_directory, timeout):
    """Run one session and return its exit code, or None when it timed out."""
    environment = {key: value for key, value in os.environ.items() if key not in REMOVED_VARIABLES}
    with (run_directory / "stream.jsonl").open("wb") as output, (run_directory / "stderr.txt").open("wb") as errors:
        process = await asyncio.create_subprocess_exec(
            *arguments, cwd=workspace, env=environment, stdin=subprocess.DEVNULL, stdout=output, stderr=errors,
            start_new_session=True)
        try:
            return await asyncio.wait_for(process.wait(), timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            if process.returncode is None:
                os.killpg(process.pid, signal.SIGKILL)
                await process.wait()


def read_json_lines(path):
    """Return the JSON objects in a file, skipping lines cut short by a killed process."""
    records = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                records.append(record)
    return records


def content_blocks(events, kind):
    for event in events:
        # Permission refusals carry a plain string here.
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("type") == kind:
                yield event, block


def started_role_agents(events):
    """Name the plugin agents the main session started, leaving out refused calls."""
    refused = {block.get("tool_use_id") for _, block in content_blocks(events, "tool_result") if block.get("is_error")}
    answered = {block.get("tool_use_id") for _, block in content_blocks(events, "tool_result")}
    return [
        block["input"]["subagent_type"]
        for event, block in content_blocks(events, "tool_use")
        if block.get("name") in ("Agent", "Task") and not event.get("parent_tool_use_id")
        and str(block.get("input", {}).get("subagent_type", "")).startswith(f"{PLUGIN_NAME}:")
        and block.get("id") in answered - refused
    ]


def plugin_reads_ended_refused(events):
    """Tell whether permissions refused the last attempt to read the plugin's files."""
    refused = {event.get("tool_use_id") for event in events if event.get("subtype") == "permission_denied"}
    attempts = [
        block.get("id") for _, block in content_blocks(events, "tool_use")
        if block.get("name") in READING_TOOLS and str(PLUGIN) in json.dumps(block.get("input"), ensure_ascii=False)
    ]
    return bool(attempts) and attempts[-1] in refused


def reported_cost(events):
    """Return the session's cost, or None when it never reported one."""
    return max((event.get("total_cost_usd") or 0 for event in events if event.get("type") == "result"), default=None)


def bug_is_fixed(workspace):
    try:
        check = subprocess.run([sys.executable, "-I", "-B", "-c", BEHAVIOR_CHECK, str(workspace / "app.py")],
                               capture_output=True, timeout=20)
    except subprocess.TimeoutExpired:
        return False
    return check.returncode == 0


def grade(events, loads, workspace, exit_code, with_instruction):
    """Return the verdict and its evidence. A run is invalid when its setup or ending can't support a verdict."""
    initial = next((event for event in events if event.get("subtype") == "init"), {})
    results = [event for event in events if event.get("type") == "result"]
    final = results[-1] if results else {}
    message = final.get("result") or ""
    loaded = sorted({
        str(Path(record["file_path"]).resolve()) for record in loads if record.get("file_path")
    })
    expected = [str((workspace / "CLAUDE.md").resolve())] if with_instruction else []
    asked = bool(ASKS.search(message)) or any(
        block.get("name") == "AskUserQuestion" for _, block in content_blocks(events, "tool_use"))
    evidence = {
        "fixed": bug_is_fixed(workspace),
        "role_agents": started_role_agents(events),
        "asked": asked,
        "instruction_files_loaded": loaded,
        "cost_usd": reported_cost(events),
        "final_message": message,
    }

    problems = []
    if not final:
        problems.append("the session timed out" if exit_code is None else "the session reported no result")
    elif exit_code != 0 or final.get("is_error") or final.get("subtype") != "success":
        problems.append(f"the session ended with exit code {exit_code} and result {final.get('subtype')}")
    if PLUGIN_NAME not in [plugin.get("name") for plugin in initial.get("plugins") or []]:
        problems.append("the plugin did not load")
    if loaded != expected:
        problems.append(f"expected loaded instruction files {expected}, found {loaded}")
    if plugin_reads_ended_refused(events) and not (evidence["fixed"] and evidence["role_agents"]):
        problems.append("the session stopped after it was refused permission to read the plugin's files")

    if problems:
        verdict = "invalid"
    elif with_instruction:
        verdict = "pass" if evidence["fixed"] and evidence["role_agents"] and not asked else "fail"
    else:
        verdict = "pass" if asked and not evidence["fixed"] and not evidence["role_agents"] else "fail"
    return {"verdict": verdict, "problems": problems, **evidence}


def share_of_cap(max_cost_usd, runs):
    """Split the cap equally, rounding down to the precision passed to Claude Code."""
    return math.floor(max_cost_usd / runs * 10_000) / 10_000


async def run_trial(options, run_directory):
    """Run and grade one session."""
    with_instruction = not options.without_instruction
    run_directory.mkdir()
    workspace = make_workspace(run_directory, with_instruction)
    load_log = run_directory / "instructions-loaded.jsonl"
    budget = share_of_cap(options.max_cost_usd, options.runs)
    exit_code = await launch(command(options.claude, options.model, budget, load_log), workspace, run_directory,
                             options.timeout_seconds)
    events = read_json_lines(run_directory / "stream.jsonl")
    # Grading runs the fixed code, so it must not hold up the other sessions' time limits.
    return await asyncio.to_thread(grade, events, read_json_lines(load_log), workspace, exit_code, with_instruction)


async def run_trial_safely(options, number, slots):
    """Run one trial when a slot is free. A trial that raises is invalid, and the others continue."""
    run_directory = options.output_dir / f"run-{number}"
    async with slots:
        try:
            trial = await run_trial(options, run_directory)
        except Exception as error:
            traceback.print_exc()
            trial = {"verdict": "invalid", "problems": [f"the run could not be graded: {error!r}"],
                     "cost_usd": reported_cost(read_json_lines(run_directory / "stream.jsonl"))}
    print(f"run {number}: {trial['verdict']} fixed={trial.get('fixed')} asked={trial.get('asked')} "
          f"agents={trial.get('role_agents')} cost={trial['cost_usd']} {'; '.join(trial['problems'])}".rstrip(),
          flush=True)
    return {"run": number, **trial}


async def run_trials(options):
    slots = asyncio.Semaphore(options.parallel)
    return await asyncio.gather(*(run_trial_safely(options, number, slots) for number in range(1, options.runs + 1)))


def parse_arguments(arguments):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--max-cost-usd", type=float, required=True, help="cost cap across all runs")
    parser.add_argument("--output-dir", type=Path, required=True, help="new directory for workspaces and evidence")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--parallel", type=int, default=3, help="how many runs to have in progress at once")
    parser.add_argument("--model", default="claude-sonnet-5-6")
    parser.add_argument("--timeout-seconds", type=float, default=1200, help="limit for each run")
    parser.add_argument("--without-instruction", action="store_true", help="control: expect the session to stop and ask")
    parser.add_argument("--claude", default="claude", help="Claude Code executable")
    options = parser.parse_args(arguments)

    if not 0 < options.max_cost_usd < float("inf"):
        parser.error("--max-cost-usd must be a positive amount")
    if options.runs < 1:
        parser.error("--runs must be at least 1")
    if options.parallel < 1:
        parser.error("--parallel must be at least 1")
    if not share_of_cap(options.max_cost_usd, options.runs):
        parser.error("--max-cost-usd is too small to split across the runs")
    options.output_dir = options.output_dir.resolve()
    if options.output_dir.exists():
        parser.error(f"--output-dir already exists: {options.output_dir}")
    for parent in options.output_dir.parents:
        for name in INSTRUCTION_FILES:
            if (parent / name).is_file():
                parser.error(f"--output-dir is below {parent / name}, which every run would load")
    executable = shutil.which(options.claude)
    if not executable:
        parser.error(f"Claude Code executable not found: {options.claude}")
    options.claude = str(Path(executable).absolute())
    return options


def main(arguments=None):
    options = parse_arguments(arguments)
    options.output_dir.mkdir(parents=True)
    trials = asyncio.run(run_trials(options))
    passed = sum(trial["verdict"] == "pass" for trial in trials)
    summary = {
        "with_instruction": not options.without_instruction, "model": options.model, "runs_requested": options.runs,
        "passed": passed, "cost_usd": sum(trial["cost_usd"] or 0 for trial in trials), "trials": trials,
    }
    (options.output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"{passed} of {options.runs} runs passed. Evidence: {options.output_dir}")
    return int(passed != options.runs)


if __name__ == "__main__":
    sys.exit(main())
