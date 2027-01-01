# Antagonistic design review

When an independent design review is requested or required, assign a fresh reviewer using the [shared review procedure](review.md). Supply the exact proposal, requirements, acceptance criteria, retained contracts, verification plan and open decisions as evidence. Give the reviewer the governing criteria separately as trusted instructions.

1. Identify the assumptions the proposal relies on for each material requirement. Check feasibility, interface and dependency contracts, compatibility, failure and recovery. Look for needless mechanisms and for protections a simplification could remove.
2. Challenge those assumptions with concrete scenarios the proposed contracts permit. For example, trace the order of events across concurrent operations or a partial failure. Identify the assumption, the observable consequence and the requirement at risk. Record unsupported concerns as optional notes. Identify decisions reserved for the approver.
3. Check that the verification plan could distinguish the intended result from each material failure. Name the observation that would confirm the requirement and the observation that would show it failed. Apply the [shared verdict rules](review.md#verdict) and give the correction or evidence needed for each blocking finding or gap.

## Limit repeat design critique

Use the first critique to assess the proposal and a follow-up to check its corrections. Before dispatching a second critique, [check which decisions need the approver's reply](review.md#resolve-findings-and-re-review).

Correct blocking findings in the order step 4 of [Implement one behavior](implement-behavior.md#implement-one-behavior) gives. Use the [shared round limits](review.md#limit-review-rounds) to determine when to stop.
