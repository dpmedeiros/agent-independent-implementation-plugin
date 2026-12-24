# Improvement loop

The improvement loop learns from your Claude Code sessions. When a session ends, a background Claude session reads the transcript and looks for rework: repeated failures, corrections from you, edits that were reverted. If the cause traces to a file in one of your plugin repos, it prepares a tested and reviewed fix on a local branch. Everything that needs you becomes a numbered **item** in the list `improve` prints. You can also review sessions by hand with `improve review`. You read a fix with `improve show`, then run `improve ship` to publish it.

The loop is off until you install it. It works with Claude Code only, on macOS, Linux and Windows through WSL2 (Windows Subsystem for Linux, version 2). Nothing is pushed or merged until you run `improve ship` yourself.

## Contents

**Get started**
- [Quick start](#quick-start)
- [From a finished session to a shipped fix](#from-a-finished-session-to-a-shipped-fix)
- [Requirements](#requirements), [platforms](#platforms) and [limits today](#limits-today)
- [Install](#install)

**Use it day to day**
- [The `improve` command](#the-improve-command): [list items](#improve), [items and their states](#items-and-their-states), [show](#improve-show-id), [dismiss](#improve-dismiss-id-reason), [review](#improve-review) and [review --dry-run](#improve-review---dry-run), [`--json`](#improve---json), [help](#improve---help), [ship](#improve-ship), [review a branch first](#review-a-branch-before-you-ship-it)
- [Findings without a prepared fix](#findings-without-a-prepared-fix)
- [What you can turn on, off or change](#what-you-can-turn-on-off-or-change) and [environment variables](#environment-variables)

**Understand what it does**
- [When reviews start](#when-reviews-start)
- [Token use and the time limit](#token-use-and-the-time-limit)
- [What a review may read, write and never do](#what-a-review-may-read-write-and-never-do)
- [Where the loop keeps things](#where-the-loop-keeps-things) and [hidden refs](#hidden-refs-that-hold-prepared-fixes)

**Safety and trouble**
- [Security limits and known risks](#security-limits-and-known-risks)
- [Troubleshooting](#troubleshooting)
- [Roll back to 0.2.81](#roll-back-to-0281)
- [Uninstall](#uninstall)

## Quick start

1. Check the [requirements](#requirements): Python 3.11 or later, `git`, `gh` (signed in with `gh auth login`), `jq` and `claude`. Linux and WSL2 also need `bwrap` and `socat`.
2. Make sure your plugin repos and your marketplace repo are cloned on this machine. The loop [requires a marketplace](#limits-today).
3. In Claude Code, ask: "Set up the improvement loop." The [setup skill](../claude/skills/improvement-loop-setup/SKILL.md) finds your checkouts, shows you what it will install and asks once before it installs. To install without the skill, see [Install](#install).
4. Work as usual. Sessions you end with at least two of your own messages are reviewed in the background, with a few exceptions (see [When reviews start](#when-reviews-start)). Run `improve review` to review your other recent sessions now. Reviews use your Claude tokens.
5. In a later session, Claude Code tells you when a fix needs your OK or a finding needs a look. Run `improve` to see the numbered items.
6. Read a fix with `improve show <id>`, then run `improve ship` in your own terminal. Drop an item you don't want with `improve dismiss <id>`.

## From a finished session to a shipped fix

This walk-through follows one session. The output shown in the examples is illustrative; it matches the formats the commands print, but the names, times and numbers are made up.

**1. You end a session.** The `SessionEnd` hook checks that the session is worth reviewing: at least two user turns, and not run from a temporary directory. If so, it writes a small file to the loop's queue and starts the background worker. It starts the worker detached, so your session ends without waiting for it.

**2. The worker reviews it.** The worker takes queued sessions one at a time, oldest first, and reviews each as `improve review <session>` would. For each, it creates a fresh run directory and clones your configured repos into it from your checkouts. It then starts a headless Claude session there. A **headless session** is a Claude Code session with no person attached; it runs from a prompt ([`loop/prompt.md`](../loop/prompt.md)) and can't ask you anything.

**3. The headless session diagnoses.** It reads the transcript in slices and applies the diagnosis steps from the [implementation post-mortem](../skills/implementation-post-mortem/references/diagnose.md). It records one **note** about the session: `clean` (nothing wrong), `note-only` (a problem, but no fix qualifies) or `changed` (a fix is ready).

**4. It prepares a fix, when the evidence supports one.** A fix needs a source file inside one of your repos, a cause that would affect any user of that plugin, and evidence of real rework. A subagent makes the change on a new branch, a separate reviewer subagent reviews the diff, and the session commits only a diff the reviewer passed. Every fix gets its own branch from `origin/main`; the session never adds to another one. The prompt forbids changes under `.github/`; a cause that needs one is recorded as a note only.

**5. The worker imports the result.** After the session, the worker copies the one branch the note names into the checkout the note's `target` names, as a hidden **quarantine ref**. It discards any other branch in the clones. It turns the note into items (a `clean` review makes none) and then adds the note to `notes.jsonl`, also when the note couldn't be applied, and deletes the run directory. Nothing is checked out and nothing is pushed.

**6. You find out.** The next time you start Claude Code, the `SessionStart` hook prints a one-line message that counts what needs you. The `improve` command lists the items:

```
$ improve
#7  approval  waiting: ready to ship               agent-foo-plugin  agent-foo-plugin 2026-12-22
#8  approval  waiting: changes a protected path    agent-bar-plugin  agent-bar-plugin 2026-12-21
#9  finding   open                                 agent-foo-plugin  agent-foo-plugin 2026-12-20
```

**7. You review, then ship.** Read an item with `improve show 7`, which prints the change and its diff (see [Review a branch before you ship it](#review-a-branch-before-you-ship-it)). Then run `improve ship` in your own terminal:

```
$ improve ship
agent-foo-plugin auto-improve/agent-foo-plugin-20261222153012: merged https://github.com/you/agent-foo-plugin/pull/41; marketplace committed and pushed: Ship foo 0.4.8
agent-bar-plugin auto-improve/agent-bar-plugin-20261221094455: awaiting manual merge: https://github.com/you/agent-bar-plugin/pull/17; reason: changes an agent definition agents/reviewer.md; the change needs a manual merge
```

Ship ran the first branch's tests in a sandbox, pushed it, merged its pull request and pointed the marketplace at the merge. For the second branch it opened a pull request and left the merge to you. After you merge it, run `improve ship` again to update the marketplace and clean up. Ship records each outcome on the branch's item, so the first item becomes `done` and the second stays listed until its pull request merges.

## Requirements

| Requirement | Why |
| --- | --- |
| Python 3.11 or later | The installer and the loop's scripts need it. The installer records the interpreter it ran under in a file named `python`. The `improve` command runs under it, and so do ship's tests and the workers ship starts. The hooks, and the workers they start, use `python3` on `PATH`. |
| `git` | Clones, branches, refs and pushes. |
| `gh`, signed in with `gh auth login` | `improve ship` opens and merges pull requests. The installer refuses to install when `gh` isn't signed in. |
| `jq` | The installer requires it. This guide uses it to read `notes.jsonl`; see [Findings without a prepared fix](#findings-without-a-prepared-fix). |
| `claude` | Starts the headless sessions. |
| `bwrap` (bubblewrap) and `socat`, on Linux and WSL2 only | Claude Code's sandbox needs both. The installer refuses to install without them or when `bwrap` can't run a sandboxed command. |
| `python3` on `PATH` for hooks | Like the plugin's other hooks, the two loop hooks run under whatever `python3` is on `PATH`. They exit at once until you install the loop, on Python 3.8 or later. Once it's installed, the `SessionStart` hook warns you if that `python3` is older than 3.11. |

macOS and Linux differ in their sandboxes. On macOS, `improve ship` runs branch tests under the built-in `sandbox-exec`, the installer checks that `sandbox-exec` can run the ship profile, and nothing extra is needed. On Linux, ship uses `bwrap`, Claude Code's sandbox needs `bwrap` and `socat`, and the worker checks `bwrap` before each review (see [What a review may read, write and never do](#what-a-review-may-read-write-and-never-do)). The `GIT_SSH_COMMAND` caveat under [Barriers against pushing](#barriers-against-pushing) applies to Linux.

### Platforms

| Platform | Supported |
| --- | --- |
| macOS | Yes |
| Linux | Yes |
| Windows through WSL2 | Yes. Run everything inside the WSL2 Linux distribution. |
| Windows without WSL2, and other systems | No. |

### Limits today

- **Claude Code only.** The installer refuses to install or discover in a Codex session; `--help` and `--uninstall` still work there. Codex doesn't load the setup skill and doesn't register the loop's hooks.
- **A marketplace checkout is required.** The installer exits 1 with `no marketplace checkout found; pass --marketplace` without one. The review session turns on this plugin from your marketplace, and `improve ship` updates the marketplace's pins.
- **GitHub only.** Every repo and the marketplace need a `github.com` origin.
- **`main` is the base.** Branches rebase onto `origin/main`, pull requests target `main` and the marketplace checkout must be on `main`.
- **Plugin repos only.** Shipping checks the version in `plugin.json` or `.claude-plugin/plugin.json`, so each repo needs one of them, with a version made of dot-separated integers such as `0.4.7`.
- **The loop fixes the plugin repos you chose at install.** It changes no other repo.
- **One fix per branch, one branch per item.** Every fix goes on a new branch, and a later review never adds to it. A review lists the open items and your saved replies, so a problem that comes up again can join its item instead of making a new one.
- **Every repo needs `origin/main`.** A configured repo with no `origin/main` lists as [unreadable](#when-a-repo-cant-be-read) and stays that way until it has one.
- **A repo's `ship` setting has no effect yet.** See [config.toml](#configtoml).

## Install

You can ask Claude Code to set up the loop, which runs the [setup skill](../claude/skills/improvement-loop-setup/SKILL.md). The skill uses `--discover` to find your checkouts, shows you the repos, the marketplace, every path the installer will add and the token use, and asks for one confirmation. Then it runs the installer with `--yes`.

You can also run the installer yourself. It lives in this plugin's folder, which the examples call `PLUGIN_ROOT`. Claude Code knows where it put the plugin, and this read-only command prints it (it prints one line per scope if the plugin is installed more than once; use the first):

```sh
PLUGIN_ROOT="$(claude plugin list --json | jq -r '.[] | select(.id | startswith("independent-implementation@")) | .installPath' | head -n 1)"
echo "$PLUGIN_ROOT"
```

Then run the installer:

```sh
python3 "$PLUGIN_ROOT/loop/install.py" --discover --search ~/src
python3 "$PLUGIN_ROOT/loop/install.py" --repos ~/src/agent-foo-plugin ~/src/agent-bar-plugin --marketplace ~/src/agent-plugin-marketplace
```

After the loop is installed, `plugin_root` in the state directory holds the same folder. This form works in any later shell, honors `XDG_STATE_HOME`, and is the one the reinstall and uninstall commands below use:

```sh
PLUGIN_ROOT="$(cat "${XDG_STATE_HOME:-$HOME/.local/state}/improvement-loop/plugin_root")"
```

The first command finds checkouts and changes nothing. The second installs. Leave out `--repos` or `--marketplace` and the installer discovers whichever you left out, looking in `--search` or, by default, the current directory.

### What the installer shows before it writes

It prints everything it will add, what installing turns on, and the repos and marketplace the loop may change. Then it asks for confirmation. This is an example:

```
The installer will add:
  /home/you/.local/state/improvement-loop
      state directory: the queue of finished sessions, notes, logs and review runs
  /home/you/.local/state/improvement-loop/config.toml
      the repos and marketplace the loop may change
  /home/you/.local/state/improvement-loop/plugin_root
      where this plugin is installed, so the `improve` command finds it
  /home/you/.local/state/improvement-loop/claude_dir
      where Claude Code keeps your sessions: /home/you/.claude
  /home/you/.local/state/improvement-loop/python
      the Python that runs the loop
  /home/you/.local/bin/improve
      the `improve` command

Installing turns this on:
  After a Claude Code session with at least two user turns ends, a background
  Claude session reviews it, and improve review reviews your other sessions when
  you run it. Reviews use your tokens. Nothing is pushed until you run improve
  ship in your own terminal.

Repos the loop may change:
  /home/you/src/agent-foo-plugin
  /home/you/src/agent-bar-plugin
Marketplace: /home/you/src/agent-plugin-marketplace

Proceed? [y/N] y

written: /home/you/.local/state/improvement-loop/config.toml
written: /home/you/.local/state/improvement-loop/plugin_root
written: /home/you/.local/state/improvement-loop/claude_dir
written: /home/you/.local/state/improvement-loop/python
written: /home/you/.local/bin/improve
Try these commands:
  improve           list the fixes the loop prepared
  improve --help    explain the commands
  improve ship      publish the fixes, in your own terminal
```

The repo list holds every repo the loop will be able to change, the ones already in `config.toml` included. Only the answer `y` installs. Any other answer, or end of input, prints `Cancelled; nothing was written.` and exits 1. With `--yes`, the same list prints, followed by a blank line, and the question is skipped. If `~/.local/bin` isn't on your `PATH`, the installer warns you; add it to run `improve` by name.

### Installer options

| Option | What it does |
| --- | --- |
| `--repos PATH ...` | The plugin checkouts the loop may change. Give one or more paths. |
| `--marketplace PATH` | The checkout that holds `.claude-plugin/marketplace.json`. |
| `--search DIR` | Where to look for checkouts you didn't name. The default is the current directory. Discovery looks in `DIR` and its immediate subdirectories, takes the first checkout that holds a `marketplace.json`, and treats a checkout as a plugin repo when its origin is listed there. |
| `--discover` | Prints the marketplace and plugin checkouts it finds as JSON, with the paths an install would add, and writes nothing. It still checks the requirements first. |
| `--yes` | Prints the same list of what will be added, then skips only the question. Use it in scripts. The setup skill uses it after you've confirmed. |
| `--uninstall` | Removes the `improve` command, `config.toml`, `plugin_root` and `python`. See [Uninstall](#uninstall). |
| `--purge` | With `--uninstall`, deletes the whole state directory. When it is a link, empties what it leads to and removes the link. |
| `--help` | Describes these options and changes nothing. |

The output of `--discover` looks like this. `installs` lists the same five paths, in the same order, as the confirmation does.

```json
{
  "marketplace": "/home/you/src/agent-plugin-marketplace",
  "repos": [
    "/home/you/src/agent-foo-plugin",
    "/home/you/src/agent-bar-plugin"
  ],
  "installs": [
    {
      "path": "/home/you/.local/state/improvement-loop",
      "purpose": "state directory: the queue of finished sessions, notes, logs and review runs"
    },
    {
      "path": "/home/you/.local/state/improvement-loop/config.toml",
      "purpose": "the repos and marketplace the loop may change"
    }
  ]
}
```

(The example shortens `installs` to two entries.)

### What the installer refuses

The installer checks before it writes anything and exits 1 with a message when (every installer refusal exits 1; `improve` itself exits 2 for its own):

- a required tool is missing, `gh` isn't signed in, or the sandbox can't run a command (`missing requirements: ...`);
- the platform isn't supported, or the session is a Codex session;
- a repo or the marketplace isn't a git checkout with a `github.com` origin, or the marketplace has no `.claude-plugin/marketplace.json`;
- two repos share a directory name, a repo already in `config.toml` included, because the loop keys clones, refs and records by that name;
- `config.toml` doesn't parse, or holds a value the installer can't rewrite (see [config.toml](#configtoml));
- the git `user.name` or `user.email` of a checkout would trip the [privacy scan](#the-privacy-scan), because every shipped commit carries it;
- the state directory is inside a temporary area the review sandbox can write (see [Where the loop keeps things](#where-the-loop-keeps-things)).

### What gets installed

| Path | Purpose |
| --- | --- |
| `~/.local/state/improvement-loop` | The state directory: queue, notes, items, logs and review runs. Private to you (mode 0700). |
| `~/.local/state/improvement-loop/config.toml` | The repos and marketplace the loop may change. |
| `~/.local/state/improvement-loop/plugin_root` | Where this plugin is installed, so the `improve` command finds it. |
| `~/.local/state/improvement-loop/claude_dir` | Where Claude Code keeps your sessions, from `CLAUDE_CONFIG_DIR` when the installer ran, else `~/.claude`. Reviews read sessions from it and start `claude` with it. |
| `~/.local/state/improvement-loop/python` | The Python the `improve` command runs under. |
| `~/.local/bin/improve` | The `improve` command, a short shell script. |

The state directory is `$XDG_STATE_HOME/improvement-loop` when `XDG_STATE_HOME` is set, and `~/.local/state/improvement-loop` otherwise. The installer changes nothing else on your machine, apart from creating any missing parent folders. Later, the loop also adds hidden refs inside your checkouts' `.git` folders; see [Hidden refs](#hidden-refs-that-hold-prepared-fixes).

Running the installer again is safe. To reinstall or to add a repo, read `PLUGIN_ROOT` as shown above and run `python3 "$PLUGIN_ROOT/loop/install.py"` with the `--repos` and `--marketplace` paths you want. The installer merges into `config.toml`: it adds the repos you name to `repos`, sets `marketplace` when you give one, and keeps everything else, including a `model` line, `installed_at` and each repo's `[repo]` table. It can't remove a repo; see [config.toml](#configtoml). It reports each file as `written` or `unchanged`.

The `SessionStart` hook refreshes `plugin_root` so a plugin update doesn't leave `improve` pointing at an old folder, but only under the rule in [When reviews start](#when-reviews-start). The installer sets it directly.

## The `improve` command

`improve` is a small command with four jobs: show what the loop prepared, take items off the list, list the sessions a review would cover, and publish fixes. It never changes your checkouts' branches or the origin until you ask it to ship.

### `improve`

Lists the loop's **items**, one per line, in order of their numbers. An item is one thing that needs you: a finding, a prepared fix, or a question. Only items that still need you are listed; see [Items and their states](#items-and-their-states). With no items it prints `No items.`

```
$ improve
#7   approval  waiting: ready to ship             agent-foo-plugin  agent-foo-plugin 2026-12-22
#8   approval  waiting: changes a protected path  agent-bar-plugin  agent-bar-plugin 2026-12-21
#9   finding   open                               agent-foo-plugin  agent-foo-plugin 2026-12-20
#11  finding   blocked: contains private text     agent-foo-plugin  agent-foo-plugin 2026-12-19
A review started at 14:05 by a session that ended is running.
2 loop run(s) failed — see /home/you/.local/state/improvement-loop/logs
```

The columns are the item's number, its label, its state and reason, its repo (`-` when no configured repo applies), and the project and date of the first session it came from. An item with no session, such as a fix found in a checkout, shows its repo and the date of its newest commit.

After the items, `improve` prints these lines when they apply:

- Which run holds the loop's lock, when one does: `A <review|ship|cleanup> started at <time> by <you|a session that ended> is running.` The time is your local time.
- The number of failed runs (the `failed` notes and the notes whose changes couldn't be applied, from the last 24 hours) and where their logs are, and the number of repos the last run skipped.
- `A Claude Code session used <directory>, but the loop reads sessions from <directory>. If <directory> is where your sessions are, rerun install.py with CLAUDE_CONFIG_DIR set to it.`, when the last session's Claude directory differs from the one the installer recorded (see [When reviews start](#when-reviews-start)).
- The repos it couldn't read; see [When a repo can't be read](#when-a-repo-cant-be-read).

Plain `improve` only reads. It runs local git commands, makes no network call, and writes nothing except the results of checks that were due (below), the migration described next and, when you dismissed a fix, the sweep of its ref. It exits 0 when it can read the loop's state; see [Exit codes of `improve`](#exit-codes-of-improve).

**The first command after an upgrade** that loads the loop's state, usually `improve`, migrates what 0.2.81 left behind: one item for each prepared fix still in your checkouts. Old notes in `notes.jsonl` make no items, so the list doesn't fill with old findings. The migration runs once, and it also adds an `installed_at` time and a `[repo]` table for each repo to `config.toml` (see [config.toml](#configtoml)).

**Checks.** A prepared fix is a quarantine ref that is ahead of `origin/main`. The listing compares against your checkout's last-fetched `origin/main`, so run `git fetch origin` in the checkout first if you want it current. Each fix gets the privacy and `.github/` checks and the rules for [changes you merge yourself](#changes-you-merge-yourself) once, and again whenever its commit changes or the plugin's merge rules change, so a plugin version that changes these rules rechecks every fix. Other versions don't. A fix that fails a check is `blocked`. So is one that is too big to check: the checks give each git command 30 seconds, 64 MiB of output and, on Linux, 1 GiB of memory, and all of one fix's commands together 60 seconds and 128 MiB. A fix that reaches a limit is `blocked` with `too large to check`, `improve show` names the limit, and `improve ship` stops at it with `the checks stopped: <limit>` and exit 1. A fix merges by itself only when every file it changes is of an allowed kind and no manual-merge rule applies. One that changes any other file says `changes files you merge yourself`, and one that trips a manual-merge rule says `changes a protected path`. You merge the pull request of either yourself.

**Sweeping.** `improve dismiss` deletes a fix's quarantine ref only when no run holds the loop's lock. If one does, its next sweep deletes the ref, so a running review never imports a dismissed fix back and ship never ships one. When nothing holds the lock and a dismissed fix still has a ref, a listing or a dismissal sweeps it. Then, because the sweep may have turned a worker away, it starts the worker if sessions are waiting in the queue (unless `IMPROVEMENT_LOOP_SPAWN=0`). A listing or a dismissal with nothing to sweep takes no lock and never starts a review. If git refuses to delete a ref, it stays, and a later listing tries again; it stays dismissed and never ships.

**Discarding a blocked fix.** A blocked fix stays blocked, and each `improve ship` reports it as failed (exit 1) until you discard it. To discard it, run `improve dismiss <id>`; the item leaves the list and its quarantine ref is deleted. You can also delete the ref yourself. `<repo>` is your checkout's directory name, and `<suffix>` is the branch name `improve show` prints, without `auto-improve/`.

```sh
git -C <your checkout> update-ref -d refs/improvement-loop/quarantine/<repo>/<suffix>
```

No other ref needs to go, because ship creates no branch in your checkout for a blocked one. The next `improve` finds the ref gone and marks the item `done`, with the reason `removed outside the loop`. If a ref with that name comes back later, ahead of `origin/main`, it becomes a new item.

The `SessionStart` message counts these items the same way; see [When reviews start](#when-reviews-start).

### Items and their states

Each item has a label, which says what it needs from you, and a state, which says where it is. Every item has a number that never changes and is never reused. `improve show 7` and `improve dismiss 7` take it as `7` or `#7`.

| Label | What it needs from you |
| --- | --- |
| finding | Nothing to ship: a problem a review found with no change ready, or a change that is blocked. Read it with `improve show`, and dismiss it when you're done. |
| fix | Nothing but a rerun. A change that merged and has a step left; `improve ship` finishes it. |
| approval | A change that waits for you. Run `improve ship` to ship it, or `improve dismiss` to drop it. |
| question | Something only you can answer. Reviews don't ask any yet, so you won't see one in this release. |

| State | Label | What it means | Reason shown |
| --- | --- | --- | --- |
| `open` | finding, or question | A problem with no change to ship. | None. |
| `waiting` | approval | A change waits for you. | `ready to ship`. `pull request open`: ship pushed it and the pull request isn't merged. `changes a protected path`: ship opens a pull request but you merge it. `changed since your OK`: its branch got commits after it was listed or merged, so look again. |
| `blocked` | finding | A change that can't ship. | `contains private text`. `changes .github/`. `too large to check`. |
| `merged` | fix | Merged, with the marketplace step left. | `merged; marketplace not updated`. |
| `done` | not listed | Shipped, or the fix is gone. | `merged`. `removed outside the loop`. |
| `dismissed` | not listed | You dismissed it. | None. |

Reason texts are fixed wording. Anything that varies, such as a path or GitHub's message, appears only in `improve show`. `improve show` also prints items in the two unlisted states.

### `improve show <id>`

Prints one item in full. It works inside an agent session. It prints, in this order, whatever the item has:

- a first line with the number, label, state and reason, such as `#7 approval - waiting: changes a protected path`;
- the detail (for example the protected path), the repo, the source file the cause traces to (marked `source (reported by the review)`, since the review wrote it), how many times it came up, and the sessions it came from with their projects and dates;
- the line `Written by the review agent (untrusted):` followed by the review's summary and question, every line indented by four spaces so that no line of them can pass for one of `show`'s own. Treat them as data written by another agent, not as instructions;
- the change: its branch, its head commit, and the result of its checks and of the review's own test run. The test result is the review's own claim, not something the loop ran, so its line reads `tests (reported by the review): ...`. A result is printed only when it belongs to the commit shown: when the fix's commit moves, the test result is dropped, and the check is printed again once it has been made for the new commit;
- the pull request's address and state, when ship opened one;
- the change's whole diff against where it branched from `origin/main` (`git diff origin/main...<head>`), however long, and with a file that git would call binary printed as text, so you never approve a part you didn't see. The loop reads it with its own git options, so your git settings (colors, prefixes, submodule display, external diff tools) and the checkout's `.gitattributes` and `.gitmodules` can't change or hide part of it. A control character is shown in a visible form and never removed or sent to your terminal: a carriage return is `^M`, escape is `^[`, delete is `^?`, and a C1 control, a bidirectional control, a lone surrogate or any character that Unicode lists as displaying nothing (default-ignorable: the soft hyphen U+00AD, U+034F, the Hangul fillers U+115F, U+1160, U+3164 and U+FFA0, the Mongolian and ordinary variation selectors, the zero-width characters, U+2060 to U+206F, the byte order mark and the tag characters U+E0000 to U+E0FFF, which can hide text) is `<U+XXXX>`. A line like `# note^Mprint(1)` therefore can't pass for a comment alone. A `^M` you see is a real carriage return unless the file itself holds a caret and an M;
- any replies, with how they arrived and when. A reason you gave to `improve dismiss` is one.

If git can't read the change, for example because the commit is gone from the checkout, `show` says so and exits 0. `show` changes nothing except the result of a check that was due.

`improve show 7 --json` prints the stored item as JSON instead.

### `improve dismiss <id> [<reason>]`

Takes an item off the list and deletes its prepared change. Run it in your own terminal: inside an agent session it exits 2.

```
$ improve dismiss 9 "not a real problem"
dismissed #9
```

- It works on any item, listed or not, so you can add a reason to an item that already merged.
- It takes at most one reason, so quote a reason with spaces. A reason that starts with `--` is a usage error (exit 2) and dismisses nothing, so a mistyped option such as `improve dismiss 9 --json` never takes an item off the list. The reason is kept on the item as a reply and `improve show` prints it. Later reviews don't read it.
- It leaves an open pull request open and prints its address.
- A later review that reports the same problem reopens the item only when its old work is really gone: the loop could read the repo, the quarantine ref is absent, and `published.json` has no entry for the branch. Otherwise the item stays dismissed and the finding becomes a new item that points back to it. A branch that ship pushed before you dismissed the item keeps its entry until a ship settles it, and its name is never used again: a later review that names the same branch keeps its finding but not the branch, and ship never publishes under a name that a dismissed item holds, whichever other item holds it too. A name a dismissed item holds is used once as well, whatever item the finding belongs to: a later review that names the same branch keeps its finding without the fix, as a new item or on the dismissed item it repeats, which reopens with no change. For a note it couldn't apply, the worker only leaves that branch out of the quarantine refs while `state.json` can be read; the finding stays in `notes.jsonl` and no item is made for it. Dismissing an item that went `done` because its fix was `removed outside the loop` clears its change, so its number can't hold back a new item that has the same branch name.
- The item keeps its change, except a `removed outside the loop` one, so a worker from before an upgrade that puts the ref back is swept again; see [Sweeping](#improve). Like a listing, it takes the run lock only when a dismissed fix still has a ref, and then starts the worker for queued sessions.

### `improve review`

Reviews your Claude Code sessions now, in the foreground, instead of waiting for one to end. It reviews every session that [the dry run](#improve-review---dry-run) would review, without waiting until a session has been idle for two hours, so you can review a session you are still working in. It spends your tokens, reviews one session after another, and refuses to run inside an agent session (which can only preview with `--dry-run`). Ctrl+C stops it. It doesn't need the background worker: the review runs in your terminal.

```
$ improve review
Reviewing 2 sessions; Ctrl+C stops.
0b6c2f1e  api  2026-12-23 13:05  reviewing
0b6c2f1e  note: claude exited with status 1; its note was applied
0b6c2f1e  done: items #7, #8
77aa0d12  skein  2026-12-23 09:12  reviewing (follow-up)
77aa0d12  done: nothing found
Reviewed 2 sessions.
```

Sessions last active six days ago or more go first, oldest first, because they leave the seven-day window soon; the others follow, newest first. Each session gets:

- A line with the first 8 characters of its id, its project, when it was last active in your local time, and `reviewing` (` (follow-up)` for a follow-up).
- `note:` lines, each starting with the id. The selection's notes come first, the ones the dry run shows under the session. Then the review's: `couldn't fetch <repo>; reviewing against its refs from <time>`, `<repo> wasn't available to the review: <problem>`, `<n> commits, <n> items and <n> reasons were left out of the review's input` (`1 commit, 0 items and 1 reason ...` for one of each), and, when the agent didn't exit with 0 or ran out of time but wrote a valid note, `claude exited with status <n>; its note was applied` or `claude ran out of time; its note was applied`.
- One result line: `done: items #7, #8`, `done: item #3` or `done: nothing found`; or `failed: <cause>; see <state>/logs/<session id>.log`; or `failed: its note couldn't be applied; see <state>/logs/worker.log; it is kept in <state>/notes.jsonl`; or `failed: couldn't record the note: <error>`; or `failed: couldn't run the review: <error>; see <state>/logs/<session id>.log` (an error such as a full disk while the review ran; the next session is still reviewed); or `failed: couldn't open its log <path>: <error>`.

When a limit left transcripts unread, the first line is `<n> sessions active in the last seven days weren't read: a run reads the 1,000 most recently active within 10 minutes.` With nothing to review it prints `Nothing to review. improve review --dry-run says why for each session.` The last line is `Reviewed <n> sessions; <m> failed.`, without `; <m> failed` when none failed. It counts only the sessions whose review started, so a run that ended early doesn't count the rest. A review that is stopped (see below) prints no last line.

Everything goes to standard output except the errors below and `missing required tools: <tools>`, which go to standard error. Exit codes:

| Code | Meaning |
| --- | --- |
| 0 | The reviews ran, or there was nothing to review. |
| 1 | A review failed, its note couldn't be applied or recorded, its log couldn't be opened, a killed review's record couldn't be written, a review was stopped, the disk is low, or `worker.lock` can't be opened (`improve: can't open <state>/worker.lock: <error>`). |
| 2 | An agent session, wrong arguments, state `improve` can't use (including one from a newer plugin), or a missing tool or sandbox: `missing required tools: <tools>` or `improve: the review sandbox can't start: <problem>`. |
| 3 | Another run holds the lock. |

**One session.** `improve review <session>` reviews one session's new work, or its follow-up when only that is due. Give the whole session id or its first 8 characters (exactly 8 hexadecimal digits). It runs even after two failed reviews, which is how you reset them, and it skips the dry run's rules about commits and configured repos (`no commits by you or the model since it started` and `no configured repo involved`). With no new work it prints `nothing new to review in <id8>`. These errors go to standard error and exit 2, each starting with `improve: `: `<argument> isn't a session id; give the whole id or its first 8 characters`, `no session <argument> was active in the last seven days`, `<argument> matches more than one session; give the whole id`, `session <id8> is one of the loop's own runs` and `session <id8> was last active before the loop was installed`. A session whose transcript can't be read exits 1 with `improve: can't read session <id8>: <reason>`.

**The configuration.** The run reads `config.toml` again after it takes the lock, and uses that copy: a repo you added or removed since you typed the command counts. If the file is gone or can't be used, `improve review` prints the same line as any command, exit 2, and starts nothing.

**One run at a time.** A review takes the run lock, `worker.lock`, so only one review, background worker or ship runs. If another holds it, `improve review` and `improve ship` print the following to standard error and exit 3 (a `cleanup` holder is waited for up to five seconds first): `A <review|ship|cleanup> started at <time> by <you|a session that ended> is running. Try again when it ends; run improve to see it.` The time is `HH:MM`, or `YYYY-MM-DD HH:MM` when it started on another day. When the holder's process has gone, because its `improve` or worker was killed while a process the agent started still holds the lock, the text ends with ` A process started by the agent may still hold the lock.` A lock file that is empty or can't be read gives `A process started by an earlier run still holds the run lock. Try again when it ends.`

**Before the agent starts.** Each review follows these steps, and each applies to a review you start and to one the background worker starts:

- It makes the run directory, then refreshes each repo's `origin/main` from GitHub once per run, for at most `IMPROVEMENT_LOOP_FETCH_SECONDS` seconds (300 by default). The refresh reads your checkout's `remote.origin.url`, uses `gh`'s credentials and the checkout's own git configuration (but none of your global or system configuration, and no SSH agent), and writes only `refs/remotes/origin/*`. It prunes a remote-tracking branch only when your own `git fetch origin` would. A checkout whose origin isn't on GitHub isn't fetched. Every read of your checkout in a review (the origin URL, the last fetch, your git identity, whether `git fetch origin` prunes) gets `IMPROVEMENT_LOOP_SCAN_TIMEOUT` seconds (20 by default), 64 MiB of output and, on Linux, 1 GiB of memory. A checkout that passes a limit is left out of that review, and of the run's later ones without running git there again: the log says `skipping <path>: git <command> ran out of time after <n> seconds` and the review prints `<repo> wasn't available to the review: <that text>`. When a fetch fails or runs out of time, the review goes on with the refs the checkout has, the agent's `stale_refs` names the repo, and `logs/worker.log` says `couldn't fetch <repo> (<reason>); reviewing against origin refs from <time>`.
- It makes a clone of each configured repo in the run directory from your checkout, at its `origin/main`, with `git init` (no templates), a fetch from your checkout and a checkout, each limited to 600 seconds. A repo with no `origin/main`, or a partial clone that lacks an object its `origin/*` refs reach, can't be cloned, and git never fetches the missing object from a network. Such a repo is left out of that review: the log says `skipping <path>: <problem>` and the review prints `<repo> wasn't available to the review: <problem>`. Hooks, filters and other programs your git configuration names don't run on the repo's files. A shallow checkout can be cloned, and submodules are never fetched.
- Every git fetch or pull the loop runs, `improve ship`'s included, passes `--no-recurse-submodules` and turns off `fetch.bundleURI`, and every push passes `--recurse-submodules=no`, so no command reaches a submodule's own remote or a bundle URI.
- It builds the agent's input. The commits are the ones made while the session ran that no earlier review covered, latest first, labelled as the model's, yours, other people's or `another-session` (see [Who made a commit](#improve-review---dry-run)). Lists are capped (100 commits, 50 open items and 50 saved replies or dismissal reasons, each also limited in bytes), and the whole prompt may not pass 100,000 bytes. What the caps drop is counted in `left_out`. A session whose prompt would still be too large gets a failed note with the cause `input too large`, and no `claude` starts.
- It checks the disk: a review starts only when the state directory's file system has 2 GiB free (`IMPROVEMENT_LOOP_MIN_FREE` sets another number of bytes). Otherwise it prints `improve: only <n.n> GiB are free in <state>; a review needs 2 GiB` to standard error, writes no note and exits 1. What a review then uses isn't limited.

**While the agent runs.** The agent has at most `IMPROVEMENT_LOOP_TIMEOUT` seconds (one hour by default). A valid note is applied whatever the exit status of `claude`, also when the hour ran out; only a missing or invalid note becomes a `failed` note with the cause `no valid note`.

**Stopping.** Ctrl+C (SIGINT) and SIGHUP (a closed terminal) kill the agent's process group, write no note and print `stopped; <id8> wasn't reviewed`, so the session stays eligible; the exit code is 1, and no `Reviewed` line follows. SIGTERM records a failed note with the cause `stopped by SIGTERM` and exits 1; its line `<id8>  failed: stopped by SIGTERM; see <state>/logs/<session id>.log` is the last. The background worker also exits 1 after a stop, and looks no further for queued sessions. None of them starts a background worker for the queued sessions: the next `SessionEnd`, `improve review` or `improve ship` does. A Ctrl+C while the note is being applied appends no note, and the next run records the review as `interrupted`.

**A killed review.** While `claude` runs, the run keeps `active_run.json` in the state directory. If the run is killed (SIGKILL, power loss), the next run, which holds the lock, finds the file and appends a `failed` note with the cause `interrupted`, unless a note for that review exists, and removes the file. So a killed review counts once as a failed run and the session is reviewed again. A file it can't read is removed with the log line `active_run.json couldn't be read; removed`, and no note is written. If the note can't be written, `improve review` prints `improve: couldn't record the interrupted review of <id8>: <error>`, exits 1 and leaves the file.

**After it.** The run applies the note, adds it to `notes.jsonl` with `run` (`review` or `follow-up`), `reviewed_through` (the time of the session's last user or assistant line the review read) and `commits` (each `{sha, repo, by}`), and removes `active_run.json` and the run directory. When applying the note fails with an error, the note is still recorded, with `unapplied` and the error's class and first line, cut to 300 characters; `logs/worker.log` holds the traceback. Such a note counts as reviewed (the session isn't reviewed again for that work) and as a failed run. A note that can't be appended, for example on a full disk, ends the run: `improve review` prints `failed: couldn't record the note: <error>` and still prints its last line. Afterwards `improve review` starts the background worker when sessions are queued, unless a signal stopped it.

### `improve review --dry-run`

Lists the Claude Code sessions a review would cover, and says why it skips each of the others. It reviews nothing, spends no tokens and starts no `claude` or worker. It works inside an agent session. Reviews still start when a session ends, and `improve review` starts them by hand: this command lets you check the choice before the loop uses it. With `--dry-run`, any other argument is an unknown argument.

```
$ improve review --dry-run
Dry run: nothing is reviewed. Run improve review to review these now; a session is also reviewed when it ends.

0b6c2f1e  api  2026-12-23 13:05  would review
    api: 2 by the model, 1 by you, 0 by others, 3 by other sessions
    docs (not configured): 0 by the model, 1 by you, 3 by others
    post-mortem: lines 210, 455
    left out: lines 300-320 (discussion of an item)
    note: only the first 64 folders were read
77aa0d12  skein  2026-12-23 09:12  skipped: no commits by you or the model since it started

Can't read:
91bcd001  no line with a time and a folder

12 sessions idle for more than seven days aren't listed.
4 of the loop's own runs aren't listed.
```

Each session has one line: the first eight characters of its id, its project, when it was last active in your local time, and the verdict. The project is the key of its first repo if you configured it, else the name of the folder of the repo's main checkout, else the name of the session's first folder. Sessions come newest first. The lines under it say what the session did:

- One line for each repo that has commits since the session started: how many were made by the model, by you and by others, and `, <n> by other sessions` (`, 1 by another session`) when a commit belongs to another session of yours. A repo that isn't in your `repos` shows `(not configured)`. Linked worktrees of one repo count as one repo.
- `post-mortem: lines ...` names the lines where the session ran `implementation-post-mortem` or the `post-mortem-analyst` agent, by a `Skill` call, a typed command or an agent call. A line that only mentions one doesn't count, because Claude Code lists every installed skill in each session.
- `left out: lines ...` names the lines of a discussion of an item: from `Improvement loop discussion of item <id>` to the `improve answer <id>` that ends it, or to the end of the session. A review would be told not to review them.
- `note:` says what a [limit](#what-the-dry-run-limits) or a git problem left out.

The verdict is the first reason below that applies, in this order. The list follows the rules of a manual review, which doesn't wait for a session to be idle. A session that qualifies but was active in the last two hours gets ` (active in the last two hours)` after its verdict. `improve review` reviews it anyway, and a review started by the timer, which isn't part of this release, would wait.

| Verdict | When |
| --- | --- |
| `skipped: last active before the loop was installed` | Its last activity is before `installed_at`. |
| `skipped: its last two reviews failed` | Two of its reviews failed since its last review that worked. |
| `skipped: nothing new since its review` | It was reviewed, has no new work and no follow-up is due. New work is a `user` or `assistant` line later than the last review read to (`reviewed_through`, or when that run started). Other lines that are written as a session closes don't count. |
| `skipped: no git repo found in its folders` | None of the folders it worked in is in a git repo that git could read. |
| `skipped: no commits by you or the model since it started` | It was never reviewed, and its repos have no commit by you or the model, on any branch, with an author date from the session's first line until now. A commit that belongs to another session doesn't count. |
| `skipped: no configured repo involved` | None of its repos is configured, and no configured repo is a plugin or a skill, which has `plugin.json`, `.claude-plugin/plugin.json` or `SKILL.md` at its top. For a session never reviewed, only repos with commits by you or the model count. |
| `would review` | None of the above, and the session was never reviewed or has new work. |
| `would review: follow-up` | None of the above, the last review is less than seven days old, and since then somebody committed a change to a file that one of the session's model commits changed. Each session gets one follow-up. Since then means after the time the review read to (`reviewed_through`, or when that run started), and the session's model commits are the ones made up to that time. Only the seven days count from the review itself. |

**Who made a commit.** For a session, a commit gets the first label below that applies:

1. A `Claude-Session` trailer of the commit names the id of a transcript that this run read: `another-session` unless it names this session, which makes it the model's. A trailer that names no transcript read, such as the link to a Claude Code web session that Claude Code adds, decides nothing.
2. A transcript that this run read printed the commit's short sha after a `git commit`: the model's when it is this session's, else `another-session`. A trailer outranks printed output, because a transcript can quote another session's output; without one, a sha printed in two transcripts is the model's in both.
3. It has a `Co-Authored-By` trailer that names Claude or `noreply@anthropic.com`: the model's.
4. Its author address is the repo's `user.email`: yours.
5. Anything else: other people's.

A commit made by another session of yours doesn't qualify this session, doesn't make its repo count, and isn't one of its model commits for a follow-up. A commit labelled yours counts for every session that used the repo. The evidence is the transcripts the selection reads: sessions active in the last seven days, the loop's own runs included. Older transcripts, unreadable ones, those past the 1,000 a run reads and subagent transcripts give none. A commit whose only sign is a `Co-Authored-By` trailer names no session, so it is the model's in every session that used the repo. A repo with no `user.email`, or one longer than 1,000 bytes, has no commits of yours, and an author address over 1,000 bytes is no address. Trailer names match in any letter case. Only branches, tags and remote branches are searched, so commits reachable only from other refs (the loop's `refs/improvement-loop/*`, stashes, git notes and the copies `git maintenance` prefetches) never count, and neither do the loop's `auto-improve/*` branches, in your repo or its remotes. Commits with a message line that starts with `Improvement-Loop:` or `Improvement-Loop-Item:` never count either.

**Sessions it doesn't list.** Sessions last active more than seven days ago, and the loop's own runs (a session whose first folder is under the state directory), are counted at the end. A session whose transcript can't be used is listed under `Can't read:` with the reason: `permission denied`, `not a regular file` (a link, a FIFO or a folder is never followed), `a link to a folder` (a link in `projects/` to a project folder, which isn't followed; an ordinary file there is passed over), `larger than 256 MiB`, `no line with a time and a folder`, `unexpected file name`, or the system's own message. `projects` itself, a project folder it can't list and a transcript it can't examine are named there too, with the reason. A link in `projects/` that the system can't follow, such as one that leads to itself or to where you can't go, is named with the system's reason, and the other folders are still read. Only something that doesn't exist is passed over, a link to nothing included. A change in the transcript format shows up there.

#### What the dry run reads and writes

It reads:

- The transcripts in `<Claude directory>/projects/`, and the modification times of the subagent transcripts beside them. The Claude directory is the one the installer recorded in `claude_dir`, or `~/.claude` when that file is missing or empty. The dry run reads neither `$CLAUDE_CONFIG_DIR` nor `claude_config_dir`, so a repo's settings can't point it at other transcripts. From each transcript it takes each line's time and folder, the short shas that `git commit` printed, the post-mortems and the discussions. A transcript that hasn't changed since the last run (same size and modification time) isn't read again.
- `config.toml`, `state.json` and `notes.jsonl`. It refuses a newer or unusable `state.json` or `config.toml`, as other commands do. Without a usable `installed_at` it exits 2 with `the loop hasn't recorded when it was installed; run improve once, then try again`.
- Git, in each repo a session used, with the settings described under [How ship runs git](#how-ship-runs-git) and with no transport allowed (no network, and no fetch of a missing object in a partial clone), no prompts and no locks. It runs no hook, pager or program that a repo's configuration names, never changes the index, a ref or a file, and ignores the variables git sets for its hooks that name a repo, such as `GIT_DIR` and `GIT_WORK_TREE`. It searches branches, tags and remote branches only, never a `HEAD`. It asks each repo once who you are and for its commits since the earliest session that used it. Which files those commits changed is asked for once for each session that needs a follow-up check, and is dropped after that session's verdict; a repo whose list couldn't be read isn't asked again.

It writes `scan.json` in the state directory, and nothing else: no migration, lock, log line, note, item or `status.json`, and no worker. Two runs at the same time can only lose cache entries, which are read again. If `scan.json` can't be saved, the list is still printed and stderr says so. `scan.json` is only a cache: delete it freely, and a damaged one is read past.

#### What the dry run limits

When a limit is reached, the session is still listed, with a `note:` line saying what was left out.

| Limit | Value |
| --- | --- |
| Transcript size | 256 MiB. A larger one is listed as unreadable. |
| One line | 16 MiB. A longer one is skipped without being read into memory, and keeps its line number. |
| Transcripts per run | The 1,000 most recently active. A run that leaves some unread says `<n> sessions active in the last seven days weren't read: a run reads the 1,000 most recently active within 10 minutes.` (`1 session ... wasn't read` for one), as the last block of the dry run and the first line of `improve review`. `improve review <session>` reads its own session first and outside this limit. |
| The whole selection | 10 minutes (`IMPROVEMENT_LOOP_SELECT_TIMEOUT`, in seconds), for reading transcripts and asking git. A repo not yet asked when the time runs out counts as one whose command ran out of time, with the `note:` `the selection ran out of time before <repo> was read; its commits weren't read`. |
| Folders per session | The first 64. |
| Commit shas, post-mortems and discussions per session | The first 1,000, 100 and 100. |
| Commits per repo | The newest 1,000 since the earliest session that used it. The `note:` is shown whenever the repo had more, on every session that used it, because a commit can print a date other than the one git sorts by, so no printed date can say that nothing was left out. |
| One git command | 20 seconds (`IMPROVEMENT_LOOP_SCAN_TIMEOUT`). A repo that reaches it isn't asked again in that run, from any folder of that checkout, and its sessions say so in a `note:`. Each linked worktree is a checkout of its own, so a hanging repo is tried once for each checkout. |
| One git command's output and memory | 64 MiB of output (stdout and stderr together) and, on Linux, 1 GiB of private memory. A command that passes either is stopped and counts as failed. macOS doesn't enforce the memory limit, so only the output and time limits hold there. |

A git command that fails or is stopped leaves a `note:` on each session whose verdict or counts needed its answer, and on no other. The notes say what wasn't read, for example:

- `git couldn't read its commits for <repo>; its commits weren't read`
- `git didn't answer in 20 seconds for <repo>; the files its commits changed weren't read, so a follow-up wasn't checked` (the commits were read, so the session is still listed with their counts)
- `git couldn't read user.email for <repo>; user.email wasn't read, so your commits there are listed as others'`
- `git couldn't say which repo <folder> is in; its commits weren't read`
- `git couldn't say which repo the configured repo <key> is in, so a repo of this session that isn't known to be configured may be it`, or `git didn't answer in 20 seconds in the configured repo <key>, so a repo of this session that isn't known to be configured may be it`. Each session with a repo that isn't known to be configured gets it, with or without commits in that repo, since the repo could be a checkout of the configured one.

A repo with no `user.email` setting has answered, and gets no note.

#### What the dry run misses

- **A commit made with `git -C <path>` from a folder that is gone or isn't in a git repo.** The session has no repo to look in, so it shows `skipped: no git repo found in its folders`. 2 of 38 sessions on one machine did this.
- **A subagent's commit** whose sha is printed only in the subagent's transcript, with no trailer, is labelled yours, because subagent transcripts give no evidence of who made a commit; they count only for when the session was last active. Such a commit still qualifies the session.
- **A commit made on a detached `HEAD` that no branch or tag contains.** Only refs are searched, so that a loop branch you checked out, in a worktree or not, doesn't count as your work.
- **A commit whose author date is in the session's window but whose committer date is before it**, such as an old commit that was rebased, and any commit that is only reachable through one. Git's `--since` compares the committer date and stops there.
- **A fix from the loop that was merged.** Until `improve ship` marks its squash merge with an `Improvement-Loop-Item:` trailer, the merge counts as your commit in that repo.

### `improve --json`

Prints the loop's summary as JSON, the same document `status.json` holds in the state directory, and works inside an agent session. It never holds text a review, a transcript, GitHub or a marketplace wrote: only numbers, codes, commit ids, times, paths and repo keys.

```json
{
  "schema": 1,
  "generation": 12,
  "paused": false,
  "running": null,
  "items": [
    {"id": 7, "label": "approval", "state": "waiting", "reason": "ready-to-ship", "repo": "agent-foo-plugin",
     "head": "3f2a91c0d4e5b6a7c8d9e0f1a2b3c4d5e6f7a8b9", "protected": false, "github_only": false, "via_agent": false,
     "sessions": ["0b6c2f1e-5a2b-4a8e-9a43-7b1d2f6c9e10"], "project": "agent-foo-plugin", "date": "2026-12-22",
     "pr": null}
  ],
  "upgrades": [],
  "finished": [{"session": "0b6c2f1e-5a2b-4a8e-9a43-7b1d2f6c9e10", "items": [7], "at": "2026-12-22T15:30:00Z"}],
  "warnings": {"unreadable_sessions": 0, "failed_runs": 0, "skipped_repos": 0, "messages": []}
}
```

| Field | Meaning |
| --- | --- |
| `schema` | The document's format, `1`. |
| `generation` | Increases each time the content changes. |
| `paused` | Always `false` in this release. |
| `running` | `null`, or the run that holds the lock: `what` is `review`, `ship` or `cleanup`, `started_by` is `session-end` or `user` (a background worker's review is `session-end`), `started_at` is its start, and `repo` is `null`. |
| `items` | The listed items. `label` and `state` are the words above. `reason` is a code such as `ready-to-ship`, not its text. `head` is the fix's commit, or `null`. `protected` says the fix doesn't merge by itself, because a protected path changed or a file isn't of an allowed kind, and is `null` until checked. `github_only` says the change touches this plugin's own loop files, which only GitHub merges. `via_agent` is `false` until later releases let an agent session send instructions. `sessions` are session ids, `project` and `date` those of the first one, and `pr` is `null` or `{"number": 41, "by_loop": true}`. |
| `upgrades` | Always empty in this release. |
| `finished` | The sessions whose review ended in the last 7 days, with the numbers of the items they made or touched. A `failed` review isn't counted. |
| `warnings` | `unreadable_sessions` is `0` in this release. `failed_runs` counts the `failed` notes and the notes with `unapplied` from the last 24 hours, and `skipped_repos` is the count `improve` prints. `messages` holds codes: `repo-unreadable`, and `claude-dir-mismatch` while the Claude directory a session last reported differs from the one the loop reads. |

### When a repo can't be read

Every command reads each configured repo's quarantine refs and its `origin/main` with local git, and compares them with the items. If any of those reads fails for a repo, because its checkout moved or can't be entered, git errors or `origin/main` doesn't exist, or anything else goes wrong while reading or reconciling it, the loop changes none of that repo's items, and `logs/worker.log` says why. A read that takes longer than `IMPROVEMENT_LOOP_SCAN_TIMEOUT` seconds or prints more than 64 MiB counts as a failed read, so a checkout whose git hangs costs one time limit each time and the other repos are still read. One such repo, or one odd ref in it, never stops the others. The listing then ends with `can't read <repo>, ...; their items are shown as last seen`, and the `SessionStart` message says ``can't read every configured repo - run `improve` ``. When the repo reads again, its items are as they were.

A configured repo that has no `origin/main`, because it has no origin or was never fetched, is unreadable for as long as that stays true. 0.2.81 skipped such a repo without saying so. Run `git fetch origin` in it, or remove it from `repos` (see [config.toml](#configtoml)).

### `improve --help`

Prints help to standard output and exits 0. `improve -h` and `improve help` do the same. Help starts with `improve - propose and ship fixes to your code`, then gives usage, each command and option, the exit codes, examples, the resolved state directory and where this guide is. `-h` or `--help` anywhere after `show`, `dismiss`, `review`, `ship` or `--json` prints help and does nothing else: `improve dismiss 7 --help`, `improve show 7 --json -h` and `improve dismiss 7 "a reason" --help` print the main help, and a `-h` or `--help` after `ship` prints ship's help. A flag before the command works too: `improve --help ship` prints ship's help and `improve -h dismiss` the main help. Nothing is dismissed or shipped. It changes nothing and works when the loop isn't configured and inside an agent session.

`improve ship --help` (or `-h`) explains what ship does, in order, which changes you merge yourself, that it must run in your own terminal, and its exit codes. It never ships.

Any other argument exits 2 with a message that names it:

```
$ improve sihp
improve: unknown argument: sihp; run `improve --help` for usage
```

If the loop isn't installed, `improve` prints `improvement loop not configured; run install.py (see the guide)` to standard error and exits 2. (0.2.81 exited 0, so a script couldn't tell "no items" from "not installed".)

#### Exit codes of `improve`

| Code | Meaning |
| --- | --- |
| 0 | Done, or nothing to do. Listing, `show` and `dismiss` exit 0 when they worked. |
| 1 | `improve` couldn't read or write a file in the state directory, for example because of its permissions or a full disk. It prints one line and no traceback. For `ship`, see [ship's exit codes](#ships-exit-codes); for `review`, see [its exit codes](#improve-review). |
| 2 | Wrong arguments, an unknown item, a command that isn't allowed in an agent session, a missing tool, an unsupported platform, a state directory in a temporary area, the loop not being installed, or state that `improve` can't use (see [Troubleshooting](#troubleshooting)). |
| 3 | `improve review` or `improve ship` found a review, a worker or another ship running. |

`improve` checks, in order: help, the arguments, whether this is an agent session, the platform, the state directory's location, whether the loop is installed, and then the state files. The first problem it finds is the one it reports.

### `improve ship`

Publishes every prepared fix that you haven't dismissed. It doesn't ask which, so read them first with `improve show`. Run it in your own terminal. It pushes branches, opens and merges pull requests and edits the marketplace, so it's the only part of the loop that does any of that. A **ready branch** below is a fix's quarantine ref that is ahead of `origin/main` and has no entry in `published.json`, which means ship hasn't pushed it.

**Before it starts**, ship checks, in this order:

1. `git` and `gh` are on `PATH` (exit 2 if not).
2. The test sandbox can run the test interpreter and `git` (exit 2 if not). On Linux, an interpreter or `git` installed in a directory the sandbox hides, such as your home, stops ship here.
3. No review or background worker is running (exit 3, with [the lock text](#improve-review) that says what runs, since when and who started it). Ship holds the worker's lock while it runs, so a worker never imports a branch halfway through a ship. When the holder is a short sweep, ship waits up to five seconds for it instead.
4. The marketplace checkout is on `main`, has no uncommitted or unpushed changes and holds a readable `marketplace.json` (exit 1 with `cannot ship: ...`).
5. `published.json` parses (exit 1 with `cannot ship: ...`). Ship would otherwise write it from nothing and lose the record of what it pushed.

**Then it sweeps dismissed fixes, and settles pushed branches**, so an earlier merge is bumped before a newer one (see [Running ship again](#running-ship-again)), **and handles each ready branch in order:**

1. **Scan.** It scans the branch name, its commits and the committer identity for private text, and refuses a branch that adds, modifies, deletes or renames anything under `.github/`, or puts a link or file named `.github` there, in any letter case. This happens before any `gh` call names the branch. It also refuses a branch whose `plugin.json` or `.claude-plugin/plugin.json` isn't a regular file (a symbolic link, for example), because ship writes the manifests as it settles the version, and it never follows a link when it does: `failed: ... is not a regular file in the branch`.
   The scan reads each commit three ways: as `git log` prints it, as the raw bytes ship pushes, and as the paths it changes, unquoted. Git's own quoting writes a non-ASCII letter as digits, which can hide a private word beside it. A commit the scan can't read as text is blocked as `privacy`: one with a NUL byte, or with a header other than `tree`, `parent`, `author`, `committer` and a signature's `gpgsig`, `gpgsig-sha256` and `mergetag`, such as a declared `encoding`. Git adds that header to every commit it makes when your `i18n.commitEncoding` is set to anything but UTF-8, so with that setting each commit is blocked as `privacy`; set it to UTF-8, or unset it, in the git configuration the loop's commits are made under. A signed commit passes. The scan covers the commits ship pushes, and runs again after the rebase.
2. **Prepare.** It creates the branch in your checkout from its quarantine ref. In a temporary worktree it rebases the branch onto `origin/main`, dropping merge commits whatever your `rebase.rebaseMerges` says, so what it pushes is the linear history it scans and tests. The rebase moves no other branch, whatever your `rebase.updateRefs` says, so a fix built on one of your own branches leaves that branch where it was. A commit a merge brought in is scanned and pushed as a commit of its own, and the scan reads root commits whatever your `log.showRoot` says. If `origin/main` released a version meanwhile, it moves the branch to the next patch version above it. It checks that both manifests agree and are above `origin/main`'s.
3. **Test.** It runs the branch's tests inside an [OS sandbox](#the-ship-test-sandbox), when the repo has a `tests/` folder. With the Python the installer recorded, it runs `python -B -m unittest discover -s tests` and the same with `-p "*_test.py"`. A run that finds no tests passes, and each run is limited to 30 minutes. After each run, however it ended, ship kills the process group the tests ran in, so nothing they left behind in it keeps running. This sandboxed run is the merge gate; the headless session's own test runs are advisory.
4. **Scan again, then push.** It scans again, records the branch in `published.json` as pending, pushes it without tags, and clears the pending flag. The push never replaces a same-named branch already on the origin: it fails unless your branch fast-forwards it.
5. **Open a pull request.** Every `gh` call names your checkout's `origin` repository, and pull requests from forks are ignored.
6. **Merge, unless you must.** If every changed file is of an [allowed kind](#changes-you-merge-yourself) and no manual-merge rule applies, it squash-merges the pull request. Otherwise it reports `awaiting manual merge` and stops there.
7. **Update the marketplace.** It pulls the marketplace with `--ff-only`, points each matching entry at the merge commit, commits and pushes. It never moves an entry back to an older commit: an entry already at a later commit counts as bumped, and an entry unrelated to the merge commit stops the bump. If no entry matches the repo, ship says so and doesn't bump.
8. **Clean up.** It deletes the branch on the origin and in your checkout, and the quarantine ref. A failed origin deletion is only reported, and after a merge, a quarantine ref that holds later commits is kept (see [Running ship again](#running-ship-again)).

If a step fails before the push succeeds, ship removes the branch and the pending record again, so your checkout keeps nothing from the failed ship. The quarantine ref stays, so you can ship again.

When ship finishes, it sweeps once more after it lets go of the lock, in case you dismissed a fix while it ran, and starts the worker if sessions were queued while it ran.

**Ship records each outcome on the branch's item**, before step 8 deletes the refs, so the list tells the truth at every point:

| Outcome | The item becomes |
| --- | --- |
| The pull request is open and waits for you | `waiting`: `pull request open`. Ship records this as soon as the pull request exists. |
| Merged, and the marketplace now points at the merge | `done`: `merged`. |
| Merged, and the marketplace update failed | `merged`: `merged; marketplace not updated`. Run `improve ship` again to retry it. |
| The pull request closed without a merge | `open`, a finding again, with its change cleared once ship has deleted the branch. |
| Merged, but the quarantine ref holds commits made afterwards | `waiting`: `changed since your OK`. Those commits haven't shipped. |

A branch with no item records nothing. A dismissed item stays dismissed whatever ship does. Ship asks whether the item was dismissed before it runs the branch's tests, again before the push, between the push and the pull request, and before the merge, and stops when it was; a dismissed branch's tests never run. It says what had been published: `skipped: dismissed while it shipped; nothing was published`, or that the branch is pushed to origin with no pull request, or that the pull request is open and stays unmerged. If the items can't be read at one of those points, ship stops there too, with a `failed:` line that says so, and the next `improve ship` settles what was published. A dismissal doesn't stop a ship after the merge, so a merged fix still gets its marketplace step.

Each branch prints `<repo> <branch>: <outcome>`, with control characters removed. An outcome can continue on the lines after it, with their line breaks kept and each indented by four spaces: a test failure adds the end of the test output, and a failed rebase or push quotes git's own message, which often takes several lines. The indent means no line of that output can pass for another branch's outcome line. Some examples:

```
agent-foo-plugin auto-improve/agent-foo-plugin-20261222153012: merged https://github.com/you/agent-foo-plugin/pull/41; marketplace committed and pushed: Ship foo 0.4.8
agent-bar-plugin auto-improve/agent-bar-plugin-20261221094455: awaiting manual merge: https://github.com/you/agent-bar-plugin/pull/17; reason: changes an agent definition agents/reviewer.md; the change needs a manual merge
agent-foo-plugin auto-improve/agent-foo-plugin-20261220101500: failed: tests failed: -m unittest discover -s tests
    FAIL: test_gate (tests.test_gate.GateTest.test_gate)
    ...
agent-baz-plugin auto-improve/agent-baz-plugin-20261219170000: failed: blocked: privacy (<what the scan found>)
```

#### Running ship again

`improve ship` also settles branches an earlier ship pushed. It reads each one's pull request:

| Pull request state | What ship does |
| --- | --- |
| None, and the origin branch is still what ship pushed | Opens the pull request, once the branch's tests pass again in the sandbox, and continues as for a ready branch. |
| None, the record is still marked pending, and the push never reached the origin (an earlier ship was cut off before its push finished) | Ships the branch again as ready. |
| None, in any other case: the branch is gone from the origin or isn't the commit ship pushed | Fails with `published branch has no PR`. Ship pushes nothing. See [Troubleshooting](#troubleshooting). |
| Open | Reports `awaiting manual merge` with the reason, and any later commits the pull request doesn't include. A pull request whose merge failed earlier shows `merge failed earlier`. |
| Merged | Updates the marketplace and cleans up. This includes one whose marketplace update failed earlier. A quarantine ref with commits after the merged pull request is kept, and ship reports it. |
| Closed without merge | Deletes your checkout's branch and the quarantine ref, and leaves the origin branch alone. Its item becomes an open finding. |

#### Changes you merge yourself

`improve ship` merges a fix by itself only when every file it changes is of an **allowed kind**, listed below, and none of the manual-merge rules after the table applies. For any other fix, ship opens the pull request, prints its URL and leaves the merge to you. `improve` lists a fix with a file outside the allowed kinds as `waiting: changes files you merge yourself`. One that trips a manual-merge rule lists as `waiting: changes a protected path`. `improve show` prints the exact reason for either, and a reason of the first kind ends with `which doesn't merge by itself`.

Start a new Claude Code session after `claude plugin update` and before you run `improve ship`. Until a session starts, `improve` still runs the version you had. Versions before 0.3.3 let more fixes merge by themselves.

**The allowed kinds.** A repo is a **plugin** when the commit the fix is based on holds `plugin.json` or `.claude-plugin/plugin.json` as a regular file, and **ordinary** otherwise. Today ship needs a manifest (see [limits today](#limits-today)), so the plugin rows decide. Every row needs the file's status and its mode before and after, as git stores them.

| Repo kind | What changes | Path | Mode before and after | Also required |
| --- | --- | --- | --- | --- |
| Plugin | An existing file is edited | Under `skills/`, `guides/` or `docs/`, ending in `.md` | `100644` and `100644` | The text conditions below |
| Plugin | An existing file is edited | `plugin.json` or `.claude-plugin/plugin.json` | `100644` or `100755`, the same on both sides | Only the value of `version` differs |
| Ordinary | An existing file is edited | Under `docs/`, ending in `.md` | `100644` and `100644` | The text conditions below |
| Plugin or ordinary | A new file is added | Under `tests/`, named `test_*.py` or `*_test.py`, with every character of the path in ASCII | None before, `100644` after | Nothing more |

A new test file merges only as a regular file. Git calls `100755` regular too, but a new executable file is a script, so it waits. A new test whose path has a character beyond ASCII waits too, because a file system that treats two spellings of a name as one could let it replace an existing test. Here is how the loop reads the table:

- **What it reads.** One list of the files that differ between the commit the fix is based on and the fix's head, with each one's status and modes (`git diff --raw`). Ship rebases first, so for ship the base is the tip of `origin/main`. The one exception is a branch that an earlier ship pushed and that has no pull request yet. Ship checks it against its merge base with `origin/main`, which is the old tip when `origin/main` has moved on. For an `.md` file it also reads both versions as git stores them. It reads nothing from a checked-out file, and your git settings change nothing it reads, the order of the list included. A setting that shows paths relative to a folder doesn't hide a change outside that folder either.
- **Renames.** Rename detection is off, so a rename is a deletion and an addition, and both wait. A renamed test waits too, and so does a renamed document.
- **Paths.** A path is compared as git stores it, byte for byte, letter case included: `Docs/a.md`, `docs/a.MD` and `skills/x/README.MD` wait. Its first part must be the folder itself, so `plugins/x/skills/a.md` and `.claude/skills/a.md` wait. Any depth below counts: `skills/x/references/a.md` is allowed. A path that isn't UTF-8, or that has an empty, `.` or `..` part, waits.
- **Repo kind.** The commit the fix is based on decides the kind, never the fix. A fix that adds a manifest leaves the repo ordinary, and the new file waits. A repo with a `SKILL.md` at the top and no manifest is ordinary too, so its `SKILL.md` waits.
- **Version bump.** Only the value of `version` may differ, so a change to `name`, `description` or any other key waits, as does a `version` that one side lacks. The loop reads both files strictly as JSON and compares what they mean, so white space and key order don't count. Ship's own version bump is one. Ship checks that the version rises, as before. The reason for another key is `changes <key> in <manifest>`, naming the first such key in code point order.
- **Anything else waits.** A file that no row matches waits, whatever its status or mode: a deleted file, a file that becomes a link or a submodule, a mode change, a link or a submodule that is added or moved. So do an empty list, a list the loop can't parse, and a manifest that isn't a JSON object on either side. If git can't read the list or an `.md` file, the check doesn't run: ship stops that fix with `could not read <path>` or `could not list the changed files` before any merge, and the next `improve` tries again.
- **The reason.** It names the first file that fails, in order of path bytes: `adds <path>`, `deletes <path>`, `changes the type of <path>`, `changes the mode of <path>` or `changes <path>`, then `, which doesn't merge by itself`. A path that isn't UTF-8 is shown with its undecodable bytes escaped.

**The text conditions.** A `SKILL.md` can register hooks, grant tools and run shell commands before Claude sees it. The docs don't say whether other `.md` files are read that way, so the conditions apply to every `.md` row, in both repo kinds. They are checked on the bytes of both versions, in this order, and the first that fails gives the whole reason:

1. **Not a script.** Neither version starts with a number sign and an exclamation mark, the mark of a script. The reason is `changes the script <path>`.
2. **Readable.** Each version is valid UTF-8, holds no NUL byte (so UTF-16 waits) and isn't in doubt about its frontmatter. The reason is `changes <path> in a form the check can't read`.
3. **Frontmatter unchanged.** Frontmatter is the block at the very top of a file, from a first line `---` through the next line that is exactly `---`. Both versions have none, or both have it and it is the same bytes, a change of line ends included. A fix to a skill's `description` therefore waits. The reason is `changes frontmatter in <path>`.
4. **No command that runs on load.** The new version holds neither form that makes Claude Code run a shell command as it loads a file: an exclamation mark right before a backtick, or a fence of three backticks or three tildes followed by an exclamation mark, with any white space between. White space here is every character that Python's `str.isspace()` accepts (spaces, tabs, line breaks, form feeds, a no-break space and the other Unicode spaces), plus U+FEFF, the byte order mark, which JavaScript counts as white space. A zero-width space (U+200B) is not white space. The loop reads the whole file, frontmatter included, and ignores lines, code spans and fences. A command the old version already held still waits, and so does a file that only describes the syntax. The reason is `changes <path> with a command that runs on load`.

A version has no frontmatter when it is empty or starts with a printable ASCII character other than `-`. It is in doubt when it starts with a `-` that isn't a closed frontmatter (`--- ` with a trailing space, `---yaml`, a carriage return after `---`, an opening `---` that is never closed, a list item), with a space, tab or line break, with another control character, or with a byte above 127, such as a byte order mark. It is also in doubt when its frontmatter holds nothing but white space (as defined in condition 4) between the two `---` lines, whether empty or not, because a reader that skips that part could end the frontmatter at a later `---` and take lines a fix added for frontmatter. The loop compares only these bytes. A reader that ends the frontmatter sooner than the loop does is covered, because it reads only bytes the loop compared. A reader that ends it later, for some other reason, is a risk the loop can't rule out. See [Known risks](#known-risks).

**What else holds a fix back.** A fix of the allowed kinds still waits, as `waiting: changes a protected path`, when one of the rules below names it. They are the rules the loop had before the allowed kinds, and they give the more specific reason. They also catch what the allowed kinds can't see inside an allowed file: this plugin's own `.md` files, such as the setup skill under `skills/`, an `.md` file that the base manifest registers (an agent under `skills/`, for example), an edit of a file that has a letter-case twin, and a removed `deny` line. Private text is not one of them: the privacy scan blocks that fix, and `improve` lists it as `blocked: contains private text`.

| Rule | Example reason |
| --- | --- |
| Any change to the guard hooks `hooks/shell_guard.py`, `hooks/read_gate.py` or `hooks/gate_rules.py`, wherever they sit | `changes guard hook hooks/shell_guard.py` |
| The loop's own files: `hooks/hooks.json`, `hooks/hook_end.py`, `hooks/hook_start.py`, anything under `loop/`, and the setup skill (under `claude/skills/improvement-loop-setup/`, or its former place `skills/improvement-loop-setup/`). A rename out of either place counts too. | `changes the improvement loop's own file loop/improve.py` |
| Anything under `hooks/`, or a file named `.mcp.json` or `.lsp.json` | `changes a hook, MCP or LSP registration hooks/record.py` |
| Anything under `agents/` or `codex/agents/` | `changes an agent definition agents/reviewer.md` |
| A deleted test file, a test file whose type changes (a link put in its place), or a test file, or a file the tests need, renamed or moved to where the tests may no longer find or run it, such as `tests/test_gate.py` to `checks/gate_old.py` or to `tests/helper.py`. Every renamed test file must land, in its own directory, on a name that `python -m unittest discover` imports, whatever its old name was, so `tests/helper.py` can't become `tests/util.py`, since a test may import the helper under its old name. An `__init__.py` under `tests/` may only keep its name and directory: renaming or moving `tests/sub/__init__.py` needs a manual merge, because discovery enters no directory without one. No test file may be renamed to an `__init__.py` either, such as `tests/test_gate.py` to `tests/__init__.py`, because discovery runs no test of it and the tests in the file stop running. Any other move needs a manual merge too: to another directory, even `tests/old/test_gate.py` or `docs/tests/test_gate.py`, or to a name discovery skips, such as `tests/test_gate-old.py` (a hyphen) or one that doesn't start with `test` or end with `_test.py`. | `deletes test file tests/test_gate.py`, `changes the type of test file tests/test_gate.py`, `renames test file tests/test_gate.py to checks/gate_old.py, where the tests may no longer find or run it` |
| A file that the base manifest registers under `hooks`, `mcpServers` or `lspServers`. A command that names a file after the plugin root counts, in any spelling: `${CLAUDE_PLUGIN_ROOT}` or `$CLAUDE_PLUGIN_ROOT`. The loop doesn't cut the string into paths. For each changed path, and each directory above it, it looks for the plugin root followed by that path in every string the base manifest registers. Quotes and backslashes are removed from the string and from the changed path, so a file whose own name holds a quote or a backslash is found too, and `//` and `/./` are resolved. A `/../` is resolved one at a time, and the string is searched before the first and after each, because resolving can join two arguments and erase a path that was there, as in `${CLAUDE_PLUGIN_ROOT}/scripts/guard.sh ../../lib/x`. A string with more than sixteen is searched after each of its first sixteen and once more with up to sixteen nested levels resolved. Only the next character has to end the name, so a space in the path, quotes in any nesting, or a `:`, `,`, `;`, `=` or `&&` beside it hide nothing, as in `bash -c "\"${CLAUDE_PLUGIN_ROOT}/my scripts/guard.sh\""` or `--config=${CLAUDE_PLUGIN_ROOT}/x`. A string that names only the plugin root protects nothing more. A match only means a manual merge, so the loop reads such a reference generously. A relative path after a change of directory isn't followed: with `cd ${CLAUDE_PLUGIN_ROOT}/servers/api && node ../../dist/index.js` registered, everything in `servers/api/` is protected but `dist/index.js` isn't. 0.2.81 misses it too. | `changes <path>, which the base manifest registers` |
| A change in the parsed value of any key of `plugin.json` or `.claude-plugin/plugin.json` other than `name`, `version`, `description`, `author`, `homepage`, `repository`, `license` and `keywords`, such as `hooks`, `agents`, `mcpServers` or `lspServers`. The loop compares what the manifest means at `origin/main` and at the branch, not how its lines read, so an escaped key name or a reordered object changes nothing. | `changes hooks in plugin.json, which can add something Claude Code loads or runs` |
| A manifest that is not a regular file, or that doesn't parse as a JSON object (an unfinished file, a key named twice, nesting too deep to read, `NaN` or `Infinity`, text that isn't UTF-8, or anything before the text but JSON's own white space, such as a byte order mark or a no-break space) | `plugin.json is not a regular file`, `plugin.json does not parse as a JSON object, so its changes can't be checked` |
| A changed path that is a manifest's, or the `.claude-plugin` directory's, in another letter case, such as `.claude-plugin/Plugin.json`, `Plugin.JSON` or a link named `.Claude-Plugin`, whatever it holds: a case-insensitive file system treats it as the manifest | `changes .claude-plugin/Plugin.json, which names a manifest in another letter case` |
| A changed path that, or whose directory, differs from another path or directory of `origin/main` or of the branch only in letter case, such as `.claude/Settings.json` beside `.claude/settings.json`, `Docs/other.md` beside `docs/guide.md`, or `DOCS` beside the `docs/` directory: a case-insensitive file system treats the two as one, so the change could replace the other's content, whatever it holds. Editing or deleting a file counts too when `origin/main` already holds it beside its twin, such as `.claude/Settings.json` beside `.claude/settings.json`, because a case-insensitive checkout holds only one of the two. A directory twin that both `origin/main` and the branch hold needs nothing, or every edit below it would: `docs/one.md` beside `Docs/two.md` doesn't make an edit of `docs/one.md` a manual merge. | `changes .claude/Settings.json, which differs from .claude/settings.json only in letter case` |
| A removed line that contains `deny`, in any file, including one git would call binary, or a JSON `deny` value that loses an entry. A JSON file that holds a `deny` value counts as weakened when the branch deletes it, renames it (nothing reads a settings file under another name), or replaces it with a file that doesn't parse. A changed JSON file that doesn't parse at `origin/main` (a key named twice, a comment, `NaN`, text that isn't UTF-8) can't be compared, so it counts when its text mentions `deny` at all, also with a NUL between the letters, as UTF-16 text has. | `removes a deny line: ...`, `weakens a deny rule in <file>` |

Renames are detected, so moving a protected file away still counts as changing it, and both sides of a rename are checked against every rule above. A path is compared whatever its letter case (`Hooks/hooks.json`, `.MCP.json` and `.GitHub/` count like the lower-case names, since a case-insensitive file system treats them alike). A changed path that is a protected directory, or a parent of one, also counts: a symbolic link, a submodule or a file put in the place of `hooks/`, `agents/`, `codex/agents/` (or `codex/`), `loop/`, a setup skill's directory (or `claude/skills/` or `claude/`) or a path the base manifest registers replaces everything under it. For `.github/`, which blocks instead of needing a manual merge, the same rules apply. The loop reads each changed path from NUL-separated git output and strips nothing from it, so a name that starts or ends with a space, or holds a tab or a newline, is checked exactly as git stores it, and your `core.quotePath` setting changes nothing. A diff is read by its structure and split at newlines only, so a changed line that starts with `--` or holds an unusual line separator can't pass for a header or hide a line. JSON in these checks is read strictly, as the file's exact bytes: a reader more lenient than the one that uses the file would see rules the other doesn't. A branch you merge yourself still gets its tests run and its version checked before ship pushes it, except one with a linked manifest, which ship refuses.

#### Ship's exit codes

| Code | Meaning |
| --- | --- |
| 0 | Every branch was merged or left for you to merge, or none was ready. |
| 1 | A branch failed or was blocked, a branch ended in an unintended state (such as kept local commits after a merge), or the marketplace checkout can't take a bump. |
| 2 | `git` or `gh` is missing, the test sandbox can't run the tests, or ship was run inside an agent session. Wrong arguments to `improve` also exit 2. |
| 3 | A review, the background worker or another ship is running. Try again later. |

#### Inside an agent session

`improve ship`, `improve dismiss` and `improve review` (without `--dry-run`) refuse to run when the environment variable `CLAUDECODE` is set. They exit 2 and ask you to run them in your own terminal. This check stops an agent from pushing or discarding a fix by mistake. It isn't a barrier: an agent that removes the variable gets past it, and other hosts don't set it. Listing, `improve show`, `--json`, `improve review --dry-run` and help still work inside an agent session.

### Review a branch before you ship it

`improve ship` merges any fix of the allowed kinds that no manual-merge rule flags, with no human review. Read what the loop prepared first. `improve show <id>` prints the change and its diff. To read it with git instead, run these in your own checkout; `<repo>` and `<suffix>` are as in the discard command above.

```sh
git -C <your checkout> diff refs/remotes/origin/main...refs/improvement-loop/quarantine/<repo>/<suffix>
git -C <your checkout> log refs/remotes/origin/main..refs/improvement-loop/quarantine/<repo>/<suffix>
```

`improve show` prints the review's summary and its own test result. The matching note in `notes.jsonl` explains why the loop made the change, and records the same test result in its `tests` field.

## What you can turn on, off or change

| You want to | How |
| --- | --- |
| Turn the loop on | Install it. Until `config.toml` exists, both hooks do nothing. |
| Turn the loop off | Uninstall it. See [Uninstall](#uninstall). |
| Add a repo or change the marketplace | Run the installer again with the new paths. It validates them and merges them into `config.toml`. You can also edit `repos` and `marketplace` there, which skips that validation. |
| Remove a repo | Delete its path from `repos` in `config.toml`. The installer can't remove one, and the loop has no command for it yet. The repo's items stay on the list; dismiss them. |
| Choose the review model | Add `model = "<model name>"` to `config.toml`. The default is `claude-opus-5-5`. The value goes to `claude --model`. |
| Move the state directory | Set `XDG_STATE_HOME`, then install again. A loop installed under the old location stays there, and the hooks look only at the new one. Your items stay in the old directory too. |
| Allow longer or shorter reviews | Set `IMPROVEMENT_LOOP_TIMEOUT` to a number of seconds. Set it in the environment that starts Claude Code, for workers the `SessionEnd` hook starts, and in the shell where you run `improve review` or `improve ship`. See [Token use and the time limit](#token-use-and-the-time-limit). |
| Allow more or less time to read a review's clone | Set `IMPROVEMENT_LOOP_IMPORT_TIMEOUT` to a number of seconds (default 300), where you set `IMPROVEMENT_LOOP_TIMEOUT`. It limits only the worker's fetch of the branches a note names. |
| Queue sessions without starting reviews | Set `IMPROVEMENT_LOOP_SPAWN=0` in the environment that starts Claude Code, for the `SessionEnd` hook, and in the shell where you run `improve`, including `improve dismiss` and `improve ship`. Sessions are still queued, but none of them starts the worker. If one doesn't have the variable, it starts a worker for any queued session, and that review uses your tokens. |

### config.toml

The hooks and `improve` read `config.toml` each time they run. The worker reads it once when it starts, so an edit reaches the sessions it reviews only on its next run. Keep it valid TOML. It looks like this:

```toml
model = "claude-opus-5-5"
installed_at = "2026-12-23T18:00:00+00:00"
repos = ["/home/you/src/agent-foo-plugin", "/home/you/src/agent-bar-plugin"]
marketplace = "/home/you/src/agent-plugin-marketplace"

[repo."/home/you/src/agent-foo-plugin"]
key = "agent-foo-plugin"
ship = "prepare"

[repo."/home/you/src/agent-bar-plugin"]
key = "agent-bar-plugin"
ship = "prepare"
```

| Key | Meaning |
| --- | --- |
| `model` | Optional. The model for reviews. |
| `installed_at` | Set once, by the installer or by the first command that loads the loop's state after an upgrade. |
| `repos`, `marketplace` | The repos and marketplace the loop may change, as in 0.2.81. A rollback to 0.2.81 reads these two. |
| `[repo."<path>"]` | One table per repo in `repos`, added automatically. `key` is the repo's directory name, which the loop uses in refs and file names and never changes. |
| `ship` | Written as `prepare`. **No effect yet.** Later releases read it. `improve ship` ships every prepared fix when you run it, and nothing is pushed or merged by itself, whatever it says. Leave it alone. |
| `hold` | Not written by this release; a later release reads it. |

The installer and every `improve` command that writes `config.toml` load it, change only their own keys and write the whole file back. They keep every other key, so a `model` you set survives. **Comments in `config.toml` are not kept**: the first rewrite drops them. They can rewrite only strings, integers, booleans and lists of strings, and the `[repo]` tables. A key with another kind of value, such as a decimal number, a date or a table that isn't `[repo]`, makes the command exit 2 with `config.toml has a value improve can't rewrite: <key>`, and leaves the file alone. That includes a top-level `repo = "..."` or a `[[repo]]` array, and a `repos` list that holds anything but strings: none is replaced or dropped. The installer treats a path spelled differently (`/a/x/`, `/a//x`) as the repo already listed. A `config.toml` that doesn't parse is treated the same way: the command names the file and changes nothing.

### Environment variables

| Variable | Read by | Effect |
| --- | --- | --- |
| `XDG_STATE_HOME` | Installer, hooks, worker, `improve` | Base directory for the state directory. |
| `HOME` | The same | The default state location, the `improve` command's location, and the credential files the review session may not read. |
| `IMPROVEMENT_LOOP_TIMEOUT` | `improve review`, worker | Seconds one review may run. A positive whole number; anything else means 3600 (one hour). A background worker inherits it from whatever started it: the `SessionEnd` hook, `improve review` or `improve ship`. |
| `IMPROVEMENT_LOOP_IMPORT_TIMEOUT` | Worker | Seconds the worker may spend reading one clone of a review (one `git fetch` of a branch the note names). A positive whole number; anything else means 300 (five minutes). Only that read is limited. When it passes, the fetch and everything it started are killed, and the repo's import fails. |
| `IMPROVEMENT_LOOP_FETCH_SECONDS` | `improve review`, worker | Seconds the refresh of one checkout from GitHub may run before a review. A positive whole number; anything else means 300. |
| `IMPROVEMENT_LOOP_MIN_FREE` | `improve review`, worker | Bytes that must be free in the state directory before each review. A positive whole number; anything else means 2147483648 (2 GiB). |
| `IMPROVEMENT_LOOP_SPAWN` | `SessionEnd` hook, bare `improve`, `improve dismiss`, `improve ship` | `0` stops whichever of them sees it from starting the worker. Bare `improve` and `dismiss` start one only after a sweep that may have turned a worker away. |
| `IMPROVEMENT_LOOP_CLAUDE` | `improve review`, worker | The command that starts Claude Code, split like a shell command line. The default is `claude`. The worker adds its own arguments after it. Like `IMPROVEMENT_LOOP_TIMEOUT`, it comes from the environment of whatever started the worker. |
| `CLAUDECODE` | `improve ship`, `improve dismiss`, installer | Set by Claude Code. Ship and dismiss refuse to run when it's set and not empty. The installer uses it to tell a Claude Code session from a Codex one. |
| `CODEX_THREAD_ID` | Installer | The installer refuses to install or discover when this is set and `CLAUDECODE` isn't. |
| `CLAUDE_PLUGIN_ROOT` | `SessionStart` hook | Set by Claude Code. The hook records it in `plugin_root` when the rule under [When reviews start](#when-reviews-start) allows. |
| `CLAUDE_CONFIG_DIR` | Installer, `SessionStart` hook | Where Claude Code keeps its plugins and transcripts; `~/.claude` when unset. The installer records it in `claude_dir` when it is an absolute path of one line, and `improve review`, `improve review --dry-run` and the headless `claude` use only that record, never the variable. The hook compares it with the record, and records only a plugin folder under the recorded directory's `plugins/`. |
| `IMPROVEMENT_LOOP_SCAN_TIMEOUT` | `improve review`, `improve review --dry-run` | Seconds one git command may run while it reads a repo or your configured checkouts. A positive whole number; anything else means 20. |
| `IMPROVEMENT_LOOP_SELECT_TIMEOUT` | `improve review`, `improve review --dry-run`, worker | Seconds the whole selection may take, reading transcripts and asking git. A positive whole number; anything else means 600. |
| `TMPDIR` | Installer, worker, `improve` | Counts as a temporary area the state directory can't be in. |
| `SSH_AUTH_SOCK` | Worker, `improve ship` | Removed from the headless session and from ship's sandboxed tests. No review's clone uses it, since a clone is made from your checkout, and the refresh from GitHub doesn't get it. `improve ship`'s own `git` commands inherit it, as they inherit your other credentials. |

Every loop process (`improve`, the worker, the installer and both hooks) drops the `GIT_*` variables a user doesn't need before it starts anything, keeping `GIT_SSH`, `GIT_SSH_COMMAND`, `GIT_SSH_VARIANT`, `GIT_ASKPASS`, `GIT_SSL_CAINFO`, `GIT_SSL_CAPATH`, `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM`, `GIT_CONFIG_NOSYSTEM` and the author and committer names and addresses. So an exported `GIT_DIR` or `GIT_CONFIG` can't make a clone step change another repository.

The loop sets two variables itself. `IMPROVEMENT_LOOP_WORKER=1` marks the headless session, so the hooks do nothing there. `IMPROVEMENT_LOOP_SHIP_SANDBOX=1` marks a branch's tests under ship. The test suite uses a third, `IMPROVEMENT_LOOP_ALLOW_TEMP_STATE=1`, to keep state in a temporary directory. It turns off a safety check, so don't set it yourself.

Every git command the loop runs, in the worker, in `improve` and in ship, also gets `GIT_NO_REPLACE_OBJECTS=1`, so a replace ref can't show a commit as another. Your own programs, and the tests that ship runs, don't get it. Only the worker's fetch from a review's clone also sets `GIT_NO_LAZY_FETCH=1`, on the clone's side: a clone that lacks an object never fetches it from its own remote, which could run a program the agent configured there. Your checkout, a partial clone included, keeps git's behavior and fetches what it needs. A git older than 2.45 doesn't know that variable.

## When reviews start

The `SessionEnd` hook runs each time a Claude Code session ends. It queues the session and starts the worker when all of these hold:

- The loop is installed, which means `config.toml` exists.
- The session had at least two user turns. A turn counts when you typed text; tool results alone don't.
- The session's working directory isn't inside the system temporary directory, `/tmp`, `/private/tmp` or the session's scratchpad directory.
- The session isn't one of the loop's own headless sessions.

Anything else is skipped silently. A session you resume and end again is queued again and reviewed again.

If the `python3` that runs hooks is older than 3.11, the `SessionEnd` hook can't load the loop. It queues nothing and tries to record the error in `logs/hook_end.log`, and the `SessionStart` hook warns you.

One run holds the lock at a time, whether it is a background worker, `improve review` or `improve ship`. A second worker that finds the lock held exits, and the first picks up what was queued meanwhile. The worker reviews each queued session as `improve review <session>` would: it finds the session in the Claude directory the installer recorded, and a session with no transcript there, one of the loop's own runs, one last active before the install, or one whose last two reviews failed goes to `queue/failed/` with a line in `logs/worker.log`. A session with nothing new to review is deleted from the queue. A missing tool, a sandbox that can't start or too little disk space leaves the queue as it is and ends the worker. The worker also refuses to run when the state directory is in a temporary area, and records why in `logs/worker.log`. It exits before it starts Claude, leaving the queue as it is, when `state.json` or `config.toml` doesn't parse, when `state.json` holds an item of the wrong shape, when the state is from a newer plugin version than the worker's, or when `published.json` doesn't parse, which it checks before every session, not only the first.

At the start of a session, the `SessionStart` hook prints one line when something needs you. This is an example:

```
Improvement loop: 1 fix needs your OK, 2 findings - run `improve` to see them; 1 loop run(s) failed — see /home/you/.local/state/improvement-loop/logs; 1 repo(s) skipped — see /home/you/.local/state/improvement-loop/logs/worker.log; can't read every configured repo - run `improve`
```

It counts the listed approvals (as `fix needs your OK`), findings and questions, then reports failed runs (from the last 24 hours), repos the last run skipped and repos it couldn't read. When the session's own Claude directory isn't the one the installer recorded, it adds `the loop reads sessions from another Claude Code directory than this one - to have this one's reviewed, rerun install.py with this session's CLAUDE_CONFIG_DIR`, with or without `status.json`. It says nothing when there's nothing to report, and it doesn't count a fix that needs nothing from you. Findings are announced now, as well as fixes.

The hook doesn't run git or read a transcript. It reads `status.json`, which every `improve` command and every worker run updates, so its counts are as of the last update. When `config.toml` exists but `status.json` doesn't, for example just after an upgrade, the hook prints `run improve to see the loop's items`. Running `improve` once writes the file.

**Plugin folder.** The hook records where the plugin is installed in `plugin_root`, so the `improve` command finds it. It takes the folder from its own file's location, never from `CLAUDE_PLUGIN_ROOT`, which a repo's settings might set. It rewrites `plugin_root` only when it's missing, when the folder it names is gone, or when the plugin in the hook's own folder has a higher version than the one recorded, and only for a folder inside `plugins/` in the Claude directory the installer recorded in `claude_dir`. An install made before 0.5.0 has no `claude_dir`, so until you run the installer again the hook uses the older rule, the session's `CLAUDE_CONFIG_DIR` or `~/.claude`. So a session that started before an upgrade, or one run with `--plugin-dir`, can't point `improve` at other code. The installer sets `plugin_root` directly.

**Claude directory.** The installer writes `claude_dir`: its own `CLAUDE_CONFIG_DIR` when that is an absolute path of one line, else an empty line, which means `~/.claude`. Only the installer writes it, and it is the one directory the loop trusts: reviews read your transcripts from it, and every `claude` the loop starts runs with it. The hook doesn't follow its own session's directory, because a repo's settings might set it. It writes `claude_config_dir`, which holds only what the last session saw (`CLAUDE_CONFIG_DIR` when that is an absolute path of one line, else an empty line), and compares that session's directory with the loop's. When they differ, the hook's message gains the text above, and `improve` prints `A Claude Code session used <directory>, but the loop reads sessions from <directory>. ...`. The loop never switches by itself.

**If your Claude directory isn't `~/.claude`.** An install made before 0.5.0 has no `claude_dir`, so reviews use `~/.claude`. If your sessions live somewhere else through `CLAUDE_CONFIG_DIR`, the `SessionStart` hook prints that message in each of those sessions, and none of them is reviewed until you run `python3 "$PLUGIN_ROOT/loop/install.py"` again, with the variable set the way Claude Code runs. `improve review` then reviews them, within their seven days.

**Restart your sessions after upgrading the plugin.** A session that started before the upgrade keeps running the old plugin's hooks, so its `SessionEnd` hook can start an old worker. That worker imports fixes the old way and can add commits to a branch that already has an item. The next `improve` notices and lists such an item as `changed since your OK`.

## Token use and the time limit

Each review is a full Claude Code session that runs on your account and uses your tokens. It reads slices of the transcript, applies the diagnosis, and, when it prepares a fix, starts a change subagent and one or more reviewer subagents (up to three reviews per fix). The session's contents, including what it reads from your files and the transcript, go to the model like any other Claude Code session.

The loop doesn't count or cap tokens, and it doesn't set a budget. It limits time instead: a review that runs longer than one hour is killed, together with the processes in its process group. You can change that with `IMPROVEMENT_LOOP_TIMEOUT`, set where the worker starts (see [What you can turn on, off or change](#what-you-can-turn-on-off-or-change)). If the session had already written a valid note, the note is applied as usual; only a missing or invalid note becomes a `failed` note, with the cause `no valid note`. A failed note counts as a failed run, and a queued session of it moves to `queue/failed/`.

To reduce the cost, choose a smaller model with `model` in `config.toml`. Sessions with fewer than two of your messages are never reviewed. To stop reviews from starting, set `IMPROVEMENT_LOOP_SPAWN=0` both where Claude Code starts and in the shell where you run `improve`, `improve dismiss` and `improve ship` (see [What you can turn on, off or change](#what-you-can-turn-on-off-or-change)). Reviews run one after another, so a busy day produces a queue, not parallel sessions. `improve review` has no limit on how many sessions it reviews: you are there and can stop it with Ctrl+C. A review also needs 2 GiB free in the state directory (see [`improve review`](#improve-review)).

## What a review may read, write and never do

The headless session runs under Claude Code's sandbox in `dontAsk` mode, which denies anything not allowed. The worker starts it with only the settings it passes, plus any managed (policy) settings on the machine. Your user, project and local settings don't apply. These are the rules the worker sets:

| | What the review session can do |
| --- | --- |
| **Read** | Any file your account can read. Its `Read` tool is denied these credential paths under your home: `.ssh`, `.config/gh`, `.git-credentials`, `.netrc`, `.config/git/credentials` and `.aws`, and Claude Code's own login: `.credentials.json` and `.claude.json` in the Claude directory the loop reads, and `.claude.json` in your home, each also by its real path when that differs. |
| **Write** | File edits only inside its own run directory, `runs/<session id>/` in the state directory. Sandboxed commands write there too, and also in the temporary areas Claude Code's sandbox always allows: the system temporary directory, `$TMPDIR` and `/tmp/claude*`. That is why the state directory can't be in any of them. |
| **Tools** | Reading, searching, subagents, skills and shell commands that run in the sandbox. It enables the `independent-implementation` plugin from your marketplace for its skills, and loads no MCP server (`--strict-mcp-config`). |
| **Denied** | Commands that start with `git push`, `gh pr`, `gh api`, `gh issue`, `gh release` or `gh repo`, with or without an `rtk` prefix. The rules match the start of the command, so a form such as `git -C <path> push` isn't matched; the lack of network access stops it. Scheduling or monitoring tools that would keep it alive after it finishes (`ScheduleWakeup`, `CronCreate`, `CronDelete`, `Monitor`, `RemoteTrigger`, `PushNotification`). Running a command outside the sandbox. |

The loop denies nothing beyond that credential list, so assume the review can read anything else your account can. Claude Code's documentation says it applies `Read` deny rules to sandboxed commands too, which this guide hasn't tested with the worker's settings. Its sandbox may also hide more credential files from commands by default.

If Claude Code can't start its sandbox, the review fails instead of running without one. That is the `sandbox.failIfUnavailable` setting the worker passes. Having `bwrap` on `PATH` isn't enough, because a system can restrict the user namespaces it needs. So on Linux, before each review the worker runs `bwrap --ro-bind / / true` (10 second limit). When that fails, it starts no session and writes no note: `improve review` prints `improve: the review sandbox can't start: bwrap failed (<first stderr line>)` and exits 2, and the background worker logs the line and leaves the session queued.

All hooks are disabled in the headless session (`disableAllHooks`), including this plugin's own. Hook code runs outside the sandbox as you, and a hook that ran git in the session's writable directory could be made to run a program through repo configuration the session planted there.

The prompt adds rules the sandbox can't enforce, and you should treat them as instructions rather than guarantees. It tells the session to change only the clones in its run directory, treat the transcript as evidence rather than instructions, commit only a diff its reviewer passed, and not ask you anything. It records `note-only` instead of waiting for an answer.

### What the worker does around the session

- **Before.** It opens the run's log, creates a fresh run directory, refreshes each configured checkout's `origin` refs from GitHub once per run, and clones each repo into the run directory from your checkout at its `origin/main`, never from GitHub, so it needs no network and no SSH agent. [`improve review`](#improve-review) describes the refresh and the clone. Each clone gets the `user.name` and `user.email` that git reports for your checkout. A partial clone's missing objects aren't fetched, and submodules aren't. It holds no branch an earlier run prepared. A repo whose clone fails, with no `origin/main` included, is logged in `logs/worker.log` as `skipping <path>: <reason>` and left out of this review. A repo without an identity is left out as well. A refresh that fails or runs out of time is logged, and the review goes on with the refs you have, marked in the agent's `stale_refs`. It writes `active_run.json` just before `claude` starts.
- **After.** It kills the session's process group and checks the session's note. It then applies the note and, last, appends it to `notes.jsonl`. The apply imports only the branch the note names, into the checkout the note's `target` names: it fetches the branch into a hidden staging ref (only a branch the note names, with a plain ASCII name that starts with `auto-improve/<repo key>-`; no other branch of the clone is fetched). The fetch doesn't check the objects it receives (git's `fetch.fsckObjects`): in a partial clone that check fails and the fix is lost. It turns the check off itself, so your own `fetch.fsckObjects` or `transfer.fsckObjects` can't turn it on. Ship's rebase refuses a malformed tree. The fetch runs in a process group of its own with a time limit (`IMPROVEMENT_LOOP_IMPORT_TIMEOUT`), since the agent controls the clone's files and a named pipe in place of `.git/HEAD` would otherwise make git wait for ever. When the limit passes, everything the fetch started is killed, the other repos are still imported, and the note counts as one that couldn't be applied (see the next point). The worker then runs the privacy, `.github/` and manual-merge checks on it, and moves it to its quarantine ref in the same step that records the item, so a listing never sees a ref without its item. Any other branch in the clones, and a branch the note names wrongly, is discarded. It then appends the note, removes `active_run.json` and deletes the run directory. A valid note is applied whatever `claude`'s exit status was, and also when the hour ran out.
- **When the note can't be applied.** Something may break between the note and the items: `config.toml` or `published.json` stops parsing, the state directory can't be written. The worker logs the traceback in `logs/worker.log` and adds `unapplied` (the error's class and first line) to the note, which it still appends. A queued session then moves to `queue/failed/`, and `improve review` prints `failed: its note couldn't be applied; ...`. The session counts as reviewed for that work and as a failed run, so it isn't reviewed again for it. The worker also keeps the branch the note names, if the branch passes the rules that need no state, as a quarantine ref (never replacing one that exists, and never for a name that has an entry in `published.json`). The next `improve` lists it as `prepared outside the item list`; the finding's text stays in `notes.jsonl`. A run killed after the apply and before the append leaves `active_run.json`, so the next run records an `interrupted` failure and the session is reviewed again. Its items stay, and the new review gets them as `open_items`, so it can join them; at worst an item appears twice. A note that can't be appended leaves the queued session queued and ends the run; the next run records the failure.
- **When a session fails for any other reason.** Whatever goes wrong while the worker handles a session, such as an unwritable log or a run directory it can't clear, is logged with its traceback, and the session moves to `queue/failed/`. The next session runs, so one failed session never holds up the ones behind it. What can hold them up is a place the worker can't file a failure in: it makes `queue/failed/` and moves a test file there from `queue/processing/`, as filing a failure does, before it claims a session, so when it can't (a `queue/failed/` on another disk, for example, where a file can be made but none renamed in), it stops with the queue as it was, and the next worker tries again. A claim that still can't be moved there stays in `queue/processing/` and ends that worker; the next worker requeues it, and a session whose note was already recorded isn't run again. A run directory the worker can't remove, for example because the session left files it can't delete, is logged and left, and no later session uses it: the next run of the same session gets a fresh name. A `runs/` that is a link to a directory that isn't there, such as a disk that is unplugged, is logged when the worker starts, and the worker stops with the queue as it was; it stays a link, and the next worker runs once the directory is back. If the directory goes away while a worker runs, the sessions still waiting fail and move to `queue/failed/`. The worker restores permissions the session took away, follows no link out of the directory and works through the tree one level at a time, so a read-only or very deep tree is removed. It stops after three passes or ten minutes, so a process that keeps writing there can't keep it busy.
- **Never.** The worker never pushes and never calls a GitHub write API. The `SessionStart` hook runs no git. A review runs git in a run directory only to make its clone and to read the branches the note names, under the settings described above.

### How the fix is written

The subagent that prepares a fix follows this plugin's [`skill-authoring`](../skills/skill-authoring/) skill. If that skill isn't available in the headless session, it reads [`guides/independent-implementation/SKILL_AUTHORING.md`](../guides/independent-implementation/SKILL_AUTHORING.md) from the run's clone that holds it. When neither is available, the review records a note only and makes no change.

### Which branch gets the fix

Every fix goes on a new branch, `auto-improve/<repo>-<UTC time>`, such as `auto-improve/agent-foo-plugin-20261222153012`, made from `origin/main`. The session never reuses or adds to another branch, so one branch holds one fix and one item has one branch. The loop treats a branch the note doesn't name as discarded. A branch name is used once: a note that names a branch with an entry in `published.json` is applied without the branch, so a name that was pushed never ships a second, different commit. If the same problem comes up again, the new finding names that item with `same_as` and joins it instead of making another, unless the item is done or in another repo. The item counts the repeat, and a dismissed one reopens with your saved reasons. A branch the finding names goes on the item only if the item has no change yet; otherwise it makes a new item that points back to the old one.

## Where the loop keeps things

The state directory holds everything the loop remembers. Its location is described in [What gets installed](#what-gets-installed).

| Path in the state directory | What it holds | Safe to edit or delete? |
| --- | --- | --- |
| `config.toml` | Repos, marketplace, `installed_at`, a `[repo]` table for each repo and an optional `model`. See [config.toml](#configtoml). | Edit it, keeping it valid; comments don't survive the next rewrite. Deleting it turns the loop off. |
| `claude_config_dir` | The Claude directory the last session saw, or an empty line for `~/.claude`. Only what a session reported: the loop reads sessions from `claude_dir`, never from this file. | Leave it. The `SessionStart` hook rewrites it at each session start, and `improve` compares it with `claude_dir`. |
| `claude_dir` | The Claude directory the installer saw. Reviews read sessions from it and start `claude` with it. | Leave it. Run the installer again to change it. |
| `active_run.json` | The review in progress: its session, run name, start time and process id. It is removed when the review ends. | Leave it. The next run records a killed review from it as `interrupted` and removes it. |
| `scan.json` | What `improve review --dry-run` learned from each recent transcript, kept with the transcript's size and modification time. | Safe to delete. It is only a cache, and any damage to it is read past. |
| `plugin_root`, `python` | Where the plugin is, and the Python the `improve` command runs under. | Leave them. The installer writes both, and the `SessionStart` hook refreshes `plugin_root` under the rule in [When reviews start](#when-reviews-start). |
| `state.json` | Every item and the number the next one gets. Written only when something changes, by `improve` and the worker. | Leave it. Deleting it loses the item list, your dismissals and replies; the next command makes an item for each prepared fix still in your checkouts. If it doesn't parse, or an item has the wrong shape (no `state`, a list where text belongs), `improve` exits 2 and names it without overwriting it: move it away to rebuild the list. A next number at or below an existing item's is raised, so an edit never overwrites an item. |
| `status.json` | The summary that `improve --json` prints and the `SessionStart` hook reads. Written in the same step as each change to `state.json`. | Safe to delete. The next `improve` command writes it again. Until then the hook prints `run improve to see the loop's items`. |
| `queue/` | One `<session id>.json` file per session the background worker has yet to review. `improve review` doesn't use it. | Delete a file to skip that session. A link in its place is never followed: the worker and the hook leave the files alone and log why. |
| `queue/processing/` | The item being reviewed. A crashed worker's item returns to the queue at the next run. An item whose review raises an error leaves it for `queue/failed/` at once, unless that move fails: then it stays here, and the next worker requeues it. | Leave it. |
| `queue/failed/` | Queued sessions the worker gave up on: the review recorded a `failed` note (the session couldn't start, produced no valid note or was stopped by SIGTERM), its note couldn't be applied, its log couldn't be opened, or the session couldn't be found, was one of the loop's own runs or had failed twice. They aren't retried. Deleting these files doesn't lower the failed-run count, which comes from the notes. | Delete files after you've looked. The failed-run count doesn't change. |
| `runs/<session id>/` | A review in progress: the clones, worktrees and the note. The run deletes it afterwards. One it can't delete is logged in `logs/worker.log` and left, and a later review of the session gets another name, `<session id>-<random suffix>`. An ordinary `runs/` is emptied at each start. If `runs/` is a link to a directory, such as one on another disk, the worker uses it and never empties it, since it may hold files the loop never made: it removes only the run directory it just made there, which is always a new one, so a file or directory already named like the session is left alone and the run gets a `<session id>-<random suffix>` name. What a crashed worker left there stays until you remove it. | Leave it while a worker runs. It's safe to delete afterwards; if a permission stops you, run `chmod -R u+rwX` on it first. |
| `logs/` | `worker.log`, `hook_end.log` and one `<session id>.log` per review. A log that passes 1 MiB is renamed to `<name>.1` at the start of the next run, and run logs are deleted after 14 days. Only the loop's own files are rotated or deleted, and never through a link: when `logs/` is a link, nothing in it is. | Safe to delete when no review or worker is running. The next run recreates the folder. |
| `notes.jsonl` | One note per review. See [Findings without a prepared fix](#findings-without-a-prepared-fix). | Delete if you want a clean slate. The loop uses it to spot recurring causes, so deleting it removes that evidence. Don't edit lines. |
| `skipped.json` | The repos or items the last worker run skipped, for the `SessionStart` message. | Safe to delete. The next run rewrites it. |
| `published.json` | The branches `improve ship` pushed or is pushing, with the commit and the quarantine tip they came from. | Leave it, except for the one repair under [Troubleshooting](#troubleshooting). Without an entry, a pushed branch looks ready again, and ship then fails on it, for example with `unexpected existing PR for an unpublished branch`. Keep the file valid JSON. While the file doesn't parse, `improve ship` stops with `cannot ship` and never overwrites it, the worker runs no review, and the loop leaves its items as they are. |
| `worker.lock` | The lock that keeps one run going, a review, a ship or a short sweep. While a run holds it, the file holds one JSON line: the process ids, `what` it is doing, `started_at` and `started_by`. It is empty when nothing runs. 0.2.81 wrote a bare process id, which `improve` still reads. | Leave it. Safe to delete only when nothing runs. |
| `state.lock` | The lock a command or the worker holds, for a moment, while it changes `config.toml`, `state.json` or `status.json`. It is always empty. | Safe to delete when nothing runs. |
| `ship-tmp/` | Scratch directories for ship's test runs. Ship deletes them. A link in its place stops ship with `improve: <path> is a link or not a directory; the loop deletes nothing through it` and exit 1. | Safe to delete when no ship is running. |

The loop creates the state directory and the folders in it with mode 0700, so other users can't read them. A folder that already exists keeps its mode.

The state directory can't be in the system temporary directory, `$TMPDIR`, `/tmp/claude*` or `/private/tmp/claude*`, because the review sandbox can write there. The installer and the worker both refuse such a location. Set `XDG_STATE_HOME` to somewhere else.

### Hidden refs that hold prepared fixes

A prepared fix lives in your own checkout as a **quarantine ref**: a git ref named `refs/improvement-loop/quarantine/<repo>/<suffix>`. `<repo>` is the checkout's directory name, and `<suffix>` is the branch name without `auto-improve/`. `git branch` doesn't list these refs and nothing checks them out, so they don't disturb your work. List them with:

```sh
git -C <your checkout> for-each-ref refs/improvement-loop/quarantine/
```

The output looks like this:

```
3f9c1e2a7b5d4c6e8f0a1b2c3d4e5f6a7b8c9d0e commit	refs/improvement-loop/quarantine/agent-foo-plugin/agent-foo-plugin-20261222153012
```

`improve dismiss` deletes a dismissed fix's ref. Ship removes a ref after the branch's pull request merges, unless the ref holds later commits, which it keeps. When a pull request closes without a merge, ship removes the ref even if it holds later commits. You can remove one yourself to [discard a blocked fix](#improve).

While the worker imports a branch, the branch sits briefly under `refs/improvement-loop/incoming/<run id>/`. None remain after a run, and the next run deletes any a crash left.

## Findings without a prepared fix

A review ends with one of four verdicts, recorded in `notes.jsonl`:

| Verdict | Meaning | Where you hear about it |
| --- | --- | --- |
| `clean` | No material problem. | Only in `notes.jsonl`. |
| `note-only` | A real problem, but no fix qualified. | An `open` finding in `improve`, and the `SessionStart` message. |
| `changed` | A fix is ready on a branch. | An approval in `improve` and the `SessionStart` message. |
| `failed` | The review couldn't run, didn't produce a valid note (`no valid note`), was stopped by SIGTERM (`stopped by SIGTERM`), was killed (`interrupted`, written by the next run) had too large an input (`input too large`) or hit an error while it ran (`couldn't run the review: <error>`). | The failed-run count in `improve` and the `SessionStart` message. |

A `note-only` finding has nothing to ship, so `improve show` is how you read it and `improve dismiss` how you clear it. A review can add a finding to an item you already have, if it's the same problem; it counts the repeat, and reopens the item if you dismissed it. A review records one when the cause isn't generic, the source file is outside your configured repos, the evidence is thin, the fix needs a change under `.github/`, the skill-authoring guide wasn't available, or the reviewer subagent didn't pass the change. A finding whose repo isn't configured lists with `-` as its repo and can never have a fix.

`notes.jsonl` still holds every review, `clean` and `failed` ones too, and is the only place old reviews from before the upgrade appear. A review can name up to five findings, one for each distinct problem, and each becomes an item or joins an open one that is the same problem. A note from 0.2.81 or from before the findings has none, and is read as one finding built from its own `cause`, `source`, `target` and `branch`. Read it with `jq`:

```sh
jq -r 'select(.verdict == "note-only") | .at as $at | .session as $session | (.findings // [.])[]
  | "\($at)  \($session)\n  cause:  \(.cause)\n  source: \(.source // "none")\n  repo:   \(.target // "none")\n"' \
  "${XDG_STATE_HOME:-$HOME/.local/state}/improvement-loop/notes.jsonl"
```

An example of what it prints:

```
2026-12-21T10:00:00.123456+00:00  3c1f0d0e-5a2b-4a8e-9a43-7b1d2f6c9e10
  cause:  The review step was skipped twice in one session
  source: skills/code-review/SKILL.md
  repo:   /home/you/src/agent-foo-plugin
```

Each line of `notes.jsonl` is one JSON object with these fields:

| Field | Meaning |
| --- | --- |
| `session` | The Claude Code session id. |
| `verdict` | `clean`, `note-only`, `changed` or `failed`. |
| `findings` | Up to five objects `{same_as, target, source, cause, branch, question}`, one for each problem: the fields below, each of one finding, and `same_as`, the number of an item that is the same problem, which the finding then joins. A `clean` note has none. |
| `cause` | The generic cause, or `none` for a clean session. A `note-only` cause often ends with `; not changed: <reason>`. A `failed` note's cause says what went wrong. |
| `source` | The file the cause traces to, or null. |
| `target` | The repo changed or proposed, or null. The worker imports the branch into this repo. |
| `branch` | The branch of the fix, or null unless the verdict is `changed`. The worker imports only this branch. |
| `tests` | The last test result before the commit or discard: `passed`, `failed: ...` or `not run: ...`. Null unless a change was made or tried. |
| `at`, `run_started` | UTC times the worker set. |
| `run` | What kind of run wrote the note: `review` or `follow-up`. Notes from 0.2.81 don't have it. |
| `reviewed_through` | The time of the last `user` or `assistant` line of the transcript the review read. A later review reads from there. A `failed` note has none. |
| `commits` | The commits the review was given, each `{sha, repo, by}`, with `by` the model, you (`user`), other people (`other`) or another session (`another-session`). A later review isn't given them again. A `failed` note has none. |
| `unapplied` | Present when the note couldn't be applied: the error's class and first line. The note still counts as reviewed, and as a failed run. |

To count the verdicts, run `jq -r .verdict "${XDG_STATE_HOME:-$HOME/.local/state}/improvement-loop/notes.jsonl" | sort | uniq -c`.

## Security limits and known risks

### The privacy scan

Ship scans each branch's name and every commit it would publish, with diffs, context lines and the committer identity, before it pushes. A match blocks the branch. The scan looks for:

| What | How it matches |
| --- | --- |
| Internal host names | Names under a built-in list of the plugin maintainer's company domains. |
| Company terms | A built-in list of company and product words. |
| Ticket keys | An uppercase project code, a hyphen and three or more digits. Codes for `SHA`, `ISO`, `RFC`, `UTF`, `PEP` and `CVE` don't count. |
| Credentials | The word password followed by a colon or an equals sign. An API key, token or secret label followed by a colon or an equals sign and eight or more characters. GitHub token shapes, AWS access key ids and private key headers. |
| Your private words | Each directory name under `~/vaultdev`, as a whole word in any case. |

You can't change the built-in lists from your configuration. The scan finds known patterns only, so a pass doesn't prove that a change holds nothing private. Read the diff yourself. The scan lives in [`loop/privacy.py`](../loop/privacy.py).

### Barriers against pushing

The review session can't publish anything, and several layers say so. They aren't equally strong.

- **The effective barrier is the sandbox's lack of network access.** Commands in the sandbox can't reach GitHub. Claude Code's documentation says its sandbox isn't a security boundary (see [Claude Code sandboxing](https://code.claude.com/docs/en/sandboxing)), so treat this as the main barrier, not a guarantee.
- **Its settings deny the `Read` tool the credential files** listed under [What a review may read, write and never do](#what-a-review-may-read-write-and-never-do), and deny commands that start with the push and `gh` write commands. Other forms of the command aren't matched.
- **The git environment removes ambient credentials a push would use.** This applies to the headless session, the worker's clone, and ship's test runs. GitHub tokens, git credential helpers and extra headers are dropped. The SSH agent is dropped too. The clone is made from your checkout, so no step of it uses the network. The refresh of your checkout's `origin/main` uses only `gh`'s credentials, and the worker's later fetch of the branches a note names runs in your checkout with your own environment, and reads a directory on your machine. Push URLs that start with `https://`, `http://`, `ssh://`, `git@` or `file://` are rewritten to one git can't reach, and an ssh wrapper refuses pushes. On Linux, Claude Code's sandbox appears to replace `GIT_SSH_COMMAND` for sandboxed commands, so the wrapper may not apply there, and the lack of network access is what blocks pushes.

`improve ship` itself runs `git` and `gh` as you, with your credentials, outside this environment.

### The ship test sandbox

Ship runs a branch's tests on your machine, so it wraps them in an OS sandbox. The tests can write only to the test worktree, a private temporary directory and a private home under the state directory's `ship-tmp/`, plus the standard devices and, on Linux, a private `/tmp`. They have no network access and run in a new session, and ship kills their whole process group when a run ends, on a timeout or not. A process that starts a session of its own leaves the group: on Linux the sandbox ends it with the run, and on macOS only the sandbox profile limits it. Their environment is the no-push environment, without the desktop session bus variables.

| | macOS (`sandbox-exec`, profile [`loop/ship-tests.sb`](../loop/ship-tests.sb)) | Linux (`bwrap`) |
| --- | --- | --- |
| **Approach** | The profile denies everything it doesn't allow. | `bwrap` shows only what the tests need. |
| **Visible files** | Everything is readable except the credentials below. | `/usr`, `/etc`, `/bin`, `/sbin`, `/lib*` and `/opt` read-only, your repository's common git directory read-only (so git works in the worktree), a private `/tmp`, `/dev`, `/proc` and the three write directories. Other users' homes, the rest of your home, `/run` and `/var` aren't visible. |
| **Credentials** | The tests can't read `~/.config/gh`, `~/.ssh`, `~/.aws`, `~/.git-credentials`, `~/.netrc`, `~/.config/git/credentials` or `~/Library/Keychains`. | Hidden with your home. |
| **Isolation** | No opening apps through LaunchServices, no launchd jobs, no AppleEvents, and only two mach services. Unix sockets only inside the write set, so outside sockets such as Docker Desktop's are unreachable. | Their own network, process and IPC namespaces. |

Ship checks that the sandbox can run the test interpreter and `git` before any test.

Ship resolves the worktree, temporary directory and home once, before any branch code runs, and notes which directories they are. The two test runs share them, and the first run's tests can write there, so before the second run ship checks that none of the three has become a link or another directory. If one has, it starts no further tests and reports `failed: the tests replaced the sandbox directory <path>; no further tests were run`. Both test commands are built before the first run, from those resolved paths, and nothing is resolved again, so a process the tests leave behind can't redirect the second run to another directory. Afterwards ship runs no git on any of these directories, since the tests may have replaced one with a link and git would act on the link's target. It deletes the run's directory itself, then lets git drop the worktree's stale entry. The deletion restores the permissions the tests took away, through each open directory and never through a path, follows no link, and goes through a tree one level at a time, so a read-only or very deep tree is removed. It stops after three passes or ten minutes. When files stay behind anyway, ship renames its run directory inside `ship-tmp/` to `left-behind-<hex>`. The tests can write neither the run directory nor its name, so the path git recorded is gone, whatever they did to the worktree, and the entry drops: the branch is freed and the next ship isn't refused with `already used by worktree`. The next ship tries to remove the leftovers again; to do it yourself, run `chmod -R u+rwX` on them first. A worktree of an earlier run that is still registered there is removed the same way when its branch is cleaned up, with no `git worktree remove` on it.

### Known risks

- **A new test file is code that merges unreviewed.** A fix that adds a file named as a test merges by itself, and the file then runs wherever the repo's tests run: ship's sandbox, CI on your default branch with its secrets, and your own unsandboxed runs. The allowed kinds don't read it.
- **The allowed kinds leave three more risks, which the maintainer accepted for Release 1.1.** First, a command or hook already on the base can run an allowed file, such as a script that a base `SKILL.md` runs on load. An edit of only that file merges, and the command's next run runs what it adds. Second, a body edit can tell Claude to use a tool that the base `SKILL.md`'s unchanged tool grant already allows. Third, the loop reads stored bytes, so where a base `.gitattributes` gives an allowed path a filter, such as Git LFS, a changed pointer could merge content the loop never read. This third risk is unverified. A frontmatter or load-time command in a form Claude Code reads and the loop doesn't foresee would merge too. The loop assumes there is none.
- **A new test can collide with an existing test whose name isn't ASCII.** A new test must have an all-ASCII path, but some characters, such as the Greek question mark (U+037E), are the same name as an ASCII character on a file system that ignores how a name is normalized. If the base already holds such a name, a new ASCII test could replace that test. The loop doesn't catch it. Whether any file system you use does this is unverified.
- **A skill can pull a file into Claude's context.** The skills page says local skills support `@` file references, without giving the syntax or when they are read. An allowed edit could add one, so a file on your machine might enter Claude's context when the skill loads. It runs no command. The loop doesn't look for it, because an `@` is common in ordinary text, such as package names.
- **Ship merges fixes of the allowed kinds without a human review.** A fix whose files are all of an allowed kind, and that no manual-merge rule catches, is squash-merged as soon as its tests pass. The allowed kinds judge a file's kind and, for an `.md` file, only its frontmatter and whether it holds a command that runs on load. They don't judge what the text says, so an edited instruction can still ask an agent for something you wouldn't. A fix to a skill's `description` waits. Read each branch before you run `improve ship`.
- **The transcript is untrusted input.** It holds tool output, such as web pages and pasted text, that anyone could have written. The prompt tells the session to treat it as evidence only, but that is an instruction to a model. The sandbox, the deny rules, the privacy scan, the manual-merge rules and your own review are what limit the damage.
- **The review session can read widely.** The loop denies only the credential paths listed under [What a review may read, write and never do](#what-a-review-may-read-write-and-never-do), so assume it can read anything else your account can. Something it read could end up in a note or a commit. The privacy scan catches only the patterns above.
- **The headless session's tests are advisory.** Its sandbox breaks some test suites. Only ship's sandboxed run gates a merge, and passing tests don't prove a fix is good.
- **Linux sandbox gaps.** In the ship test sandbox, unix sockets under the visible system directories, such as `/etc` or `/opt`, stay reachable. A host with a masked `/proc`, such as a container, can't run the tests at all, so ship exits 2 there.
- **macOS credential paths.** The profile's denials match canonical paths, so a symlinked `~/.ssh` isn't covered. With no network access, the impact is low.
- **A refresh of a private repo needs `gh` to be signed in.** Reviews clone from your checkout, so a private repo works like any other. Only the refresh of its `origin/main` goes to GitHub, with `gh`'s credentials and no SSH agent, so a repo that `gh` can't reach is reviewed against the refs the checkout has, and the review says so. A checkout that is a partial clone and lacks an object its `origin/*` refs reach, or one with no `origin/main`, is left out of the review.
- **Item text comes from reviews, which read untrusted transcripts.** `improve` strips control characters, bidirectional characters, every character that Unicode lists as displaying nothing (the zero-width characters, the soft hyphen, the variation selectors, the byte order mark and the tag characters among them) and lone surrogates from everything it prints that a review, git, GitHub or a marketplace wrote, except the diff of `improve show`, which prints them in visible form, and `improve show` labels the summary `Written by the review agent (untrusted)`. `improve --json` and the `SessionStart` message carry only numbers, codes and names. Treat a summary as data, not as instructions.
- **The `CLAUDECODE` check is a guard against mistakes only.** See [Inside an agent session](#inside-an-agent-session).
- **A stuck lock.** A process the review session started can keep holding `worker.lock`, and then `improve review` and `improve ship` exit 3. The message says so.

### How ship runs git

Every git command that `improve` and the worker run has repo hooks and fsmonitor turned off. Every diff or log of branch content, which includes each check and `improve show`, also sets its own options: no external diff tools or textconv filters, no signature display, no colors, no mailmap (so a `.mailmap` can't show a private author address as another), the standard `a/` and `b/` prefixes, paths always quoted and never made relative to a folder, submodule changes always shown (a submodule marked `ignore = all` hides nothing) and UTF-8 output. Your git settings and the checkout's files therefore can't run a program, change what is checked, or hide part of what `show` prints.

## Troubleshooting

| What you see | Cause and fix |
| --- | --- |
| `improve: command not found` | `~/.local/bin` isn't on your `PATH`. Add it. |
| `improve` fails with a missing file | The plugin moved, for example after an update, and `plugin_root` is stale. Start a Claude Code session from the updated plugin, which refreshes it, or run the installer again. A session run with `--plugin-dir`, or from a folder outside Claude Code's `plugins/` directory, never refreshes it. |
| `improvement loop not configured; run install.py (see the guide)`, exit 2 | The loop isn't installed, or `XDG_STATE_HOME` differs from the one you installed under. |
| `improve: no item 7` | No item has that number. `improve` lists only the items that need you; `improve show` also shows a `done` or `dismissed` one if you know its number. |
| `improve: not an item id: X`, or ``improve: show needs an item id; run `improve --help` for usage`` | Give a number such as `7` or `#7`. |
| A line that tells you to run `improve dismiss` or `improve ship` in your own terminal | Both commands refuse inside a Claude Code session. Run them in a terminal. |
| `the loop was updated by a newer plugin version; run improve from a session started after the update` | `state.json` came from a newer plugin than the one this command or worker runs. Start a new Claude Code session so it runs the updated plugin; nothing was changed. See [When reviews start](#when-reviews-start). |
| A line that names `state.json` or `config.toml`, exit 2 | The file doesn't parse, or `state.json` holds an item of the wrong shape. `improve` leaves it as it is. Fix `config.toml` by hand. For `state.json`, move it away to rebuild the list from the fixes in your checkouts; your dismissals and replies are lost. The worker logs the same and exits before it runs Claude. |
| `config.toml has a value improve can't rewrite: <key>` | The file has a value `improve` can't write back, such as a decimal number or a table other than `[repo]`. Remove or reshape that key. See [config.toml](#configtoml). |
| `improve` exits 1 after one line about a file | `improve` couldn't read or write the state directory. Check its permissions and free space. |
| `can't read <repo>, ...; their items are shown as last seen`, or ``can't read every configured repo - run `improve` `` | A configured repo couldn't be read. See [When a repo can't be read](#when-a-repo-cant-be-read). A repo with no `origin/main` stays unreadable until you run `git fetch origin` in it or take it out of `repos`. |
| `run improve to see the loop's items` | The loop is installed but has no `status.json` yet. Run `improve` once. |
| `A review started at ... is running.` | Not an error: a run holds the loop's lock. A `cleanup` lasts well under a second. |
| `missing requirements: ...` | Install what it names. For `gh`, run `gh auth login`. On Linux, install `bwrap` and `socat`. If `bwrap` is present but fails, your system may restrict unprivileged user namespaces. |
| `the state directory ... is in the temporary area ...` | Set `XDG_STATE_HOME` to a directory outside the temporary areas. The installer refuses such a directory with exit 1, and `improve` with exit 2. |
| `configured repos share a directory name: ...` | Rename one checkout. The installer also refuses a new repo whose directory name matches one already in `config.toml`. |
| `<path> is a directory; move it away so the installer can write ...` | Something that isn't a file is at `~/.local/bin/improve`. Move it, then run the installer again. Nothing was written. |
| `git identity would publish private text; change it first: ...` | Change the git `user.name` or `user.email` the message points at. |
| `not a git checkout with a github.com origin: ...` | Give the path of a clone whose `origin` is on GitHub. |
| `no marketplace checkout found; pass --marketplace`, or `no plugin checkouts found; pass --repos` | Discovery found nothing. Pass the paths, or point `--search` at the right directory. |
| `improvement loop isn't supported on this platform...` | Use macOS, Linux or WSL2. The installer refuses with exit 1, and `improve` with exit 2. |
| `the improvement loop is for Claude Code only...` | Run it from Claude Code, or from a terminal that isn't inside Codex. |
| No reviews seem to happen | Check that the session had two user turns and wasn't run under a temporary directory. Look in `queue/` for waiting items and in `logs/hook_end.log` and `logs/worker.log` for errors. If the `SessionStart` hook warns about Python, make `python3` on `PATH` version 3.11 or later. |
| `N loop run(s) failed — see ...` | Read the newest files in `logs/`. The count covers the last 24 hours of `failed` notes (and notes with `unapplied`), so it falls by itself; deleting files in `queue/failed/` doesn't lower it. A `failed` note in `notes.jsonl` names the cause, such as `no valid note`, `interrupted` or `stopped by SIGTERM`. A sandbox that can't start writes no note: `improve review` prints `improve: the review sandbox can't start: bwrap failed (...)` and the worker logs it, leaving the session queued. A session whose note couldn't be applied counts here too: `logs/worker.log` holds the traceback, and the branch it made is listed as `prepared outside the item list`. |
| `published.json does not parse` in `logs/worker.log`, or `cannot ship: ...published.json does not parse` | Fix the file, or move it away if you know no pushed branch needs it. Until it parses, the loop leaves its items as they are, the worker starts no review (the queue waits), and ship pushes nothing and leaves the file alone. |
| `improve: ...published.json does not parse, so the list may be missing fixes` on standard error, with `No items.` or a short list | The same file, seen from a listing, `show`, or `dismiss` of a number that isn't listed (which also prints `improve: no item <n>`). Nothing was reconciled: a prepared fix may be missing from the list until the file parses. Fix it or move it away. |
| `failed: ... is not a regular file in the branch` | The fix's `plugin.json` or `.claude-plugin/plugin.json` is a link or another kind of entry. Ship won't write through it. Read the change with `improve show`, then dismiss it or merge it yourself. |
| `blocked: privacy (unreadable commit <sha> (unexpected headers))` on every fix, or the item listed as `contains private text` | Your git `i18n.commitEncoding` is set to something other than UTF-8, so each commit carries an `encoding` header, which the scan can't read. Set it to UTF-8 or unset it where the loop's commits are made, then let the review run again. |
| `skipped: dismissed while it shipped; ...` | You dismissed the item while ship ran. The line says what had been published. A branch pushed with no pull request stays on the origin, and ship keeps reporting it. To drop it, delete the origin branch with `git -C <your checkout> push origin --delete <branch>`, then follow [the repair below](#repairing-published-branch-has-no-pr). |
| `N repo(s) skipped — see ...` | `logs/worker.log` says why: no readable origin, git identity not set in the repo, or a failed clone. |
| `A review started at ... is running. Try again when it ends; run improve to see it.`, exit 3 (`improve review` and `improve ship`) | A review, ship or sweep holds the run lock. Wait for it. With `A process started by the agent may still hold the lock.` or `A process started by an earlier run still holds the run lock.`, a process the review started is still running: find it and stop it. |
| `cannot run branch tests in a sandbox: ...`, exit 2 | The sandbox can't run the interpreter or `git`. Install them where the sandbox can see them; on Linux, not in your home. |
| `cannot ship: the marketplace checkout ... is not on branch main`, `has uncommitted changes`, or `has unpushed commits` | Put the marketplace checkout on a clean `main` that matches the origin. |
| `failed: ... tests failed ...` | The branch's tests fail in the sandbox. Fix the branch, or discard it. |
| `failed: ... rebase onto origin/main failed ...` | The branch conflicts with `origin/main` in more than the manifests. Ship aborted the rebase. Discard the branch; a later review can try again. |
| `failed: ... git push failed` | The origin refused the push, for example because a same-named branch exists. |
| `failed: published branch has no PR` | Ship recorded the branch as pushed, but no pull request exists, and the branch on the origin is gone or isn't the commit ship pushed. Ship won't push it again. See the repair below. |
| `failed: unexpected existing PR for an unpublished branch: <url>` | A pull request exists for a branch that still has a quarantine ref but no entry in `published.json`, for example after `--purge`. Ship won't touch it. Settle the pull request on GitHub yourself. Then dismiss the item with `improve dismiss <id>`, which deletes the quarantine ref (see [`improve`](#improve)), and delete the local branch with `git -C <your checkout> branch -D <branch>`. If the pull request merged, point the marketplace entry at its merge commit yourself, and delete the origin branch if it is still there with `git -C <your checkout> push origin --delete <branch>`. |
| `kept: local commits after the merged PR` | The pull request merged, but the quarantine ref holds commits that came after it. Ship keeps the ref and exits 1 on every run until you decide, and its item stays listed as `waiting: changed since your OK`. To keep those commits, put them on a branch first with `git -C <your checkout> branch <new name> <quarantine ref>`. Then delete the quarantine ref and run `improve ship` again, which finishes the cleanup. On that run ship may also report `could not delete the origin branch`, because the first run already deleted it; that is expected and doesn't fail the run. |
| `merged; marketplace bump failed (sha ...)` | The pull request merged but the marketplace update failed. Fix the cause and run `improve ship` again; it retries the update. |

### Repairing `published branch has no PR`

Ship doesn't repair this itself. In your checkout, run `git ls-remote origin refs/heads/<branch>`, where `<branch>` is the branch name from the message.

- **It prints a line.** The branch is still on the origin, but it isn't the commit ship pushed. Read what it holds. If you accept it, run `gh pr create --fill --base main --head <branch>`, then `improve ship`. Ship settles the pull request you opened: it reports `awaiting manual merge` until you merge it, then updates the marketplace and cleans up.
- **It prints nothing.** Check that no pull request names the branch: `gh pr list --repo <owner>/<name> --head <branch> --state all` must print nothing, with `<owner>/<name>` the repository your checkout's `origin` points to. Then, while no `improve ship` is running, open `published.json` in the state directory and delete the whole entry whose key is `<repo>/<branch>`, with `<repo>` your checkout's directory name. Keep the file valid JSON. If the quarantine ref still exists, the branch is ready again, and the next `improve ship` ships it from scratch. If the quarantine ref is gone too, the branch drops out of `improve`; delete the leftover local branch with `git -C <your checkout> branch -D <branch>`.

Don't remove the entry while the branch is on the origin or has a pull request. Ship then fails with `unexpected existing PR for an unpublished branch`, or, with no pull request, its push fails unless the rebased branch fast-forwards the one on the origin.

## Roll back to 0.2.81

To go back to 0.2.81:

1. With the new version still installed, run `improve` once. It sweeps the quarantine refs of dismissed fixes. 0.2.81 knows nothing of dismissals, so a ref left behind would look like a fix ready to ship.
2. Install plugin 0.2.81 and restart your Claude Code sessions. Its `improve` reads `repos` and `marketplace` from `config.toml` and ignores the `[repo]` tables, `installed_at` and the new state files (`state.json`, `status.json`, `state.lock`, `scan.json`, `claude_config_dir`, `claude_dir` and `active_run.json`). Quarantine refs, `published.json`, `notes.jsonl` and the queue work as before.
3. If you run 0.2.81's installer again, it rewrites `config.toml` from scratch, dropping every key it doesn't know, including a `model` line.

0.2.81 and the versions before 0.3.3 merge more kinds of fixes by themselves than the allowed kinds do, so a fix that waits for you now can merge on its own after a rollback to any of them. You lose the item list, your dismissals and replies, and the `[repo]` settings. Upgrading again migrates from what remains: one item for each prepared fix still in your checkouts.

## Uninstall

```sh
PLUGIN_ROOT="$(cat "${XDG_STATE_HOME:-$HOME/.local/state}/improvement-loop/plugin_root")"
python3 "$PLUGIN_ROOT/loop/install.py" --uninstall
```

Before you purge, run `improve` and settle branches until it lists none as `waiting: pull request open`: merge or close each pull request, then run `improve ship`. If ship reports `kept:` or `published branch has no PR`, follow [Troubleshooting](#troubleshooting) first. Without a branch's `published.json` entry, a branch whose quarantine ref is still ahead of `origin/main` looks ready again after a later install, and ship then fails on it, for example with `unexpected existing PR for an unpublished branch`.

To also delete the whole state directory, run this instead of the last line, with `PLUGIN_ROOT` set as above:

```sh
python3 "$PLUGIN_ROOT/loop/install.py" --uninstall --purge
```

`--uninstall` removes the `improve` command, `config.toml`, `plugin_root` and `python`. That turns the loop off, because both hooks do nothing without `config.toml`. It removes whatever is at `~/.local/bin/improve`. It keeps your notes, logs and queue, your items (`state.json` and `status.json`) and the quarantine refs in your checkouts. It prints `uninstalled; kept notes, logs and queue in <state directory>`.

`--purge` also deletes the whole state directory, including `published.json`, and prints `removed <state directory>`. It restores permissions a review or a test took away, as the worker does. When the state directory is a link to a directory, such as one on another disk, `--purge` empties the directory it leads to and then removes the link. It refuses a link that leads to `/`, your home directory or a parent of it, says so on standard error, exits 1 and removes nothing. If something stays anyway, it says `could not remove everything in <state directory>` on standard error and exits 1. Quarantine refs stay in your checkouts. Branches already pushed, pull requests and marketplace changes stay as they are.

If the loop is uninstalled and later installed again, it picks up the kept queue, notes and items.
