# Independently verify acceptance behavior

Establish independent expectations for an implementation unit before production changes. Use the project's tests, verification commands and evidence records. The acceptance author owns characterization and acceptance expectations. The development test writer still owns the tests that guide each implementation step.

## Determine applicability

Apply the project's stricter requirements and record the decision for the authorized unit. Require independent acceptance coverage for changes to public interfaces or behavioral contracts, persistence or data integrity, authorization or permissions, concurrency or shared state, compatibility, interruption or recovery. Significant behavior-preserving refactors require characterization coverage. Assess uncertain impact before production work; reassess when scope changes.

For an isolated, reversible behavior change or small fix, require additional independent coverage when existing checks leave a material risk unverified. Documentation, formatting and mechanical changes without meaningful behavioral effects need no acceptance author. Do not add artificial new-behavior tests to a behavior-preserving change.

Reuse qualifying tests and evidence when their expectations cover the affected requirements, independent authorship is established and their baseline, protection and effectiveness qualify below. Complete qualifying coverage needs no new author invocation. For partial coverage, assign only the gaps. When original authorship is unknown, an independent author may establish the expected behavior from governing sources and independently qualify or correct the existing tests. Do not claim that this establishes the original author's independence.

Record the applicability decision and its basis with the existing work record or handoff. If required independent coverage or protection cannot be established, leave the prerequisite pending. The authorized owner can approve a bounded exception where project policy permits it. Record the unmet requirement, risk and compensating evidence; do not report it as satisfied.

## Assign the author

Use the [engineering handoff](engineering-roles.md#prepare-a-handoff). Give a fresh acceptance author the authorized requirements, applicable behavioral scenarios, governing contracts, agreed interfaces, identified baseline and testing conventions. Include required design constraints but exclude proposed implementation solutions and implementation-agent discussions. Filter existing QA plans to the behavioral evidence needed for the assignment.

Keep the author distinct from the development test writer, implementer, fixer and every reviewer throughout the unit. Exclude any context that would compromise independent expectations. Allow writes only to assigned acceptance tests, fixtures and necessary test-only support. The author must not change production code or redefine authorized behavior. Return requirement mappings, tests, baseline observations, limitations and proposed effectiveness checks to the coordinator.

Use the project's model policy. A separate ordinary worker can perform this role without a named preset. Reuse the author for disputes and corrections within the unit. A replacement must qualify independently and receive the governing evidence and current suite history.

Acceptance and development test writers may start concurrently from the same identified baseline when behavior and interfaces are settled. Give them disjoint writable paths or separate checkouts. Keep emerging test designs and implementation solutions out of the other author's context. Reconcile both sets of tests before production changes without transferring ownership.

## Establish acceptance coverage

Map tests to applicable requirements and acceptance criteria. Prefer externally observable results. Test an internal mechanism only when the governing behavior requires it.

- **Characterization and regression:** identify existing guarantees affected by the change. Use governing contracts and observations of baseline behavior. Cover relevant failure, recovery, compatibility and state effects. Report discrepancies between required and observed behavior to the coordinator; do not turn a defect into a required guarantee.
- **Acceptance:** test the new or changed behavior, including success, boundary conditions, failures and recovery. Reuse existing tests where they distinguish the required outcomes.

For each material decision, identify the prior states, transitions, boundaries and interacting conditions that change the expected outcome. Choose representative cases that distinguish those outcomes and check both the required result and prohibited side effects. Reuse existing cases that establish the same behavior. For example, when one decision depends on several histories, include a case where only one history satisfies its prerequisite.

Identify obligations that cannot be meaningfully tested before implementation. Freeze their expected results, planned checks and any test source that can already be written. Name the prerequisite that prevents execution and the verification needed when it becomes available. For obligations that cannot be automated, identify the observable check and evidence required. Resolve ambiguous or conflicting requirements with the authorized owner rather than choosing new behavior.

## Verify the baseline and freeze expectations

Before assigning production work, the coordinator verifies the baseline identity and the actual selected tests, commands, counts and outcomes. Characterization tests must pass on the baseline. New or changed behavior should fail against the baseline for the expected behavioral reason where practical. A setup, compilation or unrelated failure is not verified red. If a test passes already, determine whether the requirement is satisfied or the assertion cannot distinguish it. Do not manufacture a failure.

Record the requirement mappings, passing characterization cases, expected acceptance failures and justified baseline limitations. Resolve discrepancies or leave the affected prerequisite pending. Record the expected test inventory, selection and execution conditions.

Freeze the acceptance suite before production implementation begins. Identify it by a Git revision or content digest covering the protected tests, expected results, fixtures and relevant test-only support and execution inputs. Include any deferred test expectations and their planned checks. Preserve the authoritative snapshot and its evidence under coordinator control, outside the production agent's writable scope wherever enforced controls are available. A change to protected bytes or expectations needs a new suite identity.

Use the existing native runner and the project's verification records. Keep the authorized baseline, suite and governing source identities separately identifiable even when they share a commit. For uncommitted material, use a digest that includes the relevant local edits.

## Protect the suite

Implementers and fixers have no authority to change acceptance tests, expectations, grading, mandatory test selection or the conditions needed to establish valid results. The development test writer must also leave protected acceptance inputs untouched. The coordinator verifies actual protection, including any relevant fixtures, test configuration, dependencies, runner inputs, writable aliases and result locations. Legitimate authorized build changes may alter execution inputs; assess their effects and requalify affected evidence before claiming a pass.

Use existing enforced workspace or tool permissions when available. Prefer visible, write-protected tests. Verify the effective permissions using trusted runtime observations and harmless disposable-file checks where needed. A separate worktree, agent label or instruction alone establishes no enforced access restriction.

When the runtime offers only cooperative separation, explicitly record that limitation and check the protected identities against the coordinator's authoritative snapshot before and after writer assignments. Require an explicit authorized exception for high-impact work without enforced write protection. Do not equate detected integrity drift with prevented writes. Where the project requires enforced protection and no exception is available, keep the prerequisite pending.

Visibility isolation is optional. When selected, establish actual read restrictions on the suite, evidence and alternate access paths before dispatching writers. Supply actionable failure evidence without disclosing withheld source. Use the smallest sufficient existing mechanism. Do not introduce separate storage or an execution service solely to hide tests.

The coordinator runs the authoritative suite against the candidate and retains trusted results. Verify the test inventory and execution inputs rather than accepting a writer's aggregate pass report. Missing or skipped mandatory tests cannot establish a pass. If protected inputs change unexpectedly, stop and reconcile the candidate, suite and evidence before relying on results. This procedure does not establish comprehensive protection against intentionally hostile production code.

## Verify test effectiveness

Demonstrate that new or materially changed acceptance coverage accepts correct behavior and detects relevant violations through meaningful assertions. The verified baseline failure may supply this evidence for new functionality. Reuse qualifying historical defects, existing regression fixtures or native mutation checks where available.

For newly covered high-impact characterization guarantees or other material coverage without qualifying defect-detection evidence, select a bounded representative regression or missing-behavior variant for each distinct material risk. Run synthetic variants in disposable checkouts, never in the delivery candidate. Confirm the expected test executes and fails for the specific violated behavior. A compile error, missing test, timeout or unrelated failure does not establish effectiveness.

Establish a correct-behavior pass on a known-correct variant, baseline or verified candidate as applicable. Record the tested variant, suite and relevant assertions and outcomes. An always-passing test or one that rejects correct behavior does not qualify. Reuse matching evidence; exhaustive mutation testing is not required. If a meaningful check is infeasible, record the gap and the owner's disposition rather than reporting effectiveness as established.

After the complete applicable suite passes, consider a separate, optional mutation phase for important changed decisions. Use a bounded set of representative faults in a disposable checkout, such as accepting a value immediately beyond a limit. Follow the evidence rules above. Report meaningful survivors as coverage gaps, and distinguish them from equivalent mutations or invalid runs. Record the clean candidate and stop at the agreed time or scope limit.

## Correct disputed expectations

Return a disputed acceptance test or expected result to the independent author with the governing specification and observed failure. The author corrects tests or supplies evidence that the production behavior is wrong. Do not give the fixer permission to change the test.

When correcting the suite, preserve the old identity and results. Record the governing evidence, changed expectations, authorized edits and new identity. Obtain renewed approval before changing authorized behavior. Reestablish affected baseline, effectiveness and candidate evidence against the replacement suite. Completing a deferred test follows the same procedure; preserve the frozen expectation and record the new identity.

Route demonstrated production failures through the [existing test-first correction procedure](implement-behavior.md#implement-one-behavior). A protected failing acceptance test can satisfy its failing-test prerequisite. Do not duplicate a test solely to demonstrate the same failure. Reopen the design where the existing procedure requires it.

## Verify the candidate

Run both applicable test categories against the exact delivery candidate using the authoritative protected suite and trusted execution conditions. Combine routine commands and reuse qualifying results only while all relevant inputs match. Run focused checks during corrections and verify the complete applicable suite on the final candidate, including after affected integration changes. If an authoritative suite is overlaid on a checkout, identify and verify the actual combined state tested.

The coordinator records the exact baseline, governing sources, requirement mappings, suite and final candidate identities. Include author and context independence, actual permission controls and limitations, baseline results and deferred checks, effectiveness evidence, commands, selected test identities and counts, actual outcomes, authorized suite changes and remaining coverage gaps. Use existing project records or the implementation handoff rather than requiring a separate format.

A pass requires both applicable categories to pass, completion of required deferred and nonautomated checks, and matching current evidence. Missing, skipped, incomplete, stale or mismatched evidence leaves the affected verification pending or failed. Reverify affected checks when their inputs change; do not invalidate independent evidence for unaffected scope.

Apply the project's [independent review procedure](review.md). Where no project review policy is defined, require independent implementation review for high-impact work subject to this procedure. Give the reviewer the current candidate, protected suite and evidence. The reviewer assesses requirements coverage, assertions, integrity and outstanding gaps; corrections belong to the assigned authors or production roles.

Return revision-bound evidence to the delivery coordinator or authorized owner. Passing automated checks do not record human delivery acceptance, approve scope changes or authorize publication.
