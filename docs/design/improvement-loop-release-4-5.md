# Improvement loop: Release 4.5, repeat check and cost record

**Status.** Asked for by the maintainer on 2026-12-25; designed here, not built. The maintainer decided that both parts
join the loop's plan and are built before the loop goes into full use, and answered [the questions](#questions-and-answers)
the same day. The other details below are proposals: they need an independent design review before the build.

Section numbers without a link mean [the main design](improvement-loop-redesign.md). C and R4-A numbers, and O14 to O29,
are in [the Release 4 design](improvement-loop-release-4.md).

## Why

- **Repeat check.** A shipped fix makes its item `done`, and a `done` item isn't in a review's input. When the problem
  comes back, the review raises a new item with no link to the old one. So the loop can't tell a fix that worked from
  one that didn't, and neither can the user.
- **Cost record.** The loop limits time and never counts tokens. The user can't see what a review costs, or what the
  loop spends for each fix it ships.

**Order.** After Release 4.4 and before Release 5. Release 5 lets the loop ship without the user and adds a second model
run per fix, so both should be measured from their first day. The two parts share no code, so each can be its own pull
request.

**Version.** The next minor version after the newest on the remote default branch, which the build checks first.

## Terms

- **Shipped item**: a `done` item that has `shipped_at`, set when ship records the reason `shipped` or `pushed`. An
  item that is `done` for another reason, such as `gone`, isn't one. If Release 4.3 adds the reason `applied`, for a
  skill folder without git, it counts too, and undoing the fix removes `shipped_at`.
- **Return**: a finding on a shipped item, from work that began after `shipped_at`, that the review doesn't attribute to
  a copy without the fix (W3).
- **Model run**: one headless `claude` process the loop starts. Today that is a review.

## Part 1: the repeat check

### Rules

- **W1. Shipping is dated.** The step that makes an item `done` with `shipped` or `pushed` also sets `shipped_at`, in the
  same hold of the state lock. Nothing changes it later. `updated` can't serve, because a joining session changes it.
- **W2. Reviews see shipped items.** `open_items` also holds the configured repos' shipped items, after the listed ones
  and before the dismissed ones, by latest `shipped_at`, then higher `id`. The cap stays 50, so C1's cut still takes
  dismissed items first. A shipped entry gains `shipped_at`, and `merge_commit` when ship recorded one; its `fix_due`
  is false. `reasons` doesn't change.
- **W3. The review says whether the fix was in use.** A finding gains `after_fix`, for a `same_as` that names a shipped
  entry: true when the transcript shows that the session ran with the fix, false when it shows an older copy, such as an
  earlier version of the plugin, and null when it can't tell. The loop stores any other value as null.
- **W4. The loop decides what a finding on a shipped item means**, under the state lock:

  | The work under review began | `after_fix` | Result |
  | --- | --- | --- |
  | Before `shipped_at`, or the time can't be read | Any | The session joins the shipped item, as C2 says. No new item |
  | After `shipped_at` | false | The same: the session didn't have the fix yet |
  | After `shipped_at` | true or null | A return: a new `open` item with `repeat_of` set to the shipped item's id |

  "Began" is the time of the first line of work this run covers, so a session resumed after the fix counts by its new
  work.
- **W5. One open item per returning problem.** Before W4 makes a new item, the loop follows `repeat_of` from the named
  item to the newest item that repeats it. If that one isn't `done`, the finding joins it by C2, also when it is
  dismissed. If it is a shipped item, W4 applies to it. If it is `done` for another reason, the new item repeats the
  item the finding named. A finding that names a dismissed or listed item works as today. For shipped items, W4 and W5
  replace the `done` row of Release 4.1's table and the shipped case of R4-A9.
- **W6. A return gets no fix by itself.** The new item starts at one session, so C3 and O17 hold: a second session must
  show the problem before a review prepares another fix (O33). W4 never keeps a branch.
- **W7. A push isn't a merge.** For a `pushed` item the loop doesn't know whether the user merged the branch (O23). Its
  returns are recorded in the same way, but always shown with `check that it was merged`, and
  [the report](#part-2-the-cost-record) counts them apart.
- **W8. Deleted items.** Release 4.3's cleanup deletes `done` items 90 days after their last change (O24). A problem that
  returns after that starts an unlinked item, as today. `repeat_of` may then name an item that is gone; readers treat
  that as no link.

**Why a new item and not the old one reopened.** One item has one change, and Release 4.1 removed the code that reopens
items. A new item keeps the first fix's commit, pull request and sessions as they were, and the second fix gets a record
of its own.

**Why the time isn't enough.** A merged fix reaches a session only once the user's checkout has it, or once the installed
plugin is updated. A session after `shipped_at` can still run the old text. Only the transcript can show that, so the
review judges it. When it can't tell, the loop records the return: a wrong return costs the user a look, and a dropped
one hides a fix that failed.

### The input and the prompt

`loop/prompt.md` changes in these places; the exact text comes with the build, and the paid runs use it:

- The `open_items` bullet says that the list also holds items whose fix has shipped, and what `shipped_at` and
  `merge_commit` are.
- Section 2 says to compare the session with shipped entries too, and to look in the transcript for the version or the
  text of the source the session used, before it sets `after_fix`.
- Section 5 adds `after_fix` to the JSON line, null for any finding that doesn't name a shipped entry.

### What the user sees

- `improve` adds `; repeats #7` to the line of an item with `repeat_of`.
- `improve show 12`, for that item: `repeats: #7, shipped 2027-01-14; the session ran with the fix`, or `...; it isn't
  known whether the session ran with the fix`. For a pushed item: `repeats: #7, pushed 2027-01-14; check that it was
  merged`.
- `improve show 7` lists `came back: #12`.
- `status.json` items gain `repeat_of`, a number or null.

## Part 2: the cost record

### Rules

- **U1. Claude Code reports the cost.** The loop starts each model run with `--output-format json` and reads
  `total_cost_usd` and `modelUsage` from the one JSON object on standard output. Both count subagents; the top-level
  `usage` doesn't, so it isn't used. The loop keeps no price table.
- **U2. Standard output is read apart from the log.** Today both streams go to the run log. From this release standard
  output goes to a private file outside the run directory, which the sandboxed agent can't write, and standard error to
  the log. After the run, the loop appends the object's `result` text to the run log, so the log still shows what the
  agent said, and deletes the file.
- **U3. One line per model run** in a new file, `costs.jsonl`, appended when the process ends and before the note is
  applied, so a failed review is counted too:

  ```json
  {"at": "2027-01-14T19:02:00+00:00", "run": "review", "session": "0b6c...", "seconds": 187, "exit": 0,
   "cost_usd": 0.42, "models": {"<model>": {"input": 1200, "output": 5100, "cache_read": 88000, "cache_write": 21000,
   "cost_usd": 0.42}}}
  ```

  `run` is the run's kind, as in a note. `cost_usd` and `models` are null when the output is missing, over 1 MiB, not one
  JSON object, or holds a number that is negative or not finite. A total of 0 is stored as null too, because a crashed
  session can report zeros. An unknown cost is never written as 0.
- **U4. A run that is stopped has no cost.** A run killed at its time limit or by a signal prints no result. Its line has
  null costs and its `seconds`, and the report counts it as unknown.
- **U5. The record never stops a review.** When the line can't be read or written, the loop logs it and applies the note
  as usual.
- **U6. `improve report`** is new, needs no network and spends no tokens. It is allowed in an agent session. It covers
  the last 90 days, or fewer with `--days <n>` (1 to 90):

  ```text
  Last 90 days
  Reviews: 24, 3 h 10 min
  Cost: $11.80 estimated, 2 runs unknown
  Fixes shipped: 5 merged, 1 pushed
  Cost per shipped fix: $1.97 estimated, at least
  Came back: 1 of 5 merged, 0 of 1 pushed (check that it was merged)
    #12 repeats #7
  ```

  **Cost per shipped fix** is the known cost of every run in the period, clean and failed ones included, divided by the
  items whose `shipped_at` is in it. With no shipped fix it says `no fix shipped yet`; with no known cost, `unknown`;
  and `at least` appears whenever a run's cost is unknown. **Came back** counts the shipped items of the period that an
  item repeats, each once.
- **U7. Later runs are recorded the same way.** Release 5's gate run and Release 7's revise runs each append a line with
  their own `run`. `improve discuss` is interactive and prints no result, so the report says that discussions aren't
  counted.
- **U8. The file stays small.** Release 4.3's cleanup also drops lines of `costs.jsonl` older than 90 days, in the way it
  rewrites `notes.jsonl`.

**What the number means.** Claude Code's documentation calls `total_cost_usd` a client-side estimate from a price table
built into the program, not billing data. On a subscription it isn't what the user pays. So every amount is labelled
`estimated`, and the token counts are stored beside it. The number is for comparing reviews and models. This release adds
no budget and no cap.

## State and migration

No migration, and `schema` stays 1, for the reason Release 4.1 gives: nobody uses the loop until all its releases are
complete. `shipped_at` and `repeat_of` are missing from older items; a `done` item without `shipped_at` stays out of the
input. `costs.jsonl` is private like the other state files, written under the run lock, and safe to delete: only the
history is lost.

## Who controls what

| Value | Set by | Must never happen |
| --- | --- | --- |
| `after_fix`, `same_as` | The review agent, from an untrusted transcript | A shipped item reopened, a branch kept, or a fix prepared because of them alone (W4, W6) |
| `shipped_at`, `repeat_of` | The loop | A value taken from a note |
| Costs and model names | Claude Code's standard output | A figure from a file the agent can write; a model name printed without `sanitize`; an unknown cost counted as 0 |

## Files

- Part 1: `loop/state.py` (`shipped_at`, `repeat_of`), `shiplog.py` (W1), `worker.py` (`open_items`), `review.py` (W3 to
  W6), `listing.py`, `prompt.md`.
- Part 2: new `loop/costs.py` (U1, U3, the report's sums), `worker.py` and `runner.py` (U2 to U5), `cli.py` and
  `commands.py` (`improve report`), and the cleanup (U8).
- `docs/improvement-loop.md`: what happens when a fixed problem returns; `improve report`; "Token use and the time
  limit", which says today that the loop doesn't count tokens; the state files. `README.md`: one sentence for each part.
  Both manifests: the version.
- `.agents/evals/loop-repeats/README.md`: the sessions and expected results of the paid runs.

## Acceptance

| # | Case and observable result | Rules |
| --- | --- | --- |
| R4.5-A1 | A fix merged and pinned, and one pushed: `shipped_at` is set and a later join doesn't change it. A `gone` item has none | W1 |
| R4.5-A2 | Listed, shipped, dismissed, `gone` and undated `done` items: the input holds the first three kinds in that order, and past 50 the dismissed ones go first. A shipped entry has `fix_due` false | W2 |
| R4.5-A3 | Every row of W4's table, with `after_fix` missing and of a wrong type too: the join or the new item, its `repeat_of`, and the shipped item still `done` | W3, W4 |
| R4.5-A4 | A session that began before `shipped_at` and was resumed after it: its second review counts as after | W4 |
| R4.5-A5 | #12 repeats #7. A later session names #7: it joins #12, also when #12 is dismissed. Once #12 has shipped, a return makes #15, which repeats #12. When #12 is `gone`, the new item repeats #7 | W5 |
| R4.5-A6 | A return names a branch: no ref is kept and the log names the commit. A second session on #12 has `fix_due` true, and its fix is kept | W6 |
| R4.5-A7 | `improve`, `show` and `status.json` for a merged and a pushed original, and for an original that is gone | W7, W8 |
| R4.5-A8 | A fake `claude` prints a result with two models: one line with both, the run log ends with the `result` text, and the output file is gone | U1 to U3 |
| R4.5-A9 | No output, text that isn't JSON, a list, over 1 MiB, a zero total, a negative and a non-finite number, a timeout, Ctrl+C: null costs each time, and the review ends as it does without the record | U3, U4 |
| R4.5-A10 | A failed review has a line. With `costs.jsonl` unwritable the note is still applied | U3, U5 |
| R4.5-A11 | The report with no runs, no shipped fix, only unknown costs, some unknown costs, a merged and a pushed return, and `--days` 0, 1, 90 and 91 (exit 2 for 0 and 91) | U6 |
| R4.5-A12 | Cleanup drops a line 91 days old and keeps one 89 days old | U8 |
| R4.5-A13 | The paid runs below | W3, U1 |

**Verify first**, before the build: that the `json` output of the installed `claude` has `total_cost_usd`, `modelUsage`
and `result` when a run succeeds and when it ends in an error. On 2026-12-25 this was read in the documentation, not
tested.

**Paid runs (O35).** For when this is built, at most two, on Haiku, with invented sessions. One session shows a shipped problem
again with the fixed text in its transcript, and passes with `same_as` and `after_fix` true. The other shows it with the
older text, and passes with `after_fix` false. Both also show that a real run's cost is recorded.

## Risks

- **The review misses that a problem is the same.** The return then lists as a new, unlinked item, and the report counts
  the fix as holding. "Came back" is therefore a lower bound, and the guide says so.
- **Too few sessions.** A fix can look as if it holds only because nobody met the situation again. The report shows
  counts and claims no success rate.
- **Cost fields change** in a later Claude Code. Costs then read as unknown, and reviews go on.

## Not covered

- Rolling back a fix that didn't work. The user reverts it, or waits for the next fix.
- Budgets, caps, and the cost of the user's own sessions.
- Comparing agents with and without a fix.

## Questions and answers

The maintainer accepted all three recommendations on 2026-12-25:

| # | Question | Answer | Consequence |
| --- | --- | --- | --- |
| O33 | When a fixed problem returns, may the next review prepare a new fix at once, or only after a second session shows it? | Only after a second session, as O17 says for every item | W6. One return can come from an old copy of the source, so it only opens an item |
| O34 | Is Release 4.5, after GitLab merge requests and before Release 5, the right place? | Yes | Automatic shipping is measured from the start. It builds on Release 4.3's cleanup and prompt |
| O35 | May two paid runs be planned, on Haiku, for when this is built? | Yes, at most two | The runs under [Acceptance](#acceptance). Any more needs the maintainer |

## Sources

Read on 2026-12-25: Claude Code's documentation on
[cost tracking](https://code.claude.com/docs/en/agent-sdk/cost-tracking) and [running it from a script](https://code.claude.com/docs/en/headless).
