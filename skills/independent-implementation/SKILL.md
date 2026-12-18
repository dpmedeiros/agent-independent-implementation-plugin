---
name: independent-implementation
description: Use for every coding task, before the first edit to code, tests, scripts, hooks or configuration. That includes a feature, a bug fix, a refactor, addressing review comments and a small tweak, work performed through other skills, and a request to read, review or triage that turns into edits. Also use when a project or user requires separate agents for design, defect investigation or independent review.
---

# Independent Implementation

## Choose the task

If assigned a role, perform only that step and return its evidence to the coordinator. The coordinator assigns separate agents in distinct contexts for test writing, production work and subsequent fixes.

Before editing code, each writer applies the [coding standards](references/implement-behavior.md#coding-standards) within their assigned scope.

Read the governing requirements, current work record or request, and project rules. Follow the project's role procedure before writing code or dispatching an agent who can write code. Where the project leaves a step unspecified, use this skill. Recheck authorization before expanding the scope. Apply the project's approval and publication rules separately.

- For a coding task, use the [implementation and fix procedure](references/implement-behavior.md). Assess [independent acceptance coverage](references/acceptance-testing.md#determine-applicability) before production implementation.
- For a delegated design, use the [design procedure](references/delegate-design.md).
- For a delegated defect investigation, use the [defect investigation procedure](references/investigate-defect.md).
- When a project or user requires an independent review, use the [review procedure](references/review.md) to choose the reviewer, qualify the runner, and verify the verdict.

## Coordinate assignments

Use the project's role and deliverable rules. Assigned agents return their results to the engineering coordinator. Before assigning work, use the [handoff and model guidance](references/engineering-roles.md#prepare-a-handoff).

As engineering coordinator, sequence roles and verify handoff evidence within the authorized assignment. When a delivery coordinator assigns the work, return revision-bound results for that workstream.

In the user-facing handoff, start with what changed for the reader or what is holding up the work. Explain what they can do now and which decisions are theirs. Name a hypothetical or simulated case before describing it and say which behavior was observed on the actual revision. Record the exact revision, checks, results, findings and gaps in the project's handoff channel. Show which evidence still applies after changes and follow the project's approval and publication process.

## Close out the implementation

When the work has a reviewed design, complete the [comparison with the candidate](references/review.md#compare-the-candidate-with-the-reviewed-design) before delivery.

Close the user’s implementation unit with the candidate, verified outcome and remaining work. On clean success, that summary completes the closeout. Run the [implementation post-mortem](../implementation-post-mortem/SKILL.md) once for material rework, failure, an unresolved blocker, avoidable user intervention or an explicit request. Individual worker handoffs belong to the unit’s evidence.
