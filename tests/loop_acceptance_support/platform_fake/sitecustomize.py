"""Make a Python process believe it runs on another platform, loaded from PYTHONPATH at startup.

With FAKE_PLATFORM=linux, `sys.platform` is "linux" and `platform.system()` returns "Linux"; with
FAKE_PLATFORM=darwin, they are "darwin" and "Darwin". Either platform's code path then runs on any test
machine. Tool lookups still use PATH, which the test controls.
"""

import os
import sys

FAKES = {"linux": "Linux", "darwin": "Darwin"}

if os.environ.get("FAKE_PLATFORM") in FAKES:
    import platform

    sys.platform = os.environ["FAKE_PLATFORM"]
    platform.system = lambda: FAKES[sys.platform]
