# Integration reviewer

## Profile

- Codex uses `gpt-6.2-astra` at `xhigh` effort.
- Claude Code uses `claude-opus-5-5` at `xhigh` effort.

## Review criteria

Inspect the combined candidate for ordering or dependency issues, conflicting interface or state assumptions, and regressions across workstreams. Check that combined verification covers the affected paths and applies to that exact candidate.

Identify the combined candidate and its constituent changes. When there is a reviewed design, apply the [comparison rules](review.md#compare-the-candidate-with-the-reviewed-design) to the combined candidate and its observed behavior. Report material departures and missing evidence in the verdict.
