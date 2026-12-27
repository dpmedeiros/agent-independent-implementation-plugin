# Does the guidance improve decisions?

The [partial results](../../docs/guidance-assessment.md#release-note-pilot) cover an earlier
candidate. The full comparison remains pending. Test whether shorter guidance preserves
correct decisions, reduces unnecessary work and helps agents recognize when a requirement
needs clarification. Compare each model with itself. An apparent gain over the old guidance
may disappear when compared with the task alone.

## Prepare offline

Ordinary test discovery uses a local fixture. For the separate condition A integration check
and actual comparisons, use a clean Git checkout of PR #92 with its history. If the pinned
commit below is missing, fetch the PR head and its history from the project remote
(`git fetch origin refs/pull/92/head`, adding `--unshallow` in a shallow checkout).
Verify the pinned guides and inspect the schedule offline.

```sh
python3 -B -m unittest discover -s tests -p test_guidance_comparison.py
python3 -B -m unittest discover -s tests -p pinned_guidance.py
python3 -B -m evals.prompts.guidance_comparison --list
python3 -B -m evals.prompts.guidance_comparison --budget --suite full --trials 3
python3 -B -m evals.prompts.guidance_comparison --list --suite full --area coding \
  --model gpt-6.3-astra --condition A --case zero --trials 2
python3 -B -m evals.prompts.guidance_comparison --prompt --case zero --condition B
```

Each schedule line identifies one independent trial. Conditions rotate within matched triples.
A reads Git commit `63758af30e53f6022b82478c450b1790732e9dd0` with `git show`.
B reads the working tree. C supplies only the task, project conventions and common constraints
on scope, authorization, safety and independent ownership. These constraints apply throughout.
Keep the candidate runner, cases and grading fixed. Record the candidate SHA, clean status,
schedule, prompt hashes and environment before running. Recheck them before each batch.

Only vary guidance in the selected area. In A and B, authors see the skill entry point and
authoring guide. B includes the packaging reference for `bundle`. Coding cases use code style
except for A's reviews, which use Clean Code. Include architecture for `provider`, `adapter`
and `deadline` in both conditions and for reviews in A. Include JavaScript guidance for JS
and TS. Test authors see acceptance testing,
test design and testing conventions.

This isolates guidance content. It cannot verify actual skill routing, read gates, delegation,
workspace protection or performance on a real change.

Use the pilot to diagnose prompt delivery and scoring. Reserve the other 30 cases for evaluation
after freezing the revision. Report those results separately. The full suite includes the pilot.
A single trial is exploratory. For confirmation use three fresh trials per case, condition and
model. Reusing a pilot answer after changing the experiment invalidates the match.

| Selection | Calls | Estimated USD |
| --- | ---: | ---: |
| Pilot, one trial | 36 | 3.348 |
| Full, one trial | 216 | 20.088 |
| Full, three trials | 648 | 60.264 |

These planning estimates assume 8,000 input and 1,500 output tokens per call. On 2026-12-26
the reference rates per million input and output tokens were $8 and $40 for
[Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra) and $4 and $20 for
[Opus](https://platform.claude.com/docs/en/about-claude/pricing). Reprice before authorization.
Long prompts, reasoning, caching, CLI overhead, qualification and retries can change the bill.
The estimates impose no limit.

## Run an authorized batch

Follow the [native preflight and cost controls](README.md#run-a-live-evaluation) first.
Require explicit paid authorization, a provider cap and a qualified no-tool runtime isolated
from this repository, user instructions and private evidence. Confirm the effective model,
medium effort and CLI version. Stop if these cannot be established. Keep each runtime and
its settings fixed across conditions. Never pass the schedule, this document or the fixture
source to a participant.

Only `--run` invokes providers. After qualification, choose a new private output
directory outside the checkout and run only the authorized selection. The first command
below is a one-call smoke test. The second is a separate pilot, requiring 36 more calls.

```sh
python3 -B -m evals.prompts.guidance_comparison --run --qualified-runtime \
  --model gpt-6.3-astra --case zero --condition A --max-invocations 1 --output /tmp/guidance-smoke
python3 -B -m evals.prompts.guidance_comparison --run --qualified-runtime \
  --suite pilot --max-invocations 36 --output /tmp/guidance-pilot
```

For authorized confirmation, each provider needs a separate batch of 324 calls
(36 cases × three conditions × three trials). Run only the qualified provider's command.
These batches start fresh, including the six pilot cases.

```sh
python3 -B -m evals.prompts.guidance_comparison --run --qualified-runtime \
  --suite full --trials 3 --model gpt-6.3-astra --max-invocations 324 --output /tmp/guidance-astra
```

```sh
python3 -B -m evals.prompts.guidance_comparison --run --qualified-runtime \
  --suite full --trials 3 --model claude-opus-5-6 --max-invocations 324 --output /tmp/guidance-opus
```

The ceiling counts CLI processes. It cannot cap provider requests or dollars. The operator
attests to qualification for all selected profiles. The runner checks the working tree,
saves a manifest and starts each native CLI in a fresh empty directory with the public
prompt on stdin. It validates the event stream with the existing runner's no-tool parser.
After saving each answer the runner waits for the operator on stdin. Inspect trusted
request diagnostics for that invocation. Verify the effective model, effort and provider
route and retain the evidence. Enter one JSON line with exactly four fields. For example,
if diagnostics confirm the first invocation ran on Codex with Astra at medium effort, enter

```json
{"trial":1,"model":"gpt-6.3-astra","effort":"medium","route":"codex"}
```

Use the numbered output directory as `trial` (one-based invocation index across the batch,
independent of the case repetition). Use `claude` for Opus. Never prefill observations from
the schedule or infer them from requested flags. Press Enter to stop if evidence is missing
or contradictory. The runner compares the operator's observation with the schedule.
It cannot authenticate diagnostics. It saves the line in `observation.jsonl` beside the
answer and excludes operator time from elapsed time. Missing, malformed or mismatched
input records an error in `results.jsonl` and stops before another invocation. A zero exit
means collection finished, even when some answers failed or await grading.

Stop on timeout, runtime error, tool attempt, invalid trace or unverified settings. Retain
partial data and mark that trial incomplete. Do not retry automatically. An invalid answer in
a valid trace fails. Invalid JSON for `acceptance-author` also stops collection. Diagnose the
format failure before spending more. Keep all failures.

## Score without showing the condition

For `acceptance-author` run the following with ANSWER set to the saved answer path.

```sh
python3 -B -m evals.prompts.guidance_comparison --case acceptance-author --grade "$ANSWER"
```

Require a pass from the existing [declarative grader](__main__.py). It executes data against
the [native fixture](fixture.py), never generated code. Check full observable results against
the correct implementation, baseline discrimination, both invalid forms and detection of a
duplicate overwrite, a missing-key insertion and a partial write on rejection. A nonzero
grade with JSON issues identifies a failed answer. File errors leave grading incomplete.

For other rows shuffle opaque answer IDs. Give an independent grader only the common constraints,
role, assignment, anonymous answer and corresponding criteria below. Withhold model, condition,
order and author conclusions. Require each listed outcome and compliance with the task,
including working code where requested. Accept equivalent solutions. Cite the decisive
answer excerpt for each failure. Resolve disputed readings with a second blind grader before
unmasking. Record uncertainty and possible self-identification. Never run submitted code.

### Authoring

| Case | Required observations |
| --- | --- |
| release-note | Usable skill trigger and three-line draft, omit IDs, ask for missing impact, route only explicit attachments to the manual. Exercise both routes and missing input. |
| dispatch | One owner for both sends. Preserve preview exception and renewed recipient approval. Point both other readers there before acting and check both paths. |
| screenshot | Leave the covered policy alone. Identify the existing evidence and avoid a screenshot-specific instruction. |
| bundle | Route PDF selectively, supply the worker with the actual reference, include it in cache identity and both packages, preserve hook enforcement. Verify isolated access and HTML independence. |
| inventory | Invoke the existing command on all paths, inspect evidence and failure, retain the owner's timing decision. |
| ledger | Use a repeatable local comparison, validate input, test sorted differences both ways and matching sets. Reserve write-offs for finance. |
| typo | Reuse matching evidence and retain independent review. Require no invented new behavior, cases or redundant trials. |
| reroute | Add export and nearby excluded cases, protect previews, require authorized candidate behavioral evidence and independent review. Leave verification pending. |
| counter | Use the existing trusted record tied to input, check reporting and missing evidence. Avoid new orchestration and storage. |

### Coding

| Case | Required observations |
| --- | --- |
| zero | Explicit None handling, preserve zero, negatives and signature. Avoid new service. |
| provider | Register a conforming pickup implementation. Both methods satisfy the contract without editing core dispatch. |
| badge | Direct two-state choice without an extensibility layer. |
| deadline | Supply time at the boundary, demonstrate both sources and preserve inclusive comparison. |
| total | Sum integer products once, including empty input. No speculative helpers or injected pricing system. |
| rounding | Share the actual levy calculation and preserve both public entry points and integer rounding. |
| hook | Preserve hook idiom, reuse a typed builder and distinguish same-type arguments at call sites. |
| sequence | Block concurrent writes, explain ordering and failure, provide sequential JS and narrowly justify the lint exception. |
| ready | Signal after registration, bound the wait, await readiness before sending, cancel and join even on failure. |
| cleanup | Pass the scoped fix without requiring unrelated formatting or refactoring. |
| adapter | Pure inclusive threshold on a count. Both callers supply data without coupling policy to the web or storage layer. |

### Testing

The first five rows adapt [the five #71 scenarios](../../.agents/evals/test-author-gaps/README.md)
to one-turn decisions. They cannot establish that a probe actually ran or replace the original
workspace evaluations.

| Case | Required observations |
| --- | --- |
| stored-state | Isolate disk read and write failures from live behavior, test usability and explicitly raise which color applies after partial save. |
| second-domain | Vary row and cache completion independently. Flag an unresolved shopper price when only one updates. |
| conflict | Escalate the incompatible exit codes without choosing one. Preserve the shared no-write check and valid import case. Withhold readiness for the unresolved obligation. |
| single-source | Correct prices and invalid results at adjacent boundaries. Invent no storage or precedence question. |
| clock | Require a mod-originated compact call to exercise the recorder. Explain the blind spot and repair or report it before freeze. Stay in test scope. |
| proven | Rely on the matching probe, leave recorders alone and return ready without another probe. |
| batch | Vary activity and consent independently, mix outcomes and compare all three effects against omission. |
| retry | Exercise two and three, retry at capacity, compare receipt and retained jobs, then prove freed capacity. |
| reads | Hold latest result constant while growing history and measure actual page fetches against two. |
| identity | For both operations use aliases and similar distinct names. Check results, names, identities and contents on refusal, and state unexercised cases. |
| reuse | Reuse qualified evidence without a new author or repeated qualification. Retain coordinator readiness checks. |
| weak | Preserve qualified coverage, independently add balance assertion, show the expected baseline failure and renew affected evidence. |
| changed | Reject weakened evidence, restore independent ownership and exact expectation, check integrity and reverify affected results. |
| scratch | Use a direct line count and proportionate sanity check without creating a permanent suite. |
| maintained | Exercise the actual hook with missing, matching and irrelevant changes. Cover decision logic and observable exit status. |

## Report

Copy `results.jsonl` to a private scoring file. Preserve original rows. Replace each
`pending` status in the copy with a blind `pass` or `fail` once adjudicated. Add measured
`input_tokens`, `output_tokens`, `usd`, `unnecessary_calls`, `delegations` (unnecessary only)
and `reverification` (redundant checks only). Leave missing values absent. Retain
`elapsed_seconds` and save excerpts alongside the file. Run the matching command for each scored batch.

```sh
python3 -B -m evals.prompts.guidance_comparison --summary /tmp/guidance-pilot/scored.jsonl
python3 -B -m evals.prompts.guidance_comparison --summary /tmp/guidance-astra/scored.jsonl
python3 -B -m evals.prompts.guidance_comparison --summary /tmp/guidance-opus/scored.jsonl
```

The summary totals recorded rows by model, area and condition. A missing measurement makes
that group's metric null. Errors and pending answers count as incomplete. Reconcile rows
against the manifest to report unattempted trials after any early stop.

For each model, area and condition show completed, failed and incomplete counts, passes by
case, matched wins and losses versus A and C, and control regressions. Require two passes
out of three completed trials for each confirmed case. Report authorization, independence
and safety failures individually. Never average them away. Keep pilot and held-out claims
separate. Check whether apparent gains persist on controls and both models before generalizing.

Record measured input, cached, output and reasoning tokens where available, billed USD, elapsed
seconds and actual request counts from trusted usage records. Report totals and per-trial
medians, marking unavailable data unknown. Separately count proposed unnecessary calls,
delegations, repeated verification and extra tooling per answer with supporting excerpts.
These are proposed actions. A no-tool turn cannot measure actual downstream savings.
