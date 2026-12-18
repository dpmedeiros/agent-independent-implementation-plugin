# Implement and fix code

## Coding standards

Read the project's coding rules and the [code style guide](https://github.com/dpmedeiros/llm-harness-md-files/blob/8ccf4ca70540494c18cd3cb22f84d7f4be7f4651/dpmedeiros-llm-harness/CODE_STYLE.md) before the first edit. Read the applicable language and testing guides as directed there. Follow established project conventions. Preserve ownership, dependency direction, portability and testability.

When changing component responsibilities or interfaces, apply [Clean Architecture](https://github.com/dpmedeiros/llm-harness-md-files/blob/8ccf4ca70540494c18cd3cb22f84d7f4be7f4651/dpmedeiros-llm-harness/CLEAN_ARCHITECTURE.md). Introduce an abstraction only for a real dependency or required variation.

Use the local guides under `dpmedeiros-llm-harness/` in Harness Gate when available. Otherwise use the linked revision. For an offline assignment, give the writer the relevant guides with the handoff.

## Recover from an early edit

If you edited code, tests, scripts, hooks or configuration before loading this skill, stop editing. Save only your own edits aside, as a patch file or a stash of those paths, so other uncommitted work stays in place. Restore those paths to the baseline. Don't give the saved edits to the test writer or implementer as the expected solution, because each role derives its work from the requirements. Report the deviation with the unit's evidence, then follow this procedure from the first step.

## Keep the coding roles independent

Except for the coordinator steps in [Prepare a handoff](engineering-roles.md#prepare-a-handoff), assign the writing of every file covered by [Recover from an early edit](#recover-from-an-early-edit) to a coding role. That includes new scratch probes, experiments and verification harnesses, mechanical and behavior-preserving edits, and merge-conflict resolutions. Give a harness that exercises the behavior to the test writer. Give a probe or experiment containing production code to the implementer or fixer, or to a separate worker that has held and will hold no other role in the unit.

The development test writer owns development tests and expected results throughout the work. The independent acceptance author owns the protected acceptance suite. Send disputed tests or expectations to their respective author with governing specification evidence.

Reuse the assigned test writer, implementer, and fixer for their respective roles across cycles. If replacement is needed, carry its scope and evidence to a fresh agent that has held none of the other roles. If a required agent is unavailable, name the missing role and the blocked step. Continue only work that can meet the applicable role and approval requirements.

## Implement one behavior

Confirm the authorized behavior, target checkout, relevant baseline, and required verification before assigning writers. Sequence edits to the same behavior so the verified evidence still applies when the next agent starts. At the implementation-unit level, assess [independent acceptance coverage](acceptance-testing.md#determine-applicability) and establish any required frozen suite before assigning production changes. The development test writer may work concurrently with the acceptance author under the [assignment rules](acceptance-testing.md#assign-the-author).

Use test-driven development for each behavior change. Write and run the test first, verify that it fails for the expected reason, then implement and rerun it.

1. Give the **test writer** the required behavior, agreed interface and [test design procedure](test-design.md). For a requirement about a user command or its side effects, exercise that command and observe the effect where it occurs. Collect the test command, failing result, and why the failure demonstrates missing behavior on the selected baseline.
2. Before assigning production work, verify that failure and confirm that the selected cases distinguish the materially different outcomes for the assigned behavior. Return gaps or ambiguous expectations to the responsible test author. An unrun test, an already passing test, and an unrelated setup failure leave production work waiting for verified evidence.
3. Give the **implementer** the verified failure and authorized scope. As implementer, change production code within that scope and return the candidate revision or digest, the test result, and any blocker. As coordinator, verify the candidate identity, command, selected tests, actual test count and result in the receipt. Reuse a qualifying result while source (including local edits), dependencies, toolchain, configuration and relevant environment match. Rerun the affected checks if inputs changed, evidence is insufficient or independent execution is required.
4. If a correction exposes another failure in the same operation or adds a layer of validation or recovery, follow the project's design procedure or [reopen the design](https://github.com/dpmedeiros/agent-design-walkthrough-plugin/blob/7da9ec74cab1ccb08c0ccfbcc5b4299ebbf77b17/skills/architectural-reduction-review/references/reopen-during-implementation.md) before assigning another fix. Assign subsequent production corrections to the **fixer**, including corrections arising from failed checks and review findings. Before any behavior-changing correction, verify a test that fails on the candidate for the expected reason. Reuse an existing test that demonstrates the failure. Obtain authorization before expanding scope. Give the fixer the failure evidence, candidate, and governing specification. Rerun affected checks after each correction.

For behavior-preserving changes, skip the verified failure that steps 1 and 2 require. Assign each edit by file under [Keep the coding roles independent](#keep-the-coding-roles-independent): production edits go to the implementer, or to the fixer when a failed check or review finding prompts the correction. Use the project's applicable checks and role requirements, and assign any required characterization coverage to its owning author. Keep each result tied to the revision or worktree state tested.

When you discover a material departure from a reviewed design, apply the [comparison and correction procedure](review.md#compare-the-candidate-with-the-reviewed-design). Complete the comparison before the final implementation review or delivery handoff.

Before the final implementation review or delivery handoff, [verify the protected acceptance suite](acceptance-testing.md#verify-the-candidate) when applicable. Use its demonstrated failures in the existing correction procedure. Recheck affected acceptance evidence after a correction or integration.
