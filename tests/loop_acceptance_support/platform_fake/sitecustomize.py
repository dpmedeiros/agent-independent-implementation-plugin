"""Make a Python process believe it runs on another platform, loaded from PYTHONPATH at startup.

- With FAKE_PLATFORM set to a key of FAKES, `sys.platform` is that key and `platform.system()` returns its value.
  Tool lookups still use PATH, which the test controls.
- With FAKE_MISSING_MODULES set to module names separated by commas, importing one of them raises ImportError, as
  `fcntl` does on Windows.
- With FAKE_PYTHON_VERSION set to "<major>.<minor>", sys.version_info reports that version, as in import_trap.
"""

from collections import namedtuple
import os
import sys

FAKES = {"linux": "Linux", "darwin": "Darwin", "win32": "Windows", "cygwin": "CYGWIN_NT-10.0", "freebsd14": "FreeBSD"}
VersionInfo = namedtuple("VersionInfo", "major minor micro releaselevel serial")

if os.environ.get("FAKE_PLATFORM") in FAKES:
    # These choose their implementation from sys.platform when first imported, so load the real platform's first.
    import argparse  # noqa: F401
    import platform
    import shutil  # noqa: F401
    import subprocess  # noqa: F401
    import tempfile  # noqa: F401

    sys.platform = os.environ["FAKE_PLATFORM"]
    platform.system = lambda: FAKES[sys.platform]

for name in filter(None, os.environ.get("FAKE_MISSING_MODULES", "").split(",")):
    sys.modules[name] = None

if os.environ.get("FAKE_PYTHON_VERSION"):
    major, minor = (int(part) for part in os.environ["FAKE_PYTHON_VERSION"].split("."))
    sys.version_info = VersionInfo(major, minor, 0, "final", 0)
