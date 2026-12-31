"""Put this directory on PYTHONPATH to kill a Python process just before one of the steps that change the loop's data.

A step is a git command that changes refs (`update-ref`), or a rename onto published.json, state.json or config.toml.
Each one appends its name to STUB_STEP_LOG. The process kills itself before the step whose number STUB_KILLED_STEP
gives, counting from 1, so what the steps before it did is all that is left.

With STUB_STEP_FOLDER set to one of the user's folders, two more kinds of step count. `write` is a rename onto a path in
that folder, or a removal there, except of the temporary file `.improve-tmp`. `backup` is a folder made, renamed or
removed, or a file renamed or removed, below STUB_STEP_BACKUPS. A name used through an open folder's descriptor counts
by the path it stands for.

With STUB_STEP_SCRIPT, the process instead runs that Python file, once, just before the step STUB_STEP_AT names as
`<kind>:<number>`, such as `write:2`. The file sees that step's path as `path`, None for `update-ref`. What it does
is no step of its own, and an exception it raises becomes the failure of that step. STUB_STEP_AT can also be
`stage:<number>`, the moment before a temporary file `.improve-tmp` is made, with None as `path`. That is no step: it is
neither logged nor counted for STUB_KILLED_STEP.
"""

import os
import signal
import sys

LOG = os.environ.get("STUB_STEP_LOG")
FILES = ("published.json", "state.json", "config.toml")
FOLDER, BACKUPS = os.environ.get("STUB_STEP_FOLDER"), os.environ.get("STUB_STEP_BACKUPS")
SCRIPT, SCRIPT_AT = os.environ.get("STUB_STEP_SCRIPT"), os.environ.get("STUB_STEP_AT")
# Where each event's arguments hold the path it changes and the descriptor of the folder a relative one starts from.
CHANGED_PATHS = {"os.rename": ((0, 2), (1, 3)), "os.remove": ((0, 1),), "os.rmdir": ((0, 1),), "os.mkdir": ((0, 2),)}
taken = []
staged = []
running_script = []


def folder_of(descriptor):
    if sys.platform == "darwin":
        import fcntl
        return os.fsdecode(fcntl.fcntl(descriptor, fcntl.F_GETPATH, bytes(1024)).rstrip(b"\0"))
    return os.readlink(f"/proc/self/fd/{descriptor}")


def full_path(name, descriptor):
    if not isinstance(name, (str, bytes, os.PathLike)):
        return None
    start = folder_of(descriptor) if isinstance(descriptor, int) and descriptor >= 0 else os.getcwd()
    return os.path.normpath(os.path.join(start, os.fsdecode(name)))


def is_below(path, folder):
    return bool(path and folder) and path.startswith(folder + os.sep)


def folder_step(event, arguments):
    """The kind and path of a change to the user's folder or to a backup, or (None, None)."""
    paths = [full_path(arguments[name], arguments[descriptor]) for name, descriptor in CHANGED_PATHS.get(event, ())]
    if event in ("os.rename", "os.remove") and is_below(paths[-1], FOLDER):
        return (None, None) if os.path.basename(paths[-1]) == ".improve-tmp" else ("write", paths[-1])
    changed = next((path for path in paths if is_below(path, BACKUPS)), None)
    return ("backup", changed) if changed else (None, None)


def step_of(event, arguments):
    if event == "subprocess.Popen" and isinstance(arguments[1], (list, tuple)):
        return ("update-ref" if "update-ref" in arguments[1] else None), None
    if event == "os.rename" and isinstance(arguments[1], (str, bytes, os.PathLike)):
        name = os.path.basename(os.fsdecode(arguments[1]))
        if name in FILES:
            return name, os.fsdecode(arguments[1])
    return folder_step(event, arguments) if FOLDER else (None, None)


def is_staging(event, arguments):
    return (event == "open" and isinstance(arguments[0], (str, bytes)) and arguments[2] & os.O_CREAT
            and os.path.basename(os.fsdecode(arguments[0])) == ".improve-tmp")


def run_script(path):
    running_script.append(True)
    try:
        with open(SCRIPT, encoding="utf-8") as script:
            exec(compile(script.read(), SCRIPT, "exec"), {"path": path})
    finally:
        running_script.clear()


def watch(event, arguments):
    if running_script:
        return
    if SCRIPT and is_staging(event, arguments):
        staged.append(True)
        if SCRIPT_AT == f"stage:{len(staged)}":
            run_script(None)
        return
    step, path = step_of(event, arguments)
    if step is None:
        return
    taken.append(step)
    with open(LOG, "a", encoding="utf-8") as log:
        log.write(step + "\n")
    if len(taken) == int(os.environ.get("STUB_KILLED_STEP", "0")):
        os.kill(os.getpid(), signal.SIGKILL)
    if SCRIPT and SCRIPT_AT == f"{step}:{taken.count(step)}":
        run_script(path)


if LOG:
    sys.addaudithook(watch)
