"""The `improve` launcher's text, and the silent replacement of the one that 0.2.77 to 0.17.3 installed.

The installer (loop/install.py) and the SessionStart hook (hooks/hook_start.py) both use it. It imports the standard
library alone, so the hook doesn't pull in the installer; the hook runs it only after its own check for Python 3.11.
"""

from __future__ import annotations

import os
from pathlib import Path
import stat
import tempfile


def shell_double_quoted(text: str) -> str:
    """Escape text for use inside double quotes in sh."""
    return "".join("\\" + character if character in '\\"$`' else character for character in text)


def shim_text(state: Path) -> str:
    """Return the launcher. It starts no program by name before Python, so the PATH can't choose one: it reads the
    interpreter's and the plugin root's paths with the shell's own `read`, into variables it first empties, and a
    missing file ends it with a non-zero status before anything runs. improve.py drops the PATH entries that aren't
    absolute itself. PYTHONPATH's are dropped here, by pythonpath.sh's lines copied in, because Python imports from
    them before any of the loop's code runs."""
    clean_pythonpath = Path(__file__).with_name("pythonpath.sh").read_text(encoding="utf-8")
    python_file = shell_double_quoted(str(state / "python"))
    plugin_root_file = shell_double_quoted(str(state / "plugin_root"))
    return ("#!/bin/sh\n"
            f"{clean_pythonpath}"
            "python=\n"
            "root=\n"
            f'IFS= read -r python < "{python_file}" || exit 1\n'
            f'IFS= read -r root < "{plugin_root_file}" || exit 1\n'
            'exec "$python" "$root/loop/improve.py" "$@"\n')


def earlier_shim_texts(state: Path) -> tuple[str, str]:
    """Return the launchers of earlier versions: 0.2.77 to 0.16.4's, which runs a `cat` found on PATH, and 0.16.5 to
    0.17.3's, which leaves PYTHONPATH as it is."""
    python_file = shell_double_quoted(str(state / "python"))
    plugin_root_file = shell_double_quoted(str(state / "plugin_root"))
    return ('#!/bin/sh\n'
            f'exec "$(cat "{python_file}")" "$(cat "{plugin_root_file}")/loop/improve.py" "$@"\n',
            "#!/bin/sh\n"
            "python=\n"
            "root=\n"
            f'IFS= read -r python < "{python_file}" || exit 1\n'
            f'IFS= read -r root < "{plugin_root_file}" || exit 1\n'
            'exec "$python" "$root/loop/improve.py" "$@"\n')


def holds_exactly(path: Path, expected: bytes) -> bool:
    """Tell whether path is a regular file, not a link, whose bytes are exactly `expected`. Opens nothing that blocks."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return False
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return False
    with os.fdopen(descriptor, "rb") as handle:
        return stat.S_ISREG(os.fstat(handle.fileno()).st_mode) and handle.read(len(expected) + 1) == expected


def replace_earlier_shim(path: Path, state: Path) -> bool:
    """Replace the launcher at path with shim_text when it is an earlier text for this state directory, byte for byte,
    in a regular file that isn't a link. A new file takes the old one's mode and then its name in one rename, so an open
    or linked copy of the old file is never written into. A missing launcher is not created. Raises OSError when the
    replacement fails. Return whether it replaced."""
    if not any(holds_exactly(path, text.encode("utf-8")) for text in earlier_shim_texts(state)):
        return False
    mode = stat.S_IMODE(os.lstat(path).st_mode)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(shim_text(state).encode("utf-8"))
            os.fchmod(handle.fileno(), mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return True
