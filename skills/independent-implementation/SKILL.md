---
name: independent-implementation
description: Use for every coding task, before the first edit to code, tests, scripts, hooks or configuration. That includes a feature, a bug fix, a refactor, addressing review comments and a small tweak, work performed through other skills, and a request to read, review or triage that turns into edits. Also use when a project or user requires separate agents for design, defect investigation or independent review.
---

# Independent Implementation

## Choose the task

Read the authorized request or work record, governing requirements and project role rules before writing or assigning work. Apply the project's separate approval and publication rules. Recheck authorization before expanding scope.

- **Coding.** Follow the [implementation and fix procedure](references/implement-behavior.md). Each writer reads the [coding standards](references/implement-behavior.md#coding-standards) before editing. Assess [independent acceptance coverage](references/acceptance-testing.md#determine-applicability) before production implementation.
- **Delegated design.** Follow the [design procedure](references/delegate-design.md).
- **Delegated defect investigation.** Follow the [investigation procedure](references/investigate-defect.md).
- **Independent review.** When the project or user requires it, [select the reviewer, qualify the runner and verify the verdict](references/review.md).

## Coordinate assignments

The engineering coordinator sequences separate agents in distinct contexts for test writing, production work and subsequent fixes. Use the [handoff and model guidance](references/engineering-roles.md#prepare-a-handoff) before dispatch. Assigned agents perform only their role and return revision-bound evidence to the coordinator. The coordinator verifies what still applies before using it or passing it to a delivery coordinator.

For the user-facing handoff, lead with what changed or the blocker. State what the owner can do and which decisions they hold. Label hypothetical or simulated cases before the details and identify what was observed on the actual revision. Record that revision, checks, findings and gaps in the project's handoff channel.

## Close out the implementation

When the work has a reviewed design, complete the [comparison with the candidate](references/review.md#compare-the-candidate-with-the-reviewed-design) before delivery.

Close the user’s implementation unit with the candidate, verified outcome and remaining work. On clean success, that summary completes the closeout. Run the [implementation post-mortem](../implementation-post-mortem/SKILL.md) once for material rework, failure, an unresolved blocker, avoidable user intervention or an explicit request. Individual worker handoffs belong to the unit’s evidence.
