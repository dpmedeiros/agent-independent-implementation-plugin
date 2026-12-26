---
name: setup-engineering-roles
description: Use when setting up the designer, implementer and defect investigator in Codex or refreshing them after an Independent Implementation plugin upgrade. Also use to check, change or reset a role’s model in Codex or Claude Code.
---

# Set up engineering roles

The **designer** proposes a change, the **implementer** makes it, and the **defect investigator** reproduces a failure. This skill configures those three agents. For routine assignments, skip setup. The coordinator must run the [read-only `dispatch` lookup](../independent-implementation/references/engineering-roles.md#select-the-configured-role) before assigning one of these roles. The plugin’s hooks do not enforce that step.

- **Codex** looks for named agents in its configuration directories. Installing the plugin gives you the skills. Run setup to put the three role definitions where Codex can find them.
- **Claude Code** reads the enabled plugin’s `agents/` directory directly. Open a fresh session after installation. You can skip this skill unless you want to check or change a model.

If the client is unclear, ask. Run the installed [setup script](scripts/setup_roles.py) from the target project with Python 3.11 or later. In the examples, `$script` is its absolute path. Writes require POSIX file locking and symlinks.

## Make the roles available in Codex

> Set up the engineering roles in Codex for this project. Keep the default models.

Choose `project` for this checkout or `personal` for all projects using this profile. Ask if the scope is unclear.

```sh
python3 -B "$script" setup --client codex --scope project
```

**After a plugin upgrade**, rerun the same command from the updated plugin for each scope you already use. Setup refreshes the role instructions and keeps saved model choices.

Report both [directories](#where-settings-go) printed by setup. Ask the user to open a **fresh Codex session**. Check that the available roles include all three names.

- `independent-implementation-designer`
- `independent-implementation-implementer`
- `independent-implementation-defect-investigator`

Project roles require Codex to trust and load the project settings. Leave trust decisions to the user.

## Check or change a model

Run `show` first. Omit `--role` to see all three. Use `codex` or `claude` for the client and `designer`, `implementer` or `defect-investigator` for the role.

```sh
python3 -B "$script" show --client claude --role implementer
```

The project setting wins over the personal setting. With neither, the role uses its packaged model. Change only the requested role and scope. Ask for missing choices and follow the project’s model and billing rules.

**Claude Code** reads `model:` from the role’s Markdown file, such as [implementer.md](../../agents/implementer.md). A saved preference leaves that file untouched. When a preference applies, the coordinator must pass the [model alias](https://code.claude.com/docs/en/sub-agents#choose-a-model) (`sonnet`, `opus`, `haiku` or `fable`) in `Agent.model`. A direct call that skips this step can use the packaged model instead. Check `/tasks` to see the model actually running.

**Use Sonnet for the implementer in this project**

```sh
python3 -B "$script" set --client claude --scope project --role implementer --model sonnet
```

**Go back to the personal or packaged model**

```sh
python3 -B "$script" reset --client claude --scope project --role implementer
```

Report the role, expected model and source from the output. Reset removes only a saved preference. In Codex, start a fresh session after `set` or `reset`. Verify the running model when the agent starts.

## Where settings go

| Scope | Codex role files | Claude Code model preferences |
| --- | --- | --- |
| Personal | `~/.codex/agents/` | `~/.claude/plugin-role-models/independent-implementation/` |
| Project | `<project>/.codex/agents/` | `<project>/.claude/plugin-role-models/independent-implementation/` |

`CODEX_HOME` and `CLAUDE_CONFIG_DIR` replace the respective personal directories. For a different root or a non-Git project, add `--project /path/to/project`. If Codex cannot discover that root, open the session at the path the script reports.

### What happens to the links after an upgrade?

Codex setup copies the plugin’s role definitions into `~/.codex/role-setup/independent-implementation/presets/`, even for project setup. For each role it saves the original as `preset.toml` and writes the configured version as `effective.toml`. The file in `agents/`, for example `independent-implementation-designer.toml`, links to that configured copy.

Clearing the plugin cache leaves these copies intact. Moving or deleting the preset directory breaks the links. Keep generated links out of Git. Ask the owner before moving conflicting or locally edited files.

Codex saves model choices under `role-setup/independent-implementation/models/` in the chosen scope. A project override replaces that role’s link with a regular file. Reset restores the link.
