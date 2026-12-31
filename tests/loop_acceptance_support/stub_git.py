"""Stand-in for git that logs every call, changes the ones its rules pick, and otherwise is the real git.

`loop_sandbox.install_stub_git` writes the wrapper that runs it with a settings file: {"git": <the real git>, "log":
<path>, "rules": [...]}. Each call appends {"argv", "cwd", "env"} to the log. A rule applies to a call that has every
one of its `words` as an argument and, with `folder`, that runs in that folder by its `-C`. A rule with `once`, a path,
applies to the first such call only, and one with `after`, a number, and `count`, a path, to every such call but the
first that many. What a rule does, in this order and before the real git runs:
- `run`: run this command to its end.
- `stderr_bytes`: print that many bytes on stderr.
- `sleep`: wait that many seconds.
- `kill_parent`: with true, kill the process that started this git with SIGKILL, and exit.
- `fail`: print this text on stderr and exit 128, without running git.
"""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

CHUNK = 65536


def applies(rule, argv):
    if not set(rule["words"]) <= set(argv):
        return False
    if "folder" in rule and ("-C" not in argv or argv[argv.index("-C") + 1] != rule["folder"]):
        return False
    if "once" in rule:
        try:
            os.close(os.open(rule["once"], os.O_CREAT | os.O_EXCL))
        except FileExistsError:
            return False
    if "after" in rule:
        with open(rule["count"], "a", encoding="utf-8") as count:
            count.write("x")
            count.flush()
            return os.fstat(count.fileno()).st_size > rule["after"]
    return True


def follow(rule):
    if "run" in rule:
        subprocess.run(rule["run"], stdin=subprocess.DEVNULL, timeout=30, check=True)
    left = rule.get("stderr_bytes", 0)
    while left > 0:
        left -= os.write(2, b"x" * min(left, CHUNK))
    time.sleep(rule.get("sleep", 0))
    if rule.get("kill_parent"):
        os.kill(os.getppid(), signal.SIGKILL)
        sys.exit(1)
    if "fail" in rule:
        print(rule["fail"], file=sys.stderr)
        sys.exit(128)


settings = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
arguments = sys.argv[2:]
with open(settings["log"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": arguments, "cwd": os.getcwd(), "env": dict(os.environ)}) + "\n")
for each in settings["rules"]:
    if applies(each, arguments):
        follow(each)
os.execv(settings["git"], ["git", *arguments])
