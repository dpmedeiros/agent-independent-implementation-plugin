# Hook setup and behavior

## Codex and Conocidex

Review and trust the bundled hooks in `/hooks` or Settings > Hooks. Review changed hooks after an update. [Codex hook trust](https://learn.chatgpt.com/docs/hooks#review-and-trust-hooks) · [Conocidex branch](https://github.com/dpmedeiros/codex/tree/conocidex)

The prompt hook loads the installed Independent Implementation skill before the first model request for a matching plugin or hook change. For a follow-up edit, name the plugin or hook in your request. For other coding tasks, select the skill in the picker or name it in the request. [Codex UserPromptSubmit](https://learn.chatgpt.com/docs/hooks#userpromptsubmit)

## Claude Code

- Before code edits, the hook checks that the agent read the applicable coding guide. The main thread's denied edit of a code file leads with the instruction to delegate, then names the coordinator boundary in the independent-implementation skill, and asks for the guide reads only if the user explicitly asked for the edit. After the reads, the main thread gets a prompt. [`CODE_EXTENSIONS`](../hooks/gate_rules.py) lists the code file extensions.
- Before edits to skills, prompts, or hooks, it checks that the agent read the [authoring guide](../guides/independent-implementation/SKILL_AUTHORING.md). It also covers agent instructions such as `AGENTS.md` and `CLAUDE.md`.
- Coding-agent dispatch checks that the coordinator read the independent implementation guide. Review skill calls check that the reviewer read both review guides.
- A recognized commit that adds a script without a staged or indexed test asks for approval. A staged file whose extension is in `CODE_EXTENSIONS` (which includes `.plist`) or in `TEST_EXTENSIONS` in [`shell_guard.py`](../hooks/shell_guard.py) also counts as a test when it has a conventional test name or sits under a `test/` or `tests/` directory with a matching stem and location, so `tests/job.plist` credits `scripts/job.sh`.
- At the start of a session, the improvement loop's `SessionStart` hook prints a one-line summary of what needs you, such as fixes waiting for approval, sessions waiting for a review or paused automatic reviews. It does nothing until you install the loop, runs no git, and always lets the session start. It is the only loop hook: ending a session starts no review. [Improvement loop guide](improvement-loop.md#the-sessionstart-hook)

The hooks cover specific native tool calls. Follow the written procedures for other operations. An internal read-check error prints a warning and lets the action continue. [Hook verification](../evals/claude-hooks.md)

## Optional Conocidex profile

Use this profile to ask for approval before a commit introduces an untested script. The check uses the staged and indexed tests in the tool’s working directory. The trusted hook holds the commit when approval is unavailable.

### Set up and launch

Use Python 3.9 or later, Unix file locking, and `conocidex` on your `PATH`. From the root of a trusted plugin checkout, choose a dedicated profile outside your worktrees. An existing profile must belong to you, be private, and have no manual `hooks.json`. Profile parents must belong to you or root. A writable shared parent needs a sticky bit, as on `/tmp`.

```sh
profile="$HOME/.conocidex-independent-implementation"
python3 -B hooks/conocidex/install_hooks.py install "$profile"
```

Use the resolved profile path printed by the installer. Configure the provider and credentials in that profile, then install the plugin.

```sh
CODEX_HOME="$profile" conocidex plugin marketplace add dpmedeiros/agent-plugin-marketplace
CODEX_HOME="$profile" conocidex plugin add independent-implementation@agent-plugin-marketplace
python3 -B "$profile/conocidex-hooks.py" run
```

Run the launcher from your project directory. Pass Conocidex arguments after `--`. The launcher enables the hooks and native hook approval. Open `/hooks` to review and trust the user hook.

### Update the plugin

```sh
CODEX_HOME="$profile" conocidex plugin marketplace upgrade agent-plugin-marketplace
CODEX_HOME="$profile" conocidex plugin add independent-implementation@agent-plugin-marketplace
```

The next launch switches to the enabled version and keeps the profile’s provider configuration. Review the updated declaration in `/hooks`. To prepare it without opening a session, run `python3 -B "$profile/conocidex-hooks.py" run --sync-only`. If the launcher reports a missing or disabled plugin, check the installation for this profile.

### Require guide delivery for direct patches

```sh
python3 -B "$profile/conocidex-hooks.py" run --patch-guide-gate
```

The launcher copies the guides into the profile and supplies their text as developer instructions. Omit other arguments that set `developer_instructions`. Close sessions in this profile before switching modes, then review the new declaration in `/hooks`.

The check verifies guide delivery for local root requests on the direct Responses HTTP route. A patch touching code or instruction files needs the applicable guides in that request. Conocidex holds governed patches when proof is unavailable, including on child requests with the current build. Continue following the written procedures for Bash, dispatch, and skill invocation. [Conocidex verification](../evals/README.md#verify-the-conocidex-hooks)

### Manual setup

Use a new profile outside your worktrees and keep the trusted checkout at a stable path.

```sh
python3 -B hooks/conocidex/prepare_profile.py "$profile"
CODEX_HOME="$profile" conocidex --enable hooks --enable pre_tool_use_human_approval
```

For the guide check, pass `--patch-guide-gate` to `prepare_profile.py`. Supply the full generated `developer-instructions.txt` as `developer_instructions` or `thread/start.developerInstructions`. Review the user hook in `/hooks`. Create a fresh profile when the package or guides change. The managed launcher requires a profile without a manual hook declaration.
