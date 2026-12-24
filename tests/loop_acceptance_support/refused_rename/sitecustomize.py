"""Put this directory on PYTHONPATH to make every write of one file fail, as on a full disk.

With STUB_REFUSED_FILE set, a Python process that opens that path for writing, or renames another file onto it, gets
"No space left on device". Reading it, and removing it, still work.
"""

import errno
import os
import sys

REFUSED = os.environ.get("STUB_REFUSED_FILE")


def refuse(event, arguments):
    is_write = event == "open" and isinstance(arguments[2], int) and arguments[2] & (os.O_WRONLY | os.O_RDWR)
    target = arguments[0] if is_write else arguments[1] if event == "os.rename" else None
    if isinstance(target, (str, bytes, os.PathLike)) and os.fsdecode(target) == REFUSED:
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), REFUSED)


if REFUSED:
    sys.addaudithook(refuse)
