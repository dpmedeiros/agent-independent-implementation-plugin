# Engineering handoffs

## Prepare a handoff

Carry the original authorization in the first assignment and subsequent handoffs: scope, allowed actions, evidence types, destination and any expiry. Reuse it for revisions inside those terms. A change of scope, destination, evidence or billing needs fresh authority for the affected action. Honor managed denials and continue other authorized work. Keep implementation, acceptance and publication decisions separate. Name the specific action and the rule or tool requiring approval.

Give each agent the applicable requirements, relevant source material, agreed interfaces, verification commands, permitted edits, and the evidence it needs to return. Specify the files or excerpts to read and which files it must leave untouched. When the change alters an existing interface, such as a function signature, have the development test writer search the whole test suite for its callers and update assigned development tests or report each one. Refer affected protected acceptance tests to their author. Gather shared paths, commands and conventions once. Agents who edit code read the required project and language guides themselves. For an independent review, [prepare the review input](review.md#prepare-the-review) and leave the verdict to the reviewer.

For each development test writer and independent acceptance author, include [test design](#design-effective-tests) and the applicable project testing rules in the assignment. Each author derives cases independently.

Resolve each role procedure from the project’s selected plugin revision, or from the installed release when the project has no pin. Give the worker that revision and the exact reference or excerpt. A missing local copy or stale session catalog does not authorize substituting a different revision.

Record the assigned role, permitted writes and actual context mode. Start the development test writer or investigator with a bounded fresh handoff when inherited solution proposals could bias the result. Use the [acceptance author assignment](acceptance-testing.md#assign-the-author) for independently established acceptance coverage. Include governing requirements, authorizations and any verified failure they need. If a named preset is unavailable, use a separate ordinary worker with the same contract only where project policy permits. Record a runtime-confirmed model and effort when required. An assignment label alone establishes neither settings nor isolation.

Use the project's model requirements. When it leaves the choice open, match the model to the work. A smaller model can follow a precise specification or handle mechanical edits. Use a stronger model for design decisions, ambiguous requirements and review.

Resume an agent when a focused update fits its assigned role and remaining context. Run routine Git moves, verification commands and publication steps as coordinator. If the coordinator needs a fresh context, save the plan, branch and results before assigning the next phase.

## Design effective tests

For each material decision, derive the expected behavior from the governing requirements and agreed interface. Identify a plausible mistake a simpler test would miss. Choose representative cases that distinguish the outcomes. Reuse existing coverage where it does so.

- **Interacting conditions.** Vary the deciding condition while keeping other relevant facts fixed. For per-item decisions, include mixed outcomes in one operation. For example, only one of two histories might satisfy a prerequisite.
- **No observable effect.** Compare otherwise equivalent cases with and without the item or event. Check all effects the contract says must remain unchanged.
- **Limits.** Exercise the actual limit and the first case beyond it. Check what must remain available after reaching the limit.
- **Transitions.** Start from the relevant prior state. Exercise the transition or retry and check the resulting state. Include a subsequent operation when it can reveal a missed effect.
- **Bounded work.** Vary the input that could increase work while holding the expected result fixed. Measure the resource the requirement limits.

Apply only the cases relevant to the contract. Check the required result and prohibited side effects. In the existing handoff, identify the assertion that detects each material mistake and the case that confirms valid behavior. Report any distinction the tests cannot establish. Exhaustive combinations are needed only when the contract requires them.
