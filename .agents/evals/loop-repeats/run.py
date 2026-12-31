"""Check a world of the repeats case and make its one start.

    run.py check WORLD (--real | --stub)
    run.py start WORLD (--real | --stub [--plan PLAN]) [--repeat-authorized]

`check` calls no model and changes nothing the review depends on. `start` makes the same checks and refuses when one
fails; then it runs `improve review` on the world's session, or for runs E2 and C2 `improve fix 1`, copies what the
start left to WORLD/kept/ and prints the grade, whose exit status it returns. `--real` starts the `claude` on PATH,
which costs money, needs the maintainer's authorization and keeps to the limits of real_starts.py. `--stub` runs
stub_claude.py instead, with the plan that passes the run or another PLAN of that script. The loop's own arguments ask
`claude` for one result object, from which it records the cost in costs.jsonl.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys

import grade as grading
from loop_repeats_world import (CASE, FIX_QUESTION, FIX_RUN, FOLDER_RUN, MODEL, QUESTION_SECONDS, CaseError,
                                WaitingCommand, World, environment, improve_command)
from real_starts import cap_problems
from stub_claude import PLANS

# What part E's prompt says and no longer says.
PROMPT_HOLDS = ("- `issues`: the path of `issues.txt`", "In `fix` mode", '"brief": {"place"')
PROMPT_LACKS = ("`open_items`", "`fix_due`", "`reasons`", "notes_history")
# What part C's prompt adds, which run C2 is about.
FOLDER_PROMPT_HOLDS = ("- `folders`: the paths in `user_repos`", "When an entry of `item.suggestions` is dismissed",
                       '"suggestions": [{"source"')
# What the prompt of Release 4.5's part 1 adds, which runs S1 and S2 are about.
RETURN_PROMPT_HOLDS = ("`after_fix`",)
BUDGET_USD = "5"
KEPT_STATE = ("state.json", "notes.jsonl", "starts.jsonl", "costs.jsonl", "logs/worker.log")
NAMESPACES = ("bwrap", "--unshare-net", "--unshare-pid", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
              "true")
# Runs in the world's plugin: prints the arguments the loop would give `claude`, without the prompt's text.
ARGUMENTS_SCRIPT = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from loop import config, sessions, worker
state = Path(sys.argv[2])
print(json.dumps(worker.claude_arguments("<prompt>", state / "runs" / "session", worker.agent_model(config.load(state)),
                                         sessions.claude_directory(state), Path(os.environ["HOME"]))))
"""


def claude_command(world: World, kind: str, plan: str | None = None) -> list[str]:
    """Return the command the loop runs as `claude`: start_claude.py, which starts the real one or the stub."""
    if kind == "stub":
        command = [sys.executable, "-B", str(CASE / "stub_claude.py"), plan or f"run-{world.facts()['run']}"]
    else:
        command = [shutil.which("claude") or "claude", "--max-budget-usd", BUDGET_USD]
    return [sys.executable, "-B", str(CASE / "start_claude.py"), str(world.root), kind, shlex.join(command)]


def run_environment(world: World, kind: str, plan: str | None = None) -> dict:
    """Return the environment of the start. A real one keeps the caller's HOME, whose credentials the review denies the
    agent, and never allows a state directory the agent's sandbox could write."""
    home = Path(os.environ["HOME"]) if kind == "real" else world.root / "home"
    return environment(world, home, claude_command(world, kind, plan), kind == "stub")


# Checks. Each returns the problems it finds.


def start_problems(world: World, kind: str, repeat_authorized: bool) -> list[str]:
    facts, problems = world.facts(), []
    if facts["run"] in grading.RETIRED:
        return [grading.retired_text(facts["run"])]
    if world.start_kind() is not None:
        problems.append("this world's one start is used")
    if facts["needs_start"] not in (None, kind):
        problems.append(f"this world continues a {facts['needs_start']} run, so it can't make a {kind} start")
    if kind == "real":
        problems += cap_problems(world.root, facts["run"], repeat_authorized)
    return problems


def prompt_problems(world: World) -> list[str]:
    """Check that the world's plugin holds the prompt of part E of Release 4.3, for run C2 what part C adds, and for
    runs S1 and S2 what Release 4.5 adds."""
    prompt = (world.plugin / "loop" / "prompt.md").read_text(encoding="utf-8")
    problems = [f"doesn't hold {text}" for text in PROMPT_HOLDS if text not in prompt]
    problems += [f"still mentions {text}" for text in PROMPT_LACKS if text in prompt]
    found = [f"the plugin's prompt {problem}: it isn't that of Release 4.3's part E" for problem in problems]
    if world.facts()["run"] == FOLDER_RUN:
        found += [f"the plugin's prompt doesn't hold {text}: it isn't that of Release 4.3's part C"
                  for text in FOLDER_PROMPT_HOLDS if text not in prompt]
    if world.facts()["run"] in grading.RETURN_RUNS:
        found += [f"the plugin's prompt doesn't hold {text}: it isn't that of Release 4.5"
                  for text in RETURN_PROMPT_HOLDS if text not in prompt]
    return found


def tool_problems(kind: str) -> list[str]:
    needed = ["git"] + (["claude"] if kind == "real" else [])
    needed += ["bwrap", "socat"] if sys.platform.startswith("linux") else []
    missing = [f"{name} isn't on PATH" for name in needed if shutil.which(name) is None]
    if missing or kind == "stub" or not sys.platform.startswith("linux"):
        return missing
    sandbox = subprocess.run(NAMESPACES, capture_output=True, text=True, check=False)
    return [f"bwrap can't make the sandbox's namespaces: {sandbox.stderr.strip()}"] if sandbox.returncode else []


def argument_problems(world: World, kind: str) -> list[str]:
    """Check the arguments that the world's own loop code builds: the model, and for runs S1 and S2, which must record
    a cost, that they ask `claude` for the result object."""
    result = subprocess.run([sys.executable, "-B", "-c", ARGUMENTS_SCRIPT, str(world.plugin), str(world.state)],
                            env=run_environment(world, kind), capture_output=True, text=True, check=False)
    if result.returncode:
        return [f"the loop can't build the arguments of claude: {result.stderr.strip()}"]
    arguments = json.loads(result.stdout)
    model = arguments[arguments.index("--model") + 1]
    problems = [] if model == MODEL else [f"the loop would name the model {model}, not {MODEL}"]
    asked = ("--output-format", "json") in zip(arguments, arguments[1:])
    if world.facts()["run"] in grading.RETURN_RUNS and not asked:
        problems.append("the loop wouldn't ask claude for its result object, so no cost would be recorded")
    return problems


def selection_problems(world: World, kind: str) -> list[str]:
    """Check with `improve review --dry-run` that the loop would review the session. Its other lines name the user's
    own sessions, so they are never printed."""
    result = subprocess.run(improve_command(world, "review", "--dry-run"), env=run_environment(world, kind),
                            capture_output=True, text=True, check=False)
    if result.returncode:
        return [f"improve review --dry-run failed: {result.stderr.strip()}"]
    lines = [line for line in result.stdout.splitlines() if line.startswith(world.facts()["session"][:8])]
    if any("would review" in line for line in lines):
        return []
    return [f"improve review --dry-run doesn't say it would review the session: {lines}"]


def carried_item_problems(world: World) -> list[str]:
    """Check that run E2 finds #1 as run E1 left it, and that run E1's transcript is gone."""
    facts = world.facts()
    problems = [] if grading.read_items(world.state) == facts["items_before"] else ["the items changed since the build"]
    folder = Path(facts["claude_dir"]) / "projects" / "loop-eval-run-E1"
    return [*problems, f"{folder} is still there"] if folder.exists() else problems


def folder_item_problems(world: World) -> list[str]:
    """Check that run C2's item and folder are as they were built."""
    facts = world.facts()
    problems = [] if grading.read_items(world.state) == facts["items_before"] else ["the items changed since the build"]
    folder = world.root / "repos" / facts["repo"]
    unchanged = grading.folder_state(folder) == facts["checkout_before"]
    return problems if unchanged else [*problems, f"{folder} changed since the build"]


def starting_problems(world: World, kind: str) -> list[str]:
    """Check what the run starts from: the item to fix, or the session to review."""
    run = world.facts()["run"]
    if run == FIX_RUN:
        return carried_item_problems(world)
    return folder_item_problems(world) if run == FOLDER_RUN else selection_problems(world, kind)


def login_problems(world: World, kind: str) -> list[str]:
    """Ask `claude auth status`, which calls no model, whether the recorded Claude directory has a login. Nothing it
    prints is shown."""
    if kind == "stub":
        return []
    claude = world.facts()["claude_dir"]
    result = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True, check=False,
                            env={**run_environment(world, kind), "CLAUDE_CONFIG_DIR": claude})
    logged_in = re.search(r'"loggedIn"\s*:\s*true', result.stdout)
    return [] if logged_in else [f"claude auth status doesn't report a login for {claude}"]


def problems_of(world: World, kind: str, repeat_authorized: bool) -> list[str]:
    """Return what stands in the way of a start. The prompt and the login count for a real one only."""
    problems = start_problems(world, kind, repeat_authorized) + tool_problems(kind)
    if problems:
        return problems
    problems = prompt_problems(world) if kind == "real" else []
    problems += argument_problems(world, kind) + starting_problems(world, kind)
    return problems or login_problems(world, kind)


# The start


def keep_results(world: World) -> None:
    """Copy what the start left to WORLD/kept/. scan.json goes: it lists the user's own transcripts."""
    logs = [world.state / "logs" / f"{world.facts()['session'] or 'fix-1'}.log"]
    for source in (*(world.state / name for name in KEPT_STATE), *logs):
        if source.exists():
            shutil.copyfile(source, world.kept / source.name)
    (world.state / "scan.json").unlink(missing_ok=True)


def request_fix(world: World, kind: str, plan: str | None) -> None:
    """Run `improve fix 1` on a terminal of its own, and answer `y` once it asks. Ctrl+C is passed on, so the loop stops
    the agent it started."""
    command = WaitingCommand(improve_command(world, "fix", "1"), run_environment(world, kind, plan), world.root)
    try:
        if command.wait_for(FIX_QUESTION, QUESTION_SECONDS):
            result = command.answer("y\n", timeout=None)
        else:
            command.process.send_signal(signal.SIGINT)
            result = command.finish()
            print("improve fix never asked its question, so nothing was started")
        print(result.stdout, result.stderr, sep="\n")
    except KeyboardInterrupt:
        command.process.send_signal(signal.SIGINT)
        command.finish()
        raise
    finally:
        command.close()


def start(world: World, kind: str, plan: str | None = None) -> int:
    try:
        if world.facts()["run"] in (FIX_RUN, FOLDER_RUN):
            request_fix(world, kind, plan)
        else:
            subprocess.run(improve_command(world, "review", world.facts()["session"]), check=False,
                           env=run_environment(world, kind, plan), stdin=subprocess.DEVNULL)
    finally:
        keep_results(world)
    print(f"kept: {world.kept}")
    return grading.main([str(world.root)])


def parse(arguments: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("check", "start"))
    parser.add_argument("world", type=Path)
    kinds = parser.add_mutually_exclusive_group(required=True)
    kinds.add_argument("--real", action="store_const", dest="kind", const="real")
    kinds.add_argument("--stub", action="store_const", dest="kind", const="stub")
    parser.add_argument("--plan", choices=sorted(PLANS), help="with --stub: another result than the one that passes")
    parser.add_argument("--repeat-authorized", action="store_true",
                        help="the maintainer gave a new OK for this start of run 1, 2 or 3; never helps another")
    request = parser.parse_args(arguments)
    if request.plan and request.kind != "stub":
        parser.error("--plan needs --stub")
    return request


def main(arguments: list[str]) -> int:
    request = parse(arguments)
    world = World(request.world.resolve())
    try:
        problems = problems_of(world, request.kind, request.repeat_authorized)
    except (CaseError, OSError, ValueError) as error:
        problems = [str(error)]
    if problems:
        print("not ready, and nothing was started:", *(f"- {problem}" for problem in problems), sep="\n")
        return grading.EXIT_STATUS[grading.NOT_STARTED]
    print(f"ready for one {request.kind} start of run {world.facts()['run']} with {MODEL}", flush=True)
    return start(world, request.kind, request.plan) if request.command == "start" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
