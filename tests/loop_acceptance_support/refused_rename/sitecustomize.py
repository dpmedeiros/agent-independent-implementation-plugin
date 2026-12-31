"""Put this directory on PYTHONPATH to make every write of one file fail, as on a full disk.

With STUB_REFUSED_FILE set, a Python process that opens that path for writing, or renames another file onto it, gets
"No space left on device". Reading it, and removing it, still work. STUB_REFUSED_REPLACEMENT refuses only the
rename onto its path, so lines can still be appended to the file.
"""

import errno
import os
import sys

REFUSED = os.environ.get("STUB_REFUSED_FILE")
REPLACEMENT = os.environ.get("STUB_REFUSED_REPLACEMENT")


def refuse(event, arguments):
    is_write = event == "open" and isinstance(arguments[2], int) and arguments[2] & (os.O_WRONLY | os.O_RDWR)
    target = arguments[0] if is_write else arguments[1] if event == "os.rename" else None
    if not isinstance(target, (str, bytes, os.PathLike)):
        return
    path = os.fsdecode(target)
    if path == REFUSED or event == "os.rename" and path == REPLACEMENT:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), path)


if REFUSED or REPLACEMENT:
    sys.addaudithook(refuse)
