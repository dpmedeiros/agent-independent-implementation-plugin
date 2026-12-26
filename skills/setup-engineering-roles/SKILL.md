---
name: setup-engineering-roles
description: Use when setting up the designer, implementer and defect investigator in Codex or refreshing them after an Independent Implementation plugin upgrade. Also use to check, change or reset a role’s model in Codex or Claude Code.
---

# Set up engineering roles

Independent Implementation uses three agents. The **designer** proposes a change, the **implementer** writes production code and the **defect investigator** reproduces a failure.

**Codex** discovers skills in the plugin and looks for named agents in its own configuration directories. Run setup after installation to make all three agents available. Setup keeps its own copies of the role definitions, so clearing the plugin cache leaves them intact. After a plugin upgrade, [refresh those copies](#refresh-codex-after-an-upgrade).

**Claude Code** reads the agents directly from the enabled plugin. Open a fresh session after installing or upgrading it. You only need this skill to [check, change or reset a model](#check-or-change-a-model).

If the roles are ready and you’re assigning work, skip setup and [select the configured role](../independent-implementation/references/engineering-roles.md#select-the-configured-role).

## Before running a command

Run the installed [setup script](scripts/setup_roles.py) from the target project with Python 3.11 or later. In the examples, `$script` is its absolute path. Writes require POSIX file locking and symbolic links.

For setup or model changes, use `--scope project` for this checkout or `--scope personal` for all projects using this profile. Ask the user if a required choice is unclear. For a different project root, see [how the script finds the project](references/role-files.md#which-project-gets-the-settings).

## Set up Codex

> Set up the engineering roles in Codex for this project. Keep the default models.

For project roles to appear, Codex must trust the project and load its settings. Let the user decide whether to trust it.

```sh
python3 -B "$script" setup --client codex --scope project
```

Report the [role and preset directories](references/role-files.md) printed by setup. Keep generated links out of Git. For [broken links or file conflicts](references/role-files.md#what-can-break-a-link), ask the owner before moving anything.

Ask the user to open a fresh Codex session. Verify that all three names appear in the available agents.

- `independent-implementation-designer`
- `independent-implementation-implementer`
- `independent-implementation-defect-investigator`

## Refresh Codex after an upgrade

> I upgraded Independent Implementation. Refresh my personal roles and the ones in this project. Keep my model choices.

Repeat [setup](#set-up-codex) from the updated plugin for each scope already in use. In this example, run it once with `--scope personal` and once with `--scope project` in this checkout. Setup preserves saved model choices. Check the roles in a fresh session.

## Check or change a model

A project choice takes priority over your personal choice. If neither exists, the role uses the model bundled with the plugin.

> Which model will the Claude Code implementer use in this project, and why?

Run `show` first. Set `--client` to `codex` or `claude`. Choose `designer`, `implementer` or `defect-investigator` for `--role`, or omit it to check all three.

```sh
python3 -B "$script" show --client claude --role implementer
```

Report the role, expected model and source. Change only the requested role and scope. Follow the project’s model and billing rules.

For Claude Code, choose a [model alias](https://code.claude.com/docs/en/sub-agents#choose-a-model) (`sonnet`, `opus`, `haiku` or `fable`). The script saves your choice separately from the `model:` default in the [role definition](../../agents/implementer.md).

> Use Sonnet for the Claude Code implementer in this project.

```sh
python3 -B "$script" set --client claude --scope project --role implementer --model sonnet
```

> Use my usual model again for the Claude Code implementer. Remove only this project’s override.

```sh
python3 -B "$script" reset --client claude --scope project --role implementer
```

Reset removes only the selected preference. After `set` or `reset`, report which model now applies and why. For Codex, ask the user to start a fresh session after either change. When the agent starts, [verify the running model](../independent-implementation/references/engineering-roles.md#select-the-configured-role).
