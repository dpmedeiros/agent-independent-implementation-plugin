---
name: independent-implementation
description: Use when starting any coding task, before the first edit to code, tests, scripts, hooks or configuration, and when diagnosing a job, test, deployment or running system that fails or hangs. Coding tasks include features, bug fixes, refactors, review fixes, small edits, work through other skills, and read-only requests that turn into edits. Also use when a project or user requires separate agents for design, defect investigation or independent review.
---

# Independent Implementation

## Choose the task

Read the authorized request or work record, governing requirements and project role rules before writing or assigning work. Apply the project's separate approval and publication rules. A request to publish or release does not by itself authorize merging pull requests the user has not approved for merging. Name the pull requests you would merge and get the user's approval before merging any of them, even after independent review and CI pass or the user waives a blocked check, unless the user or a standing user or project instruction already covers those merges. Recheck authorization before expanding scope. If you were not assigned a role, you are the [coordinator](#coordinator-boundary).

- **Coding.** Follow the [implementation and fix procedure](references/implement-behavior.md). Each writer reads the [coding standards](references/implement-behavior.md#coding-standards) before editing. Assess [independent acceptance coverage](references/acceptance-testing.md#determine-applicability) before production implementation.
- **Delegated design.** Follow the [design procedure](references/delegate-design.md).
- **Unexpected failure.** When a check, job or running system fails for an unknown reason, the coordinator follows the [coordinator boundary](#coordinator-boundary) to decide whether to dispatch the defect investigator.
- **Assigned defect investigator.** If you were assigned the investigator role, follow the [investigation procedure](references/investigate-defect.md).
- **Review.** Use [Code Review](../code-review/SKILL.md) for every code review, including one run through another skill. For formal reviews and before acting on findings, including after context compaction, read [Independent review](references/review.md).

## Coordinator boundary

Unless you were assigned a role, you are the coordinator. The coordinator reads files, runs existing commands and tests, compares results with the frozen evidence and relays reports. It writes no file that runs or configures anything, however small or temporary: code, tests, scripts, hooks, configuration, instruction files, scheduler and service definitions, probes and one-off experiment harnesses. Assign each to a role under [Keep the coding roles independent](references/implement-behavior.md#keep-the-coding-roles-independent). Make such an edit, or investigate a defect, yourself only if the user explicitly asks you to do that. The rule covers a file you create or edit through any tool or any command. You may still run routine Git moves, verification commands and publication commands such as a push or a pull request, even when they write files such as build outputs.

As coordinator, when a check, job or running system fails unexpectedly and the cause is unknown, rerun the failing command yourself once and read its output before dispatching the investigator, but only if it is a read-only or idempotent check within your authorization. If reading the files or the rerun settles the cause, report it with its evidence and do not dispatch the investigator. If the check does not qualify for a rerun, or the rerun reaches its time limit or leaves the cause unknown, dispatch the defect investigator without a further rerun, with a bounded handoff of observed facts and without your hypotheses ([procedure](references/investigate-defect.md)). Stop the rerun after 60 seconds, or after the command's known normal run time if that is longer, and hand over the timeout as an observed fact. After the rerun, you may still read files, but run no further diagnostic commands or experiment variants yourself, except where the first paragraph allows it. An expected test-first failure or a failure with a known cause stays in the [implementation and fix procedure](references/implement-behavior.md#implement-one-behavior).

As coordinator, treat a hook or tool message as a stop signal when it asks you to delegate or names the coordinator boundary. Reread this section instead of meeting the message's precondition and retrying, except where the first paragraph allows the edit. A message that only gates dispatching an agent is not a stop signal, so meet its precondition and dispatch.

## Coordinate assignments

The engineering coordinator sequences separate agents in distinct contexts for test writing, production work and subsequent fixes. Use the [handoff and model guidance](references/engineering-roles.md#prepare-a-handoff) before dispatch. Assigned agents perform only their role and return revision-bound evidence to the coordinator. The coordinator verifies what still applies before using it or passing it to a delivery coordinator.

Before briefing a designer, and before sending back several blocking findings or a repeated kind of finding from any review, load `design-walkthrough:architectural-reduction-review` if it is available. Name the assumption or mechanism the findings share, and compare removing it with fixing each one. If they share none, assign the fixes.

For the user-facing handoff, lead with what changed or the blocker. State what the owner can do and which decisions they hold. Label hypothetical or simulated cases before the details and identify what was observed on the actual revision. Record that revision, checks, findings and gaps in the project's handoff channel.

## Close out the implementation

When the work has a reviewed design, complete the [comparison with the candidate](references/review.md#compare-the-candidate-with-the-reviewed-design) before delivery.

Close the user’s implementation unit with the candidate, verified outcome and remaining work. On clean success, that summary completes the closeout. Run the [implementation post-mortem](../implementation-post-mortem/SKILL.md) once for material rework, failure, an unresolved blocker, avoidable user intervention or an explicit request. Individual worker handoffs belong to the unit’s evidence.
