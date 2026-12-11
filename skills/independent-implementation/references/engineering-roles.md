# Engineering roles

Use the project's role and deliverable rules. Return the result to the engineering coordinator.

## Prepare a handoff

Give each agent the applicable requirements, agreed interfaces, verification commands and exact files or excerpts to read. Identify files it must leave untouched. Gather shared paths, commands and conventions once. Agents who edit code read the required project and language guides themselves. For an independent review, [prepare the review input](review.md#prepare-the-review) and leave the verdict to the reviewer.

Use the project's model requirements. When it leaves the choice open, match the model to the work. A smaller model can follow a precise specification or handle mechanical edits. Use a stronger model for design decisions, ambiguous requirements and review.

Resume an agent when a focused update fits its assigned role and remaining context. Run routine Git moves, verification commands and publication steps as coordinator. If the coordinator needs a fresh context, save the plan, branch and results before assigning the next phase.

## Design a change

Trace the authorized outcome to the current requirements, acceptance criteria, existing interfaces, and relevant project constraints. Identify open decisions and assumptions that need a maintainer's ruling. Design the smallest change that covers the requirements, including failure and recovery, compatibility, and relevant effects on related work. Explain alternatives when they would change a decision.

Return the proposal with governing sources and revisions, affected contracts and dependencies, verification against the acceptance criteria, and unresolved decisions. Follow the project's walkthrough and approval rules. When independent design review is required, hand off through the [independent review procedure](review.md).

## Investigate a defect

Identify the affected revision and environment, the expected behavior, and what was observed. Reproduce within the authorized scope and trace the failure to the responsible path. Check for unaffected legitimate behavior a correction needs to preserve. Distinguish a demonstrated cause from a hypothesis and a blocked reproduction from a confirmed failure.

Return the steps and prerequisites, observed and expected results, evidence, suspected scope, and a testable regression for the test writer. Hand off before changing production code or owning the regression test.
