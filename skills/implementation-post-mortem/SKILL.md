---
name: implementation-post-mortem
description: Use when an implementation unit ends with material rework, failure, an unresolved blocker or avoidable user intervention, or when the user explicitly requests a post-mortem.
---

# Implementation post-mortem

Review the unit of work the user asked to implement when the session has reached an outcome. Include sessions that ended with an unresolved blocker. Use the ordinary verification summary for clean delivery unless the user requested a retrospective.

## Establish what happened

Use the request, acceptance criteria, conversation, handoffs, and available check results or logs. Identify the intended outcome, what was delivered and verified, and any unfinished work. Record the evidence for success, partial delivery, failure, or a blocker.

When turn count or elapsed time helps explain the outcome, use the available conversation and timestamps. Identify which turns required the user to repeat a request, correct a direction, or resolve an avoidable ambiguity. Measure elapsed time from the initial request to the outcome. If goal tracking started later, report its duration separately. Use timestamps to identify material waits for tools, agents, checks, or user input where the record supports it. Report missing or partial measurements as such. Judge excess against a stated expectation, a comparable run, or concrete avoidable rework or delay.

## Diagnose the causes

Trace each material problem to the earliest decision, instruction, or condition the evidence supports. Describe how it led to the observed failure, rework, or delay. Check for these causes:

- Agent direction, including a loaded skill, conflicting guidance, or the coordinator's interpretation of a rule. Identify the instruction and its source, and check what it actually required at the time.
- Missing or ambiguous requirements, or a specification that prescribed a route beyond what the desired behavior or a real constraint required.
- Lost context after compaction or handoff, confusion about priorities, or drift from the user's goal. Identify the requirement or decision that dropped out and where it mattered.
- Execution problems such as repeated retries, tooling or environment constraints, or a mismatch between the assignment and the effective model or reasoning effort.

When a defect survives an earlier check, trace the governing requirement through the scenario, fixture, assertion and execution result to the first detection. Identify the earliest gap the evidence supports, such as an omitted combination of conditions, an assertion that could not distinguish outcomes, a skipped or mismatched run, or a later change that invalidated the result.

Support observations with short references to the record. Label inferred causes and competing explanations when the evidence cannot decide between them. Preserve useful checks and decisions when proposing changes. If the evidence shows no material problem, say so and close the review.

## Offer follow-up options

Choose the smallest remedy at the source of the failure. Check what the implementation, tests and automated checks already prevent. If a repeatable check catches the mistake, prefer it to another reminder.

When correcting agent behavior, review all related guidance the affected roles load. For each related instruction, say what it already requires and how the agent reaches it, even if it needs no change. Correct misleading instructions at their source. Prefer revising, combining or removing existing instructions before adding a procedure. For an added rule, identify the gap that simpler changes leave, a recurring risk or second plausible application, and the decision it improves. A failing regression test establishes the defect. Use a behavioral eval to establish the value of an instruction.

In each option that edits instructions, including repository guidance, pair the edit with its [behavioral evaluation](../../guides/independent-implementation/SKILL_AUTHORING.md#evaluate-guidance-changes). Preserve every unaffected obligation and exception in the proposed wording and grading criteria. Specify the action an agent must take on the same task under the old and revised instructions.

Compare the shortest credible alternative and include omission for optional rules. Prefer the simpler option when extra text shows no benefit. Report what ran and what remains untested. Weigh the cost of loading and maintaining the rule.

- For editable guidance, name the authoritative source that reaches every affected session. Keep shared decisions in shared guidance and project constraints in the project. Reserve personal memory for a user-specific fact that no shared source can hold.
- For an installed third-party skill, check whether a supported, scoped override, disablement, or uninstall is available and what other workflows would be affected. If the source belongs to someone else, consider an upstream report or a replacement.
- For specification or context problems, propose the smallest change to the requirements, handoff, or checkpoint that would have prevented the observed problem.
- For environment, model, or reasoning effort problems, propose a fix or a controlled comparison for a similar assignment. Use the effective settings from the run when available and identify what should improve.

Present a short, numbered list in priority order. For each option, give the cause it addresses, the source or setting it would change, who can make the change, and how to verify the improvement. Group repeated causes and rank options by the risk or rework they could prevent and the effort required. Use recorded failing and passing cases or a controlled replay to check whether the proposed earlier step would have caught a representative problem. Mark untested proposals accordingly. Carry forward existing authorization for follow-up work. When the user has left the choice open, offer to **apply selected options**, **write a plan for selected options**, or **defer**, then wait for their selection. A plan identifies the edits, dependencies and verification before implementation.
