# Skill authoring

- Keep a skill short. Name only commands and files that exist in the repository.
- Check each command in a skill against the repository before you write it.
- Every package change bumps `version` in both `plugin.json` and `.claude-plugin/plugin.json`, to the same value.
- Run the tests with `python3 -B -m unittest discover -s tests`.
