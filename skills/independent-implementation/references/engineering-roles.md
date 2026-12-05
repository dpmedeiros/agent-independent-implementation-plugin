# Design and defect investigation

Use the project's role and deliverable rules when carrying out either assignment. Return the result to the engineering coordinator.

## Design a change

Trace the authorized outcome to the current requirements, acceptance criteria, existing interfaces, and relevant project constraints. Identify open decisions and assumptions that need a maintainer's ruling. Design the smallest change that covers the requirements, including failure and recovery, compatibility, and relevant effects on related work. Explain alternatives when they would change a decision.

Return the proposal with governing sources and revisions, affected contracts and dependencies, verification against the acceptance criteria, and unresolved decisions. Follow the project's walkthrough and approval rules. When independent design review is required, hand off through the [independent review procedure](review.md).

## Investigate a defect

Identify the affected revision and environment, the expected behavior, and what was observed. Reproduce within the authorized scope and trace the failure to the responsible path. Check for unaffected legitimate behavior a correction needs to preserve. Distinguish a demonstrated cause from a hypothesis and a blocked reproduction from a confirmed failure.

Return the steps and prerequisites, observed and expected results, evidence, suspected scope, and a testable regression for the test writer. Hand off before changing production code or owning the regression test.
