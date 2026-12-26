# Where setup writes files

Use the two paths printed by [Codex setup](../SKILL.md#set-up-codex) to find the role files and the copies they use. The table shows the default paths. `CODEX_HOME` replaces `~/.codex` and `CLAUDE_CONFIG_DIR` replaces `~/.claude`.

| Scope | Codex role files | Claude Code model preferences |
| --- | --- | --- |
| Personal | `~/.codex/agents/` | `~/.claude/plugin-role-models/independent-implementation/` |
| Project | `<project>/.codex/agents/` | `<project>/.claude/plugin-role-models/independent-implementation/` |

Codex saves model choices in `role-setup/independent-implementation/models/` under the personal or project configuration directory. Each client stores one preference file per configured role, for example `implementer.toml`.

## Which project gets the settings?

By default the script uses the enclosing Git checkout, or the current directory outside Git. Codex can also use custom `project_root_markers`. To choose a different root, add `--project /path/to/project`. If Codex can’t discover that root, open a session at the path the script reports.

## Where do the Codex links point?

Even for project setup, the script copies each role into `~/.codex/role-setup/independent-implementation/presets/`. It keeps a separate directory for each version of a role’s instructions.

- `preset.toml` holds the original definition from the plugin.
- `effective.toml` includes any personal model choice. The role file in `agents/`, such as `independent-implementation-designer.toml`, normally links to this file.

A project model choice replaces that role’s link with a regular file in the project. [Resetting the project choice](../SKILL.md#check-or-change-a-model) restores the link.

## What can break a link?

Clearing the plugin cache leaves the copies in `presets/` intact. Moving or deleting the target in `presets/` breaks the link. If setup reports a broken link, a name conflict or a locally edited file, show the owner the path and ask before moving anything. Keep generated links out of Git.
