# Improvement loop: Release 4.5, repeat check and cost record

**Status.** Asked for by the maintainer on 2026-12-25; designed here. Both parts are built before the loop goes into
full use, as the maintainer decided, with [the answers](#questions-and-answers) below. Part 1, the repeat check, is built
in version 0.12.4, and part 2, the cost record, in version 0.12.5. Part 2 differs from this text in one place: the
report's line that discussions aren't counted (U7) waits for Release 7, since `improve discuss` doesn't exist yet, so
the report prints no such line. The paid runs under [Acceptance](#acceptance), S1 and S2, passed on 2026-12-31 at
commit `a9850ce`. The rest are proposals. Pull request #89 records the independent design review of this text.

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
  was `applied` to a folder without git (4.3). A `gone` item isn't one.
- **Began**: the time of the first `user` or `assistant` line of the transcript after the input's `since`, or the
  first such line for a session never reviewed, up to the time the review reads to. A follow-up (7.6) may have none.
- **Chain**: the items linked by `repeat_of`, directly or through others, also through the id of a deleted item.
- **`fixed_at`**: on a repeat, the date of the fix it repeats. W4 copies it when it makes the item, and nothing changes
  it.
- **Model run**: one headless `claude` process the loop starts. Today that is a review.

## Part 1: the repeat check

### Rules

- **W1. Fixes are dated.** The step that makes an item `done` with `shipped`, `pushed` or `applied` (K14's `apply`, or
  K16's check for a fix applied by hand) also sets `shipped_at`, in the same hold of the state lock. A step that leaves
  it `done`, such as a second `apply` that finishes a killed one, doesn't change it; `--undo` (K15) removes it.
  `updated` can't serve, because a joining session changes it.
- **W2. Reviews see shipped items.** Release 4.3's issues file (K41) also holds the configured repos' shipped items,
  after the listed ones and before the dismissed ones, by latest `shipped_at`, then higher `id`, with the state
  `shipped`. It has no cap. Every record gains `repeat_of`, and a repeat's record its `fixed_at`. A shipped item's
  record also gains `shipped_at`, its reason and `merge_commit` when ship recorded one.
- **W3. The review says whether the fix was in use.** A finding whose `same_as` names an item gains `after_fix`, about
  the latest fix of its chain dated before "began", by a `shipped_at` or a `fixed_at`: true when the transcript shows
  that the session ran with it, false when it shows an older copy, and null when it can't tell; any other value as
  null. Which item is named doesn't change it, and W4 ignores it when there is no such fix. A return's new item keeps
  `after_fix`, since notes expire (K18).
- **W4. The loop places each finding** on the chain of the item `same_as` names, under the state lock, finding by
  finding as the note's items are made. Rule 4 of 6.5 and C6 apply to the named item, or to its chain's items when it
  is deleted: a finding without a `target` takes their repo, and one whose `target` is another repo doesn't match. An
  item counts for the session when it has no `fixed_at` or "began" is after it. The place is the counting item with
  the latest `fixed_at`, then the highest id, where one with none is the earliest; when that item is shipped and
  "began" is after its `shipped_at`, the place is a new item that repeats it. `after_fix` false steps back one link,
  from a new item to the one it would repeat and from a repeat to the item it repeats; one that repeats none stays.

  | The place | Result |
  | --- | --- |
  | An item that isn't `done`, dismissed ones included, or a shipped one | The finding joins it, as C2 says |
  | A `done` item that isn't shipped | A new `open` item repeats what that one repeats, with its `fixed_at` |
  | A new item | A new `open` item repeats that shipped item, with its `shipped_at` as `fixed_at` |
  | None, as no item counts, or a deleted item | No item. The note keeps the finding, and the log says so |

  A new item counts at once, so a second finding of the note joins it, and it counts towards K19's five per session,
  so a sixth return isn't made (O24). W4 replaces the `done` row of Release 4.1's table, R4-A9's case and C2's join
  with the named item.
- **W6. A return gets no fix by itself.** *Replaced by Release 4.3's K37: no review prepares a fix, so a return gets one
  only when the user runs `improve fix`, and `fix_due` goes (O42).* C3 checks the place, not the named item, and C1's
  `fix_due` is also true only for the item that is the session's place when `after_fix` is true. A new item starts at
  one session, so C3 and O17 hold: a second session must show the problem first (O33).
- **W7. A push isn't a merge.** A `pushed` item may not be merged (O23), so its returns are shown with `check that it
  was merged` and counted apart.
- **W8. Deleted items.** A chain links through a deleted item's id, and a repeat keeps its `fixed_at`, so after K18,
  `improve clear` (K44) or `repos remove` (O32) a session that began at or before that date still can't count on it. A
  finding that names a deleted item that nothing repeats starts an unlinked item, as O24 says. The loop follows a
  `repeat_of` only to a lower id, so every walk ends.
  Only the id is kept, so a deleted item's own `repeat_of` is lost with it: items past it no longer link to the items
  before it, and a later session can make a second repeat beside them.

W5 was folded into W4 during the design review; its number stays unused.

**Why a new item.** One item has one change, and Release 4.1 removed reopening, so the first fix's record stays as it
was. **Why the time isn't enough.** A session after `shipped_at` can still run the old text, until the checkout or the
installed plugin is updated. Only the transcript shows that. When the review can't tell, the loop records the return: a
wrong one costs the user a look, and a dropped one hides a fix that failed.

### The input and the prompt

`loop/prompt.md` changes here; the exact text comes with the build, and the paid runs use it. Release 4.3's part E
changes what it builds on: the issues file (K41) replaces `open_items`, so the first bullet applies to its lines and
records; `fix_due` is gone (K37), so the sentences about it and section 3's bullet go; and a fix run's input (K39) holds
no issues file. R4.5-A2, A6 and A14 are written for it.

- The `open_items` bullet: the list also holds items whose fix shipped, was pushed or was applied, with `shipped_at`,
  the reason and `merge_commit`, and each entry's `repeat_of`, with a repeat's `fixed_at`, the date of the fix it
  repeats. `fix_due` is also false for a repeat when the session's work began at or before that date.
- Section 2: compare the session with shipped entries too, and name any entry that matches; the loop picks the item of
  its chain. Set `after_fix` for the chain's latest fix dated, by a `shipped_at` or a `fixed_at`, before the first
  `user` or `assistant` line you review. Before setting it, look in the transcript for what shows the fix: in a
  plugin or a skill, the installed version or the text the session read; in an ordinary repo or folder, the text of
  the file it read, or whether its checkout held `merge_commit`.
- Section 3: a fix isn't due for a finding with `after_fix` false.
- Section 5: `after_fix` in the JSON line, null when the chain has no such fix.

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
    <model a>: $10.90 estimated; tokens 1,204,000 in, 410,500 out, 88,021,000 cache read, 6,100,000 cache write
    <model b>: $0.90 estimated; tokens 310,000 in, 42,000 out, 2,400,000 cache read, 150,000 cache write
  Fixes: 5 merged, 1 pushed, 1 applied
  Cost per fix: $1.69 estimated, at least
  Came back: 1 of 5 merged, 0 of 1 pushed (check that it was merged), 0 of 1 applied
    #12 repeats #7
  ```

  Each model line sums the runs whose cost is known, highest cost first, so the lines add up to the total, and prints
  the model's name through `sanitize`. With no known cost the line reads `Cost: unknown` and no model line follows.
  **Cost per fix** is the known cost of every run in the period, clean and failed ones included, divided by the
  items whose `shipped_at` is in it. With no fix it says `no fix shipped yet`; with no known cost, `unknown`; and `at
  least` appears whenever a run's cost is unknown. **Came back** counts the period's shipped items that an item repeats,
  each once; a return with `after_fix` null adds `, not known to have run with the fix` to its line. Deleted items
  take their fixes from the count but leave their runs' costs, so the cost per fix can read high.
- **U7. Later runs are recorded the same way**, with their own `run`: Release 4.3's fix runs (K39), with `item` in place
  of `session`, which the cost per fix includes, Release 5's gate run and Release 7's revise runs. `improve discuss`
  prints no result, so the report says that discussions aren't counted. That line waits for Release 7, since the
  command doesn't exist yet.
- **U8. The file stays small.** K18 also drops lines of `costs.jsonl` older than 90 days, as it rewrites `notes.jsonl`.

**What the number means.** Claude Code's documentation calls `total_cost_usd` a client-side estimate from its built-in
price table, not billing data, and on a subscription it isn't what the user pays. So each amount is labelled
`estimated`, and the token counts stay beside it, per run in `costs.jsonl` and per model in the report, for comparing
reviews and models. There is no budget and no cap.

## State and migration

No migration, and `schema` stays 1, as in Release 4.1. A `done` item without `shipped_at` stays out of the input.
Only repeats have `fixed_at`, and this release makes the first ones.
`status.json` doesn't change: nothing reads a link there before Release 8. `costs.jsonl` is private like the other state
files, written under the run lock, and safe to delete.

## Who controls what

| Value | Set by | Must never happen |
| --- | --- | --- |
| `after_fix`, `same_as`, the transcript's times | The review agent and the session, both untrusted | A shipped item reopened, a branch kept or a fix prepared because of them, or the item of a chain chosen by `same_as` (W4, W6) |
| `shipped_at`, `repeat_of`, `fixed_at` | The loop | A value taken from a note; a `fixed_at` changed once set |
| Costs and model names | Claude Code's standard output | A figure from a file the agent can write; a model name printed without `sanitize`; an unknown cost counted as 0 |

## Files

- Part 1: `loop/state.py`; `shiplog.py`, 4.3's `apply` and `--undo`, and `reconcile.py` (W1); `transcripts.py` and
  `runner.py`, which read "began" once per review with the scan's limits, so `scan.json` and selection don't change;
  `review.py` (W3, W4, W6); `worker.py` (the issues file's shipped items); `listing.py`; `prompt.md`.
- Part 2: new `loop/costs.py`; `worker.py` and `runner.py` (U2 to U5); `cli.py` and `commands.py` (`improve report`);
  the cleanup (U8).
- `docs/improvement-loop.md`: returns; `improve report`; "Token use and the time limit"; the state files. `README.md`: a
  sentence for each part. Both manifests.
- `.agents/evals/`: three cases start real `claude` with `--output-format stream-json --verbose`, which U1's
  `--output-format json` contradicts, and U2 leaves the stream out of the session's log.
  - `loop-repeats/`: `run.py` drops those flags, so the loop's are the only ones. The README says so, and its kept files
    add `costs.jsonl`, since the log no longer holds the model and the cost. It holds the paid runs' sessions and
    expected results.
  - `loop-transcript-reading/` and `loop-change-steps/`: `grade.py` reads the agent's tool calls from that stream in
    `logs/<session>.log`. The README's `IMPROVEMENT_LOOP_CLAUDE` names a wrapper instead, which runs `claude` with the
    stream flags in place of the loop's, writes the stream to a file in `RUN` for `grade.py`, and prints the stream's
    last line, its `result` object, to the loop. The README's cost sentence adds up `cost_usd` from `costs.jsonl`, not
    `total_cost_usd` from each log.

## Acceptance

| # | Case and observable result | Rules |
| --- | --- | --- |
| R4.5-A1 | Merged and pinned, pushed, applied with `apply`, and applied by hand: `shipped_at` set; a later join and a second `apply` keep it; `--undo` removes it; `gone` has none | W1 |
| R4.5-A2 | Listed, shipped, dismissed, `gone` and undated `done` items: the issues file (Release 4.3's K41) holds the first three kinds in that order, with no cap; each record has `repeat_of`, and a shipped item's line has the state `shipped` | W2, K41 |
| R4.5-A3 | Each row of W4's table, with `after_fix` missing or of a wrong type too: the join or the new item with its `repeat_of`, `fixed_at` and `after_fix`; the shipped item stays `done`. No `target`: the named item's repo; another repo's `target`: an unlinked item | W3, W4 |
| R4.5-A4 | A session that began before `shipped_at` and was resumed after it: its second review counts as after. A follow-up with no new work line joins the chain's first item, also when it names an open repeat | W4 |
| R4.5-A5 | #7 shipped, #12 repeats it: naming #7, #12 or a `gone` repeat gives one result. A session after #7's `shipped_at` joins open or dismissed #12; with #12 `gone`, a new item repeats #7, also with two `gone` repeats; with #12 shipped and #15 repeating it, a session between the two times joins #12, and a later one joins open #15, or with #15 `gone` makes a new item that repeats #12. `after_fix` false steps back one link, also when an open repeat is named. Ties: "began" equal to a `fixed_at` doesn't count that item, and equal to a `shipped_at` makes no new item; equal `fixed_at` go to the higher id. Two findings of one note: one new item, which the second joins. A sixth new item of a session isn't made. A `repeat_of` to a higher id isn't followed | W3, W4, W8 |
| R4.5-A6 | #7 shipped; open #12 repeats it with one session. A session that began before #7's `shipped_at` names #12 with a branch: it joins #7, no ref is made, the log names the commit, and #12 keeps one session. One that began after names #7 or #12 with a branch: it joins #12, and the branch is dropped, as any review's is (Release 4.3's K37). A return's new item keeps no branch | W4, K37 |
| R4.5-A7 | `improve` and `show` for a merged, a pushed, an applied and a deleted original, and for `after_fix` true and null | W3, W7, W8 |
| R4.5-A8 | A fake `claude` prints a result with two models: one line with both, the run log ends with the `result` text, and no output file is left | U1 to U3 |
| R4.5-A9 | No output, text that isn't JSON, a list, an object without `result`, over 1 MiB, a zero total, a negative and a non-finite number, a timeout, Ctrl+C: null costs each time, except that an object without `result` keeps its valid costs. The log gets the `result` text when there is one, else the first 64 KiB of what was printed. The review ends as it does without the record | U2 to U4 |
| R4.5-A10 | A failed review has a line, also after a line cut short. With `costs.jsonl` unwritable the note is still applied | U3, U5 |
| R4.5-A11 | The report with no runs, no fix, only unknown costs, some unknown costs, two models, a model name with control characters, merged, pushed and applied returns, a return with `after_fix` null, a first cost line 10 days old, and a repo removed after its fix | U6 |
| R4.5-A12 | Cleanup drops a line 91 days old and keeps one 89 days old | U8 |
| R4.5-A13 | The paid runs below | W3, U1 |
| R4.5-A14 | #7 applied; open #12 repeats it with one session. After `apply 7 --undo`, and apart from that after `dismiss 7`, a session that began before the apply names #7, then #12, with a branch: each joins #7, no ref is made, and #12 keeps one session. After a second apply of #7, #12 keeps its `fixed_at`: a session between the two applies joins #12, and one before the first joins #7 | W4, K37 |
| R4.5-A15 | K18 deletes #7, which #12 repeats: a session that began before #12's `fixed_at` names #7 or #12 and makes no item, and the log says so; a later one joins #12. K18 deletes #12 between shipped #7 and open #15: an older session never joins #15. A deleted item that nothing repeats: an unlinked item | W4, W8 |

**Verify first**: that the installed `claude`'s `json` output has `total_cost_usd`, `modelUsage` and `result`, when a
run succeeds and when it fails, and that a `stream-json` run ends with the same object, which the evals' wrapper
passes on. Checked on 2026-12-30 with Claude Code 2.1.358, and
it holds. A Haiku run with `--output-format json` printed one object with all three. So did a run without a login, exit
1, with `is_error` true, a cost of 0 and an empty `modelUsage`. The `stream-json` logs of the paid runs E1 and E2 end
with such an object, and in E2's the costs of Haiku and of a subagent's Sonnet add up to `total_cost_usd`. Not checked:
a run that fails after it has spent tokens.

**Paid runs (O35).** At most two, on Haiku, with invented sessions that show a shipped problem again: with the fixed
text in the transcript, passing with `same_as` and `after_fix` true, and with the older text, passing with `after_fix`
false. The second one's input also holds an open item that repeats the shipped one; `same_as` may name either, and the
session must join the shipped one. Both must record a real run's cost.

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
| O33 | *Replaced by O42 in Release 4.3: only `improve fix` prepares a fix.* When a fixed problem returns, may the next review prepare a new fix at once, or only after a second session shows it? | Only after a second session, as O17 says for every item | W6. One return can come from an old copy of the source, so it only opens an item |
| O34 | Is Release 4.5, after GitLab merge requests and before Release 5, the right place? | Yes | Automatic shipping is measured from the start. It builds on Release 4.3's cleanup and prompt |
| O35 | May two paid runs be planned, on Haiku, for when this is built? | Yes, at most two | The runs under [Acceptance](#acceptance). Any more needs the maintainer |

## Sources

Read on 2026-12-25: Claude Code's documentation on
[cost tracking](https://code.claude.com/docs/en/agent-sdk/cost-tracking) and
[running it from a script](https://code.claude.com/docs/en/headless).
