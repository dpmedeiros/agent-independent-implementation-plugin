"""Drop the PYTHONPATH entries that aren't absolute, for a script that Python was started with directly.

The scripts import this before any other module, so it imports only `os` and `sys`, which Python already holds. The
launcher and the hook registration use pythonpath.sh, which does the same before Python starts.
"""

import os
import sys


def absolute(path: str) -> str:
    try:
        return os.path.abspath(path)
    except OSError:  # The working directory is gone.
        return path


def keep_absolute_entries() -> None:
    """Drop every PYTHONPATH entry that isn't absolute from this process's environment, so no program the loop starts
    gets one, and from sys.path, where Python has already made each absolute against the working directory. Absolute
    entries keep their order, and an unset PYTHONPATH stays unset."""
    value = os.environ.get("PYTHONPATH")
    if value is None:
        return
    entries = value.split(os.pathsep)
    kept = [entry for entry in entries if os.path.isabs(entry)]
    if kept:
        os.environ["PYTHONPATH"] = os.pathsep.join(kept)
    else:
        del os.environ["PYTHONPATH"]
    dropped = {absolute(entry) for entry in entries if not os.path.isabs(entry)} - {absolute(entry) for entry in kept}
    dropped.discard(os.path.dirname(os.__file__))  # Without the standard library's folder nothing else imports.
    sys.path[:] = [path for path in sys.path if absolute(path) not in dropped]
