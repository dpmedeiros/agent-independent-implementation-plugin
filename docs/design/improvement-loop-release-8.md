# Improvement loop: Release 8, the mod

**Status.** Proposed on 2026-12-31 and brought up to date on 2027-01-01 from the
[roadmap](improvement-loop-roadmap.md)'s Release 8 row, the [main design's
Release 8](improvement-loop-redesign.md#release-8-the-mod) and its 5.5, 6.3, 7.8, 10, 12, 15 and 16.2 (O2, O4, O5), the
[Release 4 design](improvement-loop-release-4.md) (O30, O42, O46), the designs of Releases
[5](improvement-loop-release-5.md) (passed, at `c90236d`), [6](improvement-loop-release-6.md) (approved by the
maintainer, O102, at `caafebf`) and [7](improvement-loop-release-7.md) (passed, at `c20a946`), `loop/` at `6a57e5d`,
the prototype gate's run of 2026-12-31 on the Linux terminal with Claude Code 2.1.358
([probes](improvement-loop-probes.md)), and the maintainer's [answers and rules](#decisions). It replaces the main
design's Release 8 section, and section 10 where they differ. Not reviewed, not built. Before the build: an independent
design review, a version per part (minor per release), and [V1 and V2](#verify-first). R8, R8-A, H, Q8 and V numbers
are this file's.

## Why

**Requirements still standing.** D3: say when a review runs, and that this session's results are ready by its next
turn, with no desktop notification. D5: the mod works in the terminal and the desktop app, every row has Pause, and a
pause is computer-wide. D14: everything stays possible from a terminal. P6: rows show counts, ids, codes and fixed
text, never text a review, a transcript or GitHub wrote. P12: [View changes] [Merge] [Later]; an OK covers the exact
commit seen; several fixes share one row; an answer anywhere clears it everywhere. P13: the upgrade row. O2: a
protected fix merges from the pane after its diff, never in one click from the row, and this plugin's own loop files
merge only on GitHub. O4 and P14: Discuss continues in the current session, and the pane also offers `improve discuss`.
O5: the mod ships inside this plugin, inert until the loop is installed, at the cost of one `/bin/sh` call per
session. O101: only current Claude Code versions must keep working.

**What changed since section 10 was written.** O42, O46 and O70: no fix exists, and no instruction changes one, until
the user runs `improve fix`, which asks in a terminal, so findings and `revising` fixes need the user too. 4.3 added
folders, whose fixes `improve apply` writes after asking in a terminal, and suggestions, which `improve show` already
prints. Release 5 leaves `change.shown`, `ship <id> --commit` and `--detach` to this release, whose buttons alone need
them, and its ship leaves a pull request open while its checks run (O63), so Merge can end without a merge. Release 6
gives loop questions no choices: their text names the commands to run (O80). 7.8's Discuss-turn exclusion is built
(`transcripts.DISCUSSION_START`), and Release 7 refuses `improve answer` in agent sessions until Discuss exists (O71).

**The maintainer's rules of 2026-12-31** hold for every rule and line here, as in Release 5. Nothing is assumed about
the user's environment: what a rule needs (a program, a login, a scope, a platform, a setting) is checked when it is
needed, the rule says in one line what happens without it, and what works today without it goes on working. Every line
the mod and its documentation show says only what was observed. No rule guards against the user's own git
configuration (Release 5's O68); protection against what an agent's branch or its tests can do stays.

## Parts

Each part is its own pull request with its own version, in this order.

| Part | Adds | Rests on |
| --- | --- | --- |
| A | `change.shown`, `improve ship <id> --commit <sha> [--detach]`, `question` in `status.json`, `hooks/mod/` as a loop file | G3's observed detach; Python only |
| B | The mod: row, pane, buttons, polling | G1 to G4, G6 and G11 on the Linux terminal; V1 and V2; every untested surface fails safe ([below](#untested-surfaces)) |
| C | Discuss in the current session | G10, run after Part B merges (O91). Until then the pane copies `improve discuss <id>` |

## Gate results

The build records this table in [10.6](improvement-loop-redesign.md#106-prototype-gate), replacing "Results so far"
for these rows. Observed on 2026-12-31 on Linux, in a terminal under tmux, logged out, Claude Code 2.1.358.

| # | Result | Applied here |
| --- | --- | --- |
| G1 | Pass. One `hooks/hooks.json` with command hooks and `modules` validates and loads; a module inside `hooks/` or outside it works; a second `modules` entry, or a path leaving the plugin, is refused. Desktop, macOS and other Claude Code versions not run | The mod ships in this plugin (O5), under `hooks/mod/`, the place G6 also loaded from a cached marketplace install. Only current versions must work (O101) |
| G2 | Pass in the terminal: the row draws, and a Button presses by mouse click and by ctrl+x Tab then its hotkey. Desktop not run | Desktop fails safe; R8-8's hotkeys need no mouse |
| G3 | Pass. The child saw `CLAUDECODE` empty (not unset) though the host had it set; a child in a new session with stdio on `/dev/null` let the call return in 58 ms and outlived `/exit` by 30 s; a child holding stdout held the call 8 s | R8-3 gives the child none of the caller's three streams |
| G4 | Pass. `$.clock.every(30000)` fired while idle; `$.fs.stat` and `$.fs.read` read `status.json` under `~/.local/state` with no prompt; the `/bin/sh` call at `session.start` exited 0; the row changed 30 s after the file. `$.fs.stat` gives `mtimeMs` and `size`, no `version`. Not run: idle after a model turn, idle for hours, desktop, macOS | R8-5 keeps the `/bin/sh` call; R8-6 compares `mtimeMs` and `size`, and also polls at `turn.start` |
| G5 | Not needed: G2 and G4 passed. The types name the event `turn.start` | No `system` notice |
| G6 | Pass from a git marketplace install: after `plugin update`, `/reload-plugins` loaded the new mod, `$.state` kept its values and `session.start` ran again. Skills and command hooks not tested | P13's "Restart this session" stays, as Release 6's N13 does |
| G7 | Not run (desktop sessions' transcripts); not this release's | — |
| G8, G9, G12 | Other releases'; G12's Linux half passed on 2026-12-24 | — |
| G10 | Not run: it needs a logged-in turn. The types: `$.prompt.submit({text, consent, asUser})`; without `asUser` the model reads it framed as the plugin's message, so 7.8's marker may not match | Part C waits for it |
| G11 | Pass on Linux: without `config.toml`, no row, no timer, and only one DEBUG line (`$.fs.stat ... ENOENT`). Native Windows not run | `install.py` refuses native Windows, so no `config.toml` exists there (R8-5) |

## What is cut, and why

- **The turn-start `system` notice (G5) and the `improve --json` poll (G4's fallback):** G2 and G4 passed. Where they
  fail, the mod shows nothing and the `SessionStart` message and `improve` remain, which costs no process.
- **`$.env.get` in place of the `/bin/sh` call:** the probe's list of the calls that exist doesn't include it, and no
  run used it. The `/bin/sh` call is what G4 ran and what O5 accepted.
- **V3, Q8-5 and a second plugin directory for older Claude Code versions (G1's fallback), and `claude/mod/`:** O101
  needs only current versions. G1 passed; `hooks/mod/` is where G6 saw a cached install load a module.
- **A second pass over the pane's text for unsafe characters:** `improve show` already removes them, or writes them in a
  visible form in a diff (`state.sanitize`, `state.visible`), from the same pattern, `state.UNSAFE_CHARACTERS`. That is
  the text a terminal gets today.
- **The time in the running row:** `common` writes a lock's `started_at` in local time, and in UTC when
  `set_agent_pid` can't read the holder, so a time cut from the text could be wrong by hours. D3 needs only that a
  review runs.
- **Choice buttons for loop questions:** Release 6 gives them no choices (O80).
- **Opening the pull request's URL from `show --json`:** the pane says `merge pull request #41 on GitHub` from
  `status.json`, and `improve show` prints the URL. No untrusted URL becomes a link.
- **A `UserPromptSubmit` "results are ready" line (G2's fallback):** the `SessionStart` message already says it.
- **Stored approvals and the `approved` state:** cut in Release 5 (O63). A press's OK is acted on by the detached
  ship at once, and is given again once the checks pass.
- **A Fix button that starts the model run:** `improve fix` shows its consent text and asks in a terminal; the pane
  copies the command (O92).
- **`running.repo`:** it stays null, so the row names no repo for a run.
- **Extras removed from earlier drafts**, none traced to a requirement or a probe: the stop on `$.session.info()`'s
  platform and hosted flags (R8-5's checks already cover them), the `generation` comparison (`state.write_status`
  writes only changed content), yielding to `hasSurvey`, `cwd` and `$.clock.now` (not in the probed types),
  `$.ui.resolve` (unused), a Discuss-in-a-terminal exception for pushed fixes (Release 7's L2 refuses with its reason),
  a "copied" text the mod can't observe, and a paid run beyond [those allowed](#files-and-tests).

## Rules

### Part A: the loop

- **R8-1. `improve show <id>` records the view.** Outside an agent session (`CLAUDECODE` empty or unset), when it
  prints a git fix's whole diff, it sets `change.shown` to the head it printed, in one hold of the state lock taken
  after printing, for at most 2 s. `--json`, `--patch`, a diff that prints `the change can't be read` (also when git
  is missing), a lock it can't take, and an agent session record nothing. Its output doesn't change.
- **R8-2. `improve ship <id> --commit <sha>`** needs no terminal and is refused in an agent session, as every ship is.
  `<sha>` must be the fix's whole current head (40 or 64 hex). It refuses, exit 2, with the texts of Release 5's N4 and
  Release 7's L4 except N4's terminal one. Among them is N4's refusal of a change whose diff can't be shown whole
  (`#<id>: ` and the line `listing.diff_of` gives), which holds here too, also for a `ready` fix this rule lets ship
  unseen. It adds `#<id> changed since it was shown; run improve show <id>` when `<sha>` isn't the head, and `#<id>
  needs its diff shown first; run improve show <id>` when the fix's check isn't `ready` (missing, erroring, or a
  manual-merge reason) and `change.shown` isn't `<sha>`. Otherwise it ships as N4's `y` does, with `<sha>` as
  `expected` (N5), so a `github_only` fix stops once its pull request is open, and any other waits open when its checks
  haven't passed (N6). Without `gh` or its login it pushes and opens no pull request, as N6 says. Exit codes are
  `improve ship`'s.
- **R8-3. `--detach`**, only with `--commit`, runs R8-2's checks, exits 3 when the run lock is held, then starts
  `improve ship <id> --commit <sha>` with `start_new_session`, standard input on `/dev/null`, output and error appended
  to `logs/ship-<id>.log` (`common.open_private_append`; cleanup deletes such a log 14 days after its last change, since
  `common.is_own_run_log` takes its name), prints `#<id>'s ship started in the background; its output goes to <log>`
  and exits 0. A log that can't be opened, or a child that can't start, prints `#<id>'s ship didn't start: <error>`,
  exit 1. Detaching is needed because a ship's tests may run for 30 minutes (`improve.TEST_TIMEOUT_SECONDS`) and
  `$.process.run` kills its child after at most ten (5.5). The log is needed because a ship that fails before its pull
  request (a failed test, a refused push, the lock taken in between) says so only in its output and leaves the item as
  it was.
- **R8-4. `status.json`.** Each item gains `question`: `loop` or `review`, its unanswered question's `origin`, else
  null. After any command, `improve.main` calls `commands.rewrite_status` when the file names a `running` holder but the
  run lock is free: a run writes `status.json` at the end of its last state transaction, while it still holds the run
  lock, so `running` stays until some later command, and row 11 and R8-10 would read a run that has ended.
  `privacy.LOOP_DIRECTORIES` gains `hooks/mod/`, so a fix touching the mod is `github_only` (O2).

### Part B: the mod

- **R8-5. Loading, and staying inert.** `hooks/hooks.json` gains `"modules": ["./mod/register.tsx"]` beside its
  hooks; Codex reads `hooks/codex/hooks.json` and doesn't see it. At `session.start`, after `next(e)`, the mod runs
  `$.process.run(["/bin/sh", "-c", 'printf "%s\n%s" "$HOME" "${XDG_STATE_HOME:-$HOME/.local/state}"'], {timeoutMs:
  10000})`, the call G4 ran (10.1, O5), and stops, with no timer, no row and no further call, unless it exits 0 with
  two lines that each start with `/`, and unless `<base>/improvement-loop/config.toml` then stats as a file, `<base>`
  being the second line. That is the directory `hook_start.state_directory` reads, except that a relative
  `XDG_STATE_HOME` stops the mod. Where `/bin/sh` is missing the call fails and the mod stops. Native Windows wasn't
  tried; it has no `config.toml`, since `install.py` refuses that platform. Every hook catches its own
  errors, a call the engine lacks included, and continues with `next(e)`, logging at debug level at most. Where the mod
  stops or never loads (a setting that turns hooks off, a scope that doesn't load the plugin in that project), there
  is no row, and the command hooks and `improve` work as today.
- **R8-6. Polling.** Every 30 s (`$.clock.every`) and at each `turn.start`, `$.fs.stat` on `status.json`; when its
  `mtimeMs` or `size` changed and it is at most 1 MiB, `$.fs.read` and parse it. `state.write_status` writes the file
  only when its content changes. A missing, oversized or unusable file shows no row. Drawing reads only `$.state`. An
  engine without `turn.start` updates the row by the timer alone.
- **R8-7. What the row may hold.** A document counts only with `schema` 1. An item counts only when every field it uses
  passes: `id` an integer from 1 to 10^12, `label` one of the four, `state` one of `state.LISTED_STATES`, `reason` a
  code of the mod's table or null, `repo` `^[A-Za-z0-9._-]{1,100}$` (`state.SAFE_NAME`) or null, `head`
  `^[0-9a-f]{40}([0-9a-f]{24})?$` or null, the flags boolean or null, `pr` null or an integer `number`, `question` per
  R8-4. `running` counts only with `what` one of `common.LOCK_KINDS`, to which Release 7's L2 adds `answer`. A
  `finished` entry counts only with `session` a string and `items` ids. An upgrade counts only with `plugin`
  `<name>@<marketplace>`, each name `^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$` (Release 6's N1), `version`
  `^\d+(\.\d+){0,3}$`, an integer `improvements`, `at` a time `Date.parse` reads, and `items` ids. Counts are integers
  from 0 to 9999, and `warnings.messages` counts only its known code, `repo-unreadable`. Anything else is dropped. Row
  and pane headers are built only from these values and fixed texts in `hooks/mod/texts.ts`, whose reason texts equal
  `loop/state.py`'s `ALL_REASON_TEXTS`, with `{id}` filled in. After Release 5 that table reads `no-tests-ran` as `no
  check passed on GitHub, and ship ran no tests that count for this fix` (its N2); after Release 7, `instructed` as
  `your instruction waits for improve fix {id}` (its L6).
- **R8-8. One row** in `AbovePrompt`, from [the table](#rows). Buttons have hotkeys, so a terminal without mouse input
  can press them (G2: ctrl+x Tab, then the key): `v` View changes, `m` Merge, `s` Show, `w` What changed, `c` a copy,
  `l` Later, `p` Pause or Resume.
- **R8-9. Presses run `improve`** as `$.process.run([<home>/.local/bin/improve, ...], {env: {CLAUDECODE: ""},
  timeoutMs: 60000})`, `<home>` being R8-5's first line, from an `onPress` only (5.5), never by name from `PATH`; that
  is where `install.py` puts the shim (`common.shim_path`). Arguments are fixed words, a validated id and a whole
  validated head; nothing from `improve`'s output. Pause runs `improve pause`, Resume `improve resume`. Exit 0 shows at
  the next poll; any other exit, or a run that gives no exit code (no shim there, a start that fails, the timeout),
  gives row 1.
- **R8-10. Merge.** In the row with one fix, and in the pane, Merge runs `improve ship <id> --commit <head> --detach`
  (R8-3) with the head the row or the pane showed; Open pull request runs the same for a `github_only` fix. With
  several fixes, Merge opens the pane (P12). After exit 0 the press is pending (row 2) until the item leaves `waiting`,
  a poll at least 60 s after the press finds no `running`, or 60 minutes pass. An item that left `waiting` shows what
  its new state gives in [the table](#rows), or nothing once it leaves the list. An item still `waiting` has one of two
  outcomes:
  - **Its pull request waits**: the reason is `waiting-for-checks`, `checks-failed` or `github-blocked`, or, after Open
    pull request, `pull-request-open`, and row 4 or 5 shows its text. `waiting-for-checks` is the usual end of a first
    press in a repo with CI (O63). The loop doesn't watch the checks; a later press ships the same head.
  - **Any other reason**: `#7 still waits after Merge` (row 1). Without `gh` or its login this is where a push with no
    pull request ends; `improve show <id>` and the log say so (N6).
- **R8-11. The pane** (`$.ui.open({id: "improvement-loop", title: "Improvement loop"})`) has a section for each item
  of the press, at most ten, then `and <n> more: run improve`. Each runs `improve show <id>` as R8-9 does, which
  records the view (R8-1), and keeps for this session its output, cut to 200 KB, and the head it was shown at. Its
  header is `#7 · api · 3f2a91c · <reason text>` from `status.json`; its body is that output, drawn as `Text` lines,
  never as Markdown or a link. When the output was cut, or `improve show` gave another exit (`improve show 7 gave exit
  2: run it in a terminal`) or none, the section offers no Merge. When `status.json`'s head differs from the shown
  one, it says `#7 changed since this view` and offers [View again] in place of Merge. Buttons, by the item's status:

  | Item | Buttons |
  | --- | --- |
  | Approval, a git fix, `github_only` false (any `protected`) | [Merge] [Discuss in a terminal] |
  | Approval, `github_only` true | [Open pull request] [Discuss in a terminal]; with `pull-request-open`, the text `merge pull request #41 on GitHub` in place of the button |
  | Approval with `ready-to-apply` | [Copy improve apply 7] [Discuss in a terminal] |
  | Finding in state `open`, or a fix in state `revising` | [Copy improve fix 4] [Discuss in a terminal] |
  | Question with `question` `review` | [Copy improve answer 9] [Discuss in a terminal] |
  | Any other item, and a loop question, whose text names its commands | None |

  Each copy, Discuss in a terminal included, shows its command beside the button (`run in a terminal: improve fix 4`)
  and calls `$.ui.copy({text, surface: press.surface})`; the pane claims no copy, so a terminal without a clipboard
  loses nothing. Discuss in a terminal is `improve discuss <id>`, which refuses, with Release 7's reason, an item L2
  refuses or a computer without `claude` or a working sandbox (L7). `improve answer 9` asks for the reply (L9).
  [Close] has `role="dismiss"`.
- **R8-12. Later** stores, in `$.state` for this session only, the row's number and the sorted `id:head` pairs it
  showed; that row stays hidden while they are the same. On row 1 it clears the failure.
- **R8-13. Per-session rows.** Row 3 shows only in the session whose `CLAUDE_CODE_SESSION_ID`, read from
  `$.process.hookEnv()` when `finished` changes, a `finished` entry names; without that variable no session shows row
  3, and the next session's `SessionStart` message still counts the items. An upgrade shows only in sessions whose
  first `session.start` (`Date.now()`, kept in `$.state` across `/reload-plugins`, G6) came before its `at`.
- **R8-14. Nothing else.** The mod calls only `$.fs.stat`, `$.fs.read`, `$.clock.every`, `$.process.run` (R8-5's
  `/bin/sh` call and R8-9's shim), `$.process.hookEnv`, `$.ui.open`, `$.ui.copy` and `$.state`, and reads the time with
  `Date.now()` and `Date.parse`. Until Part C, no prompt, model, network, transcript row, notification or file write.

### Part C: Discuss in the session (after G10, O91)

- **R8-15.** The pane's [Discuss] calls `$.prompt.submit({text, consent: "Pressed Discuss for item <id> in the
  improvement loop pane", asUser})` with 10.2's fixed text: `Improvement loop discussion of item 7. Run improve show
  7 and explain it. Don't edit files or ship. When I confirm a change, pass it on with improve answer 7
  "<instruction>".`. `asUser` and `transcripts.read_prompt`'s match follow the transcript shape G10 records, so 7.8's
  exclusion holds. When `$.prompt.submit` is missing or rejects, the section copies `improve discuss <id>` as before.
- **R8-16.** `improve answer <id> <instruction>` then runs in an agent session, without a terminal, and saves the reply
  with `via` `agent-session`, as O71 foresaw; the other refusals of Release 7's L2 stay. A fix run and a review read
  such a reply labelled `discussion`: Release 7's prompt follows those as instructions but never takes them for the
  user's own words, so the prompt doesn't change. No fix changes until the user runs `improve fix` (O70), and the
  revised one waits for a new OK, its row saying `revised after a reply from an agent session` (`state.via_agent`,
  built).

## Rows

Every row starts with `Improvement loop · ` and ends with `[Pause]`, or `[Resume]` while `paused` is true; the table
leaves both out. The first case that holds is shown. Rows 3 to 10 list at most five ids, then `+<n>`, and add
` · <n> more` before their buttons when the other cases among 3 to 10 hold n items.

| # | When | Text |
| --- | --- | --- |
| 1 | A press failed (R8-9, R8-10) | `Merge of #7 gave exit 2: run improve ship 7 in a terminal [Later]`; Pause or Resume: `improve pause gave exit 1: run it in a terminal [Later]`. A run with no exit code reads `gave no exit code`; R8-10's case reads `#7 still waits after Merge: run improve ship 7 in a terminal [Later]` |
| 2 | A press is pending | `#7's ship started in the background` |
| 3 | This session's review ended | `the review of this session is ready (#7, #8) [Show] [Later]`, or with no items `the review of this session ended with no items [Later]` |
| 4 | One approval: a git fix, `protected` and `github_only` false | `fix #7 (api 3f2a91c) needs your OK [View changes] [Merge] [Later]`. Another reason reads `fix #7 (api 3f2a91c): <its text>`, such as `waiting for checks`; `revised` with `via_agent`, `revised after a reply from an agent session; needs your OK` |
| 5 | One approval: `protected` true or null, or `github_only` true | `fix #7 (api 3f2a91c): changes a protected path [View changes] [Later]`, with the reason's text, or `fix #7 (api 3f2a91c) waits for you` without one |
| 6 | One approval with `ready-to-apply` | `fix #7 (notes) is ready to apply [View changes] [Copy improve apply 7] [Later]` |
| 7 | Several approvals | `3 fixes need your OK (#3, #5, #7) [View changes] [Merge] [Later]` |
| 8 | Questions | `question #9 waits for you [Show] [Later]`; `2 questions wait for you (#9, #11) [Show] [Later]` |
| 9 | Findings, and fixes in state `revising` | `finding #4 (api) waits for you [Show] [Later]`, or `fix #4 (api) waits for improve fix 4`; `3 findings wait for you (#4, #6, #10) [Show] [Later]`, or `3 items` with a fix among them |
| 10 | An upgrade (R8-13) | `plugin-a 0.4.2 is installed (2 improvements). Restart this session to use it. Repos that pin plugin-a may need a companion PR. [What changed] [Later]`, with the name before `@` (P13) |
| 11 | A run holds the lock | `a review is running`, or `shipping`, `cleaning up`, `preparing a fix` or `saving a reply` |
| 12 | A warning | The first of `2 loop runs failed`, `can't read every configured repo`, `1 repo skipped`, `1 session couldn't be read`, `3 sessions wait for a review` (not while paused), then `; run improve` |
| 13 | Otherwise | `paused` while paused; else `no items`, or, when items that rows 3 to 10 don't show are listed (fixes `shipping` or `merged`; a `blocked` fix is labelled a finding), `2 items; run improve` |

A repo that is null drops from the brackets (`fix #7 (3f2a91c)`, `finding #4`); singular and plural follow the count.
Show, View changes and What changed open the pane for that row's items, or an upgrade's `items`.

## Polling and cost

| Situation | Work per session |
| --- | --- |
| Loop not installed | At start: one `/bin/sh` process (O5's cost), one `$.fs.stat`. Then nothing |
| Installed, idle | One `$.fs.stat` every 30 s and per turn; one read, at most 1 MiB, per change of `status.json`. No process, git, network or tokens |
| A press | One `improve` process; View changes one per item, at most ten; Merge one that returns in under 2 s, plus the same ship `improve ship <id>` does |
| Discuss (Part C) | One turn of the user's own session |

Every session reads the same `status.json`, so a press in one updates the others within 30 s (P12).

## Security

- **Untrusted text** (a review's summary, the diff, paths, GitHub's text, suggestions) reaches only the pane's body,
  through `improve show`, which removes unsafe characters or, in a diff, writes them in a visible form. It is drawn as
  plain text, never becomes an argument, a link, a prompt or a copied command, and is held only in this session's
  `$.state`.
- **Rows** hold only R8-7's validated values and fixed texts (P6). A `status.json` the user's own agent rewrote can
  change which id and head a row offers, never its text's kind. `ship --commit` rechecks the head and computes
  protection itself (R8-2), and reruns every ship check (5.5).
- **Clearing `CLAUDECODE`** happens only in `onPress`. As 5.5 and section 12 accept, the model could run
  `CLAUDECODE= improve show 7` and then `CLAUDECODE= improve ship 7 --commit <sha>` through Bash; the user's permission
  settings decide. R8-1 makes that a pair of commands, as O2 accepted.
- **The mod is a loop file** (R8-4): a fix to it merges only on GitHub. R8-14's allowed calls are checked by a test.
- **Part C** sends fixed text, and the session's agent then reads untrusted item text with the user's permissions;
  "can't edit or merge" holds by instruction only (O4).

## Untested surfaces

| Surface | Untested | If it fails |
| --- | --- | --- |
| Desktop app, Code tab | G2, G4, the pane, presses; the mounted tests draw on `desktop` | No row or dead buttons: the `SessionStart` message and `improve` remain; a failed press shows row 1 or nothing, and changes no state |
| macOS terminal | G1 to G4, V1 | `/bin/sh` or `$.fs` failing leaves the mod inert (R8-5). `--detach` is POSIX `setsid`, as on Linux |
| Claude Code older than 2.1.358 | Everything: not tried, and not required (O101) | Not known. The documentation names 2.1.358 as the version the plugin was tried on and says older ones weren't tried |
| Claude Code newer than 2.1.358 | The mod's API | A call that throws is caught: no row, or row 1 for a press (R8-5, R8-9) |
| Native Windows | G11 | The loop can't be installed there, so R8-5 finds no `config.toml`, whatever the `/bin/sh` call gives |
| Idle for hours, or after a model turn | G4 | R8-6's `turn.start` poll updates the row by the next turn (D3) |
| Hosted or remote sessions | All | No `config.toml` under the home `/bin/sh` reports: no row (R8-5) |
| Discuss in the session | G10 | Part C isn't built; the pane copies `improve discuss <id>` |

## Files and tests

- **Part A.** `loop/cli.py` (parse `--commit` and `--detach`); `loop/improve.py` (R8-2, R8-3, `main`);
  `loop/commands.py` (`show_item`, R8-1); `loop/state.py` (`question`); `loop/privacy.py` (R8-4). Tests: new
  `tests/test_loop_ship_commit_acceptance.py`.
- **Part B.** New `hooks/mod/register.tsx` (the hooks), `status.ts` (parse, validate, choose the row: pure functions),
  `texts.ts`, `state.d.ts` (the `PluginState` contract, without `export {}`), and tests `status.test.ts` and
  `mod.test.tsx`, with fixtures in `fixtures.ts`. `hooks/hooks.json` (`modules`); `.claude-plugin/plugin.json`
  (`"types": "./hooks/mod/state.d.ts"`). New `tests/test_loop_mod.py`: the `modules` entry and the other hooks
  unchanged; `texts.ts`'s reason table equals `ALL_REASON_TEXTS`; R8-14's calls, read from the source; and, with
  `LOOP_REQUIRE_CLAUDE=1`, `claude plugin validate .` and `claude plugin test .`, each exit 0. Without that variable
  those two skip and say how to run them, since a `claude` on `PATH` may be older than `plugin test`.
- **CI.** `.github/workflows/offline.yml` gains a `mod` job on `ubuntu-24.04` and `macos-latest`: checkout and
  `setup-node` pinned by SHA, `npm install --global @anthropic-ai/claude-code@2.1.358` (npm listed that version, for
  Node 18 or later, on 2027-01-01), then `python3 -B -m unittest discover -s tests -p test_loop_mod.py -v` with
  `LOOP_REQUIRE_CLAUDE=1`. No secret, no login: `claude plugin test` needed none when run on 2026-12-31. A new Claude
  Code version is a deliberate bump.
- **The minimum version** (O101). `hooks/hooks.json` serves every user of the plugin, so `README.md`, `docs/hooks.md`
  and `docs/improvement-loop.md` each say, in one line: `Needs Claude Code 2.1.358 or later: this plugin was tried on
  2.1.358, and no older version was tried, so what an older one does with it isn't known.` The line names the version
  V1 ran the real plugin on, if V1 used another.
- **Both parts.** `docs/improvement-loop.md` (the row, buttons, Later, Pause, inertness, `logs/ship-<id>.log`, the
  `CLAUDECODE` risk, the surfaces tested), `docs/hooks.md` (the module), `README.md` (one sentence), `CLAUDE.md`'s
  hooks paragraph, whose "the only other registration in `hooks/hooks.json`" no longer holds (the [authoring
  guide](../../guides/independent-implementation/SKILL_AUTHORING.md) applies), both manifests' versions, the roadmap's
  row, and 10.6's results.
- **Part C.** `hooks/mod/register.tsx`, `loop/answer.py` and `loop/worker.py` (R8-16), `loop/transcripts.py` if G10's
  shape needs it.
- **Paid runs**, on Haiku, once each, stopping at a failure, within the $10 that Releases 5 to 8 share (Release 7's
  O72): G10's one Discuss turn (O91), and one read-only replay of the [next release
  case](../../.agents/evals/loop-next-release/case.yaml) on the roadmap as the last part built leaves it, as
  `evals/README.md` says, with its expected answers updated (O94). Nothing else.

## Acceptance

| # | Case and observable result | Rules |
| --- | --- | --- |
| R8-A1 | `ship 7 --commit <head> --detach` without a terminal, on a ready fix with a fake remote: exit 0 in under 2 s while the child still runs; the caller's pipes reach EOF at once; the item ends as `improve ship 7` would; `logs/ship-7.log`, mode 600, holds ship's line, also `tests failed` for a fix whose tests fail. A log path that can't be opened: exit 1, no child | R8-2, R8-3 |
| R8-A2 | Exit 2 with its text: `CLAUDECODE=1`, a short or other sha, `--detach` alone, a folder fix, a dismissed or done item, a `revising` fix, a protected fix never shown, shown at an older head, or shown only in an agent session; a diff that can't be read, for a protected fix and for a `ready` one never shown, with N4's line. Exit 3 with the lock held. A protected fix shown at its head merges; a `github_only` one stops at its pull request | R8-1, R8-2 |
| R8-A3 | `show 7` records `change.shown` once outside an agent session; not with `--json`, `--patch`, `CLAUDECODE=1`, or a diff that can't be read; its stdout is byte-identical to before | R8-1 |
| R8-A4 | A loop question, a review question and other items give `question` `loop`, `review`, null; a change under `hooks/mod/` is `github_only`. Once `improve ship`, `improve fix` and a timer's review have ended, `status.json`'s `running` is null with no further command, and a holder that still runs stays named | R8-4 |
| R8-A5 | Mounted on `terminal` and `desktop`: each row of [the table](#rows) from a fixture, exactly, with Pause or Resume last; the priority and ` · <n> more`; a `merged` fix alone gives row 13's count, never `no items` | R8-8, Rows |
| R8-A6 | Pause, Resume, Merge and Open pull request run exactly R8-9's argv, `env` and timeout; exit 2, a rejection and a missing shim give row 1 with no output text; exit 0 gives row 2, also while `running` names the ship and the reason has become `pull-request-open` | R8-9, R8-10 |
| R8-A6a | A press that ends with the item `waiting`, no `running` a minute later: `waiting-for-checks`, also when that was the reason before the press: row 4 with `waiting for checks` and [Merge], never row 1, and a second press runs the same argv; `checks-failed`, `github-blocked`: their texts; `ready-to-ship`, or `pull-request-open` after a failed `gh pr merge`: `#7 still waits after Merge`. A protected fix: row 5 with the reason's text. The item leaving the list: no row for it | R8-10, Rows |
| R8-A7 | Several fixes: Merge opens the pane. Pane: one `show` per item; Merge with the shown head; a head changed since gives [View again]; cut output, another exit or none gives no Merge; a protected fix has no Merge in the row but has it in the pane; `github_only` gives Open pull request, also when `pr` is an earlier closed one, or `merge pull request #41 on GitHub` | R8-10, R8-11 |
| R8-A8 | Copies: `improve apply 7`, `improve fix 4` (also for a `revising` fix, which row 9 lists), `improve answer 9`, `improve discuss 4`, each shown beside its button and passed to `$.ui.copy`; a `$.ui.copy` that throws changes nothing shown; no `$.prompt.submit` in Part B | R8-11, R8-14 |
| R8-A9 | Later hides a row in one session until its ids or heads change; a second session still shows it. Row 3 only for the session `finished` names, none without `CLAUDE_CODE_SESSION_ID`; an upgrade only in a session first started before its `at`, also after a reload | R8-12, R8-13 |
| R8-A10 | Hostile `status.json`: a summary, a path, a URL, ESC and bidi characters in each field, wrong types, an unknown `state`, `running.what` or message code, a plugin name with 101 characters, schema 2, unparseable, over 1 MiB: none of that text in any row; bad items dropped; a bad document, no row. A capitalized plugin name of 100 characters counts. Pane output holding a Markdown link: drawn as text, not a link | R8-7, R8-11 |
| R8-A11 | Inert: without `config.toml`, no timer, no further process, no row; a `/bin/sh` call that exits non-zero, gives one line, or a line not starting with `/`: no file call; a `$.process.run` that throws at start: no row and the other hooks' `next(e)` still runs | R8-5 |
| R8-A12 | Polling: a stat per tick and per `turn.start`; a read only when `mtimeMs` or `size` changed; no process while idle | R8-6 |
| R8-A13 | `test_loop_mod.py` passes, skipping the two `claude` checks without `LOOP_REQUIRE_CLAUDE=1`; `claude plugin validate .` passes; CI's `mod` job runs both on Linux and macOS | Files |
| R8-A14 | Part C: G10's recorded shape matches `read_prompt`; Discuss submits R8-15's text with `consent`, and a `$.prompt.submit` that rejects gives the copy; `answer 7 "<text>"` with `CLAUDECODE=1` and no terminal records `agent-session` and leaves the fix `revising`; `fix 7`'s `input.json` labels the reply `discussion`; the new version waits as `revised`, its row saying `revised after a reply from an agent session`; a loop question and a published fix are still refused | R8-15, R8-16 |
| R8-A15 | H1 to H8 on the maintainer's Mac, in the terminal and the desktop app, recorded in 10.6; not needed before the merge (O90) | All |
| R8-A16 | *Paid (O94).* The next release case, replayed once on Haiku on the roadmap as the last part built leaves it, passes with its expected answers updated | Roadmap |

## Verify first

- **V1.** Before Part B merges, on the Linux terminal as the gate ran (tmux, logged out, `gstart.sh` and
  `g6setup.sh`): the real mod and manifest, loaded with `--plugin-dir` and from a git marketplace install, pass
  `claude plugin validate .`; the session's debug log shows the `SessionStart` command hook finishing with status 0 and
  no error line naming the plugin; the mod's `/bin/sh` call gives the home, it draws its row, a Pause press pauses,
  which `improve` refuses with `CLAUDECODE` set, and a Copy press throws nothing. Record the Claude Code version.
- **V2.** CI's `mod` job runs `claude plugin test .` on both runners with no login. Fallback, also while Actions doesn't
  run in this repo (no run since 2026-12-20): a local Linux run of `test_loop_mod.py` with `LOOP_REQUIRE_CLAUDE=1`,
  recorded in each pull request.

## Manual checks

For the maintainer, on the Mac (terminal and desktop app) and on any Linux desktop app, with the loop installed; Part B
merges without waiting for them (O90). Record the OS, the Claude Code version and each result in 10.6. Step 1's
`claude plugin disable` is in 2.1.358's `claude plugin --help` (seen on 2027-01-01) but wasn't run, and
`CLAUDE_CODE_PLUGIN_DIRS` wasn't run; if your Claude Code lacks one, use `/plugin` and record that.

1. **Set up.** Clone the branch `improvement-loop` to `~/src/ii-candidate`. Turn off the installed copy for the test
   (`/plugin`, or `claude plugin disable independent-implementation@<marketplace>`). Terminal: `cd` to any project and
   run `claude --plugin-dir ~/src/ii-candidate --debug-file ~/r8-debug.log`. Desktop: add `"env":
   {"CLAUDE_CODE_PLUGIN_DIRS": "<home>/src/ii-candidate"}` to `~/.claude/settings.json`, restart the app and open a
   local Code session.
2. **H1, it loads** (G1, G11): `grep 'hooks module independent-implementation' ~/r8-debug.log` finds `loaded`, and
   `grep -iE 'error|warn' ~/r8-debug.log | grep -i independent-implementation` finds nothing.
3. **H2, the row** (G2): above the prompt, `Improvement loop · ...` ending in [Pause].
4. **H3, a press** (G3): click [Pause]; within 30 s the row ends in [Resume], and `improve` in a terminal says paused.
   Press [Resume] with ctrl+x Tab, then `p`. Pause succeeding shows `CLAUDECODE` was cleared.
5. **H4, idle** (G4): ask the session anything, wait two minutes, then run `improve pause` in a terminal without
   touching the session: the row changes within 60 s. Run `improve resume`.
6. **H5, two sessions**: open a second session; press [Later] in the first; the second still shows its row.
7. **H6, the pane**: with an item listed, press [Show] or [View changes]: a pane with `improve show`'s text; press a
   Copy button if one shows, and note whether the clipboard got the command; close it.
8. **H7, a detached merge**, only for a fix you want merged: press [Merge] and type `/exit` within 5 s; later,
   the row or `improve show <id>` says it shipped or waits for its checks, else `logs/ship-<id>.log` says why not.
9. **H8, inert**: `mv ~/.local/state/improvement-loop/config.toml{,.off}`, start a new session: no row, and H1's error
   grep finds nothing. Move it back. Then undo step 1.

A check that fails leaves its surface on [its fallback](#untested-surfaces) and becomes a fix in a later version.

## Depends on Releases 5 to 7

Their designs are final (5 and 7 passed, 6 approved, at the commits in [Status](#improvement-loop-release-8-the-mod));
a change in a build changes this design.

- **5:** N4's `ship <id>` with its refusals, the unreadable diff's among them, and its re-read of the item under the run
  lock; N5's `expected`; `github_only` stopping at the pull request; N6's reasons on an item whose pull request stays
  open, with exit 0 (O63), and its push without a pull request when `gh` or its login is missing. No `approved` state.
  N2's text of `no-tests-ran` in `state.REASON_TEXTS`, which R8-7 copies. Built already: `state.new_change`'s `shown`
  field.
- **6:** `status.json`'s `upgrades` entries `{"plugin": "<name>@<marketplace>", "version", "improvements", "at",
  "items"}`, at most 7 days old (N17), names and versions by N1's patterns; loop questions with `question.origin`
  `loop` and no choices, answered by the commands their text names (O80).
- **7:** `improve discuss <id>` (L7) and `improve answer <id>`, with a reply (L2) or without (L9), in a terminal, both
  refused for a pushed fix; `question.origin` `review`; `revising` with `instructed` until `improve fix` (L2, L5, L6);
  L4's refusal; O71's refusal; the run lock's `answer` kind. Built already: `via_agent` from an `agent-session` reply,
  and 7.8's exclusion in `transcripts.read_prompt`.

## Risks

- **One click merges an unprotected fix** whose diff the user hasn't opened, as P12 accepts; protected ones need the
  pane.
- **A long ship shows row 2 for up to an hour**, and one that never takes the lock shows `#7 still waits after Merge`
  after a minute. A run killed outright stays in `running` until the next command.
- **A repo with CI takes two presses per fix**, since the loop doesn't watch checks (O63).
- **The mod's API is young.** `claude plugin test` in CI catches a changed engine only when the pin moves; H1 to H8
  catch it on the maintainer's version. No Claude Code older than 2.1.358 was tried (O101).

## Not covered

Discuss in the session until Part C; Codex; native Windows; Claude Code older than 2.1.358; a Fix or Apply press that
runs without a terminal; notifications; filtering items by the session's project.

## Decisions

The maintainer decided on 2026-12-31 and 2027-01-01, with [the rules above](#why). None is open.

| # | Decision |
| --- | --- |
| O90 | Part B may merge into `improvement-loop` on the Linux evidence, V1 and V2, before H1 to H8 run on the Mac and the desktop app, which are the maintainer's. Until they pass, a user there may see no row or a dead button; a failure becomes a fix version (was Q8-1) |
| O91 | G10, one logged-in Discuss turn on Haiku, runs after Part B merges; then Part C is built. If G10 fails, the pane keeps copying `improve discuss <id>`, 10.6's fallback (was Q8-2). O94 adds the release's one roadmap replay |
| O92 | The Fix button copies `improve fix <id>`; no press starts a paid run (was Q8-3) |
| O93 | CI installs Claude Code 2.1.358 from npm for the `mod` job, with no secret (was Q8-4) |
| O94 | Paid runs on Haiku, no repeats, stopping at a failure, within the $10 of Releases 5 to 8: for this release G10's Discuss turn and one read-only replay of the next release case (2026-12-31) |
| O101 | Only current Claude Code versions must keep working once `hooks.json` holds `modules` and the manifest `types`. No test on an older version; the documentation states the minimum version (was Q8-5, 2027-01-01) |
