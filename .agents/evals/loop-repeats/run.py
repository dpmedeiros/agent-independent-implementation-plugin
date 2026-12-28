"""Check a world of the repeats case and make its one start.

    run.py check WORLD (--real | --stub)
    run.py start WORLD (--real | --stub [--plan PLAN]) [--repeat-authorized]

`check` calls no model and changes nothing the review depends on. `start` makes the same checks and refuses when one
fails; then it runs `improve review` on the world's session, copies what the start left to WORLD/kept/ and prints the
grade, whose exit status it returns. `--real` starts the `claude` on PATH, which costs money and needs the maintainer's
authorization. `--stub` runs stub_claude.py instead, with the plan that passes the run or another PLAN of that script.
"""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

import grade as grading
from loop_repeats_world import CASE, MODEL, CaseError, World, environment, improve_command
from start_claude import LEDGER
from stub_claude import PLANS

# The runs of each release that a maintainer authorized together, and how many real starts they may use. Release 4.3's
# three also cover its part C.
AUTHORIZED = {"4.1": ((1, 2, 3, 4), 4), "4.3": ((5, 6), 3)}
BUDGET_USD = "5"
KEPT_STATE = ("state.json", "notes.jsonl", "starts.jsonl", "logs/worker.log")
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
        command = [shutil.which("claude") or "claude", "--output-format", "stream-json", "--verbose",
                   "--max-budget-usd", BUDGET_USD]
    return [sys.executable, "-B", str(CASE / "start_claude.py"), str(world.root), kind, shlex.join(command)]


def run_environment(world: World, kind: str, plan: str | None = None) -> dict:
    """Return the environment of the start. A real one keeps the caller's HOME, whose credentials the review denies the
    agent, and never allows a state directory the agent's sandbox could write."""
    home = Path(os.environ["HOME"]) if kind == "real" else world.root / "home"
    return environment(world, home, claude_command(world, kind, plan), kind == "stub")


# Checks. Each returns the problems it finds.


def start_problems(world: World, kind: str, repeat_authorized: bool) -> list[str]:
    facts, problems = world.facts(), []
    if world.start_kind() is not None:
        problems.append("this world's one start is used")
    if facts["needs_start"] not in (None, kind):
        problems.append(f"this world continues a {facts['needs_start']} run, so it can't make a {kind} start")
    if kind == "real":
        problems += cap_problems(world, facts["run"], repeat_authorized)
    return problems


def cap_problems(world: World, number: int, repeat_authorized: bool) -> list[str]:
    """Check the ledger of real starts beside the worlds: at most the release's number, and one for each run without an
    OK."""
    numbers, cap = next(entry for entry in AUTHORIZED.values() if number in entry[0])
    runs = [entry.get("run") for entry in grading.json_lines(world.root.parent / LEDGER) if entry.get("run") in numbers]
    if len(runs) >= cap:
        return [f"all {cap} authorized real starts are used"]
    if number in runs and not repeat_authorized:
        return [f"run {number} had a real start; another needs the maintainer's OK and --repeat-authorized"]
    return []


def prompt_problems(world: World) -> list[str]:
    """Check that the world's plugin holds the prompt of Release 4.1, and for runs 5 and 6 of Release 4.3."""
    prompt = (world.plugin / "loop" / "prompt.md").read_text(encoding="utf-8")
    problems = []
    if "`fix_due`" not in prompt:
        problems.append("the plugin's prompt doesn't mention `fix_due`: it isn't Release 4.1's")
    if "notes_history" in prompt:
        problems.append("the plugin's prompt still mentions `notes_history`")
    if world.facts()["run"] in AUTHORIZED["4.3"][0] and "- `kinds`:" not in prompt:
        problems.append("the plugin's prompt doesn't describe `kinds`: it isn't Release 4.3's")
    return problems


def tool_problems(kind: str) -> list[str]:
    needed = ["git"] + (["claude"] if kind == "real" else [])
    needed += ["bwrap", "socat"] if sys.platform.startswith("linux") else []
    missing = [f"{name} isn't on PATH" for name in needed if shutil.which(name) is None]
    if missing or kind == "stub" or not sys.platform.startswith("linux"):
        return missing
    sandbox = subprocess.run(NAMESPACES, capture_output=True, text=True, check=False)
    return [f"bwrap can't make the sandbox's namespaces: {sandbox.stderr.strip()}"] if sandbox.returncode else []


def model_problems(world: World, kind: str) -> list[str]:
    """Check the model in the arguments that the world's own loop code builds."""
    result = subprocess.run([sys.executable, "-B", "-c", ARGUMENTS_SCRIPT, str(world.plugin), str(world.state)],
                            env=run_environment(world, kind), capture_output=True, text=True, check=False)
    if result.returncode:
        return [f"the loop can't build the arguments of claude: {result.stderr.strip()}"]
    arguments = json.loads(result.stdout)
    model = arguments[arguments.index("--model") + 1]
    return [] if model == MODEL else [f"the loop would name the model {model}, not {MODEL}"]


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


def login_problems(world: World, kind: str) -> list[str]:
    """Ask `claude auth status`, which calls no model, whether the recorded Claude directory has a login. Nothing it
    prints is shown."""
    if kind == "stub":
        return []
    claude = Path(world.facts()["transcript"]).parents[2]
    result = subprocess.run(["claude", "auth", "status"], capture_output=True, text=True, check=False,
                            env={**run_environment(world, kind), "CLAUDE_CONFIG_DIR": str(claude)})
    logged_in = re.search(r'"loggedIn"\s*:\s*true', result.stdout)
    return [] if logged_in else [f"claude auth status doesn't report a login for {claude}"]


def problems_of(world: World, kind: str, repeat_authorized: bool) -> list[str]:
    """Return what stands in the way of a start. The prompt and the login count for a real one only."""
    problems = start_problems(world, kind, repeat_authorized) + tool_problems(kind)
    if problems:
        return problems
    problems = prompt_problems(world) if kind == "real" else []
    problems += model_problems(world, kind) + selection_problems(world, kind)
    return problems or login_problems(world, kind)


# The start


def keep_results(world: World) -> None:
    """Copy what the start left to WORLD/kept/. scan.json goes: it lists the user's own transcripts."""
    logs = [f"logs/{world.facts()['session']}.log"]
    for name in (*KEPT_STATE, *logs):
        source = world.state / name
        if source.exists():
            shutil.copyfile(source, world.kept / source.name)
    (world.state / "scan.json").unlink(missing_ok=True)


def start(world: World, kind: str, plan: str | None = None) -> int:
    session = world.facts()["session"]
    try:
        subprocess.run(improve_command(world, "review", session), env=run_environment(world, kind, plan),
                       stdin=subprocess.DEVNULL, check=False)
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
    parser.add_argument("--repeat-authorized", action="store_true")
    request = parser.parse_args(arguments)
    if request.plan and request.kind != "stub":
        parser.error("--plan needs --stub")
    return request


def main(arguments: list[str]) -> int:
    request = parse(arguments)
    world = World(request.world.resolve())
    try:
        problems = problems_of(world, request.kind, request.repeat_authorized)
    except (CaseError, OSError) as error:
        problems = [str(error)]
    if problems:
        print("not ready, and nothing was started:", *(f"- {problem}" for problem in problems), sep="\n")
        return grading.EXIT_STATUS[grading.NOT_STARTED]
    print(f"ready for one {request.kind} start of run {world.facts()['run']} with {MODEL}", flush=True)
    return start(world, request.kind, request.plan) if request.command == "start" else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
