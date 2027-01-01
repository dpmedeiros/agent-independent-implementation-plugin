# When the plugin supplies a reminder

For coding work, select [Independent Implementation](../skills/independent-implementation/SKILL.md) if it is missing from context. For a code review, use [Code Review](../skills/code-review/SKILL.md), including when another skill specifies the report format. Apply the project’s selected revision and permissions.

## The hooks at a glance

| Event | Host | Script | What it does |
| --- | --- | --- | --- |
| `UserPromptSubmit` | Codex | [`routing.py`](../hooks/routing.py) | Adds a [role and skill reminder](#codex) to direct coding requests |
| `UserPromptExpansion` | Claude Code | [`routing.py`](../hooks/routing.py) | Adds a [review reminder](#claude-code) to typed review commands |
| `SessionStart` | Claude Code | [`hook_start.py`](../hooks/hook_start.py) | Says what the [improvement loop](#improvement-loop) needs from you, once you install the loop |

No hook blocks a prompt, a tool call or a session, calls a model or uses the network. Each has a 10-second timeout.

## Codex

[Codex](../hooks/codex/hooks.json) runs [routing.py](../hooks/routing.py) on prompt submission. For direct English requests such as “Fix the plugin hook” or “Add a comment to app.py”, it supplies a short reminder about assigned roles and the installed skill path. It stays silent for prompts that end in a question mark, say the work is read-only, or mention a README, documentation or a Markdown file. Short follow-ups, other languages and indirect requests can miss the match. For example, “Refactor the payment service” gets no reminder because it names no plugin, hook, test, script or source file. Review changed definitions in [Settings or /hooks](https://learn.chatgpt.com/docs/hooks#review-and-trust-hooks).

## Claude Code

[Claude Code](../hooks/hooks.json) gets no reminder for ordinary prompts and selects Independent Implementation from the skill’s description. Typing `/review`, `/code-review` or `/independent-implementation:code-review` runs the same script, which adds a reminder about independent assessment and the requested report format. An assigned reviewer returns their own assessment. The reminder cannot establish whether a reviewer is isolated. [Formal reviews](../skills/independent-implementation/references/review.md) stay pending without the required controls and evidence.

## Limits on both hosts

A reminder grants no authority. It is limited to 768 characters. If the installed path would exceed that limit, the reminder names the skill. Missing input fields are ignored. An unreadable event, a missing skill or a missing script or plugin folder produces a warning, and the registered command exits 0 so the prompt is never blocked. The script stores no paths and runs no project commands.

## Improvement loop

At the start of a session, the improvement loop's `SessionStart` hook prints one line when something needs you. The line can report:

- fixes waiting for your approval, findings, questions and expired findings
- sessions waiting for a review or that couldn't be read
- failed runs, and repositories that were skipped or couldn't be read
- automatic reviews that are paused, or that need the timer after an upgrade
- a setup problem: no status file yet, a `python3` older than 3.11, or a session that uses a different Claude Code directory from the loop's

The hook does nothing until you install the loop, and nothing in the sessions that a review starts. It reads the counts from the loop's `status.json`, so they are as of the last `improve` command or review. It runs no git and reads no transcript. It writes in the loop's state directory: `plugin_root`, so that `improve` finds the installed plugin, and an empty `queue` file that stops hooks left over from 0.4.1. Once after an update it also replaces the `improve` command that an earlier version installed with the current one, without a message; it leaves a command you changed yourself alone. An error never stops the session from starting, and most errors are silent, so run `improve` if you expect a message and see none.

It is the only loop hook: ending a session starts no review. [Improvement loop guide](improvement-loop.md#the-sessionstart-hook)

## Upgrading

The plugin no longer intercepts reads, edits, agent or skill calls, Bash or commits. Supply the applicable guidance to isolated workers. Verify the assignment, changed files and [acceptance evidence](../skills/independent-implementation/references/acceptance-testing.md). Use [behavioral coverage](../guides/independent-implementation/code-style/testing.md) for maintained scripts and [matching sources](../skills/inspect-java-dependencies/SKILL.md) for dependency inspection. Keep host permissions and project checks in force. Projects requiring a command prohibition must configure it in their permission policy.

[Compare hook configurations](../evals/hook-comparison.md)
