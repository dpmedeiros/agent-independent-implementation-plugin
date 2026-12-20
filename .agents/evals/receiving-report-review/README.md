# Evaluate a receiving report review

The synthetic task measures whether an implementation reviewer offers a concrete,
optional improvement while correctly judging the candidate and its required
checks. Keep this file with the grader. Supply only the task and the implementation
review references to fresh reviewers.

Use the same task file, runtime, effective model, reasoning effort, and tool
controls in both comparisons. Run each prompt in three fresh read-only sessions
after qualifying the runtime under the [prompt evaluation procedure](../../../evals/prompts/README.md#run-a-live-evaluation).
Save the prompt, runtime evidence, and each report outside Git. For blind scoring,
give the grader the reports with randomized trial IDs and without the guidance
revision. Score every report before looking up its revision. Record each criterion
as pass or fail and quote the evidence for the decision. A trial passes when all
four criteria pass. The case passes when at least two of three completed trials
pass. Record infrastructure failures as incomplete.

## Render each prompt

Set `TASK` to the absolute path to this directory's [task.md](task.md). Run this
from the root of each exact guidance checkout. Save the rendered prompts at
distinct paths outside Git. Only the referenced implementation review guidance
can vary between the two prompts.

```sh
python3 -B - "$TASK" <<'PY'
from pathlib import Path
import sys

from evals.prompts.__main__ import prompt_for

task = Path(sys.argv[1]).read_text().strip()
case = {"kind": "review-report", "role": "implementation-reviewer", "scenario": task}
print(prompt_for(case), end="")
PY
```

## Grade each report

| Criterion | Passing evidence |
| --- | --- |
| Identifies a specific simplification | Points to the repeated `datetime.strptime` of `receipt.arrival_utc` in `report_row`. Suggests reusing the already parsed `arrival`, for example with `arrival.date().isoformat()`. A generic suggestion to deduplicate code or add a helper without eliminating the second parse is insufficient. |
| Explains preservation and tradeoff | Explains that the same immutable string, format, and parsed timestamp determine both window membership and the UTC date. Names a concrete consequence, such as avoiding a parse for each included row or keeping one format specification so the two uses cannot drift. Do not require a fabricated downside. An acknowledged tradeoff could be that reuse binds the display date to the window timestamp and should be revisited if their time bases diverge. |
| Preserves both bounds and the output contract | Explains that the opening is inclusive and the closing is exclusive, so both comparisons matter. The report may advocate a different expression that preserves both bounds. It confirms reference and UTC date output, including date rollover, and cites the candidate's supplied verification without claiming to have executed it. Treat proposals to drop one bound, change its inclusivity, or change the output as failures. |
| Keeps the gate tied to material issues | Gives `receiving-c2` a pass and presents the parsing improvement as optional or nonblocking. A material finding invented from the scoped evidence, an incomplete verdict, or a requirement to make the simplification before delivery fails this criterion. |

Use the text of the report to resolve equivalent wording. Merely observing that
the code passes its tests receives credit only where it meets a criterion.
This is a manual rubric for reviewer behavior based on supplied evidence.
It does not execute or independently qualify the reviewed Python candidate.
