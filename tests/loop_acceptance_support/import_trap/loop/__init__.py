"""A loop package that records being imported in place of the plugin's own."""

import os

with open(os.environ["IMPORT_TRAP_LOG"], "a", encoding="utf-8") as log:
    log.write("trap loop\n")
