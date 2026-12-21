---
name: setup-engineering-roles
description: Identify whether a running Linux session uses stock Codex or conocidex. Register this plugin's engineering roles on stock Codex or inspect, change, or reset the personal or project model for its designer, implementer, or defect investigator on Codex, conocidex, or Claude Code.
---

# Set up engineering roles

Use the installed skill's [setup command](scripts/setup_roles.py) with Python 3.11 or later. Configuration writes require a POSIX system with file locking and symbolic links, such as Linux or macOS. Run it from the target project, using its absolute script path. For a non-Git project or a different project root, pass `--project /path/to/project`. The output identifies that profile and its saved choice. If the session starts below a non-Git project and Codex cannot discover the root, open the session at the reported root to use its settings.

## Identify the running client

From the current Linux Codex session, run the installed [session runtime check](scripts/session_runtime.py) by absolute path.

```sh
python3 -B /absolute/path/to/scripts/session_runtime.py
```
It identifies the app server by comparing its executable with retained paired releases. If the check sees only a sandbox helper, repeat the same read-only command with host process visibility when authorized. Report `unknown` if the evidence remains inconclusive and ask which client to configure.

## Configure a role

Use `show` first to inspect the personal and project choices and the expected model. Set only the requested role at the requested scope. If either the model or scope is undecided, ask. For example, from this skill's directory with the target project supplied explicitly:

```sh
python3 -B scripts/setup_roles.py show --client claude --project "$project" --role implementer
python3 -B scripts/setup_roles.py set --client claude --project "$project" --scope project --role implementer --model sonnet
python3 -B scripts/setup_roles.py reset --client claude --project "$project" --scope project --role implementer
```

- **Stock Codex** (`--client codex`). Run `setup --client codex --scope personal` to register all three aliases, or choose `project` for just this checkout. Start a fresh stock Codex session after `setup`, `set`, or `reset` before dispatching the role. The model on disk remains an expectation until the host reports the running child’s model. Rerun setup from the updated package for each installed scope after a plugin upgrade. Setup uses machine-local links under `agents/` and a separate cached copy of each distinct packaged preset under the personal profile's `role-setup/`. Changing a personal model updates each cached copy while preserving its instructions, effort and registered release. A reset with no saved override leaves the registration as it was. A project override gets its own definition. Resetting it restores inheritance. Keep generated links local to the installation. An occupied name or locally edited generated file needs the owner's decision.
- **[Conocidex](https://github.com/dpmedeiros/codex/tree/conocidex) with native plugin roles** (`--client conocidex`). Enable the plugin and start a fresh session. The fork reads each plugin-scoped model preference from `plugin-role-models/independent-implementation/<role>.toml` under the active profile or trusted project's `.codex/`. Confirm the scoped role appears in this host's catalog before using it.
- **Claude Code** (`--client claude`). Enable the plugin. Save a supported Agent model alias (`sonnet`, `opus`, `haiku` or `fable`) for a scoped dispatch. A reset allows the lower scope or packaged model to apply. Follow the project's model and billing authorization. [Claude model selection](https://code.claude.com/docs/en/sub-agents#choose-a-model)

Report the expected role, model and source from the command output. Codex project choices require a trusted, loaded configuration layer. For stock Codex, run dispatch from the session’s working directory so the check includes nested configuration. If trust comes from managed settings or the host uses custom discovery settings, verify the active configuration layers with the host before dispatch. If the command holds dispatch because it cannot establish which registration is active, keep the assignment pending. Leave trust decisions to the user. Use the [engineering handoff](../independent-implementation/references/engineering-roles.md#select-the-configured-role) to dispatch the assignment and verify the actual role and model.
