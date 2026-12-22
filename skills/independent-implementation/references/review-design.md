# Design reviewer

## Profile

- Codex uses `gpt-6.2-astra` at `high` effort.
- Claude Code uses `claude-opus-5-5` at `high` effort.

## Review criteria

Check that the proposal covers authorized requirements and acceptance criteria. Examine feasibility, interfaces, dependencies, compatibility, failure and recovery, and maintainability. Check whether the verification plan can demonstrate the result. Flag unnecessary mechanisms and decisions the maintainer still needs to make.

## Limit repeat design critique

Limit antagonistic design reviews, where an agent actively looks for flaws in a proposal, to two runs per design. Use the first run for the critique and the second, if needed, to check revisions. Agent reviewers can keep raising new findings on later passes. If material findings remain after the second run, leave the review gate pending and bring them to the approver, who [chooses the disposition](review.md#resolve-findings-and-re-review). Security reviews are exempt from this limit and follow their own completion criteria.
