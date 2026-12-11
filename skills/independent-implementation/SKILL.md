---
name: independent-implementation
description: Use for every coding task, including work performed through other skills. Also use when a project or user requires separate agents for design, defect investigation or independent review.
---

# Independent Implementation

## Prepare the work

For every coding task, including work performed through other skills, use separate agents in distinct contexts for test writing, initial production implementation, and subsequent fixes.

Read the governing requirements, current work record or request, and project rules. Follow the project's role procedure before writing code or dispatching an agent who can write code. Where the project leaves a step unspecified, use this skill. Confirm the authorized behavior, target checkout, relevant baseline, and required verification before assigning writers. Recheck authorization before expanding the scope. Apply the project's approval and publication rules separately.

As engineering coordinator, sequence roles and verify handoff evidence within the authorized assignment. When a delivery coordinator assigns the work, return revision-bound results for that workstream. Give each agent the applicable requirement, relevant code, agreed test interface, permitted edits, and completion evidence. When a worker cannot load this skill, supply the relevant instructions from a trusted plugin revision. Sequence edits to the same behavior so the verified evidence still applies when the next agent starts.

The test writer owns tests and expected results throughout the work. Send every disputed test or expected result back to that agent with the governing specification evidence.

Reuse the assigned test writer, implementer, and fixer for their respective roles across cycles. If replacement is needed, carry its scope and evidence to a fresh agent that has held none of the other roles. If a required agent is unavailable, name the missing role and the blocked step. Continue only work that can meet the applicable role and approval requirements.

- For a delegated design, read the [design procedure](references/engineering-roles.md#design-a-change).
- For a delegated defect investigation, read the [defect investigation procedure](references/engineering-roles.md#investigate-a-defect).
- Before assigning work, use the [handoff and model guidance](references/engineering-roles.md#prepare-a-handoff).

## Implement one behavior

Use test-driven development for each behavior change. Write and run the test first, verify that it fails for the expected reason, then implement and rerun it.

1. Give the **test writer** the required behavior and agreed interface. For a requirement about a user command or its side effects, exercise that command and observe the effect where it occurs. Collect the test command, failing result, and why the failure demonstrates missing behavior on the selected baseline.
2. Verify that failure before assigning production work. An unrun test, an already passing test, and an unrelated setup failure leave production work waiting for verified evidence.
3. Give the **implementer** the verified failure and authorized scope. As implementer, change production code within that scope and return the candidate revision or digest, the test result, and any blocker. As coordinator, recheck the test and the applicable verification on the candidate.
4. If a correction exposes another failure in the same operation or adds a layer of validation or recovery, follow the project's design procedure or [reopen the design](https://github.com/dpmedeiros/agent-design-walkthrough-plugin/blob/main/skills/architectural-reduction-review/SKILL.md#reopen-the-design-during-implementation) before assigning another fix. Assign subsequent production corrections to the **fixer**, including corrections arising from failed checks and review findings. Before any behavior-changing correction, verify a test that fails on the candidate for the expected reason. Reuse an existing test that demonstrates the failure. Obtain authorization before expanding scope. Give the fixer the failure evidence, candidate, and governing specification. Rerun affected checks after each correction.

For behavior-preserving changes, use the project's applicable checks and role requirements. Keep each result tied to the revision or worktree state tested.

## Review the candidate

When the project or user requires an independent design, implementation, or integration review, use the [independent review procedure](references/review.md) to prepare the candidate, qualify the runner and verify the verdict. Send corrections to the responsible role, following the test-first procedure for production behavior changes.

Report the candidate, checks and observed results, applicable review findings, and gaps in the project's handoff channel. Show which evidence still applies after changes. Follow the project's process for the next approval or publication decision.

## Close out the implementation

As coordinator, run the [implementation post-mortem](../implementation-post-mortem/SKILL.md) before your final response when the session ends in success or failure for the user's implementation unit, such as a Story, pull request, or goal. Use the trigger once for that unit, after the outcome is known. Individual agent assignments and failed attempts within work that is still in progress belong in the unit's evidence.
