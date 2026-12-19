# Testing

## Behavior-driven tests

Follow the project’s explicit test naming convention. Otherwise, name the scenario and its observable outcome. Make the starting condition, action and expected result clear through the test name and framework-native assertions. Add Given/When/Then sections when they clarify a longer test or the project requires them.

Cover one behavior per scenario. A table can exercise several inputs for the same behavior. Derive expected results from the requirement. In test-first work, the independent test writer records the expected failure against the starting candidate before the implementer changes production code.

## Unit tests for new scripts

Every new script gets unit tests in the same change, whatever the language: Python, shell, JS, hook
scripts, one-off tooling. Put them wherever the repo keeps its tests, in the repo's test framework.
Cover the decision logic with real inputs, including the cases that must not trigger. Keep the
script's logic in importable functions so tests can call them without running the whole script.
When a script can't be tested as written, restructure it until it can.
