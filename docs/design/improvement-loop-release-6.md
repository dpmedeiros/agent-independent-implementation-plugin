# Improvement loop: Release 6, plugin upgrades and marketplace changes

**Status.** Proposed on 2027-01-01 from [the reduced design](improvement-loop-reduction.md) and `loop/` at `c187f18`
(0.18.0), and corrected after its one review, which asked for changes; nobody has reviewed the corrections. Built in 0.20.0.
It replaces the earlier Release 6 design, whose text is in git at `c187f18`. It doesn't change the `ship` setting and
`improve fix <id> <instruction>` of 0.19.0. Three [decisions](#decided-by-the-maintainer) were accepted.

## Why

After you merge a fix on GitHub, `improve ship` points your marketplace's entry at the merge commit and stops. Claude
Code goes on running the old plugin until you refresh the marketplace, update the plugin and restart. The loop also
says nothing when the marketplace gains, loses or moves a plugin, and can't fetch a plugin repo you don't have.

| Requirement | Met today by | What this release adds |
| --- | --- | --- |
| D10: "For plugins the user controls, a merged fix continues automatically to the marketplace update and the plugin upgrade. The mod says improvements are available and prompts the user to restart the session." | The marketplace update, at the next `improve ship` after the merge | [The upgrade](#1-the-upgrade), its line, and the data for the pane's row |
| D12: "The installer can download plugin repos that aren't on the machine, into a directory the user names." | Nothing | [`--clone-to`](#4-cloning) |
| D13: "The marketplace is optional. Handle marketplace changes after install (plugins added, removed, moved), and plugins or skills that belong to no marketplace." | The marketplace is optional already | [Lines in `improve repos` and `improve ship`](#3-marketplace-changes) |
| P11: "compare its plugin list with the last one seen. Added: ask, remember a no, never add automatically. Removed: stop marketplace steps, ask whether to keep the repo, keep waiting fixes. Moved: pause its shipping until the user confirms." | Nothing is added automatically. A removed plugin gets no pin and keeps its fixes | The same lines, which replace the asking and the pause ([decision 1](#decided-by-the-maintainer)) |
| P10, a marketplace the user can push to | The pin | The upgrade |
| P10, "one they can't (tell them)" | A refused push prints git's text and the commit, and a later ship ends the item once the owner's entry includes it | [A line](#2-a-merge-no-marketplace-entry-delivers) when no configured marketplace lists the plugin |
| P10, "a GitHub repo Claude loads from a folder (offer to update that folder, never over uncommitted work)" | Nothing | The same line, with the command |
| P10 as changed: any other place gets a suggestion | Suggestions | Nothing |

Nothing needs building for a loop that upgrades itself. The next session's `SessionStart` hook records the new folder in
`plugin_root`; until then `improve` and the timer run from the old one, which the earlier design's probe saw Claude Code
keep for 14 days after its last use.

## 1. The upgrade

At the end of its run, after the line of the last fix and still under the run lock, `improve ship` updates each plugin
whose merge it settled in this run. It does so once per plugin, however many fixes merged.

**Which plugins.** The pin step already finds the marketplace entries of a repo. For each entry it matched, moved now or
already past the merge, ship keeps the entry's name, the commit `C` the entry now names, and how many fixes of this run
it delivers. The plugin's id is `<entry's name>@<the catalog's name>`, which is the id Claude Code gives it. Only a
merge whose line isn't `failed` counts. One whose pin worked and whose quarantine ref couldn't be deleted is settled
again, and counts, at the next ship.

**What an entry names.** `entry_repo` also reads `{"source": "github", "repo": "<owner>/<name>"}`, as
`https://github.com/<owner>/<name>`, so ship pins such an entry too. An entry with neither `sha` nor `ref` follows the
repo's default branch and needs no pin. Today ship refuses it at every run. It now leaves the entry alone, says
`marketplace entry <name> names no commit, so there is nothing to move`, counts it as pinned, and takes the default
branch's commit as `C`. An entry with a `ref` and no `sha` is refused, as today: the merge may not be on that ref.

**What runs,** for each id, from the state directory, with `common.claude_environment`, standard input from `/dev/null`,
in a process group of its own that is killed after 300 seconds (`common.kill_process_group`). `claude` is the program
the reviews use (`IMPROVEMENT_LOOP_CLAUDE`, else `claude`).

1. `claude plugin marketplace update --json -- <catalog's name>`. It is skipped when Claude Code's own clone,
   `plugins/marketplaces/<catalog's name>` in the loop's Claude directory (`sessions.claude_directory`), is by
   `realpath` the configured marketplace or a configured repo: the refresh replaces that folder, with its stashes, local
   branches and quarantine refs.
2. `claude plugin update --json -- <id>`, unless step 1 failed. Without `--scope`, Claude Code picks the install. It
   never gets `-y` or `--accept-command`, without which, its help says, a marketplace's own command isn't run off a
   terminal.

Each prints one JSON object as the last line of standard output. Seen from Claude Code 2.1.358, with `message`, which
ship doesn't read, left out:

```
exit 0  {"command":"marketplace-update","outcome":"ok","marketplace":"acme-market"}
exit 1  {"command":"marketplace-update","marketplace":"nomarket","outcome":"failed","failureCode":"not_configured"}
exit 0  {"command":"update","outcome":"ok","plugin":"foo@acme-market","pluginId":"foo@acme-market","scope":"user","updateOutcome":"updated","oldVersion":"0.1.0","newVersion":"0.1.1"}
exit 0  {"command":"update","outcome":"ok","plugin":"foo@acme-market","pluginId":"foo@acme-market","scope":"user","updateOutcome":"up_to_date","oldVersion":"0.1.1","newVersion":"0.1.1"}
exit 1  {"command":"update","outcome":"failed","plugin":"bar@acme-market","pluginId":"bar@acme-market","failureCode":"not_installed"}
```

**Whether the fix arrived.** Ship compares `newVersion`, which both outcomes have, with `V`, the version Claude Code
gives the plugin at `C`:

- the `version` of `.claude-plugin/plugin.json` at `C`, in the entry's `path` when it has one;
- when that file is there without a `version`, and the entry has neither `version` nor `path`, the first 12 digits of
  `C`;
- otherwise unknown.

In the table, `<folder>` is the clone of step 1 when that step was skipped, else the configured marketplace checkout.

| What happened | The line |
| --- | --- |
| `updated`, to `V` | `<id>: updated from <old> to <V> at <scope> scope (1 fix); restart Claude Code sessions to use it`, or `(<n> fixes)` |
| `up_to_date`, at `V` | `<id>: was at <V> already, the version of the merged fix; if an earlier commit had that version too, this install may lack the fix until the plugin's version is raised` |
| Either, at another version than `V` | `<id>: is at <newVersion>, not <V>, so it may lack the fix; if Claude Code reads the marketplace from <folder>, run git -C <folder> pull --ff-only, then claude plugin update <id>` |
| Either, and `V` is unknown | `<id>: is at <newVersion>; the loop can't tell whether that has the fix` |
| `failureCode` is `not_configured`, `not_installed` or `not_found`, from either command | `<id>: isn't installed in Claude Code here, so nothing was updated` |
| `C` has no `loop/improve.py` and the repo is this plugin's (`checks.is_loop_repo`). Asked first, and neither command runs | `<id>: not updated, because <C's first 12 digits> has no improvement loop and the update would remove it` |
| Anything else, `<why>` being the `failureCode`, `exit <n>`, `timed out`, `unreadable answer` or `claude isn't on PATH` | `<id>: couldn't be updated (<why>); run claude plugin marketplace update <catalog's name>, then claude plugin update <id>`. Where step 1 was skipped, `git -C <folder> pull --ff-only` stands in place of the first command |

Every line goes through `sanitize`, and every path and name in a command through `shlex.quote`.

**None of these lines changes the exit code,** as with an origin branch that couldn't be deleted: the fix is merged and
pinned, the items are `done: merged`, and running ship again would do nothing. The line gives the user the command.

**What is stored.** For the table's first row only, `state.json` gets `upgrades`, an object with one entry for each
plugin id, which a later update of the same plugin replaces: `{"version": <V>, "improvements": <n>, "at": <UTC time
after the update>}`. Nothing is stored when `V` or one of the id's two names isn't plain (`state.SAFE_NAME`), so
`status.json` holds no free text. When the record can't be written, ship says so on stderr, as `shiplog.record` does,
and the exit code stays.

`status.json`, and so `improve --json`, lists them in the `upgrades` key that has been empty so far, as `{"plugin",
"version", "improvements", "at"}`, sorted by `plugin`. The pane, which is built later, shows P13's line for an entry in
a session that started before its `at`: `<plugin> <version> is installed (<n> improvements). Restart this session to use
it.` The `SessionStart` hook says nothing about it: a session that starts now runs the new version already.

## 2. A merge no marketplace entry delivers

Without a marketplace, or when no entry matches, `improve ship` ends the merge as today. The line then tells the user
what is left, by the repo's kind at its default branch. An ordinary repo's line doesn't change.

| Kind | Added after `no marketplace configured`, or after `no marketplace entry matches <owner>/<name>; marketplace not bumped` |
| --- | --- |
| Plugin | `; if a marketplace lists it, its owner has to point the entry at <first 12 digits>; if Claude Code loads it from <checkout>, run git -C <checkout> pull --ff-only` |
| Skill | `; if Claude Code loads it from <checkout>, run git -C <checkout> pull --ff-only` |

The loop doesn't find out where Claude Code loads the repo from: the sentence holds without knowing. It runs no pull.
Git refuses that pull itself when it would overwrite a changed or untracked file, and when the branch has diverged.

## 3. Marketplace changes

Nothing is asked, so nothing is remembered. `improve repos` compares the configured repos with the marketplace each time
it runs, and shows where they differ:

```
foo  plugin  /home/you/src/foo
bar  plugin  /home/you/src/bar; no marketplace entry has its name or address
baz  plugin  /home/you/src/baz; the marketplace has baz from github.com/new/baz, not from this repo
In the marketplace as last fetched, but not configured:
  qux  https://github.com/acme/qux.git
To let the loop change one: git clone <address> <folder>, then improve repos add <folder>
```

- It reads the catalog at the marketplace checkout's `origin/main` with `checks.json_at`, which is bounded, and without
  a fetch, since the command also runs in agent sessions. `improve ship` fetches it at each pin.
- Only github.com addresses are compared, read as in [section 1](#1-the-upgrade). A repo whose `origin` is elsewhere
  gets no words, and neither does one whose name only an entry elsewhere has, such as one with a relative source.
- **Removed:** a repo of kind `plugin` whose address no entry has, and whose manifest's `name` at its default branch no
  entry has, ends `; no marketplace entry has its name or address`. Its fixes stay and ship as before, its merges get
  the line of [section 2](#2-a-merge-no-marketplace-entry-delivers), and the user runs `improve repos remove` when they
  want it gone.
- **Moved:** when no entry has its address but one has its name and another github.com address, the line names that
  address. `improve ship` adds the same words to its line when it opens a pull request for that repo or pushes its fix,
  and to the merge line.
- **Added:** each entry with a github.com address that no configured repo has as its origin is listed, with the address.
  Without one, the last three lines are left out.
- Without a configured marketplace the output is today's. When the catalog can't be read, the repos print as today, then
  `can't read the marketplace <path>: <why>`, where `<why>` is `no .claude-plugin/marketplace.json on origin/main`, `it
  isn't valid JSON` or the limit that the read passed. The exit code is 0 either way, and `improve ship` adds no words.

## 4. Cloning

`install.py --clone-to DIR` clones each address among `--repos` into `DIR/<name>` and configures the clone like any
other path. A value is an address when it holds `://` or `common.normalize_repo_url` reads it, as it reads
`git@github.com:acme/foo.git`. `<name>` is its last part without `.git`. Everything else is a path.

1. Before the question, the installer checks each target's name as it checks a path's (`name_refusal`), and
   validates the plain paths as today. The screen lists
   the target under `Repos the loop may change:` as `<target> (cloned from <address>)`.
2. After the yes, it prints `cloning <address> into <target>` and runs `git clone -- <address> <target>` for each, with
   the user's own git configuration and credentials. Git makes `DIR` when it is missing.
3. `validate` then checks every repo, the clones included, and the install goes on as today.

| What happened | What the user sees. Nothing is installed |
| --- | --- |
| An address without `--clone-to` | `error: <address> is an address; name the folder to clone it into with --clone-to`. Exit 1 |
| `--clone-to` without an address | `install.py: error: --clone-to needs an address in --repos`, argparse's. Exit 2 |
| A clone fails: no network or access, a target that holds files, a transport git refuses | `error: couldn't clone <address>: <git's text>; a clone already made stays, so name its folder in --repos next time`. Exit 1 |
| `validate` refuses a clone | Today's line. The clone stays. Exit 1 |

Addresses and git's text go through `common.failure_text`, which cuts a password out of a URL.

`--discover` adds `missing`: the entries of [section 3](#3-marketplace-changes)'s list, as `{"name", "address"}`, that
neither a checkout it found nor a configured repo has as its origin. The setup skill shows them in step 1, asks which
the user wants and into which folder, and passes those, each in single quotes, with `--clone-to` in step 4.

Later, the user adds a repo with the two commands `improve repos` prints. `improve repos add` takes no address.

## What goes

- `catalog` in `state.new_document`, which nothing reads. An existing key stays in the file unread.
- `upgraded` in an item's `delivery`, which was always null.
- The reasons nothing ever set: `marketplace-moved`, `marketplace-protected`, `no-github-repo`, `owner-must-pin` and
  `upgrade-failed`.

## What isn't built, and why

| Not built | Why |
| --- | --- |
| Loop questions, a list of plugins seen or declined, a hold on a moved plugin | [Decision 1](#decided-by-the-maintainer) |
| Pins, settling and upgrades from the timer | The reduced loop's timer never pushes ([decision 2](#decided-by-the-maintainer)) |
| Reading the marketplace's branch rules before a pin | [Decision 3](#decided-by-the-maintainer) |
| A pending delivery that later ships retry | The pin is retried, as today. A failed update gives the user the commands, and the next merge updates past it |
| Only printing the two `claude plugin` commands, which is simpler | D10 says the fix continues automatically |
| One update per fix, which needs no end step | When a run settles an older merge after a newer one, the second update would report that nothing changed |
| Reading Claude Code's lists of plugins and marketplaces to match installs, scopes and addresses | The catalog's own names make the id, and `plugin update --json` reports the install, the scope and the versions |
| `clone_to` in `config.toml`, `improve repos add <address>` (P3) | D12 asks it of the installer. Elsewhere `git clone` and `improve repos add` do it |
| A notice that the timer's unit files are out of date (O87) | Not in this release's requirements, and it changes no unit text. The release that next changes one brings the notice |

## Builds

Each is one pull request into `improvement-loop`, tests first, in this order: the second uses the first's `entry_repo`.

1. **Sections 1 and 2,** and "What goes". A new `loop/upgrade.py` runs and reads the two commands; `loop/improve.py`
   collects what the pins matched and calls it; `loop/shiplog.py` and `loop/state.py` hold the record.
2. **Sections 3 and 4.** `loop/install.py`, which reads a catalog's entries for `--discover` today, `loop/commands.py`,
   ship's words for a moved plugin, and the setup skill.

Each updates the guide, `SHIP_HELP` or the help it changes, the README where it describes this, `CLAUDE.md`'s module
list (build 1), the roadmap and the version. In `SHIP_HELP`, `after a merge it points your marketplace at it, if you
configured one, and deletes the branch on origin` gets the sentence after it `At the end it updates the plugin installed
in Claude Code from that marketplace, and says to restart sessions.` The guide says that a repo on the push path gets no
pin and no upgrade, since the loop never sees its merge, and gives the commands; that several open pull requests of one
plugin are best merged before one `improve ship`, as they can carry one version; and that a repo which pins the plugin
itself may need a pull request of its own (P13).

## Tests

Offline, with a fake `gh`, a fake `claude` through `IMPROVEMENT_LOOP_CLAUDE` that records its arguments, directory and
input and prints the JSON this design was checked against, and local bare repositories.

| # | Given, and what must be seen |
| --- | --- |
| A1 | A merged fix with an entry: the pin, then exactly the two commands in order, from the state directory; the first row's line after every fix's line; the item `done: merged`; `upgrades` in `state.json` and `improve --json`; exit 0 |
| A2 | Two merged fixes of one plugin, settled oldest first and newest first: one pair of commands, `(2 fixes)`. Two plugins: a pair each. A later ship with nothing to settle: no `claude` call |
| A3 | Each other row of section 1's table, by its line, with exit 0, no `upgrades` entry and the item `done`. A plugin at 1.0.0, a fix at 1.2.0 and a stale folder that gives 1.1.0: the third row. No `version`: `C`'s 12 digits match; with the entry's `path` or `version`, unknown. A `newVersion` of free text: not stored, sanitized. `claude` missing from `PATH`, a timeout, and output that isn't JSON are three cases of the last row |
| A4 | Claude Code's clone as the configured marketplace, reached through a link, and as a configured repo: no `marketplace update` call |
| A5 | An entry without `sha` and `ref`: no push to the marketplace, its words, the update, `done`. With a `ref` only: refused, as today. An entry with `repo`: pinned. An entry at an unrelated commit: refused, as today. An entry that already includes the merge: the update runs |
| A6 | This plugin's repo with `loop/improve.py` at `C`, and without: updated, and the line without a `claude` call |
| A7 | A failed pin, an open pull request, a close, a push-path fix, a failed ref deletion, and `improve fix` in a repo with `ship = "pr"`: no `claude plugin` call. The ship after the failed deletion: the update |
| A8 | Section 2's added words for a plugin and a skill repo, without a marketplace and without a matching entry; an ordinary repo's line to the byte as today |
| A9 | `state.json` from 0.18.0, with `catalog` and a `delivery.upgraded` of null: read, listed and shipped |
| B1 | `improve repos` prints the example of section 3 to the byte, makes no fetch and changes no file. No marketplace, an unreadable catalog. An entry with `repo`, a GitLab origin, and an entry of the repo's name with a relative source: no words |
| B2 | A moved plugin: its words in `improve repos`, on the draft pull request's line, on the push path's line and on the merge line; the fix still ships |
| B3 | `--clone-to` with one `https` address, one `git@github.com:` address and one path: the screen, the clone with its `origin/HEAD`, both repos in `config.toml`. `n`: no clone |
| B4 | Each row of section 4's table, `config.toml` unchanged or absent, and an earlier clone kept. An address with a password: the password in no output |
| B5 | `--discover`: `missing` holds the entry without a checkout, and neither the found nor the configured one |

## What was checked by running

On 2027-01-01, in a scratch home with Claude Code 2.1.358, git 2.43.0, no login, and local bare repositories behind
`https://github.com/` addresses through git's `insteadOf`:

- The two commands and their `--json` fields, exit codes and `--`, with an id that starts with `--accept-command`.
  `plugin update` alone finds nothing new; after `marketplace update` it updates.
- At an unchanged version with a new commit, `plugin update` says `up_to_date` and keeps the old files. It also
  installs a lower version when the entry names one, which is why this plugin's own repo is checked.
- `marketplace update` replaces Claude Code's own clone once its origin has moved: a local branch and a stash in it were
  gone, and the old folder was under `plugins/.trash`. Without the refresh, `git pull --ff-only` in it and `plugin
  update` updated the plugin.
- A marketplace added from a folder is read in place: nothing new until `git pull --ff-only` there.
- Without `--scope`, an install only at project scope is updated from another folder. With a user and a project install,
  only the user one was.
- An entry without `sha` installs the repo's latest commit; with a `ref` only, it stays on that branch when the default
  branch moves on. An entry with `repo` and a `sha` installs that commit.
- Without a `version` in the manifest, the version is the commit's first 12 digits. With the entry's `path`, it is the
  subdirectory's manifest version. An entry's own `version` is used when the manifest has none.
- With a folder marketplace pulled to 1.1.0 and the fix at 1.2.0, `marketplace update` says `ok` and `plugin update`
  says `updated` from 1.0.0 to 1.1.0.
- `git pull --ff-only` refuses over a changed tracked file, an untracked file in the way and a diverged branch. It
  overwrites an ignored file in the way.
- `git clone` makes missing parents, sets `origin/HEAD`, refuses a folder that holds files and an `ext::` address, and
  leaves nothing after a failure.
- `git push --quiet` still prints what the remote says, for a refused push and an accepted one.

**Verify first.** In a container: that an update whose marketplace entry declares a command fails without running it. On
GitHub: that a marketplace `main` whose rules need a pull request refuses the pin of an account
without a bypass, what it prints, and that it lets an admin's pin through; that a private marketplace refreshes with the
user's git login under `claude plugin marketplace update`.

## Risks

- **Ship dies after the last pin and before the update.** The items are done, so no later ship updates the plugin. The
  next merge does, or the user runs the two commands.
- **Two fixes of one plugin with one version.** Pull requests prepared from the same default branch carry the same
  version. Merged and settled in two separate ships, the second isn't installed until a later version, as the
  second row's line says. From a stale folder, an install of the first at that version reads as the second's.
- **Another marketplace of the same name.** If Claude Code has a different one under the catalog's name, the update
  comes from there. The line says only which version was installed.
- **An ignored file** at a path the merge adds is overwritten by the pull the line names, as by any `git pull`.
- **Not covered:** a second install of the plugin at another scope; an entry without a github.com address; a marketplace
  whose branch isn't `main`, which ship refuses as today.

## Decided by the maintainer

Accepted on 2027-01-01 ("Accept all three"): each recommendation below.

1. **P11's questions and pause.** "Ask, remember a no" and "pause its shipping until the user confirms" need question
   items, a stored list and a hold in ship, which the reduced design removed. Section 3 shows the difference whenever
   the user looks, and a moved plugin's fix still opens its draft pull request, where merging is the confirmation. On
   the push path there is no pull request, so nothing confirms a moved repo before its fix is pushed; the line says so
   after the push. Recommended: change P11 to that. What is lost: nobody is told of an added plugin who doesn't run
   `improve repos`.
2. **What "automatically" covers in D10.** The pin and the upgrade start at the next `improve ship` after the merge, as
   the pin does now. Starting them from the timer would let it push to the marketplace, which the reduced design rules
   out. The upgrade isn't automatic either when Claude Code reads the marketplace from a folder, its own clone being the
   configured checkout included: that folder is behind the pin until the user pulls, and the line gives the commands.
   Recommended: keep `improve ship` and those commands.
3. **The marketplace's branch protection.** The pin is a direct push to the marketplace's `main`. GitHub refuses it
   where a rule applies to the account, and lets an account that may bypass the rule through. O97, from before the
   reduction, had ship read the rules and ask when it couldn't. The reduced design says protection is GitHub's to apply.
   Recommended: drop O97, push as today, and say in the guide that an admin's pin passes the rules. To keep D11's "never
   bypassed" to the letter, ship would have to read the rules with `gh` before every pin.
