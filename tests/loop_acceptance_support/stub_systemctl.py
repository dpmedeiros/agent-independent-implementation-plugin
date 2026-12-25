"""Stand-in for systemctl, which the loop runs through IMPROVEMENT_LOOP_SYSTEMCTL. It never talks to a service manager.

Each call appends one JSON line to STUB_SYSTEMCTL_LOG with `argv` and `files`, the paths, relative to
`$HOME/.config/systemd/user`, of every file and link there when the call began.

STUB_SYSTEMCTL is a JSON object that maps a subcommand, the first argument that isn't an option, to its behavior, any of
{"exit": <code>, "stdout": <text>, "stderr": <text>, "sleep": <seconds>}. A subcommand without an entry answers as
systemd 262 does for a healthy user manager: `show` prints its version, and `is-active` prints `inactive` and exits 3.

As the real one does, an `enable` that succeeds links the timer in `timers.target.wants`, and a `disable` that succeeds
removes the link.
"""

import json
import os
from pathlib import Path
import sys
import time

DEFAULTS = {"show": {"stdout": "Version=262\n"}, "is-active": {"stdout": "inactive\n", "exit": 3}}
UNITS = Path(os.environ["HOME"]) / ".config" / "systemd" / "user"


def change_link(subcommand, unit):
    link = UNITS / "timers.target.wants" / unit
    if subcommand == "disable":
        link.unlink(missing_ok=True)
    elif subcommand == "enable" and not link.is_symlink():
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(UNITS / unit)


arguments = sys.argv[1:]
present = sorted(str(path.relative_to(UNITS)) for path in UNITS.rglob("*") if path.is_symlink() or path.is_file())
with open(os.environ["STUB_SYSTEMCTL_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({"argv": arguments, "files": present}) + "\n")
words = [argument for argument in arguments if not argument.startswith("-")]
name = words[0] if words else ""
behavior = json.loads(os.environ.get("STUB_SYSTEMCTL", "{}")).get(name, DEFAULTS.get(name, {}))
time.sleep(behavior.get("sleep", 0))
if behavior.get("exit", 0) == 0 and len(words) > 1:
    change_link(name, words[1])
sys.stdout.write(behavior.get("stdout", ""))
sys.stderr.write(behavior.get("stderr", ""))
sys.exit(behavior.get("exit", 0))
