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

A zero exit confirms the recorded values match for a clean pass. The coordinator still verifies the provenance of the observations, a fresh read-only session, the actual scope inspected and outstanding prerequisites. A nonzero exit leaves the gate pending.
