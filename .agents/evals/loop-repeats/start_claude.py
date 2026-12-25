"""Start `claude` for one review, once, and keep what the loop deletes: the input, the arguments and the raw note.

Usage: start_claude.py WORLD KIND COMMAND <the arguments the loop gives claude>. The loop runs it in place of `claude`
(`IMPROVEMENT_LOOP_CLAUDE`). KIND is `real` or `stub`. The start is recorded before COMMAND runs, and a world whose
start is recorded refuses another.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess
import sys

from stub_claude import input_path

LEDGER = "real-starts.jsonl"
REFUSED = 1


def write_new(path: Path, text: str) -> None:
    """Write a file that must not exist yet."""
    with path.open("x", encoding="utf-8") as stream:
        stream.write(text)


def record_start(world: Path, kind: str) -> None:
    """Record the start. A real one also goes into the ledger beside the worlds, which counts towards the cap."""
    run = json.loads((world / "world.json").read_text(encoding="utf-8"))["run"]
    entry = json.dumps({"kind": kind, "run": run, "world": world.name,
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
