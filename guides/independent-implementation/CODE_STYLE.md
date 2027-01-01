# Code style

Use the project's explicit rules, formatter and established local conventions. The defaults below guide choices the project leaves open. In review, explain the consequence of a departure before asking for a change. Keep unrelated cleanup outside the assignment.

Read the applicable references when writing or reviewing changes.

- For changes to component responsibilities, dependencies or interfaces, read [Clean Architecture](CLEAN_ARCHITECTURE.md).
- For JavaScript or TypeScript, read [JavaScript](code-style/javascript.md).
- For tests or new scripts, including hooks, read [Testing](code-style/testing.md).

## Write less code

Less code is better. Be lazy and find the least code that fully meets the request. Don't write what wasn't asked for, such as extra options, abstractions or code for later. Take the first of these that works:

1. Delete code.
2. Use code already in the repository, the way the surrounding code uses it.
3. Use the standard library, the platform or a dependency the project already has. Don't add a dependency just to write less code.
4. Write the least new code that a reader can follow easily.

Be lazy about the solution, not the work. Update every caller and test the change affects. Keep the validation, error handling, security and accessibility the code needs.

## Make behavior visible

Give each unit a clear purpose. Choose names that tell callers what operation runs and what it returns. Make success, absence and failure consistent across paths. Document surprising preconditions, ordering requirements and side effects. Keep changes to shared state, files and external services easy to locate. Avoid hiding writes inside queries.

Keep the normal path easy to follow. Group related steps, handle invalid input near its cause and separate details when doing so clarifies the flow. Prefer named function declarations for reusable logic. Pass dependencies explicitly when that makes ownership clearer. Short inline callbacks are fine for simple transformations.

## Preserve runtime behavior

Support the project's platforms. Keep platform-specific work behind an appropriate boundary. Wait for readiness through notifications, synchronization primitives or observable state, including in tests. Keep blocking work off async executors. If polling or sleeping is necessary, explain why and specify timeout and cancellation behavior.

Check lint suggestions against real dependencies, shared state and ordering before applying them. Keep dependent operations sequential. When a rule would introduce a defect, use a narrow documented suppression if the project permits it.

## Formatting

Aim for lines within 120 characters. Separate logical groups with a blank line. In brace-delimited languages, brace conditionals and loops even for one statement.
