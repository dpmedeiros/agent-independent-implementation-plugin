"""Start `claude` for one run, once, and keep what the loop deletes: the input, the arguments and the raw note.

Usage: start_claude.py WORLD KIND COMMAND <the arguments the loop gives claude>. The loop runs it in place of `claude`
(`IMPROVEMENT_LOOP_CLAUDE`). KIND is `real` or `stub`. The start is recorded before COMMAND runs, and a world whose
start is recorded refuses another. COMMAND's standard output goes to the loop as it is, which reads the result object
and its cost from it. For runs E1, E2, C2, S1 and S2 it first checks the input the loop made. When that can't
show what the run is for, or the limits of real_starts.py refuse a real start, nothing is started or counted, and
WORLD/kept/refused.txt says why.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys

from grade import RETURN_RUNS, branch_changes
import real_starts
from stub_claude import SCRIPT, input_path

WHOLE_READ_BYTES = 50_000  # The prompt has a review read an issues file of at most this size whole.
REFUSED = 1


def read_facts(world: Path) -> dict:
    return json.loads((world / "world.json").read_text(encoding="utf-8"))


def input_problems(facts: dict, data: dict) -> list[str]:
    """Return what keeps this input from showing what run E1, E2, C2, S1 or S2 is for."""
    if facts["run"] == "E1":
        return issues_problems(data)
    if facts["run"] in RETURN_RUNS:
        return shipped_problems(facts, data)
    problems = fix_problems(facts, data) if facts["run"] in ("E2", "C2") else []
    return problems + folder_problems(facts, data) if facts["run"] == "C2" else problems


def issues_problems(data: dict) -> list[str]:
    """Run E1: the issues file is too large to read whole, and the script's path finds #1 and #2 in it."""
    if not isinstance(data.get("issues"), str):
        return ["the input names no issues file"]
    content = Path(data["issues"]).read_bytes()
    found = [line.split("\t")[0] for line in content.decode("utf-8").split("\n") if SCRIPT in line]
    problems = [] if len(content) > WHOLE_READ_BYTES else [f"the issues file has only {len(content)} bytes"]
    return problems if sorted(found) == ["#1", "#2"] else [*problems, f"{SCRIPT} finds {found}, not #1 and #2"]


def shipped_problems(facts: dict, data: dict) -> list[str]:
    """Runs S1 and S2: the issues file holds #1 as shipped, and for run S2 the open #2 as listed."""
    if not isinstance(data.get("issues"), str):
        return ["the input names no issues file"]
    lines = Path(data["issues"]).read_text(encoding="utf-8").split("\n")
    found = dict(line.split("\t")[:2] for line in lines if "\t" in line)
    expected = {f"#{number}": "shipped" if item["state"] == "done" else "listed"
                for number, item in facts["items_before"].items()}
    return [] if found == expected else [f"the issues file holds {found}, not {expected}"]


def fix_problems(facts: dict, data: dict) -> list[str]:
    """Runs E2 and C2: a fix run for #1, with the brief it had when the world was built and no transcript."""
    item, before = data.get("item") or {}, facts["items_before"]["1"]
    problems = [] if data.get("mode") == "fix" else [f"the input's mode is {data.get('mode')}, not fix"]
    if item.get("id") != 1 or not item.get("brief") or item["brief"] != before.get("brief"):
        problems.append("the input doesn't hold #1 with the brief it had when the world was built")
    problems += [f"the input's {name} isn't null" for name in ("session_id", "transcript_path", "issues")
                 if data.get(name) is not None]
    return problems


def folder_problems(facts: dict, data: dict) -> list[str]:
    """Run C2: the one repo is a skill folder, and #1 has both suggestions, with the dismissal and its reason."""
    problems, repos = [], data.get("user_repos") or []
    if len(repos) != 1 or data.get("folders") != repos:
        problems.append("the input's one repo isn't a folder")
    if data.get("kinds") != ["skill"]:
        problems.append(f"the input's kinds are {data.get('kinds')}, not one skill")
    if (data.get("item") or {}).get("suggestions") != facts["items_before"]["1"]["suggestions"]:
        problems.append("the input doesn't hold #1's suggestions as they were when the world was built")
    return problems


def record_start(world: Path, kind: str) -> list[str]:
    """Record the start, a real one in the ledger too. Return why when the limits refuse a real one; then nothing is
    recorded."""
    entry = {"kind": kind, "run": read_facts(world)["run"], "world": world.name,
             "at": datetime.now(timezone.utc).isoformat()}
    problems = real_starts.record(world, entry) if kind == "real" else []
    if not problems:
        with (world / "kept" / "start.json").open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(entry) + "\n")
    return problems


def refuse(kept: Path, problems: list[str]) -> int:
    (kept / "refused.txt").write_text("\n".join(problems) + "\n", encoding="utf-8")
    print("nothing was started:", *problems, sep="\n")
    return REFUSED


def keep_note(source: Path, kept: Path) -> None:
    """Copy the note as the agent wrote it, when it is a regular file."""
    if source.exists() and stat.S_ISREG(os.lstat(source).st_mode):
        (kept / "note.jsonl").write_bytes(source.read_bytes())


def keep_branches(clones: list[str], kept: Path) -> None:
    """Record each branch the agent left in a clone, with the files it changes, before the loop deletes the clones: it
    imports only the branch the note names. When git can't say, nothing is recorded, and the grade tells the reader."""
    try:
        found = {name: paths for clone in clones for name, paths in branch_changes(Path(clone)).items()}
    except (OSError, ValueError):
        return
    (kept / "branches.json").write_text(json.dumps(found, indent=2) + "\n", encoding="utf-8")


def main(arguments: list[str]) -> int:
    world, kind, command, passed = Path(arguments[0]), arguments[1], shlex.split(arguments[2]), arguments[3:]
    kept = world / "kept"
    if (kept / "start.json").exists():
        print("this world's one start is used; nothing was started")
        return REFUSED
    source, position = input_path(passed), passed.index("-p") + 1
    data = json.loads(source.read_text(encoding="utf-8"))
    problems = input_problems(read_facts(world), data)
    if problems:
        return refuse(kept, problems)
    if data.get("issues"):
        (kept / "issues.txt").write_bytes(Path(data["issues"]).read_bytes())
    (kept / "input.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (kept / "prompt.txt").write_text(passed[position], encoding="utf-8")
    shown = [*command, *passed[:position], "<prompt.txt>", *passed[position + 1:]]
    (kept / "arguments.json").write_text(json.dumps(shown, indent=2) + "\n", encoding="utf-8")

    problems = record_start(world, kind)
    if problems:
        return refuse(kept, problems)
    # The agent could read this case's path, and so its expected results, in the variable that names this script.
    environment = {name: value for name, value in os.environ.items() if name != "IMPROVEMENT_LOOP_CLAUDE"}
    code = subprocess.run([*command, *passed], env=environment, check=False).returncode
    keep_note(Path(data["notes_path"]), kept)
    if read_facts(world)["run"] == "C2":
        keep_branches(data["repos"], kept)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
