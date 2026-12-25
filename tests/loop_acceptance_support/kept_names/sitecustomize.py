"""Put this directory on PYTHONPATH to make files and folders whose names start a certain way impossible to remove.

With STUB_KEPT_PREFIXES set to a JSON list of prefixes, a Python process that removes or renames a file or folder whose
own name starts with one of them gets "Device or resource busy", as for a mount point. The user who runs the tests
doesn't matter, as it would for a permission.
"""

import errno
import json
import os
import sys

KEPT = tuple(json.loads(os.environ.get("STUB_KEPT_PREFIXES", "[]")))


def refuse(event, arguments):
    if event not in ("os.rmdir", "os.remove", "os.rename") or not isinstance(arguments[0], (str, bytes, os.PathLike)):
        return
    if os.path.basename(os.fsdecode(arguments[0])).startswith(KEPT):
        raise OSError(errno.EBUSY, os.strerror(errno.EBUSY), arguments[0])


if KEPT:
    sys.addaudithook(refuse)
