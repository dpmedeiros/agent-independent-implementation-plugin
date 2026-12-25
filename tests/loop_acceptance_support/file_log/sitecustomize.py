"""Put this directory on PYTHONPATH to log, in order, which files a Python process writes, and to refuse a removal.

- With STUB_FILE_LOG set, each file created, opened for writing or renamed into place appends its name, without its
  folder, as one line. A name used through a folder's descriptor is logged like any other.
- With STUB_KEPT_NAME set, removing or renaming a file or folder of that name fails with "Device or resource busy", as
  for a mount point.
"""

import errno
import os
import sys

LOG, KEPT = os.environ.get("STUB_FILE_LOG"), os.environ.get("STUB_KEPT_NAME")
WRITING = os.O_WRONLY | os.O_RDWR | os.O_CREAT


def name_of(path):
    return os.path.basename(os.fsdecode(path)) if isinstance(path, (str, bytes, os.PathLike)) else None


def written_name(event, arguments):
    if event == "open" and isinstance(arguments[2], int) and arguments[2] & WRITING:
        return name_of(arguments[0])
    return name_of(arguments[1]) if event == "os.rename" else None


def watch(event, arguments):
    if KEPT and event in ("os.rmdir", "os.remove", "os.rename") and name_of(arguments[0]) == KEPT:
        raise OSError(errno.EBUSY, os.strerror(errno.EBUSY), KEPT)
    name = written_name(event, arguments) if LOG else None
    if name and name != os.path.basename(LOG):
        descriptor = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        os.write(descriptor, f"{name}\n".encode("utf-8", "surrogateescape"))
        os.close(descriptor)


if LOG or KEPT:
    sys.addaudithook(watch)
