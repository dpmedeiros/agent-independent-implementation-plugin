---
name: release-notes
description: Write release notes for a version of this plugin. Use when the user asks for release notes or a changelog entry.
---

# Release notes

1. Run `make release-notes VERSION=<version>` to print the commits since the previous tag.
2. Group the commits under Added, Changed and Fixed.
3. Write the result to `RELEASE_NOTES.md` under a heading with the version.
4. Run `python3 -B -m unittest discover -s tests` before you commit.
