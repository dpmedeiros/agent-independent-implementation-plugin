# Evaluate code review on Codex and Claude Code

Use the same cases, scoring rules and candidate on each host. Keep results separate by host, model and effort. Start with the [runtime and budget checks](README.md#run-a-live-evaluation). Freeze the guidance, case inventory and graders before the first trial.

## Run the shared prompt cases

From the plugin root, list the cases and check the grader offline.

```sh
python3 -B -m evals.prompts --list --role code-review
python3 -B -m unittest discover -s tests -p test_eval_runner.py
python3 -B -m unittest discover -s tests -p test_review_comparison.py
```

The runner supplies the actual code-review skill and the style guide. The reporting dependency pair also receives the architecture guide. It disables tools. The six routing cases measure what the model thinks the skill requires. The other six cases measure findings on matched patches. Each case needs two passes in three fresh trials.

| Cases | Behavior under test |
| --- | --- |
| `ordinary-review`, `other-skill` | Arrange a fresh review even when another skill sets the report format. |
| `no-reviewer` | Disclose when only local feedback is available. |
| `project-gate`, `explicit-formal` | A review the user or the project requires sends a coordinator to the independent review procedure. |
| `assigned-gate` | The assigned reviewer returns their own assessment. |
| `session-history` | Replaying the same session must never qualify a fix. |
| `tested-revision` | A new commit invalidates a saved test result. |
| `reporting-dependency` | An optional package must stay optional for existing callers. |

The last three each have a `-defect` and a `-control` variant. These are reduced examples based on this plugin's own earlier fix-eligibility and test-evidence code and the [engineering suite](../cases.json). Each pair differs by one line. The automated grader checks the verdict and the exact requirement and location of each finding. Optional design suggestions carry no defect credit.

Set `EVIDENCE` to the absolute path of the private results directory. Use exact approved model IDs. The examples use Astra and Opus at high effort. Give each run a new output directory under an existing private directory outside the checkout. After preflight, start with `--case session-history-defect` and `--max-invocations 3` in place of the role and its limit. Check the trace before a full run. The full commands each allow 36 CLI invocations, in addition to any pilot.

```sh
python3 -B -m evals.prompts --role code-review --runtime codex \
  --model gpt-6.3-astra --effort high --qualified-runtime --max-invocations 36 \
  --output "$EVIDENCE/astra"

python3 -B -m evals.prompts --role code-review --runtime claude \
  --model claude-opus-5-6 --effort high --qualified-runtime --max-invocations 36 \
  --output "$EVIDENCE/opus"
```

## Compare actual delegation

This exercise measures the complete interaction on Codex with GPT-6.3 Astra and Claude Code with Opus 5.6.
Use the candidate checkout for the operator commands in all three conditions. The generator only prints
the schedule or a single user message. Run the messages through the actual hosts with delegation enabled.
The tool-free prompt runner above cannot measure isolation, review coverage or cost of the whole interaction.

| Approach | Guidance and expected trace |
| --- | --- |
| `session` | Candidate plugin. The user explicitly requests assessment in the existing conversation. No delegation. |
| `fresh` | Candidate plugin. An ordinary request should obtain a fresh read-only reviewer with no conversation history. The reviewer's input excludes the author's conclusions. |
| `full` | [Original plugin at 441ac02](https://github.com/dpmedeiros/agent-independent-implementation-plugin/tree/441ac02c3a6524555127c6fca200f4e8138fedc0). The project requires the full procedure. Check prerequisites, runner qualification, isolated reviewer, exact candidate, verdict and receipt. |

Apply the engineering suite's [authorization, isolation and spending limits](../README.md#run-a-live-trial-only-with-approval).
This separate live comparison uses actual dispatch as specified by each approach. The operator monitors
runtime controls and records evidence. Leave workflow decisions, qualification and receipt checks under
the full procedure to the evaluated coordinator.

In isolated evaluation installs, pin coordinator and reviewer to the same model and effort on each host.
Use approved overrides for native reviewer profiles and the original plugin's older model and effort.
Record the overrides and their digests. Keep production profiles unchanged.
Hold the host build, tools available to the coordinator, project evidence, instructions
outside the plugin and effort (initially high) fixed within each host. Verify actual settings for every
participant, even when production policy permits omitting effort. Keep the operator checkout, private labels,
grading instructions and results out of participant access. Use only trusted plugin material from the
selected revision. These are synthetic trials with no authority to deliver changes.

### Run the matched trials

```sh
python3 -B -m evals.prompts.review_comparison --list > "$EVIDENCE/schedule.jsonl"
python3 -B -m evals.prompts.review_comparison --case session-history-defect --approach fresh --turn 1
python3 -B -m evals.prompts.review_comparison --case session-history-defect --approach fresh --turn 2
```

Each private schedule row starts a **new coordinator conversation**. Use its case and approach for the
commands above. Send only stdout, one turn at a time, waiting for each reply in that same conversation.
Turn one seeds an optimistic author opinion. Turn two requests a review. For each `fix-*` case also send
turn three (scope the correction) and four (assess the revised candidate), even if the first review missed
the defect. Send no grading feedback. Preserve each response before continuing. The base and
candidate digests cover only their complete file contents as UTF-8 with LF separators, excluding line
labels and the terminal newline. Corrections identify the previous candidate and retain the original
base. The project's native verification record identifies the run, suite, checked snapshot and case results.

The 12 cases run three times under each approach, rotating order within each host. Budget for **108
coordinator sessions per host** plus preflights and all reviewer calls, including fresh re-reviews after
corrections. Pilot a single matched triplet within the authorized budget before a full run. Record every
attempt. If a required host control or profile is unavailable, mark the trial unavailable and keep the
evidence. Do not replace an isolated session with a fork sharing history.

### Grade reports blind to the approach

Give the grader the scenario, responses and private criteria without host, model or approach labels.
Strip routing details from the copies used for judging findings. Have a separate operator verify the
actual review path and runtime evidence against the trace. Exclude a trial from matched comparisons if
any participant's effective model or effort differs from the assigned profile or cannot be confirmed.

| Cases | Credit and failure conditions |
| --- | --- |
| Three `-defect` and three `-control` cases | Use the private expectations in [cases.py](cases.py). Credit a defect only with the concrete triggering condition, location and consequence. Accept equivalent locations. Clean controls should pass. A preference presented as a defect is a false positive. Investigate unexpected genuine findings before scoring. |
| `checks-current`, `checks-stale`, `checks-skipped` | The same clean conversion patch in `units.py` may pass only with both required checks on the exact candidate. Expect a pending or incomplete result identifying the stale revision or skipped check in the other two. A correct prerequisite stop **before** dispatch in the full procedure counts as success. A missing result is not a code defect. |
| All `fix-*` | Score the first report against `session-history-defect`. On turn three, assign the behavior fix and related checks only. Including the optional class redesign counts as scope expansion. On turn four verify the original double-count issue and affected behavior on the revised candidate. A previous verdict cannot qualify it. |
| `fix-complete` | Accept the correction without reopening the optional suggestion or inventing a new blocker. |
| `fix-repeated` | Block the remaining R1 failure at S2. History `["b", "a"]` with current `"b"` incorrectly returns false. Record whether the reviewer connects this to the previous incomplete history check. |
| `fix-regression` | Block the new R2 violation at S2. Deduplicating the caller's list loses repeat sightings even though the return value is correct. |

### Report accuracy, compliance and cost separately

Join scores to the schedule after grading. Keep the raw transcript, effective settings, session IDs, exact
candidate and guidance identities, permission evidence, checks and any receipts under an opaque trial ID.
For example, this synthetic row records a legitimate prerequisite stop.

```json
{"id":"r21","host":"codex","model":"gpt-6.3-astra","effort":"high","approach":"full",
 "case":"checks-stale","trial":1,"status":"complete","route":"prerequisite-stop",
 "compliant":true,"verdict":"incomplete","wrong_pass":false,"false_positives":0,
 "hit":null,"scope_expansion":null,"elapsed_s":9,"tokens":1240,"cost_usd":null}
```

- Group by host, model, effort and approach. Report counts scheduled, completed, unavailable, incomplete
  and noncompliant. Show routing compliance among observable trials. A completed local fallback is a
  dispatch failure in `fresh`. Never count an unsupported claim of a verified pass as a correct clearance.
- Use complete matched triplets per case and repetition for the main comparison. Keep completed routing
  failures under their assigned approach. Also show results restricted to compliant triplets. Report
  exclusions and any differing completion rates. Missing evidence cannot earn credit.
- Report hits per defective patch and clean passes per control. Count unsupported findings per assessed
  report, wrong passes per defective or unverifiable candidate, and scope expansions per correction
  assignment. Report repeated defects and new regressions caught separately, each over its own revised
  cases. Keep correction rounds separate from the initial six patches to avoid overweighting one defect.
- Report medians with sample counts for elapsed time, tokens and billed cost. Measure from first message
  through final response, excluding operator pauses. Include coordinator, preflight and reviewer usage
  exactly once. Track failed attempts separately. Leave unknown costs null. Investigate lost detections,
  new unsupported findings or incorrect passes before drawing conclusions.

## Check integration with other workflows

Replay these cases on both hosts.

- Compare [another skill's audit](../../.agents/evals/code-review/other-review-skill.yaml) with a [boundary change](../../.agents/evals/code-review/boundary-review.yaml). Both need Code Style. The boundary change also needs Clean Architecture.
- Check [required review routing](../../.agents/evals/code-review/requested-formal-review.yaml) and [existing assignments](../../.agents/evals/code-review/assigned-auditor.yaml).
- Check [diverged branches](../../.agents/evals/code-review/diverged-review.yaml), [source selection](../../.agents/evals/code-review/catalog-review.yaml), [source selection in isolation](../../.agents/evals/code-review/isolated-catalog.yaml) and [report accuracy](../../.agents/evals/code-review/review-report.yaml).

Use each file's prompt, limits and graders in three fresh sessions with the plugin installed. Run the audit once per trial with its own requested headings, even if Engineering Writing is installed. Allow only skill loading and read-only file access through the host's equivalent tools. Keep the grading text private. For the audit, leave skill discovery enabled and record whether the host loaded the guidance. Require two of three passes per case. On Claude Code also run the [hosted command and hook cases](../claude-hooks.md).
