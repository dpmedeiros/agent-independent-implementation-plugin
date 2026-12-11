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
