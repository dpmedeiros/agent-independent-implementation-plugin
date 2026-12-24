"""Put this directory on PYTHONPATH to make pathlib's checks of one path raise, as Python 3.11 and 3.12 do.

There, Path.is_dir, is_file and exists let PermissionError (and ENOTCONN, from a dropped mount) through; from Python
3.14 on they return False. With STUB_UNREACHABLE_PATH set, they raise PermissionError for that path and everything
under it, on every version. Other ways of looking at the path meet its real permissions, which the caller sets.
"""

import errno
import os
import pathlib

UNREACHABLE = os.environ.get("STUB_UNREACHABLE_PATH")


def refusing(check):
    def checked(self, *arguments, **options):
        if str(self) == UNREACHABLE or str(self).startswith(UNREACHABLE + os.sep):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(self))
        return check(self, *arguments, **options)
    return checked


if UNREACHABLE:
    for name in ("is_dir", "is_file", "exists"):
        setattr(pathlib.Path, name, refusing(getattr(pathlib.Path, name)))
