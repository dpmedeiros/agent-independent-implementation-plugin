"""A tomllib that shadows the standard one. It records the import and, if asked, fails like an old Python."""

import os

with open(os.environ["IMPORT_TRAP_LOG"], "a", encoding="utf-8") as log:
    log.write("trap tomllib\n")

if os.environ.get("IMPORT_TRAP_RAISE") == "1":
    raise ImportError("No module named 'tomllib'")
