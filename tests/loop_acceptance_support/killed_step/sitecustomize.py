"""Put this directory on PYTHONPATH to kill a Python process just before one of the steps that change the loop's data.

A step is a git command that changes refs (`update-ref`), or a rename onto published.json, state.json or config.toml.
Each one appends its name to STUB_STEP_LOG. The process kills itself before the step whose number STUB_KILLED_STEP
gives, counting from 1, so what the steps before it did is all that is left.
"""

import os
import signal
import sys

LOG = os.environ.get("STUB_STEP_LOG")
FILES = ("published.json", "state.json", "config.toml")
taken = []


def step_of(event, arguments):
    if event == "subprocess.Popen" and isinstance(arguments[1], (list, tuple)):
        return "update-ref" if "update-ref" in arguments[1] else None
    if event == "os.rename" and isinstance(arguments[1], (str, bytes, os.PathLike)):
        name = os.path.basename(os.fsdecode(arguments[1]))
        if name in FILES:
            return name
    return None


def watch(event, arguments):
    step = step_of(event, arguments)
    if step is None:
        return
    taken.append(step)
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(step + "\n")
    if len(taken) == int(os.environ.get("STUB_KILLED_STEP", "0")):
        os.kill(os.getpid(), signal.SIGKILL)


if LOG:
    sys.addaudithook(watch)
