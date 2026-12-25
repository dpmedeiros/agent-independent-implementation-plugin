"""Stand-in for git that logs every call with the run directories of ship's that it names and that exist at that moment.

`install_run_directory_git` writes the wrapper that runs it with the log and ship's test area. Each call appends
{"argv", "cwd", "existing"} to the log and then becomes the real git. `existing` lists the directories right under the
area that the call's arguments or working directory lie in, or name, and that are there when the call starts.
"""

import json
import os
from pathlib import Path
import re
import shlex
import sys

SCRIPT = Path(__file__).resolve()


def install_run_directory_git(sandbox, area, git):
    """Replace the sandbox's git with this one and return the log."""
    log = sandbox.root / "run-directory-git.jsonl"
    command = shlex.join([sys.executable, str(SCRIPT), str(log), str(area), str(git)])
    wrapper = sandbox.bin / "git"
    wrapper.write_text(f'#!/bin/sh\nexec {command} "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    return log


def existing_run_directories(area, texts):
    names = {name for text in texts for name in re.findall(re.escape(f"{area}/") + r"([^/\s:=]+)", text)}
    return sorted(str(Path(area) / name) for name in names if os.path.lexists(Path(area) / name))


def main(log, area, git, *arguments):
    entry = {"argv": arguments, "cwd": os.getcwd(), "existing": existing_run_directories(
        area, [*arguments, os.getcwd()])}
    with open(log, "a", encoding="utf-8") as calls:
        calls.write(json.dumps(entry) + "\n")
    os.execv(git, ["git", *arguments])


if __name__ == "__main__":
    main(*sys.argv[1:])
