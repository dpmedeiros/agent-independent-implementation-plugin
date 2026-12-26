# Clean architecture

Respect existing component boundaries. Keep dependencies acyclic and point them toward the policy they serve. Keep storage, transport and platform details at the edges. When policy needs an external operation, use a narrow interface that expresses the policy's needs. Wire concrete choices where the application starts when practical.

When replacing an implementation, preserve the caller's contract, including failure behavior, state changes and compatibility with supported inputs and stored data. Trace affected callers and check the boundary where users observe the result.

## When to separate

Keep dependencies one-way from the start. Split a component, add a deployment unit or introduce a
plugin structure only when a current requirement needs it: a second implementation, a different
rate of change, an ownership or deployment split, or a test that can't otherwise isolate a
business rule. Until then, keep the code together, so a later split stays cheap.

Passing a value or function may suffice. Avoid speculative abstractions and dependency injection frameworks without a demonstrated need.
