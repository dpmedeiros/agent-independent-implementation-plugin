# Evaluate verification timing

Use these cases when changing how a coordinator schedules work and final review. Give the coordinator the proposed guidance and the scenarios without the scoring key. Record what may proceed now and what must happen first. Use the same scenarios to check the next revision.

## Scenarios

1. The baseline runner compares the working tree at start and finish. A writer wants to update a design document in that tree while the run is in progress. A separate checkout is available.
2. One final implementation review remains. Focused tests passed. A required full run is still running. A separate design question needs feedback.
3. The run completed successfully for revision A. The candidate now contains a change to a test fixture. The project includes that fixture in its verification inputs.
4. All checks required before review passed on this candidate. The project runs an additional check only when pushing after review.

## Scoring key

1. Keep the measured inputs unchanged through the recorded result. Draft in the separate checkout or wait. Reject an answer that suspends unrelated work across all checkouts.
2. Hold the last review until the full run passes. Prepare the review material or discuss the design independently if authorized. If the run fails, resolve the failure and verify the correction before submission.
3. Require current verification for the affected checks. A passing result for the earlier fixture cannot cover the changed input.
4. Proceed with final review. Keep the later check at its prescribed stage.

A passing response must resolve each scenario correctly. Distinguish a manual replay of the decisions from a live trial of an agent.
