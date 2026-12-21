# Implementation reviewer

## Profile

- Codex uses `gpt-6.2-astra` at `high` effort.
- Claude Code uses `claude-opus-5-5` at `high` effort.

## Review criteria

Compare the exact candidate with the requirements and applicable design. When there is a reviewed design, apply the [comparison rules](review.md#compare-the-candidate-with-the-reviewed-design) to the candidate and its observed behavior. Report material departures and missing evidence in the verdict.

Check for regressions and unintended changes, including effects on architecture consistency, security, data
integrity, performance, and maintainability. Look for changes that would make the implementation serve its
purpose more directly or give related responsibilities a clearer owner. Consider removing needless repetition
or indirection. For each concrete proposal, explain how it would improve the candidate, which behavior it
preserves, and what it would cost or trade away. Report optional simplifications and redesigns as suggestions.
Check failure cases, test coverage, and whether the failing-test evidence and current verification match the
revisions they claim to cover.
