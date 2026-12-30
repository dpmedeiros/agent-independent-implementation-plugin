---
name: prepare-release
description: Prepare a release of this plugin. Use when the user asks for a new version.
---

# Prepare a release

1. Run `sh scripts/check.sh`. Go on when it ends with `check passed`.
2. Raise the version in `plugin.json` and `.claude-plugin/plugin.json`, to the same value.
3. Run `python3 -B -m unittest discover -s tests`, then commit as `Release <version>`.
