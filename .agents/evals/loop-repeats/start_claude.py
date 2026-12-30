"""Start `claude` for one run, once, and keep what the loop deletes: the input, the arguments and the raw note.

Usage: start_claude.py WORLD KIND COMMAND <the arguments the loop gives claude>. The loop runs it in place of `claude`
(`IMPROVEMENT_LOOP_CLAUDE`). KIND is `real` or `stub`. The start is recorded before COMMAND runs, and a world whose
start is recorded refuses another. For runs E1 and E2 it first checks the input the loop made: when that can't show what
the run is for, nothing is started or counted, and WORLD/kept/refused.txt says why.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys

from stub_claude import SCRIPT, input_path

LEDGER = "real-starts.jsonl"
WHOLE_READ_BYTES = 50_000  # The prompt has a review read an issues file of at most this size whole.
REFUSED = 1


def read_facts(world: Path) -> dict:
    return json.loads((world / "world.json").read_text(encoding="utf-8"))


def write_new(path: Path, text: str) -> None:
    """Write a file that must not exist yet."""
    with path.open("x", encoding="utf-8") as stream:
        stream.write(text)


def input_problems(facts: dict, data: dict) -> list[str]:
    """Return what keeps this input from showing what run E1 or E2 is for."""
    if facts["run"] == "E1":
        return issues_problems(data)
    return fix_problems(facts, data) if facts["run"] == "E2" else []


def issues_problems(data: dict) -> list[str]:
    """Run E1: the issues file is too large to read whole, and the script's path finds #1 and #2 in it."""
    if not isinstance(data.get("issues"), str):
        return ["the input names no issues file"]
    content = Path(data["issues"]).read_bytes()
    found = [line.split("\t")[0] for line in content.decode("utf-8").split("\n") if SCRIPT in line]
    problems = [] if len(content) > WHOLE_READ_BYTES else [f"the issues file has only {len(content)} bytes"]
    return problems if sorted(found) == ["#1", "#2"] else [*problems, f"{SCRIPT} finds {found}, not #1 and #2"]


def fix_problems(facts: dict, data: dict) -> list[str]:
    """Run E2: a fix run for #1, with the brief run E1 left and no transcript."""
    item, before = data.get("item") or {}, facts["items_before"]["1"]
    problems = [] if data.get("mode") == "fix" else [f"the input's mode is {data.get('mode')}, not fix"]
    if item.get("id") != 1 or not item.get("brief") or item["brief"] != before.get("brief"):
        problems.append("the input doesn't hold #1 with the brief run E1 left")
    problems += [f"the input's {name} isn't null" for name in ("session_id", "transcript_path", "issues")
                 if data.get(name) is not None]
    return problems


def record_start(world: Path, kind: str) -> None:
    """Record the start. A real one also goes into the ledger beside the worlds, which counts towards the cap."""
    entry = json.dumps({"kind": kind, "run": read_facts(world)["run"], "world": world.name,
                        "at": datetime.now(timezone.utc).isoformat()}) + "\n"
    write_new(world / "kept" / "start.json", entry)
    if kind == "real":
        with (world.parent / LEDGER).open("a", encoding="utf-8") as ledger:
            ledger.write(entry)


def keep_note(source: Path, kept: Path) -> None:
    """Copy the note as the agent wrote it, when it is a regular file."""
    if source.exists() and stat.S_ISREG(os.lstat(source).st_mode):
        (kept / "note.jsonl").write_bytes(source.read_bytes())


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
        (kept / "refused.txt").write_text("\n".join(problems) + "\n", encoding="utf-8")
        print("nothing was started:", *problems, sep="\n")
        return REFUSED
    if data.get("issues"):
        (kept / "issues.txt").write_bytes(Path(data["issues"]).read_bytes())
    write_new(kept / "input.json", json.dumps(data, indent=2) + "\n")
    write_new(kept / "prompt.txt", passed[position])
    shown = [*command, *passed[:position], "<prompt.txt>", *passed[position + 1:]]
    write_new(kept / "arguments.json", json.dumps(shown, indent=2) + "\n")

    record_start(world, kind)
    # The agent could read this case's path, and so its expected results, in the variable that names this script.
    environment = {name: value for name, value in os.environ.items() if name != "IMPROVEMENT_LOOP_CLAUDE"}
    code = subprocess.run([*command, *passed], env=environment, check=False).returncode
    keep_note(Path(data["notes_path"]), kept)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
