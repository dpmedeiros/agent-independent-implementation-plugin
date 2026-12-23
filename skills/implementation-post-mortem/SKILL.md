---
name: implementation-post-mortem
description: Use when an implementation unit ends with material rework, failure, an unresolved blocker or avoidable user intervention, or when the user explicitly requests a post-mortem.
---

# Implementation post-mortem

Review the unit of work the user asked to implement when the session has reached an outcome. Include sessions that ended with an unresolved blocker. Use the ordinary verification summary for clean delivery unless the user requested a retrospective.

## Get the diagnosis

If the user's message holds the whole record, follow the [diagnosis procedure](references/diagnose.md) yourself.

Otherwise review the current session (`${CLAUDE_SESSION_ID}` on Claude Code) or the earlier session ID or transcript path the user names. A fresh session on the same machine can run the review so the long session doesn't pay for it.

Dispatch `independent-implementation:post-mortem-analyst` as a fresh agent with:

- the session ID or path, and the first request of the unit
- the project root and the absolute path of this skill directory
- existing authorization
- any relevant fact the transcript can't show

Leave out your own diagnosis. When you dispatch, do not run the digest or read the transcript or diagnosis procedure yourself.

- **No usable transcript, or on Codex.** Give a fresh agent the procedure's path and a short factual brief: request, acceptance criteria, sequence of events, check results and log paths. Tell the user who selected the evidence.
- **No agent available.** Say first that the review was not independent, then follow the procedure yourself.

## Present the options

Correct factual errors in the report and label the corrections as yours. Present its short, numbered options and recommend the first route that matches, whoever made the diagnosis:

| Route | Recommend when |
| --- | --- |
| **Handoff plan for a new session** | The fix is in another repository, needs independent review, evals or several user decisions, or this session is close to compaction. |
| **Inline** | The fix needs about five requests or fewer, or this session's latest context is under about 100k tokens. |
| **New subagent** | Any other fix contained in this repository. |

The thresholds are heuristics. A digest measures only the session it reads. Without a context measurement for this session, judge by the fix and say so.

Also offer to **defer**. Carry forward existing authorization for follow-up work, otherwise wait for the user's selection. Choosing inline is the explicit request that the [coordinator boundary](../independent-implementation/SKILL.md#coordinator-boundary) requires.

A handoff plan identifies the edits, dependencies and verification, and names what the new session should run. Put it in the project's handoff channel, else in a file the user can open.
