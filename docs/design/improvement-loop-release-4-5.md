# Improvement loop: Release 4.5, repeat check and cost record

**Status.** Asked for by the maintainer on 2026-12-25; designed here, not built. Both parts are built before the loop
goes into full use, as the maintainer decided, with [the answers](#questions-and-answers) below. The rest are proposals.
Pull request #89 records the independent design review of this text.

Section numbers without a link mean [the main design](improvement-loop-redesign.md). C, K and R4-A numbers, and O14 to
O32, are in [the Release 4 design](improvement-loop-release-4.md).

## Why

- **Repeat check.** A shipped fix makes its item `done`, which a review's input leaves out, so a problem that comes back
  gets a new item with no link to the fix. Nobody can tell a fix that worked from one that didn't.
- **Cost record.** The loop limits time and never counts tokens, so the user can't see what a review, or a fix, costs.

**Order.** After Release 4.4 and before Release 5 (O34), so Release 5's automatic shipping and its second model run are
measured from their first day. Part 1 comes first, because part 2's report reads its `shipped_at` and `repeat_of`. Each
part is its own pull request.

**Version.** A loop release stays on the `improvement-loop` branch, and `main` has its own versions, so the build asks the
maintainer which version this release takes (step 2 of "Before any build" in [the roadmap](improvement-loop-roadmap.md)).

## Terms

- **Shipped item**: a `done` item with `shipped_at` (W1): ship recorded its merge (`shipped`) or push (`pushed`), or it
  was `applied` to a skill folder (4.3). A `gone` item isn't one.
- **Began**: the time of the first `user` or `assistant` line of the transcript after the input's `since`, or the
  first such line for a session never reviewed, up to the time the review reads to. A follow-up (7.6) may have none.
- **Model run**: one headless `claude` process the loop starts. Today that is a review.

## Part 1: the repeat check

### Rules

- **W1. Fixes are dated.** The step that makes an item `done` with `shipped`, `pushed` or `applied` (K14's `apply`, or
  K16's check for a fix applied by hand) also sets `shipped_at`, in the same hold of the state lock. A step that leaves
  it `done`, such as a second `apply` that finishes a killed one, doesn't change it; `--undo` (K15) removes it.
  `updated` can't serve, because a joining session changes it.
- **W2. Reviews see shipped items.** `open_items` also holds the configured repos' shipped items, after the listed ones
  and before the dismissed ones, by latest `shipped_at`, then higher `id`. The cap stays 50, so C1's cut still takes
  dismissed items first. Every entry gains `repeat_of`. A shipped entry also gains `shipped_at`, its reason and
  `merge_commit` when ship recorded one; its `fix_due` is false.
- **W3. The review says whether the fix was in use.** A finding whose `same_as` names a shipped entry gains `after_fix`:
  true when the transcript shows that the session ran with the fix, false when it shows an older copy, and null when it
  can't tell; any other value as null. A return's new item keeps it in `after_fix`, or null when W5 links it to another
  item than the one named, since notes expire (K18).
- **W4. The loop decides what a finding on a shipped item means**, under the state lock, finding by finding as the
  note's items are made. Rule 4 of 6.5 and C6 apply to it as to a listed item: a finding without a `target` takes its
  repo, and one whose `target` is another repo doesn't match it.

  | The session | `after_fix` | Result |
  | --- | --- | --- |
  | Began before `shipped_at`, or has no line that sets "began" | Any | It joins the shipped item, as C2 says. No new item |
  | Began after `shipped_at` | false | The same: the session didn't have the fix yet |
  | Began after `shipped_at` | true or null | A return, placed by W5 |

- **W5. One item per returning problem.** From the named item, the loop moves to the item that repeats it, the one with
  the highest id above it, for as long as there is one; items the same note made earlier count. Where it stops:
  - At an item that isn't `done`, dismissed ones included, the finding joins it (C2).
  - At a `done` item, the finding concerns the last shipped item on the way. If that is the named one, a new `open` item
    repeats it. Otherwise W4's table applies to that item with `after_fix` null: a session that began before its
    `shipped_at` joins it, and a later one makes a new item that repeats it.

  A new item counts towards K19's five per session, so a sixth return isn't made (O24). W4 and W5 replace, for shipped
  items, the `done` row of Release 4.1's table and R4-A9's case.
- **W6. A return gets no fix by itself.** A finding that names a shipped item keeps no branch, wherever W4 and W5 lead.
  The new item starts at one session, so C3 and O17 hold: a second session must show the problem first (O33).
- **W7. A push isn't a merge.** A `pushed` item may not be merged (O23), so its returns are shown with `check that it
  was merged` and counted apart.
- **W8. Deleted items.** After K18 or `repos remove` (O32) deletes the shipped item, a return starts an unlinked item,
  as today, and a `repeat_of` that names a missing item counts as no link.

**Why a new item.** One item has one change, and Release 4.1 removed reopening, so the first fix's record stays as it
was. **Why the time isn't enough.** A session after `shipped_at` can still run the old text, until the checkout or the
installed plugin is updated. Only the transcript shows that. When the review can't tell, the loop records the return: a
wrong one costs the user a look, and a dropped one hides a fix that failed.

### The input and the prompt

`loop/prompt.md` changes here; the exact text comes with the build, and the paid runs use it:

- The `open_items` bullet: the list also holds items whose fix shipped, was pushed or was applied, with `shipped_at`,
  the reason and `merge_commit`, and each entry's `repeat_of`.
- Section 2: compare the session with shipped entries too. When a shipped entry and an entry that repeats it both match,
  name the newest of that chain, unless the session ran without a fix the chain shipped; then name that shipped entry,
  with `after_fix` false. Before setting `after_fix`, look in the transcript for what shows the fix: in a plugin or a
  skill, the installed version or the text the session read; in an ordinary repo or a folder, the text of the file it
  read, or whether its checkout held `merge_commit`.
- Section 5: `after_fix` in the JSON line, null for a finding that names no shipped entry.

### What the user sees

- `improve` adds `; repeats #7` to the line of an item with `repeat_of`.
- `improve show 12`: `repeats: #7, shipped 2027-01-14; the session ran with the fix`, or `...; it isn't known whether
  the session ran with the fix` when `after_fix` is null. `pushed` and `applied` take the place of `shipped`, and a
  pushed one adds `check that it was merged`. When #7 is gone: `repeats: #7, no longer kept`.
- `improve show 7` lists `came back: #12`.

## Part 2: the cost record

### Rules

- **U1. Claude Code reports the cost.** Each model run starts with `--output-format json`, and the loop reads
  `total_cost_usd` and `modelUsage` from the one JSON object on standard output. Both count subagents; the top-level
  `usage` doesn't. The loop keeps no price table.
- **U2. Standard output is read apart from the log.** It goes to a private temporary file that is unlinked once open,
  so no path names it; standard error goes to the run log. After the run the loop reads at most 1 MiB from the file's
  descriptor and appends the object's `result` text to the log. When the output isn't one JSON object with a `result`
  text, the log gets its first 64 KiB instead.
- **U3. One line per model run** in a new file, `costs.jsonl`, appended in one write that starts with a newline, as
  `starts.jsonl` is (R3-7), when the process ends and before the note is applied, so a failed review is counted too:

  ```json
  {"at": "2027-01-14T19:02:00+00:00", "run": "review", "session": "0b6c...", "seconds": 187, "exit": 0,
   "cost_usd": 0.42, "models": {"<model>": {"input": 1200, "output": 5100, "cache_read": 88000, "cache_write": 21000,
   "cost_usd": 0.42}}}
  ```

  `run` is the run's kind, as in a note. `cost_usd` and `models` are null when the output is missing, over 1 MiB, not
  one JSON object, or holds a number that is negative or not finite. A total of 0 is stored as null too, because a
  crashed session can report zeros. An unknown cost is never written as 0.
- **U4. However a run ends, its output is read.** A run killed at its time limit or by a signal usually printed
  nothing, so its line has null costs and its `seconds`, and the report counts it as unknown.
- **U5. The record never stops a review.** A line that can't be read or written is logged, and the note is applied.
- **U6. `improve report`** is new, needs no network and spends no tokens. It is allowed in an agent session. It covers
  the last 90 days, or from the first line of `costs.jsonl` when that is later, and then says `Since <date>`:

  ```text
  Last 90 days
  Reviews: 24, 3 h 10 min
  Cost: $11.80 estimated, 2 runs unknown
  Fixes: 5 merged, 1 pushed, 1 applied
  Cost per fix: $1.69 estimated, at least
  Came back: 1 of 5 merged, 0 of 1 pushed (check that it was merged), 0 of 1 applied
    #12 repeats #7
  ```

  **Cost per fix** is the known cost of every run in the period, clean and failed ones included, divided by the
  items whose `shipped_at` is in it. With no fix it says `no fix shipped yet`; with no known cost, `unknown`; and `at
  least` appears whenever a run's cost is unknown. **Came back** counts the period's shipped items that an item repeats,
  each once; a return with `after_fix` null adds `, not known to have run with the fix` to its line. Deleted items
  take their fixes from the count but leave their runs' costs, so the cost per fix can read high.
- **U7. Later runs are recorded the same way**, with their own `run`: Release 5's gate run and Release 7's revise runs.
  `improve discuss` prints no result, so the report says that discussions aren't counted.
- **U8. The file stays small.** K18 also drops lines of `costs.jsonl` older than 90 days, as it rewrites `notes.jsonl`.

**What the number means.** Claude Code's documentation calls `total_cost_usd` a client-side estimate from its built-in
price table, not billing data, and on a subscription it isn't what the user pays. So each amount is labelled
`estimated`, with the token counts beside it, for comparing reviews and models. There is no budget and no cap.

## State and migration

No migration, and `schema` stays 1, as in Release 4.1. A `done` item without `shipped_at` stays out of the input.
`status.json` doesn't change: nothing reads a link there before Release 8. `costs.jsonl` is private like the other state
files, written under the run lock, and safe to delete.

## Who controls what

| Value | Set by | Must never happen |
| --- | --- | --- |
| `after_fix`, `same_as`, the transcript's times | The review agent and the session, both untrusted | A shipped item reopened, a branch kept, or a fix prepared because of them (W4 to W6) |
| `shipped_at`, `repeat_of` | The loop | A value taken from a note |
| Costs and model names | Claude Code's standard output | A figure from a file the agent can write; a model name printed without `sanitize`; an unknown cost counted as 0 |

## Files

- Part 1: `loop/state.py`; `shiplog.py`, 4.3's `apply` and `--undo`, and `reconcile.py` (W1); `transcripts.py` and
  `runner.py`, which read "began" once per review with the scan's limits, so `scan.json` and selection don't change;
  `review.py` (W3 to W6); `worker.py` (`open_items`); `listing.py`; `prompt.md`.
- Part 2: new `loop/costs.py`; `worker.py` and `runner.py` (U2 to U5); `cli.py` and `commands.py` (`improve report`);
  the cleanup (U8).
- `docs/improvement-loop.md`: returns; `improve report`; "Token use and the time limit"; the state files. `README.md`: a
  sentence for each part. Both manifests.
- `.agents/evals/loop-repeats/`: `run.py` starts real `claude` without `--output-format stream-json --verbose`, so the
  loop's `--output-format json` is the only one; the README holds the paid runs' sessions and expected results.

## Acceptance

| # | Case and observable result | Rules |
| --- | --- | --- |
| R4.5-A1 | Merged and pinned, pushed, applied with `apply`, and applied by hand: `shipped_at` set; a later join and a second `apply` keep it; `--undo` removes it; `gone` has none | W1 |
| R4.5-A2 | Listed, shipped, dismissed, `gone` and undated `done` items: the input holds the first three kinds in that order, and past 50 the dismissed go first; each entry has `repeat_of`, a shipped one `fix_due` false | W2 |
| R4.5-A3 | Each row of W4's table, with `after_fix` missing or of a wrong type too: the join or the new item with its `repeat_of` and `after_fix`; the shipped item stays `done`. No `target`: the shipped item's repo; another repo's `target`: an unlinked item | W3, W4 |
| R4.5-A4 | A session that began before `shipped_at` and was resumed after it: its second review counts as after. A follow-up with no new work line joins | W4 |
| R4.5-A5 | Naming shipped #7: joins open or dismissed #12 that repeats it; joins open #15 when #12 shipped and #15 repeats it; with #12 `gone`, a new item repeats #7; with #12 shipped and #15 `gone`, a new item repeats #12 with `after_fix` null, or the session joins #12 if it began before #12's `shipped_at`. Two findings of one note: one new item, which the second joins. A sixth new item of a session, a return, isn't made | W5 |
| R4.5-A6 | A return names a branch: no ref, and the log names the commit. A second session on #12 has `fix_due` true, and its fix is kept | W6 |
| R4.5-A7 | `improve` and `show` for a merged, a pushed, an applied and a deleted original, and for `after_fix` true and null | W3, W7, W8 |
| R4.5-A8 | A fake `claude` prints a result with two models: one line with both, the run log ends with the `result` text, and no output file is left | U1 to U3 |
| R4.5-A9 | No output, text that isn't JSON, a list, an object without `result`, over 1 MiB, a zero total, a negative and a non-finite number, a timeout, Ctrl+C: null costs each time, except that an object without `result` keeps its valid costs. The log gets the `result` text when there is one, else the first 64 KiB of what was printed. The review ends as it does without the record | U2 to U4 |
| R4.5-A10 | A failed review has a line, also after a line cut short. With `costs.jsonl` unwritable the note is still applied | U3, U5 |
| R4.5-A11 | The report with no runs, no fix, only unknown costs, some unknown costs, merged, pushed and applied returns, a return with `after_fix` null, a first cost line 10 days old, and a repo removed after its fix | U6 |
| R4.5-A12 | Cleanup drops a line 91 days old and keeps one 89 days old | U8 |
| R4.5-A13 | The paid runs below | W3, U1 |

**Verify first**: that the installed `claude`'s `json` output has `total_cost_usd`, `modelUsage` and `result`, when a
run succeeds and when it fails. So far this was read in the documentation, not tested.

**Paid runs (O35).** At most two, on Haiku, with invented sessions that show a shipped problem again: with the fixed
text in the transcript, passing with `same_as` and `after_fix` true, and with the older text, passing with `after_fix`
false. The second one's input also holds an open item that repeats the shipped one, and `same_as` must name the shipped
one. Both must record a real run's cost.

## Risks

- **"Came back" is a lower bound**, and the guide says so: a review can miss that a problem is the same, which makes an
  unlinked item, and K19 makes no sixth new item for a session.
- **Too few sessions.** A fix can seem to hold because nobody met the case again; the report claims no success rate.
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
[cost tracking](https://code.claude.com/docs/en/agent-sdk/cost-tracking) and
[running it from a script](https://code.claude.com/docs/en/headless).
