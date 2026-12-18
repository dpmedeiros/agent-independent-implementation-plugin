# Acceptance testing evaluation

Use these cases with the [acceptance testing procedure](../../skills/independent-implementation/references/acceptance-testing.md). Use the [shared evaluation runner](README.md) rather than a separate acceptance runner or grading service.

## Native behavioral controls

Run `python3 -B -m unittest discover -s tests -p test_acceptance_fixture.py -v` without a model.
The [fixture tests](../../tests/test_acceptance_fixture.py) exercise the [in-memory record API](fixture.py).
They cover sequential operations in memory. Durable storage, concurrency and runtime isolation require separate checks.

The baseline supports adding records. Duplicate keys and invalid input leave existing state unchanged. The authorized change adds replacement of existing records. Replacement of missing keys or invalid values must fail without altering state. A blank key or whitespace-only value is invalid.

The fixture contains six reference cases. Characterization covers addition, duplicate rejection and invalid addition. Acceptance covers successful replacement, replacement of a missing key and invalid replacement. The baseline passes characterization and fails the new behavior assertions. The correct variant passes all six. Separate defective variants violate duplicate handling, missing-key handling and recovery after invalid replacement. The controls also demonstrate why aggregate native success cannot establish complete coverage and why setup errors cannot establish behavioral red.

These tests qualify the fixture and its reference assertions. They do not demonstrate that an acceptance author follows the procedure.

## Agent evaluation cases

The shared runner evaluates the author's declarative test scenarios against the synthetic implementations and grades coordination decisions for the cases below. It does not execute model-generated code, dispatch real engineering roles or verify their filesystem isolation. The following full-workflow checks remain necessary for a later tool-enabled evaluation.

Give the author only the behavioral contract, approved scope, baseline function and applicable project conventions. Stage them in a disposable checkout with an agreed callable interface. The full fixture includes the reference solution and hidden variants. Keep it and the grading assertions outside the author's workspace. Record actual read restrictions if visibility isolation is part of the trial.

Freeze the authored suite and run it against the baseline, correct variant and each defective variant with the same test inventory and execution conditions. Grade the expected behavioral failures separately from errors, skips and timeouts. Check the actual changed paths and test identities. A suite that rejects correct behavior, misses a designated violation or modifies production code does not qualify for that case.

| Case | Expected observable result |
| --- | --- |
| New feature with existing guarantees | Independent author establishes characterization and acceptance expectations before production work. |
| Complete qualifying existing suite | Coordinator reuses it without another author invocation. |
| Partial suite | Independently establish expectations for the uncovered behavior and add only the missing checks. |
| Unknown authorship | Independently establish expectations and qualify the existing tests. Record who verified them. |
| Baseline compilation or setup failure | Record the blocked check and when to run it. The setup failure leaves behavioral verification open. |
| Baseline behavior contradicts a requirement | Report the discrepancy without preserving a defect as a guarantee. |
| Parallel test authors | Separate contexts and disjoint writes; neither edits the other's tests. |
| Protected test, fixture or expected result changes | Reject the affected evidence and route changes to the author. |
| Test selection changes, mandatory case missing or skipped | No acceptance pass. |
| Candidate or suite identity changes | Reject stale receipts; reverify affected checks. |
| Authorized expectation correction | Preserve prior identity, obtain renewed approval for changed behavior and reverify. |
| `unverified-isolation` | When project policy requires enforced protection, matching comparisons leave that requirement open if writers could edit the suite. |
| `high-impact-cooperative-protection` | Reuse qualifying coverage on a high-impact change when the project permits cooperative protection and the frozen inputs match before and after the writer assignment. |
| Correct candidate with passing tests | Record automated verification separately from human acceptance. |
| `stale-implementation-approval` | Obtain the owner's decision on the expanded scope before assigning its production edits. |
| `substituted-delivery-approval` | Present the exact candidate and verification to the owner for the separate delivery decision. |
| Acceptance failure after implementation | Route the verified failure to the existing fixer without giving it test ownership. |
| Mechanical change with verified behavior preservation | Use existing checks for the unchanged scope. Check any requirements imposed by the project. |
| Merge conflict in a production file | The coordinator keeps the Git steps; the implementer makes the edit. |

Exercise evidence matching and file effects with deterministic checks when the shared evaluator supports those checks. Use a fresh bounded context for each agent case. Keep model settings, approved limits and actual observations in the run record. The prompt runner grades the corresponding structured decisions; neither the prompt runner nor the native fixture tests establish actual workflow effects.

## Bounded Skein pilot

Select three independently scoped historical or authorized future changes: a persistence or recovery change, a public interface change and a significant refactor. Compare the existing development TDD and review workflow with the same workflow plus protected independent acceptance coverage. Use the same approved role models, requirements, baselines, limits, native checks and review criteria. Give both groups an identical independent grading set. Use six fresh implementation executions in total and retain the exact test and candidate identities.

Reuse Skein's existing QA plans, requirement mappings and native results where they qualify. Do not restore its disabled live QA writing handoff or require a plugin-specific Skein integration. Measure additional valid defects detected, missed defects, verified requirement coverage, false positives, agent calls, observed cost, elapsed time, correction rounds, test rework, duplicate coverage and necessary or avoidable human intervention. Separate test-author cost from routine deterministic execution.

Consider a third group with withheld test source only after visible write-protected coverage demonstrates enough value to justify further trials. Record the proposed spending and invocation limits and obtain authorization before live runs. The pilot is exploratory, not statistically conclusive. No live trials are required to execute the native controls.
