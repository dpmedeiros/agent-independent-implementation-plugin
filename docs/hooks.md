# When the plugin supplies a reminder

For coding work, select [Independent Implementation](../skills/independent-implementation/SKILL.md) if it is missing from context. For a code review, use [Code Review](../skills/code-review/SKILL.md), including when another skill specifies the report format. Apply the project’s selected revision and permissions.

## Both hosts

[Claude Code](../hooks/hooks.json) and [Codex](../hooks/codex/hooks.json) run [routing.py](../hooks/routing.py) on prompt submission. For direct English requests such as “Fix the plugin hook” or “Add a comment to app.py”, it supplies a short reminder about assigned roles and the installed skill path. Short follow-ups, other languages and indirect requests can miss the match. A reminder grants no authority. In Codex, review changed definitions in [Settings or /hooks](https://learn.chatgpt.com/docs/hooks#review-and-trust-hooks).

The reminder is limited to 768 characters. If the installed path would exceed that limit, the reminder names the skill. Missing input fields are ignored. An unreadable event, a missing skill or a missing script or plugin folder produces a warning, and the registered command exits 0 so the prompt is never blocked. The script stores no paths and runs no project commands.

## Claude Code

Typing `/review`, `/code-review` or `/independent-implementation:code-review` adds a reminder about independent assessment and the requested report format. An assigned reviewer returns their own assessment. The reminder cannot establish whether a reviewer is isolated. [Formal reviews](../skills/independent-implementation/references/review.md) stay pending without the required controls and evidence.

## Improvement loop

At the start of a session, the improvement loop's `SessionStart` hook prints a one-line summary of what needs you, such as fixes waiting for approval, sessions waiting for a review or paused automatic reviews. It does nothing until you install the loop, runs no git, and always lets the session start. It is the only loop hook: ending a session starts no review. [Improvement loop guide](improvement-loop.md#the-sessionstart-hook)

## Upgrading

The plugin no longer intercepts reads, edits, agent or skill calls, Bash or commits. Supply the applicable guidance to isolated workers. Verify the assignment, changed files and [acceptance evidence](../skills/independent-implementation/references/acceptance-testing.md). Use [behavioral coverage](../guides/independent-implementation/code-style/testing.md) for maintained scripts and [matching sources](../skills/inspect-java-dependencies/SKILL.md) for dependency inspection. Keep host permissions and project checks in force. Projects requiring a command prohibition must configure it in their permission policy.

[Compare hook configurations](../evals/hook-comparison.md)
