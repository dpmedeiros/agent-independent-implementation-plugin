# Design reviewer

## Profile

- Codex uses `gpt-6.2-astra` at `high` effort.
- Claude Code uses `claude-opus-5-5` at `high` effort.

## Review criteria

Check that the proposal covers authorized requirements and acceptance criteria. Examine feasibility, interfaces, dependencies, compatibility, failure and recovery, and maintainability. Check whether the verification plan can demonstrate the result. Flag unnecessary mechanisms and decisions the maintainer still needs to make. When a proposal or revision removes or simplifies something, list each protection that goes with it and check that no requirement still needs it.

## Limit repeat design critique

Limit antagonistic design reviews, where an agent actively looks for flaws in a proposal, to two runs per design. Use the first run for the critique and the second, if needed, to check revisions. Before the second run, ask the approver to rule on every open decision in the proposal that belongs to them, so the answers don't change it after its last full review. Routine design choices aren't theirs to rule on. Send the run only after they reply and the answers are in the proposal. Listing the decisions as open in the packet, or asking while sending the run, doesn't meet this. The approver may leave a decision open. The coordinator may not, including by setting a deadline. Don't wait when nothing is open. Agent reviewers can keep raising new findings on later passes. After the second run, apply the [rule at a review limit](review.md#resolve-findings-and-re-review), with fixes made in the proposal. Security reviews are exempt from this limit and follow their own completion criteria.
