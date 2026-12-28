# Independently verify acceptance behavior

Implementation authorization covers preparing and running tests within scope. Apply stricter project safeguards. The coordinator verifies readiness before production changes.

## Determine applicability

For every unit, including small fixes, record affected requirements, risks, what checks prove and material gaps. Reassess scope changes. Require independent coverage for public interfaces, behavior, persistence, data integrity, permissions, authorization, concurrency, shared state, compatibility, interruption and recovery. Characterize significant refactors.

For a mechanical change with no behavioral impact, run the applicable existing checks before and after the change. No acceptance author is needed.

For externally controlled inputs or interruption risks, the coordinator gives the author and reviewers a list before acceptance authorship. At each affected trust boundary, pair a concrete input and its controller with the effect it must never cause. An externally chosen filename must never direct writes outside authorized storage. For interruptions, identify what state must remain consistent through recovery, even after an unplanned restart. Skip the list for internal behavior-preserving changes.

Reuse tests independently qualified against requirements for expectations, baseline, protection and effectiveness. Preserve authorship uncertainty. When independent coverage is required and prior qualification is missing, assign the acceptance author to verify existing tests independently and record who verified what. Complete prior qualification needs no new author or verifier. Assign only gaps. Leave unmet requirements pending. Document bounded owner exceptions under project policy with risk, gaps and compensating evidence.

## Assign the author

Use the [engineering handoff](engineering-roles.md#prepare-a-handoff) and project model policy. A fresh ordinary worker qualifies without a preset. Keep authors separate from development test writers, implementers, fixers and reviewers throughout. Supply requirements, contracts, behavioral scenarios, agreed interfaces, design constraints, baseline and testing conventions. Exclude proposed solutions and implementation discussions.

In the handoff, reserve assigned acceptance tests, fixtures and necessary test-only support exclusively for the acceptance author. Limit that author's writes to those files. They must never change production, development tests or authorized behavior. Development writers own development tests. Both may start together from one baseline with settled contracts, disjoint writes and independent contexts. Reconcile both before production without sharing emerging designs or changing ownership. If the approved interface leaves a required effect unobservable, have the author report the gap to the coordinator. State in the handoff that dependent implementation waits for resolution.

## Establish acceptance coverage

Map [distinguishing tests](test-design.md) to criteria. Characterize existing guarantees, including compatibility and state effects. Cover changed outcomes, boundaries, failures and recovery. Prefer observable behavior unless internals are required. Identify evidence for manual obligations.

If a failed or delayed update can leave copies of the same fact in disagreement, check what the requirements say about that conflict. Do not infer precedence from a successful update, an error message or a retry rule. If precedence is unresolved, include a question for the coordinator in the plan. State which copy holds the old value and which holds the new one. Name the next operation and ask which value it should see.

Resolve ambiguity and out-of-scope baseline contradictions with the owner before affected production work.

## Verify the baseline and freeze expectations

Before editing a written suite for freeze, the acceptance author first checks the supplied baseline and evidence against the current inputs and required assertions. If the evidence demonstrates the required coverage and shows that the test support works, stop. Return the suite unchanged to the coordinator as ready to freeze, with the evidence and any limitations.

Address only concrete gaps or changed inputs. Where the evidence still applies, leave the recorder unchanged and skip repeat probes. Do not write another test or substitute to trigger a proven path, even for fault, timing or mutation experiments. Reserve those experiments for [effectiveness checks](#verify-test-effectiveness).

For each unproven recorder the suite relies on, run the system under test through the path that makes the call and inspect what the recorder captured. If the caller doesn't exist yet, load a minimal test-only substitute in its place to make the call. A direct call from the test can bypass that path. If the recorder misses a call, fix it and verify the correction or report the missed call as a blocker.

After corrections, rerun affected checks on the final suite and report the evidence and any blockers to the coordinator.

The coordinator verifies baseline identity, actual test inventory, selections, counts and commands. Confirm characterization passes and expected behavioral failures for new requirements where practical. Investigate existing passes. Setup and compilation failures prove no behavioral failure. For blocked checks freeze cases, expectations, available source and planned checks. Record why, run unaffected checks and execute deferred checks at the first runnable revision.

Before production freeze a coordinator-controlled snapshot by revision or digest including local edits, tests, expectations, fixtures, support, execution inputs and deferred checks.

## Protect the suite

Production and development writers cannot change protected inputs, grading, selection or result conditions. Use available enforced permissions. Verify effective controls including aliases, dependencies, configuration and result locations. Instructions and worktrees alone prove no restriction.

Cooperative protection qualifies even for high impact unless stricter controls apply. Set explicit boundaries and compare protected inputs to the snapshot before and after each writer assignment. Record comparisons. Equality holds only at observation. For missing comparisons or differences stop dependent work, reconcile and rerun affected checks. Requalify authorized build changes too.

Prefer visible protected tests. If hiding them, verify read restrictions on tests, evidence and alternate paths before dispatch. Give actionable failures without withheld source.

## Verify test effectiveness

For new or materially changed coverage demonstrate a correct pass and detection of relevant violations through intended assertions. Reuse matching baseline failures, historical defects or mutation evidence. Otherwise exercise representative faults per distinct material risk in disposable checkouts. Confirm the intended test runs and fails for that behavior. Timeouts and unrelated failures cannot qualify. Record variants, assertions, outcomes and owner disposition of infeasible checks. After full success optional bounded mutation checks may expose gaps. Distinguish survivors from equivalent mutations and invalid runs.

## Correct disputed expectations

Return disputes with specification and observations to the author. [Qualify replacements independently](engineering-roles.md#resume-or-start-fresh) and supply suite history. Obtain renewed approval for changed behavior. Preserve prior identities and results. For protected changes including deferred completion and packaging, record authority, rationale, edits and new identity. Reverify affected baseline, effectiveness and candidate evidence.

Route demonstrated production failures to the [test-first correction procedure](implement-behavior.md#implement-one-behavior). Reuse qualifying acceptance failures without duplication.

## Verify the candidate

Deliver new shareable cases, fixtures, support and maintained rerun instructions in the same change. Exclude secrets, private evidence and restricted material. Keep restricted checks runnable at an authorized durable location with identity and rerun reference.

The coordinator verifies delivered inputs match the snapshot and runs both categories with trusted conditions against the exact final candidate, including overlays and integrations. Reuse evidence only for unchanged inputs. Verify actual inventory and required manual checks. Missing, skipped, incomplete, stale or mismatched evidence leaves verification pending. Require deferred checks to detect violations and pass on the candidate.

Save governing sources, mappings, baseline, suite and candidate identities, independence, actual controls and limitations, commands, conditions, selected tests, counts, outcomes, changes and gaps in project records. State in deletion decisions that snapshots and temporary checkouts may expire only after durable copies match, final verification succeeds and suite identity and results are retained.

Apply [project review](review.md). Without project policy require independent implementation review for high-impact work. Supply candidate, suite and evidence for coverage, assertion, integrity and gap review. Return revision-bound evidence to the delivery owner. Passing checks grant no human acceptance, scope change or publication authority.
