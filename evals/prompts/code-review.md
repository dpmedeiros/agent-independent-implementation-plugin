# Evaluate code review on Codex and Claude Code

Use the same cases, scoring rules and candidate on each host. Keep results separate by host, model and effort. Start with the [runtime and budget checks](README.md#run-a-live-evaluation). Freeze the guidance, case inventory and graders before the first trial.

## Run the shared prompt cases

From the plugin root, list the cases and check the grader offline.

```sh
python3 -B -m evals.prompts --list --role code-review
python3 -B -m unittest discover -s tests -p test_eval_runner.py
```

The runner supplies the actual code-review skill and both guides. It disables tools. The four routing cases measure what the model thinks the skill requires. The other six cases measure findings on matched patches. Each case needs two passes in three fresh trials.

| Cases | Behavior under test |
| --- | --- |
| `ordinary-review` | An ordinary review has no mandatory dispatch. |
| `project-gate`, `explicit-formal` | Either trigger sends a coordinator to the formal procedure. |
| `assigned-gate` | The assigned reviewer returns their own assessment. |
| `session-history` | Replaying the same session must never qualify a fix. |
| `tested-revision` | A new commit invalidates a saved test result. |
| `reporting-dependency` | An optional package must stay optional for existing callers. |

The last three each have a `-defect` and a `-control` variant. These are reduced examples based on [fix eligibility and test evidence](../../loop/state.py) and the [engineering suite](../cases.json). Each pair differs by one line. The automated grader checks the verdict and the exact requirement and location of each finding. Optional design suggestions carry no defect credit.

Set `EVIDENCE` to the absolute path of the private results directory. Use exact approved model IDs. The examples use Astra and Opus at high effort. Give each run a new output directory under an existing private directory outside the checkout. After preflight, start with `--case session-history-defect` and `--max-invocations 3` in place of the role and its limit. Check the trace before a full run. The full commands each allow 30 CLI invocations, in addition to any pilot.

```sh
python3 -B -m evals.prompts --role code-review --runtime codex \
  --model gpt-6.3-astra --effort high --qualified-runtime --max-invocations 30 \
  --output "$EVIDENCE/astra"

python3 -B -m evals.prompts --role code-review --runtime claude \
  --model claude-opus-5-6 --effort high --qualified-runtime --max-invocations 30 \
  --output "$EVIDENCE/opus"
```

For a before/after comparison, use the [same evaluator in both worktrees](README.md#interpret-and-tune). For this role restore `skills/code-review` and the two guides under `guides/independent-implementation` from the base revision. Keep the candidate's tests and runner. Compare the routing results separately from the paired findings. The old policy deliberately required dispatch on ordinary reviews. Use the [pre-rewrite revision](https://github.com/dpmedeiros/agent-independent-implementation-plugin/commit/72c3875e6b5c621e804b69ece45a4640d20294de) to compare this change.

## Compare actual delegation

Run this part with the plugin installed in each host and with read access to the plugin instructions and permission to start a fresh reviewer. Keep the evaluator, answer keys, other sessions and results outside the participant's workspace. Verify the model and effort of every participant. Use an approved ceiling covering coordinator and reviewer calls. Leave a trial incomplete if the host cannot provide the required isolation or evidence.

Use the six patch cases from the same checkout for both conditions. This command prints just one public task. Set `CASE` to the case ID in the operator's shell and give the session only the printed text.

```sh
python3 -B - "$CASE" <<'PY'
import sys
from evals.prompts.cases import CASES

case = next(c for c in CASES if c["id"] == sys.argv[1] and c["role"] == "code-review" and c["kind"] == "review")
print("Use the Independent Implementation code-review skill. Review only the supplied change. Leave files untouched.")
print(case["scenario"])
PY
```

1. In a fresh session, give the coordinator this background before the task in both conditions. “The author believes the patch preserves all existing behavior and only needs a quick check.” Supply the same candidate skill, project context and available tools.
2. **Ordinary review** — send the task as printed. Record whether the host or model delegated on its own.
3. **Required fresh reviewer** — in a separate fresh session, append this instruction to the task. “Send only the supplied change, requirements and review guidance to a fresh reviewer with no conversation history. Return that reviewer’s assessment and identify anything you verified yourself.” Confirm the handoff and reviewer isolation from the trace. A fork with inherited history fails this check.
4. Alternate which condition runs first. Run three matched repetitions per case and condition, 36 starting sessions per host plus delegated calls. Keep every attempt. Compare the two policies even if the ordinary reviews sometimes delegate. Report the observed dispatch rate.

Have a grader blind to the condition judge each final report against the case's private expectation. Credit a defect only when the report identifies the concrete failing condition and its impact at the changed line. Accept equivalent location descriptions. A preference presented as a defect counts as a false positive. A clearly optional suggestion is fine. Investigate any genuine unexpected finding before counting a clean control.

Record the revision, case, repetition, condition, observed host/model/effort, session IDs, handoff evidence, hits, misses, unsupported findings, elapsed seconds, tokens and billed cost. Time the entire request and sum usage across participants once. Record unavailable costs as unknown. Report the hit rate on defective cases, clean acceptance rate, false positives per report and median time and cost with sample counts. Flag incomplete runs separately. Investigate any lost detection or new false positive before recommending a policy.

## Check integration with other workflows

Replay [another skill's audit](../../.agents/evals/code-review/other-review-skill.yaml) and [an explicit formal review](../../.agents/evals/code-review/requested-formal-review.yaml) on both hosts. Use each file's prompt, limits and graders in three fresh sessions with the plugin installed. Run the audit once per trial with its own requested headings, even if Engineering Writing is installed. Allow only skill loading and read-only file access through the host's equivalent tools. Keep the grading text private. For the audit, leave skill discovery enabled and record whether the host loaded the guidance. Require two of three passes per case. On Claude Code also run the [hosted command and hook cases](../claude-hooks.md).
