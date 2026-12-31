# Improvement loop: Release 8, the mod

**Status.** Proposed on 2026-12-31 from the [roadmap](improvement-loop-roadmap.md)'s Release 8 row, the
[main design's Release 8](improvement-loop-redesign.md#release-8-the-mod) and its 5.5, 6.3, 7.8, 10, 12, 15 and 16.2
(O2, O4, O5), the [Release 4 design](improvement-loop-release-4.md) (O30, O42, O46), the drafts of Releases
[5](improvement-loop-release-5.md), [6](improvement-loop-release-6.md) and [7](improvement-loop-release-7.md), the loop
at `02a248a`, and the prototype gate's run of 2026-12-31 on the Linux terminal with Claude Code 2.1.358. It replaces
the main design's Release 8 section, and section 10 where they differ. Not reviewed, not built. Before the build: an
independent design review, answers to [Q8-1 to Q8-4](#questions), a version per part (minor per release, as the
maintainer decided), and [V1 and V2](#verify-first). R8, R8-A, H, V and Q8 numbers are this file's.

## Why

**Requirements still standing.** D3: say when a review runs, and that this session's results are ready by its next
turn, with no desktop notification. D5: the mod works in the terminal and the desktop app, every row has Pause, and a
pause is computer-wide. D14: everything stays possible from a terminal. P6: rows show counts, ids, codes and fixed
text, never text a review, a transcript or GitHub wrote. P12: [View changes] [Merge] [Later]; an OK covers the exact
commit seen; several fixes share one row; an answer anywhere clears it everywhere. P13: the upgrade row. O2: a
protected fix merges from the pane after its diff, never in one click from the row, and this plugin's own loop files
merge only on GitHub. O4 and P14: Discuss continues in the current session, and the pane also offers `improve discuss`.
O5: the mod ships inside this plugin, inert until the loop is installed.

**What changed since section 10 was written.** O42 and O46: no fix exists until the user runs `improve fix`, which asks
in a terminal, so findings need the user too. 4.3 added folders, whose fixes `improve apply` writes after asking in a
terminal, and suggestions, which `improve show` already prints. Release 5's draft (Q5-3) cuts `change.shown`, `ship <id>
--commit` and `--detach`, which only this release's buttons need, and leaves them here. Release 6's draft (Q6.1) gives
loop questions no choices: their text names the commands to run. Release 7's draft builds 7.8's Discuss-turn exclusion
(`transcripts.DISCUSSION_START`) and refuses `improve answer` in agent sessions until Discuss exists (R7-Q2).

## Parts

Each part is its own pull request with its own version, in this order.

| Part | Adds | Rests on |
| --- | --- | --- |
| A | `change.shown`, `improve ship <id> --commit <sha> [--detach]`, `question` in `status.json`, `hooks/mod/` as a loop file | G3's observed detach; Python only |
| B | The mod: row, pane, buttons, polling | G1 to G4, G6 and G11 on the Linux terminal; V1, V2; every untested surface fails safe ([below](#untested-surfaces)) |
| C | Discuss in the current session | G10, not run, and Q8-2. Until then the pane copies `improve discuss <id>` |

## Gate results

The build records this table in [10.6](improvement-loop-redesign.md#106-prototype-gate), replacing "Results so far"
for these rows. Observed on 2026-12-31 on Linux, in a terminal under tmux, logged out, Claude Code 2.1.358.

| # | Result | Applied here |
| --- | --- | --- |
| G1 | Pass. One `hooks/hooks.json` with command hooks and `modules` validates and loads; a module inside `hooks/` or outside it works; a second `modules` entry, or a path leaving the plugin, is refused. Desktop and macOS not run | The mod ships in this plugin (O5), under `hooks/mod/`, the place G6 also loaded from a cached marketplace install |
| G2 | Pass in the terminal: the row draws, and a Button presses by mouse click and by ctrl+x Tab then its hotkey. Desktop not run | Desktop fails safe |
| G3 | Pass. The child saw `CLAUDECODE` empty (not unset) though the host had it set; a child in a new session with stdio on `/dev/null` let the call return in 58 ms and outlived `/exit` by 30 s; a child holding stdout held the call 8 s | R8-3 closes all three streams |
| G4 | Pass. `$.clock.every(30000)` fired while idle; `$.fs.stat` and `$.fs.read` read `status.json` under `~/.local/state` with no prompt; the row changed 30 s after the file. `$.fs.stat` gives `mtimeMs` and `size`, no `version`. Not run: idle after a model turn, idle for hours, desktop, macOS | R8-6 compares `mtimeMs`, `size`, then `generation`; it also polls at `turn.start` |
| G5 | Not needed: G2 and G4 passed. The types name the event `turn.start` | No `system` notice |
| G6 | Pass from a git marketplace install: after `plugin update`, `/reload-plugins` loaded the new mod, `$.state` kept its values and `session.start` ran again. Skills and command hooks not tested | P13's "Restart this session" stays, as Release 6's N13 does |
| G7 | Not run (desktop sessions' transcripts); not this release's | — |
| G8, G9, G12 | Other releases'; G12's Linux half passed on 2026-12-24 | — |
| G10 | Not run: it needs a logged-in turn. The types: `$.prompt.submit({text, consent, asUser})`; without `asUser` the model reads it framed as the plugin's message, so 7.8's marker may not match | Part C waits for it |
| G11 | Pass on Linux: without `config.toml`, no row, no timer, and only one DEBUG line (`$.fs.stat ... ENOENT`). Native Windows not run | R8-5 also stops on `platform` `windows` before any file call |

## What is cut, and why

- **The turn-start `system` notice (G5) and the `improve --json` poll (G4's fallback):** G2 and G4 passed. Where they
  fail, the mod shows nothing and the `SessionStart` message and `improve` remain, which costs no process.
- **The `/bin/sh` call at every session start:** `$.env.get("HOME")` and `$.env.get("XDG_STATE_HOME")` give the same
  without a process, so users without the loop start none (O5's cost). The `/bin/sh` call is V1's fallback.
- **A second plugin directory (G1's fallback), and `claude/mod/`:** G1 passed; `hooks/mod/` is where G6 saw a cached
  install load a module.
- **Choice buttons for loop questions:** Release 6 gives them no choices (Q6.1).
- **Opening the pull request's URL from `show --json`:** the pane says `pull request #41 is open: merge it on GitHub`
  from `status.json`, and `improve show` prints the URL. No untrusted URL becomes a link.
- **A `UserPromptSubmit` "results are ready" line (G2's fallback):** the `SessionStart` message already says it.
- **Stored approvals and the `approved` state:** cut in Release 5 (Q5-3). A press's OK is acted on by the detached
  ship at once.
- **A Fix button that starts the model run:** `improve fix` shows its consent text and asks in a terminal; the pane
  copies the command (Q8-3).
- **`running.repo`:** it stays null, so the row names no repo for a run.

## Rules

### Part A: the loop

- **R8-1. `improve show <id>` records the view.** Outside an agent session (`CLAUDECODE` empty or unset), when it
  prints a git fix's whole diff, it sets `change.shown` to the head it printed, in one hold of the state lock taken
  after printing, for at most 2 s. `--json`, `--patch`, a diff that prints `the change can't be read`, a lock it
  can't take, and an agent session record nothing. Its output doesn't change.
- **R8-2. `improve ship <id> --commit <sha>`** needs no terminal and is refused in an agent session, as every ship
  is. `<sha>` must be the fix's whole current head (40 or 64 hex). It refuses with Release 5's N4 texts except the
  terminal one, all exit 2, and also with `#<id> changed since it was shown; run improve show <id>` when `<sha>` isn't
  the head, and `#<id> needs its diff shown first; run improve show <id>` when the fix's check isn't `ready` (missing,
  erroring, or a manual-merge reason) and `change.shown` isn't `<sha>`. Otherwise it ships as N4's `y` does, with
  `<sha>` as `approved` (N5), so a `github_only` fix stops once its pull request is open. Exit codes are `improve
  ship`'s.
- **R8-3. `--detach`**, only with `--commit`, runs R8-2's checks, exits 3 when the run lock is held, then starts
  `improve ship <id> --commit <sha>` with `start_new_session`, standard input, output and error on `/dev/null`, prints
  `#<id> ships in the background; improve show <id> says how it went` and exits 0. The child's outcome is on the item,
  as every ship's is, and it logs `detached ship of #<id> ended: exit <n>` to `logs/worker.log`. A child that finds
  the lock taken in between logs that and changes nothing (R8-10 then shows the failure).
- **R8-4. `status.json`.** Each item gains `question`: `loop` or `review`, its unanswered question's `origin`, else
  null. `privacy.LOOP_DIRECTORIES` gains `hooks/mod/`, so a fix touching the mod is `github_only` (O2).

### Part B: the mod

- **R8-5. Loading, and staying inert.** `hooks/hooks.json` gains `"modules": ["./mod/register.tsx"]` beside its
  hooks. At `session.start`, after `next(e)`, the mod stops, with no timer, no row and no further call, when
  `$.session.info()` gives `platform` `windows` or `unknown`, `isHosted` or `isWorkspaceRemote`; when `HOME` isn't an
  absolute path; or when `<base>/improvement-loop/config.toml` doesn't stat as a file, `<base>` being
  `XDG_STATE_HOME` when it is set, else `<home>/.local/state`, as `hook_start.state_directory` reads it, except
  that a relative `XDG_STATE_HOME` stops the mod. Every hook catches its own errors and continues with `next(e)`,
  logging at debug level at most.
- **R8-6. Polling.** Every 30 s (`$.clock.every`) and at each `turn.start`, `$.fs.stat` on `status.json`; when its
  `mtimeMs` or `size` changed and it is at most 1 MiB, `$.fs.read` and parse it; the row changes only when
  `generation` did. A missing, oversized or unusable file shows no row. Drawing reads only `$.state`.
- **R8-7. What the row may hold.** A document counts only with `schema` 1 and an integer `generation`. An item counts
  only when every field it uses passes: `id` an integer from 1 to 10^12, `label` one of the four, `reason` a code of
  the mod's table or null, `repo` `^[A-Za-z0-9._-]{1,100}$` or null, `head` `^[0-9a-f]{40}([0-9a-f]{24})?$` or null,
  the flags boolean or null, `pr` null or an integer `number`, `question` per R8-4. An upgrade counts only with
  `plugin` `<name>` or `<name>@<marketplace>`, each `^[a-z0-9][a-z0-9._-]{0,63}$`, `version` `^\d+(\.\d+){0,3}$`, an
  integer `improvements`, `at` a time and `items` ids. Counts are integers from 0 to 9999, and `started_at` gives its
  `HH:MM` only through `^\d{4}-\d{2}-\d{2}T(\d{2}:\d{2})`. Anything else is dropped. Row and pane headers are built
  only from these values and fixed texts in `hooks/mod/texts.ts`, whose reason texts equal `loop/state.py`'s
  `ALL_REASON_TEXTS`.
- **R8-8. One row** in `AbovePrompt`, from [the table](#rows), yielding to the engine's own content there
  (`hasSurvey`). Buttons have hotkeys: `v` View changes, `m` Merge, `s` Show, `w` What changed, `c` a copy, `l`
  Later, `p` Pause or Resume.
- **R8-9. Presses run `improve`** as `$.process.run([<home>/.local/bin/improve, ...], {env: {CLAUDECODE: ""}, cwd:
  <home>, timeoutMs: 60000})`, from an `onPress` only (5.5), never by name from `PATH`. Arguments are fixed words, a
  validated id and a whole validated head; nothing from `improve`'s output. Pause runs `improve pause`, Resume `improve
  resume`. Exit 0 shows at the next poll; any other exit, or a run that can't start or times out, gives row 1.
- **R8-10. Merge.** In the row with one fix, and in the pane, Merge runs `improve ship <id> --commit <head> --detach`
  (R8-3) with the head the row or the pane showed; Open pull request runs the same for a `github_only` fix. With
  several fixes, Merge opens the pane (P12). After exit 0 the press is pending (row 2) until the item leaves
  `waiting` or its head or reason changes; until a poll at least 60 s after the press finds no `running` with the
  item unchanged, which gives `#7 didn't ship: run improve show 7`; or until 60 minutes pass, which gives the same.
- **R8-11. The pane** (`$.ui.open({id: "improvement-loop", title: "Improvement loop"})`) has a section for each item
  of the press, at most ten, then `and <n> more: run improve`. Each runs `improve show <id>` as R8-9 does, which
  records the view (R8-1), and keeps for this session its output, cut to 200 KB, and the head it was shown at. Its
  header is `#7 · api · 3f2a91c · <reason text>` from `status.json`; its body is that output with R8-14's
  characters removed, drawn as `Text` lines, never as Markdown or a link. When the output was cut, or `improve show`
  failed (`improve show 7 failed (exit 2): run it in a terminal`), the section offers no Merge. When `status.json`'s
  head differs from the shown one, it says `#7 changed since this view` and offers [View again] in place of Merge.
  Buttons, by the item's status:

  | Item | Buttons |
  | --- | --- |
  | Approval, a git fix, `github_only` false (any `protected`) | [Merge] [Discuss in a terminal] |
  | Approval, `github_only` true | [Open pull request] with `pr` null; else the text `pull request #41 is open: merge it on GitHub` |
  | Approval with `ready-to-apply` | [Copy improve apply 7] |
  | Finding in state `open` | [Copy improve fix 4] [Discuss in a terminal] |
  | Question with `question` `review` | [Copy improve answer 9] (`improve answer 9 "<your answer>"`) [Discuss in a terminal] |
  | Any other item, and a loop question, whose text names its commands | None |

  Copies use `$.ui.copy({text, surface: press.surface})`, and the section then reads `copied; run it in a terminal`.
  Discuss in a terminal copies `improve discuss <id>`. [Close] has `role="dismiss"`.
- **R8-12. Later** stores, in `$.state` for this session only, the row's number and the sorted `id:head` pairs it
  showed; that row stays hidden while they are the same. On row 1 it clears the failure.
- **R8-13. Per-session rows.** Row 3 shows only in the session whose `CLAUDE_CODE_SESSION_ID`, read from
  `$.process.hookEnv()` when `finished` changes, a `finished` entry names. An upgrade shows only in sessions the mod
  started in before its `at`.
- **R8-14. Characters.** The pane removes what `loop/state.py`'s `UNSAFE_CHARACTERS` matches before drawing.
- **R8-15. Nothing else.** The mod calls only `$.session.info`, `$.env.get`, `$.fs.stat`, `$.fs.read`, `$.clock.every`,
  `$.clock.now`, `$.process.run`, `$.process.hookEnv`, `$.ui.open`, `$.ui.copy`, `$.ui.resolve` and `$.state`. In
  Parts A and B, no prompt, model, network, transcript row, notification or file write.

### Part C: Discuss in the session (after G10 and Q8-2)

- **R8-16.** The pane's [Discuss] calls `$.prompt.submit({text, consent: "Pressed Discuss for item <id> in the
  improvement loop pane", asUser})` with 10.2's fixed text: `Improvement loop discussion of item 7. Run improve show
  7 and explain it. Don't edit files or ship. When I confirm a change, pass it on with improve answer 7
  "<instruction>".`. `asUser` and `transcripts.read_prompt`'s match follow the transcript shape G10 records, so 7.8's
  exclusion holds.
- **R8-17.** `improve answer <id> <instruction>` runs in an agent session with origin `agent-session`, which lifts
  R7-Q2's refusal for its one user. A choice or a loop question stays refused there, and a revised fix waits for a
  new OK, its row saying `revised at an agent's request`.

## Rows

Every row starts with `Improvement loop · ` and ends with `[Pause]`, or `[Resume]` while `paused` is true; the table
leaves both out. The first case that holds is shown. Rows 3 to 10 list at most five ids, then `+<n>`, and add
` · <n> more` before their buttons when the other cases among 3 to 10 hold n items.

| # | When | Text |
| --- | --- | --- |
| 1 | A press failed (R8-9, R8-10) | `#7 didn't ship (exit 2): run improve show 7 [Later]`; Pause or Resume: `improve pause failed (exit 1): run it in a terminal [Later]`. A run that couldn't start or timed out reads `(improve didn't finish)` in place of `(exit 2)`; a pending press that ended unchanged, `#7 didn't ship: run improve show 7 [Later]` |
| 2 | A press is pending | `merging #7; this row updates when it ends`, or `opening a pull request for #7; ...` |
| 3 | This session's review ended | `the review of this session is ready (#7, #8) [Show] [Later]`, or with no items `the review of this session found nothing [Later]` |
| 4 | One approval: a git fix, `protected` and `github_only` false | `fix #7 (api 3f2a91c) needs your OK [View changes] [Merge] [Later]`. Another reason puts its text in place of `needs your OK`; `revised` with `via_agent`, `revised at an agent's request` |
| 5 | One approval: `protected` true or null, or `github_only` true | `fix #7 (api 3f2a91c) changes a protected path [View changes] [Later]`: the reason's text, or `waits for you` |
| 6 | One approval with `ready-to-apply` | `fix #7 (notes) is ready to apply [View changes] [Copy improve apply 7] [Later]` |
| 7 | Several approvals | `3 fixes need your OK (#3, #5, #7) [View changes] [Merge] [Later]` |
| 8 | Questions | `question #9 waits for you [Show] [Later]`; `2 questions wait for you (#9, #11) [Show] [Later]` |
| 9 | Findings | `finding #4 (api) waits for you [Show] [Later]`; `3 findings wait for you (#4, #6, #10) [Show] [Later]` |
| 10 | An upgrade (R8-13) | `plugin-a 0.4.2 is installed (2 improvements). Restart this session to use it. Repos that pin plugin-a may need a companion PR. [What changed] [Later]` |
| 11 | A run holds the lock | `a review is running (since 13:05)`, or `shipping`, `cleaning up` or `preparing a fix`, each with `(since 13:05)` |
| 12 | A warning | The first of `2 runs failed in the last day`, `can't read every configured repo`, `1 repo was skipped`, `1 session couldn't be read`, `3 sessions wait for a review` (not while paused), then `; run improve` |
| 13 | Otherwise | `nothing needs you`, or `paused` |

A repo that is null drops from the brackets (`fix #7 (3f2a91c)`, `finding #4`); singular and plural follow the count.
Show, View changes and What changed open the pane for that row's items, or an upgrade's `items`.

## Polling and cost

| Situation | Work per session |
| --- | --- |
| Loop not installed | At start: one `$.session.info`, two `$.env.get`, one `$.fs.stat`. Then nothing |
| Installed, idle | One `$.fs.stat` every 30 s and per turn; one read, at most 1 MiB, per change of `status.json`. No process, git, network or tokens |
| A press | One `improve` process; View changes one per item, at most ten; Merge one that returns in under 2 s, plus the same ship `improve ship <id>` does |
| Discuss (Part C) | One turn of the user's own session |

Every session reads the same `status.json`, so a press in one updates the others within 30 s (P12).

## Security

- **Untrusted text** (a review's summary, the diff, paths, GitHub's text, suggestions) reaches only the pane's body,
  through `improve show`, which strips control characters, and R8-14 again. It is drawn as plain text, never becomes
  an argument, a link, a prompt or a copied command, and is held only in this session's `$.state`.
- **Rows** hold only R8-7's validated values and fixed texts (P6). A `status.json` the user's own agent rewrote can
  change which id and head a row offers, never its text's kind. `ship --commit` rechecks the head and computes
  protection itself (R8-2), and reruns every ship check (5.5).
- **Clearing `CLAUDECODE`** happens only in `onPress`. As 5.5 and section 12 accept, the model could run
  `CLAUDECODE= improve show 7` and then `CLAUDECODE= improve ship 7 --commit <sha>` through Bash; the user's permission
  settings decide. R8-1 makes that a pair of commands, as O2 accepted.
- **The mod is a loop file** (R8-4): a fix to it merges only on GitHub. R8-15's allowed calls are checked by a test.
- **Part C** sends fixed text, and the session's agent then reads untrusted item text with the user's permissions;
  "can't edit or merge" holds by instruction only (O4).

## Untested surfaces

| Surface | Untested | If it fails |
| --- | --- | --- |
| Desktop app, Code tab | G2, G4, the pane, presses; the mounted tests draw on `desktop` | No row or dead buttons: the `SessionStart` message and `improve` remain; a failed press shows row 1 or nothing, and changes no state |
| macOS terminal | G1 to G4, V1 | `$.env.get` or `$.fs` failing leaves the mod inert (R8-5). `--detach` is POSIX `setsid`, as on Linux |
| Native Windows | G11 | R8-5 stops on `platform` before any file call; the loop doesn't run there |
| Idle for hours, or after a model turn | G4 | R8-6's `turn.start` poll updates the row by the next turn (D3) |
| Hosted or remote sessions | All | R8-5 stops |
| Discuss in the session | G10 | Part C isn't built; the pane copies `improve discuss <id>` |

## Files and tests

- **Part A.** `loop/cli.py` (parse `--commit` and `--detach`); `loop/improve.py` (R8-2, R8-3); `loop/commands.py` or
  `listing.py`, wherever `show` prints (R8-1); `loop/state.py` (`question`); `loop/privacy.py` (R8-4). Tests: new
  `tests/test_loop_ship_commit_acceptance.py`.
- **Part B.** New `hooks/mod/register.tsx` (the hooks), `status.ts` (parse, validate, choose the row: pure functions),
  `texts.ts`, `state.d.ts` (the `PluginState` contract, without `export {}`), and tests `status.test.ts` and
  `mod.test.tsx`, with fixtures in `fixtures.ts`. `hooks/hooks.json` (`modules`); `.claude-plugin/plugin.json`
  (`"types": "./hooks/mod/state.d.ts"`). New `tests/test_loop_mod.py`: the `modules` entry and the other hooks
  unchanged; `texts.ts`'s reason table equals `ALL_REASON_TEXTS`; R8-15's calls, read from the source; and, when
  `claude` is on `PATH` or `LOOP_REQUIRE_CLAUDE=1` is set, `claude plugin validate .` and `claude plugin test .`, each
  exit 0. Without `claude` it skips.
- **CI.** `.github/workflows/offline.yml` gains a `mod` job on `ubuntu-24.04` and `macos-latest`: checkout and
  `setup-node` pinned by SHA, `npm install --global @anthropic-ai/claude-code@2.1.358`, then
  `python3 -B -m unittest discover -s tests -p test_loop_mod.py -v` with `LOOP_REQUIRE_CLAUDE=1`. No secret, no login:
  `claude plugin test` needed none when run on 2026-12-31. A new Claude Code version is a deliberate bump.
- **Both parts.** `docs/improvement-loop.md` (the row, buttons, Later, Pause, inertness, the `CLAUDECODE` risk, the
  surfaces tested), `docs/hooks.md` (the module), `README.md` (one sentence), both manifests' versions, the roadmap's
  row, and 10.6's results.
- **Part C.** `hooks/mod/register.tsx`, `loop/answer.py` (R8-17), `loop/transcripts.py` if G10's shape needs it. Its
  fixed text reaches the model, so `evals/README.md` names its evals, and paid ones need the maintainer's yes.

## Acceptance

| # | Case and observable result | Rules |
| --- | --- | --- |
| R8-A1 | `ship 7 --commit <head> --detach` without a terminal, on a ready fix with a fake remote: exit 0 in under 2 s while the child still runs; the caller's pipes reach EOF at once; the item ends as `improve ship 7` would; one `detached ship` line | R8-2, R8-3 |
| R8-A2 | Exit 2 with its text: `CLAUDECODE=1`, a short or other sha, `--detach` alone, a folder fix, a dismissed or done item, a protected fix never shown, shown at an older head, or shown only in an agent session. Exit 3 with the lock held. A protected fix shown at its head merges; a `github_only` one stops at its pull request | R8-1, R8-2 |
| R8-A3 | `show 7` records `change.shown` once outside an agent session; not with `--json`, `--patch`, `CLAUDECODE=1`, or a diff that can't be read; its stdout is byte-identical to before | R8-1 |
| R8-A4 | A loop question, a review question and other items give `question` `loop`, `review`, null; a change under `hooks/mod/` is `github_only` | R8-4 |
| R8-A5 | Mounted on `terminal` and `desktop`: each row of [the table](#rows) from a fixture, exactly, with Pause or Resume last; the priority and ` · <n> more` | R8-8, Rows |
| R8-A6 | Pause, Resume, Merge and Open pull request run exactly R8-9's argv, `env`, `cwd` and timeout; exit 2 and a rejection give row 1 with no output text; exit 0 gives row 2 until the item changes, or `#7 didn't ship` once the lock is free a minute after the press with the item unchanged | R8-9, R8-10 |
| R8-A7 | Several fixes: Merge opens the pane. Pane: one `show` per item; Merge with the shown head; a head changed since gives [View again]; cut or failed output gives no Merge; a protected fix has no Merge in the row but has it in the pane; `github_only` gives Open pull request or the open pull request's text | R8-10, R8-11 |
| R8-A8 | Copies: `improve apply 7`, `improve fix 4`, `improve answer 9 "<your answer>"`, `improve discuss 4`, through `$.ui.copy`; no `$.prompt.submit` in Part B | R8-11, R8-15 |
| R8-A9 | Later hides a row in one session until its ids or heads change; a second session still shows it. Row 3 only for the session `finished` names; an upgrade only in a session started before its `at` | R8-12, R8-13 |
| R8-A10 | Hostile `status.json`: a summary, a path, a URL, ESC and bidi characters in each field, wrong types, schema 2, unparseable, over 1 MiB: none of that text in any row; bad items dropped; a bad document, no row. Pane output with ESC, C1 and bidi characters: drawn without them | R8-7, R8-14 |
| R8-A11 | Inert: without `config.toml`, no timer, no process, no row; `windows`, `isHosted` or a relative `HOME`: no file call | R8-5 |
| R8-A12 | Polling: a stat per tick and per `turn.start`; a read only when `mtimeMs` or `size` changed; a redraw only when `generation` did; no process while idle | R8-6 |
| R8-A13 | `test_loop_mod.py` passes, `claude plugin validate .` passes, and CI's `mod` job runs both on Linux and macOS | Files |
| R8-A14 | Part C: G10's recorded shape matches `read_prompt`; Discuss submits R8-16's text with `consent`; `answer 7 "<text>"` with `CLAUDECODE=1` records `agent-session`, and the fix waits as `revised` | R8-16, R8-17 |
| R8-A15 | H1 to H8 on the maintainer's Mac, in the terminal and the desktop app, recorded in 10.6 | All |

## Verify first

- **V1.** Before Part B merges, on the Linux terminal as the gate ran (tmux, logged out, `gstart.sh` and
  `g6setup.sh`): the real mod, loaded with `--plugin-dir` and from a git marketplace install, reads `HOME` through
  `$.env.get`, draws its row, and a Pause press pauses, which `improve` refuses with `CLAUDECODE` set. Fallback: the
  gate's `/bin/sh -c 'printf ...'` call at start.
- **V2.** CI's `mod` job runs `claude plugin test .` on both runners with no login. Fallback: drop the job, let
  `test_loop_mod.py` skip there, and record a local run in each pull request.

## Manual checks

For the maintainer, on the Mac (terminal and desktop app) and on any Linux desktop app, with the loop installed. Record
the OS, the Claude Code version and each result in 10.6.

1. **Set up.** Clone the pull request's branch to `~/src/ii-candidate`. Turn off the installed copy for the test
   (`/plugin`, or `claude plugin disable independent-implementation@<marketplace>`). Terminal: `cd` to any project and
   run `claude --plugin-dir ~/src/ii-candidate --debug-file ~/r8-debug.log`. Desktop: add
   `"env": {"CLAUDE_CODE_PLUGIN_DIRS": "<home>/src/ii-candidate"}` to `~/.claude/settings.json`, restart the app and
   open a local Code session.
2. **H1, it loads** (G1, G11): `grep 'hooks module independent-implementation' ~/r8-debug.log` finds `loaded`, and
   `grep -iE 'error|warn' ~/r8-debug.log | grep -i independent-implementation` finds nothing.
3. **H2, the row** (G2): above the prompt, `Improvement loop · ...` ending in [Pause].
4. **H3, a press** (G3): click [Pause]; within 30 s the row ends in [Resume], and `improve` in a terminal says paused.
   Press [Resume] with ctrl+x Tab, then `p`. Pause succeeding shows `CLAUDECODE` was cleared.
5. **H4, idle** (G4): ask the session anything, wait two minutes, then run `improve pause` in a terminal without
   touching the session: the row changes within 60 s. Run `improve resume`.
6. **H5, two sessions**: open a second session; press [Later] in the first; the second still shows its row.
7. **H6, the pane**: with an item listed, press [Show] or [View changes]: a pane with `improve show`'s text; close it.
8. **H7, a detached merge**, only for a fix you want merged: press [Merge] and type `/exit` within 5 s; later,
   `improve show <id>` says it shipped, or why not.
9. **H8, inert**: `mv ~/.local/state/improvement-loop/config.toml{,.off}`, start a new session: no row, and H1's error
   grep finds nothing. Move it back. Then undo step 1.

A check that fails leaves its surface on [its fallback](#untested-surfaces) and becomes a fix in a later version.

## Depends on Releases 5 to 7

Drafts, not reviewed; a change there changes this design.

- **5:** N4's `ship <id>` with its refusals and N5's `approved` run, `github_only` stopping at the pull request,
  `state.new_change`'s `shown` field, and every ship outcome recorded on its item. No `approved` state (Q5-3).
- **6:** `status.json`'s `upgrades` entries `{"plugin", "version", "improvements", "at", "items"}`; loop questions with
  `question.origin` `loop` and `choices` null, answered by the commands their text names (Q6.1).
- **7:** `improve discuss <id>` and `improve answer <id> "<reply>"` in a terminal; `question.origin` `review`;
  `via_agent` from an `agent-session` reply; 7.8's exclusion in `transcripts.read_prompt`; R7-Q2's refusal.

## Risks

- **One click merges an unprotected fix** whose diff the user hasn't opened, as P12 accepts; protected ones need the
  pane.
- **A long ship shows `merging` for up to an hour**, and a ship that never takes the lock shows `#7 didn't ship` after
  a minute; `improve show` is the record either way.
- **The mod's API is young.** `claude plugin test` in CI catches a changed engine only when the pin moves; H1 to H8
  catch it on the maintainer's version.

## Not covered

Discuss in the session until Part C; Codex; native Windows; a Fix or Apply press that runs without a terminal;
notifications; filtering items by the session's project.

## Questions

| # | Question | Recommendation | Consequence |
| --- | --- | --- | --- |
| Q8-1 | May Part B merge into `improvement-loop` on the Linux evidence, V1 and V2, before H1 to H8 run on the Mac and the desktop app? The roadmap says the gate needs you | Yes: every untested surface fails safe, and nothing there can do more than a Linux press | Until H1 to H8 pass, a Mac or desktop user may see no row or a dead button; a failure becomes a fix version. Otherwise Part B waits for your checks |
| Q8-2 | Part C needs G10: one logged-in turn on Haiku, a few cents. Run it after Part B, then build Part C; or drop Discuss in the session, which changes O4? | Run G10 after Part B merges, then decide | Part C also lets `answer` run in agent sessions (R8-17). Dropping it leaves `improve discuss` only |
| Q8-3 | Should Fix copy `improve fix <id>`, or start the paid fix run on a press? | Copy | A press would need a non-terminal `fix --detach` that skips its consent text and question |
| Q8-4 | May CI install Claude Code 2.1.358 from npm for the `mod` job? | Yes | A download in CI, with no secret. Otherwise the mod's tests run only where `claude` is installed |
