# Run the native CLI preflight before sending evidence

Use the [Codex](review-runner-codex.md) or [Claude Code](review-runner-claude.md) command from a clean `evidence_dir` outside the checkout and trusted projects. Set `review_model` and `review_effort` from the [approved profile](review-runner.md#select-the-profile). Use separate absolute paths for `review_input`, `review_output` and `review_diagnostics` for each invocation, protected from the reviewer.

1. Verify the [runner controls](review-runner.md#before-sharing-the-candidate) and provider checks using candidate-free startup evidence. When a probe is required and authorized, run the same command with only `Reply only with PREFLIGHT_OK.` on stdin. Require a successful exit, that answer and the required runtime observations.
2. Stop on any failed control or missing required evidence. Use the same executable, directory, environment, settings and routes for the review. Requalify changes before sending data.
3. Complete the [round reservation](review-counter.md) before invoking the fresh session with the complete review bundle on stdin. Bind its diagnostics to that request, [compare observations](#compare-recorded-observations) and [verify the verdict](review.md#check-the-receipt-and-close-the-gate). Reconcile the start and finish from trusted runner events if the invocation ends before you can record them.

## Compare recorded observations

Use the runner's native check where available. Otherwise, use its structured records and the bundled [receipt checker](../scripts/check_receipt.py). Use absolute paths to the coordinator's trusted plugin revision and protected evidence directory.

```sh
python3 -I "$trusted_plugin_root/skills/independent-implementation/scripts/check_receipt.py" \
  "$evidence_dir/qualified.json" "$evidence_dir/observed.json" "$evidence_dir/receipt.json" \
  --candidate "$candidate_id" --criteria "$criteria_id"
```

Export the following records with the runner's native reporting tools from trusted configuration, process and request events. Keep the original evidence. Use the session and request IDs to bind observations to the verdict. Never infer runtime fields from candidate text, requested settings or model assertions.

| File | Required keys |
| --- | --- |
| `qualified.json` and `observed.json` | `executable`, `version`, `policy_digest`, `tools_digest`, `access_scope` (filesystem and network), `provider`, `auth_route`, `model`, `effort` |
| `receipt.json` | `candidate`, `criteria`, `session`, `model`, `effort`, `provider`, `auth_route`, integer `exit_code`, `verdict`, `scope`, `findings` array |

Both modes require matching effort by default. Only when [verification is optional](review-runner.md#select-the-profile) and no source reports applied effort, omit `effort` everywhere, record it as unverified separately and append `--effort-optional`. Never discard observations to use this option.

A zero exit confirms agreement on a clean pass. Separately verify the evidence's origin, independence, scope and prerequisites. A nonzero result leaves the review pending, unless only blockers since closed under [Resolve findings and re-review](review.md#resolve-findings-and-re-review) cause it. [Approver decisions](review.md#resolve-findings-and-re-review) never change the checker result.

## Check formal implementation evidence

When the project supplies formal verification records, append `--formal-context "$evidence_dir/context.json"` to the command above. Resolve all native references, verify actual execution, independent authorship and effective protections, and confirm baseline outcomes and test effectiveness before running the checker.

### Bind the review to its request

Set `v` to integer `1` in the context. Include nonblank `role`, `scope`, `session` and `request` identifiers in the context, qualification and observation. Add `candidate` and `criteria` to the latter two. The receipt may omit `role` and `request`. Shared identities must agree.

Use `pass` with no findings, `changes required` with at least one finding, or `incomplete`. Each finding has nonblank `severity`, `location` and `description`.

### Compare the frozen selection and actual outcomes

Supply the following fields in the context's `verification` object.

| Fields | Evidence |
| --- | --- |
| `candidate`, `run_candidate`, `run_suite` | The verification and the native run must name the requested candidate. The run must name the selected `suite`. |
| `baseline`, `authorship`, `suite`, `inventory`, `run`, `effectiveness` | Nonblank identifiers for the verified baseline, independent author or verifier, frozen suite, native inventory, native run and effectiveness record. |
| `protection` | `mode` and `required` are each `cooperative` or `enforced`. `source` identifies the verified comparisons or controls. Derive `required` from the governing policy. |
| `frozen_cases` | Independently derive this mapping from the protected expectations. Map each applicable requirement ID to a nonempty array of unique mandatory case IDs. |
| `requirements` | For the same requirement IDs, derive `expected` from the native inventory and `passed` from the native run. Both are arrays of unique case IDs. Each expected set must equal its frozen set. Only expected cases can count as passed. |
| `required_findings` | List the unique IDs of all earlier findings requiring disposition. Derive the list from authoritative review history independently of the submitted corrections. |
| `corrections` | Supply an array with one object per required finding. Each contains `finding`, the current `candidate`, an independent `check` identifier and `status` of `open` or `closed`. Duplicate or unexpected findings invalidate the input. Missing or open dispositions prevent a pass. Use empty arrays for both finding fields when no prior finding needs disposition. |
| `review_coverage` | Identify the [review mode and inspected scope](#check-review-coverage). |

### Check review coverage

In the qualification, set `review_mode` to `full` or `focused`, define `whole_scope` independently and set boolean `corrective` from the verified history. A correction after a failed test counts even without earlier findings. Repeated values must agree across all records.

In `review_coverage`, match `mode` to `review_mode` and `scope` to observed scope. A full review covers exactly `whole_scope`.

- For corrective or focused reviews, earlier required findings or a declared prior reviewer, include `reviewer` and `prior_reviewer`. The reviewer must match the observation and differ from the previous reviewer.
- For focused reuse, match `criteria` and `prior_criteria` to the current criteria. Cite earlier coverage in `prior_scope`, verified dependency evidence in `unchanged_dependencies` and the independent comparison of combined coverage with `whole_scope` in `comparison`.

Confirm reuse is authorized and the fresh reviewer covered corrections and affected paths. If previous coverage cannot be established, obtain a full review where permitted. At a [review limit](review.md#resolve-findings-and-re-review), keep the review pending until the approver supplies the evidence or authorizes full review. Preserve previous findings and verify their dispositions.

### Interpret the result

Formal mode writes JSON with `status` and `issues` to stdout. Use nonconfidential requirement and finding IDs starting with an ASCII letter or digit and containing only ASCII letters, digits, underscores and hyphens. The checker leaves evidence and approval state unchanged.

| Exit | Status | Meaning |
| --- | --- | --- |
| 0 | `pass` | The supplied records agree on the checked identities and selections. They report a clean review and meet the evaluated requirements. |
| 1 | `nonpassing` | The evidence is valid and shows an unmet prerequisite, such as an adverse review, unpassed cases, insufficient protection or an open finding. |
| 2 | `invalid` | Evidence is malformed, incomplete as an input record, or bound to a different identity. |
