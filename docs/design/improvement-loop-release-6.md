# Improvement loop: Release 6, marketplace pins and plugin upgrades

**Status.** Designed on 2026-12-31 from the [roadmap](improvement-loop-roadmap.md)'s Release 6 row and `02a248a`
(0.15.0); revised that day after review round 1, whose findings "blocker n" names, with the maintainer's answers O85 to
O87, then after round 2 ("round 2, n") and with the maintainer's rule on [the user's
environment](#nothing-is-assumed-about-the-users-environment), then with the answers O97 and O98, and on 2027-01-01
after round 3 ("round 3, n") and its probe, then after round 4 ("round 4, n"), the last automatic one. No review has
read the changes since round 4. Not built. It replaces [the main design's Release
6](improvement-loop-redesign.md#release-6-marketplace-and-upgrades) and its 8.1, 8.8, 8.10 and 8.11 where they differ;
[Release 5](improvement-loop-release-5.md) builds first. K, H and O up to O52 are in [Release
4](improvement-loop-release-4.md), D and P in [its requirements](improvement-loop-redesign.md#2-requirements).

## Why

`improve ship` merges a plugin fix and points the configured marketplace's entry at the merge commit
(`improve.finish_merged`, `ship_to_marketplace`), then stops. The fix reaches no session until the user runs
`claude plugin marketplace update` and `claude plugin update` and restarts. The pin also pushes straight to the
marketplace's `main` without asking whether a rule there needs a pull request, so an admin's push can bypass it.

**Requirements that still stand.**

| # | Requirement | Source |
| --- | --- | --- |
| 1 | A merged fix to a plugin the user controls goes on to the marketplace update and the plugin upgrade by itself, and the user is told to restart sessions | D10 |
| 2 | The loop never bypasses GitHub branch protection, including on the marketplace; where it can't read the rules, `improve ship` asks the user before it pins | D11, O97 |
| 3 | A plugin from a marketplace the user can't change: tell them. A GitHub repo that Claude loads from its checkout: offer to update it, never over uncommitted work | P10, O83 |
| 4 | The loop can clone plugin repos that aren't on the machine into a directory the user names: `install.py --clone-to DIR`, `improve repos add <url>` | D12, P2, P3 |
| 5 | With a marketplace configured, its added, removed and moved plugins are handled: added ones are asked about, a no is remembered, nothing is added by itself; removed ones lose marketplace steps and keep their fixes; a moved one ships nothing until the user confirms | D13, P11 |
| 6 | Pause stops the loop's own pins and upgrades, and a plugin repo's hold window holds its pin | P5, P8 |
| 7 | The timer runs the loop's new version after the loop upgrades itself, and an upgrade never removes the loop | 11, R3-1 |
| 8 | An upgrade installs only code merged into the plugin repo's default branch, which the user or the loop's gates let through | D11, O6 |
| 9 | After a plugin update, the user's installed files catch up, or the user is told the one command that brings them up to date | [Handoff](improvement-loop-handoff.md#add-to-release-6-how-improve-updates-with-the-plugin), O87, O98 |

## The rule: delivery is worked out again before each action

Blockers 1, 2, 3 and 6 had one cause: a reading made once was kept as the answer. Here an item stores only that a merge
happened (`delivery.merge_commit`) and whether its delivery has ended (`delivery.done`). Each delivery step (N5) fetches
the marketplace and the plugin repo and works out the kind, the pin and the upgrade from what it read then. A reading
gives yes, a definite no, or unreadable. A program that isn't there, a failure, a timeout and an answer of another shape
are unreadable, never a no. **Unreadable leaves the delivery pending** with a line that says what the user can do, and
the next run tries again; N1 has the one exception. A stored reason is for the user, never an input. Release 5's
`improve.authorized` (its N13), which this release extends (N11), is called just before every pin, refresh and plugin
update. **A failed act is not a wait** (round 4): `improve ship` exits 1 only when something it tried failed, and 0 when
a delivery waits for the user, a hold or a later run, with a line that names the next step (N5).

### Nothing is assumed about the user's environment

The maintainer's rule of 2026-12-31: what a rule needs is checked when it is needed, a missing or odd answer has a safe
outcome named in one line, and what works today without it goes on working. **Without `gh` or its login**, ship pushes,
the item ends `pushed` and holds no merge commit, so nothing is pinned or updated, as today. The guide keeps its steps
for the marketplace there and adds the two `claude plugin` commands. A login that is gone, or that can't read the
marketplace's rules, stops only the pin: the timer leaves it pending, and `improve ship` asks first, only at a terminal
(N2). **Without a `claude` the loop can read**, a merge that ends today still ends (N1). **Without a readable
marketplace**, a push that never needed one still goes out (N11).

## What this design cuts

| Cut | Why |
| --- | --- |
| The `local` kind (`no-github-repo`); stored repo and delivery kinds, their recheck, `schema` 3 | O38: a checkout with no `origin` is a folder. N1 works the kind out in each step; 0.15.0 reads unknown keys and codes |
| `notices`; `improve answer`'s choices, lock and clone; `synced` scope; checking that the old folder goes; `project` and `local` updates | O82; O80; the probe found the scopes and that the old folder stays, marked `.orphaned_at`; O81 |
| The first draft's pin inside `finish_merged`, `needs_marketplace`, ship's stop for a marketplace problem, that draft's `upgrades` key for ship (not `status.json`'s, N17), `delivery.version` and `delivery.plugins` | N5 makes every pin, the first included, and works the rest out in each step; an unreadable marketplace stops only what needs it (N11) |
| `gh`'s `permissions.push` for the marketplace | It speaks for `gh`'s account, and git may push as another; the push itself tells (N2) |
| The installed commit, `gitCommitSha` in Claude's own `installed_plugins.json` | `plugin list --json` shows no commit for the installs seen here (all `synced`), and the repo's history answers without Claude's file (N5 step 4) |
| Refusing, or preparing again, a merge whose version is taken | The user can merge on GitHub all the same, and a merged fix is safe on the default branch: the next version delivers it (N5 step 6) |
| The clone's temporary directory and rename | Cloning straight to the target needs neither, and the loop deletes nothing (blocker 7) |
| One open question per plugin; an issues-file change; reasons for a moved plugin's branches | A question is about one change (N10); `repo` null keeps loop questions out of `worker.issue_items`; a move holds the repo as a hold window does (N11) |
| For the installed files: the launcher's rewrite, a format number for it and a new launcher for this release; a record of formats in the state directory; a check that the version just changed | O98: nothing requires the launcher to change, and the release that changes its text builds O87's rewrite; the timer's file holds its own number (N16); the check would miss N5 step 5 (N14) |
| The reason `owner-must-pin` for a foreign plugin | A `done` item holds its ref only with a published reason (`state.owns`), so each listing made a new item of the ref kept for `improve ship`; `shipped`, with the foreign line, holds it (round 3, 1) |

## Assumed from Release 5

1. **`improve.authorized(state, act, item, sha)`** (its N13), called just before the gate and every push, pull request,
   merge and remote deletion, the loop's (checks 1 to 5) or the user's (`by="you"`: check 3, the hold). It raises
   `Refused`, or lets the state lock go before the act starts. So an act already cleared may finish after a `pause` or
   `dismiss` printed its line, and no new one starts. Release 6 adds acts and check 6 (N11 here).
2. **`improve.ship_unattended`** (its N12) runs in `review --auto` under the run lock, settles nothing (O73) and does
   nothing at the day's start limit or without a tool its tests need, so this release's settle and delivery run after
   it, not in it (N5). `improve` prints `last_run.ship` lines (its N17), one of them for a missing `gh` login. A hold
   after a merge leaves `merged` recorded and the entry kept for the next ship (its N9).
3. **A ship can end without a merge** (its N6, N7; O63, O69, O74): it merges only once the checks are green or there are
   none, or, when the login can't read them, a pull request that ship opened itself (O95), and else leaves the pull
   request open and the item `waiting`. This release starts at the merge, whenever a later ship or GitHub makes it.
   `improve ship <id>` (its N4) ships one fix.
4. **No `common.github_git`**, since the user's git configuration is the user's (O68). **`repos set --ship pr`**'s
   consent text and the timer's (`timer.CONSENT`), which N13 here amends. `merge` (Part E) comes after Release 8 (O65,
   O84); until then every merge is the user's, by `improve ship` or on GitHub, and N3 and N5 don't depend on who merged.

Three pull requests, in order, each with the maintainer's yes and a version: **A**, delivery and the installed files (N1
to N6, N13, N14, N16, N17); **B**, clones (N7, N8); **C**, marketplace changes (N9 to N12), whose question names B's
`repos add <owner>/<name>`. The installed files are in A because the loop starts to update itself there, and A already
changes the hook and moves its `plugin_root` rule (N5 step 5).

## Part A: delivery after a merge

- **N1. The kind is worked out in each delivery step**, from that step's readings: the repo R's kind at its base
  (`checks.kind_of_checkout`), the configured marketplace's catalog at its fetched `origin/main` (`catalog_at`) and, for
  a plugin repo, Claude's lists, `claude plugin list --json` and `claude plugin marketplace list --json`, once per step,
  as `IMPROVEMENT_LOOP_CLAUDE` names with `common.claude_environment`, 60 s and 1 MiB each. A Claude marketplace **is
  the configured one** when its `path` is the checkout (`os.path.samefile`), when its `url`, or its `repo` read as
  `github.com/<repo>`, and the checkout's origin normalize (`common.normalize_repo_url`) to one GitHub repo, or when
  neither `url` nor origin normalizes and both are equal after `strip()`. `None` never matches (blocker 10).

  | Case, first that applies | Kind | Then |
  | --- | --- | --- |
  | A plugin repo that the configured catalog names (`matching_entries`) | `marketplace` | N5 steps 3 to 6 |
  | A plugin repo that another Claude marketplace's catalog, read from its `installLocation`, names for an installed plugin | `foreign` | Ends: `done`, `shipped`, with the foreign line (round 3, 1) |
  | A plugin repo with an install whose `readFromFolder` lies in its checkout, or a skill repo into which an entry of `<claude dir>/skills/` resolves | `folder` | N6 |
  | Anything else | none | Ends: `done`, `shipped`, with `no marketplace configured` or `no marketplace entry matches` |

  A list is unreadable also when it isn't an array of objects that each hold the strings `id`, `version` and `scope`, or
  `name` and `installLocation`; another marketplace's catalog that can't be read counts the same. The pin is made
  without them. Then an unattended run leaves the delivery pending, while `improve ship` ends it, `done`, `shipped`, as
  it does today, with [a line](#the-exact-text) that names the commands: `claude` may be missing there for good.

  A plugin's or marketplace's name is **usable** when it matches `^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$`, so none can be an
  option of `claude`'s; an id is two of them joined by `@`. For an entry of R, or a marketplace, with another name the
  loop runs nothing, and the delivery ends with a line that leaves that update to the user. An installed version that
  doesn't match `^\d+(\.\d+){0,3}$`, such as the commit id Claude Code uses for a plugin without one, counts as lower
  than any that does.
- **N2. No pin bypasses a readable rule** (D11). `delivery.pin_check(marketplace)` runs before each pin. For an origin
  on GitHub it reads with `gh api --hostname github.com`, 30 s each: `repos/<o>/<n>/rules/branches/main?
  per_page=100&page=<k>` for k = 1, 2 and on until a page holds fewer than 100 rules, at most 10 pages (blocker 4);
  `repos/<o>/<n>/branches/main` (`.protected`) and, only when true, `branches/main/protection`. Outcomes: **allowed**:
  every rule's `type` `deletion`, `non_fast_forward`, `creation` or `required_linear_history`, and classic protection
  off or readable and enabling nothing but `allow_force_pushes`, `allow_deletions`, `required_linear_history`,
  `enforce_admins`, `required_conversation_resolution` or `block_creations`. **Protected**: any other rule or key;
  `marketplace-protected`, pending. **Unreadable**: no `gh` on `PATH`, no login, a `gh` failure or timeout, JSON that
  doesn't parse or has another shape, an eleventh page; `marketplace-not-updated`, pending (blocker 1). Its line gives
  three ways on: `improve ship` at a terminal, a login that can read the rules, or pointing the entry at M by hand,
  which step 3 finds with git alone.

  **At a terminal, `improve ship` asks** (O97). After its run lock is released, and before N6's questions, an `improve
  ship` whose standard input and output are terminals, as for `improve timer on`, asks [the question](#the-exact-text)
  for each repo whose pin N2 found unreadable and that `improve.authorized(state, "pin", item, M)`, by the user, still
  lets through; a held repo gets the hold's line and no question. Only `y` is yes, as `commands.confirmed` reads it.
  After the last answer it takes the run lock again, as `improve apply` does after its question, and runs `deliver` once
  more for the repos answered yes, with `unread_rules` holding each one's marketplace and M. In that run an unreadable
  reading counts as allowed for that pin only: a protected reading, a newer merge, a hold or a failed fetch still stops
  it. Off a terminal, after any other answer, when the run lock is taken meanwhile (the held line), and in `review
  --auto`, nothing is pushed and the pin stays pending with the line. No answer is stored: a later `improve ship` reads
  the rules again and asks again while they can't be read. A yes is the user's decision, so nothing guards D11 against
  it; its push sets `catalog.bypassed` as every pin does.

  Whether the user may push isn't read, since `gh` and git can use different accounts. A push that GitHub refuses leaves
  the pin pending, with a line for the marketplace's owner (P10); once the owner moves the entry, step 3 goes on.

  An origin that doesn't normalize to GitHub, such as a local bare repository, is allowed as today (O85). After
  `authorized` and before the push starts, `catalog.bypassed` is set to `{"origin", "pending": true}` and saved, in a
  state transaction of its own. After the push it is removed, unless a `remote:` line of the push's standard error
  (which `publish_marketplace` now returns, up to 64 KiB) holds `bypass` in any case: then `pending` is false. While
  set, every pin to that origin is refused as protected with the bypass line, after a crash too, until `install.py
  --marketplace PATH` clears it. This is a second guard that knows only GitHub's English text; the reads above are the
  first.
- **N3. The merge is recorded; the pin comes later.** `finish_merged` no longer pins. It and N5's settle record the
  merge through one function, `improve.record_merged(repo, branch, merged)`, which compares the quarantine tip with the
  entry's `imported_sha`, as `finish_merged` does today, and passes the tip as `kept_head` when it moved. In one state
  transaction `shiplog.merged` then sets `delivery` to `{"merge_commit", "pinned": false, "upgraded": null, "done":
  false}`, unless it already holds that merge commit, and the item to `merged`, `marketplace-not-updated`, or with a
  `kept_head` to `waiting`, `commit-changed` at it (blocker 8). An item whose `delivery` holds that commit and is done
  isn't set to `merged` again (round 2, 1). `shiplog.pinned` goes.

  It fails only when the state can't be read or written. `finish_merged` then keeps the published entry, the quarantine
  ref and the origin branch, so the next ship finds the merged pull request again, and ends `merged; not recorded:
  <error>; run improve ship again`. Else the cleanup runs as today: `authorized` just before the remote deletion, whose
  hold keeps the branch, ref and entry for the next ship (Release 5's N9), and a later commit keeps the ref and entry. A
  branch that no unfinished item holds has nothing to record, which is no failure: `owner_of` skips the `done` item of a
  delivery the timer ended. When no item at all holds the merge commit, ship's line says that the loop pins nothing for
  it.
- **N4. What runs.** Only `claude plugin marketplace update <market> --json` and `claude plugin update <id> --scope user
  --json`, from the state directory, 300 s each, standard input from `/dev/null`, output read up to 1 MiB; never `-y`,
  `--accept-command`, `install`, `enable` or `marketplace add`, so an update that asks to accept a declared command
  fails and the user runs it. Of their output only a `failureCode` (`[a-z_]{1,40}`) is printed, else `exit <n>`, `timed
  out` or `claude isn't on PATH`. Success is judged by the version read again, not by their text. Each runs after its
  own `authorized` call returned (N5 step 4), so no command that needs just the state lock waits for them, and a `pause`
  printed while the loop's pin still runs stops both (round 4, note 1).
- **N5. The delivery step**, `delivery.deliver(state, config, by, unread_rules=None)`, runs last under the run lock: in
  `improve ship` after every settle and ship (`by="you"`: every pending delivery, or after `ship <id>` those of that
  item's repo); in `review --auto` after `ship_unattended` returns and before cleanup (by the loop, for repos whose
  `ship` is `pr`, not while paused or with the timer off, but also at the day's start limit, since it starts no session;
  O86), after a read-only settle: `gh pr list` for each GitHub-path entry of such a repo, and N3's `record_merged` for a
  `MERGED` one, whose entry and branches wait for the user's `improve ship`. Without a `gh` login it settles nothing,
  and still delivers what is recorded. A delivery is **pending** while `delivery.done` is false (or missing on a
  `merged` item from 0.15.0) and its item isn't dismissed. Per repo only the newest merge commit M is worked; older
  ones, its ancestors, end with it.
  1. **Fetch** the configured marketplace and each pending repo's origin, then N9's compare. A failure, or a default
     branch that can't be told, leaves what needs it pending, with the line (blocker 2).
  2. **Kind** (N1). `foreign` and none end; `folder` goes to N6.
  3. **Pin.** For each repo the marketplace is fetched again and its `origin/main` read once, as `ship_to_marketplace`
     does today, so a second repo's pin in the step starts from the first one's push. R's entries there, split by
     `split_by_ancestry` from M. When it raises, for an entry with no `sha`, one that R doesn't have or one unrelated to
     M, nothing is pinned: pending, with the line that asks the user to move that entry. When all include M it is
     pinned, whoever pinned it, through a pull request too. Else `marketplace_problem`, which now stops only this, N2,
     `improve.authorized(state, "pin", item, M)`, then today's `pin_entries` on that base; a push that fails, for the
     lease or a missing right, leaves it pending.
  4. **Upgrade.** V is `version_at(R, M)`; the ids are `<entry name>@<market>` installed at `user` scope, the market
     being the Claude marketplace that is the configured one; without one the delivery ends, with a line. An id **has
     M** when its version is above V, when it is V and M's first parent has another version, or when this step raised it
     to V. Otherwise an earlier commit had V too, and at an equal version Claude Code keeps the files it has, so the fix
     may be missing (round 2, 2). For each id that doesn't have M: `improve.authorized(state, "update", item, M)` and
     `marketplace update <market>`, except over the configured checkout (below), then **the recheck** (blocker 3): the
     catalog Claude will use, `.claude-plugin/marketplace.json` under that marketplace's `installLocation`, a regular
     file read without following a link, up to 1 MiB, must give the id's entry `entry_repo` equal to R's origin and a
     `source.sha` S with M equal to S or its ancestor, and S an ancestor of R's fetched `refs/remotes/origin/<default>`.
     For the loop's own plugin (the `name` in `PLUGIN_ROOT`'s manifest) S must also hold `loop/improve.py` (`git
     cat-file -e`), so an entry that follows `main`, which lacks the loop, never replaces it. Then `authorized` again,
     `plugin update`, and the version is read again.

     **No refresh over the configured checkout** (round 3, 2). When `<market>`'s `installLocation` and the configured
     checkout are one folder, or either lies inside the other, or the checkout's git directory (`git rev-parse
     --git-common-dir`) lies inside `installLocation`, by `os.path.samefile` against each folder and its parents, the
     loop runs no `marketplace update`; a folder that exists but can't be compared counts as the same. Round 3's probe
     saw the refresh move such a clone into Claude's trash and clone it again once it had a local commit or origin had
     moved, and a pin moves origin. Claude then reads the checkout's own files, and so does the recheck. While it fails
     there and the checkout's `HEAD` lacks the fetched `origin/main`, the item is `merged`, `folder-not-updated`, with
     the checkout's line, and N6 offers the fast-forward. Once `HEAD` has that commit, no fast-forward changes what
     Claude reads, so a failing recheck gives `upgrade-failed` with its own line or the own plugin's, and no question
     (round 4, 2).
  5. **The loop's own plugin**, once its id has M, updated now or earlier: `common.record_plugin_root(state,
     candidate)`, the hook's rule moved there, rewrites `plugin_root` from its `installPath` when that is strictly
     inside the plugins directory, of a higher manifest version, and holds `loop/improve.py`.
  6. **End**, when every id has M, or there is none, as for N1's `foreign` and none kinds, an unusable name or no Claude
     marketplace that is the configured one: `delivery.done`, and `delivery.upgraded` `{"at", "plugins": {"<id>":
     "<version read>"}}`, one `at` for every item that ends here, or null without an id; each item still `merged`
     becomes `done`, `shipped`, with `shipped_at` (W1) and, as `detail`, the step's lines for it joined by `; `: the
     ending's line or the restart line, and the line for each `project` or `local` install of R's entries (blocker 9).
     So an end that comes before `improve ship` cleans up leaves the item holding its ref and entry at its head
     (`state.owns`) until it does, and no listing makes a second item of them (round 3, 1). **While the item holds them,
     `improve` prints `#<id>: <detail>`** after the items, and the `improve ship` that cleans up ends that branch's line
     with the same text, so a line that leaves work to the user outlives the next `--auto` (round 4, 1). A `foreign`
     item gets `shipped_at` as one of the none kind does, since its fix is merged; a later session's reviewer tells
     whether it ran with it (`after_fix`). Else `upgrade-failed`, pending. For a version already used, the way out is a
     higher one: ship gives R's next fix one when it rebases it, and its merge commit, the newest, ends the older items
     too; or the user raises it and moves the entry, which step 4 then installs.

  A `merged` item's reason follows each step (`marketplace-not-updated` when not pinned yet, held or unreadable;
  `marketplace-protected`; `upgrade-failed`), with the line as `detail`. An unattended run puts its lines in
  `last_run.ship`, except for a delivery it ends while the item holds its ref and entry, which `improve` prints from
  `detail` (step 6). **Exit code** (round 4, 1 to 3). `improve ship` exits 1 only when an act it tried for a delivery
  failed: a fetch, a pin (the marketplace checkout can't take it, `marketplace_problem`, as today, or its push failed),
  a `claude` command (the not-updated line), N6's fast-forward, or the record (N3). A reading is no act: a delivery that
  waits for the user (a protected or unreadable rule and any answer but `y`, an entry or a checkout to move, a recheck
  that names another commit, a version used before), for a hold (Release 5's N9) or for a later run exits 0, and its
  line names the next step.
- **N6. A checkout Claude loads is offered an update, never forced** (P10, O83): the `folder` kind's checkout, or the
  configured marketplace checkout when it is Claude's folder for that marketplace (N5 step 4). A `folder` delivery ends
  once the checkout's `HEAD` contains M; until then the item is `merged`, `folder-not-updated`. The marketplace checkout
  is `folder-not-updated` only while its `HEAD` lacks the fetched `origin/main`, and its delivery goes on at step 4 in
  the next run. After the run lock is released, `improve ship` at a terminal asks about each, checks again, and runs
  `git fetch origin` and `git merge --ff-only --no-overwrite-ignore <commit>`, the commit being M or the marketplace's
  fetched `origin/main`, with the user's configuration, only when `HEAD` is the default branch and `git status
  --porcelain --untracked-files=no` is empty; else it says why and changes nothing. With that option git refuses to
  overwrite an untracked or an ignored file; without it, an ignored one is overwritten (round 3, 3). Such a refusal, a
  branch that has diverged, or a git that lacks the option fails the merge, and the line gives git's message. After a
  fast-forward of the marketplace checkout, a line says to run `improve ship` again, which updates the plugin (round 4,
  note 3). `improve show` prints the same two commands, since `git pull` rejects the option.
- **N17. `status.json`'s `upgrades`**, always empty until now, is what the mod's upgrade row (Release 8's R8-7, R8-13)
  and the hook's line (N13) read, because a shipped item is no longer in `items`. `state.status_document` works it out
  from the items at each write, and nothing else stores it: the items whose `delivery.upgraded` names the same id,
  version and `at`, at most 7 days old, make one entry `{"plugin": "<id>", "version", "improvements", "at", "items"}`,
  with `items` their ids in order and `improvements` how many. An `upgraded` of another shape, or an id or version that
  fails N1's patterns, makes none, and nor does a `folder` delivery, which installs no version. `at` is taken after the
  versions are read, so a session that started before the update always started before `at`.

### Installed files after a plugin update

Claude Code has no hook event for a plugin's install or update. Its [hooks
reference](https://code.claude.com/docs/en/hooks#hook-lifecycle), read on 2026-12-31, lists none: `Setup` runs only with
`--init-only`, `--init` or `--maintenance`. Its [plugin
guide](https://code.claude.com/docs/en/plugins/components#install-dependencies-into-the-data-directory) uses
`SessionStart` for work to repeat after an update. So the `SessionStart` hook does this work: the first session after an
update runs the new version's copy, while [a session already open keeps the old
one](https://code.claude.com/docs/en/plugins/loading#updates-during-a-running-session).

| File | Holds | After a plugin update |
| --- | --- | --- |
| `plugin_root` | The plugin's folder | The hook names the new one, as today, or N5 step 5 does |
| `~/.local/bin/improve`, the launcher | One `sh` command that runs `loop/improve.py` under `plugin_root` with the Python that `python` names. Its text depends only on the state directory | Kept: its text hasn't changed (O98) |
| `improvement-loop.service` and `.timer`, the units | The launcher's path, the schedule, and `PATH`, `XDG_STATE_HOME`, `GH_CONFIG_DIR` and `XDG_CONFIG_HOME` as the shell that wrote them had them | Never written; a notice when their format is behind (N16) |
| `python`, `claude_dir` | One path each, from the installer's run | Kept: a path has no format to fall behind |
| `config.toml`, `state.json` | Settings and items | `state.load` migrates them, as today |

The launcher's text is the same in every version from 0.2.77 to 0.16.0. The units' text changed once, in 0.8.0, which
added the lines for `GH_CONFIG_DIR` and `XDG_CONFIG_HOME`. For a user who sets either one, a review started by units
from 0.5.0 to 0.7.x doesn't know the folder, so it isn't denied the credentials there
(`worker.configured_credential_paths`). Neither `improve` nor the hook says so today.

- **N14. Which copy acts.** After recording `plugin_root`, the hook shows N16's line only when `plugin_root` names the
  hook's own folder (`os.path.samefile`). So a session of an older version shows none once a newer one is recorded, and
  nor does a checkout loaded with `--plugin-dir` that isn't recorded. The hook doesn't ask whether the version just
  changed, so the line also comes after N5 step 5. It follows today's checks: with no `config.toml`, or in a review's
  own session, the hook does nothing, and under Python 3.8 to 3.10 it only says that the loop needs 3.11. It runs in
  `attempt` or can't raise, so the hook still exits 0 with its other lines.
- **N16. The units get a notice, never a rewrite** (O87). The timer file's first line becomes `# improvement-loop unit
  format 2`, from `timer.UNIT_FORMAT`. It covers both files, and is in the timer file because `write_units` writes that
  one last. A release raises the number when it changes either file's text or the variables they hold. The units are
  behind when the service file exists and the timer file's first line, read up to 200 bytes, isn't that comment with a
  whole number of at least `UNIT_FORMAT`. **Units with no number count as behind**, since those from before 0.8.0 can't
  be told from later ones: a missing variable line can also mean that the variable wasn't set. So everyone who has the
  timer gets the notice after this release, until they run the command once. A higher number isn't behind.

  `timer.old_units_text(state, hook)` gives the line (N13) to the hook, beside `no_timer_text`, and to `improve`
  (`listing.warning_lines`), until the units are replaced or the timer is turned off. The command is `improve timer on`,
  unchanged: it shows both files and the consent text, asks `Install the timer? [y/N]`, and on `y` writes both, reloads
  and enables. Any other answer leaves the old units running. A number is needed here because a comparison can't work:
  the values differ between shells, and without them 0.8.0's change can't be seen.

**Left for the release that changes the launcher's text** (O98), which builds O87's rewrite with that change. The hook
of the recorded copy (N14) replaces only a regular file, not a link, whose bytes equal an earlier version's text filled
in for this state directory, by a rename that keeps the file's mode and takes no state lock; any other file stays. The
old launcher runs the new code until the next session start, and wherever the rewrite can't happen, so that release's
`loop/improve.py` must work when started by every earlier text. A repo's settings that set `XDG_STATE_HOME` for the hook
change the expected text, so nothing matches.

## Part B: clones

- **N7. `clone_to`** is a string in `config.toml`, set by `install.py --clone-to DIR`: an existing directory, resolved,
  owned by the user and not writable by others, checked again at each clone. Group-writable is accepted: on many Linux
  systems every folder a user makes is. With a marketplace configured, `describe_install` lists the plugins installed
  from it (N1's match) whose entry's GitHub source has no checkout among the repos found, and after the install's yes
  clones and adds each by N8. A failed clone is printed and the install goes on; the installer then exits 1.
- **N8. One clone path**, `clones.clone(owner, name, clone_to)`, for N7 and `improve repos add <owner>/<name>` or
  `https://github.com/<owner>/<name>[.git]`. `owner` and `name` match `[A-Za-z0-9._-]{1,100}` and aren't `.` or `..`.
  The target `<clone_to>/<name>` must pass K1's name rules (`install.REPO_NAME`) and not exist as a file, link or
  directory. Then `git clone --template= --no-recurse-submodules -- https://github.com/<owner>/<name>.git <target>` with
  `common.HARDENING` and `-c protocol.allow=never -c protocol.https.allow=always -c protocol.ssh.allow=always`. The loop
  always passes the `https` URL; `ssh` is allowed so that a user's own `insteadOf` rewrite to ssh works (O68). It needs
  no `gh`; a user whose git can't reach that URL is told to clone it and add the path. On failure git removes what it
  made; a killed clone's leftovers make the target exist next time. Then `add_repo`'s checks and write on the target,
  with no second question; a refusal there leaves the clone and names it. The loop deletes nothing.

## Part C: marketplace changes

- **N9. When it compares.** `improve ship` now fetches the configured marketplace at its start, every time. After each
  successful fetch (that one, the start of `ship_unattended` when a `pr` repo is configured, and N5 step 1), under the
  run lock, `catalog.compare` reads the catalog at the fetched `origin/main`, whatever the checkout has checked out or
  uncommitted. It takes each entry with a usable name (N1) and its source: the GitHub repo that `source.url` normalizes
  to, or null for one the loop can't use, such as another host or a relative path. A name new to `seen` with a null
  source is only counted in the log. A catalog whose `plugins` isn't a list can't be read. When `catalog.origin` isn't
  the marketplace's origin (normalized, else as written), as at the first run or after `install.py --marketplace` names
  another, `seen` is filled, `origin` set, and no question made. Questions, closings and `seen` share one lock hold. A
  failed fetch or read changes nothing in `catalog`, and fails `improve ship` only when a repo held for it (N11) had
  something to ship.
- **N10. What each change makes.** A loop question is an item with `kind` `question`, `repo` null and `question`
  `{"text", "choices": null, "origin": "loop", "answered": false, "change", "plugin", "source"}`. A change that
  concerns no configured repo makes none, and `seen` follows it at once.

  | Change of an entry name | Question, made when | `seen` | Closes (`done`) when |
  | --- | --- | --- | --- |
  | Added: not in `seen` | it isn't in `catalog.declined` and no configured repo's origin is its source | Takes it at once | A configured repo has its source, or the name leaves |
  | Removed: in `seen`, and no entry has the name now | a configured repo's origin is its `seen` source | Drops it at once | That repo is removed, or the name returns |
  | Moved: in `seen`, and another source now, null included (round 2, 3) | a configured repo's origin is its `seen` source | Kept until confirmed | The source is `seen`'s again, or that repo is removed (`seen` then takes the new one) |

  A question is about one change, the `source` it names. When a name's current source differs from its open moved
  question's, that question closes and a new one, with a new id, is made (blocker 6). `improve dismiss <id>` of an
  open loop question: added, the name joins `declined`; removed, nothing more; moved, `seen` takes the question's
  `source`, so the hold lifts only while that is current. Dismissing a closed question, or `improve clear` removing an
  open one, changes nothing in `catalog`, so the next compare asks again.
- **N11. The move hold** is check 6 of `improve.authorized`, for every act, the loop's or `by="you"` (blocker 5). R is
  held when a name whose `seen` source is R's origin has another source, null included, in this run's compare. A null
  never equals an origin. When a marketplace is configured, `seen` names R's origin and the run has no compare, because
  the fetch or the catalog read failed, R is held too, except for the user's own ship on the push path, which never
  needed the marketplace: that one is held only while a moved question about R is open. `improve ship` also skips a held
  repo before fetching it, as Release 5's N9 does in a hold window. For the new acts `pin` and `update` by the loop,
  check 4 is "the item there, not dismissed, its delivery pending at M" and check 5 "M an ancestor of
  `refs/remotes/origin/<default>`".
- **N12. Untrusted names.** Question text holds only usable names (N1) and GitHub sources, through `sanitize`.

## The exact text

- **N13.** The build may only rewrap these lines. `<x>` are values; `sha12` is the first 12 hex digits; each path is
  sanitized, and shell-quoted (`shlex.quote`) inside a command.
  - `describe_install`, with a marketplace, adds `With gh signed in, once a fix to a plugin you control has merged on
    GitHub, the loop may point its marketplace entry at the merge, pushing to the marketplace's main, and update the
    installed plugin, then asks you to restart sessions.`; with `--clone-to`, `Clones into <dir>: <owner>/<name>, ...`
    (or `none`). `--clone-to` help: `directory for clones of plugins that have no checkout here (optional)`. Release 5's
    `repos set --ship pr` text, in a plugin repo, adds before its last sentence `After you merge one of its fixes, the
    timer may also point the marketplace entry at the merge, pushing to the marketplace's main, and update the plugin
    installed on this computer.`, and that last sentence there becomes `The loop starts no push or plugin update during
    the repo's hold windows, while the loop is paused or the timer is off, or once you set the repo back to prepare; one
    push, pull request or update that had already been cleared to start may still finish.` (round 4, note 2).
  - The timer's consent (`timer.CONSENT`, Release 5's Exact text) ends: `Nothing is pushed until you run improve ship,
    except in a repo you set to pr with improve repos set: there the timer may push a fix you asked for with improve fix
    and open its pull request, after a separate review by Claude that also uses your tokens, and after you merge a fix
    to a plugin there, it may point the marketplace entry at the merge, pushing to the marketplace's main, refresh
    Claude Code's copy of that marketplace and update the plugin installed on this computer.` `improve timer on` and
    `loop/install.py` print it through `timer.consent_text`, the setup skill shows it in its step 2, and
    `docs/improvement-loop.md` copies it; `CONSENT_MACOS` stays as it is, since `pr` needs the timer. Release 5's Part E
    sentence for `merge` keeps this clause.
  - Delivered: `updated <id> to <version>; restart Claude Code sessions to use it`. Not updated: `<id> isn't updated
    (<code>); run claude plugin marketplace update <market> and claude plugin update <id> --scope user, then improve
    ship`, without `claude plugin marketplace update <market> and` when that market is the configured checkout (N5 step
    4). That checkout without the pin yet: `<id> isn't updated: Claude Code reads the marketplace from your checkout
    <path>, which the loop doesn't refresh; run improve ship in a terminal to fast-forward it, or bring it up to date
    yourself`. Version used before: `<id> is still at <version>, which an earlier commit of <repo> had too, so Claude
    Code keeps the files it has and the merged fix may be missing. The next fix improve ship merges there gets a higher
    version. Or raise the version on <branch> yourself, point the marketplace entry at that commit and run improve
    ship`. Lists: `merged; Claude Code's plugin list can't be read (<why>), so the loop updated no installed plugin; if
    you installed <name>, run claude plugin marketplace update, unless Claude Code reads that marketplace from <path>,
    which the command may replace, then claude plugin update <name>` (round 4, note 4); without the configured
    marketplace in them, the same with `merged; Claude Code doesn't list the marketplace <path>, so ...`. An unusable
    name: `<repo>'s plugin or its marketplace has a name the loop doesn't pass to claude; update that plugin yourself`.
    Recheck: `<id> isn't updated: the marketplace Claude Code reads names <source> at <sha12>, not a merged commit of
    <repo> from <sha12 of M> on; check its entry`. Own plugin: `<id> isn't updated: <sha12> has no improvement loop, so
    the update would remove it; point the entry at a commit that has loop/improve.py`. Other scopes: `<id> is also
    installed for <path>; run claude plugin update <id> --scope <scope> there`.
  - Foreign: `merged; <id> comes from the marketplace <market>, which the loop doesn't change; its owner must point it
    at <sha12>`. Protected: `merged; <owner>/<name>'s main has rules a direct push would bypass, so the loop didn't pin
    it; point the entry at <sha12> through a pull request; the loop sees it at its next run`. Unreadable: `merged; the
    loop couldn't read <what> (<why>), so it didn't pin <sha12>; it tries again at the next run`; for the rules,
    `merged; the loop couldn't read the rules of <owner>/<name>'s main (<why>), so it didn't pin <sha12>: run improve
    ship in a terminal, which asks before it pushes the pin; or run gh auth login with an account that can read them, or
    point the entry at <sha12> yourself, then run improve ship`, `<why>` being `gh isn't on PATH`, `gh isn't signed in
    to github.com` or gh's own message. The question (O97): `The loop couldn't read the rules of <owner>/<name>'s main
    (<why>). Point <repo>'s entry at <sha12> by a push straight to that main anyway? [y/N] `; any other answer: `not
    pushed; the next improve ship asks again if it still can't read them`. Push refused: `merged; the push of the pin
    failed (<why>); if you can't push to <marketplace>, ask its owner to point the entry at <sha12>; the loop looks
    again at its next run`. An entry that can't move: `merged; the marketplace entry of <name> is at <its sha, or no
    commit>, which the loop can't move to <sha12>; point it there yourself, then run improve ship`. No item: `; no item
    records this merge, so the loop pins nothing for it: point the marketplace entry at <sha12> yourself`. Bypass: `a
    marketplace push to <owner>/<name> bypassed a rule, or the loop stopped before it could tell; it pins nothing more
    there until you run install.py --marketplace <path>`.
  - N6: `Update <path> to the merged fix of #<id>? It runs git merge --ff-only --no-overwrite-ignore there. [y/N] `;
    `<path> isn't on <branch>; switch to it, then run improve ship again to use the fix`; `<path> has uncommitted
    changes; commit or stash them, then run improve ship again to use the fix`; a failed merge: `<path> wasn't
    fast-forwarded (<git's message>); bring it up to date with origin yourself to use the fix`; after a fast-forward of
    the marketplace checkout: `fast-forwarded <path>; run improve ship again to update <id> from it`; `show`: `to use
    it: git -C <path> fetch origin, then git -C <path> merge --ff-only --no-overwrite-ignore origin/<branch>`.
  - N8: `The loop will clone github.com/<owner>/<name> into <target>, then may change it. Nothing leaves this computer
    until you run improve ship.` then `Clone and add <name>?`. Refusals, exit 2: `no clone_to is configured; run
    install.py --clone-to DIR, or clone it yourself and run improve repos add <path>`, `<target> already exists; if it
    is your clone, run improve repos add <target>`, `not a GitHub repository: <text>`, `<dir> can be written by other
    users; choose another with install.py --clone-to`. A failed clone, exit 1: `couldn't clone <owner>/<name> (<git's
    message>); clone it yourself, then run improve repos add <path>`. After the clone: `cloned into <target>, but it
    can't be added: <why>`.
  - N10: added `The marketplace lists <plugin> (github.com/<owner>/<name>), which the loop doesn't change. To add it:
    improve repos add <owner>/<name>. If you don't want it: improve dismiss <id>, and it isn't asked again.`; removed
    `<plugin> left the marketplace, so the loop no longer updates its entry. To stop changing <repo> too: improve repos
    remove <path>. To keep it: improve dismiss <id>.`; moved `The marketplace now points <plugin> at
    github.com/<owner>/<name>, so the loop ships nothing more to <repo>. To ship to it anyway: improve dismiss <id>. To
    stop: improve repos remove <path>.`, with `at a source the loop can't use` for a null source. N11: `<repo>: the
    marketplace moved <plugin>; nothing pushed, merged or pinned there until you answer #<id>`, or `<repo>: the
    marketplace can't be read (<why>); nothing pushed, merged or pinned there`.
  - `SessionStart` hook, from `status.json`: `<id> was updated to <version> by <HH:MM> UTC; sessions started before then
    may run the old version` for each entry of `upgrades` whose `at` is under 24 hours old (N17), and `delivery isn't
    finished for <n> merged fixes - run improve` for its `merged` items. `improve` and `improve ship`, when
    `plugin_root` holds `.orphaned_at`: `the loop runs from <path>, an old version that Claude Code deletes after 14
    days; start a Claude Code session to switch to the installed version. If this line stays, ask Claude to set up the
    improvement loop again; if the installed version has no improvement loop, install one that has it first`. An
    ordinary update marks the old folder too, until a session starts, so the line names that step first. It stays also
    for an installed version that is older but has the loop, or that lies outside the plugins directory: the hook
    doesn't record those.
  - N16, in the hook: `the timer's files are from an older version of the loop - run improve timer on to see the new
    ones and replace them`; in `improve`: `The timer's files are from an older version of the loop: run improve timer on
    to see the new ones and replace them.`
  - Help: `improve repos add <path>|<owner>/<name>`, `Let the loop change the repo at <path>, or clone a GitHub repo
    into clone_to first. Asks first.`; `SHIP_HELP` step 7 becomes `Delete the branch on origin. At the end of the run,
    if you configured a marketplace, point its entry at each plugin repo's newest merge commit, update the installed
    plugin and say to restart sessions.`; the first sentence of its paragraph on the marketplace becomes `If you
    configured a marketplace, ship checks before each pin that its checkout is on main with nothing uncommitted or
    unpushed, and else leaves the pin for a later run.`; its exit codes 0 and 1 become `0  Each branch was pushed,
    merged or left for you to merge, or none was ready, and each merged fix was delivered or waits for you, a hold or a
    later run, with a line that says what comes next.` and `1  A branch failed or was blocked, a default branch can't
    be told, or a fetch, pin, claude command or fast-forward for a merged fix failed, as when the marketplace can't
    take a bump.` (round 4, 3). The guide's exit codes say the same, and the guide says the rest.

## State and migration

No migration; `schema` stays 1. `state.json` gains `catalog.origin` and `catalog.bypassed`; items gain `delivery.done`,
an object in `delivery.upgraded`, and loop questions. `folder-not-updated` is the one new reason; `upgrade-failed`
reads `merged; the installed plugin isn't updated yet`. `status.json`'s `upgrades` gets entries (N17); `config.toml`
gains `clone_to`; the timer file gains its first line once the user runs `improve timer on` or `install.py --timer`.
**Rollback** to 0.15.0 keeps the keys and lists loop questions as questions `dismiss` closes; it doesn't pin a pending
merge, so the user points the entry at the commit `improve show` gives.

## Crash and failure recovery

Every step records before the next starts; the state lock makes each record whole.

| After | What is recorded | Next run |
| --- | --- | --- |
| The merge, before `shiplog.merged` | Nothing; entry, ref and branch kept | `ship_published` finds the merged pull request; `finish_merged` again (today) |
| `shiplog.merged`, before the cleanup | `merged`, or `waiting` with a later commit; delivery pending | The same; `shiplog.merged` leaves the delivery as it is |
| The cleanup | Entry and ref gone | N5 |
| `catalog.bypassed` pending, before or after the push | The flag | Pins to that origin refused until `install.py --marketplace` (fail-safe) |
| The pin pushed, flag removed | The entry at M | Step 3 finds it pinned |
| Refresh or update | Claude's own files | Step 4 reads the version first, so it ends without updating; when an earlier commit had V too, the line for a version used before stays until a higher one |
| `plugin_root` rewritten, before step 6 | `plugin_root` | Step 5 changes nothing; step 6 |
| An N6 merge | The checkout's git | The ancestry check |
| The service file written by `improve timer on`, before the timer file | A timer file with the old number or none | Behind, so the notice stays (N16) |
| A killed clone, or one before `config.toml` | What git left at the target | `repos add <url>`: `<target> already exists`; `repos add <path>` adds a whole one |

## Security and who controls what

| Value | Set by | Must never happen |
| --- | --- | --- |
| Marketplace names, sources, `sha`s and rules | The marketplace's owner, GitHub | Because of them: a plugin added, a repo cloned, a pin pushed past a readable rule, or past rules the loop couldn't read without the user's yes at a terminal, or a commit installed that isn't on R's default branch from M on; unchecked text printed (N2, N5 step 4, N10, N12) |
| Claude's plugin lists, its marketplace clone and command output | Claude Code | An id or version used that fails N1's patterns; another plugin updated; a declared command accepted (N4); a refresh run over the configured checkout (N5 step 4) |
| `plugin_root` | The hook and N5 | A path outside the plugins directory, a lower version, or one without the loop (N5 steps 4, 5) |
| The units | The user's yes | Written by the hook or by `improve` without a yes (N16) |
| Clone targets | The user, `clone_to` | A path deleted; a target in a directory others can write; a source given to the loop that isn't an `https` GitHub URL or `<owner>/<name>`; a transport other than `https` or `ssh` (N7, N8) |

An upgrade installs only a commit from M on of R's fetched default branch, named by Claude's catalog after the refresh,
which `plugin update` doesn't fetch again; that branch takes merges by the user, GitHub's rules or the loop's gates.

**Files.** A: new `loop/delivery.py`; `improve.py` (`record_merged`, `finish_merged`, `ship_all`, `publish_marketplace`,
`authorized`, `ship_unattended`), `cli.py`, `shiplog.py`, `state.py`, `common.py`, `listing.py`, `install.py`,
`timer.py` (`CONSENT`), `claude/skills/improvement-loop-setup/SKILL.md` (the timer's text in its step 2),
`hooks/hook_start.py` (its docstring adds the unit files it reads), `docs/hooks.md`,
`tests/loop_acceptance_support/timer_fixtures.py` (the timer file's exact text), and the tests that pin the timer's
consent: `tests/test_loop_timer_acceptance.py`, `tests/test_loop_claude_directory_acceptance.py` and
`tests/test_loop_acceptance.py`. In `docs/improvement-loop.md`, A replaces the rule that a release note announces a unit
change and the claim that the service sets only two variables, copies the timer's consent, and adds to Troubleshooting
what to do once `plugin_root`'s folder is gone. B: new `loop/clones.py`; `install.py`, `commands.py`, `config.py`. C:
new `loop/catalog.py`; `improve.py`, `commands.py` (`dismiss_item`). Each: `docs/improvement-loop.md`, `README.md`,
manifests, tests, roadmap.

## Acceptance

All offline, with a fake `claude` through `IMPROVEMENT_LOOP_CLAUDE`, a fake `gh` on `PATH` and local bare repositories.
Each "Blocker n" case fails on a build without that correction.

| # | Case and observable result | Rules |
| --- | --- | --- |
| R6-A1 | Each row of N1's table: state and reason. A list that isn't JSON, a record without `scope`, no `claude` on `PATH`: the pin made; `--auto` leaves it pending, and its next run with a good list ends it; `improve ship` ends it `done`, `shipped`, with the line. A marketplace added as `owner/name` (`repo`, no `url`): matched. None that matches: the line, `done`. An ordinary repo: no `claude` call. An entry named `--accept-command` or a marketplace named `-y`: no `claude plugin` call names it, its line printed. An installed version `997c49dddc51`: updated. Blocker 10: two Claude marketplaces whose `url`s don't normalize and differ from the origin: neither is the configured one | N1 |
| R6-A2 | Allowed answers: pinned, every `gh api` call with `--hostname github.com`. A push the remote refuses: pending with the owner's line, `improve ship` exits 1, and once the entry includes M, upgraded and `done`. Blocker 4: page 1 with 100 `deletion` rules, page 2 with one `pull_request`: no push, `marketplace-protected`, exit 0; an unknown type or classic `required_status_checks`: the same. Blocker 1: `gh` exits 1, then protection unreadable: no push, `marketplace-not-updated`, pending, and the next run with allowed answers pins and upgrades; `marketplace-protected`, then the rule removed: the next run pins. A push reply with `Bypassed rule violations`, or a kill after `pending` is saved and before or during the push: `state.json` holds it, and the next pin is refused until `install.py --marketplace` | N2 |
| R6-A3 | A merge, then pin and upgrade in the same `improve ship`: the fake `claude` gets exactly the marketplace update, then `update <id> --scope user --json`, from the state directory, never `-y` or `--accept-command`; `done`, `shipped`, `shipped_at`, ship's line. The same after `improve ship <id>`, which leaves another repo's pending delivery as it is. Two fixes of one plugin in a run: one of each command | N3 to N5 |
| R6-A4 | Update `failed`, a lower version, exit 1, a timeout, over 1 MiB: `upgrade-failed` with the not-updated line, `improve ship` exits 1; the next run updates and ends. An id with control characters: nothing of it printed | N4, N5 |
| R6-A5 | Blocker 2: after `marketplace-protected`, the entry moved to include M by a commit pushed to the marketplace's bare remote only; in a run with nothing published or ready, `improve ship` and the unattended step of a `pr` repo each fetch it, push no pin and upgrade | N5 step 1 |
| R6-A6 | Blocker 3: after the pin, Claude's marketplace clone names for the id another repo at a higher version; R at a commit not on R's origin default branch; R at an ancestor of M; and the right entry while a move question is open: `plugin update` never runs; `upgrade-failed` or the hold line, and `improve ship` exits 0 | N5 step 4, N11 |
| R6-A7 | The loop's own plugin: `plugin_root` names the new `installPath`; not when it is outside the plugins directory, lower, or lacks `loop/improve.py`. Its entry at a commit without `loop/improve.py`, as on `main`: no `plugin update`, the own-plugin line. The user's own update to such a version marks `plugin_root`'s folder `.orphaned_at`: `improve` and `improve ship` print the orphan line, after a session start too, since that version has no loop hook. The user's own update to a version with the loop: the same line until its hook runs, then none. The id already at V, by the user's update or a kill before step 5: `plugin_root` still rewritten | N5, N13 |
| R6-A8 | Blocker 8: a merge with a later local commit: the item `waiting`, `commit-changed` at the new head; the same run pins and upgrades, sets `delivery.done`, and the item stays `waiting` | N3 |
| R6-A9 | Blocker 9: only a `project` install, its `projectPath` holding a space and a control character: the same run prints the scope line, quoted and sanitized; the item `done`, `shipped` | N5, N13 |
| R6-A10 | A crash injected after each row of the recovery table: the next run ends as that row says, with no second pin or update once the version is reached. `shiplog.merged` failing: entry, ref and branch kept, N3's line. A hold that starts after the merge: recorded, no pin and no deletion, entry and ref kept; the next ship does both | Recovery, N3 |
| R6-A11 | Paused, timer off, or `prepare`: `review --auto` runs no `claude plugin` command and pins nothing; `improve ship` does both. In a hold: no pin from either. A `pr` repo's pull request merged on GitHub: the next `--auto` pins and upgrades, also at the day's start limit, and leaves the entry for `improve ship` | N5, N11 |
| R6-A12 | Blocker 10: a marketplace whose origin is a local bare repository: pinned and upgraded, no `gh api` call | N2 |
| R6-A13 | Folder: at a terminal `y` fast-forwards; off the default branch, with an uncommitted change, and `n`: the line, no change, exit 0; once `HEAD` contains M, `done`; `show` prints the two commands. Round 3, 3: an ignored file, and an untracked one, at a path that M adds, and a local commit that M lacks: `y` leaves the checkout as it was, with the failed-merge line and git's message, exit 1. A skill repo that no `<claude dir>/skills/` entry resolves into: none, `done` | N1, N6 |
| R6-A14 | Blocker 7: `repos add owner/name` with `clone_to`: cloned from the fake GitHub URL to `<clone_to>/name` and added. No `clone_to`, an existing target, `../x`, `a/b/c`, `http://`: each refusal, exit 2, nothing made. `clone_to` made writable by others after the install: refused; group-writable: accepted. A failing clone: no target, the line that names `repos add <path>`. The user's git configuration rewrites `https://github.com/` to `ssh://`, with a fake `ssh` that serves a local bare repository: cloned and added. Rewritten to `ext::`, `file://`, `git://` or `http://`: git refuses the transport, no target, and the `ext::` command never runs. Content `add_repo` refuses: the clone kept and named. `install.py --clone-to` with an installed plugin lacking a checkout: listed, cloned after yes, added; a failing clone: the install goes on, exit 1 | N7, N8 |
| R6-A15 | First comparison: `seen` filled, no question. Added, removed and moved, each pushed to the bare remote only: one question each at the next `improve ship` with nothing to ship; a declined name never again; configuring the added repo closes it; loop questions absent from the issues file; a new entry named `a\nb` or with a non-GitHub source left out. Round 2, 3: an entry in `seen` moved to a GitLab URL, and one to `./plugins/x`: a moved question each, no removed one, nothing shipped to its repo by `improve ship` or `--auto` until `dismiss`. A catalog whose `plugins` is an object: `seen` unchanged, no question | N9 to N12 |
| R6-A16 | Blocker 6: A to B, then B to C: the B question `done`, a new C question; `dismiss` of the B id: still held; `dismiss` of the C id: the next ship ships. `improve clear` of an open moved question: the next compare asks again, still held | N10 |
| R6-A17 | Blocker 5: moved and open: `improve ship` pushes nothing to R; an unattended `pr` run pushes and opens nothing there, with the line in `last_run.ship`; a marketplace fetch that fails: the same for repos in `seen`, while other repos ship. Without a `gh` login, that fetch failing or the marketplace checkout dirty or off `main`: the fix is pushed, as today; with a moved question open, it isn't. Part E, once built, adds its merge to this row | N11 |
| R6-A18 | The hook prints each N13 line, and not an upgrade 25 hours old; `describe_install` and `repos set` print theirs, the plugin sentence before the hold sentence. `improve timer on`, and the installer's screen with the timer, with a repo set to `pr` and with none: the timer's consent is N13's to the byte; on macOS, faked, `CONSENT_MACOS` as it was; the setup skill's step 2 and `docs/improvement-loop.md` hold N13's text | N13 |
| R6-A19 | **Update from an older installed version.** Given what 0.7.0 wrote, as literal text: the launcher, both units with another `PATH`, `python`, and `plugin_root` naming its folder, which still exists. When the candidate, installed beside it, runs its registered hook. Then, each with its own failure message: exit 0 and empty stderr; `plugin_root` names the candidate; both units are unchanged to the byte; the message holds N16's line once; the launcher runs the candidate, whose list holds N16's line; `improve timer on` answered `n` changes neither unit and the line stays; answered `y`, both units are the candidate's, the first line has its number, and the hook and `improve` no longer print the line | N14, N16 |
| R6-A21 | The units, for the hook and `improve`: the line for no number, 1, `x`, the number on the second line, and no timer file beside a service file; no line for 2, 3, another `PATH` alone, and no units. A hook of a version whose folder `plugin_root` doesn't name: no line. No case writes a unit. `systemd-analyze verify` accepts the new timer file | N14, N16 |
| R6-A22 | No `config.toml`, or `IMPROVEMENT_LOOP_WORKER=1`, with old units: no output, nothing written. An interpreter reported as 3.10: only today's Python line, nothing written. `hook_start.py` parses as Python 3.8 | N14 |
| R6-A23 | `status.json`'s `upgrades`. Items 5 and 7 upgraded in one step: one entry with every key of N17, `improvements` 2, `items` `[5, 7]`, `at` not before the update ended, and the hook's line. Two ids of one repo: an entry each. A second upgrade later: its own entry. R6-A8's `waiting` item: counted. The version already reached by the user's own update: an entry. No entry for an upgrade 8 days old, no `user` install, a `folder` or `foreign` delivery, or an `upgraded` that is `true` or holds a bad id or version, and the file is still written | N5, N17 |
| R6-A24 | Round 2, 1: a pull request merged on GitHub with a later local commit. `--auto` twice: the item `waiting`, `commit-changed` at the new head, one pin, one update, `delivery.done`. Then `improve ship`: the origin branch deleted, ref and entry kept, the item as it was. Then `--auto`: nothing changes. The same without a later commit: `done`, `shipped` after the first `--auto`; `improve ship` then cleans up, exit 0, no recording failure, the entry gone, still one pin | N3, N5 |
| R6-A25 | Round 2, 2: two fixes pushed at 0.4.3 from one base. The first merged and delivered, then the second: `up_to_date` from the fake `claude`, `upgrade-failed`, the line for a version used before, exit 0. A third fix merged at 0.4.4: one update, both items `done`. The same after the version is raised and the entry moved by hand. Both merged before the first delivery: one update, both `done`, no line | N5 steps 4, 6 |
| R6-A26 | No `gh` on `PATH`, `gh` signed out, `gh api` answering 403 or 404 for the marketplace only, each with a merge recorded earlier and off a terminal: no push to the marketplace, the rules line with its `<why>`, pending. The entry then moved by a plain git push, `gh` still missing: upgraded, `done`. O97, the 403 case at a terminal: the question with its `<why>`, asked with the run lock free; `n`: no push, pending, the no line, exit 0, and the next `improve ship` asks again; `y`, also with no `gh` on `PATH`: pinned by git, upgraded, `done`; `y` while the next reading is protected, or with the run lock taken meanwhile: no push, pending. In a hold window: no question, the hold's line. `--auto` then: no question, no push, the rules line in `last_run.ship`. `improve ship` of a new fix without `gh`: pushed, `pushed`, no delivery and no line about one. `--auto` without `gh`: nothing settled, Release 5's line | N2, N5, N13 |
| R6-A27 | An entry with no `sha`, one that R doesn't have, and one on an unrelated branch: nothing pinned, no traceback, the entry's line, pending, exit 0; moved to M by hand: `done`. R's `origin/HEAD` naming a deleted branch: pending with that line, and other repos are delivered | N5 steps 1, 3 |
| R6-A28 | Round 3, 1, and round 4, 1: a `pr` repo whose plugin is installed from another Claude marketplace, its pull request merged on GitHub. `--auto`: `done`, `shipped`, `shipped_at` set, the foreign line as `detail`, ref and entry kept, no `last_run.ship` line for it; `improve` prints `#<id>:` and the foreign line. Then `improve`, then `--auto`: still one item for the branch, nothing recorded again, and `improve` still prints that line. Then `improve ship`: the origin branch, the ref and the entry gone, its line ends with the foreign line, exit 0, and `improve` no longer prints it. The same for a `project` install's scope line after an update, an unusable name, and Claude's marketplace list without the configured one. A hold after that `--auto`: `improve ship` prints the hold's line, exit 0, and `improve` still prints the foreign line. A delivery that `improve ship` left pending after its cleanup, as with a failed marketplace fetch, then ended by `--auto` as foreign: the line in `last_run.ship` | N1, N5 |
| R6-A29 | Round 3, 2: the configured checkout is Claude's clone of the marketplace, and the pin is already on its origin: with an uncommitted change, with an unpushed commit, clean, reached through a link, and as a worktree of that clone. Each: no `marketplace update` call, the checkout unchanged, `folder-not-updated` with the checkout's line, no line that names `marketplace update`, `improve ship` exits 0. At a terminal `y`: the clean one fast-forwarded, the line to run `improve ship` again, and the next run updates the plugin, `done`; the uncommitted change: its line, exit 0; the unpushed commit: the failed-merge line, exit 1. Round 4, 2: the clean clone already at the fetched `origin/main`, with the entry pinned by hand to a commit of R after M that isn't on R's default branch, and, for the loop's own plugin, to a commit without `loop/improve.py`: no question, `upgrade-failed` with the recheck line or the own-plugin line, exit 0, and a second `improve ship` asks nothing either. A checkout that isn't Claude's folder: refreshed as before | N5 step 4, N6 |
| R6-A30 | Two plugin repos of one marketplace merged in one `improve ship`: two pin commits, the second's parent the first, no failed push, both upgraded, exit 0. Round 4, 3: one of the two repos held: the other delivered, the hold's line for the held one, exit 0, as Release 5's N9 and R5-C3 require | N5 step 3, N5's exit code |
| R6-A31 | Round 4, note 1: `--auto` delivers a `pr` repo's merge, and the fake `git push` of its pin hangs. `pause` prints its line within 5 s; when the push ends, the pin is recorded and no `claude plugin` command runs. After `resume`, the next `--auto` refreshes, updates and ends `done` | N4, N5 step 4 |

R6-A19 fails on 0.16.0 at N16's line in the hook's message; its steps before that pass there.

## Verify first

**Answered** by the probe of 2026-12-31 (container, no login, Claude Code 2.1.358): `plugin update` doesn't fetch, so it
needs the refresh, and reads a directory marketplace in place; the scopes, `--json` fields and list fields are those N1,
N4 and N5 read; every error exits 1; the old folder stays with `.orphaned_at` and is swept after 14 days unused. G6:
`/reload-plugins` loads an upgraded mod; skills and hooks are untested, so N13 says to restart. **In a container**, each
with its fallback in place: a declared command waiting for a yes (any non-`ok` outcome fails);
`common.claude_environment` reaching the user's plugin files; `plugin update` installing the `source.sha` under
`installLocation` and nothing else (the recheck still blocks other entries). **On the maintainer's machine or a real
GitHub repo**: `marketplace list --json` for a marketplace added as `owner/repo` (another shape ends with the line); a
private marketplace's refresh from the timer (`upgrade-failed`); the rules and protection answers and paging for
rulesets, classic protection, an admin, a non-admin with push, a private repo on a free plan, a token without access to
the marketplace, and 404s (unreadable, so pending; seen here, for an unprotected repo: `[]`, `protected` false); a
bypass's push reply (N2's reads alone); a self-upgrade with the timer on (the hook rewrites `plugin_root` at the next
session); `improve timer on` over running 0.16.0 units, after which `systemctl --user cat improvement-loop.timer` shows
the number and the timer has a next run (else `timer.enable` also restarts the timer).

**Answered by round 3's probe** of 2027-01-01 (container, Claude Code 2.1.358, git 2.43.0, `HOME` and
`CLAUDE_CONFIG_DIR` in a scratch folder). `marketplace add` refused a `file://` URL (`Invalid marketplace source
format`); an `https` URL that git's `insteadOf` sent to a local bare repository was cloned to
`<config>/plugins/marketplaces/<name>`. `marketplace update` kept that clone, with a changed tracked file and an
untracked one, while origin hadn't moved and it had no local commit. With origin moved, or with a local commit and
origin unmoved, it printed `Replacing the existing marketplace clone…`, exited 0 and cloned again; each time the old
folder went to `<config>/plugins/.trash/<id>/<name>.bak`, where the changed, untracked and staged files were seen.
Whether that trash is emptied later wasn't seen. `git merge --ff-only` and `git pull --ff-only` overwrote an ignored
file at a path the merge adds. With `--no-overwrite-ignore`, `git merge --ff-only` exited 1, printing `error: The
following untracked working tree files would be overwritten by merge:`, the paths, `Please move or remove them before
you merge.` and `Aborting`, and left the ignored file, an untracked one and `HEAD` as they were. `git pull` rejects the
option (``error: unknown option `no-overwrite-ignore'``, exit 129). Git 1.7.9's release notes add it to `git merge`
without saying whether a fast-forward honours it; 2.43.0 honoured it.

## Risks and what isn't covered

- **A wrong match leaves the work to the user**: N1, N2 and step 4 fail towards doing nothing, and say so. **A pending
  delivery stays listed** until pinned (a protected marketplace's until the user's pull request merges), or until a
  newer merge of the repo replaces it. **An unreadable marketplace stops plugin repos' ships on the GitHub path** (N11)
  until read, as today. **A rebase merge on GitHub** whose first commit has the new version can look like a version used
  before, when the id was at V already; the line says only that the fix may be missing.
- **A GitHub marketplace behind an SSH host alias** doesn't normalize, so N2 reads no rules; the bypass reply stops
  pins after the first bypass (O85). **Old sessions keep old code** until restarted. The marketplace branch stays
  `main` (`MARKETPLACE_BASE`): with another, nothing is pinned, as today, and the line says that the checkout isn't on
  `main`.
- **Not covered**: installs at `project`, `local` or `managed` scope (O81); a second marketplace the loop pins;
  plugins outside any marketplace that aren't loaded from their checkout; skills in a project's `.claude/skills/`;
  updates the user or Claude Code makes (the orphan line reports one that drops the loop); companion pins.
- **A user who moves to `main`** and doesn't run `improve` before Claude Code deletes the old folder sees no line: that
  version has no loop hook, and `improve` and the timer then fail with Python's `can't open file`. The guide says what
  to do.
- **The notice repeats** at each session start until the user acts, as the no-timer line does. **`improve timer on` can
  end with no timer**: as today, when `systemctl` fails it removes both units and says so.
- **A release that needs a newer Python** than `python` names needs the installer again.
- **A yes to N2's question** pushes the pin past rules the loop couldn't read (O97). Where one needs a pull request, an
  admin's push may bypass it; N2's flag stops later pins only when GitHub's reply says so.
- **Claude's own clone as the checkout**: the loop never refreshes it (N5 step 4). The lists line, which can't tell,
  names `claude plugin marketplace update` with the warning that it may replace that folder, as round 3's probe saw once
  the clone had a local commit or origin had moved; the guide's steps without `gh` say the same.
- **A delivery that `improve ship` left pending after its cleanup**, and that a later `--auto` ends, has its line in
  `last_run.ship` until the next run and in `improve show`, since no ref or entry is left to keep it printed (R6-A28).

## Decisions

Answered by the maintainer on 2026-12-31. **O80**: loop questions name the existing commands for each choice;
`improve dismiss` is the no (was Q6.1). **O81**: only `user`-scope installs are updated, and the commands for other
scopes printed (Q6.2). **O82**: no one-time notice, so a repo set to `pr` earlier gets pins and upgrades its consent
didn't name (Q6.3). **O83**: `improve ship` at a terminal offers to fast-forward a checkout Claude loads (Q6.4).
**O84**: unattended `merge` comes after Release 8 (O65); this release is correct with or without it.
**O85**: a marketplace whose origin isn't on GitHub is pinned as today, since D11 is GitHub's protection and can't be
read there; an SSH alias for github.com counts as not on GitHub (Q6.5). **O86**: `review --auto` delivers fixes merged
on GitHub in repos set to `pr`, so they reach sessions within 15 minutes; elsewhere they wait for the next `improve
ship` (Q6.6). **O87**: after a plugin update the launcher is rewritten silently, and the timer's units only get a notice
that names the one command, never a rewrite without the user (Q6.7).
**O97**: when the login can't read the marketplace's rules, `improve ship` at a terminal says what it couldn't read and
asks before it pushes the pin; the timer never pushes it, and leaves it pending with a line (was Q6.8). A yes is the
user's decision, which the loop doesn't guard against (N2). **O98**: the launcher's silent rewrite isn't built in this
release, since nothing here changes the launcher's text. O87's rule stands, and the first release that changes the text
builds the rewrite with it ([what it needs](#installed-files-after-a-plugin-update)).

Review round 1's notes: N2 (the flag, the push's stderr), N5 (the order in `--auto`), N1 (skill repos), N13 (paths),
N7 (`clone_to`), N10 (`improve clear`), N5 step 4 (`main`).

Review round 3's notes: N13 (the hook's line, `SHIP_HELP`), N5 step 3 (several pins), N2 (a hold before the question),
N5 (the exit code), N6 (a failed fast-forward).

Review round 4's notes: N4 and N5 step 4 (`authorized` before the refresh), N13 (the last sentence of the `pr`
consent, the line after a fast-forward of the marketplace checkout, the warning in the lists line).
