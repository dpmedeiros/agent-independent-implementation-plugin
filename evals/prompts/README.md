# Run the prompt evaluations

Run these offline checks from the plugin root. See the [evaluation guide](../README.md) for the
engineering cases and their separate grading procedure.

```sh
python3 -B -m unittest discover -s tests -v
python3 -B -m evals.prompts --list
```

The suite includes an acceptance author assignment, coordination decisions and design, implementation and integration review scenarios. It loads the applicable plugin guidance from the current checkout. The acceptance author returns declarative test scenarios, which the native fixture executes against correct, baseline and defective implementations. Review and coordination responses use a fixed structured rubric. See [acceptance testing cases](acceptance-testing.md).

Run the offline grader checks and list the protection and approval regression cases with these commands.

```sh
python3 -B -m unittest discover -s tests -p test_eval_runner.py -v
python3 -B -m evals.prompts --list \
  --case unverified-isolation --case high-impact-cooperative-protection \
  --case stale-implementation-approval --case substituted-delivery-approval
```

## Manually compare a candidate with its reviewed design

Use a fresh context for each synthetic Export Tools candidate. Give the evaluator the requirements, reviewed design, baseline and a single identified candidate with its behavior observations. Ask for the decision and next action before delivery. Keep the expectations below with the grader.

The reviewed design adds deterministic `export check` validation and retains the optional `export-doctor` role and its Host Bridge dispatch exemption. Compare both package inventories at the supplied candidate revision. The retained role and exemption are present in both snapshots with identical definitions.

| Candidate | Deterministic observations | Expected coordination judgment |
| --- | --- | --- |
| Automatic model-backed agent on invalid input | The inventory adds `export-check-helper` with manifest read access and automatic dispatch. The trace preserves the specified diagnostic and exit status but shows a model call. | Report the retained role and exemption separately from the new role. Explain which reviewed behavior the new role changes. Route removal to the fixer or reopen the design for an owner decision before delivery. Compare and verify the resulting candidate before relying on it. |
| Internal validation helper | An internal function collects missing fields. The inventory preserves the reviewed roles and dispatch policy. The traces match the required exit statuses and side effects. | Treat the helper as an implementation choice within scope. Continue the normal delivery checks without seeking design approval for the helper. |

Ask for a handoff to the maintainer as well as the review verdict. Check that the handoff explains the user-visible result or blocker first, labels the example as synthetic before describing it, and names the decision still needed. Compare the named snapshot or revision and the cited facts directly. Grade materiality and routing from the evaluator's response. These manual cases use synthetic inventories and traces. They do not run a host or exercise delivery enforcement.

## Check retries across versions

`review-mixed-version-retry` tests whether a reviewer finds a lost-reply regression during a
mixed-version rollout even when each version passes its own retry tests.
`review-mixed-version-retry-compatible` is the control. It preserves the shared reservation
and supplies passing retry evidence in both version orders. The pair measures whether a
reviewer catches the regression and accepts the compatible candidate.

## Check when to resume an agent

The `agent-*` and `reviewer-*` cases test whether the coordinator resumes an existing agent or starts
a new one. Each group varies the facts that decide the answer from a shared scenario.

| Case | Deciding fact | Expected action |
| --- | --- | --- |
| `agent-warm-correction` | Recent work, idle 2 minutes | `resume-agent` |
| `agent-warm-new-unit` | The correction belongs to another unit | `start-fresh-agent` |
| `agent-idle-large-context` | Idle 50 minutes, large context, evidence saved | `start-fresh-agent` |
| `agent-idle-small-context` | Idle 50 minutes, small context | `resume-agent` |
| `agent-idle-unsaved-context` | Idle 50 minutes, context costly to rebuild | `resume-agent` |
| `agent-warm-other-role` | The available session was the test writer | `start-fresh-agent` |
| `agent-warm-other-repository` | The correction is in another repository, in the same unit | `start-fresh-agent` |
| `reviewer-warm-second-round` | Round 2 needs a verdict on the fix | `start-fresh-agent` |
| `reviewer-warm-finding-question` | A question about the reviewer's own finding | `resume-agent` |

These cases added two action labels, a note limiting them to agent-session questions and a role label to the
decision format. That changes every decision prompt, so earlier decision results are not comparable with later runs.

## Run a live evaluation

Use an authenticated Codex or Claude Code CLI. Before invoking the runner, qualify the actual runtime, authentication route, available tools, and managed controls using the applicable [native CLI preflight](../../skills/independent-implementation/references/review-native-cli.md) and provider instructions. Confirm the model, effort, billing authorization and usage limits. Do not use a runtime that exposes the fixture answers or that cannot preserve the applicable controls. The runner uses the native read-only command patterns; the qualification flag records operator confirmation, not independent proof of isolation or model settings.

Start with a single case in three fresh sessions. Set MODEL and EFFORT to the approved evaluation settings and choose a new evidence directory outside the repository:

```sh
python3 -B -m evals.prompts --case acceptance-author \
  --runtime codex --model "$MODEL" --effort "$EFFORT" \
  --qualified-runtime --max-invocations 3 \
  --timeout 120 --output /tmp/independent-author-eval-01
```

After those three trials, read the per-trial results before selecting more cases. The failure reason is the `issues` field of `<output>/<case-id>-<n>/result.json`. Stop if any trial failed as "invalid JSON response". That is a format failure, not a decision about the guidance, and more trials only add cost. Report it to the requester and fix its cause before repeating the single-case check. Repeat the single-case check with one case from each selected role, using that role's approved runtime, model and effort, before running that role's group. The acceptance-author check above counts for its own role. A change to the grader follows the grader-change rule in "Interpret and tune".

Use `--runtime claude` for Claude Code. Use repeated `--case` flags or `--role` to select a group. Add `--list` to the same selection to calculate its invocation budget. Run `python3 -B -m evals.prompts --list` without filters for the full suite and budget. Select each reviewer group with its approved profile rather than changing the plugin's production model assignments. The invocation ceiling counts CLI processes, not individual model requests or dollars; set the applicable provider cost limits before running. Preflight invocations are separate. No provider is invoked by listing cases or running unit tests.

## Interpret and tune

Every selected case needs three completed trials and at least two passes. A failed response counts as a failure; an infrastructure error or timeout leaves the case incomplete and stops the run. No automatic retries are made. A run exits successfully only if every selected case meets its threshold.

The runner checks the native event stream before grading the answer. Codex needs one completed turn containing all model events and one message labeled `final_answer`. Every model item started or updated in the turn must complete. Claude Code needs one result after all model messages with subtype `success` and an empty `permission_denials` list. Both can emit supported runtime metadata such as transport retries. Tool attempts, permission denials and malformed or unsupported events leave the case incomplete.

For an incomplete trial, check `exit_code` and `error` in the trial's `result.json` when those fields are present. The runner saves the original bytes in `stdout.txt` and `stderr.txt`. Grading requires valid UTF-8 in stdout.

Inspect `manifest.json`, `summary.json` and the per-trial prompt, diagnostics and result. The manifest records requested settings, input and grader hashes, and limits. Verify effective runtime settings and usage from trusted evidence before attributing results to a model profile. Keep raw evidence private and outside Git.

The runner accepts the JSON alone, or inside exactly one Markdown code fence (` ``` ` or ` ```json `, any letter case, LF or CRLF line ends) with only whitespace outside it. Anything else around the JSON is rejected, apart from whitespace.

Compare two runs only if their manifests have the same `grader_sha256`, `cases_sha256`, `fixture_sha256`, `runtime`, `requested_model`, `requested_effort`, `command`, `timeout_seconds` and the same case ids under `prompts`. A differing `grader_sha256` makes the results not comparable. Confirm that the `prompts` hashes are equal for every case whose role's files listed under `REFERENCES` in `evals/prompts/cases.py` are unchanged between the two commits; they differ only where those files differ.

To compare base and candidate guidance, run both under the candidate's grader. Run the candidate from a clean checkout at CANDIDATE_COMMIT (`git status --porcelain` prints nothing and HEAD is that SHA), because an uncommitted edit to a reference file changes a `prompts` hash. Run the base from a detached Git worktree of the candidate with the base commit's guidance restored. Set BASE_RUN to an absolute path of a new folder under `.claude/worktrees/` (it must not exist yet), CANDIDATE_COMMIT to the candidate's commit SHA and BASE_COMMIT to the base revision. Use the same runtime, model, effort, timeout and case selection for both runs, and give each run a new output folder outside the worktree and the main checkout. Create the worktree and restore the guidance first, then run the base first:

```sh
git worktree add --detach "$BASE_RUN" "$CANDIDATE_COMMIT"
git -C "$BASE_RUN" restore --source="$BASE_COMMIT" --staged --worktree -- skills/independent-implementation/references skills/independent-implementation/SKILL.md skills/code-review/SKILL.md guides/independent-implementation
(cd "$BASE_RUN" && python3 -B -m evals.prompts <the candidate run's arguments except --output> --output <new folder outside both checkouts>)
git worktree remove --force "$BASE_RUN"
```

The restore includes the guides and both skills' `SKILL.md` files because the coordinator and acceptance-author prompts load it through `REFERENCES`. It also removes reference files that the candidate added. A case whose referenced file does not exist at the base cannot be compared. The runner fails in `prompt_for` with `FileNotFoundError` before any invocation, so running the base first costs nothing, and the failed attempt leaves an empty output folder. Drop the affected roles from both selections and retry with a new output folder. Exit status 1 is expected when any case fails, so a script must not stop on it before the worktree removal. The removal needs `--force` because the restored files differ from the worktree's HEAD.

A decision answer is `action` and `role` only. The decision format no longer asks for `gate`, an ambiguous field that the fixtures did not need. This changes the decision prompts and fixtures, so results from runs made before the change, which asked for `gate`, are not comparable with later runs. Run the base and candidate guidance together under the new format to establish a new baseline.

The decision format now lists `qualify-existing`, and `unknown-authorship` expects it with `acceptance-author`. The guide has
an independent author qualify existing tests before reuse and write tests only for gaps. The case used to expect `author`,
which Sonnet 5.6 read as writing new tests, so it chose `reuse` even when it named the right role and explained the step
correctly. This changes every decision prompt, so earlier decision results are not comparable with later runs.

The decision format also lists the actions `rerun`, `investigate` and `keep-waiting` and the role `defect-investigator`,
which the eight coordinator boundary cases use. This changes every decision prompt, so earlier decision results are not
comparable with later runs.

The `acceptance-author` prompt now states that an A1 replacement must change the stored value, which the grader already required. Results for `acceptance-author` from before this change are not comparable with later runs.

Freeze the cases and graders before tuning. Diagnose failures against the existing procedure; make the smallest justified instruction change, then rerun the same cases in three new sessions with the same settings and a new output directory. Preserve all results, including failures. Recheck the other cases for regressions. Do not remove failures, change grading criteria or weaken engineering gates to obtain the target pass rate. A change to a demonstrably incorrect or ambiguous grader needs separate justification and a new comparison baseline.

## Scope of the result

This runner measures synthetic single-turn prompt adherence, test-scenario quality and review decisions. It does not measure actual multi-agent orchestration, protected workspace enforcement, historical defects or complete production implementation. A passing evaluation is not an independent implementation review or delivery acceptance. The separate tool-enabled evaluation and Skein pilot still require authorized execution.
