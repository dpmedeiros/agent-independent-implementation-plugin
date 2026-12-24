"""Put this directory on PYTHONPATH to log every program a Python process starts, before it starts.

Each subprocess.Popen call appends its arguments as one JSON line to STUB_SPAWN_LOG. The line is written by the
starting process, so a caller that waits for that process can tell what it started without waiting for the child.
"""

import json
import os
import sys


def log_spawn(event, arguments):
    if event != "subprocess.Popen":
        return
    command = arguments[1]
    words = [command] if isinstance(command, (str, bytes, os.PathLike)) else command
    with open(os.environ["STUB_SPAWN_LOG"], "a", encoding="utf-8") as log:
        log.write(json.dumps([os.fsdecode(word) for word in words]) + "\n")


if os.environ.get("STUB_SPAWN_LOG"):
    sys.addaudithook(log_spawn)
