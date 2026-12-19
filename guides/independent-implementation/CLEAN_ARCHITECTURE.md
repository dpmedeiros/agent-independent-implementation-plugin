# Clean architecture

Apply these rules when designing, writing or reviewing code. They come from Robert C. Martin's
*Clean Architecture*. Where a codebase has an established structure, follow it and apply these
rules to the code you add or change.

## Dependencies

- Point source-code dependencies toward higher-level policy. Business rules depend on nothing in
  the UI, database, framework, transport, OS or hardware code; that code depends on interfaces the
  business rules own.
- Keep the dependency graph between components acyclic.
- Depend on stable abstractions. A component that many others depend on should be abstract enough
  that it rarely changes.
- Don't depend on a module for things you don't use. Split an interface whose clients each need a
  different part of it.

## Responsibilities

- Give each module one actor it answers to. Split code that changes for different actors or at
  different rates.
- Treat frameworks, the database, the web and the OS as details. Keep them at the edge and reach
  them through interfaces, so business rules stay independent of them.
- Pass simple data structures across component boundaries, not framework objects or database rows.
- Wire dependencies and configuration in the entry point, not inside business logic.

## When to separate

Keep dependencies one-way from the start. Split a component, add a deployment unit or introduce a
plugin structure only when a current requirement needs it: a second implementation, a different
rate of change, an ownership or deployment split, or a test that can't otherwise isolate a
business rule. Until then, keep the code together, so a later split stays cheap.

## Substitution and extension

- A subtype honors its base type's contract, so callers work unchanged with any implementation.
- Where the dependency structure allows it, extend behavior by adding code instead of modifying
  stable components.

## Tests

- Test business rules directly. For an observable command or interface contract, also exercise it
  at the entry point where its effects occur.
- Keep hard-to-test code, such as views and I/O adapters, thin. Move its logic into units you can
  test.
