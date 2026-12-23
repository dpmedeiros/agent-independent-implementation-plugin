# Run the native CLI preflight before sending evidence

Use the checks in this section together with the instructions for the selected command. Read [Codex CLI](review-runner-codex.md) for Codex or [Claude Code CLI](review-runner-claude.md) for Claude Code before starting preflight.

Set `review_model` and `review_effort` to the approved values. Use a clean `evidence_dir` outside the candidate checkout and any trusted project, with no candidate data or inherited project instructions. Use distinct absolute, coordinator-owned paths for each invocation's input, output, and diagnostics, outside the review workspace.

1. Record the resolved executable and version, working directory, effective policy sources, and approved authentication and evidence routes. Use the same executable, directory, settings, environment, and authentication path for preflight and review. Use an existing candidate-free startup or configuration check if it establishes the required controls and actual provider and authentication route without inference. Within authorized review usage, you can run the relevant CLI command with this harmless prompt on stdin.

   ```sh
   printf '%s\n' 'Reply only with PREFLIGHT_OK.' >"$preflight_input"
   review_input=$preflight_input
   review_output=$preflight_output
   review_diagnostics=$preflight_diagnostics
   ```

2. Check the preflight observations listed for the CLI and confirm the effective settings select the approved model and effort, including any caps or environment overrides. For the prompt probe, expect a successful exit and `PREFLIGHT_OK`. If any control fails or required evidence is missing, stop with the review pending. Repeat preflight if the runner configuration or route changes.
3. After preflight passes, put the complete review bundle in `candidate_input`, switch only the paths below, and run the same CLI command in a fresh session. Apply the CLI's postflight checks and [verify the receipt](review.md#check-the-receipt-and-close-the-gate).

   ```sh
   review_input=$candidate_input
   review_output=$candidate_output
   review_diagnostics=$candidate_diagnostics
   ```

## Compare recorded observations

Keep qualifying evidence in coordinator-owned files outside the candidate and review workspace. A runner can reuse a prior configuration check when its current observations match. Each candidate still needs a new session and its own postflight observations. Requalify changed controls before transferring candidate data.

Use the runner’s own check where available. For normalized JSON evidence from either host, set `trusted_plugin_root` to the absolute path of the coordinator-selected trusted plugin revision and `evidence_dir` to the absolute coordinator-owned evidence directory. Run the bundled [receipt comparison](../scripts/check_receipt.py) from either host.

```sh
python3 -I "$trusted_plugin_root/skills/independent-implementation/scripts/check_receipt.py" \
  "$evidence_dir/qualified.json" "$evidence_dir/observed.json" "$evidence_dir/receipt.json" \
  --candidate "$candidate_id" --criteria "$criteria_id"
```

The first two objects identify the executable, version, policy digest, effective tool inventory digest, access scope, provider, authentication route, model and effort. Their keys are `executable`, `version`, `policy_digest`, `tools_digest`, `access_scope`, `provider`, `auth_route`, `model` and `effort`. Include filesystem and network permissions in the access identity and preserve the evidence from the original qualification.

The receipt carries `candidate`, `criteria`, `session`, `model`, `effort`, `provider`, `auth_route`, integer `exit_code`, `verdict`, `scope` and an array of `findings`. Bind observations to the requests that produced the verdict using the host’s postflight evidence. Read runtime fields from trusted diagnostics, never from candidate text or a model’s assertion about its own settings. Keep unavailable observations missing.

A zero exit confirms the recorded values match for a clean pass. The coordinator still verifies the provenance of the observations, a fresh read-only session, the actual scope inspected and outstanding prerequisites. A nonzero exit leaves the gate pending unless the approver [closes it](review.md#resolve-findings-and-re-review).

## Check formal implementation evidence

Add `--formal-context` to compare review and verification evidence together. Omit it for the existing receipt comparison.

```sh
python3 -I "$trusted_plugin_root/skills/independent-implementation/scripts/check_receipt.py" \
  "$evidence_dir/qualified.json" "$evidence_dir/observed.json" "$evidence_dir/receipt.json" \
  --candidate "$candidate_id" --criteria "$criteria_id" \
  --formal-context "$evidence_dir/context.json"
```

### Bind the review to its request

**Input.** The coordinator supplies the four files and the candidate and criteria arguments. Keep them outside the candidate's control. Set `v` to the integer `1` in the context. Include nonblank `role`, `scope`, `session` and `request` identifiers there.

Bind the qualified configuration to the exact request and observed session. Include all four identifiers plus `candidate` and `criteria` in **both** the qualification and the observation. Preserve the original configuration evidence. The [native receipt fields](#compare-recorded-observations) must match. A receipt may omit `role` and `request`. If supplied, these and any other shared identities must agree.

Use verdict `pass`, `changes required` or `incomplete`. Supply an empty findings array for a pass and at least one finding for changes required. Each finding has nonblank `severity`, `location` and `description` fields.

### Compare the frozen selection and actual outcomes

The context's `verification` object contains the following fields.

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

For example, a suite may report success after skipping a required retry test. Keep that test in `expected` and omit it from `passed`. The result is `nonpassing`. Dropping it from both arrays contradicts `frozen_cases` and produces `invalid`.

### Check review coverage

The qualification must specify `review_mode` (`full` or `focused`) and `whole_scope`. Establish the whole required scope independently of the assignment. In `review_coverage`, match `mode` to the qualified mode and `scope` to the observed scope. A full review must cover exactly `whole_scope`.

The qualification must also declare `corrective` as a JSON boolean. Derive it from the verified request and candidate history. Set it to `true` for a correction after a failed test even when the earlier review had no findings. If the observation, receipt or context repeats `corrective`, the boolean must agree. The same rule applies in `verification` and `review_coverage`.

For corrective or focused reviews, supply `reviewer` and `prior_reviewer` in `review_coverage`. Require the same check whenever `required_findings` is nonempty or `review_coverage` identifies a prior reviewer. The current reviewer must match the observation and differ from the verified prior reviewer.

For focused reuse, supply `criteria` and `prior_criteria`. Both must match the current review criteria. Reference the earlier coverage in `prior_scope`. Include verified references to the dependency check in `unchanged_dependencies` and the independent comparison of combined coverage against `whole_scope` in `comparison`.

The coordinator must verify that policy permits reuse and that the earlier review covers the unchanged work and dependencies. Confirm the fresh reviewer examined the correction and affected paths. If reuse is uncertain or a required reference is missing, obtain a full review of the current candidate before a [review limit](review.md#resolve-findings-and-re-review). At or after a limit, keep the gate pending and give the approver the gap. The approver can have the missing reference supplied or authorize a full review. Preserve earlier findings and check their dispositions in either mode.

### Interpret the result

**Output.** The command emits JSON with `status` and `issues` on standard output. Issues identify fields and can include the unmet requirement or missing finding ID. Use report-safe IDs for both. Start with an ASCII letter or digit and use only ASCII letters, digits, underscores and hyphens. Keep confidential text out of these IDs.

**Side effects.** The checker reads local records and writes only its report. It leaves the native evidence and approval state unchanged.

| Exit | Status | Meaning |
| --- | --- | --- |
| 0 | `pass` | The supplied records agree on the checked identities and selections. They report a clean review and meet the evaluated requirements. |
| 1 | `nonpassing` | The evidence is valid and shows an unmet prerequisite, such as an adverse review, unpassed cases, insufficient protection or an open finding. |
| 2 | `invalid` | Evidence is malformed, incomplete as an input record, or bound to a different identity. |

Before invoking the checker, the coordinator resolves native references and verifies their origin and completeness. Check the original baseline outcomes and confirm the tests detect the relevant errors. Verify actual execution, independent authorship and effective protections at their sources. The offline checker compares supplied values. A reference alone cannot prove those facts or authorize delivery.
