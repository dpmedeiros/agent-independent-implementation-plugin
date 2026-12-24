# Usage Meter 0.1 requirements

Plugin name: `usage-meter`. Host: Claude Code, on the terminal and desktop surfaces.

## Provenance

This is an independent implementation. Its starting point was the public README and manifest description of the third-party `usage-quota` mod. Nobody working on this repository may read that mod's source, tests or type files, or copy its text or images.

## Constraints

- **C1.** The mod makes no network request, starts no process, reads no files and calls no model. It gets its figures from `$.session.usage()` and `session.measure`, and stores its own data through `$.store` and `$.state`.
- **C2.** The mod never reads the conversation, prompt text or tool input.
- **C3.** A failure in the mod never blocks or changes a prompt, turn or compaction. Every hook passes its event on.

## Limits

The engine reports each limit as `{ kind, percentUsed, resetsAt? }`.

- **L1.** Show these kinds, in this order, when reported: `five_hour` as `5h`, `seven_day` as `Week`, `spend_limit` as `Spend`. Ignore other kinds.
- **L2.** Show the percentage rounded to a whole number, such as `42%`. It may exceed 100. A bar stops at full.
- **L3.** Show the time to reset as `resets in <duration>`. Omit it when there is no `resetsAt`.
- **L4.** A duration is rounded down to minutes and uses its two largest units: `3d 4h`, `2h 10m`, `9m`. Below one minute it is `<1m`. Zero units are kept: `2h 0m`.
- **L5.** Save the latest non-empty reading in `$.store` with the time it was taken. A new session shows the saved reading until the engine reports one, followed by `as of <duration> ago`. A live reading carries no such note.
- **L6.** Drop a limit whose `resetsAt` has passed, whether saved or live.
- **L7.** With no limit to show, show `limits not reported yet`.

## Forecast

Applies to `five_hour` (a 5-hour window) and `seven_day` (a 7-day window) with a `resetsAt`. `spend_limit` has no known window length, so it gets no forecast.

- **F1.** The window started at `resetsAt` minus its length. Elapsed time runs from that start to the time the reading was taken, not to the current time.
- **F2.** Give no forecast until 10% of the window has elapsed. At exactly 10%, give one.
- **F3.** Projected use at reset is `percentUsed / elapsed fraction`. Below 100, show `on pace for <n>%`, rounded down to a whole number.
- **F4.** At 100 or more, the limit runs out before or at the reset. The run-out time is the window start plus `elapsed * 100 / percentUsed`. Show `runs out in <duration>`, measured from the current time.
- **F5.** When `percentUsed` is 100 or more, or the run-out time has passed, show `limit reached` or `may have run out` respectively. `limit reached` wins, and also applies to `spend_limit`.

## Context

- **X1.** Show `Context <n>%` from `context.percent`. When the engine reports no figure, show `Context —`.

## Colours

- **K1.** A limit is in the warning colour from 75% used and the error colour from 90%. A limit forecast to run out (F4, F5) is in the error colour at any percentage.
- **K2.** Context is in the warning colour from 50% and the error colour from 80%.

## Band

- **B1.** Draw in `AbovePrompt`. Pass to `next(e)` while `hasSurvey` is true or the mod is off.
- **B2.** Expanded, each limit has its own row: label, bar, percentage, reset time and forecast. Context has a row with a bar.
- **B3.** Collapsed, everything is on one line: each limit as `<label> <n>% (<time to reset>)`, then context. A limit in the error colour because of its forecast also shows the forecast text.
- **B4.** Both layouts have three buttons. Their keys are `compact`, `auto` and `layout`. Their labels are `Compact`, `Auto <n>%` or `Auto off`, and `Collapse` or `Expand`.
- **B5.** The layout is shared by all sessions and persists. It starts collapsed.
- **B6.** Times on screen are refreshed at least once a minute.

## Compacting

- **P1.** `Compact` calls `$.session.compact()`. The press returns without waiting for the compaction. If a turn is running, toast `Wait for the turn to finish, then press Compact.` If the engine skips it, toast `Compact skipped: <reason>`.
- **P2.** Automatic compaction is off in a new session. The `auto` button turns it on and off. The setting belongs to the session ID and survives a restart and resume.
- **P3.** When on, compact after a main-conversation turn completes with `context.percent` at or above the threshold. A subagent's completion never triggers it. Turning it on never compacts by itself.
- **P4.** The `turn.complete` hook returns without waiting for the compaction. If the engine refuses because the turn is still ending, try again after 1 second, up to 5 attempts in all. Stop trying when a new turn starts or automatic compaction is turned off.
- **P5.** At most one automatic compaction is in progress at a time. If the engine skips one, toast as in P1 and do not try again until the next turn completes.
- **P6.** The threshold defaults to the `autoCompactPercent` option, a number from 15 to 99 with a default of 30. An out-of-range or invalid option gives 30.

## Command

`/usage-meter` takes one request. Each answer is a line of text.

- **M1.** `on` and `off` show and hide the band for all sessions, and persist. Answers: `usage-meter is now on.` and `usage-meter is now off.` Off also stops automatic compaction.
- **M2.** No argument, or `status`: `usage-meter is on. Automatic compaction is off.` or `usage-meter is off. Automatic compaction is on at 30%.`, as applies.
- **M3.** `auto on` and `auto off` set automatic compaction for this session. `auto <n>` turns it on at a whole percentage from 15 to 99, for this session. Answers: `Automatic compaction is on at 45%.` and `Automatic compaction is off.` `auto on` uses the session's last threshold, or the P6 default.
- **M4.** Anything else changes nothing and answers `Usage: /usage-meter [on|off|status|auto on|auto off|auto <15-99>]`.

## Boundary rules

These settle cases the rules above leave open.

- **R1.** A time equal to now has passed. This applies to `resetsAt` (L6) and the run-out time (F5).
- **R2.** `limit reached` applies to every shown limit at 100% or more, including before 10% of the window has elapsed and without a `resetsAt`.
- **R3.** Treat a `resetsAt` that is not a valid time as absent.
- **R4.** Percentages round half up. Compare the unrounded figure with colour thresholds and with 100.
- **R5.** Context text is rounded as in L2. A bar's percentage is the rounded figure, held between 0 and 100. With no context figure the bar is empty and the colour is normal.
- **R6.** An `autoCompactPercent` that is not a whole number is invalid and gives 30.
- **R7.** Commands are lower case. Ignore whitespace around the request and accept any amount between words. `auto <n>` takes exactly two digits, with no sign, leading zero or decimal point.
- **R8.** `/usage-meter off` suspends automatic compaction and keeps each session's setting. `/usage-meter on` resumes it from the next completed turn.
- **R9.** After five refusals, do nothing further, without a toast, until the next turn completes.
- **R10.** Only a main-conversation turn stops the retries in P4. A subagent's turn does not.
- **R11.** Any refusal of a `Compact` press gives the P1 waiting toast, whatever the reason.
- **R12.** The `as of` note (L5) appears in both layouts.
- **R13.** The first automatic attempt is immediate. The threshold check uses `$.session.usage()` at the end of the turn.

## Deferred

- Asking for limits before the first reply. The engine has no figure then, and the endpoint that does is undocumented. L5 covers the gap.
- Learning the user's usual pace for the forecast.
- Splitting context use by category.
