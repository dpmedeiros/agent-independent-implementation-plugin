---
name: implementation-post-mortem
description: Use when an implementation unit ends with material rework, failure, an unresolved blocker or avoidable user intervention, or when the user explicitly requests a post-mortem.
---

# Implementation post-mortem

Review the requested unit of work once it reaches an outcome, including an unresolved blocker. For clean delivery, use the verification summary unless the user requested a retrospective.

## Get the diagnosis

By default, follow the [diagnosis procedure](references/diagnose.md) yourself, including for an earlier session ID or transcript path the user names. For the current session, use your own conversation, not its saved transcript, unless compaction removed part of the unit.

Dispatch a fresh `independent-implementation:post-mortem-analyst` only when the user asks for an independent or separate review, the evidence is spread across many subagents, or this session lost part of the unit to compaction. Give it:

- the session ID (`${CLAUDE_SESSION_ID}` for this session on Claude Code) or path, and the unit's first request
- the project root and this skill directory's absolute path
- existing authorization
- facts the transcript can't show

Leave out your own diagnosis. After dispatching, do not run the digest or open the transcript or diagnosis procedure, even to check the report.

When a dispatch condition holds:

- **No usable transcript, on Codex, or the analyst asks for a brief.** Give a fresh agent the procedure's path and a factual brief: request, acceptance criteria, sequence of events, check results and log paths. If you never saw the session, ask the user for them. Tell the user who selected the evidence.
- **No agent available.** Follow the procedure yourself. If the user asked for independence, say first that this review lacks it.

## Present the options

In an agent's report, correct only what you already know is wrong and label the corrections as yours. Ask the agent about a doubtful claim. If you can't, mark it unconfirmed.

Tell the user the outcome, causes and measurements that matter, then the short, numbered options. If there are any, show all four choices for making the fix: the routes below and **defer**. Recommend only the first route that matches, with your reason.

| Route | Recommend when |
| --- | --- |
| **Handoff plan for a new session** | The fix is in another repository, needs independent review, evals or several user decisions, or this session is close to compaction. |
| **Inline** | The fix needs about five requests or fewer, or this session's latest context is under about 100k tokens. |
| **New subagent** | Any other fix. Without agents, recommend the handoff plan. |

The thresholds are heuristics. If no digest measured this session, judge by the fix and say so.

Carry forward existing authorization, otherwise wait for the user's selection. Choosing inline is the explicit request that the [coordinator boundary](../independent-implementation/SKILL.md#coordinator-boundary) requires.

A handoff plan names the edits, dependencies, verification and what the new session should run. Put it in the project's handoff channel, else in a file the user can open.
