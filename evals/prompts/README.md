# Run the prompt evaluations

Run these offline checks from the plugin root. See the [evaluation guide](../README.md) for the
engineering cases and their separate grading procedure.

```sh
python3 -B -m unittest discover -s tests -v
python3 -B -m evals.prompts --list
```

The prompt evaluation suite contains 25 synthetic cases: one acceptance author assignment, 15 coordination decisions and nine design, implementation or integration review scenarios. It loads the applicable plugin guidance from the current checkout. The acceptance author returns declarative test scenarios, which the native fixture executes against correct, baseline and defective implementations. Review and coordination responses use a fixed structured rubric. See [acceptance testing cases](acceptance-testing.md).

## Run a live evaluation

Use an authenticated Codex or Claude Code CLI. Before invoking the runner, qualify the actual runtime, authentication route, available tools, and managed controls using the applicable [native CLI preflight](../../skills/independent-implementation/references/review-native-cli.md) and provider instructions. Confirm the model, effort, billing authorization and usage limits. Do not use a runtime that exposes the fixture answers or that cannot preserve the applicable controls. The runner uses the native read-only command patterns; the qualification flag records operator confirmation, not independent proof of isolation or model settings.

Start with a single case in three fresh sessions. Set MODEL and EFFORT to the approved evaluation settings and choose a new evidence directory outside the repository:

```sh
python3 -B -m evals.prompts --case acceptance-author \
  --runtime codex --model "$MODEL" --effort "$EFFORT" \
  --qualified-runtime --max-invocations 3 \
  --timeout 120 --output /tmp/independent-author-eval-01
```

After those three trials, read the per-trial results before selecting more cases. Stop if any trial failed as "invalid JSON response". That is a format failure, not a decision about the guidance, and more trials only add cost. Report it and fix its cause before repeating the single-case check.

Use `--runtime claude` for Claude Code. Use repeated `--case` flags or `--role` to select a group; use `--list` with the same selection to calculate its invocation budget. Omitting case and role selects all 25 cases, requiring 75 CLI invocations. Select each reviewer group with its approved profile rather than changing the plugin's production model assignments. The invocation ceiling counts CLI processes, not individual model requests or dollars; set the applicable provider cost limits before running. Preflight invocations are separate. No provider is invoked by listing cases or running unit tests.

## Interpret and tune

Every selected case needs three completed trials and at least two passes. A failed response counts as a failure; an infrastructure error or timeout leaves the case incomplete and stops the run. No automatic retries are made. A run exits successfully only if every selected case meets its threshold.

Inspect `manifest.json`, `summary.json` and the per-trial prompt, diagnostics and result. The manifest records requested settings, input and grader hashes, and limits. Verify effective runtime settings and usage from trusted evidence before attributing results to a model profile. Keep raw evidence private and outside Git.

The runner accepts a response wrapped in exactly one Markdown code fence and rejects anything else around the JSON. Results graded before this change counted fenced answers as failures and are not comparable with later runs. Rerun the base and the candidate together, on the same grader and input hashes from the manifest.

Freeze the cases and graders before tuning. Diagnose failures against the existing procedure; make the smallest justified instruction change, then rerun the same cases in three new sessions with the same settings and a new output directory. Preserve all results, including failures. Recheck the other cases for regressions. Do not remove failures, change grading criteria or weaken engineering gates to obtain the target pass rate. A change to a demonstrably incorrect or ambiguous grader needs separate justification and a new comparison baseline.

## Scope of the result

This runner measures synthetic single-turn prompt adherence, test-scenario quality and review decisions. It does not measure actual multi-agent orchestration, protected workspace enforcement, historical defects or complete production implementation. A passing evaluation is not an independent implementation review or delivery acceptance. The separate tool-enabled evaluation and Skein pilot still require authorized execution.
