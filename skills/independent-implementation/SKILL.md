---
name: independent-implementation
description: Use for every coding task, including work performed through other skills. Also use when a project or user requires separate agents for design, defect investigation or independent review.
---

# Independent Implementation

## Choose the task

For every coding task, including work performed through other skills, use separate agents in distinct contexts for test writing, initial production implementation, and subsequent fixes.

Read the governing requirements, current work record or request, and project rules. Follow the project's role procedure before writing code or dispatching an agent who can write code. Where the project leaves a step unspecified, use this skill. Recheck authorization before expanding the scope. Apply the project's approval and publication rules separately.

- For a coding task, use the [implementation and fix procedure](references/implement-behavior.md) for test writing, initial production work, and subsequent fixes.
- For a delegated design, use the [design procedure](references/delegate-design.md).
- For a delegated defect investigation, use the [defect investigation procedure](references/investigate-defect.md).
- When a project or user requires an independent review, use the [review procedure](references/review.md) to choose the reviewer, qualify the runner, and verify the verdict.

## Coordinate assignments

Use the project's role and deliverable rules. Assigned agents return their results to the engineering coordinator. Before assigning work, use the [handoff and model guidance](references/engineering-roles.md#prepare-a-handoff).

As engineering coordinator, sequence roles and verify handoff evidence within the authorized assignment. When a delivery coordinator assigns the work, return revision-bound results for that workstream.

Report the candidate, checks and observed results, applicable review findings, and gaps in the project's handoff channel. Show which evidence still applies after changes. Follow the project's process for the next approval or publication decision.

## Close out the implementation

As coordinator, run the [implementation post-mortem](../implementation-post-mortem/SKILL.md) before your final response when the session ends in success or failure for the user's implementation unit, such as a Story, pull request, or goal. Use the trigger once for that unit, after the outcome is known. Individual agent assignments and failed attempts within work that is still in progress belong in the unit's evidence.
