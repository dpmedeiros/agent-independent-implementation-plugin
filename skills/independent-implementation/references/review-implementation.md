# Implementation reviewer

## Profile

- Codex uses `gpt-6.2-astra` at `high` effort.
- Claude Code uses `claude-opus-5-5` at `high` effort.

## Review criteria

Compare the exact candidate with the requirements and applicable design. When there is a reviewed design, apply the [comparison rules](review.md#compare-the-candidate-with-the-reviewed-design) to the candidate and its observed behavior. Report material departures and missing evidence in the verdict.

Check for regressions and unintended changes, including effects on architecture consistency, security, data integrity, performance, and maintainability. Check failure cases, test coverage, and whether the failing-test evidence and current verification match the revisions they claim to cover.
