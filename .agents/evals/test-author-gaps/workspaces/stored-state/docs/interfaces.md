# Engine interfaces

These are the engine calls the settings and automatic compaction may use. `$` is the engine, as a hook or a test receives it.

## Store

`$.store` is the mod's own key-value store. It is a JSON file that all sessions share, and it lasts between sessions. Values are JSON data.

- `$.store.get(key)` resolves to the value, or `undefined` when the key is unset. With `{ isVersioned: true }` it resolves to `{ value, version }`.
- `$.store.set(key, value)` resolves once the value is written. It takes the store's lock, and rejects with nothing written if it can't get the lock in time. With `{ ifVersion }` it writes only while the key is at that version, and resolves to `{ isSet, version }`.
- `$.store.delete(key)` removes the key.
- `$.store.keys()` resolves to every key.

## State

`$.state` holds named values for one session. They last through a hot reload of the mod's code and end with the process.

- `$.state.get(ref)` resolves to `{ value, version }`. A read made while drawing draws the band again after a later write.
- `$.state.set(ref, value)` writes the value and resolves to `{ isSet, version }`.

Module variables start over when the mod's code is reloaded.

## Session and turns

- `$.session.id()` resolves to the current session ID. `/clear` and `/resume` change it without a new `session.start`.
- `$.session.usage()` resolves to `{ context, rateLimits }`. `context.percent` may be absent.
- `$.session.compact()` compacts the conversation. It resolves to `{ skip }` with a reason when skipped, and rejects while a turn is running.
- `session.start` is raised when a session starts and again after a hot reload.
- `turn.start` and `turn.complete` carry a `turnId`, and an `agentId` for a subagent.
- `command.run` carries `command` and `args`. Its hook answers `{ text }`.
- `$.clock.now()` and `$.clock.sleep(ms)` give the time and wait.
- `$.ui.toast(text)` shows a toast.
- The option `autoCompactPercent` reaches the mod when it loads.

## Tests

`claude plugin test .` runs `*.test.ts` files against the mod. A test receives `$` and `on`. Hooks added with a test's `on` sit beneath the mod and stand in for the engine: `on('store.get', ...)` answers the mod's `$.store.get`, for example. A stand-in answers a call with `{ value }` or refuses it with `{ deny: reason }`, which rejects the mod's call. `mock.clock(on)` supplies a clock the test moves. A test can mount the band and press its buttons.
