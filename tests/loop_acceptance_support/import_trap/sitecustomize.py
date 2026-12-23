"""Test hooks that Python loads at startup from PYTHONPATH.

- With IMPORT_TRAP_LOG set, a finder first on sys.meta_path notes imports of tomllib and the loop package,
  wherever they would be found, and lets the normal finders do the import.
- With FAKE_PYTHON_VERSION set to "<major>.<minor>", sys.version_info reports that version, so a script's
  own version check sees an old interpreter.
"""

from collections import namedtuple
import os
import sys

WATCHED = ("tomllib", "loop")
VersionInfo = namedtuple("VersionInfo", "major minor micro releaselevel serial")


class ImportRecorder:
    @staticmethod
    def find_spec(name, path=None, target=None):
        if name.split(".")[0] in WATCHED:
            with open(os.environ["IMPORT_TRAP_LOG"], "a", encoding="utf-8") as log:
                log.write(name + "\n")
        return None


if os.environ.get("IMPORT_TRAP_LOG"):
    sys.meta_path.insert(0, ImportRecorder)

if os.environ.get("FAKE_PYTHON_VERSION"):
    major, minor = (int(part) for part in os.environ["FAKE_PYTHON_VERSION"].split("."))
    sys.version_info = VersionInfo(major, minor, 0, "final", 0)
