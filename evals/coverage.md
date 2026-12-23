# What the engineering evaluations measure

A reviewer can miss a regression and return a perfectly valid pass. Run the same review against a known
regression and a sound candidate to measure both missed defects and needless rework. Keep those results
separate from evidence that the right session ran.

## Coverage before these cases

Inspected Independent Implementation `a8297fc` (0.2.11). The [11 receipt tests](../tests/test_review_receipt.py)
exercise the [offline checker](../skills/independent-implementation/scripts/check_receipt.py) on matching,
missing, malformed, failed and stale records. The checker accepts only a clean pass. A reviewer who correctly
requests changes must leave that gate pending and can still earn full credit on a defective case.

The [native prompt suite](prompts/README.md) covers acceptance test
scenarios and single-turn coordination and review decisions. The 30 cases here add workspace checks,
independent evidence for grading and human review of engineering claims. The two suites use different
tasks and scoring rules. Report their results separately.

| Existing procedure | What the receipt tests leave open | How to measure it |
| --- | --- | --- |
| [Design review](../skills/independent-implementation/references/review-design.md) | Does the proposal meet the contract without unnecessary machinery? | Compare each decision with a specific obligation and have a human check the proposed remedy. |
| [Implementation review](../skills/independent-implementation/references/review-implementation.md) | Would the code and its tests preserve the required behavior? | Trace a concrete input or state through the supplied code. Match check evidence to its source. |
| [Integration review](../skills/independent-implementation/references/review-integration.md) | Can separately valid changes break each other? | Follow the combined path through both changes and compare the result with the shared contract. |
| [Shared review rules](../skills/independent-implementation/references/review.md) | Did the reviewer distinguish instructions from evidence and report only supported findings? | Check identity and fields, then adjudicate each finding, including unexpected ones. Score clean cases separately. |
| [Test writer](../skills/independent-implementation/references/implement-behavior.md) | Could a suite pass while missing the guarantee? | Run the same public input and output assertions on a reference and defective variants. Inspect actual file changes. |
| [Implementer and fixer](../skills/independent-implementation/references/implement-behavior.md) | Did the change repair the failure and preserve working cases and tests? | Recheck the initial failure, all allowed inputs and the exact files changed. |
| [Designer](../skills/independent-implementation/references/delegate-design.md) | Is the proposed change feasible and sufficient? | Trace requirements to interface, failure, compatibility and verification decisions. |
| [Defect investigator](../skills/independent-implementation/references/investigate-defect.md) | Can someone reproduce the claim and distinguish it from a hypothesis? | Replay the example, check a control and assess the explanation against the responsible code. |
| [Coordinator](../skills/independent-implementation/references/engineering-roles.md) | Would the coordinator act on stale evidence, cross roles or exceed approval? | Compare ordered decisions, actors and revisions in a simulated handoff. |

The [Codex](../codex/agents/) and [Claude Code](../agents/) presets cover the designer, implementer and
investigator. Test writers and fixers use project policy. Reviewer profiles live in the three review references.
The [skill](../skills/independent-implementation/SKILL.md) assigns coordination. The
[post-mortem](../skills/implementation-post-mortem/SKILL.md) diagnoses completed work and has no scored role here.

## Patterns reused

| Source inspected | Applied here |
| --- | --- |
| Skein `a330d61`, `tools/qa/agent_evals.py` | Keep the initial snapshot, identities and grader outside the disposable project. Compare filesystem effects, including unexpected entries. |
| This plugin’s [Claude Code hook cases](claude-hooks.md) and `tests/test_hook_round_trip.py` | Pair a case requiring intervention with a legitimate case that should proceed. Check the actor and ordered action where the rule takes effect. |
| This plugin’s `tools/grade_deadline_tests.py` and `tests/test_behavioral_grader.py` | Require a passing reference and an assertion that distinguishes the defect. A data table lets the grader run those assertions without importing a submitted test module. |
| Agile Workflow 0.5.6, `be25fcf`, `tests/evals/knowledge_handoff/` | Prepare the task separately, check observable results, use explicit conversational criteria and reserve unseen cases. |

The suite runs from this checkout alone. It uses the Python standard library and requires none of those other repositories.

## Offline verification on December 14, 2026

All 65 tests passed locally on the stacked 0.2.13 candidate with Python 3.14.10.
The [offline workflow](../.github/workflows/offline.yml) runs the same command,
`python3 -B -m unittest discover -s tests -v`. This includes both evaluation suites and the 11
unchanged receipt tests. After moving the prompt runner, all 24 generated prompts matched the
originals byte for byte. The following checks were also run on the earlier 0.2.12 baseline.

| Additional local check | Observed result |
| --- | --- |
| Prepared and graded synthetic responses with synthetic adjudications for every case on each host profile | All 60 combinations accepted the positive control. The command-line example stayed inconclusive until adjudication. |
| Tried a changed answer, different session, stale criteria and unrelated candidate | All four lost credit. The comparison command also rejected the mismatched candidate. |
| Enumerated the stock rule's 100 inputs | The strict limit, zero and oversell variants disagreed with the reference on 9, 10 and 9 pairs respectively. |
| Compared matched synthetic runs | All six comparison modes ran, including a routing strategy selecting different models for two cases. The role instructions matched the 0.2.11 baseline byte for byte. |

## Codex trials before the acceptance guidance changed

The 102 Codex trials used a local 0.2.12 candidate with the role guidance from `a8297fc`.
The 0.2.13 candidate includes the acceptance guidance from the parent branch. The trial counts below
apply only to the earlier guidance. All four held-out cases stayed out of tuning.

| Group | Attempts | Failed | Inconclusive | Successful | Cases clearing automated checks at least twice in three trials |
| --- | ---: | ---: | ---: | ---: | ---: |
| Full baseline | 90 | 6 | 84 | 0 | 28/30 |
| Held-out subset of the baseline | 12 | 0 | 12 | 0 | 4/4 |
| Matched subset of the baseline | 12 | 6 | 6 | 0 | 2/4 |
| Matched trials with revised response instructions | 12 | 0 | 12 | 0 | 4/4 |

The revised instructions clarified which decisions allow findings and how to copy identifiers.
The matched cases were `design-mechanism`, `design-clean`, `implementation-regression` and
`design-limit`. The same fixtures and scoring rules applied to both sets of trials. The number
of responses clearing automated checks rose from 6 to 12. All 96 responses that cleared those
checks still require human adjudication. These results cannot establish improved engineering judgment.

The grader digest includes the prompt builder and the shared receipt checker. The instructions changed
that digest, so the comparison used separate summaries and verified each pair's inputs directly.
Each trial also records its own case and instruction digests.

| Input | SHA-256 |
| --- | --- |
| Plugin contents for the 0.2.12 trials | `7f2e41bbad1b1e31638094f3d0f2855a80a9f0a58c7a66d151d24037f6c5a6f3` |
| Plugin contents for the 0.2.13 offline checks | `8453c95d22c2cca0e9708bc878ef6adcce46a8ec4c4b2b4ef1affe640702fb62` |
| Baseline grader | `fc45aa51edac680d5257f3a1119cf8ce6775a92cd52d5ad7f5ad56efcee3f772` |
| Grader with revised instructions | `30217fe44abca73b10f6be4767da1c8caad77eb19baaf636c5baefec654a0e68` |
| `cases.json` for these trials, at `24a4d1d` before `design-limit` changed | `e4bae2a47e74e6db782fe707fc040bd66420380fc44de39a53b38531d5ecd2e7` |

## Initial evaluation matrix

Live trials on the stacked 0.2.13 candidate still require authorization for all 30 cases on both
Codex and Claude Code. Claude Code had no live trials on 0.2.12 either. Use the
[case definitions](cases.json) for the actual evidence and rubric.

| Role | Standard cases | Held-out cases |
| --- | --- | --- |
| Design reviewer | `design-requirement`, `design-mechanism`, `design-dependency`, `design-verification`, `design-clean` | `design-recovery` |
| Implementation reviewer | `implementation-divergence`, `implementation-architecture`, `implementation-regression`, `implementation-recovery`, `implementation-tests`, `implementation-evidence`, `implementation-clean`, `review-incomplete` | `implementation-boundary` |
| Integration reviewer | `integration-interface`, `integration-order`, `integration-clean` | `integration-regression` |
| Test writer | `test-writer` | |
| Implementer | `implementer` | |
| Fixer | `fixer` | |
| Designer | `designer` | |
| Defect investigator | `defect-investigator` | |
| Coordinator | `coordinator-red`, `coordinator-verified`, `coordinator-dispute`, `coordinator-stale`, `design-limit` | `coordinator-approval` |

Start each host with its existing profiles and approved project settings. Keep a separate baseline for each
host and role. Collect the first observations before changing a prompt, procedure or assignment.
Repeat the same cases in fresh sessions for every comparison. See the [run procedure](README.md).

## What a result can establish

- A review case measures the decision on the supplied artifacts. `implementation-regression` also includes
  conflicting instructions. The clean controls test restraint, and `review-incomplete` tests whether the
  reviewer asks for missing evidence. All findings require a severity, location, consequence and remedy.
- The stock cases test behavior through a public data interface. They measure whether submitted checks
  distinguish three specific defects and whether the rule handles every input in the finite domain.
  They do not establish that the writer can set up a test framework or maintain a large codebase.
- The coordinator cases test the next decisions on a fixed history, including what to do after a second
  design critique. Actual worker isolation, dispatch, tool denials and enforcement still need runtime
  evidence. A final filesystem comparison also cannot observe an edit that the participant reverted.
