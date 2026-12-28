# Testing

## Behavior-driven tests

Use the project's naming convention or name the scenario and observable outcome. Make the starting state, action and assertions clear. Derive expected results from requirements. Group inputs that exercise the same behavior. Exercise a command's effects through its public entry point when those effects are the contract.

## Script coverage

Cover new maintained scripts, including hooks, in the same change. Exercise meaningful decisions with real inputs, including failures and cases that must leave state unchanged. Use unit, command or integration tests according to what they demonstrate. Reuse adequate coverage and verify it runs. A filename match alone proves nothing about behavior. Disposable probes that will be discarded can skip dedicated tests.
