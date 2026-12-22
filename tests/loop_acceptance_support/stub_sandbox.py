"""Stand-in for sandbox-exec and bwrap: record the call, then run the wrapped command without a sandbox.

Called as `stub_sandbox.py <tool> <tool arguments...>`. Each call appends one JSON line to STUB_SANDBOX_LOG with:
- `tool`, and `argv`: the tool's own arguments, wrapped command included
- `command`: the wrapped command after the tool's options
- `env`: TMPDIR, HOME, DBUS_SESSION_BUS_ADDRESS, XDG_RUNTIME_DIR, IMPROVEMENT_LOOP_SHIP_SANDBOX and GH_TOKEN as the
  wrapped command will see them, after bwrap's environment options (None when unset), and `cwd`
- `paths_exist`: for every absolute-path argument, whether it existed at the time of the call

With STUB_SANDBOX_FAIL=1 every call exits 1, as a sandbox that fails its functional check would. With
STUB_SANDBOX_FAIL_IF=<prefix>, a call exits 1 when any of its arguments starts with that prefix, as a tool that
rejects one of the arguments ship builds would. With STUB_SANDBOX_FAIL_COMMAND=<prefix>, a call exits 1 when
the wrapped program's name starts with that prefix, as a tool the sandbox hides would.
"""

import json
import os
from pathlib import Path
import sys

# Options and how many values each takes; anything else starts the wrapped command.
OPTIONS = {
    "sandbox-exec": {"-f": 1, "-D": 1, "-p": 1, "-n": 1},
    "bwrap": {"--ro-bind": 2, "--bind": 2, "--dev": 1, "--proc": 1, "--tmpfs": 1, "--unshare-net": 0,
              "--die-with-parent": 0, "--dev-bind": 2, "--symlink": 2, "--chdir": 1, "--setenv": 2,
              "--unshare-pid": 0, "--unshare-ipc": 0, "--new-session": 0, "--unsetenv": 1, "--clearenv": 0},
}


RECORDED_ENV = (
    "TMPDIR", "HOME", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "IMPROVEMENT_LOOP_SHIP_SANDBOX", "GH_TOKEN",
)


def wrapped_command(tool, argv):
    index = 0
    while index < len(argv) and argv[index] in OPTIONS[tool]:
        index += 1 + OPTIONS[tool][argv[index]]
    return argv[index:]


def wrapped_environment(tool, argv):
    """The environment the wrapped command sees, after bwrap's --clearenv, --setenv and --unsetenv."""
    environment = dict(os.environ)
    index = 0
    while tool == "bwrap" and index < len(argv) and argv[index] in OPTIONS[tool]:
        option = argv[index]
        if option == "--clearenv":
            environment.clear()
        elif option == "--setenv":
            environment[argv[index + 1]] = argv[index + 2]
        elif option == "--unsetenv":
            environment.pop(argv[index + 1], None)
        index += 1 + OPTIONS[tool][option]
    return environment


def path_arguments(argv):
    values = [value.split("=", 1)[1] if "=" in value and not value.startswith("/") else value for value in argv]
    return {value: Path(value).exists() for value in values if value.startswith("/")}


tool, arguments = sys.argv[1], sys.argv[2:]
command = wrapped_command(tool, arguments)
environment = wrapped_environment(tool, arguments)
with open(os.environ["STUB_SANDBOX_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps({
        "tool": tool, "argv": arguments, "command": command, "cwd": os.getcwd(),
        "env": {name: environment.get(name) for name in RECORDED_ENV},
        "paths_exist": path_arguments(arguments),
    }) + "\n")
fail_if = os.environ.get("STUB_SANDBOX_FAIL_IF")
fail_command = os.environ.get("STUB_SANDBOX_FAIL_COMMAND")
if os.environ.get("STUB_SANDBOX_FAIL") == "1" or not command or (
        fail_if and any(argument.startswith(fail_if) for argument in arguments)) or (
        fail_command and Path(command[0]).name.startswith(fail_command)):
    sys.exit(1)
try:
    os.execvpe(command[0], command, environment)
except FileNotFoundError:
    for directory in ("/usr/bin", "/bin"):
        candidate = Path(directory) / command[0]
        if candidate.exists():
            os.execve(str(candidate), [str(candidate), *command[1:]], environment)
    raise
