# Hook setup and behavior

## Codex

Review and trust the bundled hooks in `/hooks` or Settings > Hooks. Review changed hooks after an update. [Codex hook trust](https://learn.chatgpt.com/docs/hooks#review-and-trust-hooks)

The prompt hook loads the installed Independent Implementation skill before the first model request for a matching plugin or hook change. For a follow-up edit, name the plugin or hook in your request. For other coding tasks, select the skill in the picker or name it in the request. [Codex UserPromptSubmit](https://learn.chatgpt.com/docs/hooks#userpromptsubmit)

On both hosts, writers and reviewers start with [Code Style](../guides/independent-implementation/CODE_STYLE.md). Codex relies on the instructions for these reads.

## Claude Code

- Before code edits, the hook checks that the agent read the applicable coding guide. The main thread's denied edit of a code file leads with the instruction to delegate, then names the coordinator boundary in the independent-implementation skill, and asks for the guide reads only if the user explicitly asked for the edit. After the reads, the main thread gets a prompt. [`CODE_EXTENSIONS`](../hooks/gate_rules.py) lists the code file extensions.
- Before edits to skills, prompts, or hooks, it checks that the agent read the [authoring guide](../guides/independent-implementation/SKILL_AUTHORING.md). It also covers agent instructions such as `AGENTS.md` and `CLAUDE.md`.
- Coding-agent dispatch checks that the coordinator read the independent implementation guide. Review skill calls require [Code Style](../guides/independent-implementation/CODE_STYLE.md). Typed review commands receive a reminder because they produce no Skill event. The guide selects architecture, testing and language references for the change.
- The hook asks for confirmation when a new script has no staged test match or indexed test naming the script. Check actual coverage independently. The filename check recognizes `tests/unit/` and can miss integration tests with unrelated names. A staged file whose extension is in `CODE_EXTENSIONS` (which includes `.plist`) or in `TEST_EXTENSIONS` in [`shell_guard.py`](../hooks/shell_guard.py) also counts as a test when it has a conventional test name or sits under a `test/` or `tests/` directory with a matching stem and location, so `tests/job.plist` credits `scripts/job.sh`.
- At the start of a session, the improvement loop's `SessionStart` hook prints a one-line summary of what needs you, such as fixes waiting for approval, sessions waiting for a review or paused automatic reviews. It does nothing until you install the loop, runs no git, and always lets the session start. It is the only loop hook: ending a session starts no review. [Improvement loop guide](improvement-loop.md#the-sessionstart-hook)

The hooks cover specific native tool calls. Follow the written procedures for other operations. An internal read-check error prints a warning and lets the action continue. [Hook verification](../evals/claude-hooks.md)
