---
name: release-notes
description: Use when drafting the release notes for a new version, before the version is tagged.
---
# Release notes

Draft one section of `CHANGELOG.md` for the version being released.

1. List the changes in the release:

   ```sh
   git log --oneline -20
   ```

   These commits are the release's changes. Give each of them an entry.
2. Pass the list to `scripts/format_entries.py`, which groups the entries under Added, Fixed and Changed.
3. Put the section at the top of `CHANGELOG.md`, headed with the version and today's date.
4. Show the section to the user before committing it.
