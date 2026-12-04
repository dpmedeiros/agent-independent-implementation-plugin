---
name: independent-implementation
description: Use when a project or user requires separate agents for test-driven implementation, production fixes, and any required independent review.
---

# Independent Implementation

## Prepare the work

Read the governing requirements, current work record or request, and project rules. Confirm the authorized behavior, target checkout, relevant baseline, and required verification before assigning writers. Recheck authorization before expanding the scope. Apply the project's approval and publication rules separately.

As coordinator, manage scope, assign roles, and verify handoff evidence. Keep test writing, initial production implementation, and subsequent production fixes with distinct agents in separate contexts. Give each the applicable requirement, relevant code, agreed test interface, permitted edits, and completion evidence. Sequence edits to the same behavior so the verified evidence still applies when the next agent starts.

The test writer owns tests and expected results throughout the work. Send every disputed test or expected result back to that agent with the governing specification evidence.

Reuse the assigned agent for its role across cycles. If replacement is needed, carry its scope and evidence to a fresh agent that has held none of the other roles. If a required agent is unavailable, name the missing role and the blocked step. Continue only work that can meet the applicable role and approval requirements.

## Implement one behavior

Use test-driven development for each behavior change. Write and run the test first, verify that it fails for the expected reason, then implement and rerun it.

1. Give the **test writer** the required behavior and agreed interface. Collect the test command, failing result, and why the failure demonstrates missing behavior on the selected baseline.
2. Verify that failure before assigning production work. An unrun test, an already passing test, and an unrelated setup failure leave production work waiting for verified evidence.
3. Give the **implementer** the verified failure and authorized scope. This agent changes production code to meet the requirement. Recheck the test and the applicable verification on the candidate.
4. Assign subsequent production corrections to the **fixer**, including corrections arising from failed checks and review findings. Before any behavior-changing correction, verify a test that fails on the candidate for the expected reason. Reuse an existing test that demonstrates the failure. Obtain authorization before expanding scope. Give the fixer the failure evidence, candidate, and governing specification. Rerun affected checks after each correction.

For behavior-preserving changes, use the project's applicable checks and role requirements. Keep each result tied to the revision or worktree state tested.

## Review the candidate

When the project or user requires independent implementation review, give a separate read-only reviewer the exact candidate diff, governing requirements, applicable design, and current verification results. Ask for material divergences, missing verification, and stale evidence. Send corrections to the responsible role and have the reviewer recheck affected changes. Keep the review handoff pending while a required reviewer, material finding, or prerequisite check is outstanding.

Report the candidate, checks and observed results, applicable critic findings, and gaps in the project's handoff channel. Show which evidence still applies after changes. Follow the project's process for the next approval or publication decision.
