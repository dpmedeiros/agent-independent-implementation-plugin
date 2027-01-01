# Implement and fix code

## Coding standards

Read the project's coding rules and the [code style guide](../../../guides/independent-implementation/CODE_STYLE.md) before the first edit unless already in context. Follow the applicable references.

## Dependency changes

Before assigning a change that adds or upgrades a third-party dependency, the coordinator completes the checks that the user's and project's dependency rules require. The handoff names the approved package and version, includes the evidence, and tells the assigned writer to make the change with the project's package manager, compare the resolved dependencies with that evidence, and return any difference to the coordinator before continuing. If a check needs a scratch project, assign it as a probe.

## Recover from an early edit

If you edited code, tests, scripts, hooks or configuration before loading this skill, stop editing. Save only your own edits aside, as a patch file or a stash of those paths, so other uncommitted work stays in place. Restore those paths to the baseline. Don't give the saved edits to the test writer or implementer as the expected solution, because each role derives its work from the requirements. Report the deviation with the unit's evidence, then follow this procedure from the first step.

## Keep the coding roles independent

The [coordinator boundary](../SKILL.md#coordinator-boundary) lists what the coordinator may not write. Assign the writing of each such file, and of every file covered by [Recover from an early edit](#recover-from-an-early-edit), to a coding role. That includes new scratch probes, experiments and verification harnesses, mechanical and behavior-preserving edits, and merge-conflict resolutions. Give a harness that exercises the behavior to the test writer. Give a probe or experiment containing production code to the implementer or fixer, or to a separate worker that has held and will hold no other role in the unit. Give an instruction file to the implementer or fixer.

The development test writer owns development tests and expected results throughout the work. The independent acceptance author owns the protected acceptance suite. Send disputed tests or expectations to their respective author with governing specification evidence.

Resume or replace the assigned test writer, implementer, and fixer for their respective roles under [Resume or start fresh](engineering-roles.md#resume-or-start-fresh). A replacement is a fresh agent that has held none of the other roles and receives its scope and evidence. If a required agent is unavailable, name the missing role and the blocked step. Continue only work that can meet the applicable role and approval requirements.

## Implement one behavior

Confirm the authorized behavior, target checkout, relevant baseline, and required verification before assigning writers. Sequence edits to the same behavior so the verified evidence still applies when the next agent starts. At the implementation-unit level, assess [independent acceptance coverage](acceptance-testing.md#determine-applicability) and establish any required frozen suite before assigning production changes. The development test writer may work concurrently with the acceptance author under the [assignment rules](acceptance-testing.md#assign-the-author).

Use test-driven development for each behavior change. Write and run the test first, verify that it fails for the expected reason, then implement and rerun it.

1. Give the **test writer** the required behavior, agreed interface and [test design procedure](test-design.md). Collect the test command, failing result, and why the failure demonstrates missing behavior on the selected baseline.
2. Before assigning production work, verify that failure and confirm that the selected cases distinguish the materially different outcomes for the assigned behavior. Return gaps or ambiguous expectations to the responsible test author. An unrun test, an already passing test, and an unrelated setup failure leave production work waiting for verified evidence.
3. Give the **implementer** the verified failure and authorized scope. For a third-party dependency change, follow [Dependency changes](#dependency-changes) first. As implementer, change production code within that scope and return the candidate revision or digest, the test result, and any blocker. As coordinator, verify the candidate identity, command, selected tests, actual test count and result in the receipt. Reuse a qualifying result while source (including local edits), dependencies, toolchain, configuration and relevant environment match. Rerun the affected checks if inputs changed, evidence is insufficient or independent execution is required.
4. When a failure is one instance of a broader defect, such as one unbounded query among several, check the similar paths in scope and correct them together.

   Choose the correction for each blocking review finding, on a design or on code, in this order. A mechanism is a part that holds state, makes a decision or runs by itself, such as a script, hook, role, stored record or check.
   1. Remove the mechanism the finding concerns, if that resolves the finding and still meets the requirements. Trace what depended on it under [Transitive architectural removal](https://github.com/dpmedeiros/agent-design-walkthrough-plugin/blob/7da9ec74cab1ccb08c0ccfbcc5b4299ebbf77b17/skills/architectural-reduction-review/SKILL.md#transitive-architectural-removal).
   2. Otherwise, correct it and leave every mechanism as it is.
   3. Otherwise, add or rework a mechanism. This is a design change to the same work, so the review count carries on. Whoever corrects it writes down which mechanism changes and what depends on it, and it always takes the [second review](review.md#limit-review-rounds).

   Whoever corrects a finding lists what depends on the thing changed before sending the correction on. That list either changes the correction or joins the scope of the second review.

   If a correction exposes another failure in the same operation, or a later check or review finds the same kind of defect again, follow the project's design procedure or [reopen the design](https://github.com/dpmedeiros/agent-design-walkthrough-plugin/blob/7da9ec74cab1ccb08c0ccfbcc5b4299ebbf77b17/skills/architectural-reduction-review/references/reopen-during-implementation.md) before assigning another fix.

   Assign subsequent production corrections to the **fixer**, including corrections arising from failed checks and review findings. Before any behavior-changing correction, verify a test that fails on the candidate for the expected reason. Reuse an existing test that demonstrates the failure. Obtain authorization before expanding scope. Give the fixer the failure evidence, candidate, and governing specification. Rerun affected checks after each correction.

For behavior-preserving changes, skip the verified failure that steps 1 and 2 require. Assign each edit by file under [Keep the coding roles independent](#keep-the-coding-roles-independent): production edits go to the implementer, or to the fixer when a failed check or review finding prompts the correction. Use the project's applicable checks and role requirements, and assign any required characterization coverage to its owning author. Keep each result tied to the revision or worktree state tested.

When you discover a material departure from a reviewed design, apply the [comparison and correction procedure](review.md#compare-the-candidate-with-the-reviewed-design). Complete the comparison before the final implementation review or delivery handoff.

Before the final implementation review or delivery handoff, [verify the protected acceptance suite](acceptance-testing.md#verify-the-candidate) when applicable. Use its demonstrated failures in the existing correction procedure. Recheck affected acceptance evidence after a correction or integration.
