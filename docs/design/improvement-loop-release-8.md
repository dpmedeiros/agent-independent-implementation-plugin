# Improvement loop: Release 8, the mod

**Status.** Proposed on 2026-12-31 and brought up to date on 2027-01-01 from the
[roadmap](improvement-loop-roadmap.md)'s Release 8 row, the [main design's
Release 8](improvement-loop-redesign.md#release-8-the-mod) and its 5.5, 6.3, 7.8, 10, 12, 15 and 16.2 (O2, O4, O5), the
[Release 4 design](improvement-loop-release-4.md) (O30, O42, O46), the designs of Releases
[5](improvement-loop-release-5.md) (passed, at `c90236d`), [6](improvement-loop-release-6.md) (approved by the
maintainer, O102, at `caafebf`) and [7](improvement-loop-release-7.md) (passed, at `c20a946`), `loop/` at `6a57e5d`,
the prototype gate's run of 2026-12-31 on the Linux terminal with Claude Code 2.1.358
([probes](improvement-loop-probes.md)), and the maintainer's [answers and rules](#decisions). It replaces the main
design's Release 8 section, and its 5.2, 8.7 and 10 where they differ. Its first independent review, of `6e89a73` on
2027-01-01, asked for changes: one click could merge a protected change nobody had seen (R8-2), the mod guessed how its
ship ended (R8-3a, R8-10), and the pane could pass the engine's limits (R8-11). Its second, of `88920e8` on the same
day, closed those three and found a fourth: one click could still merge, unseen, a pull request the loop had opened
alone (R8-2, R8-10). Its third, of `0c2281b` on the same day, closed that and found a fifth: once a fix's ref had moved,
Merge in the pane could merge the earlier version, which the loop had already pushed (R8-2). Its fourth, of `8fb1675` on
the same day, closed that and found a sixth: the line that refuses such a ship led the user to close the earlier pull
request, after which `improve ship` deletes the later version (R8-2, Risks). That is corrected here and not reviewed
yet. Not built. Before the build: a review of that correction, a version per part (minor per release), and [V1 and
V2](#verify-first). R8, R8-A, H, Q8 and V numbers are this file's.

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
| A | `change.shown`, `improve ship <id> --commit <sha> [--seen] [--detach]`, the record of how such a ship ended, `question` and `ships` in `status.json`, `hooks/mod/` as a loop file | G3's observed detach; Python only |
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
- **Guessing how a ship ended** from the item's reason, from `running` or from a minute without one: each hid or misread
  a normal ending. The ship records it (R8-3a).
- **Refusing a protected fix before the ship starts**, by its stored check: that check can be out of date, and R8-2's
  stop on the commit being shipped covers what it covered.
- **Several items in one pane, ten at most, and a cut at 200 KB:** one item at a time needs neither (R8-11).
- **A time limit on saving the view:** `improve show` already waits for the state lock when it loads the items (R8-1).
- **Extras removed from earlier drafts**, none traced to a requirement or a probe: the stop on `$.session.info()`'s
  platform and hosted flags (R8-5's checks already cover them), the `generation` comparison (`state.write_status`
  writes only changed content), yielding to `hasSurvey`, `cwd` and `$.clock.now` (not in the probed types),
  `$.ui.resolve` (unused), a Discuss-in-a-terminal exception for pushed fixes (Release 7's L2 refuses with its reason),
  a "copied" text the mod can't observe, and a paid run beyond [those allowed](#files-and-tests).

## Rules

### Part A: the loop

- **R8-1. `improve show <id>` records the view.** Outside an agent session (`CLAUDECODE` empty or unset), once it has
  printed a git fix's whole diff, it sets `change.shown` to the head it printed, in one `state.transaction`, which waits
  for the state lock as `show`'s own load does. `--json`, `--patch`, a diff that prints `the change can't be read` (also
  when git is missing) and an agent session record nothing. An error that stops the recording is said on stderr.
  Standard output and the exit code don't change.
- **R8-2. `improve ship <id> --commit <sha> [--seen]`** needs no terminal and is refused in an agent session, as every
  ship is. It refuses, exit 2, with the texts of Release 5's N4 and Release 7's L4 except N4's terminal one. Among them
  is N4's refusal of a change whose diff can't be shown whole (`#<id>: ` and the line `listing.diff_of` gives). It adds
  `#<id> changed since it was shown; run improve show <id>` when `<sha>` isn't the fix's whole current head (40 or 64
  hex). Otherwise it ships as N4's `y` does, with `<sha>` as `expected` (N5), so a `github_only` fix stops once its pull
  request is open, and any other waits open when its checks haven't passed (N6). Without `gh` or its login it pushes and
  opens no pull request, as N6 says. Exit codes are `improve ship`'s.

  **Only the shown commit.** `ship <id>`, with `--commit` or after N4's `y`, settles or ships the commit that was shown
  and no other. `improve.ship_item` checks this in one place: under the run lock, after it reads the item again and
  before it calls `ship_published` or `ship_ready`. A `published.json` entry of the fix's branch, of either path,
  pending or not, with a pull request or without, needs `<sha>` as its `imported_sha`, whether the view counts or not.
  Otherwise, also when the entry has no `imported_sha`, ship prints the two lines below and ends with exit 1, `failed`.
  Nothing is opened, pushed, merged, pinned or deleted, the entry and the ref stay, and Release 6's delivery step (its
  N5) doesn't run; after a ship that passes, that step also pins the repo's other fixes that are already merged, as
  Release 6 says. A `published.json` that doesn't parse ends ship too, with today's `cannot ship:` line, exit 1. What
  was checked stays true, since only a holder of the run lock writes an entry. A fix without an entry ships its
  quarantine tip, which `prepare_commit` refuses unless it is `<sha>` (N5's `expected`).

  A pending entry whose push never reached origin gets the same check, because ship hasn't asked origin yet. When it is
  of `<sha>`, ship goes on as today: on the GitHub path it drops the entry and ships the fix as ready, with `<sha>`
  still as `expected`; on the push path it pushes the recorded commit again. When it is of another commit, ship refuses,
  and plain `improve ship` drops the entry and ships the ref's tip by its own rules.

  Release 5's Part B builds the check for `ship <id>`. In its N5 this text replaces the sentence that begins `An open
  pull request's entry needs the shown sha`, whose line names a pull request that may not exist:

  > `ship <id>` settles or ships only the shown commit: under the run lock, after it reads the item again and before
  > `ship_published` or `ship_ready` runs, a `published.json` entry of the fix's branch, of either path, pending or not,
  > with a pull request or without, needs the shown sha as its `imported_sha`; else, also when it has none, ship prints
  > these two lines and ends with exit 1, and nothing is opened, pushed, merged, pinned or deleted:
  >
  > `#<id>: nothing was shipped: an earlier ship may have pushed another version of this fix. Save this one first: git
  > -C <checkout> branch fix-<id>-<sha12> <quarantine ref>`
  >
  > `Then merge or close the earlier one's pull request on GitHub, if there is one, and run improve ship. It won't ship
  > this version unless the earlier push failed or was cut off, and if you closed the pull request, it deletes the
  > loop's copy of this version.`

  The command is the guide's, filled in so that it can be pasted: the checkout's path, quoted for a shell when it needs
  it (`shlex.quote`), a branch name from the shown commit's first 12 characters, and the whole ref
  (`common.quarantine_ref`). Ship never moves or deletes a branch of the user's. The save comes first because `improve
  ship` deletes the ref after a closed pull request, whatever its tip (`closed_outcome`). The pull request comes before
  `improve ship` because that can merge the earlier version by N7 while its pull request is open. [Risks](#risks) has
  each ending.

  **`--seen`** says that the user had that commit's whole diff drawn above the button. Only the pane's Merge passes it
  (R8-11), and it counts only when `change.shown`, read with the item under the run lock, is `<sha>`. Without it, N5's
  OK isn't given: ship stops wherever plain `improve ship` would stop on this fix, whatever the stored check says. A
  view lifts three of those stops, all N7's, each with plain ship's line and exit 0:
  - **A manual-merge reason** on the commit being shipped, the prepared one or the entry's `pushed_sha`, worked out as
    N5 does. Ship opens the pull request, or finds it open, and leaves it unmerged (`awaiting manual merge: <url>;
    reason: <reason>`).
  - **An `unattended` entry**, which the loop pushed alone (O74). The pull request stays open, and ship first opens it
    when a crash left the entry without one (`pull request open: <url>; read it, then merge it there or run improve ship
    <id>`).
  - **A ready fix whose `change.gate` asked for changes** at its head: no push and no merge (N7's `skipped:` line).

  Every other stop of plain ship holds with a view too: N6's verdicts, a pushed commit that can't be read (N5 takes it
  for `github_only`), a dismissal, and the holds of Release 5's N9 and Release 6's N11.

  So when the default branch gains a manifest that makes the fix's file a protected one before ship pushes it, a press
  from the row stops where plain ship does, though the stored check, which no move of the base makes due
  (`state.check_is_due`), still says `ready`.
- **R8-3. `--detach`**, only with `--commit`, makes R8-2's refusals of exit 2, exits 3 when the run lock is held, then
  starts the same command, which makes every check itself, without `--detach`, with `start_new_session`, standard input
  on `/dev/null`, output and error appended to `logs/ship-<id>.log` (`common.open_private_append`; cleanup deletes such
  a log 14 days after its last change, since `common.is_own_run_log` takes its name), prints `#<id>'s ship started in
  the background; its output goes to <log>` and exits 0. A log that can't be opened, or a child that can't start, prints
  `#<id>'s ship didn't start: <error>`, exit 1. Detaching is needed because a ship's tests may run for 30 minutes
  (`improve.TEST_TIMEOUT_SECONDS`) and `$.process.run` kills its child after at most ten (5.5). The log is needed
  because R8-3a records only codes, and the reason of a failed test or a refused push is in ship's output alone.
- **R8-3a. A `--commit` ship records how it ended.** The ship that runs, never the parent of `--detach`, whose exit code
  its caller gets, sets its item's `ship` to `{"sha", "at", "exit", "outcome"}`: the `<sha>` it was given, the time
  (UTC, to the millisecond), its exit code and the first of these that holds:

  | `outcome` | What this ship saw |
  | --- | --- |
  | `merged` | GitHub reported the merge, whatever came after it |
  | `pushed` | The push path ended with the branch on origin and no pull request (`finish_pushed`) |
  | `view-first` | One of R8-2's three stops for want of a view, on a fix that isn't `github_only` |
  | `failed` | Any other ending with an exit code but 0, a refusal included |
  | `not-merged` | Any other ending with exit 0: checks still wait, the pull request is for GitHub or was closed there, the item was dismissed, or a hold began |

  It does so in a `finally`, after it let go of the run lock, in one transaction that also reconciles and writes
  `status.json`, as `commands.rewrite_status` does, and the item may be `done` by then. `status.json`'s `ships` lists
  `{"id", "sha", "at", "exit", "outcome"}` for each item, listed or not, whose record is at most a day old. The item's
  next such ship replaces the record, and it goes with the item. A refusal in an agent session or for an unknown item
  records nothing. When the record can't be saved, or the item is gone, ship says so in its output and keeps its exit
  code; a ship that is killed records nothing. R8-10 says what the mod shows then.
- **R8-4. `status.json`.** Each item gains `question`: `loop` or `review`, its unanswered question's `origin`, else
  null; the document gains `ships` (R8-3a). When the command took the run lock (`common.acquire_worker_lock` notes it),
  `improve.main` in a `finally`, so also after Ctrl+C, calls `commands.rewrite_status` if the file names a `running`
  holder but the lock is free: a run writes `status.json` at the end of its last state transaction, while it still holds
  the run lock, so `running` would stay until some later command, and row 11 would name a run that has ended. A command
  that takes no run lock, such as `review --dry-run` or `report`, writes nothing more than today.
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
  `<name>@<marketplace>`, each name `^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$` (Release 6's N1), `version` `^\d+(\.\d+){0,3}$`,
  an integer `improvements`, `at` a time `Date.parse` reads, and `items` ids. Counts are integers from 0 to 9999, and
  `warnings.messages` counts only its known code, `repo-unreadable`. A `ships` entry counts only with `id` an id, `sha`
  a whole head, `at` a time `Date.parse` reads, `exit` an integer from 0 to 255 and `outcome` one of R8-3a's. Anything
  else is dropped. Row and pane headers are built only from these values and fixed texts in `hooks/mod/texts.ts`, whose
  reason texts equal `loop/state.py`'s `ALL_REASON_TEXTS`, with `{id}` filled in. After Release 5 that table reads
  `no-tests-ran` as `no check passed on GitHub, and ship ran no tests that count for this fix` (its N2); after Release
  7, `instructed` as `your instruction waits for improve fix {id}` (its L6).
- **R8-8. One row** in `AbovePrompt`, from [the table](#rows). Buttons have hotkeys, so a terminal without mouse input
  can press them (G2: ctrl+x Tab, then the key): `v` View changes, `m` Merge, `s` Show, `w` What changed, `c` a copy,
  `l` Later, `p` Pause or Resume, and in the pane `n` Next.
- **R8-9. Presses run `improve`** as `$.process.run([<home>/.local/bin/improve, ...], {env: {CLAUDECODE: ""},
  timeoutMs: 60000})`, `<home>` being R8-5's first line, from an `onPress` only (5.5), never by name from `PATH`; that
  is where `install.py` puts the shim (`common.shim_path`). Arguments are fixed words, a validated id and a whole
  validated head; nothing from `improve`'s output. Pause runs `improve pause`, Resume `improve resume`. Exit 0 shows at
  the next poll; any other exit, or a run that gives no exit code (no shim there, a start that fails, the timeout),
  gives row 1.
- **R8-10. Merge.** In the row with one fix, Merge runs `improve ship <id> --commit <head> --detach` (R8-3) with the
  head the row showed; in the pane it runs the same with the head shown there and `--seen` (R8-2). Open pull request,
  for a `github_only` fix, runs it there without `--seen`. With several fixes, the row's Merge opens the pane (P12).

  The row has no Merge while the item's reason is `pull-request-open` (row 5); the pane has it. `status.json` doesn't
  say who opened a pull request, and with that reason it is mostly one that the row's Merge can't merge: the loop opened
  it alone (R8-2), or gh's login can't read its checks (O95). The user's own, after a merge that failed, then needs the
  pane too. This only spares a useless press: what stops the merge is R8-2, whatever reason the row shows.

  The press is pending from the moment it is made (row 2), and until it ends the session offers no other Merge or Open
  pull request, so two presses in one session follow each other. It ends in one of three ways, and never by what
  `running` or the item's reason says:
  - **The command gives another exit than 0**, or none: row 1 says so (R8-9).
  - **A poll finds its record** in `ships`: its id, its head, and an `at` no earlier than the press. Row 1 shows the
    outcome until [Later]. Only `not-merged` shows nothing of its own, since the item's own row then mostly says why:
    `waiting for checks` is the usual end of a first press in a repo with CI (O63), and after a pull request closed on
    GitHub the item is a finding again. Three endings leave their reason only in `logs/ship-<id>.log`: gh's login can't
    read the checks of a pull request that was already open (O95), the commit pushed for it can't be read (N5), or a
    hold began while the ship ran. After the first two the row says only `pull request open`. After a hold it says what
    it said before the press or, once the branch was pushed, `pull request open`, even before one is. The loop doesn't
    watch the checks; a later press ships the same head.
  - **60 minutes pass without a record**, because the ship still runs, was killed or couldn't save one: row 1 says
    `no result from #7's ship after 60 minutes`.

  A press in another session is refused with exit 3 while the first ship runs, and has a record of its own once it
  runs. The press is kept in `$.state`, so a session that ended shows no result; the item's row and `improve show <id>`
  still give its state.
- **R8-11. The pane** (`$.ui.open({id: "improvement-loop", title: "Improvement loop"})`) shows one item at a time. It
  opens on the first of the press's items by id; with several, its header adds `1 of 3`, and [Next] draws the next one,
  the first again after the last. To draw an item the mod runs `improve show <id>` as R8-9 does, which records the view
  (R8-1), and keeps in `$.state` only that output, its id, and the head `status.json` gave before the run. The header is
  `#7 · api · 3f2a91c · <reason text>` from `status.json`, or `#7` alone, with no buttons but [Next] and [Close], for
  an item it doesn't list, such as an upgrade's. The body is the output, drawn as `Text` lines, never as Markdown or a
  link. Until the run ends the body is `running improve show 7`, with the same two buttons, and an output that comes
  after [Next] was pressed is dropped.

  **The bound.** 2.1.358's types give every tree 20,000 nodes, 32 levels and 100,000 characters serialized; what the
  engine draws for a larger one wasn't tried. So the mod measures the tree it is about to draw, buttons included, and
  draws the output only whole, when that tree's JSON text is at most 80,000 bytes of UTF-8. Those are never fewer than
  its characters, and leave room for under 4,000 nodes, since a line's element and its text take over 40 bytes.
  Otherwise the body is the fixed line `run improve show 7 in a terminal`, and the output isn't kept.

  **No Merge without a whole drawing.** The pane offers neither Merge nor Open pull request when it drew that line, or
  when `improve show` gave another exit (`improve show 7 gave exit 2: run it in a terminal`) or none. `change.shown` is
  set all the same when `improve show` printed the diff, but merges nothing by itself: the row's Merge passes no
  `--seen` (R8-2). When `status.json`'s head differs from the shown one, the pane says `#7 changed since this view` and
  offers [View again] in place of Merge. Buttons, by the item's status:

  | Item | Buttons |
  | --- | --- |
  | Approval, a git fix, `github_only` false (any `protected`) | [Merge] [Discuss in a terminal] |
  | Approval, a git fix, `github_only` true | [Open pull request] [Discuss in a terminal]; with `pull-request-open`, the text `merge pull request #41 on GitHub` in place of the button |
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
  showed; that row stays hidden while they are the same. On row 1 it clears the result.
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
  exclusion holds. When `$.prompt.submit` is missing or rejects, the pane copies `improve discuss <id>` as before.
- **R8-16.** `improve answer <id> <instruction>` then runs in an agent session, without a terminal, and saves the reply
  with `via` `agent-session`, as O71 foresaw; the other refusals of Release 7's L2 stay. A fix run and a review read
  such a reply labelled `discussion`: Release 7's prompt follows those as instructions but never takes them for the
  user's own words, so the prompt doesn't change. No fix changes until the user runs `improve fix` (O70), and the
  revised one waits for a new OK, its row saying `revised after a reply from an agent session` (`state.via_agent`,
  built).

## Rows

Every row starts with `Improvement loop · ` and ends with `[Pause]`, or `[Resume]` while `paused` is true; the table
leaves both out. The first case that holds is shown. Rows 3 to 10 list at most five ids, then `+<n>`, and add
` · <n> more` before their buttons when the other cases among 3 to 10 hold n items. An approval with the reason
`ready-to-apply` is a folder's fix; any other is a git fix.

| # | When | Text |
| --- | --- | --- |
| 1 | The last press has a result to show (R8-9, R8-10); a newer one replaces it | Any exit but 0: `#7's ship gave exit 2: run improve ship 7 in a terminal [Later]`, or `improve pause gave exit 1: run it in a terminal [Later]`; no exit code: `gave no exit code` in place of `gave exit 2`. `merged`: `#7 merged [Later]`. `pushed`: `#7 pushed to origin; merge it there [Later]`. Either with an exit but 0: `#7 merged, and its ship gave exit 1: run improve show 7 in a terminal [Later]`. `view-first`: `#7 isn't merged: view its changes first [View changes] [Later]`. No record: `no result from #7's ship after 60 minutes: run improve show 7 in a terminal [Later]` |
| 2 | A press of Merge or Open pull request is pending | `starting #7's ship` until the command gives exit 0, then `#7's ship started in the background` |
| 3 | This session's review ended | `the review of this session is ready (#7, #8) [Show] [Later]`, or with no items `the review of this session ended with no items [Later]` |
| 4 | One approval: a git fix, `protected` and `github_only` false, and a reason other than `gate-changes-requested` and `pull-request-open` | `fix #7 (api 3f2a91c) needs your OK [View changes] [Merge] [Later]`. Another reason reads `fix #7 (api 3f2a91c): <its text>`, such as `waiting for checks`; `revised` with `via_agent`, `revised after a reply from an agent session; needs your OK` |
| 5 | One approval: any other git fix | `fix #7 (api 3f2a91c): changes a protected path [View changes] [Later]`, with the reason's text, such as `pull request open`, or `fix #7 (api 3f2a91c) waits for you` without one |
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
| A press | One `improve` process. View changes and Show: one for the item drawn and one for each [Next] or [View again], and one drawing of at most 80,000 bytes (R8-11). Merge: one that returns in under 2 s, plus the same ship `improve ship <id>` does |
| Discuss (Part C) | One turn of the user's own session |

Every session reads the same `status.json`, so a press in one updates the others within 30 s (P12).

## Security

- **Untrusted text** (a review's summary, the diff, paths, GitHub's text, suggestions) reaches only the pane's body,
  through `improve show`, which removes unsafe characters or, in a diff, writes them in a visible form. It is drawn as
  plain text, never becomes an argument, a link, a prompt or a copied command, and is held only in this session's
  `$.state`.
- **Rows** hold only R8-7's validated values and fixed texts (P6). A `status.json` the user's own agent rewrote can
  change which id, head and ship result a row shows, never its text's kind. `ship --commit` rechecks the head, works
  out protection on the commit it ships (R8-2), and reruns every ship check (5.5).
- **Clearing `CLAUDECODE`** happens only in `onPress`. As 5.5 and section 12 accept, the model could run
  `CLAUDECODE= improve show 7` and then `CLAUDECODE= improve ship 7 --commit <sha> --seen` through Bash; the user's
  permission settings decide. R8-1 makes that a pair of commands, as O2 accepted.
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

- **Part A.** `loop/cli.py` (parse `--commit`, `--seen` and `--detach`); `loop/improve.py` (R8-2, R8-3, the outcomes of
  R8-3a, `main`); `loop/shiplog.py` (the record); `loop/commands.py` (`show_item`, R8-1); `loop/state.py` (`question`,
  `ships`); `loop/common.py` (whether this process took the run lock) and `loop/privacy.py` (R8-4). Tests: new
  `tests/test_loop_ship_commit_acceptance.py`.
- **Part B.** New `hooks/mod/register.tsx` (the hooks), `status.ts` (parse, validate, choose the row, measure a tree:
  pure functions), `texts.ts`, `state.d.ts` (the `PluginState` contract, without `export {}`), and tests
  `status.test.ts` and `mod.test.tsx`, with fixtures in `fixtures.ts`. `hooks/hooks.json` (`modules`);
  `.claude-plugin/plugin.json` (`"types": "./hooks/mod/state.d.ts"`). New `tests/test_loop_mod.py`: the `modules` entry
  and the other hooks unchanged; `texts.ts`'s reason table equals `ALL_REASON_TEXTS`; R8-14's calls, read from the
  source; and, with `LOOP_REQUIRE_CLAUDE=1`, `claude plugin validate .` and `claude plugin test .`, each exit 0. Without
  that variable those two skip and say how to run them, since a `claude` on `PATH` may be older than `plugin test`.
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
| R8-A1a | The record, each in `ships` with the sha, the exit code and an `at` after the start: a merge, `merged`, 0, the item `done`; a merge whose marketplace step gives exit 1, `merged`, 1; no `gh` login, and an origin off GitHub, `pushed`, 0, the item `done`; checks still running, a `github_only` fix, an item dismissed meanwhile, a pull request closed on GitHub and a hold that begins during the tests, `not-merged`, 0; on an item already `waiting-for-checks`, a login GitHub rejects, a checks read that fails and a run lock taken after the parent looked, `failed`, 1, 1 and 3, its reason unchanged; failed tests, `failed`. `running` is null in the same file. A second ship replaces the record; one over a day old isn't listed. A state file that can't be written: the line in the log, ship's own exit code. `CLAUDECODE=1`, an unknown id and the parent of `--detach`: no record | R8-3a |
| R8-A2 | Exit 2 with its text: `CLAUDECODE=1`, a short or other sha, `--detach` or `--seen` without `--commit`, a folder fix, a dismissed or done item, a `revising` fix, and a diff that can't be read, protected or `ready`, with N4's line. Exit 3 with the lock held. A protected fix with `--seen`, shown at its head, merges; a `github_only` one stops at its pull request | R8-1, R8-2 |
| R8-A2a | Blocker 1: a fix with the stored check `ready`; then `origin/<default>` gains a manifest that registers the file the fix edits, and, apart, a letter-case twin of it. `ship 7 --commit <head>`: the pull request open, no `gh pr merge` call, exit 0, `view-first`; the same on a second run, its pull request open and its checks green; the same when `show 7` recorded the view but `--seen` is missing, and when `--seen` is there but nothing was recorded, an older head was, or `show` ran in an agent session. After `show 7`, with `--seen`: it merges. A `ready` fix whose gate asked for changes: without a view nothing is pushed, N7's line, `view-first`; with one it ships. A `ready` fix on an unmoved base merges without a view. Blocker 4: an open `unattended` entry, its stored check `ready` and all its checks green, once with the base unmoved and once after `origin/<default>` gained a manifest that registers the fix's file: `ship 7 --commit <head>`, and the same with `--seen` but no view recorded, print N7's line and make no `gh pr merge` call, pull request open, exit 0, `view-first`; the same for such an entry without a pull request, which ship opens first. After `show 7`, with `--seen`: each merges. Blocker 5: an `unattended` entry with `imported_sha` A, its branch on origin and no pull request; the ref moves to B, and `show 7` records B. `ship 7 --commit B --seen`: R8-2's two lines, the first with the save command for this checkout, whose path holds a space, and this ref; no push, `gh pr create` or `gh pr merge`, entry and ref kept, exit 1, `failed`. The same with its pull request open and all green, and with it merged on GitHub: no pin and no remote deletion. The same without `--seen`, for `ship 7` after `y` (which records no outcome), and for an entry that isn't `unattended`, is pending with nothing on origin, is `push_only`, or has no `imported_sha`. A pending entry of B with nothing on origin: B ships as a ready fix; when the ref moves to C after the check, no push, `failed`. Blocker 6: with A's pull request open, the printed command is run as it stands, the pull request is closed, then `improve ship`: the ref and the entry are gone, and the saved branch is still at B. | R8-2 |
| R8-A3 | `show 7` records `change.shown` once outside an agent session; not with `--json`, `--patch`, `CLAUDECODE=1`, or a diff that can't be read; its stdout is byte-identical to before, also when the record can't be saved, with exit 0 and a line on stderr | R8-1 |
| R8-A4 | A loop question, a review question and other items give `question` `loop`, `review`, null; a change under `hooks/mod/` is `github_only`. Once `improve ship`, `improve fix` and a timer's review have ended, and after Ctrl+C in `improve ship`, `status.json`'s `running` is null with no further command, and a holder that still runs stays named. `review --dry-run` and `report` leave `status.json` as it was, also with an out-of-date `running` in it | R8-4 |
| R8-A5 | Mounted on `terminal` and `desktop`: each row of [the table](#rows) from a fixture, exactly, with Pause or Resume last; the priority and ` · <n> more`; a folder's fix whose check is `protected` gives row 6, a git fix with `gate-changes-requested` or `pull-request-open` row 5 without [Merge]; a `merged` fix alone gives row 13's count, never `no items` | R8-8, Rows |
| R8-A6 | Pause, Resume, Merge and Open pull request run exactly R8-9's argv, `env` and timeout, with `--seen` only from the pane's Merge; exit 2, a rejection and a missing shim give row 1 with no output text. Merge gives row 2 at once and no Merge or Open pull request anywhere in that session until the press ends, whatever `running` and the item's reason say meanwhile, another run in `running` included | R8-9, R8-10 |
| R8-A6a | The next poll with the press's record: `merged`, `pushed` with the item gone from the list, `view-first`, `failed` on an item still `waiting-for-checks`, and `merged` with exit 1 each give row 1's text, also while `running` names another run; `not-merged` gives row 4 with `waiting for checks` and [Merge], or row 5 for a protected fix, and a second press runs the same argv; on an item that stays `pull-request-open` (O95), row 5 with `pull request open`, as before the press. A record with another id or head, or an `at` before the press, changes nothing; two presses one after the other each show their own result. No record: row 2 at 59 minutes, row 1's text at 60 | R8-10, Rows |
| R8-A7 | Several fixes: Merge opens the pane. Pane: one item and one `show` at a time; [Next] goes through the items in order and around, and drops the output of the item it left; an item `status.json` doesn't list, such as an upgrade's, is drawn under `#7` with [Next] and [Close] only. Merge with the shown head; a head changed since gives [View again]; another exit or none gives no Merge; a protected fix, and one with `pull-request-open`, has no Merge in the row but has it in the pane; `github_only` gives Open pull request, also when `pr` is an earlier closed one, or `merge pull request #41 on GitHub` | R8-10, R8-11 |
| R8-A7a | The bound: an output whose tree takes exactly 80,000 bytes is drawn whole with Merge; one byte more gives the fixed line, without Merge or Open pull request, and the row's Merge still passes no `--seen`. Text of `"`, `\` and three-byte characters is measured as serialized. Three fixes whose trees take 70,000 bytes each: each drawn whole in its turn. On `terminal` and `desktop`, the mounted tree of each case is drawn and within the bound | R8-11 |
| R8-A8 | Copies: `improve apply 7`, `improve fix 4` (also for a `revising` fix, which row 9 lists), `improve answer 9`, `improve discuss 4`, each shown beside its button and passed to `$.ui.copy`; a `$.ui.copy` that throws changes nothing shown; no `$.prompt.submit` in Part B | R8-11, R8-14 |
| R8-A9 | Later hides a row in one session until its ids or heads change; a second session still shows it. Row 3 only for the session `finished` names, none without `CLAUDE_CODE_SESSION_ID`; an upgrade only in a session first started before its `at`, also after a reload | R8-12, R8-13 |
| R8-A10 | Hostile `status.json`: a summary, a path, a URL, ESC and bidi characters in each field, wrong types, an unknown `state`, `running.what`, message code or `ships` outcome, an `exit` of 256 or a text, a plugin name with 101 characters, schema 2, unparseable, over 1 MiB: none of that text in any row; bad items dropped; a bad document, no row. A capitalized plugin name of 100 characters counts. Pane output holding a Markdown link: drawn as text, not a link | R8-7, R8-11 |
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
  which `improve` refuses with `CLAUDECODE` set, a Copy press throws nothing, and the pane draws an item whose tree is
  just under R8-11's bound, a number taken from the types. Record the Claude Code version.
- **V2.** CI's `mod` job runs `claude plugin test .` on both runners with no login. Fallback, also while Actions doesn't
  run in this repo (no run since 2026-12-20): a local Linux run of `test_loop_mod.py` with `LOOP_REQUIRE_CLAUDE=1`,
  recorded in each pull request. It needs a computer that lets hooks modules run: in the cloud session of 2027-01-01
  `claude plugin test` stopped with `hooks modules are turned off here (disableAllHooks, allowManagedHooksOnly or a
  policy)`.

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
7. **H6, the pane**: with an item listed, press [Show] or [View changes]: a pane with `improve show`'s text; with
   several, [Next] draws the next one; press a Copy button if one shows, and note whether the clipboard got the command;
   close it.
8. **H7, a detached merge**, only for a fix you want merged: press [Merge] and type `/exit` within 5 s; later,
   `improve show <id>` says it shipped or waits for its checks, else `logs/ship-<id>.log` says why not. For another such
   fix, stay in the session: the row says how the ship ended within 30 s of its end.
9. **H8, inert**: `mv ~/.local/state/improvement-loop/config.toml{,.off}`, start a new session: no row, and H1's error
   grep finds nothing. Move it back. Then undo step 1.

A check that fails leaves its surface on [its fallback](#untested-surfaces) and becomes a fix in a later version.

## Depends on Releases 5 to 7

Their designs are final (5 and 7 passed, 6 approved, at the commits in [Status](#improvement-loop-release-8-the-mod));
a change in a build changes this design.

- **5:** N4's `ship <id>` with its refusals, the unreadable diff's among them, and its re-read of the item under the run
  lock; N5's `expected`, its check of an entry's `imported_sha` with the sentence R8-2 gives it, and its manual-merge
  reason, found on the commit being shipped; `github_only` stopping at the pull request; N6's reasons on an item whose
  pull request stays open, with exit 0 (O63), and its push without a pull request when `gh` or its login is missing;
  N7's three stops, among them the one at an `unattended` entry, which `record_published` keeps. No `approved` state.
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

- **One click merges an unprotected fix** whose diff the user hasn't opened, as P12 accepts; one that is protected on
  the commit being shipped, or that the loop pushed alone, needs the pane.
- **A ship that is killed or can't save its record keeps row 2 up for an hour**, which hides the other rows and offers
  that session no other Merge; the mod can't tell it from a long one. A ship that ends after the hour shows no result in
  the row. A run killed outright stays in `running` until the next command that loads the items.
- **`/reload-plugins` before a press's command has ended** wasn't tried. If the reloaded mod never gets the command's
  answer, a refused press keeps row 2 up for an hour too.
- **Two sessions that press Merge for the same commit share one record.** Before the first ship has taken the run lock,
  the first session can show the second's exit 3; and a later ship of that commit from another session can replace the
  record before the first session polls, which then shows the later ship's end.
- **A pull request that is already open is judged as it was pushed.** `checks.merge_reason` reads the rules where the
  pushed commit left the default branch, so it doesn't see a manifest that branch gained after the push. A pull request
  that the user's own ship opened and left for its checks then merges, once they are green, by a press from the row as
  by plain `improve ship` (N5, N7). One that the loop opened alone merges by neither (R8-2).
- **A fix that takes more than 80,000 bytes to draw**, which a diff of many short lines reaches early, has no Merge in
  the pane. One that the row offers no Merge for either (protected, or `pull-request-open`), or that the loop pushed
  alone, then merges only on GitHub or from `improve ship <id>` in a terminal.
- **A fix whose ref moved after a push** ships its later version from no press or `ship <id>` while the earlier one's
  entry stands (R8-2), and from `improve ship` in only one of four endings, as today:
  - **The earlier one was merged.** `finish_merged` keeps the ref and the entry, so every later `ship <id>` is refused
    again and every `improve ship` exits 1, until the user saves the later version and deletes the ref.
  - **It was pushed on the push path.** `finish_pushed` does the same.
  - **Its pull request was closed.** `closed_outcome` deletes the ref, whatever its tip, and the entry. Only a saved
    branch keeps the later version.
  - **Its push never reached origin.** `improve ship` drops the pending entry and ships the later version by its own
    rules. On the push path it does so for every pending entry whose ref moved, without asking origin; if the earlier
    one is there after all, origin refuses the push unless the later version builds on it.

  So the printed lines give the save command first. The user pushes the saved branch themselves.
- **A repo with CI takes two presses per fix**, since the loop doesn't watch checks (O63). For a fix the loop pushed
  alone both are the pane's: once the first left it `waiting for checks`, row 4 offers Merge, which ends `view-first`.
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
