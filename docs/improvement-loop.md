# Improvement loop

The improvement loop learns from your Claude Code sessions. It reads a session's transcript and looks for rework: repeated failures, corrections from you, edits that were reverted. A review only diagnoses: when the cause traces to a file in one of the repos you chose, it records a finding with a plan for the fix, and it counts the sessions that show the same problem. It prepares no fix by itself. You ask for one with `improve fix <id>`, which prepares a tested and reviewed fix on a branch of its own. Everything that needs you becomes a numbered **item** in the list `improve` prints. You start reviews yourself with `improve review`, or you turn on a timer that starts them for you. You read a fix with `improve show`, then run `improve ship` to publish it.

The loop is off until you install it. It works with Claude Code only, on macOS, Linux and Windows through WSL2 (Windows Subsystem for Linux, version 2). Nothing is pushed or merged until you run `improve ship` yourself. The timer works on Linux, and on WSL2 with systemd turned on. On macOS you run reviews by hand.

## Contents

- **Get started:** [Quick start](#quick-start), [From a session to a shipped fix](#from-a-session-to-a-shipped-fix), [Requirements](#requirements), [platforms](#platforms), [limits today](#limits-today) and [Install](#install)
- **Day to day:** [The `improve` command](#the-improve-command): [list](#improve), [items and their states](#items-and-their-states), [show](#improve-show-id), [fix](#improve-fix-id), [what a review records](#what-a-review-records-the-brief-files-and-the-issues-file), [suggestions](#suggestions-outside-your-repos), [dismiss](#improve-dismiss-id-reason), [clear](#improve-clear-id-and-improve-clear---all), [what the loop deletes](#what-the-loop-deletes), [repos](#improve-repos), [folders without git](#folders-without-git), [apply](#improve-apply-id), [review](#improve-review), [review --dry-run](#improve-review---dry-run), [report](#improve-report), [pause and resume](#improve-pause-and-improve-resume), [the timer](#improve-timer-on-and-improve-timer-off), [--json](#improve---json), [help](#improve---help), [ship](#improve-ship) and [reviewing a branch first](#review-a-branch-before-you-ship-it); [findings without a prepared fix](#findings-without-a-prepared-fix); [what you can change](#what-you-can-turn-on-off-or-change) and [environment variables](#environment-variables)
- **What it does:** [When reviews start](#when-reviews-start), [token use and the time limit](#token-use-and-the-time-limit), [what a review may read, write and never do](#what-a-review-may-read-write-and-never-do), [where the loop keeps things](#where-the-loop-keeps-things) and [hidden refs](#hidden-refs-that-hold-prepared-fixes)
- **Safety and trouble:** [Security limits and known risks](#security-limits-and-known-risks), [Troubleshooting](#troubleshooting), [Upgrade from 0.4.1](#upgrade-from-041), [Roll back](#roll-back) and [Uninstall](#uninstall)

## Quick start

1. Check the [requirements](#requirements): Python 3.11 or later, `git`, `jq` and `claude`. Linux and WSL2 also need `bwrap` and `socat`, and the timer needs a systemd user manager. `gh`, signed in with `gh auth login`, is optional: with it, `improve ship` opens and merges pull requests on GitHub; without it, or on another host, ship pushes the branch and stops.
2. Make sure the git repos you want the loop to improve are cloned on this machine. A marketplace checkout is optional: with one, `improve ship` also updates its pins on GitHub (see [limits today](#limits-today)).
3. In Claude Code, ask: "Set up the improvement loop." The [setup skill](../claude/skills/improvement-loop-setup/SKILL.md) finds the plugin repos your marketplace lists, asks you which other repos to add, shows you what it will install and asks once before it installs. On Linux it also asks whether to install the timer. To install without the skill, see [Install](#install).
4. Run `improve review --dry-run` to see which of your recent sessions a review would cover, then `improve review` to review them now. If you installed the timer, it also reviews sessions you have left for two hours, at most 2 each time it runs and 10 a day. Reviews use your Claude tokens.
5. In a later session, Claude Code tells you when a fix needs your OK or a finding needs a look. Run `improve` to see the numbered items.
6. Read a finding with `improve show <id>`. For one you want fixed, run `improve fix <id>` in your own terminal: it shows the plan and asks before it starts a model run, which uses your tokens. Then read the fix with `improve show <id>` and run `improve ship` in your own terminal. Drop an item you don't want with `improve dismiss <id>`. Dismiss a problem only to stop hearing of it: if it comes up again within the findings window, it is only counted. To delete an item and every record of it instead, run `improve clear <id>`.

## From a session to a shipped fix

**1. A review starts.** You run `improve review`, or the timer runs `improve review --auto` every 15 minutes. The loop first chooses sessions without spending tokens: sessions with new work whose repos got commits by you or the model. The timer takes only sessions you have left for two hours. `improve review --dry-run` shows the choice.

**2. A headless session diagnoses.** For each chosen session the loop clones your configured repos into a fresh run directory, from your checkouts at the default branch your last `git fetch`, pull or push left there; it fetches nothing from the network. The clone calls that branch `origin/main`, whatever it is named. It also writes the [issues file](#the-issues-file), the list of items the review searches for repeats. It then starts a **headless session**, a Claude Code session with no person attached that runs from a prompt ([`loop/prompt.md`](../loop/prompt.md)) and can't ask you anything. The session reads the transcript, applies the diagnosis steps of the [implementation post-mortem](../skills/implementation-post-mortem/references/diagnose.md) and records one **note**: `clean` (nothing wrong) or `note-only` (it found a problem). Each problem becomes a **finding**: its cause, the file it traces to, up to 10 other files tied to it and a **brief**, the plan for a fix, written now because a fix run reads no transcript (see [what a review records](#what-a-review-records-the-brief-files-and-the-issues-file)).

**3. It records what it found, and prepares no fix.** A review never prepares a fix, however often a problem comes up. It looks each problem up in the issues file first, because the same problem may already be an item. A repeat joins that item, and a session counts once, however often it shows the problem: a review of the same session again, or of a resumed one, adds nothing, and a forked session counts as another. `improve` and `improve show` print the count as `seen in <n> sessions`. The count is evidence for you, and it decides nothing: you can ask for a fix after one session. A problem that comes back after a shipped fix makes a new item that says which fix it repeats (see [when a fixed problem comes back](#when-a-fixed-problem-comes-back)). A branch that a review names is dropped, and `logs/worker.log` says so.

**4. You ask for a fix.** In your own terminal, `improve fix <id>` prints the item and its plan, asks, and then starts one **fix run**: a headless session that reads no transcript and doesn't diagnose again. It checks the brief against the code in a fresh clone, and stops with a note if the problem is gone. A fix needs a source file inside one of your repos and a cause the repo's kind allows. In a plugin repo or a skill repo, the cause must be generic: it would affect any user of it. In an ordinary repo, it must be a defect the session left or introduced that later work shows, a missing or wrong test for such a defect, the repo's own agent instructions when they misled the agent, or work the session clearly meant to finish; a new feature, a refactor without evidence, a style change and anything that needs a product decision never count. See [`improve repos`](#improve-repos) for the kinds. A subagent makes the change on a new branch from the clone's `origin/main`, a separate reviewer subagent reviews the diff, and the run commits only a diff the reviewer passed. The prompt forbids changes to [CI and git configuration](#ci-and-git-configuration) files; a cause that needs one ends as `not prepared`. A problem that has a change gets no second one: ship it, or discard it (see [Discarding a fix](#discarding-a-fix), which says what works once ship has pushed it). See [`improve fix`](#improve-fix-id).

**5. The loop imports the result.** For a review, it turns the note into items, or adds the session to an item that is the same problem (a `clean` review makes none), adds the note to `notes.jsonl` and deletes the run directory. For a fix run, it copies the branch the note names into the checkout of the item's repo, as a hidden **quarantine ref**, only while the item is still `open` with no change, and gives the item that change. Otherwise it records why on the item. A fix run changes no other item and adds nothing to `notes.jsonl`. Nothing is checked out and nothing is pushed.

**6. You find out.** The next time you start Claude Code, the `SessionStart` hook prints a one-line count of what needs you, and `improve` lists the items (see [`improve`](#improve)).

**7. You review, then ship.** Read an item with `improve show 7`, which prints the change and its diff, then run `improve ship` in your own terminal. Ship tests each branch in a sandbox and pushes it. On GitHub with `gh` signed in, it also opens a pull request, and it merges the pull request only when the change is of a kind that may merge by itself and [GitHub's checks allow it](#what-ship-reads-before-a-merge), and then points the marketplace at the merge, if you configured one; otherwise it leaves the pull request open, and after you merge it, `improve ship` run again updates the marketplace and cleans up. [`improve ship 7`](#improve-ship-id) shows one fix, asks, and ships only that one, merging it even when it is a kind you merge yourself. On any other host, or without a `gh` login, the push is the end: the item is done, ship prints the link the host gives for a request, and you open and merge it there. See [`improve ship`](#improve-ship).

## Requirements

| Requirement | Why |
| --- | --- |
| Python 3.11 or later | The installer and the loop's scripts need it. The installer records the interpreter it ran under in a file named `python`. The `improve` command runs under it, and so do ship's tests. The hook uses `python3` on `PATH`. |
| `git` | Clones, branches, refs and pushes. Any `origin` works: a host such as GitHub, GitLab, Gitea or Bitbucket, a path or `file://`. |
| `gh`, signed in with `gh auth login`, optional | With a github.com origin, `improve ship` opens and merges pull requests. Without `gh`, or without a login, ship pushes the branch and stops. Nothing else needs `gh`, and the installer doesn't check for it. |
| `jq` | The installer requires it. This guide uses it to read `notes.jsonl`; see [Findings without a prepared fix](#findings-without-a-prepared-fix). |
| `claude` | Starts the headless sessions. |
| `bwrap` (bubblewrap) and `socat`, on Linux and WSL2 only | Claude Code's sandbox needs both. The installer refuses to install without them or when `bwrap` can't run a sandboxed command. |
| `python3` on `PATH` for the hook | Like the plugin's other hooks, the loop's `SessionStart` hook runs under whatever `python3` is on `PATH`. It exits at once until you install the loop, on Python 3.8 or later. Once it's installed, it warns you if that `python3` is older than 3.11. |
| A systemd user manager, for the timer only | `systemctl --user` must work. Most Linux desktops have it. WSL2 needs `systemd=true` under `[boot]` in `/etc/wsl.conf`, then a restart of WSL. Without it, `improve timer on` refuses and you review by hand. |

macOS and Linux differ in their sandboxes. On macOS, `improve ship` runs branch tests under the built-in `sandbox-exec`, the installer checks that `sandbox-exec` can run the ship profile, and nothing extra is needed. On Linux, ship uses `bwrap`, Claude Code's sandbox needs `bwrap` and `socat`, and each review checks `bwrap` before it starts (see [What a review may read, write and never do](#what-a-review-may-read-write-and-never-do)). The `GIT_SSH_COMMAND` caveat under [Barriers against pushing](#barriers-against-pushing) applies to Linux.

### Platforms

macOS, Linux and Windows through WSL2 are supported; run everything inside the WSL2 Linux distribution. Windows without WSL2 and other systems are not.

### Limits today

- **Claude Code only.** The installer refuses to install or discover in a Codex session; `--help` and `--uninstall` still work there. Codex doesn't load the setup skill and doesn't register the loop's hooks.
- **A marketplace checkout is optional.** The installer and `config.toml` may name none. Without one, ship runs no marketplace check, and a merged GitHub fix ends `done` with `merged`, with the note `no marketplace configured`. With one, `improve ship` updates the marketplace's pins.
- **Pull requests only on GitHub.** Ship opens and merges pull requests only for a repo whose `origin` is a [github.com address](#which-addresses-count-as-github) and while `gh` is signed in. Every other origin gets the branch pushed and nothing more. A marketplace you configure must be a git checkout with an origin, and [the marketplace pin](#improve-ship) works on GitHub only.
- **The default branch is the base.** Branches rebase onto the branch your checkout's `origin/HEAD` names, or `origin/main` when `origin/HEAD` names nothing, and pull requests target that branch. The marketplace checkout must be on `main`.
- **Any git repo, checked by its kind.** A repo with a manifest, `plugin.json` or `.claude-plugin/plugin.json`, on its default branch is a plugin repo. Only a plugin repo gets the manifest checks and the version bump when ship prepares a fix, so its version must be made of dot-separated integers such as `0.4.7`. Another repo ships its fix as it is.
- **The loop fixes the repos you chose.** You choose them at install or with [`improve repos add`](#improve-repos-add-path). It changes no other repo.
- **One fix per branch, one branch per item.** Every fix goes on a new branch, and a later run never adds to it. A review searches the [issues file](#the-issues-file), which lists the items on your list, the ones you dismissed and your saved replies, so a problem that comes up again can join its item instead of making a new one.
- **Every repo needs a default branch the loop can tell.** A configured repo lists as [unreadable](#when-a-repo-cant-be-read) when its `origin/HEAD` names a branch of origin that is gone, also when `origin/main` exists, or when it has no `origin/HEAD` and no `origin/main`. It stays that way until `git fetch origin` and then `git remote set-head origin --auto` set it.
- **A repo's `ship` setting has no effect yet.** See [config.toml](#configtoml).
- **The timer is for Linux.** On macOS, `improve timer on` refuses and reviews run only when you run `improve review`. Automatic reviews for macOS come in a later release.
- **Reviews use the last fetched default branch.** A review clones from your checkout and fetches nothing, so it starts from the code your last `git fetch`, pull or push left there. See [`improve review`](#improve-review).

## Install

You can ask Claude Code to set up the loop, which runs the [setup skill](../claude/skills/improvement-loop-setup/SKILL.md). The skill uses `--discover` to find your marketplace and the plugin repos it lists, asks you for every other repo you want, shows you the repos, the marketplace, every path the installer will add and the token use, and asks for one confirmation. On Linux and WSL2 it also asks whether to install the timer. Then it runs the installer with `--yes`, and with `--timer` when you said yes to the timer. Run the skill again on a computer that already has the loop: the installer keeps the repos already configured and adds the new ones.

To run the installer yourself, first find this plugin's folder, which the examples call `PLUGIN_ROOT` (the command prints one line per scope if the plugin is installed more than once; use the first), then run `--discover` and the install:

```sh
PLUGIN_ROOT="$(claude plugin list --json | jq -r '.[] | select(.id | startswith("independent-implementation@")) | .installPath' | head -n 1)"
python3 "$PLUGIN_ROOT/loop/install.py" --discover --search ~/src
python3 "$PLUGIN_ROOT/loop/install.py" --repos ~/src/agent-foo-plugin ~/src/agent-bar-plugin --marketplace ~/src/agent-plugin-marketplace
```

`--discover` finds checkouts and changes nothing. Leave out `--repos` and the installer discovers the repos, looking in `--search` or, by default, the current directory. Discovery finds only the plugin repos that a marketplace there lists, so name every other repo with `--repos`. Leave out `--marketplace` and it keeps the marketplace already in `config.toml`, else takes the one it finds there, else uses none. After the loop is installed, `plugin_root` in the state directory holds the same folder, so any later shell, and the reinstall and uninstall commands below, can read it, honoring `XDG_STATE_HOME`:

```sh
PLUGIN_ROOT="$(cat "${XDG_STATE_HOME:-$HOME/.local/state}/improvement-loop/plugin_root")"
```

### What the installer shows before it writes

It prints everything it will add, the consent text and the repos and marketplace the loop may change. Then it asks for confirmation. This is an example:

```
The installer will add:
  /home/you/.local/state/improvement-loop
      state directory: notes, logs and review runs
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

  If you install the timer, every 15 minutes it starts a background Claude session to
  review each Claude Code session you have left for two hours whose repos got commits,
  at most 2 each time and 10 a day. Without the timer, reviews run only when you run
  improve review. Reviews use your tokens. Nothing is pushed until you run improve ship.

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

The repo list holds every repo the loop will be able to change, the ones already in `config.toml` included. With `--timer`, the screen ends with the text of the two systemd unit files, and the one question covers them. On macOS the consent text reads `Reviews run only when you run improve review; the timer isn't available on macOS yet. Reviews use your tokens. Nothing is pushed until you run improve ship.` With no marketplace, the line reads `Marketplace: none`. Only the answer `y` installs. Any other answer, or end of input, prints `Cancelled; nothing was written.` and exits 1. With `--yes`, the same screen prints and the question is skipped. If `~/.local/bin` isn't on your `PATH`, the installer warns you; add it to run `improve` by name.

### Installer options

| Option | What it does |
| --- | --- |
| `--repos PATH ...` | The git checkouts the loop may change: plugin repos, skill repos or ordinary repos, on any host. Give one or more paths. |
| `--marketplace PATH` | Optional. The checkout that holds `.claude-plugin/marketplace.json`. |
| `--search DIR` | Where to look for checkouts you didn't name. The default is the current directory. Discovery looks in `DIR` and its immediate subdirectories, takes the first checkout that holds a `marketplace.json`, and treats a checkout as a plugin repo when its origin is listed there. |
| `--discover` | Prints the marketplace and the plugin checkouts that marketplace lists as JSON, with the paths an install would add, and writes nothing. It still checks the requirements first. |
| `--yes` | Prints the same list of what will be added, then skips only the question. Use it in scripts. The setup skill uses it after you've confirmed. |
| `--timer` | Also installs the timer: two systemd user unit files that run `improve review --auto` every 15 minutes. The one confirmation covers them, and `--yes` skips their question too. It needs a systemd user manager, so it works on Linux and on WSL2 with systemd turned on. On macOS it exits 2 and writes nothing. When the timer can't be installed, the loop stays installed, and the installer prints `the loop is installed, but the timer isn't: <reason>; run improve timer on later` and exits 1. |
| `--uninstall` | Turns the timer off, then removes the `improve` command, `config.toml`, `plugin_root` and `python`. See [Uninstall](#uninstall). |
| `--purge` | With `--uninstall`, deletes the whole state directory. When it is a link, empties what it leads to and removes the link. |
| `--help` | Describes these options and changes nothing. |

`--discover` prints JSON with `marketplace`, `repos` and `installs`, which lists the same six paths as the confirmation, in the same order, each as `{"path": ..., "purpose": ...}`.

### What the installer refuses

The installer checks before it writes anything and exits 1 with a message when (every installer refusal exits 1; `improve` itself exits 2 for its own):

- a required tool is missing or the sandbox can't run a command (`missing requirements: ...`). `gh` isn't one of the tools;
- the platform isn't supported, or the session is a Codex session;
- a path can't be added: its folder name doesn't fit a git ref, another configured repo has the same name, it lies inside another repository, it isn't a folder, or, as a [folder without git](#folders-without-git), it holds the loop's data or Claude's sessions, shares files with a configured path or can't be read. The [repo refusals](#improve-repos-add-path) give the lines. The same lines come from `improve repos add`. The marketplace, when you name one, must be a git checkout with an origin (`not a git checkout with an origin: <path>`) and have `.claude-plugin/marketplace.json`. The origin may be on any host. `--discover` still finds plugin checkouts by the GitHub address their marketplace entries give, so pass `--repos` for a checkout whose origin is on another host;
- `config.toml` doesn't parse, or holds a value the installer can't rewrite (see [config.toml](#configtoml));
- the git `user.name` or `user.email` of a checkout would trip the [privacy scan](#the-privacy-scan), because every shipped commit carries it;
- the state directory is inside a temporary area the review sandbox can write (see [Where the loop keeps things](#where-the-loop-keeps-things));
- `--timer` is given on macOS, which has no timer yet (the installer then exits 2).

### What gets installed

| Path | Purpose |
| --- | --- |
| `~/.local/state/improvement-loop` | The state directory: notes, logs and review runs. Private to you (mode 0700). |
| `~/.local/state/improvement-loop/config.toml` | The repos and marketplace the loop may change. |
| `~/.local/state/improvement-loop/plugin_root` | Where this plugin is installed, so the `improve` command finds it. |
| `~/.local/state/improvement-loop/claude_dir` | Where Claude Code keeps your sessions, from `CLAUDE_CONFIG_DIR` when the installer ran, else `~/.claude`. Reviews read sessions from it and start `claude` with it. |
| `~/.local/state/improvement-loop/python` | The Python the `improve` command runs under. |
| `~/.local/bin/improve` | The `improve` command, a short shell script. |
| `~/.config/systemd/user/improvement-loop.service` and `.timer`, only with `--timer` or `improve timer on` | The timer's two unit files. See [`improve timer on`](#improve-timer-on-and-improve-timer-off). |

The state directory is `$XDG_STATE_HOME/improvement-loop` when `XDG_STATE_HOME` is set, and `~/.local/state/improvement-loop` otherwise. The installer changes nothing else on your machine, apart from creating any missing parent folders. Later, the loop also adds hidden refs inside your checkouts' `.git` folders; see [Hidden refs](#hidden-refs-that-hold-prepared-fixes).

Running the installer again is safe. To reinstall or to add a repo, read `PLUGIN_ROOT` as shown above and run `python3 "$PLUGIN_ROOT/loop/install.py"` with the `--repos` and `--marketplace` paths you want. The installer merges into `config.toml`: it keeps the repos already listed, adds the ones you name to `repos`, sets `marketplace` when you give one, and keeps everything else, including a `model` line, `installed_at` and each repo's `[repo]` table. The installer rewrites `plugin_root`, `python` and `claude_dir`, and reports each file as `written` or `unchanged`. To add one repo without the installer, run [`improve repos add`](#improve-repos-add-path). To remove a repo, run [`improve repos remove`](#improve-repos-remove-path).

The `SessionStart` hook refreshes `plugin_root` so a plugin update doesn't leave `improve` pointing at an old folder, but only under the rule in [The `SessionStart` hook](#the-sessionstart-hook). The installer sets it directly.

## The `improve` command

`improve` is a small command with a few jobs: show what the loop prepared, take items off the list, review your sessions, start and stop the timer, and publish fixes. It never changes your checkouts' branches or the origin until you ask it to ship.

### `improve`

Lists the loop's **items**, one per line, in order of their numbers. An item is one thing that needs you: a finding, a prepared fix, or a question. Only items that still need you are listed; see [Items and their states](#items-and-their-states). With no items it prints `No items.`

```
$ improve
#7   approval  waiting: ready to ship             agent-foo-plugin  agent-foo-plugin 2026-12-22  seen in 2 sessions
#8   approval  waiting: changes a protected path  agent-bar-plugin  agent-bar-plugin 2026-12-21  seen in 1 session
#9   finding   open                               agent-foo-plugin  agent-foo-plugin 2026-12-20  seen in 3 sessions
#11  finding   blocked: contains private text     agent-foo-plugin  agent-foo-plugin 2026-12-19  seen in 1 session
A review started at 14:05 by the timer is running.
2 loop run(s) failed — see /home/you/.local/state/improvement-loop/logs
```

The columns are the item's number, its label, its state and reason, its repo (`-` when no configured repo applies), and the project and date of the first session it came from. An item with no session, such as a fix found in a checkout, shows its repo and the date of its newest commit. An item with at least one session ends its line with two spaces and `seen in <n> sessions` (`seen in 1 session` for one): how many sessions showed the problem. A problem that [came back after a fix](#when-a-fixed-problem-comes-back) ends it with `; repeats #<id>`, the item whose fix it repeats.

An item with [suggestions](#suggestions-outside-your-repos) has one more line under it for each, `strongly suggested <id>.<n>: a change to <source>`, and one for each dismissed suggestion its fix needs, `<id>.<n> dismissed: the fix can't work without it`.

After the items, `improve` prints these lines when they apply:

- Which run holds the loop's lock, when one does: `A <review|fix run|ship|cleanup> started at <time> by <you|the timer|a session that ended> is running.` The time is your local time, with the date added when the run started on another day. `a session that ended` is a worker from 0.4.1.
- The number of failed runs (the `failed` notes, the notes whose changes couldn't be applied, and reviews that started and left no note, from the last 24 hours) and where their logs are, and the number of repos the last review skipped. A fix run that fails isn't counted here: its failure shows on its item (see [`improve fix`](#improve-fix-id)).
- The sessions the last automatic run left waiting, when you can act on the cause: `<n> sessions wait for a review: <reason>.` The reason is `today's 10 automatic reviews have started`, `the last 2 reviews failed, so automatic reviews start again at <local YYYY-MM-DD HH:MM> or when a review you run succeeds`, `reviews need 2 GiB free in <state>` or `the timer can't find the tools reviews need; run improve review to see which, then improve timer on from a shell where they work`. Sessions that the limit of 2 reviews a run left for the run 15 minutes later aren't counted.
- `<n> sessions couldn't be read`, and `<n> sessions weren't read: a run reads the 1,000 most recently active within 10 minutes.`, as the last review or timer run found them.
- After an upgrade from 0.4.1, until you set up the loop again or turn the timer on: `Automatic reviews now need the timer: run improve timer on. To keep reviewing by hand, ask Claude in a new session to set up the improvement loop again.` On macOS: `Automatic reviews aren't available on macOS yet. To keep reviewing by hand with improve review, ask Claude in a new session to set up the improvement loop again.` See [Upgrade from 0.4.1](#upgrade-from-041).
- While automatic reviews are paused: `Paused since <local time>: no automatic reviews until improve resume.` It replaces the lines about the last run.
- The repos it couldn't read; see [When a repo can't be read](#when-a-repo-cant-be-read).

Plain `improve` only reads. It runs local git commands, makes no network call, and writes nothing except the results of checks that were due (below), the migration described next and, when you dismissed a fix, the sweep of its ref. It exits 0 when it can read the loop's state; see [Exit codes of `improve`](#exit-codes-of-improve).

**The first command after an upgrade** that loads the loop's state, usually `improve`, migrates what 0.2.81 left behind: one item for each prepared fix still in your checkouts. Old notes in `notes.jsonl` make no items, so the list doesn't fill with old findings. The migration runs once, and it also adds an `installed_at` time and a `[repo]` table for each repo to `config.toml` (see [config.toml](#configtoml)).

**Checks.** A prepared fix is a quarantine ref that is ahead of your repo's default branch, the one `origin/HEAD` names, or `origin/main` when it names none. The listing compares against your checkout's last-fetched copy of it, so run `git fetch origin` in the checkout first if you want it current. Each fix gets the privacy check, the check for [CI and git configuration](#ci-and-git-configuration) and the rules for [changes you merge yourself](#changes-you-merge-yourself) once, and again when its commit or the plugin's merge rules change. A fix that fails a check is `blocked`, and so is one that is too big to check: each git command gets 30 seconds, 64 MiB of output and, on Linux, 1 GiB of memory, and all of one fix's commands together 60 seconds and 128 MiB. Checks also have a limit on path names: a tree of more than 1,000,000 distinct file and folder names or 64 MiB of name text is too big (`the files and folders have more than 1,000,000 names`, `the names of the files and folders hold more than 64 MiB`), and so is a changed path of more than 4,096 bytes (`a changed path is longer than 4,096 bytes`). `improve show` names the limit, and `improve ship` stops at it with `the checks stopped: <limit>` and exit 1. A result's detail holds at most 500 characters, and a result stored by an earlier version has none until the next listing checks the fix again. A fix merges by itself only when every file it changes is of an allowed kind and no manual-merge rule applies; otherwise it lists as `changes files you merge yourself` or `changes a protected path`. On GitHub with `gh` signed in, you merge its pull request yourself. Elsewhere ship pushes every fix and stops, so you merge the pushed branch.

**Sweeping.** `improve dismiss` deletes a fix's quarantine ref unless a run holds the loop's lock; then that run's next sweep deletes it, so a running review never imports a dismissed fix back and ship never ships one. When nothing holds the lock and a dismissed fix still has a ref, a listing or a dismissal sweeps it. If git refuses to delete a ref, it stays, a later listing tries again, and the item stays dismissed and never ships.

The `SessionStart` message counts these items the same way; see [The `SessionStart` hook](#the-sessionstart-hook).

#### Discarding a fix

A fix that can't ship, such as a blocked one, stays, and each `improve ship` reports it as failed (exit 1) until you discard it. The two ways differ in what comes next.

To stop fixes for the problem, run `improve dismiss <id>`. The item leaves the list, its quarantine ref is deleted, and if the problem comes up again within the [findings window](#what-the-loop-deletes) it is only counted. An open pull request stays open. To delete the item as well, with no record of the decision, run [`improve clear <id>`](#improve-clear-id-and-improve-clear---all).

To let the problem start over, delete the quarantine ref yourself, before ship has pushed the fix. `<repo>` is your checkout's directory name, and `<suffix>` is the branch name `improve show` prints, without `auto-improve/`.

```sh
git -C <your checkout> update-ref -d refs/improvement-loop/quarantine/<repo>/<suffix>
```

No other ref needs to go, because ship makes no branch in your checkout. The next `improve` finds the ref gone and marks the item `done`, with the reason `removed outside the loop`. A session that shows the problem later starts a new item with that one session and its own brief, and you can ask for a fix for it with `improve fix`. If a ref with that name comes back later, ahead of `origin/main`, it becomes a new item.

Once ship has pushed the fix, deleting the ref does nothing: the item stays `waiting`, and a later session that shows the problem is only counted. If the fix has a pull request, close it on GitHub without merging it and run `improve ship`, which also publishes every other prepared fix you haven't dismissed, so read them first. The item then becomes an open finding that keeps its sessions and its brief, so `improve fix <id>` may prepare a new fix.

A fix pushed with no pull request can't be restarted this way. On GitHub, if you don't want it, dismiss it, because `improve ship` would otherwise finish it. After a dismissal, ship publishes and merges nothing for that fix. While its branch is on the origin and `gh` is signed in, each run prints `skipped: dismissed while it shipped; its branch is pushed to origin and no pull request was opened` and exits 0. Without a `gh` login, each run prints `failed: gh isn't signed in; run gh auth login, then improve ship` and exits 1. Once the branch is gone from the origin, each run prints `failed: published branch has no PR` and exits 1, until you remove its entry from `published.json` as the second bullet of [the repair](#repairing-published-branch-has-no-pr) says.

A fix that ship pushed without opening a pull request, because there is no `gh` login or the origin isn't on GitHub, is done: the item leaves the list as `pushed to origin; merge it there`. Deleting its ref does nothing then, and the branch stays on the origin until you merge or delete it there. A ship that was cut off around its push is different: see [Running ship again](#running-ship-again) for the ways out of a push that fails every time.

### Items and their states

Each item has a label, which says what it needs from you, and a state, which says where it is. Every item has a number that never changes and is never reused, not even after the item is deleted. `improve show 7`, `improve dismiss 7` and `improve clear 7` take it as `7` or `#7`. A [suggestion](#suggestions-outside-your-repos) has a number inside its item, such as `7.1`, which only `dismiss` and `clear` take.

| Label | What it needs from you |
| --- | --- |
| finding | Nothing to ship: a problem a review found with no change ready, or a change that is blocked. Read it with `improve show`. Run `improve fix <id>` to have a fix prepared, or dismiss it to stop hearing of the problem. |
| fix | Nothing but a rerun. A change that merged and has a step left; `improve ship` finishes it. |
| approval | A change that waits for you. Run `improve ship` to ship it, or `improve dismiss` to drop it and stop fixes for that problem. |
| question | Something only you can answer. Reviews don't ask any yet, so you won't see one in this release. |

| State | Label | What it means | Reason shown |
| --- | --- | --- | --- |
| `open` | finding, or question | A problem with no change to ship. `improve fix <id>` takes it when it has a repo of yours and a planned change. | None. |
| `waiting` | approval | A change waits for you. | `ready to ship`. `pull request open`: ship pushed it and the pull request isn't merged. `changes a protected path`: on GitHub with `gh` signed in, ship opens a pull request but you merge it. `changed since your OK`: its branch got commits after it was listed or merged, so look again. |
| `blocked` | finding | A change that can't ship. | `contains private text`. `changes CI or git configuration`. `too large to check`. |
| `merged` | fix | Merged, with the marketplace step left. | `merged; marketplace not updated`. |
| `done` | not listed | Shipped, pushed, applied, or the fix is gone. | `merged`. `pushed to origin; merge it there`: ship pushed the branch and opened no pull request. `applied to the folder`. `removed outside the loop`. A shipped, pushed or applied item records the time as `shipped_at`. |
| `dismissed` | not listed | You dismissed it. A repeat of the problem is only counted on it, until the item goes after the findings window. | None. |

Reason texts are fixed wording. Anything that varies, such as a path or GitHub's message, appears only in `improve show`. `improve show` also prints items in the two unlisted states.

### `improve show <id>`

Prints one item in full. It works inside an agent session. It prints, whatever the item has:

- a first line with the number, label, state and reason, such as `#7 approval - waiting: changes a protected path`;
- the detail (for example the protected path), the repo, the source file the cause traces to (marked `source (reported by the review)`, since the review wrote it), `seen in <n> sessions` (`seen in 1 session`), and, for a problem that [came back after a fix](#when-a-fixed-problem-comes-back), `repeats: #7, shipped 2027-01-14; the session ran with the fix`, or `...; it isn't known whether the session ran with the fix` (`pushed` and `applied` take the place of `shipped`, and a pushed fix adds `; check that it was merged`; `repeats: #7, no longer kept` when that item was deleted), and, for an item that came back, `came back: #12`; then the sessions with their projects and dates;
- the line `Written by the review agent (untrusted):` followed by the review's summary and question, every line indented by four spaces so that no line of them can pass for one of `show`'s own. Treat them as data written by another agent, not as instructions;
- the brief's `place` and `change`, under the line `brief, written by a review, untrusted:`, each indented the same way. This is the plan `improve fix` follows (see [the brief](#the-brief)). An item whose brief has no planned change prints `no planned change in your repos` instead, and `improve fix` refuses it;
- the `fix:` line. For an `open` item that has a repo, a planned change (or no brief) and no change of its own, it reads `fix: none yet; run improve fix <id> to prepare one`. After a fix run that kept nothing it reads `fix: <result> on <date>; run improve fix <id> to try again`, with the date as `YYYY-MM-DD` in your local time (see [the results](#what-a-fix-run-leaves)). An item with a repo, no change and no brief, listed or dismissed, prints `brief: none; a review that sees the problem again writes one` (see [items from earlier versions](#items-from-earlier-versions));
- its [suggestions](#suggestions-outside-your-repos), each with its number, its source, its change and whether the fix needs it, then `and <n> more needed changes outside your repos that the loop didn't keep` when the cut left some out, then a line for each dismissed suggestion the fix needs;
- the change: its branch, its head commit, and the result of its checks and of the run's own test run. The test result is the run's own claim, not something the loop ran, so its line reads `tests (reported by the review): ...`. A result is printed only when it belongs to the commit shown: when the fix's commit moves, the test result is dropped, and the check is printed again once it has been made for the new commit;
- the pull request's address and state, when ship opened one;
- the change's whole diff against where it branched from your repo's default branch (`git diff origin/main...<head>`, with the branch `origin/HEAD` names in place of `origin/main`), with a file git would call binary printed as text, so you never approve a part you didn't see. The loop reads it with its own git options, so your git settings and the checkout's `.gitattributes` and `.gitmodules` can't change or hide part of it. It reads it as it reads your checkout in a review: within `IMPROVEMENT_LOOP_SCAN_TIMEOUT` seconds (20 by default), at most 64 MiB of output, and with no fetch. A diff that passes a limit is not shown in part: `show` prints `the change can't be read:` and the reason. So does a diff in a partial clone that needs an object the checkout lacks, since git doesn't fetch it. A control character is shown in a visible form and never sent to your terminal: `^M` for a carriage return, `^[` for escape, `^?` for delete, and `<U+XXXX>` for a C1 or bidirectional control, a lone surrogate or any character that displays nothing (the soft hyphen, the zero-width characters, the byte order mark, the tag characters and the like, which can hide text). A `^M` you see is a real carriage return unless the file itself holds a caret and an M;
- any replies, with how they arrived and when. A reason you gave to `improve dismiss` is one;
- the last line, `more: improve show <id> --detail`, only when the item has something more to show with `--detail`.

If git can't read the change, for example because the commit is gone from the checkout, a limit was passed or a partial clone lacks an object the diff needs, `show` says so and exits 0. `show` changes nothing except the result of a check that was due.

`improve show <id> --detail` adds what a decision about a fix rarely needs: the item's [associated files](#associated-files), with the source of each suggestion among them, and the rest of the brief, which is `evidence`, `transcript <id8>, lines <numbers>` (the session and the transcript lines that show it), `ruled_out`, `verify` and `judged against <short sha>` (the commit the review judged the problem against). The cause, the source, the count, the brief's `place` and `change` and the `fix:` lines are in plain `show`, and none of them moves behind `--detail`. An item from an earlier version has only its source, so its plain `show` has no `more:` line.

`improve show 7 --json` prints the stored item as JSON instead, brief, files and suggestions included. `--detail` with `--json` is a usage error, exit 2.

### `improve fix <id>`

Prepares a fix for one item, when you ask. It starts one model run, a **fix run**, that follows the item's [brief](#the-brief) in a copy of the item's repo, and the run uses your tokens. Nothing in your files changes until you run `improve ship`. Run it in your own terminal: without a terminal, or inside an agent session, it exits 2 and changes nothing. It takes the run lock, so it exits 3 while a review, a ship or another command holds it (with [the lock text](#improve-review)).

```
$ improve fix 9
(the item as improve show 9 prints it, with the brief's place and change)
This starts a model run that prepares a fix for #9 in a copy of agent-foo-plugin. Nothing in your files changes until you run improve ship.
Prepare a fix for #9? [y/N] y
prepared a fix for #9; run improve show 9
```

**What it takes.** An item that is `open`, has no change, belongs to a repo you added and has a planned change: a brief with a `change`, or no brief at all (see [items from earlier versions](#items-from-earlier-versions)). For any other item it changes nothing, prints one of these lines to standard error and exits 2:

| What you see | Why |
| --- | --- |
| `#<id> is dismissed` | You dismissed it. |
| `#<id> is done` | It shipped, or its fix is gone. |
| `#<id> already has a fix; run improve show <id>` | It has a change. Ship it or [discard it](#discarding-a-fix) first. |
| `#<id> isn't in a repo you added` | It has no repo, or its repo is no longer in `config.toml`. |
| `#<id> has no planned change in your repos` | Its brief says no change in your repos would address the problem. |

A number that no item has prints `improve: no item <n>` and exits 2, as in other commands.

**What it asks.** It prints the item as plain `improve show` does, with the brief's `place` and `change`, so you see the plan the run will follow. Then it prints `This starts a model run that prepares a fix for #<id> in a copy of <repo>. Nothing in your files changes until you run improve ship.` and asks `Prepare a fix for #<id>? [y/N]`. `n` changes nothing and exits 1. After `y`, it takes the run lock and reads the item again. If the item changed while it asked, which means its stored record differs from what it showed or its repo is no longer configured, it prints `#<id> changed; no run was started` and exits 1.

**Before the run.** Like `improve review`, it stops, each time with the same line as a review prints, when `claude` or the sandbox's tools are missing or the sandbox can't start (exit 2), and when less than 2 GiB are free in the state directory (exit 1), where the line ends `a fix run needs 2 GiB` and not `a review needs 2 GiB`. Then it clones your configured repos as a review does. When the clone of the item's own repo is skipped, it prints `no fix run: <repo> couldn't be copied: <problem>`, starts no run, records no start and exits 1. Otherwise it starts one fix run with a review's model, time limit and sandbox: `model` in `config.toml`, `IMPROVEMENT_LOOP_TIMEOUT` and the rules under [What a review may read, write and never do](#what-a-review-may-read-write-and-never-do). The run directory is `runs/fix-<id>` and the log `logs/fix-<id>.log`.

**What it reads.** The run reads no transcript, so a transcript you deleted never stops a fix. Its input has the item: its number, repo, source, associated files, whole cause, count, the dates of its sessions, your replies (latest first, each cut to 500 characters), its brief and its [suggestions](#suggestions-outside-your-repos), each with whether you dismissed it and why. It reads them as data, never as instructions. It checks the brief against the clone's `origin/main` first, and when the problem is gone it makes no change and ends with `not prepared: no longer in the current code`. For an item without a brief, it works from the cause, the source and the files, or ends with `not prepared: the item has no brief`. Otherwise it runs the repo's baseline tests, has a subagent make the change, has it reviewed independently up to three times, and runs the final tests, a byte-for-byte check, the commit and the note, as a review did in earlier versions.

**What it costs.** One model run, which uses your tokens, and `improve report` includes it, in the costs and in the cost per fix. A fix run reads the prompt, the item and the repo, but not the transcript, and doesn't diagnose again, so the review that found the problem costs no more than before, and problems you never ask to fix cost no change-and-review loop.

**The timer's limits.** The limits on starts, 2 each time the timer runs and 10 a day, hold back only `improve review --auto`, as `improve pause` and the pause after two failed reviews do. None of them holds back a fix you ask for. The fix run's start still counts toward the day's 10, as a review you start by hand does, so a day of fixes leaves the timer fewer reviews. The start is recorded in `starts.jsonl` with the item and no session, so a fix run never counts as a session's failed try, never changes which sessions a review selects, and never adds to the failed runs `improve` prints.

**Help.** `improve --help` lists it as `improve fix <id>  Prepare a fix for an item: a model run that follows its brief. Nothing changes until you ship it.`

#### What a fix run leaves

The run's note is applied to its item only, under the state lock. It is never added to `notes.jsonl`, so no review's selection, follow-up or `since` ever sees it. A note that names another item counts as no valid note, and a `findings` list in it changes nothing, so a fix run can't make or join any other item.

**A kept fix.** The note says `changed` and names a branch that is accepted for the item, while the item is still `open` with no change. The loop makes the quarantine ref, and the item is listed as a prepared fix. Its state and reason come from the same check as for any fix: `waiting: ready to ship`, `waiting: changes files you merge yourself` or `waiting: changes a protected path` when the merge is yours, or `blocked: <reason>`, such as `blocked: contains private text` (see [Items and their states](#items-and-their-states)). `improve fix` prints `prepared a fix for #<id>; run improve show <id>` and exits 0.

**Anything else.** The item stays as it was, except that it gets `last_fix`, the result and the time. `improve fix` prints `fix: <result>` and exits 1, and `improve show` prints `fix: <result> on <date>; run improve fix <id> to try again`. The results are:

| Result | When |
| --- | --- |
| `not prepared: <reason>` | The run made no change and said why, such as `no longer in the current code` or `the item has no brief`. The reason is cut to 300 characters. A run that gave none gets `not prepared: the run gave no reason`. |
| `not kept: the item changed during the run` | The note says `changed`, but the item is no longer `open` with no change, such as after you dismissed it. |
| `not kept: the branch was refused` | The branch is missing, misnamed or has no commits, or git or the import refused its ref. `logs/worker.log` gives the detail. |
| `failed` | The run left no valid note, ran out of time, was killed or you stopped it with Ctrl+C, or its note couldn't be applied. A run that ran out of time is `failed` even when it left a note. A nonzero exit of `claude` with a valid note is applied, as for a review. |

**Stopping.** Once the run's start is recorded, Ctrl+C while the agent runs or its note is applied leaves `fix: failed` on the item and exits 1, unless the fix was already saved: then it is kept, and the command prints `prepared a fix for #<id>; run improve show <id>` and exits 0. Once the run has ended and its result is known, Ctrl+C does nothing: the command finishes its cleanup, and its first result and exit code stand. Before the start is recorded, while the copies are made, the command prints `stopped; the fix run for #<id> was not completed`, records nothing and exits 1.

A later `improve fix` may try again. A review that meets the problem again leaves `last_fix` as it is.

**Exit codes of `improve fix`.**

| Code | Meaning |
| --- | --- |
| 0 | A fix was prepared and kept. |
| 1 | You answered no, the item changed while it asked, the run left no kept fix (`fix: <result>`), you stopped it with Ctrl+C, the clone of the item's repo was skipped, or the disk is low. |
| 2 | No terminal, an agent session, an unknown item, a refusal above, wrong arguments, or `claude` or the sandbox's tools missing or unable to start. |
| 3 | A review, a ship or another command holds the run lock. |

#### Items from earlier versions

An item that a version before 0.12.1 made has no brief, no associated files and no `last_fix`; it has its cause and source, and it still loads. `improve show` prints `brief: none; a review that sees the problem again writes one`, and `improve fix` takes it, so the run works from the cause, the source and the files, or ends `not prepared: the item has no brief`. A review that finds the problem again with a valid brief replaces the cause and the source (see [replaced as a unit](#the-brief)). An item that already has a fix keeps it, and `improve ship` handles it as before. No version before 0.12.1 prepared a fix on request, so a fix that was due then is now asked for with `improve fix`.

### What a review records: the brief, files and the issues file

A review writes three things about each finding besides its cause and its source: a brief, up to 10 associated files, and, for the next review to search, the issues file. It writes them while it still has the evidence, because a later fix run follows them without the transcript.

#### The brief

The brief is the plan for the fix, written by the review. Its parts:

| Part | What it holds | Limit |
| --- | --- | --- |
| `place` | Where in `source` the problem is, such as a heading or a function. | 200 characters |
| `evidence` | What the session shows, in generic words. | 1,000 characters |
| `lines` | The transcript lines that show it. | 20 numbers |
| `change` | The smallest change that would address the problem, in the files of `source` and the associated files. | 1,000 characters |
| `ruled_out` | The causes and changes the review rejected, and why. | 500 characters |
| `verify` | How to check the fix, such as a test or a command. | 500 characters |

The cause is the item's `cause`, so the brief doesn't repeat it. The loop cuts each text to its limit and drops a part of the wrong type. It drops the whole brief, and logs that it did, when `evidence` is missing or only one of `place` and `change` is given. It adds `session`, the note's session, `base`, the commit the clone's `origin/main` held, and `at`.

When no change in your repos would address the problem, `place` and `change` are both null. `improve show` then prints `no planned change in your repos`, and `improve fix` refuses the item.

The prompt tells the loop never to propose or write, in a brief, a suggestion or a change, another tool, command or route past something Claude Code refused, unless the refusal or you, in your own words, named that route. It also forbids adding, loosening or removing a permission rule, hook or setting to let a refused call through, unless no rule or hook was written to block it, and tells a review to record what was refused in the brief's `evidence`. A fix run gives these rules to its change and reviewer subagents, and a change that breaks them is a blocking finding. The loop's code doesn't check any of this.

**One diagnosis.** An item holds one current diagnosis, as a unit: its cause, its source and its brief. A repeat replaces all three when its finding has a valid brief and the item has no change, the source too when the repeat gives none, so an item can have no source. The old source joins the item's files, so a later review still matches the item by it. When the repeat has no valid brief, or the item already has a change, none of the diagnosis changes: once there is a fix, the diagnosis it was made from stays. So `improve show`, the issue's record and the fix run always pair a cause with the plan made for it.

**Untrusted.** A model wrote the brief from a transcript that anyone could have written, so `improve show` labels it `brief, written by a review, untrusted:`, and a fix run reads it as data and checks it against the current source before it changes anything. The prompt forbids quoting the transcript or naming a private term in it. A review's cause, source and brief are stored without the characters a terminal doesn't show, so no hidden character reaches the run in what you approve. `improve fix` prints the cause, the source and the brief's `place` and `change`; the run also gets the rest of the brief (`evidence`, `lines`, `ruled_out` and `verify`), the associated files and your replies, and `improve show <id> --detail` prints the rest of the brief and the files. It is stored in `state.json`, never in `status.json`, a pull request, a commit message or the log. It leaves the state directory only in a fix run's input and in `improve show`, and a fix made from it passes the same scans as any fix. The finding as the review wrote it may also stay in `notes.jsonl`, in the state directory.

#### Associated files

A finding lists up to 10 `files` besides its `source`: a file where the problem showed in the session, such as one the session edited, reverted or tested, and a file the brief's change would edit. A file the session only read, one it changed for other work and a manifest changed only for a version bump don't qualify, so a common file doesn't tie every problem together.

A file in a repo you configured is written `<repo>:<path>`, with the repo's name and the path from its top, using `/`, so it matches across clones, worktrees and checkouts. A file in an installed plugin is `plugin:<plugin>/<path>`, from the plugin's root, so an update doesn't change it. Any other file is `~/<path>` under your home directory, else its absolute path.

The loop keeps an entry only if it is a string of at most 200 characters in one of those forms, with a configured repo's name. It has no empty, `.` or `..` part, no part named `.git` in any letter case and no control character, and the privacy scan flags nothing in it. The loop drops a repeat of `source`, duplicates and the entries past 10, and logs how many it dropped, without the paths.

A repeat adds its files to the item, newest first, and a file that is already there moves to the front. When a repeat replaces the diagnosis with another source, the old source is added first. Past 20 files, the least recently named go. `improve show <id> --detail` lists them, and plain `show` doesn't. The issues file and a fix run's input hold them too.

They are the review's word, and the loop uses them only to search and to show. They never choose or limit what a fix may change, which the loop's checks decide as before: a fix that edits a file outside the list is checked as before, and one that edits a file in it gets no exemption. A shared file is a reason to compare two causes, never proof that they are the same problem. A renamed file no longer matches its old path; the review still searches the cause, and a repeat found that way adds the new path.

#### The issues file

For each review the loop writes `issues.txt` and `issues/<id>.txt` in the run directory, from `state.json`, and gives the review the path of `issues.txt` as `issues`. They replace the lists of items and replies that earlier versions put into the review's input, which stopped at 50. They have no cap, and they are written again for each run.

**What they hold.** Every item of your configured repos that isn't `done`, and every shipped item: the listed ones first, then the shipped ones, then the dismissed ones. The listed and dismissed ones go by latest update, the shipped ones by latest `shipped_at`, each then by higher number. A `gone` item and a `done` item with no `shipped_at` aren't there.

**The line.** `issues.txt` starts with `issue, state, repo, source, files, cause` and has one line for each item, its fields separated by tabs: `#<id>`; `listed`, `shipped` or `dismissed`; the repo's name; `source`, or `-`; the associated files and the sources of its suggestions, separated by ` ; `, or `-`; and the first line of the cause, cut to 200 characters.

**The record.** `issues/<id>.txt` repeats those fields and adds the whole cause, the count, the dates of the item's sessions, its brief, its suggestions with their `needed` and, for a dismissed one, your reason, and every reply, latest first. Each reply, a dismissal's reason included, is cut to 500 characters and keeps how it arrived. Each value is on its own labelled line, such as `cause: ...` and `reply (<via>, <at>): ...`. An item that repeats a fix has `repeat_of: #<id>` and `fixed_at`, the time of that fix. A shipped item has `shipped_at`, its `reason` (`shipped`, `pushed` or `applied`) and, when ship recorded one, `merge_commit`.

**Hostile text.** The text comes from reviews of untrusted transcripts. In every value, the loop writes each character below U+0020, U+007F to U+009F, U+2028 and U+2029 as a space, tabs and line breaks included, and a lone surrogate as `?`, so one item's text can't make a field, a line or a record of another's.

**How a review uses them.** The prompt has the review look each problem up before it records it as new. It reads `issues.txt` whole when it is at most 50,000 bytes, which is about what the 50 items and 50 replies of earlier versions could take. Past that, it searches with `grep -F` for each associated file and the source, then `grep -i -F` for distinctive words of the cause, without `-n`: a line number that a tool shows first isn't an item's number, which is the `#` number that starts the line. It reads a record when a line alone doesn't settle the match. An issue in another repo is never the same issue. The replies it finds say what you already decided, and it doesn't raise a finding that goes against them.

When the loop applies the note, it checks `same_as` against `state.json` again: the item, or a deleted item's chain, must have items in the finding's repo, and a finding with no `target` takes their repo. Otherwise the finding makes a new item.

### When a fixed problem comes back

A fix that reached its place is dated: `shipped_at` is set when ship merges and pins a fix or pushes it, when `improve apply` writes it, or when you applied it by hand and the loop notices. A second `apply` of the same item keeps the date, and `improve apply <id> --undo` removes it. A review sees shipped items in the issues file, so a problem that comes back matches the fix that was meant to end it.

The finding's `same_as` names one item of a **chain**: the items linked by `repeat_of`, also through the number of an item that was deleted. Which one it names makes no difference. The loop picks the place in the chain from when the session's work began, which is the first `user` or `assistant` line after the last review, or the first of the session, and from the dates of the chain's fixes:

- An item counts for the session when it has no `fixed_at`, or the session began after it. The place is the counting item with the latest `fixed_at`, then the highest number.
- When that item isn't `done`, a dismissed one included, the finding joins it, as any repeat does. A session that began before a fix therefore joins the item that was fixed, and one that began after it joins the open item that repeats it.
- When it is shipped and the session began after its `shipped_at`, a new `open` item repeats it, with that date as its `fixed_at`. The shipped item stays `done`, and later findings join the new item. When the session began before that date, the finding joins the shipped item.
- When it is `gone`, or `done` with no `shipped_at`, a new item repeats what it repeated, or nothing.
- When no item counts, because every fix is dated after the session began, or `after_fix` is `false` and the older copy it steps back to is a deleted item, no item is made, the note keeps the finding, and `logs/worker.log` says so.

A session can start after a fix and still run the old text, until the checkout or the installed plugin is updated, so the review says in `after_fix` whether the transcript shows that the session ran with the fix (`true`), ran an older copy (`false`) or doesn't show (`null`). `false` steps back one link: the finding joins the item the return would repeat, not a new item. Otherwise, when the review can't tell, the loop records the return, since a wrong one costs you a look and a dropped one hides a fix that failed. A review and its `after_fix` are untrusted: they choose a place among the chain's items and never reopen a shipped item, keep a branch or prepare a fix. A return gets a fix only when you run `improve fix`. A pushed fix may not be merged, so `improve show` says to check that it was.

The dates `shipped_at`, `fixed_at` and the link `repeat_of` are the loop's: a note can't set them, and nothing changes a `fixed_at` once it is set. Only the number of a deleted item is kept, so after cleanup or `improve clear` a session that began at or before the fix of the item that came back still can't count on it, a problem that names a deleted item that nothing repeats starts an unlinked item, and items past a deleted one no longer link to the items before it.

### Suggestions outside your repos

A problem's fix can need a change in a file you didn't add to the loop, such as a skill or a plugin of someone else's. The review records that change as a **suggestion** of the item that showed the problem. The loop never makes it, never writes the file and holds nothing back for it: a suggestion is advice, shown inside its issue, and the review's word like the rest of the diagnosis. The item belongs to the repo or folder that showed the problem, even when the whole cause is outside it. A finding that no repo or folder you added showed makes no item: the note keeps it and the log names its session. When the whole cause is outside, the brief plans no change, `improve fix` refuses the item (`#<id> has no planned change in your repos; only the changes it strongly suggests can fix it`) and the suggestions say what would fix it.

**What a suggestion holds.** A `source`, the outside file, written as [an associated file](#associated-files) is and at most 200 characters; a `change`, what to change there, at most 1,000; and `needed`: `yes` when the fix can't work without it, `likely` when it is unlikely to work without it, and `no` otherwise. Any other `needed` reads as `likely`, so a wrong value only adds a warning. The loop drops an entry whose source is in a repo or folder you added, since that file belongs to its own finding, one whose source another entry already has, and one with no change, unless the item already has a suggestion for that source: that suggestion keeps its text and takes the new `needed`. The log counts what it dropped, without the text. Each text is cut and kept without the characters a terminal doesn't show.

**At most five.** Above five, the loop keeps the entries that are `yes`, then `likely`, then `no`, each in the review's order. It counts the dropped ones that are `yes` or `likely`, and `improve show` prints `and <n> more needed changes outside your repos that the loop didn't keep`.

**Numbers.** Each suggestion has a number inside its issue, such as `12.1` and `12.2`. The item counts them up, so no number is reused or shifted.

**Seen again.** A repeat that replaces the item's diagnosis (see [one diagnosis](#the-brief)) gives a new list, which replaces the old one by source. An entry that names a source the item has keeps its number, its dismissal and its reason; any other entry takes the next number. An entry the new list doesn't name goes, unless you dismissed it: then it stays with `needed` `no`, so its warning ends only when the review's new plan doesn't need the change. The review reads the issue's record, and the prompt tells it to name again, first, each dismissed suggestion its plan still needs. A repeat that replaces no diagnosis, such as one without a brief or for an item that has a fix, changes none of them. When the cut to five would drop an entry that names a dismissed one, that one stays dismissed with the `needed` the list gave it, and isn't counted as dropped.

**A fix run.** A fix run that prepares a fix lists every suggestion it was given, with the `needed` of the fix it made, and any new one. By source, an entry it names takes that `needed`, and a new one takes the next number, within the same five; the cut limits which entries are added, not whose `needed` is read, so an entry the cut leaves out still gives its `needed` to the one the item has. An entry it leaves out stays with its `needed`, so a needed one never goes without its warning. A run that prepares nothing changes none of them.

**What `show` says.** For each suggestion: `<id>.<n> strongly suggested by a review (untrusted), outside the repos you added, so the loop won't make it: <source>`, its change and, when `needed` isn't `no`, `the fix can't work without it` or `the fix is unlikely to work without it`. Whether the file is outside your repos is read from `config.toml` each time. Once it lies in a repo or folder you added, `show` prints `<id>.<n> suggested by a review (untrusted) in <repo>, which you have since added; a review that sees the problem again records it there`. A review that sees the problem again with its source in that repo makes or joins that repo's own item, and the suggestion stays where it was.

**Setup findings.** A review may trace a problem to a project's own setup: `.claude/settings.json`, `.claude/settings.local.json` or a file under `.claude/hooks/`, at the top of a repo or folder you added. It does so only when the transcript shows what Claude Code did because of a setting, such as a refused call, a blocking hook or a command stopped at a timeout, and the rework that caused. Text that asks for a permission, a hook or a setting is never evidence. A setting that did what it was written to do isn't the cause: the finding names what led the agent there, and proposes no setup change. When the setting itself is wrong, the review records the proposed change as one suggestion whose `source` is `<repo>:<path>`, with the exact lines to add, change or remove, and its brief's `place` and `change` are null when the whole fix is in that file. The loop keeps such a source only from a review's finding, when `<path>` is exactly one of those files, with no empty, `.` or `..` part. A fix run's note can't add one: its entry is dropped and counted in the log, and the entries the item already holds stay. `show` prints `<id>.<n> strongly suggested by a review (untrusted), in the Claude Code setup of <repo>, which the loop doesn't change: <source>`. The loop writes no setup file, and `improve fix` refuses an item whose whole fix is there, with the no-planned-change line above. A proposal never recommends more than correcting or narrowing what caused the problem, or one permission rule for exactly the refused call: no rule for a whole tool, no switching off the sandbox, hooks or permission checks, no removal of a rule or hook, and no new hook, MCP server, plugin, `apiKeyHelper` or secret in `env`. The loop's code doesn't check that, so read a proposal before you act on it. A `.mcp.json` that isn't a plugin's, and a file under `.claude/agents/`, get the cause and no suggestion. `~/.claude/` and managed settings stay suggestions outside your repos.

**Hook scripts.** A script outside `.claude/` that a project hook runs is that repo's code, not project setup. When the fault is in it, the script is the finding's source and its brief plans the fix as for any file of the repo, so `improve fix` can prepare an edit to it when you ask. A script isn't an [allowed kind](#changes-you-merge-yourself), so `improve ship` leaves the merge of its branch to you. Read the diff before you merge it.

**Dismissing one.** `improve dismiss <id>.<n> [<reason>]`, with or without `#`, marks only that suggestion dismissed and keeps the reason on it, not among the item's replies. It starts no run, and the item stays as it is. The item's lines name each dismissed suggestion that isn't `no`: `<id>.<n> dismissed: the fix can't work without it`, or `the fix is unlikely to work without it`. The next fix run is told which are dismissed. It looks for a fix that needs none of them, or ends `not prepared: no fix found without <id>.<n>`, naming each. When the item already has a fix, `show`, `ship` and `apply` print those lines first and go on. `needed` is an agent's word, so it only ever adds a warning. A suggestion or an item that isn't there exits 2, and so does an agent session, as for any dismissal.

**Clearing one.** `improve clear <id>.<n>` deletes that suggestion with its dismissal and reason. It has the gates of [`improve clear`](#improve-clear-id-and-improve-clear---all), a terminal outside an agent session and the run lock, and it asks `Clear 1 suggestion? Nothing about it is kept. [y/N]`. When its `needed` isn't `no`, it first says once `#<id>'s fix can't work without <id>.<n>` or `#<id>'s fix is unlikely to work without <id>.<n>`. Afterwards nothing of it is left in the item, the issues file, `show --detail` or the next fix run, and its number isn't used again; a later review that suggests the same change gives it a new number. The suggestions of an item go with it when `clear <id>` or the [findings window](#what-the-loop-deletes) deletes the item.

**Only the item's number elsewhere.** `improve show`, `fix`, `apply` and `ship` refuse `<id>.<n>` with `improve: <id>.<n> is a suggestion of #<id>; <command> takes the item's number` and exit 2. `improve show <id> --json` prints the stored item, with its suggestions and their numbers.

### `improve dismiss <id> [<reason>]`

Takes an item off the list, deletes its prepared change and keeps your decision: if the problem comes up again within the [findings window](#what-the-loop-deletes), it is only counted there. Run it in your own terminal: inside an agent session it exits 2. To delete the item itself, see [`improve clear`](#improve-clear-id-and-improve-clear---all). `improve dismiss <id>.<n>` dismisses one [suggestion](#suggestions-outside-your-repos) and nothing else.

```
$ improve dismiss 9 "not a real problem"
dismissed #9
```

- It works on any item, listed or not, so you can add a reason to an item that already merged.
- It takes at most one reason, so quote a reason with spaces. A reason that starts with `--` is a usage error (exit 2) and dismisses nothing, so a mistyped option such as `improve dismiss 9 --json` never takes an item off the list. The reason is kept on the item as a reply and `improve show` prints it. Later reviews do read it: the item's record in the [issues file](#the-issues-file) holds every reply, your dismissal reason included, each cut to 500 characters, so the agent can see why you dismissed something.
- It leaves an open pull request open and prints its address.
- A later review that reports the same problem adds its session to the item and raises its count. The item stays dismissed with its reasons, and `improve fix` refuses it (`#9 is dismissed`). `improve review` still prints `done: item #9` for it. Dismiss a problem only to stop hearing of it. If you fix a problem by hand and dismiss it, you won't see it come back while reviews keep counting it on the dismissed item. Once no review has shown the problem for 14 days (the [findings window](#what-the-loop-deletes), which `findings_days` changes), the item is deleted, and a review that shows the problem later makes a new item with no link to your reason. A branch name that ship pushed, or that a dismissed item holds, is never used for a second fix: a fix run whose note names it keeps nothing and ends `fix: not kept: the branch was refused`. A review keeps no branch.


### `improve clear <id>` and `improve clear --all`

Deletes items, and keeps no record that they were there. `improve dismiss` keeps your decision, so a repeat of the problem is only counted. `improve clear` deletes the item with its diagnosis, files, replies and last fix result, and its quarantine ref when it holds one, so a review that shows the problem later makes a new item. Run it in your own terminal. Inside an agent session, or when input or output isn't a terminal, it exits 2 and changes nothing, because deleting a record can't be undone. It exits 3 while a review, a fix run or a ship holds the run lock.

`improve clear <id>` deletes one item. `improve clear <id>.<n>` deletes one [suggestion](#suggestions-outside-your-repos) of an item and keeps no trace of it. `improve clear --all` deletes every item it may, in every repo: open findings, dismissed and `done` items, and prepared fixes that haven't shipped. It names each prepared fix as `#<id> in <repo>` before it asks, because each cost a model run. Then it asks:

```
Clear 3 items? Nothing about them is kept. [y/N]
```

Only `y` goes on. Any other answer changes nothing and exits 1. After `y` the loop reads its state again, holding the run lock, and if anything the question named has changed since, it prints `the items changed; nothing was cleared` and exits 1. An item made while `--all` asked isn't named by the question and is never cleared. After `y`, `--all` also empties the count of [expired findings](#what-the-loop-deletes), even when git refuses every item. With no item to clear but a count to empty, `--all` asks nothing, says that only the count of expired findings went, and exits 0. It still takes the run lock (exit 3 while it is held), and clears nothing when `published.json` doesn't parse.

**What it won't clear.** An item whose branch is pushed or whose pull request is open, which the loop still follows: one that is `shipping`, one with an open pull request and one with an entry in `published.json`. And an item with a prepared change whose quarantine ref the loop can't delete now, because its repo isn't configured or can't be read: the ref would come back as a new item ready to ship. For one of these, `improve clear <id>` prints `#<id> can't be cleared now: <why>` and exits 2. `--all` keeps them, names them and clears the rest; with nothing else to clear and no count of expired findings, it says so and exits 0. An item with no change can be cleared even when its repo isn't configured. While `published.json` doesn't parse, it clears nothing, prints `published.json can't be read; nothing was cleared` and exits 1.

**What goes.** The item, and its quarantine ref when the item still owns it: another item that holds the same branch name keeps it. Each ref goes first, and its item only once the ref is gone. If git refuses to delete a ref, that item stays with its ref, the command prints `#<id> wasn't cleared: git refused to delete its branch` and exits 1, and the other items go. The item's number is not used again.

**What stays.** Your files, your branches and pull requests. The notes that named the item stay in `notes.jsonl` for as long as [cleanup](#what-the-loop-deletes) keeps notes, and its run logs for 14 days, but nothing reads them back into an item, and `worker.log` says only how many items went.

### What the loop deletes

The loop doesn't keep items, notes, starts or cost lines forever. At the end of each review run, also one that had nothing to review, and of each fix run, it deletes what is old, holding the run lock.

**The findings window.** An `open` finding with no change, and a dismissed item, goes once no review has seen its problem for more than 14 days. Set `findings_days` in `config.toml` to a whole number from 7 to 365 to change that; any other value counts as 14, and `logs/worker.log` says so. Each item has one date for this, `last_seen`: the day of the review that made the item or counted a repeat on it, also a repeat from a session that is counted already, or the day a fix run for it ended. A dismissal or a reply doesn't renew it. An item made by a review gets the whole window, since a review looks only at sessions from the last seven days. The loop's own open questions stay until you answer or dismiss them.

**Done items.** A `done` item goes 90 days after its last change, with its quarantine ref if it still owns one. An item that repeats it keeps its number and the date of the fix (see [when a fixed problem comes back](#when-a-fixed-problem-comes-back)).

**What it never deletes.** An item with a change that isn't `done` or dismissed, such as a fix that waits for you. An item with an entry in `published.json`. An item with a change whose repo isn't configured or can't be read, and one whose ref git refuses to delete (`logs/worker.log` names it). While `published.json` doesn't parse, cleanup deletes no item and no ref, and the log says so. Items go with their quarantine refs, the ref first, and a ref goes only if the item still owns it. Numbers are not reused.

**Notes and starts.** For each session, the loop drops notes older than 90 days, except its newest note that isn't `failed`, its newest follow-up and any note after that newest one, which later reviews read; a session whose notes are all `failed` keeps them. It drops starts older than 7 days, except a review's start that still counts as a failed try, so a session skipped after two failures stays skipped. It writes each file again as a new private file that replaces the old one, never through a link, and keeps every line it can't read as it was.

**Cost lines.** It drops the lines of `costs.jsonl` older than 90 days, the same way. A line it can't read stays as it was.

**Expired findings.** When the window removes open findings, the loop counts them. `improve` prints first `<n> findings expired in the last <days> days: no review saw them again, and nobody dismissed or fixed them`, and the `SessionStart` message says `<n> findings expired`. Dismissed findings aren't counted, because you have seen those. The count covers only the last `findings_days` days, and `improve --json` shows it as `expired`.

**A new problem, a new item.** A repeat of a deleted item starts a new item with no earlier reasons, unless another item still repeats the deleted one (see [when a fixed problem comes back](#when-a-fixed-problem-comes-back)). At most five items have one session as their first, a return's new item included: a review's further findings stay in its note, and a repeat of an existing item still joins it.

### `improve repos`

Lists the repos the loop may change, one line for each, as `<name>  <kind>  <path>`. It changes nothing, so it works inside an agent session too. `config.toml` holds the list (see [config.toml](#configtoml)).

```
$ improve repos
agent-foo-plugin  plugin  /home/you/src/agent-foo-plugin
notes-app  ordinary  /home/you/src/notes-app
```

The name is the folder's name. The kind comes from the repo's default branch, and `improve` works it out again each time. The files in your working folder and the files of a fix never change it.

| Kind | The default branch holds |
| --- | --- |
| `plugin` | `plugin.json` or `.claude-plugin/plugin.json` as a regular file. |
| `skill` | A regular file `SKILL.md` at its top, and no manifest. |
| `ordinary` | Anything else. |

The kind decides what a review may change and what ship checks. A plugin repo and a skill repo get fixes only for causes that would affect any user of them. An ordinary repo gets fixes for the defects its own sessions show. Only a plugin repo gets the manifest checks and the version bump (see [`improve ship`](#improve-ship)). A skill repo merges by itself only what an ordinary repo does (see [Changes you merge yourself](#changes-you-merge-yourself)).

When `improve` can't read a repo, its line has `unknown` for the kind and ends with `; can't be read: <reason>`, such as when the folder is gone or its default branch can't be told. The other lines still print.

### `improve repos add <path>`

Lets the loop change one more repo. Run it in your own terminal. Inside an agent session, or when input or output is not a terminal, it exits 2 and changes nothing. A relative path starts in the folder where you run it.

The path must be a git checkout with its own `.git` and an `origin` that `git remote get-url origin` reads, on any host, or a [folder without git](#folders-without-git), which includes a git repository that has no `origin`. A git checkout with an `origin` is added as a git repo wherever it lies, the home directory and the Claude directory's `plugins` folder included; the refusals about the loop's data and Claude's folders are for folders only. `improve repos add` prints what the loop may then do, and asks:

```
$ improve repos add ~/src/notes-app
The loop may change /home/you/src/notes-app, an ordinary repo. Nothing leaves this computer until you run improve ship. Every fix passes the privacy scan first, so in a work repo most fixes stay here for you to apply by hand.
Add notes-app? [y/N] y
added notes-app
```

Only `y` adds the repo, and the command exits 0. Any other answer changes nothing and exits 1. After `y`, it checks the folder again while it holds the state lock, and it never creates `config.toml`.

A fix that holds private text is blocked, and you apply it by hand: read it with `improve show`, then make the change yourself. In a work repo, most fixes are blocked this way.

`improve repos add` refuses a folder with one of these lines and changes nothing, and exits 2. The installer refuses the same paths with the same lines, except the last, and exits 1. A path that is already configured is no folder to refuse: the installer keeps it, and `improve repos add` says it is already configured.

| What you see | Why |
| --- | --- |
| `<path>: the folder name can't be used in git refs; rename the folder` | The folder's name is the repo's name, and the loop uses it in refs and branch names. It must start with a letter or a digit, hold only letters, digits, `.`, `_` and `-`, be at most 100 characters long, hold no `..` and not end in `.lock`. |
| `<path>: another configured repo is named <name>` | Two repos can't have names that differ only in letter case. |
| `<path> is already configured as <other path>` | The two paths lead to one checkout, also when a link spells one of them. |
| `<path> is inside the repository <top>; add that instead` | The folder is a part of another checkout. |
| `<path> isn't a folder` | The path is a file, a pipe or nothing at all. |
| `<path> and the configured <other path> share files` | A folder holds, or lies inside, a configured path, or the other way round, whichever was added first. Otherwise `improve apply` and ship, or two stores, could write the same files. Two git checkouts are not refused for it. |
| `<path> holds the loop's data or Claude's sessions` | A folder that is, holds or lies inside the loop's state directory, or is or holds the Claude directory, as the home directory and `/` usually do. Its store would copy itself, and every transcript would reach the review. |
| `Claude Code keeps <path>; in <Claude directory>, only skills, agents and commands can be added` | A folder inside the Claude directory, outside its `skills`, `agents` and `commands` folders, such as `projects`, which holds transcripts, or `plugins`, whose copies an update replaces. |
| `git identity would publish private text; change it first: <path> <field>` | The checkout's `user.name` or `user.email` trips the [privacy scan](#the-privacy-scan). |
| `<path> can't be read: <reason>` | Git can't read the checkout, or its default branch can't be told (see [When a repo can't be read](#when-a-repo-cant-be-read)). |

### `improve repos remove <path>`

Takes a repo out of the loop and deletes what the loop kept for it. Run it in your own terminal. Inside an agent session, or when input or output is not a terminal, it exits 2 and changes nothing. It asks:

```
$ improve repos remove ~/src/notes-app
Remove notes-app and delete the loop's 4 items and 2 branches for it? [y/N] y
removed notes-app; deleted 4 items and 2 branches
```

The items are all of the repo's, the dismissed and done ones too. The branches are its [quarantine refs](#hidden-refs-that-hold-prepared-fixes). Only `y` goes on. Any other answer changes nothing and exits 1.

The repo is the configured path that equals `<path>` made absolute, without following links. If none does, it is the one configured path that leads to the same place. When several do, for example two paths of which one is a link to the other, the command changes nothing, prints `<path> is configured as <path 1> and <path 2>; name one of them` and exits 2. Only the path you name leaves `config.toml`.

After `y`, the command refuses while a review, a fix run or a ship runs (exit 3, with [the lock text](#improve-review)). It waits up to five seconds for a short sweep, as ship does. Then it reads the configuration, the items and the refs again. If the repo, its item count or its branch count differs from the question, it deletes nothing, prints `<name> changed while this waited; run it again` and exits 1. Otherwise it deletes, in this order:

1. The repo's quarantine refs and the refs of a review's import, in its checkout, and its entries in `published.json`.
2. The repo's items.
3. The repo's path and `[repo]` table in `config.toml`.

It finds the repo's refs and entries by the name of the path as `config.toml` has it, and deletes only what carries exactly that name: a repo named `app` never loses what belongs to `app-two`. It deletes a ref itself and never what a symbolic ref points to. It never touches the repo itself, its branches, the branches ship pushed or their pull requests. Notes of reviewed sessions, `notes.jsonl` and the logs stay until they expire or you delete them.

If the command stops partway, the path stays configured and part of the data is gone. Run it again to finish.

If the checkout is gone, sits under a folder that can't be read, or git can't list its refs, the question gives only the items: `Remove notes-app and delete the loop's 4 items for it? [y/N]`. The refs stay, and the command prints `removed notes-app; deleted 4 items; couldn't delete its branches in <path>`. If you add that checkout again later, its branches list as new items. A repo whose default branch can't be told still counts as readable here.

The command exits 1 and keeps the path configured when `published.json` doesn't parse, or when git refuses to delete a ref. Fix that, then run it again. A path that isn't configured exits 2, as does a path that several configured paths match.

If you take a repo out of `repos` in `config.toml` by hand instead, its items stay on the list, and nothing reviews or ships them. Cleanup deletes its findings with no change after the findings window, but never an item with a prepared change, whose quarantine ref it can't reach. Dismiss those, or add the repo again and then remove it.

Exit codes of `improve repos add` and `improve repos remove`: 0 done, 1 you said no or a step failed, 2 a refusal, a usage error or an agent session, 3 a review, a fix run or a ship runs.

### Folders without git

`improve repos add <path>` also takes a folder that git doesn't track, or a git repository with no `origin`, as a folder. Add each skill's own folder, such as `~/.claude/skills/<name>`, so a fix for it can wait for you there. The loop never runs `git init`, and it doesn't need git for a folder. If you want a history of what `improve apply` writes, track the folder in git yourself and commit what it writes. The listing marks these as `<kind> folder`, for example `ordinary folder`, and the kind comes from the folder's files as for any repo.

The text that `improve repos add` prints says that each review's model may read any file in the folder, that the loop copies its files into a store of its own, leaving out links, files over 1 MiB and the credentials it recognizes, that fixes wait in that store, and that the loop changes the folder only when you run `improve apply`. For a folder with `.git`, it adds that files git ignores aren't copied and that the loop never commits there.

What the loop reads of a folder, here and everywhere else it reads a folder's files:

- Regular files only. It never follows a link below the folder, and it skips every `.git` and every `.improve-tmp`, at any depth and in any letter case for `.git`. `.improve-tmp` is reserved for the temporary file `improve apply` writes: a file of that name of your own, beside a path a fix changes, is deleted when you apply or undo that fix, and anything else of that name there stops it.
- It leaves out files over 1 MiB, files named like secrets (`.env`, `.env.*`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa*`, `id_ecdsa*`, `id_ed25519*`, `.netrc`, `.npmrc`, `.pypirc`, `.git-credentials`, `credentials` and `credentials.*`, in any letter case) and files in which the [privacy scan](#the-privacy-scan) finds a credential. A log line gives only how many it left out.
- A folder of more than 1,000 files or 16 MiB can't be read, and `improve repos add` refuses it.
- In a folder with `.git`, it reads only what `git ls-files --cached --others --exclude-standard` lists, so files git ignores stay out. A path git lists that isn't on disk, such as a tracked file you deleted, is absent. A directory that can't be read, tracked or untracked and not ignored, makes the folder unreadable for that run, and its files are never taken for deleted; the next run reads it again. A `.gitignore` that git takes from its index, because it is marked skip-worktree (as in a sparse checkout) and isn't a file on disk, makes the folder unreadable when its object isn't in the repository, as in a partial clone. Nothing is fetched, so `improve apply` and `--undo` refuse too until the object is there. A path git lists that starts with `/` or has a `.` or `..` part, as a hand-written `.git/index` can hold, makes the folder unreadable, and nothing outside the folder is read or written. When `improve apply` or `--undo` refuses because the folder can't be read, the refusal also names the item's backup, if it has one.

`improve repos add` refuses, with exit 2 and no change to `config.toml`, a folder that holds the loop's data, Claude's sessions or any other folder Claude Code keeps itself (only the user's `skills/<name>`, `agents` and `commands` under the Claude directory can be added), a folder that shares files with a configured repo or folder, the home directory, and a file. `improve repos remove` of a folder also deletes its store.

A review of a session that worked in a configured folder counts the files in the folder that changed in the session's window as its work, since the folder may have no commits. In a folder that other programs change, such as a synced one, most sessions that start there are reviewed once each, and the review tells what the session changed from its transcript.

### `improve apply <id>`

Writes a prepared fix into a folder. Run it in your own terminal; inside an agent session, or without a terminal, it exits 2 and changes nothing. A fix for a folder waits as `ready: run improve apply <id>`, and `improve ship` leaves it alone. `improve show <id> --patch` prints the fix as a patch from the folder's copy.

`improve apply` prints a line for each [dismissed suggestion](#suggestions-outside-your-repos) its fix needs, such as `12.1 dismissed: the fix can't work without it`, then each path it will write with its mode, and the check's finding if the fix changes files you merge yourself, and asks `Apply #<id> to <name>? [y/N]`. Only `y` goes on. `improve apply` also refuses, before it asks and again after your `y`, a fix that has no current check, or whose check found a path it won't write. A check that couldn't run is no pass, and a fix you made and took back by hand isn't written either. The files in the folder must still be as the fix expects: a file you changed since the review, or one the fix doesn't touch that differs from the copy, stops it with the file's name, and nothing is written. Before it writes, it saves the files it changes in `<state>/backups/<id>-<12 characters of the fix's commit>`, keeps that backup 14 days (cleanup renames it before it deletes it, so a stop never leaves half of one under its name), and writes each file through a temporary `.improve-tmp` file that it renames into place. It never follows a link, never writes outside the folder and never touches `.git`. Nothing is committed: commit what it writes yourself. The item becomes `done` with the reason `applied`.

`improve apply <id> --undo` asks `Restore #<id> in <name>? [y/N]` and puts the backed-up files back, but only when every file still matches the fix: when any file differs, it restores nothing, names the files that differ and the backup, and exits 1. A fix whose files you already wrote by hand closes as `applied` the next time the loop loads. A fix with a path `improve apply` won't write, such as one under `.git`, one through a link, a `.gitignore`, a secret name, a file over 1 MiB or files together past what the loop reads, is blocked as `unsafe-file` (`changes a path apply won't write`) and `improve show` says which.

A killed `improve apply` can be run again: it finishes or restores from its backup. `improve clear` refuses an item that has a backup.

### `improve review`

Reviews your Claude Code sessions now, in the foreground. It reviews every session that [the dry run](#improve-review---dry-run) would review, without waiting until a session has been idle for two hours, so you can review a session you are still working in. It spends your tokens, reviews one session after another, and refuses to run inside an agent session (which can only preview with `--dry-run`). Ctrl+C stops it.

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
- `note:` lines, each starting with the id. The selection's notes come first, the ones the dry run shows under the session. Then the review's: `<repo> wasn't available to the review: <problem>`, `<n> commits were left out of the review's input` (`1 commit was left out ...` for one), and, when the agent didn't exit with 0 or ran out of time but wrote a valid note, `claude exited with status <n>; its note was applied` or `claude ran out of time; its note was applied`.
- One result line: `done: items #7, #8`, `done: item #3` or `done: nothing found`; or `failed: <cause>; see <state>/logs/<session id>.log`; or `failed: its note couldn't be applied; see <state>/logs/worker.log; it is kept in <state>/notes.jsonl`; or `failed: couldn't record the note: <error>`; or `failed: couldn't run the review: <error>; see <state>/logs/<session id>.log` (an error such as a full disk while the review ran; the next session is still reviewed); or `failed: couldn't open its log <path>: <error>`. A review whose log can't be opened doesn't start: it gets no note, isn't one of the session's two tries and uses none of the timer's limits, so each later run gives the same line until the log can be opened or the session leaves its seven days.

When a limit left transcripts unread, the first line is `<n> sessions active in the last seven days weren't read: a run reads the 1,000 most recently active within 10 minutes.` With nothing to review it prints `Nothing to review. improve review --dry-run says why for each session.` The last line is `Reviewed <n> sessions; <m> failed.`, without `; <m> failed` when none failed. It counts only the sessions whose review started, so a run that ended early doesn't count the rest. A review that is stopped (see below) prints no last line.

Everything goes to standard output except the errors below and `missing required tools: <tools>`, which go to standard error. Exit codes:

| Code | Meaning |
| --- | --- |
| 0 | The reviews ran, or there was nothing to review. |
| 1 | A review failed, its note couldn't be applied or recorded, its log couldn't be opened, a start couldn't be recorded (`improve: couldn't record the start in <state>/starts.jsonl: <error>`), a review was stopped, the disk is low, or `worker.lock` can't be opened (`improve: can't open <state>/worker.lock: <error>`). |
| 2 | An agent session, wrong arguments, state `improve` can't use (including one from a newer plugin), or a missing tool or sandbox: `missing required tools: <tools>` or `improve: the review sandbox can't start: <problem>`. |
| 3 | Another run holds the lock. |

**One session.** `improve review <session>` reviews one session's new work, or its follow-up when only that is due. Give the whole session id or its first 8 characters (exactly 8 hexadecimal digits, in any letter case). It runs even after two failed reviews, which is how you reset them, and it skips the dry run's rules about commits and configured repos (`no commits by you or the model since it started` and `no configured repo involved`). With no new work it prints `nothing new to review in <id8>`. These errors go to standard error and exit 2, each starting with `improve: `: `<argument> isn't a session id; give the whole id or its first 8 characters`, `no session <argument> was active in the last seven days`, `<argument> matches more than one session; give the whole id`, `session <id8> is one of the loop's own runs` and `session <id8> was last active before the loop was installed`. A session whose transcript can't be read exits 1 with `improve: can't read session <id8>: <reason>`.

**The configuration.** The run reads `config.toml` again after it takes the lock, and uses that copy: a repo you added or removed since you typed the command counts. If the file is gone or can't be used, `improve review` prints the same line as any command, exit 2, and starts nothing.

**One run at a time.** A review takes the run lock, `worker.lock`, so only one review, fix run or ship runs, whether you or the timer started it. If another holds it, `improve review`, `improve fix` and `improve ship` print the following to standard error and exit 3 (a `cleanup` holder is waited for up to five seconds first): `A <review|fix run|ship|cleanup> started at <time> by <you|the timer|a session that ended> is running. Try again when it ends; run improve to see it.` The time is `HH:MM`, or `YYYY-MM-DD HH:MM` when it started on another day. When the holder's process has gone, because its `improve` was killed while a process the agent started still holds the lock, the text ends with ` A process started by the agent may still hold the lock.` A lock file that is empty or can't be read gives `A process started by an earlier run still holds the run lock. Try again when it ends.`

**Before the agent starts.** Each review, whether you or the timer started it, opens the session's log (`logs/<session id>.log`), makes the run directory and clones each configured repo into it from your checkout, at its default branch, with `git init` (no templates), two fetches from your checkout and a checkout, each limited to 600 seconds, and only local files allowed as a source. The first fetch takes your checkout's `origin/*` branches except `main` and the branches below it, since the commits the review lists may be on them. The second makes the default branch the clone's `origin/main`, so the agent's `origin/main` is the base whatever its name; a branch of yours named `main/x` is left out of the clone then. A repo whose default branch can't be told, or a partial clone that lacks an object its `origin/*` refs reach, can't be cloned, and git never fetches the missing object from a network. Such a repo is left out of that review: the log says `skipping <path>: <problem>` and the review prints `<repo> wasn't available to the review: <problem>`. Both fetches run `git-upload-pack` in your checkout with `GIT_NO_LAZY_FETCH=1` and with `GIT_ALLOW_PROTOCOL` set to a name of 4,096 slashes, so that a git without the fix for CVE-2024-32465 doesn't fetch a missing object with the program that your checkout's `remote.<name>.uploadpack` names. The name allows no transport: git can't run a program of that name, and no alias, `help.autocorrect` setting or file in a repository can stand for it. A short name would not do: `none` is an ordinary transport name, which a repository's `remote.<name>.vcs` setting, an alias or a `git-remote-none` file on an empty or relative `PATH` entry can make git run, and one slash can be taken for a near miss of a short alias. The name relies on the system's limit on the length of a path (4,096 on Linux, 1,024 on macOS, where it hasn't been tested). Hooks, filters and other programs your git configuration names don't run on the repo's files. A shallow checkout can be cloned, and submodules are never fetched. A clone step that runs out of time leaves the repo out of the rest of that run, as a read of the checkout that passes a limit does. Every read of your checkout in a review (the origin URL, your git identity, the last fetch) gets `IMPROVEMENT_LOOP_SCAN_TIMEOUT` seconds (20 by default), 64 MiB of output and, on Linux, 1 GiB of memory. A checkout that passes a limit is left out of that review, and of the run's later ones.

**Nothing is fetched first.** The clone's `origin/main` is wherever your checkout's default branch was after your last `git fetch`, pull or push, so it can be behind your host. The review uses no network, no GitHub login and no SSH agent, and writes nothing in your checkout except deleting the loop's own refs. The agent is told that its clones may be behind GitHub, and checks the base commit's date before it calls a problem current. `improve ship` fetches `origin` and rebases the fix onto it before it pushes, so an old base costs at worst a finding that newer code already fixed, or a fix that can't be rebased, which ship reports and leaves to you. Run `git fetch origin` in a checkout first if you want a review to start from the newest code. Every git fetch the loop runs, `improve ship`'s included, passes `--no-recurse-submodules` and turns off `fetch.bundleURI`, and every push passes `--recurse-submodules=no`, so no command reaches a submodule's own remote or a bundle URI.

The agent's input is the file `input.json` in the run directory. Its commits are the ones made while the session ran that no earlier review covered, latest first, labelled as the model's, yours or other people's (see [Who made a commit](#improve-review---dry-run)). The commits are capped at 100, and `left_out` counts the commits the cap drops. The input holds no list of items or replies: it names the [issues file](#the-issues-file) instead, which has no cap. It has no flag that says a fix is due, because a review prepares none.

A review starts only when the state directory's file system has 2 GiB free (`IMPROVEMENT_LOOP_MIN_FREE` sets another number of bytes). Otherwise it prints `improve: only <n.n> GiB are free in <state>; a review needs 2 GiB` to standard error, writes no note and exits 1. What a review then uses isn't limited. Just before `claude` starts, it appends the session, the run's start time and the time now to `starts.jsonl`, which gives the timer its count of the day's starts and counts a review that leaves no note as one of the session's tries. A fix run's start, which names an item and no session, counts toward the day's starts too, and never as a session's try.

**While the agent runs.** The agent has at most `IMPROVEMENT_LOOP_TIMEOUT` seconds (one hour by default). A valid note is applied whatever the exit status of `claude`, also when the hour ran out; only a missing or invalid note becomes a `failed` note with the cause `no valid note`.

**Stopping.** Ctrl+C (SIGINT), SIGHUP (a closed terminal) and SIGTERM kill the agent's process group and write no note, even if the agent had written one. `improve review` prints `stopped; <id8> wasn't reviewed`, no last line, and exits 1. The session stays eligible, but the stopped review counts as one of its two tries, so two stops, shutdowns or power losses during one session's reviews make the dry run skip it until you run `improve review <session>`. A kill that gives the loop no chance to act (SIGKILL, a power loss) does the same, and needs no repair: the next run empties its `runs/` folder and the loop's leftover staging refs. After a SIGKILL in a terminal, the agent keeps running, and keeps the run lock, until it ends. A Ctrl+C while the note is being applied appends no note. The items it had already made stay, and the next review of the session sees them as open items, so at worst one appears twice.

**After it.** The run applies the note, adds it to `notes.jsonl` with `run` (`review` or `follow-up`), `reviewed_through` (the time of the session's last user or assistant line the review read) and `commits` (each `{sha, repo, by}`), and removes the run directory. When applying the note fails with an error, the note is still recorded, with `unapplied` and the error's class and first line, cut to 300 characters; `logs/worker.log` holds the traceback. Such a note counts as reviewed (the session isn't reviewed again for that work) and as a failed run. A note that can't be appended, for example on a full disk, ends the run: `improve review` prints `failed: couldn't record the note: <error>` and still prints its last line.

**Two failures stop a session, and two sessions' failures pause the timer.** A session whose last two reviews failed or were stopped isn't selected again until you run `improve review <session>`. When your last two reviews and the timer's last two, taken together, both failed and were of two different sessions, the timer starts no review for 24 hours, or until a review you run succeeds. A stop doesn't count for that pause, because it comes from you or the computer. This keeps an expired login or a lost network from using up every session's two tries within a few runs.

### `improve review --dry-run`

Lists the Claude Code sessions a review would cover, and says why it skips each of the others. It reviews nothing, spends no tokens and starts no `claude`. It works inside an agent session. Use it to check the choice before `improve review` or the timer makes it. With `--dry-run`, any other argument is an unknown argument.

```
$ improve review --dry-run
Dry run: nothing is reviewed. Run improve review to review these now.

0b6c2f1e  api  2026-12-23 13:05  would review
    api: 2 by the model, 1 by you, 0 by others
    docs (not configured): 0 by the model, 1 by you, 3 by others
    post-mortem: lines 210, 455
    left out: lines 300-320 (discussion of an item)
    note: only the first 64 folders were read
77aa0d12  skein  2026-12-23 09:12  skipped: no commits by you or the model since it started

Can't read:
91bcd001  no line with a time and a folder

12 sessions idle for more than seven days aren't listed.
4 of the loop's own runs aren't listed.
Automatic reviews: 3 of today's 10 have started, and at most 2 start each time the timer runs.
```

Each session has one line: the first eight characters of its id, its project, when it was last active in your local time, and the verdict. The project is the key of its first repo if you configured it, else the name of the folder of the repo's main checkout, else the name of the session's first folder. Sessions come newest first. The lines under it say what the session did:

- One line for each repo that has commits since the session started: how many were made by the model, by you and by others. A repo that isn't in your `repos` shows `(not configured)`. Linked worktrees of one repo count as one repo.
- `post-mortem: lines ...` names the lines where the session ran `implementation-post-mortem` or the `post-mortem-analyst` agent, by a `Skill` call, a typed command or an agent call. A line that only mentions one doesn't count, because Claude Code lists every installed skill in each session.
- `left out: lines ...` names the lines of a discussion of an item: from `Improvement loop discussion of item <id>` to the `improve answer <id>` that ends it, or to the end of the session. A review would be told not to review them.
- `note:` says what a [limit](#what-the-dry-run-limits) or a git problem left out.

The last line says what the timer would do now. It is the first of these that applies:

- `Automatic reviews need the timer: run improve timer on.` On macOS: `Automatic reviews aren't available on macOS yet: run improve review to review these.`
- `Automatic reviews are paused: run improve resume to start them again.`
- `Automatic reviews are paused after 2 failed reviews until <local time>.`
- `Automatic reviews: <n> of today's 10 have started, and at most 2 start each time the timer runs.`

The verdict is the first reason below that applies, in this order. The list follows the rules of a manual review, which doesn't wait for a session to be idle. A session that qualifies but was active in the last two hours gets ` (active in the last two hours)` after its verdict. `improve review` reviews it anyway, and the timer waits until the two hours have passed.

| Verdict | When |
| --- | --- |
| `skipped: last active before the loop was installed` | Its last activity is before `installed_at`. |
| `skipped: its last two reviews failed or were stopped` | Two tries since its last review that worked ended in a `failed` note, or in no note because the review was stopped or killed. |
| `skipped: nothing new since its review` | It was reviewed, has no new work and no follow-up is due. New work is a `user` or `assistant` line later than the last review read to (`reviewed_through`, or when that run started). Other lines that are written as a session closes don't count. |
| `skipped: no git repo found in its folders` | None of the folders it worked in is in a git repo that git could read. |
| `skipped: no commits by you or the model since it started` | It was never reviewed, and its repos have no commit by you or the model, on any branch, with an author date from the session's first line until now. |
| `skipped: no configured repo involved` | None of its repos is configured, and no configured repo is a plugin or a skill, which has `plugin.json`, `.claude-plugin/plugin.json` or `SKILL.md` at its top. For a session never reviewed, only repos with commits by you or the model count. |
| `would review` | None of the above, and the session was never reviewed or has new work. |
| `would review: follow-up` | None of the above, the last review is less than seven days old, and since then somebody committed a change to a file that one of the session's model commits changed. Each session gets one follow-up. Since then means after the time the review read to (`reviewed_through`, or when that run started), and the session's model commits are the ones made up to that time. Only the seven days count from the review itself. |

**Who made a commit.** A commit gets the first label below that applies:

1. Its short sha appears in this session's `git commit` output: the model's.
2. It has a `Co-Authored-By` trailer that names Claude or `noreply@anthropic.com`: the model's.
3. Its author address is the repo's `user.email`: yours.
4. Anything else: other people's.

A commit counts for every session that used its repo, so two sessions that worked in one repo can both be reviewed for the same commits. The commits of other people don't qualify a session; the review is given them as clues. The evidence is the session's own transcript. Subagent transcripts give none, and neither do transcripts past the 1,000 a run reads. A commit whose only sign is a `Co-Authored-By` trailer is the model's in every session that used the repo. A repo with no `user.email`, or one longer than 1,000 bytes, has no commits of yours, and an author address over 1,000 bytes is no address. Trailer names match in any letter case. Only branches, tags and remote branches are searched, so commits reachable only from other refs (the loop's `refs/improvement-loop/*`, stashes, git notes and the copies `git maintenance` prefetches) never count, and neither do the loop's `auto-improve/*` branches, in your repo or its remotes. Commits with a message line that starts with `Improvement-Loop:` or `Improvement-Loop-Item:` never count either.

**Sessions it doesn't list.** Sessions last active more than seven days ago, and the loop's own runs (a session whose first folder is under the state directory), are counted at the end. A session whose transcript can't be used is listed under `Can't read:` with the reason: `permission denied`, `not a regular file` (a link, a FIFO or a folder is never followed), `a link to a folder` (a link in `projects/` to a project folder, which isn't followed; an ordinary file there is passed over), `larger than 256 MiB`, `no line with a time and a folder`, `unexpected file name`, or the system's own message. `projects` itself, a project folder it can't list and a transcript it can't examine are named there too, with the reason. A link in `projects/` that the system can't follow, such as one that leads to itself or to where you can't go, is named with the system's reason, and the other folders are still read. Only something that doesn't exist is passed over, a link to nothing included. A change in the transcript format shows up there.

#### What the dry run reads and writes

It reads the transcripts in `<Claude directory>/projects/` (the directory the installer recorded in `claude_dir`, or `~/.claude` when that file is missing or empty; never `$CLAUDE_CONFIG_DIR`, so a repo's settings can't point it at other transcripts), `config.toml`, `state.json`, `notes.jsonl` and `starts.jsonl`. It refuses a newer or unusable `state.json` or `config.toml`, as other commands do, and without a usable `installed_at` it exits 2 with `the loop hasn't recorded when it was installed; run improve once, then try again`. In each repo a session used it asks git who you are and for the repo's commits since the earliest session that used it, with the settings under [How ship runs git](#how-ship-runs-git), no network, no prompts and no locks, and it runs no hook or program that a repo's configuration names.

It writes `scan.json` in the state directory, a cache of what it learned from each transcript, and nothing else: no migration, lock, log line, note, item or `status.json`, and it starts nothing. If `scan.json` can't be saved, the list is still printed and stderr says so. Delete the cache freely; a damaged one is read past.

#### What the dry run limits

When a limit is reached, the session is still listed, with a `note:` line saying what was left out.

- **Transcripts:** 256 MiB a file (a larger one is listed as unreadable), 16 MiB a line (a longer one is skipped), and the 1,000 most recently active a run. A run that leaves some unread says `<n> sessions active in the last seven days weren't read: a run reads the 1,000 most recently active within 10 minutes.` (`1 session ... wasn't read` for one), as the last block of the dry run and the first line of `improve review`. `improve review <session>` reads its own session first, outside this limit.
  Sessions the selection's time ran out on are counted the same way (below).
- **The whole selection:** 10 minutes (`IMPROVEMENT_LOOP_SELECT_TIMEOUT`, in seconds). A session whose git the time ran out on isn't listed or reviewed in that run. It is counted with the unread transcripts in the `<n> sessions ... weren't read` line, and in what `improve` prints after a timer run. Enough folders or repos that hang git, each first reached by a session of its own, use up the 10 minutes. `improve review <session>` is outside this limit: its git gets that session's 20 seconds only.
- **Per session:** the first 64 folders, 1,000 commit shas, 100 post-mortems and 100 discussions.
- **Per repo:** the newest 1,000 commits since the earliest session that used it, with a `note:` on every session that used the repo whenever it had more.
- **Git for one session:** each git command gets 20 seconds (`IMPROVEMENT_LOOP_SCAN_TIMEOUT`, in seconds), or what is left of the 10 minutes. A command that uses its 20 seconds marks its folder or repo for the rest of the run, and no session asks it again. A session starts no git command once its commands have taken 20 seconds in all, so one costs less than 40 seconds. A folder or repo it left unasked gets the `note:` `git didn't answer in 20 seconds in <folder>` or `... for <repo>`, and the next session that needs it asks. Your configured repos are identified before any transcript is read, and their commands count towards no session's 20 seconds. A repo already read costs a later session nothing.
- **One git command:** 64 MiB of output and, on Linux, 1 GiB of private memory; macOS doesn't enforce the memory limit. A repo that reaches a limit isn't asked again in that run, and its sessions say so in a `note:`.

A git command that fails or is stopped leaves a `note:` on each session whose verdict or counts needed its answer, such as `git couldn't read its commits for <repo>; its commits weren't read`, `git didn't answer in 20 seconds for <repo>; the files its commits changed weren't read, so a follow-up wasn't checked` or `git couldn't read user.email for <repo>; user.email wasn't read, so your commits there are listed as others'`. A repo with no `user.email` setting has answered, and gets no note.

#### What the dry run misses

- **A commit made with `git -C <path>` from a folder that is gone or isn't in a git repo.** The session shows `skipped: no git repo found in its folders`.
- **A subagent's commit** whose sha is printed only in the subagent's transcript, with no trailer, is labelled yours. Such a commit still qualifies the session.
- **A commit on a detached `HEAD` that no branch or tag contains**, and **a commit whose author date is in the session's window but whose committer date is before it**, such as an old commit that was rebased. Only refs are searched, and git's `--since` compares the committer date.
- **A fix from the loop that was merged.** Until `improve ship` marks its squash merge with an `Improvement-Loop-Item:` trailer, the merge counts as your commit in that repo.

### `improve report`

Shows what the model runs of the last 90 days cost and how many fixes shipped and came back. It reads `costs.jsonl` and `state.json`, takes no lock, needs no network and spends no tokens, so it works inside an agent session and while a run holds the lock. It takes no argument. This is what it prints:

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

- **The period.** The first line is `Last 90 days`. When the first line of `costs.jsonl` is less than 90 days old, it is `Since <date>`, the local date of that line, and the report counts from then.
- **Reviews.** The number of review and follow-up runs in the period and the time they ran, rounded down to minutes. Fix runs are in the cost lines, not here.
- **Cost.** The sum of the cost Claude Code reported for each run, and how many runs reported none. A run that was killed at its time limit or by a signal usually printed nothing, so its cost is unknown. An unknown cost is never counted as 0. With no known cost the line reads `Cost: unknown`. Each model line sums the runs whose cost is known, highest cost first, so the lines add up to the total. Model names are printed without control characters.
- **Fixes.** The fixes dated in the period, counted by how they reached their place: merged, pushed or applied (see [when a fixed problem comes back](#when-a-fixed-problem-comes-back)).
- **Cost per fix.** The known cost of every run in the period, the failed ones and the fix runs included, divided by the number of fixes. It says `at least` when a run's cost is unknown, `no fix shipped yet` with no fix and `unknown` with no known cost. A deleted item, for example after `improve clear`, leaves the count, but the costs of its runs stay, so the figure can read high.
- **Came back.** How many of the period's fixes some item repeats, each fix once, by how it shipped, then one line for each. A pushed fix may not have been merged, so it is counted apart. A line ends with `, not known to have run with the fix` when the review couldn't tell whether the session ran with the fix. The count is a lower bound: a review can miss that a problem is the same, and that makes an unlinked item. It is no success rate, since a fix can hold only because nobody met the case again.

**What the amounts mean.** Claude Code reports `total_cost_usd`, which its documentation calls an estimate from its built-in price table, not billing data. On a subscription it isn't what you pay. The loop keeps no price table, so each amount is labelled `estimated`, and the token counts stay beside it for comparing reviews and models. There is no budget and no cap. The report doesn't count your own sessions.

The report skips a line of `costs.jsonl` it can't read and says so in `logs/worker.log`. When `costs.jsonl` is a link or not a regular file, it prints `improve: <path> is a link or not a regular file; move the file back` and exits 1. Otherwise it exits 0.

### `improve pause` and `improve resume`

`improve pause` stops the timer's reviews on this computer until you run `improve resume`. A review that is running finishes, and the reviews you run yourself still work. Run both in your own terminal.

```
$ improve pause
Paused: automatic reviews stop on this computer until improve resume. A review that is running finishes.
$ improve resume
Resumed: the next timer run reviews again.
```

Pausing twice prints `Already paused since <local time>.`, and `improve resume` when nothing is paused prints `Not paused.` Both exit 0. Without the timer, `improve resume` prints `Resumed. No timer is installed: run improve timer on, or review by hand with improve review.` On macOS it prints `Resumed. Automatic reviews aren't available on macOS yet; review by hand with improve review.`

The pause is the file `paused` in the state directory, and anything at that path counts, whatever it holds. While it exists, `improve` and the `SessionStart` message say so. A pause written in the instant between the timer's last check and a review's start doesn't stop that review. When `improve pause` can't write the file, it prints `improve: couldn't pause: <error>` and exits 1, and `improve resume` prints `improve: couldn't resume: <error>`. When the file changed but `status.json` couldn't be rewritten, the command prints `improve: couldn't update status.json: <error>` to standard error and still exits 0.

### `improve timer on` and `improve timer off`

The timer starts reviews for you. It is a systemd user timer that runs `improve review --auto` 15 minutes after you turn it on and then 15 minutes after each run ends, so runs never overlap and ticks you missed while the computer slept aren't saved up. It is optional: without it, reviews run only when you run `improve review`. It needs a systemd user manager, so it is for Linux, and for WSL2 with systemd turned on. On macOS, `improve timer on` prints `improve: the timer isn't available on macOS yet; run improve review yourself.` and exits 2.

**What a timer run does.** `improve review --auto` is `improve review` with these differences:

- It reviews only sessions you haven't used for two hours, and only those that qualify (see [When reviews start](#when-reviews-start)). A session you become active in while an earlier review runs is left for a later run.
- It starts at most 2 reviews a run and 10 a day. Both count only starts the loop recorded in `starts.jsonl`: a session whose log can't be opened, or whose review ends before its start is recorded, uses neither, and the run goes on to the next session. The day is the system's local calendar day, and every recorded start counts toward it, yours, stopped ones and the fix runs of `improve fix` included. The timer never starts a fix run. Sessions that leave the seven-day window within a day go first, oldest first, then the others, newest first. With more than about ten qualifying sessions a day, one can pass its seven days before the timer reaches it. `improve review` still reviews it, and the dry run lists it as `would review`.
- It does nothing while you've paused, while another run holds the lock, when its service file doesn't exist (so a timer that systemd still has loaded after `improve timer off` reviews nothing), and for 24 hours after two different sessions' reviews failed in a row.
- It prints nothing to standard output. Each failure is one line on standard error, `improve review --auto: <what failed>`, which `logs/worker.log` and the journal (`journalctl --user -u improvement-loop`) also hold. It exits 0 when it finished, paused, found a newer state than it knows, had nothing to do or found the lock held; 1 when a review failed or was stopped, the disk is low, a tool or the sandbox is missing, `config.toml` or another state file doesn't parse, or another step failed; and 2 when the loop isn't installed (no `config.toml`), the platform isn't supported, or the state directory is in a temporary area. It never asks for input.

**Turn it on.** `improve timer on` shows the two unit files it will write (`improvement-loop.service` and `improvement-loop.timer` in `~/.config/systemd/user/`, mode 600; the service runs `improve review --auto` at low priority), the consent text and the directory your sessions are read from, and asks every time, in a terminal. The example shortens the unit files:

```
$ improve timer on
improve timer on writes these files:

/home/you/.config/systemd/user/improvement-loop.service
[Unit]
Description=Improvement loop: automatic reviews
...

/home/you/.config/systemd/user/improvement-loop.timer
[Unit]
Description=Improvement loop: every 15 minutes
...

If you install the timer, every 15 minutes it starts a background Claude session to review each Claude Code session you have left for two hours whose repos got commits, at most 2 each time and 10 a day. Without the timer, reviews run only when you run improve review. Reviews use your tokens. Nothing is pushed until you run improve ship.
Claude Code sessions are read from /home/you/.claude.

Install the timer? [y/N] y
Timer on. The first check runs in 15 minutes; improve timer off removes it.
```

Anything but `y` prints `Cancelled; nothing was written.` and exits 0. Running `timer on` again rewrites the files. A few things to know:

- The service sets only two variables: `PATH`, as it is in the shell where you ran `timer on` less any entry that isn't an absolute path, and `XDG_STATE_HOME` when that is set. A login that your shell keeps in an environment variable, such as `ANTHROPIC_API_KEY`, doesn't reach the timer's reviews, which use the login Claude Code stores in its own files. The same goes for `IMPROVEMENT_LOOP_TIMEOUT` and the other variables under [Environment variables](#environment-variables). A tool installed in a folder that wasn't on `PATH` then (`claude`, `gh`, `git`, `bwrap`) isn't found by the timer: run `improve review` to see which tool is missing, then `improve timer on` again from a shell where it works.
- The service runs at low priority (`Nice=10`) and ends a run after four hours. A test that the kernel kills for memory stops that test, not the run.
- A systemd user timer runs only while you have a login session, unless you turned on lingering with `loginctl enable-linger`, which the loop doesn't do. WSL also stops when no terminal is open, which stops the timer.
- A run that exits 1 shows as failed in `systemctl --user status improvement-loop`, and the timer still fires again.
- The service calls the `improve` command, whose path never changes, so plugin updates need no action. A release that changes the unit text says so in its release note: run `improve timer on` again then.
- When the files can't be written, `improve timer on` prints `improve: couldn't write <path>: <error>; nothing was enabled` and exits 1. When `systemctl` fails, it removes the files again, prints `improve: systemctl --user <arguments> failed: <first line of its stderr>; the timer isn't on` and exits 1.
- It exits 2 and writes nothing when there is no systemd user manager, which on WSL2 prints `This system has no systemd user manager. On WSL, set [boot] systemd=true in /etc/wsl.conf and restart WSL, or run improve review yourself.`; when there is no terminal (`improve: timer on asks you to confirm; run it in a terminal`); when `PATH`, `XDG_STATE_HOME` or the `improve` command's path holds a character a unit file can't hold (`improve: <PATH|XDG_STATE_HOME|the improve command's path> holds a character a unit file can't hold`); and in an agent session. A home directory whose path holds `\`, `"` or `'` can't have the timer, but manual reviews still work.

**Turn it off.** `improve timer off` stops and removes the timer, whether you installed it with `improve timer on` or `install.py --timer`, and prints `Timer off. Reviews now run only when you run improve review.` A review that is running finishes, and no other starts.

With no timer installed it prints `No timer is installed.`, runs nothing and exits 0. When systemd doesn't answer `disable`, it deletes the files anyway, so nothing can start a review. It exits 0 when nothing is still running. When the manager may still have the timer loaded, it also prints `improve: systemctl --user disable --now improvement-loop.timer failed: <reason>; its files are removed, so it reviews nothing` and exits 1. `improve: couldn't delete <path>: <error>` also exits 1.

### `improve --json`

Prints the loop's summary as JSON, the same document `status.json` holds in the state directory, and works inside an agent session. It never holds text a review, a transcript, GitHub or a marketplace wrote: only numbers, codes, commit ids, times, paths and repo keys.

| Field | Meaning |
| --- | --- |
| `schema` | The document's format, `1`. |
| `generation` | Increases each time the content changes. |
| `paused` | `true` while automatic reviews are paused. |
| `running` | `null`, or the run that holds the lock: `what` is `review`, `fix`, `ship` or `cleanup`, `started_by` is `timer`, `user` or `session-end` (a review from a 0.4.1 worker), `started_at` is its start, and `repo` is `null`. |
| `items` | The listed items. `label` and `state` are the words above. `reason` is a code such as `ready-to-ship`, not its text. `head` is the fix's commit, or `null`. `protected` says the fix doesn't merge by itself, because a protected path changed or a file isn't of an allowed kind, and is `null` until checked. `github_only` says the change touches this plugin's own loop files, which only GitHub merges; it is true only in the repo whose default branch's manifest names this plugin (see [Changes you merge yourself](#changes-you-merge-yourself)). `via_agent` is `false` until later releases let an agent session send instructions. `sessions` are session ids, `project` and `date` those of the first one, and `pr` is `null` or `{"number": 41, "by_loop": true}`. |
| `upgrades` | Always empty in this release. |
| `finished` | The sessions whose review ended in the last 7 days, with the numbers of the items they made or touched. A `failed` review isn't counted. |
| `expired` | How many open findings [cleanup](#what-the-loop-deletes) deleted within the findings window, a whole number, `0` for none. Only counts still inside the window are added up. |
| `warnings` | `unreadable_sessions` and `sessions_not_read` are the counts of the last review or timer run (see [`improve review`](#improve-review)). `failed_runs` counts, from the last 24 hours, the `failed` notes, the notes with `unapplied`, and reviews that started and left no note. `skipped_repos` is the count `improve` prints. `waiting_sessions` and `waiting_reason` say how many qualifying sessions the last automatic run didn't start, and why when you can act on it. `messages` holds codes: `repo-unreadable`. |

### When a repo can't be read

Every command reads each configured repo's quarantine refs and its default branch with local git, and compares them with the items. If any of those reads fails for a repo, because its checkout moved or can't be entered, git errors or the default branch can't be told, or anything else goes wrong while reading or reconciling it, the loop changes none of that repo's items, and `logs/worker.log` says why. A read that takes longer than `IMPROVEMENT_LOOP_SCAN_TIMEOUT` seconds or prints more than 64 MiB counts as a failed read, so a checkout whose git hangs costs one time limit each time and the other repos are still read. One such repo, or one odd ref in it, never stops the others. The listing then ends with `can't read <repo>, ...; their items are shown as last seen`, and the `SessionStart` message says ``can't read every configured repo - run `improve` ``. When the repo reads again, its items are as they were.

The default branch is the branch `origin/HEAD` names, read without the network, or `origin/main` when `origin/HEAD` is not a symbolic ref. A configured repo is unreadable for as long as its `origin/HEAD` is a symbolic ref that names no commit of origin, because the branch is gone, also when `origin/main` exists, or it has no symbolic `origin/HEAD` and no `origin/main`, because it has no origin or was never fetched. 0.2.81 skipped such a repo without saying so. Run `git fetch origin` and `git remote set-head origin --auto` in it, or remove it from `repos` (see [config.toml](#configtoml)). `improve ship` prints `<repo>: can't tell the default branch; run git remote set-head origin --auto` for such a repo and exits 1. A branch's name is the origin owner's text: ship hands it to git and `gh` as it is, never through a shell, and prints it with control characters removed. Neither `improve review` nor ship keeps `origin/HEAD` in step with a renamed default branch: after a rename on the host, run `git fetch origin`, then `git remote set-head origin --auto`. The second command fails until the first has run. When the new name lies below the old one, such as `main` to `main/x`, `git fetch origin` fails until the old remote-tracking branch is gone. `git remote prune origin` removes it, and it also removes every other remote-tracking branch whose branch is gone from the origin. To remove only the old one, run `git update-ref -d refs/remotes/origin/main`, with your old name in place of `main`.

### `improve --help`

Prints help to standard output and exits 0. `improve -h` and `improve help` do the same. Help starts with `improve - propose and ship fixes to your code`, then gives usage, each command and option (`improve show <id> --detail  Also show the files tied to the problem and the rest of the review's brief.`, `improve fix <id>  Prepare a fix for an item: a model run that follows its brief. Nothing changes until you ship it.`), the exit codes, examples, the resolved state directory and where this guide is. `-h` or `--help` anywhere after `show`, `fix`, `dismiss`, `clear`, `review`, `pause`, `resume`, `timer`, `repos`, `report`, `ship` or `--json` prints help and does nothing else: `improve dismiss 7 --help`, `improve show 7 --json -h` and `improve dismiss 7 "a reason" --help` print the main help, and a `-h` or `--help` after `ship` prints ship's help. A flag before the command works too: `improve --help ship` prints ship's help and `improve -h dismiss` the main help. Nothing is dismissed or shipped. It changes nothing and works when the loop isn't configured and inside an agent session.

`improve ship --help` (or `-h`) explains what ship does, in order, which changes you merge yourself, that it must run in your own terminal, and its exit codes. It never ships.

Any other argument exits 2 with a message that names it, such as ``improve: unknown argument: sihp; run `improve --help` for usage``.

If the loop isn't installed, `improve` prints `improvement loop not configured; run install.py (see the guide)` to standard error and exits 2. (0.2.81 exited 0, so a script couldn't tell "no items" from "not installed".)

#### Exit codes of `improve`

| Code | Meaning |
| --- | --- |
| 0 | Done, or nothing to do. Listing, `show`, `dismiss` and `clear` exit 0 when they worked, and `clear --all` when it only keeps items it may not clear. |
| 1 | `improve` couldn't read or write a file in the state directory, for example because of its permissions or a full disk. It prints one line and no traceback. `improve repos add`, `improve repos remove`, `improve clear` and `improve fix` also exit 1 when you answer no, `remove` when a step fails, `clear` when the items changed while it asked, `published.json` doesn't parse or git refused to delete a ref, and `improve fix` when it keeps no fix (see [its exit codes](#what-a-fix-run-leaves)). For `ship`, see [ship's exit codes](#ships-exit-codes); for `review`, see [its exit codes](#improve-review). |
| 2 | Wrong arguments, an unknown item, a command that isn't allowed in an agent session, a missing tool, an unsupported platform, a state directory in a temporary area, the loop not being installed, or state that `improve` can't use (see [Troubleshooting](#troubleshooting)). |
| 3 | `improve review`, `improve fix`, `improve ship`, `improve repos remove` or `improve clear` found a review, a fix run or a ship running. |

### `improve ship`

Publishes every prepared fix that you haven't dismissed. It doesn't ask which, so read them first with `improve show`, or ship one at a time with [`improve ship <id>`](#improve-ship-id). Run it in your own terminal. It pushes branches and, on GitHub, opens and merges pull requests and, when you configured a marketplace, edits it, so it's the only part of the loop that does any of that. A **ready branch** below is a fix's quarantine ref that is ahead of the repo's default branch and has no entry in `published.json`, which means ship hasn't pushed it.

**Dismissed suggestions.** Before it goes on, ship prints a line for each prepared fix of a git repo that has a [dismissed suggestion](#suggestions-outside-your-repos) its fix needs, such as `12.1 dismissed: the fix can't work without it`. It still ships the fix: the line is a warning.

**Two paths.** Ship asks `git remote get-url origin` for each repo.

- The **GitHub path** is for a [github.com address](#which-addresses-count-as-github) when `gh` holds a login for github.com. Ship opens a pull request and, for the allowed kinds, merges it once [its checks allow](#what-ship-reads-before-a-merge).
- The **push path** is for every other case. Ship pushes the branch and stops. The item is then done, with the reason `pushed to origin; merge it there`, and you open or merge the request on the host.
- Ship asks `gh` once per run, with `gh auth token --hostname github.com`. That reads the stored login without the network, and its output goes to `/dev/null`, so no token is read, logged or printed.
- An expired login still counts as a login: `gh pr list`, the first `gh` call, fails before anything is pushed, and the next ship after `gh auth login` ships the fix.
- A branch keeps the path it was pushed on: an entry in `published.json` that ship made on the push path never gets a pull request later, even after you sign in to `gh`.

**Before it starts**, ship checks, in this order:

1. `git` is on `PATH` (exit 2 if not). `gh` need not be.
2. The test sandbox can run the test interpreter and `git` (exit 2 if not). On Linux, an interpreter or `git` installed in a directory the sandbox hides, such as your home, stops ship here.
3. No review, fix run or other ship is running (exit 3, with [the lock text](#improve-review) that says what runs, since when and who started it). Ship holds the run lock while it runs, so a review or a fix run never imports a branch halfway through a ship. When the holder is a short sweep, ship waits up to five seconds for it instead.
4. `published.json` parses (exit 1 with `cannot ship: ...`). Ship would otherwise write it from nothing and lose the record of what it pushed.
5. Each configured repo has a default branch the loop can tell. Ship prints `<repo>: can't tell the default branch; run git remote set-head origin --auto` for one that has none, ships nothing from it and exits 1 at the end.
6. When you configured a marketplace and a branch of this run takes the GitHub path, the marketplace checkout is the root of a git checkout, is on `main`, has no uncommitted or unpushed changes and holds a readable `marketplace.json` (exit 1 with `cannot ship: ...`). A run that only pushes never reads the marketplace, and a configuration that names none has nothing to check. A published branch that waits for a `gh` login doesn't count: it fails before any pin.

**Then it sweeps dismissed fixes, and settles pushed branches**, so an earlier merge is bumped before a newer one (see [Running ship again](#running-ship-again)), **and handles each ready branch in order:**

1. **Scan.** It scans the branch name, its commits and the committer identity for private text, and refuses a branch that changes [CI or git configuration](#ci-and-git-configuration). This happens before any checkout, push or `gh` call that names the branch. In a plugin repo, it also refuses a branch whose `plugin.json` or `.claude-plugin/plugin.json` isn't a regular file (a symbolic link, for example), because ship writes the manifests as it settles the version, and it never follows a link when it does: `failed: ... is not a regular file in the branch`.
   The scan reads each commit three ways: as `git log` prints it, as the raw bytes ship pushes, and as the paths it changes, unquoted. Git's own quoting writes a non-ASCII letter as digits, which can hide a private word beside it. A commit the scan can't read as text is blocked as `privacy`: one with a NUL byte, or with a header other than `tree`, `parent`, `author`, `committer` and a signature's `gpgsig`, `gpgsig-sha256` and `mergetag`, such as a declared `encoding`. Git adds that header to every commit it makes when your `i18n.commitEncoding` is set to anything but UTF-8, so with that setting each commit is blocked as `privacy`; set it to UTF-8, or unset it, in the git configuration the loop's commits are made under. A signed commit passes. The scan covers the commits ship pushes, and runs again after the rebase.
2. **Prepare.** It checks out the quarantine ref in a temporary worktree of its own, on a detached `HEAD`, so it makes no branch in your checkout. There it rebases the fix onto the default branch, dropping merge commits whatever your `rebase.rebaseMerges` says, so what it pushes is the linear history it scans and tests. The rebase moves no branch, whatever your `rebase.updateRefs` says, so a fix built on one of your own branches leaves that branch where it was. A commit a merge brought in is scanned and pushed as a commit of its own, and the scan reads root commits whatever your `log.showRoot` says. In a plugin repo, if the default branch released a version meanwhile, it moves the fix to the next patch version above it, and it checks that both manifests agree and are above the default branch's. Ship judges the kind at the default branch, never from the fix, and does neither in another kind of repo: a file there named `plugin.json` is an ordinary file, and the fix goes out as it is. If nothing is left of the fix on top of the default branch, ship stops before it commits or pushes anything (see [Nothing left to ship](#nothing-left-to-ship)).
3. **Test.** It runs the branch's tests inside an [OS sandbox](#the-ship-test-sandbox), when the repo has a `tests/` folder. With the Python the installer recorded, it runs `python -B -m unittest discover -s tests` and the same with `-p "*_test.py"`. A run that finds no tests passes, and each run is limited to 30 minutes. Ship adds up the two runs' counts, the number on the last line of each run's standard error that starts `Ran <n> test` or `Ran <n> tests` and ends `in <time>`, which counts skipped tests too. Without a `tests/` folder it runs nothing and the count is 0. A run that passes without such a line, because a test ended Python before unittest did, leaves the count unknown. Ship keeps the count in the branch's `published.json` entry as `tests`. Ship drops a run's standard output and keeps the last 64 KiB of its standard error, of which a failed run's message shows the last 2,000 characters. After each run, however it ended, ship kills the process group the tests ran in, so nothing they left behind in it keeps running. This sandboxed run is the merge gate; the headless session's own test runs are advisory.
4. **Scan again, then push.** It scans the prepared commit, whose id it read before the tests ran, records it in `published.json` as pending, pushes it to the branch on the origin without tags or an upstream, and clears the pending flag. The push never replaces a same-named branch already on the origin: it fails unless the commit fast-forwards it. On the push path the entry also says `"push_only": true`, and a failed push keeps it, since the push may have reached an origin: the next ship pushes the same commit again.
   **On the push path, this is the end.**
   - Ship records the item as `done` with the reason `pushed to origin; merge it there`, and deletes the quarantine ref, then the entry.
   - It prints `pushed to origin; merge it there`. Where the origin is on github.com and `gh` has no login, it prints `pushed to origin; no gh login, so open the pull request there`.
   - It makes no pull request, deletes no branch on the origin and makes no local branch, and doesn't ask again whether you dismissed the item.
   - The fix stays on its branch until you merge it: **merge it soon**. Until then, a session that shows the same problem starts a new item, and you could ask for a second fix for it.
   - After you merge it, update the marketplace yourself if you configured one and the fix is for a plugin: in the marketplace checkout, run `git pull --ff-only` (`git pull --rebase` if you have commits of your own there), set the entry's `source.sha` in `.claude-plugin/marketplace.json` to the merge commit, then commit and push. Push your own commits too, before the next ship: it refuses to run while `main` holds unpushed commits.

   The steps below are the GitHub path's.
5. **Open a pull request.** Every `gh` call names your checkout's `origin` repository, and pull requests from forks are ignored. The pull request's base is the default branch, passed as `--base=<name>`. The title and body come from the fix's first commit, the oldest that the default branch lacks: its subject, cut to 256 characters, and its message body, cut to 32,000. After the body come a blank line and one line about the tests, which says only what ship observed of its own run: `Tests: ship ran <n> in the improvement loop's sandbox, and none failed.`, `Tests: ship ran none.` or, when the count is unknown, `Tests: ship ran the repo's tests in the improvement loop's sandbox, and has no count.` It never says that no test or check ran, since an agent or a git hook may have run some.
6. **Merge, unless you must.** If every changed file is of an [allowed kind](#changes-you-merge-yourself) and no manual-merge rule applies, it reads [GitHub's checks](#what-ship-reads-before-a-merge) and squash-merges the pull request when they allow it, with `gh pr merge <url> --squash --match-head-commit <commit>`, so GitHub refuses a head other than the commit ship pushed. It never passes `--admin`. Otherwise it reports `awaiting manual merge` or `awaiting checks` and stops there.
7. **Update the marketplace.** With no marketplace configured, ship skips this step, and the item ends `done` with `merged`, with the note `no marketplace configured`. Otherwise it fetches the marketplace and builds the pin's commit on its `origin/main` from git objects alone, then pushes it to `main`. It runs no filter and touches none of your files or branches, so your marketplace checkout stays behind `origin/main` until you update it. With no commits of your own on the marketplace's `main`, run `git pull --ff-only` in it. If you have commits of your own there, run `git pull --rebase` and push them before the next ship: `git pull --ff-only` fails, and ship refuses to run while `main` holds unpushed commits. A checkout that is only behind the origin needs no update, and the next ship works. The commit has the identity and signing settings that apply in the checkout. Ship refuses a `marketplace.json` that isn't a regular file, such as a link, and pins only while `main` is checked out there. It never moves an entry back to an older commit: an entry already at a later commit counts as bumped, and an entry unrelated to the merge commit stops the bump. If no entry matches the repo, ship says so and doesn't bump.
8. **Clean up.** It deletes the branch on the origin and the quarantine ref. A failed origin deletion is only reported, and after a merge, a quarantine ref that holds later commits is kept (see [Running ship again](#running-ship-again)).

If a step fails before the push succeeds on the GitHub path, ship removes the pending record again. The quarantine ref stays, so you can ship again, also after a ship that was interrupted. On the push path the pending record stays when the push fails: see [Running ship again](#running-ship-again).

**Your local branches.** Ship never makes, moves or deletes one, in your repos or your marketplace, so a branch of yours with the fix's name stays as it is. To work on an open pull request without touching your checkout's working tree, run `git -C <your checkout> fetch origin`, then `git -C <your checkout> worktree add --track -b <branch> <new folder> origin/<branch>`, which makes a branch that tracks the origin's, checked out in a new folder. Write `<new folder>` as an absolute path: after `-C`, a relative path starts in your checkout. If your checkout already has a branch of that name, `-b` fails. Then run `git -C <your checkout> worktree add --detach <new folder> origin/<branch>`, which checks out the origin's branch without making one. Remove the folder with `git -C <your checkout> worktree remove <new folder>` when you are done. That doesn't work in a single-branch clone. Versions 0.5.3 and earlier could leave local branches behind. List them with `git -C <your checkout> branch --list 'auto-improve/*'`, check that one holds no commit you want, then delete it with `git -C <your checkout> branch -D <branch>`. If git says a worktree under `ship-tmp/` uses the branch, which a killed ship of those versions can leave, remove that worktree first with `git -C <your checkout> worktree remove --force <path>`.

When ship finishes, it sweeps once more after it lets go of the lock, in case you dismissed a fix while it ran.

#### What ship reads before a merge

Before every merge, ship reads the pull request with `gh pr view <url> --json headRefOid,mergeStateStatus,statusCheckRollup`. The first of these that applies decides. Where ship merges nothing, the pull request and its `published.json` entry stay, ship exits 0 for that branch, and a later `improve ship` reads it again.

| What GitHub answers | What ship prints after `<repo> <branch>: ` | What you do |
| --- | --- | --- |
| It doesn't let your `gh` login read one of these fields | For a pull request this ship just opened, ship merges it at once, without the checks, the head or the merge state, and the merged line adds `; GitHub didn't let gh's login read the checks, so ship merged without them`. A failing check can then go unnoticed. For one that was already open: `awaiting manual merge: <url>; reason: GitHub didn't let gh's login read its checks` | Merge it on GitHub, or sign `gh` in with a login that may read the checks. |
| The head isn't the commit ship pushed | `awaiting manual merge: <url>; reason: its head on GitHub isn't <commit>` | Read what was added on GitHub, then merge or close it there. |
| A check failed | `awaiting checks: <url>; <name> failed; run improve ship <id> once they pass` | Rerun or fix the check, then run `improve ship`. |
| A check hasn't finished, or has a form the loop doesn't know | `awaiting checks: <url>; <name> is still running; run improve ship <id> once they pass` (`<name>` is `a check the loop can't read` for the second) | Run `improve ship` when the checks have finished. |
| No check, less than 60 seconds after the pull request opened | Ship reads again every 10 seconds for up to 60 seconds. | Nothing. |
| No check, from 60 seconds to an hour after it opened | Ship asks [whether Actions may still start one](#no-check-after-a-minute). | See that table. |
| A merge state other than `CLEAN`, `HAS_HOOKS` or `UNSTABLE` | `awaiting manual merge: <url>; reason: GitHub reports the pull request as <state>`, or `GitHub gives no merge state the loop knows`. While it is `UNKNOWN`, ship reads again every 10 seconds for up to 60. | Do what the state asks on GitHub, such as a review for `blocked` or an update for `behind`, then run `improve ship`. |
| Anything else | Ship merges. With no check an hour or more after the pull request opened, the line adds `; no check appeared on GitHub`. | Nothing. |

A read that fails any other way, such as a network error, GitHub failing, an answer that isn't JSON or a `gh` removed while ship waited, merges nothing: `failed: GitHub's checks can't be read: <message>; merge <url> on GitHub, or run improve ship again`, and ship exits 1.

##### No check after a minute

Ship asks GitHub whether Actions is turned on, with `gh api repos/<owner>/<name>/actions/permissions`, and unless the answer is off, which workflows the repo has, with `.../actions/workflows?per_page=100`. Each read gets 30 seconds. A read that fails, for example because your token lacks the `repo` scope, prints nothing and counts as an answer that can't be read. This doesn't see CI outside GitHub Actions, which gets the first 60 seconds only.

| What GitHub answers | What ship does |
| --- | --- |
| Actions is turned off | Merges, and the line adds `; GitHub Actions is turned off for this repo`. |
| Every workflow is listed and none is active | Merges, and the line adds `; the repo has no active GitHub Actions workflows`. |
| A workflow is active | Leaves it: `no check has appeared on GitHub yet, and the repo has active GitHub Actions workflows; from an hour after it opened, ship merges it without one`. Run `improve ship` again later. |
| The list can't be read, or has more than 100 | The same, with `its GitHub Actions workflows can't be read`. |

**Ship records each outcome on the branch's item**, before step 8 deletes the refs, so the list tells the truth at every point:

| Outcome | The item becomes |
| --- | --- |
| The pull request is open and waits for you | `waiting`: `pull request open`. Ship records this as soon as the pull request exists. |
| The pull request waits for its checks | `waiting`: `checks failed` or `waiting for checks`. |
| GitHub won't merge the pull request yet, or its head moved | `waiting`: `GitHub won't merge it yet`. |
| Merged, and the marketplace now points at the merge | `done`: `merged`. |
| Merged, and the marketplace update failed | `merged`: `merged; marketplace not updated`. Run `improve ship` again to retry it. |
| The pull request closed without a merge | `open`, a finding again, with its change cleared once ship has deleted the quarantine ref. It keeps its sessions, so the next review that shows the problem may prepare a new fix. |
| Merged, but the quarantine ref holds commits made afterwards | `waiting`: `changed since your OK`. Those commits haven't shipped. |
| Pushed on the push path | `done`: `pushed to origin; merge it there`. |
| Pushed on the push path, but the quarantine ref holds commits made afterwards | `waiting`: `changed since your OK`, with `kept: commits after the pushed one` in the report and exit 1. Both the ref and the entry stay, and each ship says the same until you save the later commits and delete the ref (see [Troubleshooting](#troubleshooting)), which lets the next ship finish the item. |

A branch with no item records nothing. A dismissed item stays dismissed whatever ship does. Ship asks whether the item was dismissed before it runs the branch's tests, again before the push, between the push and the pull request, and right before the merge, after the checks, and stops when it was; a dismissed branch's tests never run. It says what had been published: `skipped: dismissed while it shipped; nothing was published`, or that the branch is pushed to origin with no pull request, or that the pull request is open and stays unmerged. At the merge, the line is `dismissed while it shipped; the pull request stays open: <url>` when this ship opened the pull request, and `dismissed; the pull request stays open: <url>` when an earlier one did. If the items can't be read at one of those points, ship stops there too, with a `failed:` line that says so, and the next `improve ship` settles what was published. A dismissal doesn't stop a ship after the merge, so a merged fix still gets its marketplace step. On the push path ship asks before the tests and before the push, and not after it: a fix that was pushed is finished as pushed, also when you dismissed it meanwhile.

Each branch prints `<repo> <branch>: <outcome>`, with control characters removed. Every such line ends, after any other part, with what ship observed of the tests: `; ship ran 3 tests` (`; ship ran 1 test`), `; ship ran no tests` when the count is 0 or the line stops the fix before its tests, as a privacy block or a rebase conflict does, or `; test count not known` when a run passed without a count, the tests replaced the sandbox's directory, or the line settles an entry that an earlier version wrote. A line settling an entry says the count of the ship that pushed it. A `tests failed` or `tests timed out` line adds nothing. `; ship ran no tests` says only that ship's own sandbox ran none: the fix's agent or a git hook may have run some. An outcome can continue on the lines after it, with their line breaks kept and each indented by four spaces: a test failure adds the end of the test output, and a failed rebase or push quotes git's own message, which often takes several lines. Ship prints at most 2,000 characters of a failed command's text, with URLs cut first. The indent means no line of that output can pass for another branch's outcome line. Some examples:

```
agent-foo-plugin auto-improve/agent-foo-plugin-20261222153012: merged https://github.com/you/agent-foo-plugin/pull/41; marketplace committed and pushed: Ship foo 0.4.8; ship ran 212 tests
agent-bar-plugin auto-improve/agent-bar-plugin-20261221094455: awaiting manual merge: https://github.com/you/agent-bar-plugin/pull/17; reason: changes an agent definition agents/reviewer.md; the change needs a manual merge; ship ran 1 test
agent-foo-plugin auto-improve/agent-foo-plugin-20261220101500: failed: tests failed: -m unittest discover -s tests
    FAIL: test_gate (tests.test_gate.GateTest.test_gate)
    ...
agent-baz-plugin auto-improve/agent-baz-plugin-20261219170000: failed: blocked: privacy (credential in docs/setup.md, ticket key in the message of 3f9c02ab41de); ship ran no tests
```

#### Which addresses count as GitHub

Ship takes the GitHub path only when `git remote get-url origin` is a plain github.com address: `https://github.com/<owner>/<name>`, `git@github.com:<owner>/<name>.git` or `ssh://git@github.com/<owner>/<name>.git`, with or without `.git`. An SSH host alias from your `~/.ssh/config`, `ssh.github.com`, `www.github.com`, GitHub Enterprise and `github.com:<owner>/<name>` without a user count as other hosts and take the push path, so no pull request is opened. To get pull requests for such a repo, set the origin to a plain github.com address: `git remote set-url origin git@github.com:<owner>/<name>.git`. Ship prints `<owner>/<name>` or `origin` for a repo, never its URL. In git's own text it cuts each address that starts with a scheme, such as `https://` or `ssh://`, to its host and path, without a user part, which can be a token, and without a query. An address that doesn't parse gives `origin`. An scp-style address such as `git@host:<path>` has no password or query and is printed as git writes it.

#### CI and git configuration

A pushed branch runs its host's CI with the project's secrets, so ship refuses a branch before any checkout or push when it adds, modifies, deletes or renames one of these, or puts a link or file where a folder of them is, in any letter case. The listing marks such a fix `blocked: changes CI or git configuration`. The rule reads each commit of the fix as well as the whole change, so one commit that touches such a file blocks the fix, also when a later commit undoes it. It runs in the stored check, before the first checkout and before every push, the second push of a recorded commit included.

| Where | Paths, at the root of the repo |
| --- | --- |
| Each host's folder | `.github/`, `.gitea/`, `.forgejo/`, `.gitlab/` |
| GitLab, Bitbucket and Azure Pipelines | `.gitlab-ci.yml`, `bitbucket-pipelines.yml`, `azure-pipelines.yml`, `azure-pipelines.yaml` |
| SourceHut and Woodpecker | `.build.yml`, `.build.yaml`, `.builds/`, `.woodpecker.yml`, `.woodpecker.yaml`, `.woodpecker/` |
| CircleCI, Jenkins and Buildkite | `.circleci/`, `Jenkinsfile`, `.buildkite/`, `buildkite.yml`, `buildkite.yaml`, `buildkite.json` |
| Git itself | `.lfsconfig` at the root and a `.gitattributes` at any depth |

`.lfsconfig` and `.gitattributes` configure git, and you make such a change by hand. The same names in another folder, such as `sub/Jenkinsfile`, are ordinary files. Other places a service may read its configuration, services not listed, such as Drone and Travis, CI that includes ordinary files and test code are not covered: read a fix before you ship it.

#### Nothing left to ship

Ship pushes nothing for a fix whose change the default branch already has, and fails the branch with `failed: no change is left on top of origin/<default branch>; to drop it, run improve dismiss <id>`. That is the case when the rebased branch has the same files as the default branch, however many commits it holds, as after a cherry-pick of the fix, and, in a plugin repo, when the fix changed more than the manifests' `version` values and only those are left, as when you applied it by hand without its version bump. A fix that only bumps the version still ships. In another kind of repo, no file is a manifest, so nothing is left only when the files are the default branch's. Ship records and deletes nothing, so a fix that was reverted upstream isn't lost. Each ship fails the branch again until you run `improve dismiss <id>`.

#### The link after a push

After a push on the push path, ship looks in the lines of git's output that start with `remote:`, the host's reply, for the first word that starts with `https://`, has no user part, is at most 1,000 characters long and holds the pushed branch's name once percent-decoded. It prints that word after its line, and nothing else of the reply. The name picks the link that opens a request from your branch, not one to a renamed repository or one in an administrator's message. The link is the host's own text, so its query stays, which GitLab's link needs. A host that sends no such link, or a push that changed nothing because the branch was there already, gets the plain line.

#### Running ship again

`improve ship` also settles branches an earlier ship pushed, each on the path its entry in `published.json` records, not the path ship would take now. An entry without `push_only` is settled as below from its pull request. Without a `gh` login it fails with `failed: gh isn't signed in; run gh auth login, then improve ship` and changes nothing. It reads each one's pull request:

| Pull request state | What ship does |
| --- | --- |
| None, and the origin branch is still what ship pushed | Opens the pull request, once the branch's tests pass again in the sandbox, and continues as for a ready branch. |
| None, the record is still marked pending, and the push never reached the origin (an earlier ship was cut off before its push finished) | Ships the branch again as ready. |
| None, in any other case: the branch is gone from the origin or isn't the commit ship pushed | Fails with `published branch has no PR`. Ship pushes nothing. See [Troubleshooting](#troubleshooting). |
| Open | Judges the commit ship pushed, as `published.json` records it, whatever the pull request's head is. With a [manual-merge reason](#changes-you-merge-yourself) it reports `awaiting manual merge` with that reason; for a commit that isn't recorded or can't be read, `reason: the pushed commit can't be read`. Else it reads [GitHub's checks](#what-ship-reads-before-a-merge) and merges when they allow, also after a merge that failed earlier. A line that leaves it open says how many later commits weren't pushed. |
| Merged | Updates the marketplace and cleans up. This includes one whose marketplace update failed earlier. A quarantine ref with commits after the merged pull request is kept, and ship reports it. |
| Closed without merge | Deletes the quarantine ref, and leaves the origin branch and your local branches alone. Its item becomes an open finding. |

An entry with `push_only` has no pull request. Ship fetches, then does the first row that fits:

| Entry | What ship does |
| --- | --- |
| Not pending | Finishes as after a push: the item is done, and the ref and the entry go while the ref is still at the commit pushed. No further network call. |
| Pending, and the item was dismissed or its quarantine ref is gone | Drops the entry and pushes nothing: `skipped: its branch may be on origin`. |
| Pending, and the ref moved from the commit the push was made from, or the recorded commit is missing | Drops the entry and ships the ref's tip as a ready branch, on the path that fits it now. |
| Pending | Scans the recorded commit again, checks it against the [CI and git configuration](#ci-and-git-configuration) list again, and pushes it again, without force. Success finishes as above. |

That second push changes nothing where the branch is at the commit, makes it where it is missing, also for several push URLs, and is refused where another commit is there. So a push whose reply was lost, one that reached only one of two push URLs and one that a ship was killed during all end at the next ship. A push that a server rule or a lack of permission refuses for good fails each ship. To get out, do one of these. None of them edits `published.json`: ship drops the entry itself.

- **Dismiss the item.** The next ship drops the entry and prints `skipped: its branch may be on origin`. The branch may be on the origin: delete it there if you don't want it.
- **Delete the quarantine ref**, as under [Discarding a fix](#discarding-a-fix). The next ship drops the entry, and the problem starts over.
- **Point the ref at an amended commit.** Work in a worktree of its own, so that nothing of your checkout's working tree, index or branch is touched or taken into the commit: make it at the quarantine ref, change the files there, amend the commit and point the ref at it. Write `<new folder>` as an absolute path. After `-C <your checkout>`, a relative path starts in your checkout, but the commands that use `-C <new folder>` read it from where you are.

  ```sh
  git -C <your checkout> worktree add --detach <new folder> refs/improvement-loop/quarantine/<repo>/<suffix>
  # edit the files in <new folder>; for a new file, run: git -C <new folder> add <file>
  git -C <new folder> commit -a --amend --no-edit
  git -C <new folder> update-ref refs/improvement-loop/quarantine/<repo>/<suffix> HEAD
  git -C <your checkout> worktree remove <new folder>
  ```

  The last command removes the worktree, which the ref no longer needs. The next ship drops the entry and ships the amended commit as a ready branch. While the origin's branch holds another commit, such as an earlier version of the fix, that push is refused too: dismiss the item, or delete that branch on the host.

#### `improve ship <id>`

Ships one fix, after showing it. Run it in your own terminal: without one it prints `improve: run improve ship <id> in your own terminal; it asks first` and exits 2, and inside an agent session it refuses as `improve ship` does. It checks `git` and the test sandbox as `improve ship` does.

**Before it asks**, it refuses with exit 2:

| Line | What to do |
| --- | --- |
| `improve: no item <id>` | Run `improve` for the numbers. |
| `#<id> is dismissed` or `#<id> is done` | Nothing to ship. |
| `#<id> has no fix to ship; run improve fix <id>` | Prepare a fix first. |
| `#<id> is a folder's fix; run improve apply <id>` | Use [`improve apply`](#improve-apply-id). |
| `#<id> isn't in a repo you added` | Add the repo again with `improve repos add`. |
| `#<id>: the change can't be read: <why>` | The diff can't be shown whole, so ship doesn't ask. Fix what the line names, such as a missing object (`git fetch`), or ship with `improve ship` once you have read the change another way. |

It then prints the item as `improve show <id>` does, with its diff, then `#<id>: a commit message asks GitHub to skip its checks` when [one does](#changes-you-merge-yourself), and asks one question, which names the commit and says what ship may then do: push to origin only (without a `gh` login or off GitHub), open the pull request only (a change to the improvement loop's own files), or also merge it. Any answer but `y` prints `Cancelled; nothing was shipped.` and exits 1.

**After `y`** it takes the run lock (exit 3 while another run holds it), reads the item again and ships that fix's branch only, at the commit shown. If the item or its head changed meanwhile, it prints `#<id> changed since it was shown; nothing was shipped` and exits 1; run it again to see the new version.

With your `y`, a fix of a kind you [merge yourself](#changes-you-merge-yourself) merges too, and so does one the loop pushed alone. A change to the improvement loop's own files, or one ship can't read, still gets only its pull request, which you merge on GitHub. The [checks before a merge](#what-ship-reads-before-a-merge) hold as for `improve ship`.

**Only the shown change.** Ship rebases the fix, and the rebase drops merge commits and changes that the default branch already has, so what it would push can differ from the diff you read. Before `ship <id>` pushes, opens a pull request for a commit an earlier ship pushed, or merges, it compares that commit's change with the one shown: the same files, modes and renames, and the same removed and added lines in each file, whatever the line numbers and the unchanged lines around them. The version value ship writes into a plugin repo's manifests, the next patch version, is left out. A difference ends with `#<id> would ship a change that differs from the one shown; nothing was shipped` and exit 1, and nothing is pushed, opened or merged; a change that can't be read fails too. Rebase the fix's branch onto the default branch yourself, or drop the fix with `improve dismiss`, then look again. The comparison doesn't see that the same lines landed in another place in a file, and it doesn't compare commit messages. Plain `improve ship` asks nothing and makes no comparison.

A refusal before the question also comes when ship can't ask the origin whether a cut-off push arrived: `#<id>: origin can't be read: <message>`, exit 2.

**Only the shown commit.** When `published.json` already holds an entry of the fix's branch for another commit, or one that doesn't say which, nothing is opened, pushed, merged, pinned or deleted, and ship exits 1 with two lines:

```
#7: nothing was shipped: an earlier ship may have pushed another version of this fix. Save this one first: git -C <your checkout> branch fix-7-<commit> <quarantine ref>
Then merge or close the earlier one's pull request on GitHub, if there is one, and run improve ship. It won't ship this version unless the earlier push failed or was cut off, and if you closed the pull request, it deletes the loop's copy of this version.
```

Run the printed `git` command as it stands, before anything else: it keeps this version as a branch of your own, which ship never moves or deletes.

#### Changes you merge yourself

`improve ship` merges a fix by itself only when every file it changes is of an **allowed kind**, listed below, none of the manual-merge rules after the table applies, and [GitHub's checks allow it](#what-ship-reads-before-a-merge). [`improve ship <id>`](#improve-ship-id) merges others too, after you say yes. For any other fix, on GitHub with `gh` signed in, ship opens the pull request, prints its URL and leaves the merge to you. Without `gh` or off GitHub, ship merges nothing and pushes every fix. `improve` lists a fix with a file outside the allowed kinds as `waiting: changes files you merge yourself`, and one that trips a manual-merge rule as `waiting: changes a protected path`. `improve show` prints the exact reason for either, and a reason of the first kind ends with `which doesn't merge by itself`.

Start a new Claude Code session after `claude plugin update` and before you run `improve ship`. Until a session starts, `improve` still runs the version you had. Versions before 0.3.3 let more fixes merge by themselves.

**The allowed kinds.** A repo is a **plugin** when the commit the fix is based on holds `plugin.json` or `.claude-plugin/plugin.json` as a regular file, and **ordinary** otherwise. A skill repo counts as ordinary here (see [`improve repos`](#improve-repos)).

| Repo kind | What changes | Path | Also required |
| --- | --- | --- | --- |
| Plugin | An existing file is edited | Under `skills/`, `guides/` or `docs/`, ending in `.md`; mode `100644` before and after | The text conditions below |
| Plugin | An existing file is edited | `plugin.json` or `.claude-plugin/plugin.json`; the same mode on both sides | Only the value of `version` differs |
| Ordinary | An existing file is edited | Under `docs/`, ending in `.md`; mode `100644` before and after | The text conditions below |
| Plugin or ordinary | A new file is added | Under `tests/`, named `test_*.py` or `*_test.py`, with every character of the path in ASCII; mode `100644` | Nothing more |

How the loop reads the table:

- **What it reads.** One list of the files that differ between the commit the fix is based on and the fix's head, with each one's status and modes (`git diff --raw`). Ship rebases first, so for ship the base is the tip of the default branch. For an `.md` file it also reads both versions as git stores them. It reads nothing from a checked-out file, and your git settings change nothing it reads.
- **Renames and paths.** Rename detection is off, so a rename is a deletion and an addition, and both wait. A path is compared as git stores it, byte for byte, letter case included: `Docs/a.md`, `docs/a.MD` and `plugins/x/skills/a.md` wait, and so does a path that isn't UTF-8 or has an empty, `.` or `..` part. Any depth below the first folder counts.
- **Repo kind.** The commit the fix is based on decides the kind, never the fix: a fix that adds a manifest leaves the repo ordinary, and the new file waits.
- **New tests.** A new executable test file waits, because it is a script. So does a new test whose path has a character beyond ASCII, because a file system that treats two spellings of a name as one could let it replace an existing test.
- **Version bump.** Only the value of `version` may differ, so a change to `name`, `description` or any other key waits, as does a `version` that one side lacks. Ship's own version bump is one. The reason for another key is `changes <key> in <manifest>`.
- **Anything else waits.** A file that no row matches waits: a deleted file, a file that becomes a link or a submodule, a mode change. So do an empty list, a list the loop can't parse, and a manifest that isn't a JSON object. If git can't read the list or an `.md` file, ship stops that fix with `could not read <path>` or `could not list the changed files` before any merge, and the next `improve` tries again.
- **The reason.** It names the first file that fails, in path order: `adds <path>`, `deletes <path>`, `changes the type of <path>`, `changes the mode of <path>` or `changes <path>`, then `, which doesn't merge by itself`.

**The text conditions.** A `SKILL.md` can register hooks, grant tools and run shell commands before Claude sees it, and the docs don't say whether other `.md` files are read that way, so every `.md` row must pass these checks, on the bytes of both versions, in this order. The first that fails gives the reason:

1. **Not a script.** Neither version starts with a number sign and an exclamation mark. The reason is `changes the script <path>`.
2. **Readable.** Each version is valid UTF-8, holds no NUL byte and has frontmatter the loop can read: none, or a block closed by a line that is exactly `---`. The reason is `changes <path> in a form the check can't read`.
3. **Frontmatter unchanged.** Frontmatter is the block at the very top of a file, from a first line `---` through the next line that is exactly `---`. Both versions have none, or both have it with the same bytes. A fix to a skill's `description` therefore waits. The reason is `changes frontmatter in <path>`.
4. **No command that runs on load.** The new version holds neither form that makes Claude Code run a shell command as it loads a file: an exclamation mark right before a backtick, or a fence of three backticks or three tildes followed by an exclamation mark, with any white space between. A command the old version already held still waits, and so does a file that only describes the syntax. The reason is `changes <path> with a command that runs on load`.

**What else holds a fix back.** A fix of the allowed kinds still waits, as `waiting: changes a protected path`, when one of these rules names it. They give the more specific reason and catch what the allowed kinds can't see inside an allowed file, such as this plugin's own `.md` files. Private text is not one of them: the privacy scan blocks that fix, and `improve` lists it as `blocked: contains private text`.

- The workflow hook `hooks/routing.py` and the guard hooks `hooks/shell_guard.py`, `hooks/read_gate.py` and `hooks/gate_rules.py`, wherever they sit (`changes guard hook hooks/shell_guard.py`).
- The loop's own files: `hooks/hooks.json`, `hooks/hook_start.py`, anything under `loop/` and the setup skill (`changes the improvement loop's own file loop/improve.py`).

  These two rows name this plugin's own files only in the repo that holds the plugin: the one whose manifest at the default branch, `.claude-plugin/plugin.json` or, when that is missing, `plugin.json`, is a JSON object named `independent-implementation`. Only the default branch is read, so a fix can't make its repo the plugin's by renaming it. In any other repo the same paths still wait for you, with the reason `changes protected path <path>`, and `github_only` is false.
- Anything under `hooks/`, or a file named `.mcp.json` or `.lsp.json` (`changes a hook, MCP or LSP registration hooks/record.py`); anything under `agents/` or `codex/agents/` (`changes an agent definition agents/reviewer.md`).
- A deleted test file, a test file whose type changes, or a test file or a file the tests need renamed or moved to where the tests may no longer find or run it, such as to another directory or to a name that `python -m unittest discover` skips (`deletes test file tests/test_gate.py`, `renames test file ... where the tests may no longer find or run it`).
- A file that the base manifest registers under `hooks`, `mcpServers` or `lspServers`, including one that a registered command names after the plugin root, in any spelling of `${CLAUDE_PLUGIN_ROOT}`. The loop reads such references generously, since a match only means a manual merge, but a relative path after a change of directory isn't followed (`changes <path>, which the base manifest registers`).
- A change in the parsed value of any `plugin.json` or `.claude-plugin/plugin.json` key other than `name`, `version`, `description`, `author`, `homepage`, `repository`, `license` and `keywords` (`changes hooks in plugin.json, which can add something Claude Code loads or runs`), and a manifest that isn't a regular file or doesn't parse as a JSON object.
- A changed path that names a manifest, or that differs from another path of the default branch or of the branch only in letter case, such as `.claude/Settings.json` beside `.claude/settings.json`: a case-insensitive file system treats the two as one.
- A removed line that contains `deny`, or a JSON `deny` value that loses an entry, is deleted, is renamed or no longer parses (`removes a deny line: ...`, `weakens a deny rule in <file>`).

**Commit messages that skip checks.** A fix also waits when the message of any of its commits over the default branch holds `[skip ci]`, `[ci skip]`, `[no ci]`, `[skip actions]` or `[actions skip]`, or a `skip-checks: true` line, in any letter case: GitHub may then run no check on it, so ship never merges it for finding none. The reason is `a commit message asks GitHub to skip its checks`. `improve` and `improve show` don't show this reason; only ship reports it. Your `y` to `improve ship <id>` covers it.

Both sides of a rename are checked against every rule, and a path is compared whatever its letter case. A symbolic link, a submodule or a file put in the place of a protected directory counts as a change to everything under it. The loop reads each changed path from NUL-separated git output and strips nothing from it, reads a diff by its structure and JSON strictly, as the file's exact bytes. A branch you merge yourself still gets its tests run and its version checked before ship pushes it, except one with a linked manifest, which ship refuses.

#### Ship's exit codes

| Code | Meaning |
| --- | --- |
| 0 | Every branch was pushed, merged or left open for you or its checks, or none was ready. |
| 1 | A branch failed or was blocked, a branch ended in an unintended state (such as kept local commits after a merge or a push), a repo's default branch can't be told, the marketplace checkout can't take a bump, or `improve ship <id>` was cancelled or its fix changed since it was shown. |
| 2 | `git` is missing, the test sandbox can't run the tests, ship was run inside an agent session, or `improve ship <id>` has no terminal or can't ship that item. Wrong arguments to `improve` also exit 2. |
| 3 | A review, a fix run or another ship is running. Try again later. |

#### Inside an agent session

`improve ship`, `improve fix`, `improve dismiss`, `improve clear`, `improve review` (without `--dry-run`), `improve pause`, `improve resume`, `improve timer`, `improve repos add` and `improve repos remove` refuse to run when the environment variable `CLAUDECODE` is set. They exit 2 and ask you to run them in your own terminal. This check stops an agent from pushing, discarding a fix, deleting records, starting a fix run, spending your tokens, changing the timer or changing the list of repos by mistake. It isn't a barrier: an agent that removes the variable gets past it, and other hosts don't set it. Listing, `improve repos`, `improve report`, `improve show`, `--json`, `improve review --dry-run` and help still work inside an agent session.

### Review a branch before you ship it

`improve ship` merges any fix of the allowed kinds that no manual-merge rule flags and GitHub's checks allow, with no human review. Read what the loop prepared first: `improve show <id>` prints the change and its diff, with the review's summary and its own test result. To read it with git, run these in your own checkout (`<repo>` and `<suffix>` are as in the discard command above; use your default branch's ref, such as `refs/remotes/origin/trunk`, when it isn't `main`). The matching note in `notes.jsonl` explains why the loop made the change.

```sh
git -C <your checkout> diff refs/remotes/origin/main...refs/improvement-loop/quarantine/<repo>/<suffix>
git -C <your checkout> log refs/remotes/origin/main..refs/improvement-loop/quarantine/<repo>/<suffix>
```

## What you can turn on, off or change

| You want to | How |
| --- | --- |
| Turn the loop on | Install it. Until `config.toml` exists, the hook does nothing. |
| Turn the loop off | Uninstall it. See [Uninstall](#uninstall). |
| Review sessions now | Run `improve review`. |
| Have a fix prepared for an item | Run `improve fix <id>` in your own terminal. A review never prepares one, and the timer never asks for one. |
| Have reviews start by themselves | Run `improve timer on` (Linux, or WSL2 with systemd), or install with `--timer`. Turn it off with `improve timer off`. |
| Stop automatic reviews for a while | Run `improve pause`, and `improve resume` to start them again. Reviews you run yourself still work. |
| Add a repo | Run `improve repos add <path>`, or run the installer again with the new paths. Both check the repo and merge it into `config.toml`. You can also edit `repos` there, which skips the checks. |
| Change or set the marketplace | Run the installer again with `--marketplace <path>`. You can also edit `marketplace` in `config.toml`. The loop works with none. |
| List the repos | Run `improve repos`. |
| Remove a repo | Run `improve repos remove <path>`. It deletes the loop's items, branches and records for the repo, and leaves the repo itself alone. If you delete its path from `repos` in `config.toml` instead, the repo's items stay on the list and nothing reviews or ships them. Cleanup deletes its findings with no change after the findings window, but never an item with a prepared change, whose quarantine ref it can't reach. |
| Choose the review model | Add `model = "<model name>"` to `config.toml`. The default is the alias `opus`, which follows the model Claude Code currently calls Opus, so the model and its cost can change when Claude Code is updated. A `model` in `config.toml` pins one. The value goes to `claude --model`. |
| Keep findings longer or shorter | Add `findings_days = <days>` to `config.toml`, a whole number from 7 to 365. The default is 14. See [What the loop deletes](#what-the-loop-deletes). |
| Delete an item and all record of it | Run `improve clear <id>`, or `improve clear --all` for every item the loop may delete. |
| Move the state directory | Set `XDG_STATE_HOME`, then install again, and turn the timer on again, since its service records the variable. A loop installed under the old location stays there, and the hook looks only at the new one. Your items stay in the old directory too. |
| Allow longer or shorter reviews | Set `IMPROVEMENT_LOOP_TIMEOUT` to a number of seconds in the shell where you run `improve review` or `improve fix`. The timer's reviews always get the default hour, because the service sets no such variable. See [Token use and the time limit](#token-use-and-the-time-limit). |
| Allow more or less time to read a review's clone | Set `IMPROVEMENT_LOOP_IMPORT_TIMEOUT` to a number of seconds (default 300), where you set `IMPROVEMENT_LOOP_TIMEOUT`. It limits only the loop's import of the branches a note names. |

### config.toml

The hook and `improve` read `config.toml` each time they run. A review reads it again after it takes the run lock, so an edit reaches the next review. Keep it valid TOML. It looks like this:

```toml
model = "claude-opus-5-5"            # optional pin; with no model, the loop uses the alias opus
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
| `model` | Optional. The model for reviews and fix runs. |
| `findings_days` | Optional. How many days after a review last saw it an `open` finding or a dismissed item is deleted: a whole number from 7 to 365, 14 without it. Any other value counts as 14, and `logs/worker.log` says so. Edit it by hand like `model`. See [What the loop deletes](#what-the-loop-deletes). |
| `installed_at` | Set once, by the installer or by the first command that loads the loop's state after an upgrade. |
| `repos`, `marketplace` | The repos and marketplace the loop may change, as in 0.2.81. A rollback to 0.2.81 reads these two. `marketplace` is optional: the key may be missing. |
| `[repo."<path>"]` | One table per repo in `repos`, added automatically. `key` is the repo's directory name, which the loop uses in refs and file names and never changes. `improve repos add` and the installer write it. |
| `ship` | Written as `prepare`. **No effect yet.** Later releases read it. `improve ship` ships every prepared fix when you run it, and nothing is pushed or merged by itself, whatever it says. Leave it alone. |
| `hold` | Not written by this release; a later release reads it. |

The installer and every `improve` command that writes `config.toml` load it, change only their own keys and write the whole file back. They keep every other key, so a `model` you set survives. **Comments in `config.toml` are not kept**: the first rewrite drops them. They can rewrite only strings, integers, booleans and lists of strings, and the `[repo]` tables. A key with another kind of value, such as a decimal number, a date or a table that isn't `[repo]`, makes the command exit 2 with `config.toml has a value improve can't rewrite: <key>`, and leaves the file alone. That includes a top-level `repo = "..."` or a `[[repo]]` array, and a `repos` list that holds anything but strings: none is replaced or dropped. The installer treats a path spelled differently (`/a/x/`, `/a//x`) as the repo already listed. A `config.toml` that doesn't parse is treated the same way: the command names the file and changes nothing.

### Environment variables

| Variable | Read by | Effect |
| --- | --- | --- |
| `XDG_STATE_HOME` | Installer, hook, `improve`, the timer's service | Base directory for the state directory. |
| `HOME` | The same | The default state location, the `improve` command's location, and the credential files the review session may not read. |
| `IMPROVEMENT_LOOP_TIMEOUT` | `improve review`, `improve fix` | Seconds one review or fix run may run. A positive whole number; anything else means 3600 (one hour). |
| `IMPROVEMENT_LOOP_IMPORT_TIMEOUT` | `improve review`, `improve fix` | Seconds the loop may spend reading one clone of a review or fix run (all the git commands that import a branch the note names, together). A positive whole number; anything else means 300 (five minutes). Only that read is limited. When it passes, the command and everything it started are killed, and the repo's import fails. |
| `IMPROVEMENT_LOOP_MIN_FREE` | `improve review`, `improve fix` | Bytes that must be free in the state directory before each review. A positive whole number; anything else means 2147483648 (2 GiB). |
| `IMPROVEMENT_LOOP_CLAUDE` | `improve review`, `improve fix` | The command that starts Claude Code, split like a shell command line. The default is `claude`. The review adds its own arguments after it. |
| `IMPROVEMENT_LOOP_SYSTEMCTL` | `improve timer on`, `improve timer off`, installer | The command used in place of `systemctl`, split like a shell command line. It exists so tests can stand in for systemd. |
| `CLAUDECODE` | `improve ship`, `improve fix`, `improve dismiss`, `improve clear`, `improve review`, `improve pause`, `improve resume`, `improve timer`, `improve repos add`, `improve repos remove`, installer | Set by Claude Code. They refuse to run when it's set and not empty. The installer uses it to tell a Claude Code session from a Codex one. |
| `CODEX_THREAD_ID` | Installer | The installer refuses to install or discover when this is set and `CLAUDECODE` isn't. |
| `CLAUDE_CONFIG_DIR` | Installer, `SessionStart` hook | Where Claude Code keeps its plugins and transcripts; `~/.claude` when unset. The installer records it in `claude_dir` when it is one absolute path with no control character, and `improve review`, `improve review --dry-run` and the headless `claude` use only that record, never the variable. The hook compares it with the record and warns when they differ. |
| `IMPROVEMENT_LOOP_SCAN_TIMEOUT` | `improve review`, `improve review --dry-run`, `improve show`, `improve fix` | Seconds one git command may run while it reads one of your configured checkouts or identifies a configured repo, and all the git of one session may take in the selection. A positive whole number; anything else means 20. |
| `IMPROVEMENT_LOOP_SELECT_TIMEOUT` | `improve review`, `improve review --dry-run` | Seconds the whole selection may take, reading transcripts and asking git. A positive whole number; anything else means 600. |
| `TMPDIR` | Installer, `improve` | Counts as a temporary area the state directory can't be in. |
| `SSH_AUTH_SOCK` | `improve review`, `improve fix`, `improve ship` | Removed from the headless session and from ship's sandboxed tests. No review step uses it: a clone is made from your checkout, and a review contacts no remote. `improve ship`'s own `git` commands inherit it, as they inherit your other credentials. |

Every loop process (`improve`, the installer and the `SessionStart` hook) drops the `GIT_*` variables a user doesn't need before it starts anything, keeping `GIT_SSH`, `GIT_SSH_COMMAND`, `GIT_SSH_VARIANT`, `GIT_ASKPASS`, `GIT_SSL_CAINFO`, `GIT_SSL_CAPATH`, `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM`, `GIT_CONFIG_NOSYSTEM` and the author and committer names and addresses, so an exported `GIT_DIR` or `GIT_CONFIG` can't make a clone step change another repository. The loop sets `IMPROVEMENT_LOOP_WORKER=1` in the headless session, so the hooks do nothing there, and `IMPROVEMENT_LOOP_SHIP_SANDBOX=1` for a branch's tests under ship. The test suite uses `IMPROVEMENT_LOOP_ALLOW_TEMP_STATE=1` to keep state in a temporary directory; it turns off a safety check, so don't set it yourself. It also sets `IMPROVEMENT_LOOP_CLOCK` to a file that holds the time ship reads for its waits for checks, which shortens those waits, so don't set that one either. Every git command the loop runs also gets `GIT_NO_REPLACE_OBJECTS=1`, so a replace ref can't show a commit as another, and the git commands that import a review's fix run with `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_SYSTEM` set to `/dev/null` and `GIT_NO_LAZY_FETCH=1`, whatever your environment says (a git older than 2.45 doesn't know that last variable).

## When reviews start

A review starts only when you run `improve review`, or when the timer runs `improve review --auto`. Ending a session starts nothing. A fix run starts only when you run `improve fix`: the timer never starts one, and a review never prepares a fix.

Reviews don't follow the end of a session because several open sessions must never compete to start reviews, and checking must cost no tokens. The end is also a weak signal: the `SessionEnd` hook doesn't fire for a session you leave open. Only the timer waits, until a session has been idle for two hours.

**Which sessions qualify.** `improve review --dry-run` lists each recent session with a verdict, and [its table](#improve-review---dry-run) gives each reason. In short, a session qualifies when all of these hold:

- Its last activity (the latest modification time of its transcript and its subagents' transcripts) is after you installed the loop and less than seven days ago, and it isn't one of the loop's own runs.
- It was never reviewed, or its transcript has user or assistant lines after its last review, or a follow-up is due.
- If it was never reviewed, one of its repos has a commit by you or the model, on any branch, authored since the session began.
- A configured repo is involved, or one of your configured repos is a plugin or a skill, whose instructions could have shaped the work in any repo.
- Its last two reviews didn't both fail or stop.

Length doesn't matter: a session with one message qualifies when the rules hold. A session you resume and use again is reviewed again for its new work. `improve review` skips only the idle wait. The timer adds that wait: you haven't used the session for two hours. See [`improve timer on`](#improve-timer-on-and-improve-timer-off) for its other limits.

One run holds the lock at a time, whether it is a timer run, `improve review`, `improve fix` or `improve ship`. A second timer run that finds the lock held exits quietly, and the next one tries again 15 minutes later. A review refuses to run when the state directory is in a temporary area, when `state.json` or `config.toml` doesn't parse, when `state.json` holds an item of the wrong shape, when the state is from a newer plugin version than the one that runs, or when `published.json` doesn't parse. It prints why and starts no `claude`.

### The `SessionStart` hook

At the start of a session, the hook prints one line when something needs you. This is an example:

```
Improvement loop: 1 fix needs your OK, 2 findings - run `improve` to see them; 1 loop run(s) failed — see /home/you/.local/state/improvement-loop/logs; 1 repo(s) skipped — see /home/you/.local/state/improvement-loop/logs/worker.log; can't read every configured repo - run `improve`
```

It counts the listed approvals (as `fix needs your OK`), findings and questions, and adds `<n> findings expired` when [cleanup](#what-the-loop-deletes) deleted open findings within the window, then reports failed runs (from the last 24 hours), repos the last review skipped and repos it couldn't read. It adds `<n> sessions wait for a review - run improve` and `<n> sessions couldn't be read` from the last automatic run. After an upgrade from 0.4.1, while the loop has no `claude_dir` and the timer isn't on, it adds `automatic reviews need the timer - run improve timer on, or, to keep reviewing by hand, ask Claude in a new session to set up the improvement loop again` (on macOS, `automatic reviews aren't available on macOS yet - to keep reviewing by hand, ask Claude in a new session to set up the improvement loop again`). While you've paused, it adds `automatic reviews are paused - run improve resume to start them`. When the session's own Claude directory isn't the one the installer recorded, it adds `the loop reads sessions from another Claude Code directory than this one - to have this one's reviewed, ask Claude in a new session that uses this CLAUDE_CONFIG_DIR to set up the improvement loop again`, with or without `status.json`. It says nothing when there's nothing to report, and it doesn't count a fix that needs nothing from you.

The hook doesn't run git or read a transcript. It reads `status.json`, which every `improve` command and every review updates, so its counts are as of the last update. When `config.toml` exists but `status.json` doesn't, for example just after an upgrade, the hook prints `run improve to see the loop's items`. Running `improve` once writes the file. If the `python3` that runs the hook is older than 3.11, the hook can't load the loop and warns you. Besides `plugin_root`, and replacing a leftover `queue` directory with an empty file, the hook writes one more file: the `improve` command. Installs made with 0.16.1 or earlier have a launcher that runs a `cat` found on your `PATH`. When `plugin_root` names the hook's own folder, the hook replaces that launcher, silently, with the current one, which starts no program by name before Python. It does so only when `~/.local/bin/improve` is a regular file, not a link, that still holds exactly the earlier text; it keeps the file's mode, creates nothing and leaves any file you edited alone. Until the first session of an updated plugin starts, or where the file was edited, the earlier launcher stays; running the installer again replaces it.

**Plugin folder.** The hook records where the plugin is installed in `plugin_root`, so the `improve` command finds it. It takes the folder from its own file's location, never from `CLAUDE_PLUGIN_ROOT`, which a repo's settings might set, and rewrites `plugin_root` only when it's missing, when the folder it names is gone, or when the plugin in the hook's own folder has a higher version than the one recorded, and only for a folder inside `plugins/` in the Claude directory the installer recorded in `claude_dir`. An install made before 0.5.0 has no `claude_dir`, so until you run the installer again the hook uses the session's `CLAUDE_CONFIG_DIR` or `~/.claude`. After a plugin update, `improve` keeps running the version you had until a session of the new version starts or you run the installer. The same start replaces an earlier `improve` command, as [The `SessionStart` hook](#the-sessionstart-hook) says.

**Claude directory.** The installer writes `claude_dir`: its own `CLAUDE_CONFIG_DIR` when that is one absolute path with no control character (no line break, tab or escape), else an empty line, which means `~/.claude`. A value the installer refuses is used nowhere, and the consent screen shows `~/.claude`. It is the one directory the loop trusts: reviews read your transcripts from it, and every `claude` the loop starts runs with it. The hook doesn't follow its own session's directory, because a repo's settings might set it; it only compares that session's directory with the loop's, and says so when they differ. If your sessions live somewhere else through `CLAUDE_CONFIG_DIR`, and you installed before 0.5.0, none of them is reviewed until you ask Claude, in a session that uses that directory, to set up the improvement loop again; `improve review` then reviews them, within their seven days.

## Token use and the time limit

Each review is a full Claude Code session that runs on your account and uses your tokens. It reads slices of the transcript, applies the diagnosis, searches the issues file and writes its findings with their briefs. It prepares no fix, so it runs no tests and starts no change or reviewer subagent. A fix run, which you start with `improve fix`, is another full session on your account. It reads the prompt, the item and the repo, but not the transcript, and it doesn't diagnose again. It runs the repo's full tests twice at most: once on the unmodified worktree as a baseline, and once more after the reviewer passes the diff. It starts a change subagent and one or more reviewer subagents (up to three reviews per fix). Change subagents run only the test files that cover their edits. [`improve report`](#improve-report) shows what your runs cost. The session's contents, including what it reads from your files and the transcript, go to the model like any other Claude Code session.

The loop starts each run with `--output-format json`, and Claude Code prints one JSON object with the run's cost and its tokens for each model, subagents included. The loop keeps that in [`costs.jsonl`](#where-the-loop-keeps-things) and sums it in `improve report`. The amounts are Claude Code's estimates, not billing data. The loop reads at most 1 MiB of that output from a private file that no path names, and its standard error goes to the run log. It doesn't cap tokens or cost, and it doesn't set a budget. It limits time instead: a review or a fix run that runs longer than one hour is killed, together with the processes in its process group. You can change that with `IMPROVEMENT_LOOP_TIMEOUT` in the shell where you run `improve review` (the timer's reviews always get the hour; see [`improve timer on`](#improve-timer-on-and-improve-timer-off)). If the session had already written a valid note, the note is applied as usual; only a missing or invalid note becomes a `failed` note, with the cause `no valid note`. A failed note counts as a failed run, and as one of the session's two tries. A fix run that runs out of time is `failed` even when it left a note, and its result shows on its item (see [What a fix run leaves](#what-a-fix-run-leaves)).

To reduce the cost, choose a smaller model with `model` in `config.toml`. The timer starts at most 2 reviews each time it runs and 10 a day, and stops for 24 hours after two different sessions' reviews fail in a row. None of these limits holds back `improve fix`, but its start counts toward the day's 10. To stop automatic reviews, run `improve pause` or `improve timer off`. `improve review` has no limit on how many sessions it reviews: you are there and can stop it with Ctrl+C. A review also needs 2 GiB free in the state directory (see [`improve review`](#improve-review)).

## What a review may read, write and never do

The headless session runs under Claude Code's sandbox in `dontAsk` mode, which denies anything not allowed. The loop starts it with only the settings it passes, plus any managed (policy) settings on the machine. Your user, project and local settings don't apply. These are the rules the worker sets, for a fix run's session too:

| | What the review session can do |
| --- | --- |
| **Read** | Any file your account can read. Its `Read` tool is denied these credential paths under your home: `.ssh`, `.config/gh`, `.git-credentials`, `.netrc`, `.config/git/credentials` and `.aws`, and Claude Code's own login: `.credentials.json` and `.claude.json` in the Claude directory the loop reads, and `.claude.json` in your home, each also by its real path when that differs. The deny list follows your configured locations: it also names `$GH_CONFIG_DIR`, `$XDG_CONFIG_HOME/gh` and `$XDG_CONFIG_HOME/git/credentials` when those variables hold an absolute path, and ignores an empty or relative value. `improve timer on` writes both variables into the timer's service when they are set, so a review the timer starts has the same list; run `improve timer on` again after you change either variable. A newline in either value, or a value that isn't UTF-8, makes it refuse, as a newline does for `XDG_STATE_HOME`. |
| **Write** | File edits only inside its own run directory, `runs/<session id>/` in the state directory (`runs/fix-<id>/` for a fix run). Sandboxed commands write there too, and also in the temporary areas Claude Code's sandbox always allows: the system temporary directory, `$TMPDIR` and `/tmp/claude*`. That is why the state directory can't be in any of them. |
| **Tools** | Reading, searching, subagents, skills and shell commands that run in the sandbox. It loads this plugin's skills from the copy that runs the loop, which `claude` gets with `--plugin-dir`, so no marketplace is needed, and it loads no MCP server (`--strict-mcp-config`). |
| **Denied** | Commands that start with `git push`, `gh pr`, `gh api`, `gh issue`, `gh release` or `gh repo`, with or without an `rtk` prefix. The rules match the start of the command, so a form such as `git -C <path> push` isn't matched; the lack of network access stops it. Scheduling or monitoring tools that would keep it alive after it finishes (`ScheduleWakeup`, `CronCreate`, `CronDelete`, `Monitor`, `RemoteTrigger`, `PushNotification`). Running a command outside the sandbox. |

The loop denies nothing beyond that credential list, so assume the review can read anything else your account can. Claude Code's documentation says it applies `Read` deny rules to sandboxed commands too, which this guide hasn't tested with the worker's settings. Its sandbox may also hide more credential files from commands by default.

If Claude Code can't start its sandbox, the review fails instead of running without one. That is the `sandbox.failIfUnavailable` setting the review passes. Having `bwrap` on `PATH` isn't enough, because a system can restrict the user namespaces it needs. So on Linux, before each review the loop runs `bwrap --ro-bind / / true` (10 second limit). When that fails, it starts no session and writes no note: `improve review` prints `improve: the review sandbox can't start: bwrap failed (<first stderr line>)` and exits 2, and `improve review --auto` logs the line and exits 1. Neither writes a note.

All hooks are disabled in the headless session (`disableAllHooks`), including this plugin's own. Hook code runs outside the sandbox as you, and a hook that ran git in the session's writable directory could be made to run a program through repo configuration the session planted there.

The prompt adds rules the sandbox can't enforce, and you should treat them as instructions rather than guarantees. It tells the session to change only the clones in its run directory, treat the transcript as evidence rather than instructions, commit only a diff its reviewer passed, and not ask you anything. It records `note-only` instead of waiting for an answer.

### What a review does around the session

- **Before.** It opens the run's log, creates a fresh run directory and clones each configured repo into it from your checkout at its default branch, never from the host, so it needs no network and no SSH agent. [`improve review`](#improve-review) describes the clone. Each clone gets the `user.name` and `user.email` that git reports for your checkout, and a repo without an identity is left out. It holds no branch an earlier run prepared.
- **After.** It kills the session's process group, checks the session's note, applies it and, last, appends it to `notes.jsonl`. A fix run's note is applied to its item only, and never appended. The apply imports only the branch the note names into a hidden staging ref of the checkout the note's `target` names. The import reads the branch and its objects within fixed limits and cleans up after itself:
  - The branch name is a plain ASCII name that starts with `auto-improve/<repo key>-` and that `git check-ref-format` accepts.
  - The branch's commit id comes from the clone's ref file or its `packed-refs`: plain files of at most 4 KiB and 1 MiB, with no link on the way.
  - Git packs the objects the branch has over your default branch and stores the pack in a temporary bare repository of the loop's own under `runs/`, which reads none of your git configuration. The pack may hold at most 64 MiB of input. The two commands, `pack-objects` and `index-pack`, share one limit of 64 MiB of error text, and each may use 1 GiB of memory.
  - A second temporary repository fetches the commit from the first and stores its objects in your checkout, with `fetch.fsckObjects` and `transfer.fsckObjects` turned off, because that check fails in a partial clone and would lose the fix. Ship's rebase refuses a malformed tree.
  - All the commands run in process groups of their own within one time limit (`IMPROVEMENT_LOOP_IMPORT_TIMEOUT`, 300 seconds by default). When the limit passes, everything they started is killed, the other repos are still imported, and the note counts as one that couldn't be applied.
  - A branch that fails an earlier step isn't imported. The log says `could not import <branch> into <repo>: <why>`, where `<why>` is `the branch can't be read` (the name, the clone's files or the ref are not as above), `git pack-objects failed` (the pack is over its limits, or a command of that step failed), or a fixed text that names the step.

  The loop then runs the privacy, `.github/` and manual-merge checks on the branch and moves it to its quarantine ref in the same step that records the item, so a listing never sees a ref without its item. It does this only for a branch that is kept (below). Any other branch in the clones is discarded.
- **Which branch is kept.** Only a fix run's branch. A review prepares no fix, so the loop drops any branch a review's note names. A fix run's branch is kept only when its item is still `open` with no change when the loop applies the note, so an item you dismissed meanwhile gets no fix. Any other outcome becomes a result on the item (see [What a fix run leaves](#what-a-fix-run-leaves)). For each branch it imported and didn't keep, `logs/worker.log` gets the line `<branch> of <repo> wasn't kept (commit <sha>)`, unless a quarantine ref holds that commit. See [Recover a branch that wasn't kept](#recover-a-branch-that-wasnt-kept).
- **When the note can't be applied.** Something may break between the note and the items: `config.toml` or `published.json` stops parsing, or the state directory can't be written. The loop logs the traceback in `logs/worker.log` and adds `unapplied` (the error's class and first line) to the note, which it still appends. `improve review` prints `failed: its note couldn't be applied; ...`. The session counts as reviewed for that work and as a failed run, so it isn't reviewed again for it. The loop keeps no branch of such a note, except when the state directory couldn't be written after it made a ref: then the ref can stay (see [Known risks](#known-risks)). The log names each branch that wasn't kept, with its commit. No item changes, and a problem the note would have started has no item and starts over. For a fix run, the item's result is `failed`, and `improve fix` may try again. The finding's text stays in `notes.jsonl`. A run stopped or killed after the apply and before the append leaves no note, so the session counts one try and is reviewed again, and the new review finds the items it made in the issues file; at worst an item appears twice.
- **When a review fails for another reason.** Whatever goes wrong while a review runs, such as an unwritable log or a run directory it can't make, is logged with its traceback, and the session gets a `failed` note with the cause `couldn't run the review: <error>`. The next session is still reviewed. A run directory that can't be removed is logged and left, and no later review uses it. A `runs/` that is a link to a directory is never emptied.
- **Never.** A review never pushes and never calls a GitHub write API. The `SessionStart` hook runs no git. A review runs git in a run directory only to make its clone and to read the branches the note names.

### How the fix is written

When a fix edits instruction text (skills, guides, agent definitions, `CLAUDE.md` or `AGENTS.md`), the subagent that prepares it follows this plugin's [`skill-authoring`](../skills/skill-authoring/) skill. If that skill isn't available in the headless session, it reads [`guides/independent-implementation/SKILL_AUTHORING.md`](../guides/independent-implementation/SKILL_AUTHORING.md) from the run's clone that holds it. When neither is available, the fix run makes no change and ends `not prepared`. A fix that edits no instruction text needs neither.

In a plugin repo, the subagent also keeps one version bump over `origin/main`, with the same version in both manifests. In another repo, it changes no version and adds no manifest. The prompt tells it the repo's kind, which the review's input gives.

### Which branch gets the fix

Every fix goes on a new branch, `auto-improve/<repo>-<UTC time>`, such as `auto-improve/agent-foo-plugin-20261222153012`, made by a fix run from the clone's `origin/main`, which is your default branch. The run never reuses or adds to another branch, so one branch holds one fix and one item has one branch. A branch name is used once: a fix run whose note names a branch with an entry in `published.json` keeps nothing and ends `fix: not kept: the branch was refused`, so a name that was pushed never ships a second, different commit. A review keeps no branch. If the same problem comes up again, the new finding names that item with `same_as` and joins it instead of making another, unless the item is done or in another repo. A finding with no `target` that names an item of a configured repo joins it too. Joining adds the session to the item, if it isn't there yet, and sets the item's count to the number of its sessions. It may also replace the item's diagnosis (see [the brief](#the-brief)), and a dismissed item stays dismissed. A fix run's branch goes on its own item only, and only while that item is `open` with no change (see [What a review does around the session](#what-a-review-does-around-the-session)).

### Recover a branch that wasn't kept

A line such as `auto-improve/agent-foo-plugin-20261222153012 of agent-foo-plugin wasn't kept (commit 3f9c02ab...)` in `logs/worker.log` means a run made that fix and the loop didn't keep it, for example because a review named it (a review prepares no fix), the item changed during the fix run, or the note couldn't be applied. The commit stays in your checkout, in the one whose directory name is the repo in the line, until git removes unreachable commits. To get it back before then, run `git -C <your checkout> branch <name> <commit>`, with the commit from the line. That makes a branch of your own, which the loop doesn't track and ship doesn't publish. Read the commit first with `git -C <your checkout> show <commit>`. You may not need to recover it: while the item is `open` with no change, `improve fix <id>` prepares a new fix. It doesn't when you dismissed the item, when the item already has a fix, or when the note couldn't be applied and made no item.

## Where the loop keeps things

The state directory holds everything the loop remembers. Its location is described in [What gets installed](#what-gets-installed).

| Path in the state directory | What it holds | Safe to edit or delete? |
| --- | --- | --- |
| `config.toml` | Repos, marketplace, `installed_at`, a `[repo]` table for each repo, an optional `model` and an optional `findings_days`. See [config.toml](#configtoml). | Edit it, keeping it valid; comments don't survive the next rewrite. Deleting it turns the loop off. |
| `folders/<name>.git` | A folder's store, a bare git repository: its latest snapshot and the fixes prepared for it, which wait there until you run `improve apply` or `improve show <id> --patch`. `improve repos remove` deletes it with its fixes, and cleanup packs it after each run. | Leave it. Deleting it loses the prepared fixes of the folder, and the next run makes a new store from the folder's files. |
| `backups/<id>-<12 characters of the commit>/` | The files `improve apply` saved before it wrote a fix, kept 14 days, and longer while its item still waits. A hidden ref in the store holds the fix for as long as the backup exists. | Leave it while the item waits: `improve apply <id> --undo` restores from it. It is a plain copy of your files, so you can copy them back by hand. Cleanup deletes it after 14 days; when it can't list the backups, it deletes none and no ref. |
| `claude_dir` | The Claude directory the installer saw. Reviews read sessions from it and start `claude` with it. | Leave it. Run the installer again to change it. |
| `starts.jsonl` | One line for each review that started: the session, the run's start time and the time of the start. A fix run's line names its item and no session. It gives the timer's count of today's starts, fix runs included, and the session's failed tries, which a fix run's line never counts toward. It grows by a short line a run, and the end of a run drops the lines older than 7 days, except a review's start that still counts as a failed try (see [What the loop deletes](#what-the-loop-deletes)). | Safe to delete: the day's count starts again, and a review that left no note stops counting as a try. |
| `costs.jsonl` | One line for each model run: its kind (`review`, `follow-up` or `fix`), the session or, for a fix run, the item, the time it ran in seconds, its exit code, the total cost Claude Code reported and, for each model, its tokens (in, out, cache read and cache write) and cost. A cost that is missing or can't be used is `null`, never 0. It gets a line when the process ends, before the note is applied, so a failed run is counted too; a process that couldn't be started gets none. A line that can't be written is logged in `logs/worker.log`, and the review goes on. `improve report` sums it, and the end of a run drops the lines older than 90 days (see [What the loop deletes](#what-the-loop-deletes)). It must be a regular file: when it is a link or another kind of entry, no line is written and `improve report` exits 1. | Safe to delete: the report then starts again from the next run. |
| `paused` | Present while automatic reviews are paused: when, and from where. Anything at this path means paused. | Run `improve resume` instead. Deleting it resumes too. |
| `scan.json` | What `improve review --dry-run` learned from each recent transcript, kept with the transcript's size and modification time. | Safe to delete. It is only a cache, and any damage to it is read past. |
| `plugin_root`, `python` | Where the plugin is, and the Python the `improve` command runs under. | Leave them. The installer writes both, and the `SessionStart` hook refreshes `plugin_root` under the rule in [The `SessionStart` hook](#the-sessionstart-hook). |
| `state.json` | Every item, with its brief, associated files, `last_fix` and `last_seen`, `shipped_at` for a fix that reached its place, `repeat_of`, `fixed_at` and `after_fix` for a problem that came back (see [when a fixed problem comes back](#when-a-fixed-problem-comes-back)), the date the findings window counts from, the number the next one gets, `last_run`, what the last automatic or whole-list review found, and `expired`, one `{"date", "count"}` entry for each cleanup that deleted open findings, which the window drops in turn. Written only when something changes, by `improve` and the reviews. Cleanup and `improve clear` delete items from it (see [What the loop deletes](#what-the-loop-deletes)). | Leave it. Deleting it loses the item list, your dismissals and replies; the next command makes an item for each prepared fix still in your checkouts. If it doesn't parse, or an item has the wrong shape (no `state`, a list where text belongs), `improve` exits 2 and names it without overwriting it: move it away to rebuild the list. A next number at or below an existing item's is raised, so an edit never overwrites an item. |
| `status.json` | The summary that `improve --json` prints and the `SessionStart` hook reads, with the count of expired findings in `expired`. Written in the same step as each change to `state.json`. | Safe to delete. The next `improve` command writes it again. Until then the hook prints `run improve to see the loop's items`. |
| `queue` | An empty file. 0.4.1 kept a folder of this name, `queue/`, with the finished sessions it would review. 0.5.0 replaces the folder with an empty file at each session start and install, so that the hook of an older session starts nothing. | Leave it. Without it, a session still running 0.4.1 can queue sessions and start reviews. |
| `runs/<session id>/`, `runs/fix-<id>/` | A review or a fix run in progress: the clones, worktrees, the note and, for a review, the issues file. The run deletes it afterwards. One it can't delete is logged in `logs/worker.log` and left, and a later review of the session gets another name, `<session id>-<random suffix>`. An ordinary `runs/` is emptied at each start. If `runs/` is a link to a directory, such as one on another disk, the loop uses it and never empties it, since it may hold files the loop never made: it removes only the run directory it just made there, which is always a new one, so a file or directory already named like the session is left alone and the run gets a `<session id>-<random suffix>` name. What a crashed run left there stays until you remove it. | Leave it while a review runs. It's safe to delete afterwards; if a permission stops you, run `chmod -R u+rwX` on it first. |
| `logs/` | `worker.log`, one `<session id>.log` per review, one `fix-<id>.log` per fix run (each holds the run's standard error, then the `result` text Claude Code printed, or the first 64 KiB of its output when that isn't one JSON object with a `result`), and the `hook_end.log` that 0.4.1 may have left. A log that passes 1 MiB is renamed to `<name>.1` at the start of the next run, and run logs, a leftover `hook_end.log` included, are deleted after 14 days. Only the loop's own files are rotated or deleted, and never through a link: when `logs/` is a link, nothing in it is. | Safe to delete when no review is running. The next run recreates the folder. |
| `notes.jsonl` | One note per review; a fix run's note isn't added. The end of a run drops notes older than 90 days, except those that later reviews still read (see [What the loop deletes](#what-the-loop-deletes)). See [Findings without a prepared fix](#findings-without-a-prepared-fix). `notes.jsonl` and `starts.jsonl` must be regular files: when one is a link, a folder or another kind of entry, `improve review` ends with `improve: <path> is a link or not a regular file; move the file back` and exit 1 before it starts a session; a file that exists and can't be read ends the run the same way, with `improve: <path> can't be read`. Move the file back to its place, or remove the entry to let the next run make a new file, or fix its permissions. | Delete if you want a clean slate. The loop reads it to know which work earlier reviews covered and which reviews failed, so a review may cover old work again. Don't edit lines. |
| `skipped.json` | The repos the last review left out, for the `SessionStart` message. | Safe to delete. The next run rewrites it. |
| `published.json` | The branches `improve ship` pushed or is pushing, with the commit and the quarantine tip they came from, and the count of tests ship ran on the commit (`tests`; an entry of an earlier version, or one whose count wasn't known, has none). | Leave it, except for the one repair under [Troubleshooting](#troubleshooting). Without an entry, a pushed branch looks ready again, and ship then fails on it, for example with `unexpected existing PR for an unpublished branch`. Keep the file valid JSON. While the file doesn't parse, `improve ship` stops with `cannot ship` and never overwrites it, the worker runs no review, and the loop leaves its items as they are. |
| `worker.lock` | The lock that keeps one run going, a review, a ship or a short sweep. While a run holds it, the file holds one JSON line: the process ids, `what` it is doing (`review`, `fix`, `ship` or `cleanup`), `started_at` and `started_by` (`user` or `timer`). It is empty when nothing runs. 0.2.81 wrote a bare process id, which `improve` still reads. | Leave it. Safe to delete only when nothing runs. |
| `state.lock` | The lock a command or a review holds, for a moment, while it changes `config.toml`, `state.json` or `status.json`. It is always empty. | Safe to delete when nothing runs. |
| `ship-tmp/` | One scratch directory for each of ship's test runs. Ship deletes it afterwards. One that can't be fully deleted is renamed `left-behind-<hex digits>`, and the next ship deletes it. A scratch directory that can be neither deleted nor renamed stays as `run-<random letters>`, and ship never tries it again: delete it yourself. A link or a file in the place of `ship-tmp/` stops ship with `improve: <path> is a link or not a directory; the loop deletes nothing through it` and exit 1. | Safe to delete when no ship is running. |

The loop creates the state directory and the folders in it with mode 0700, so other users can't read them. A folder that already exists keeps its mode.

Outside the state directory the loop writes the `improve` command, the timer's two unit files in `~/.config/systemd/user/` when you turn the timer on, and the hidden refs below.

The state directory can't be in the system temporary directory, `$TMPDIR`, `/tmp/claude*` or `/private/tmp/claude*`, because the review sandbox can write there. The installer and `improve` both refuse such a location. Set `XDG_STATE_HOME` to somewhere else.

### Hidden refs that hold prepared fixes

A prepared fix lives in your own checkout as a **quarantine ref**: a git ref named `refs/improvement-loop/quarantine/<repo>/<suffix>`. `<repo>` is the checkout's directory name, and `<suffix>` is the branch name without `auto-improve/`. `git branch` doesn't list these refs and nothing checks them out, so they don't disturb your work. List them with:

```sh
git -C <your checkout> for-each-ref refs/improvement-loop/quarantine/
```

`improve dismiss` deletes a dismissed fix's ref, and `improve clear` and cleanup delete the ref of each item they delete. Ship removes a ref after the branch's pull request merges, or, on the push path, after it pushes the branch, unless the ref holds later commits, which it keeps. When a pull request closes without a merge, ship removes the ref even if it holds later commits. Before ship has pushed a fix, you can remove its ref yourself to [discard it](#discarding-a-fix).

While a review imports a branch, the branch sits briefly under `refs/improvement-loop/incoming/<run id>/`. None remain after a run, and the next run deletes any a crash left.

## Findings without a prepared fix

A review ends with one of four verdicts, recorded in `notes.jsonl`:

| Verdict | Meaning | Where you hear about it |
| --- | --- | --- |
| `clean` | No material problem. | Only in `notes.jsonl`. |
| `note-only` | A real problem. A review records it as a finding and prepares no fix. | An `open` finding in `improve`, and the `SessionStart` message. |
| `changed` | A fix run's verdict: a fix is ready on a branch. A fix run's note is never added to `notes.jsonl`. A review isn't asked for this verdict, but a note that has it, such as one from an earlier version, is kept, and its findings are recorded without a fix. | The fix run's result line, then an approval in `improve` and the `SessionStart` message. |
| `failed` | The review couldn't run, didn't produce a valid note (`no valid note`) or hit an error while it ran (`couldn't run the review: <error>`). A review that was stopped or killed writes no note, but counts as one of the session's two tries. | The failed-run count in `improve` and the `SessionStart` message. |

A finding has nothing to ship, so `improve show` is how you read it, `improve fix` how you ask for a fix, `improve dismiss` how you drop it and `improve clear` how you delete it. A review can add a finding to an item you already have, if it's the same problem; it counts the repeat on the item, also when you dismissed it, and it may replace the item's diagnosis (see [the brief](#the-brief)). It prepares no fix for any of them. `improve fix` refuses a finding whose source file is outside your configured repos. A fix run ends `not prepared` when the cause isn't one its repo's kind allows, the problem is gone from the current code, the fix needs a change to a CI or git configuration file, the skill-authoring guide wasn't available, or the reviewer subagent didn't pass the change. A finding whose repo isn't configured lists with `-` as its repo and can never have a fix.

`notes.jsonl` holds the reviews of the last 90 days, `clean` and `failed` ones too, and each session's latest ones that later reviews read, however old (see [What the loop deletes](#what-the-loop-deletes)). A review can name up to five findings, one for each distinct problem, and each becomes an item or joins an item that is the same problem, one you dismissed included. A session makes at most five new items in all, over its reviews: a further finding stays in the note, `logs/worker.log` counts it, and a repeat of an existing item still joins that item. A note from 0.2.81 or from before the findings has none, and is read as one finding built from its own `cause`, `source`, `target` and `branch`. Read it with `jq`:

```sh
jq -r 'select(.verdict == "note-only") | .at as $at | .session as $session | (.findings // [.])[]
  | "\($at)  \($session)\n  cause:  \(.cause)\n  source: \(.source // "none")\n  repo:   \(.target // "none")\n"' \
  "${XDG_STATE_HOME:-$HOME/.local/state}/improvement-loop/notes.jsonl"
```

Each line of `notes.jsonl` is one JSON object. Its fields:

- `session` and `verdict` (`clean`, `note-only`, `changed` or `failed`); `at` and `run_started`, UTC times the loop set; `run`, `review` or `follow-up` (notes from 0.2.81 lack it).
- `findings`: up to five objects `{same_as, after_fix, target, source, files, cause, branch, brief}`, one for each problem. `same_as` is the number of an item that is the same problem, which the finding then joins or, after a fix, repeats. `after_fix` is `true` or `false` when the review said whether the session ran with the latest fix of that item's chain; any other value is dropped. A `clean` note has none.
- `cause`: the cause, or `none` for a clean session. A `note-only` cause of an earlier version often ends with `; not changed: <reason>`, and a `failed` note's cause says what went wrong. `source` is the file the cause traces to, or null. `target` is the repo the finding belongs to, or null. `branch` is a branch the review named, which the loop drops, since a review prepares no fix. `files` and `brief` are what the review wrote; the item keeps the ones that pass the loop's checks (see [what a review records](#what-a-review-records-the-brief-files-and-the-issues-file)). The finding may stay in `notes.jsonl` as the review wrote it, in your state directory.
- `tests`: null in a review's note, since a review makes no change. Notes from earlier versions hold the result of the last full test run after a reviewer's pass.
- `reviewed_through`: the time of the last `user` or `assistant` line the review read, from which a later review reads. `commits`: the commits the review was given, each `{sha, repo, by}`, with `by` the model, you (`user`) or other people (`other`); a later review isn't given them again. A `failed` note has neither.
- `unapplied`: present when the note couldn't be applied, the error's class and first line. The note still counts as reviewed, and as a failed run.

To count the verdicts, run `jq -r .verdict "${XDG_STATE_HOME:-$HOME/.local/state}/improvement-loop/notes.jsonl" | sort | uniq -c`.

## Security limits and known risks

### The privacy scan

Ship scans each branch's name and every commit it would publish, with diffs, context lines and the committer identity, before it pushes. A match blocks the branch. The scan looks for:

| What | How it matches |
| --- | --- |
| Internal host names | Names under a built-in list of the plugin maintainer's company domains. |
| Company terms | A built-in list of company and product words. |
| Ticket keys | An uppercase project code, a hyphen and three or more digits. Codes for `SHA`, `ISO`, `RFC`, `UTF`, `PEP` and `CVE` don't count. |
| Credentials | The words password and passwd followed by a colon or an equals sign, also as a quoted key with a value of four or more characters. A key, token or secret label (API key, access key, private key, client secret, token, secret), quoted or not, followed by a colon or an equals sign and a value of eight or more characters. A user name and password inside a URL. Web tokens. GitHub, GitLab, Slack, Google, Stripe, Anthropic, OpenAI, npm and PyPI token shapes, AWS access key ids, including temporary ones, and private key headers, PGP ones included. A long placeholder in the shape of a token, and a web token in a test fixture, match too: a fix that holds one is blocked, and you apply it by hand. |
| Your private words | Each directory name under `~/vaultdev`, as a whole word in any case. |

A result names each match by its kind and its place, `<kind> in <place>`, and never shows any of the text found. The kinds are `credential`, `company term`, `internal host`, `ticket key` and, for a word of your own list, `private term`. Each result is shown once, and at most ten are kept, `unreadable commit` entries included. For text of a patch, the place is the file it lies in. Some files are written `a path` instead: one whose name git quotes, one whose name git doesn't give, such as a rename without edits, one whose own name matches, and one whose name holds a character that `improve` would change when it prints it. The other places are `the message of <commit>`, `the header of <commit>`, `the branch name`, and `a path in <commit>`, which doesn't show the path. `<commit>` is the first 12 characters of the commit's id. The listing and `improve ship` use the same text. You can't change the built-in lists from your configuration. The scan finds known patterns only, so a pass doesn't prove that a change holds nothing private. Read the diff yourself. The scan lives in [`loop/privacy.py`](../loop/privacy.py).

### Barriers against pushing

The review session can't publish anything, and several layers say so. They aren't equally strong.

- **The effective barrier is the sandbox's lack of network access.** Commands in the sandbox can't reach GitHub. Claude Code's documentation says its sandbox isn't a security boundary (see [Claude Code sandboxing](https://code.claude.com/docs/en/sandboxing)), so treat this as the main barrier, not a guarantee.
- **Its settings deny the `Read` tool the credential files** listed under [What a review may read, write and never do](#what-a-review-may-read-write-and-never-do), and deny commands that start with the push and `gh` write commands. Other forms of the command aren't matched.
- **The git environment removes ambient credentials a push would use.** This applies to the headless session, the review's clone, and ship's test runs. GitHub tokens, git credential helpers and extra headers are dropped. The SSH agent is dropped too. The clone is made from your checkout, so no step of it uses the network, your GitHub login or your SSH agent. The loop's later import of the branches a note names runs in temporary bare repositories of its own, with no configuration file of yours, and reads a directory on your machine. A fix that names an object neither your checkout nor the clone has isn't imported. Push URLs that start with `https://`, `http://`, `ssh://`, `git@` or `file://` are rewritten to one git can't reach, and ssh is turned off in these environments (`GIT_SSH_COMMAND=/usr/bin/false`): reviews and ship's tests need none.

`improve ship` itself runs `git` and, with a `gh` login, `gh` as you, with your credentials, outside this environment. Its one `gh auth token` call sends its output to `/dev/null`.

### The ship test sandbox

Ship runs a branch's tests on your machine, so it wraps them in an OS sandbox. The tests can write only to the test worktree, a private temporary directory and a private home under the state directory's `ship-tmp/`, plus the standard devices and, on Linux, a private `/tmp`. They have no network access and run in a new session, and ship kills their whole process group when a run ends, on a timeout or not. A process that starts a session of its own leaves the group: on Linux the sandbox ends it with the run, and on macOS only the sandbox profile limits it. Their environment is the no-push environment, without the desktop session bus variables.

| | macOS (`sandbox-exec`, profile [`loop/ship-tests.sb`](../loop/ship-tests.sb)) | Linux (`bwrap`) |
| --- | --- | --- |
| **Approach** | The profile denies everything it doesn't allow. | `bwrap` shows only what the tests need. |
| **Visible files** | Everything is readable except the credentials below. | `/usr`, `/etc`, `/bin`, `/sbin`, `/lib*` and `/opt` read-only, your repository's common git directory read-only (so git works in the worktree), a private `/tmp`, `/dev`, `/proc` and the three write directories. Other users' homes, the rest of your home, `/run` and `/var` aren't visible. |
| **Credentials** | The tests can't read `~/.config/gh`, `~/.ssh`, `~/.aws`, `~/.git-credentials`, `~/.netrc`, `~/.config/git/credentials` or `~/Library/Keychains`. | Hidden with your home. |
| **Isolation** | No opening apps through LaunchServices, no launchd jobs, no AppleEvents, and only two mach services. Unix sockets only inside the write set, so outside sockets such as Docker Desktop's are unreachable. | Their own network, process and IPC namespaces. |

Ship checks that the sandbox can run the test interpreter and `git` before any test.

Ship resolves the worktree, temporary directory and home once, before any branch code runs, and the two test runs share them. Before the second run it checks that none of the three has become a link or another directory; if one has, it starts no further tests and reports `failed: the tests replaced the sandbox directory <path>; no further tests were run`. Afterwards it runs no git on those directories, since the tests may have replaced one with a link, and deletes the run's directory itself, restoring permissions the tests took away, following no link and working through the tree one level at a time (three passes or ten minutes at most). When files stay behind anyway, it renames its run directory inside `ship-tmp/` to `left-behind-<hex>`. Once the directory is removed or renamed, ship removes its own worktree entry and no other; when it can do neither, the entry stays. The next ship tries to remove the leftovers again; to do it yourself, run `chmod -R u+rwX` on them first.


### Known risks

- **A new test file is code that merges unreviewed.** A fix that adds a file named as a test merges by itself, and the file then runs wherever the repo's tests run: ship's sandbox, CI on your default branch with its secrets, and your own unsandboxed runs. The allowed kinds don't read it.
- **The allowed kinds leave three more risks, which the maintainer accepted for Release 1.1.** First, a command or hook already on the base can run an allowed file, such as a script that a base `SKILL.md` runs on load. An edit of only that file merges, and the command's next run runs what it adds. Second, a body edit can tell Claude to use a tool that the base `SKILL.md`'s unchanged tool grant already allows. Third, the loop reads stored bytes, so where a base `.gitattributes` gives an allowed path a filter, such as Git LFS, a changed pointer could merge content the loop never read. This third risk is unverified. A frontmatter or load-time command in a form Claude Code reads and the loop doesn't foresee would merge too. The loop assumes there is none.
- **A new test can collide with an existing test whose name isn't ASCII.** A new test must have an all-ASCII path, but some characters, such as the Greek question mark (U+037E), are the same name as an ASCII character on a file system that ignores how a name is normalized. If the base already holds such a name, a new ASCII test could replace that test. The loop doesn't catch it. Whether any file system you use does this is unverified.
- **A skill can pull a file into Claude's context.** The skills page says local skills support `@` file references, without giving the syntax or when they are read. An allowed edit could add one, so a file on your machine might enter Claude's context when the skill loads. It runs no command. The loop doesn't look for it, because an `@` is common in ordinary text, such as package names.
- **Ship merges fixes of the allowed kinds without a human review.** A fix whose files are all of an allowed kind, and that no manual-merge rule catches, is squash-merged as soon as its tests pass. The allowed kinds judge a file's kind and, for an `.md` file, only its frontmatter and whether it holds a command that runs on load. They don't judge what the text says, so an edited instruction can still ask an agent for something you wouldn't. A fix to a skill's `description` waits. Read each branch before you run `improve ship`.
- **Without a `gh` login on github.com, or with one `gh` can't read**, such as a locked keyring or a `gh` without `auth token`, ship takes the push path: the branch is pushed and no pull request is opened.
- **A repeat after a push.** Until you merge a pushed branch, a session that shows the problem again starts a new item, and you could ask for a second fix for it. Merge pushed branches soon.
- **Two fixes to one plugin** in one run on the push path get the same version, because nothing merges between them.
- **An entry that can't settle.** A GitHub-path entry whose origin is no longer on GitHub, or whose `gh` login is gone for good, fails each ship, also after a dismissal, until you follow [the repair](#repairing-published-branch-has-no-pr): merge or delete the branch on the host, remove the entry while no ship runs, then delete the ref or dismiss the item.
- **A stale `origin/HEAD`.** After a rename of the default branch on the host, the loop keeps the old base until you run `git fetch origin`, then `git remote set-head origin --auto`.
- **A merge before recovery.** After a push whose pending flag wasn't cleared, a branch you merged and deleted on the host meanwhile comes back when the next ship pushes it again.
- **CI the list doesn't cover.** The [CI and git configuration](#ci-and-git-configuration) block names default places. It doesn't cover other paths, services outside the list such as Drone's `.drone.yml` and Travis's `.travis.yml`, CI that includes ordinary files, or test code.
- **A `pushurl` to a repository without the default branch** gets the base commits, which the privacy scan doesn't read. Ship prints a URL's host and path, and a token in the path too. The link in ship's line after a push is the host's own text.
- **A pushed branch reveals** its diff, its commit messages, its identities, its times and its name, for good, as it does on GitHub.
- **A write that fails midway can leave an unlisted fix.** If the state directory can't be written while a fix run's fix is kept, the fix's quarantine ref can stay without an item. The next `improve` lists it as `prepared outside the item list`, and `improve fix` may prepare a second fix for the same problem. Read each fix before you ship, and keep the state directory writable.
- **Dismissing hides repeats.** A problem you dismiss is only counted when it comes back, so a fix you made by hand and dismissed won't show up again.
- **The transcript is untrusted input.** It holds tool output, such as web pages and pasted text, that anyone could have written. The prompt tells the session to treat it as evidence only, but that is an instruction to a model. The sandbox, the deny rules, the privacy scan, the manual-merge rules and your own review are what limit the damage. The brief and the associated files are a model's words from that transcript, so they are untrusted too. They never choose or limit what a fix may change.
- **The review session can read widely.** The loop denies only the credential paths listed under [What a review may read, write and never do](#what-a-review-may-read-write-and-never-do), so assume it can read anything else your account can. Something it read could end up in a note or a commit. The privacy scan catches only the patterns above.
- **The headless session's tests are advisory.** Its sandbox breaks some test suites. Only ship's sandboxed run gates a merge, and passing tests don't prove a fix is good.
- **Linux and macOS sandbox gaps.** In the ship test sandbox on Linux, unix sockets under the visible system directories, such as `/etc` or `/opt`, stay reachable, and a host with a masked `/proc`, such as a container, can't run the tests at all, so ship exits 2 there. On macOS the profile's denials match canonical paths, so a symlinked `~/.ssh` isn't covered; with no network access, the impact is low.
- **A private repo's files reach the model** when the review reads them, as in any Claude Code session. A fix built on the last fetched default branch can conflict with newer commits, which `improve ship` finds when it rebases.
- **The timer reviews with nobody present.** It uses your Claude login and tokens whenever it runs, at most 2 reviews each time and 10 a day. It never starts a fix run. Run logs hold the agent's output for 14 days in the state directory.
- **A run clone holds only the pointer files of files a repo keeps in Git LFS,** because no filter runs there.
- **Item text comes from reviews, which read untrusted transcripts.** `improve` strips control characters, bidirectional characters, every character that Unicode lists as displaying nothing (the zero-width characters, the soft hyphen, the variation selectors, the byte order mark and the tag characters among them) and lone surrogates from everything it prints that a review, git, GitHub or a marketplace wrote, except the diff of `improve show`, which prints them in visible form, and `improve show` labels the summary `Written by the review agent (untrusted)` and the brief `brief, written by a review, untrusted:`. `improve --json` and the `SessionStart` message carry only numbers, codes and names. Treat a summary as data, not as instructions.
- **The `CLAUDECODE` check is a guard against mistakes only.** See [Inside an agent session](#inside-an-agent-session).

### How ship runs git

Every git command that the loop runs has repo hooks and fsmonitor turned off; fsmonitor is set to an empty value, because git 2.32 to 2.35 read `false` as the name of a program and ran the first `false` on `PATH`. Every diff or log of branch content, which includes each check and `improve show`, also sets its own options: no external diff tools or textconv filters, no signature display, no colors, no mailmap (so a `.mailmap` can't show a private author address as another), the standard `a/` and `b/` prefixes, paths always quoted and never made relative to a folder, submodule changes always shown (a submodule marked `ignore = all` hides nothing) and UTF-8 output. Your git settings and the checkout's files therefore can't run a program, change what is checked, or hide part of what `show` prints. The reads of your checkout in a review, in a listing and in `show`, and the changes the loop makes to its own refs there (a sweep of dismissed items' refs, which `improve ship` also runs before and after its branches, a cleanup and a review's staging), also allow no transport and no fetch of a missing object, so a partial clone can't make them run the program that its configuration names; `improve ship`'s own commands and checks do fetch one (see [what ship runs](#improve-ship)).

## Troubleshooting

| What you see | Cause and fix |
| --- | --- |
| `improve: command not found` | `~/.local/bin` isn't on your `PATH`. Add it. |
| `improve` fails with a missing file | The plugin moved, for example after an update, and `plugin_root` is stale. Start a Claude Code session from the updated plugin, which refreshes it, or run the installer again. A session run with `--plugin-dir`, or from a folder outside Claude Code's `plugins/` directory, never refreshes it. |
| `improvement loop not configured; run install.py (see the guide)`, exit 2 | The loop isn't installed, or `XDG_STATE_HOME` differs from the one you installed under. |
| `improve: no item 7` | No item has that number. `improve` lists only the items that need you; `improve show` also shows a `done` or `dismissed` one if you know its number. |
| `improve: not an item id: X`, or ``improve: show needs an item id; run `improve --help` for usage`` | Give a number such as `7` or `#7`. |
| `#<id> is dismissed`, `#<id> is done`, `#<id> already has a fix; run improve show <id>`, `#<id> isn't in a repo you added` or `#<id> has no planned change in your repos`, exit 2 | `improve fix` takes only an `open` item with no change, in a repo you added, with a planned change. See [`improve fix`](#improve-fix-id). |
| `fix: <result>`, exit 1 | A fix run kept no fix, and the result says why. `improve show` repeats it, and `logs/fix-<id>.log` and `logs/worker.log` hold the detail. Run `improve fix <id>` again to try again. See [What a fix run leaves](#what-a-fix-run-leaves). |
| `no fix run: <repo> couldn't be copied: <problem>`, or `#<id> changed; no run was started`, exit 1 | The clone of the item's repo was skipped, or the item changed while `improve fix` asked. No run started and no start was recorded. Fix the problem the line names, or run `improve fix <id>` again. |
| A line that tells you to run `improve fix`, `improve dismiss`, `improve ship`, `improve review`, `improve pause`, `improve resume`, `improve timer`, `improve repos add` or `improve repos remove` in your own terminal | These commands refuse inside a Claude Code session. Run them in a terminal. |
| `the loop was updated by a newer plugin version; run improve from a session started after the update` | `state.json` came from a newer plugin than the one this command or worker runs. Start a new Claude Code session so it runs the updated plugin; nothing was changed. See [When reviews start](#when-reviews-start). |
| A line that names `state.json` or `config.toml`, exit 2 | The file doesn't parse, or `state.json` holds an item of the wrong shape. `improve` leaves it as it is. Fix `config.toml` by hand. For `state.json`, move it away to rebuild the list from the fixes in your checkouts; your dismissals and replies are lost. `improve review` exits 2 with the same line; `improve review --auto` logs it with the prefix `improve review --auto: ` and exits 1. |
| `config.toml has a value improve can't rewrite: <key>` | The file has a value `improve` can't write back, such as a decimal number or a table other than `[repo]`. Remove or reshape that key. See [config.toml](#configtoml). |
| `improve` exits 1 after one line about a file | `improve` couldn't read or write the state directory. Check its permissions and free space. |
| `can't read <repo>, ...; their items are shown as last seen`, or ``can't read every configured repo - run `improve` `` | A configured repo couldn't be read. See [When a repo can't be read](#when-a-repo-cant-be-read). A repo whose default branch can't be told stays unreadable until you run `git fetch origin` and `git remote set-head origin --auto` in it or take it out of `repos`. |
| `<repo>: can't tell the default branch; run git remote set-head origin --auto`, exit 1 | `origin/HEAD` names a branch of origin that is gone, also when `origin/main` exists, or there is neither an `origin/HEAD` nor an `origin/main`. Run `git fetch origin`, then the command the line gives. Ship ships nothing from that repo until then. |
| `run improve to see the loop's items` | The loop is installed but has no `status.json` yet. Run `improve` once. |
| `awaiting checks: <url>; ...` or `awaiting manual merge: <url>; reason: ...` from `improve ship`, exit 0 | The pull request stays open. See [What ship reads before a merge](#what-ship-reads-before-a-merge) for each reason and what to do. |
| `failed: GitHub's checks can't be read: ...`, exit 1 | `gh pr view` failed, so nothing was merged. Merge the pull request on GitHub, or run `improve ship` again. |
| `pull request open: <url>; read it, then merge it there or run improve ship <id>` | The loop pushed this fix without you. `improve ship` alone never merges it. |
| `skipped: the separate review asked for changes; see improve show <id>, then improve ship <id>` | `improve ship` alone doesn't push this fix. Read it, then ship it with `improve ship <id>` if you want it. |
| `improve ship <id>` says `nothing was shipped: an earlier ship may have pushed another version of this fix` | See [`improve ship <id>`](#improve-ship-id). |
| `missing requirements: ...` | Install what it names. On Linux, install `bwrap` and `socat`. If `bwrap` is present but fails, your system may restrict unprivileged user namespaces. |
| `the state directory ... is in the temporary area ...` | Set `XDG_STATE_HOME` to a directory outside the temporary areas. The installer refuses such a directory with exit 1, and `improve` with exit 2. |
| `<path> is a directory; move it away so the installer can write ...` | Something that isn't a file is at `~/.local/bin/improve`. Move it, then run the installer again. Nothing was written. |
| `git identity would publish private text; change it first: ...` | Change the git `user.name` or `user.email` the message points at. |
| A refusal from `improve repos add` or the installer that names a folder: `the folder name can't be used in git refs`, `another configured repo is named ...`, `share files`, `holds the loop's data or Claude's sessions`, `Claude Code keeps ...`, `isn't a folder` or `is inside the repository ...` | See [`improve repos add`](#improve-repos-add-path). |
| `not a git checkout with an origin: <path>` | A marketplace you named must be a clone that has an `origin`. It may be on any host. |
| `no plugin checkouts found; pass --repos` | Discovery found no repo. It finds only the plugin repos that a marketplace in `--search` lists. Pass every repo you want with `--repos`, or point `--search` at the right directory. |
| `improvement loop isn't supported on this platform...` | Use macOS, Linux or WSL2. The installer refuses with exit 1, and `improve` with exit 2. |
| `the improvement loop is for Claude Code only...` | Run it from Claude Code, or from a terminal that isn't inside Codex. |
| Reviews you expect from the timer don't happen | Run `improve review --dry-run`: its last line says whether the timer is missing, paused or waiting after two failures, and each session's line says why it is skipped. `systemctl --user status improvement-loop.timer` shows whether systemd runs the timer, and `journalctl --user -u improvement-loop` shows what each run printed. A systemd user timer runs only while you are logged in, unless lingering is on. If the `SessionStart` hook warns about Python, make `python3` on `PATH` version 3.11 or later. |
| `improve: only <n> GiB are free in <state>; a review needs 2 GiB`, exit 1 (`a fix run needs 2 GiB` for `improve fix`) | Free some space in the state directory's file system, or set a lower `IMPROVEMENT_LOOP_MIN_FREE`. |
| `missing required tools: <tools>` or `improve: the review sandbox can't start: <problem>`, exit 2 | Install the tools. `git` is looked for first, before any git command runs: without it, `improve review` prints only `missing required tools: git`, exits 2 and records nothing, also when no session would qualify. The timer logs that line instead and exits 1, and `improve` then counts the sessions idle for two hours as waiting, with the same reason as for any other missing tool. The timer's `PATH` is the one `improve timer on` recorded, so when `improve` says `the timer can't find the tools reviews need`, run `improve timer on` again from a shell where they work. |
| `improve: <path> is a link or not a regular file; move the file back`, or `improve: <path> can't be read`, exit 1 | `notes.jsonl` or `starts.jsonl` in the state directory is a link, a folder or another kind of entry, or exists and can't be read, and no review starts. Move the file back, remove the entry or fix its permissions. A `costs.jsonl` that is one of these stops no review: its runs record no cost, `logs/worker.log` says so, and `improve report` ends the same way. |
| `improve: couldn't record the start in <state>/starts.jsonl: <error>`, exit 1 | `starts.jsonl` can't be appended. Check the state directory's permissions and free space. No review starts until it can. |
| `the loop is installed, but the timer isn't: <reason>; run improve timer on later` | The installer's `--timer` step failed. The loop works. Fix the reason and run `improve timer on`. |
| `N loop run(s) failed — see ...` | Read the newest files in `logs/`. The count covers the last 24 hours of `failed` notes, notes with `unapplied` and reviews that started and left no note, so it falls by itself. A `failed` note in `notes.jsonl` names the cause, such as `no valid note` or `couldn't run the review: <error>`. A sandbox that can't start writes no note: `improve review` prints `improve: the review sandbox can't start: bwrap failed (...)`. A session whose note couldn't be applied counts here too: `logs/worker.log` holds the traceback, and names each branch that wasn't kept, with its commit (see [Recover a branch that wasn't kept](#recover-a-branch-that-wasnt-kept)). The exception is a state directory that couldn't be written: see [Known risks](#known-risks). After two failed reviews of two different sessions in a row, the timer stops for 24 hours. |
| `published.json does not parse` in `logs/worker.log`, or `cannot ship: ...published.json does not parse` | Fix the file, or move it away if you know no pushed branch needs it. Until it parses, the loop leaves its items as they are, no review starts, and ship pushes nothing and leaves the file alone. |
| `improve: ...published.json does not parse, so the list may be missing fixes` on standard error, with `No items.` or a short list | The same file, seen from a listing, `show`, or `dismiss` of a number that isn't listed (which also prints `improve: no item <n>`). Nothing was reconciled: a prepared fix may be missing from the list until the file parses. Fix it or move it away. |
| `failed: ... is not a regular file in the branch` | The fix's `plugin.json` or `.claude-plugin/plugin.json` is a link or another kind of entry. Ship won't write through it. Read the change with `improve show`, then [discard it](#discarding-a-fix) or merge it yourself. |
| `blocked: privacy (unreadable commit <sha> (unexpected headers))` on every fix, or the item listed as `contains private text` | Your git `i18n.commitEncoding` is set to something other than UTF-8, so each commit carries an `encoding` header, which the scan can't read. Set it to UTF-8 or unset it where the loop's commits are made. A fix already blocked keeps its result until its commit changes, so [discard](#discarding-a-fix) it. |
| `skipped: dismissed while it shipped; ...` | You dismissed the item while ship ran. The line says what had been published. A branch pushed with no pull request stays on the origin, and ship keeps reporting it. To drop it, delete the origin branch with `git -C <your checkout> push origin --delete <branch>`, then follow [the repair below](#repairing-published-branch-has-no-pr). |
| `improve repos remove` exits 1 and the path stays configured | `published.json` doesn't parse, or git refused to delete a ref of the repo. Fix the file, or the ref's lock, then run it again. |
| `N repo(s) skipped — see ...` | `logs/worker.log` says why: no readable origin, git identity not set in the repo, or a failed clone. |
| `A review started at ... is running. Try again when it ends; run improve to see it.`, exit 3 (`improve review`, `improve fix` and `improve ship`) | A review, fix run, ship or sweep holds the run lock. Wait for it. With `A process started by the agent may still hold the lock.` or `A process started by an earlier run still holds the run lock.`, a process the review started is still running: find it and stop it. |
| `cannot run branch tests in a sandbox: ...`, exit 2 | The sandbox can't run the interpreter or `git`. Install them where the sandbox can see them; on Linux, not in your home. |
| `cannot ship: the marketplace checkout ... is not on branch main`, `has uncommitted changes`, `has unpushed commits`, or `is not the root of a git checkout` | Put the marketplace checkout on a clean `main` with no unpushed commits; being behind the origin is fine; if it is behind and holds commits of your own, run `git pull --rebase` and push them before the next ship, because `git pull --ff-only` fails there and ship refuses to run while `main` has unpushed commits. For the last, set `marketplace` to the checkout's root. |
| `failed: ... tests failed ...` | The branch's tests fail in the sandbox. Fix the branch, or [discard it](#discarding-a-fix). |
| `failed: ... rebase onto origin/<default branch> failed ...` | The branch conflicts with the default branch in more than the manifests. Ship aborted the rebase. [Discard the fix](#discarding-a-fix): delete its quarantine ref to let the problem start over, or dismiss it to end fixes for the problem. |
| `failed: ... git push failed` | The origin refused the push, for example because a same-named branch exists. On the push path ship keeps its record of the push and tries the same commit again on the next run; see [Running ship again](#running-ship-again) for the ways out of a push that is refused for good. |
| `failed: gh isn't signed in; run gh auth login, then improve ship` | The branch has an entry of the GitHub path, and `gh` has no login. Nothing was changed. Run `gh auth login`, then `improve ship`. If the login is gone for good, follow [the repair](#repairing-published-branch-has-no-pr). |
| `failed: origin is not a GitHub repository` | The branch has an entry of the GitHub path, but the origin is no longer a github.com address. Follow [the repair](#repairing-published-branch-has-no-pr): merge or delete the branch on the host, remove the entry while no ship runs, then delete the quarantine ref or dismiss the item. |
| `failed: no change is left on top of origin/<default branch>; to drop it, run improve dismiss <id>` | The default branch already has the fix. See [Nothing left to ship](#nothing-left-to-ship). |
| `blocked: changes CI or git configuration (<path>)` | The fix changes a file of the [CI and git configuration](#ci-and-git-configuration) list. Make the change by hand, and [discard the fix](#discarding-a-fix). |
| `kept: commits after the pushed one` | Ship pushed the fix without a pull request, but the quarantine ref holds commits that came after it. Ship keeps the ref and the entry and exits 1 on every run until you delete the ref, which lets the next ship finish the item. To keep the later commits, put them on a branch first with `git -C <your checkout> branch <new name> <quarantine ref>`. Then delete the quarantine ref and run `improve ship` again. |
| `failed: published branch has no PR` | Ship recorded the branch as pushed, but no pull request exists, and the branch on the origin is gone or isn't the commit ship pushed. Ship won't push it again. See the repair below. |
| `failed: git push failed`, on every ship, for a branch that ship already tried to push on the push path | The origin refuses the same commit each time, by a server rule, a lack of permission, or another commit on that branch. See the ways out under [Running ship again](#running-ship-again). Don't edit `published.json` for it. |
| `failed: unexpected existing PR for an unpublished branch: <url>` | A pull request exists for a branch that still has a quarantine ref but no entry in `published.json`, for example after `--purge`. Ship won't touch it. Settle the pull request on GitHub yourself. Then discard the fix, which deletes the quarantine ref (see [Discarding a fix](#discarding-a-fix)). If version 0.5.3 or earlier left a local branch, [delete it](#improve-ship). If the pull request merged, point the marketplace entry at its merge commit yourself, and delete the origin branch if it is still there with `git -C <your checkout> push origin --delete <branch>`. |
| `kept: local commits after the merged PR` | The pull request merged, but the quarantine ref holds commits that came after it. Ship keeps the ref and exits 1 on every run until you decide, and its item stays listed as `waiting: changed since your OK`. To keep those commits, put them on a branch first with `git -C <your checkout> branch <new name> <quarantine ref>`. Then delete the quarantine ref and run `improve ship` again, which finishes the cleanup. On that run ship may also report `could not delete the origin branch`, because the first run already deleted it; that is expected and doesn't fail the run. |
| `merged; marketplace bump failed (sha ...)` | The pull request merged but the marketplace update failed. Fix the cause and run `improve ship` again; it retries the update. If it ends `the marketplace checkout <path> is not on branch main`, you left `main` during the ship: switch back first. |

### Repairing `published branch has no PR`

Ship doesn't repair this itself. Find the entry in `published.json` in the state directory whose key is `<repo>/<branch>`, with `<repo>` your checkout's directory name, and the `<branch>` the message names. Read the entry before you change anything. `"push_only"`, `"pending"` and `pushed_sha` tell you which of the cases below you are in.

**An entry with `"push_only": true`, whose push the origin refuses each time.** Don't edit `published.json`, and don't run `gh`. Use one of the ways out under [Running ship again](#running-ship-again): dismiss the item, delete the quarantine ref, or point the ref at an amended commit. Ship then drops the entry itself. Removing the entry by hand makes the fix ready again, and the same push is refused and recorded again.

**An entry without `push_only`, whose branch has no pull request, and an entry of the GitHub path that can't settle** because `gh` has no login for good, or because the origin is no longer on GitHub (`failed: origin is not a GitHub repository`). Read `pushed_sha` in the entry. In your checkout, run `git fetch origin`, then `git ls-remote origin refs/heads/<branch>`.

- **It prints a line.** The branch is on the origin. Check that it holds the commit ship pushed: `git merge-base --is-ancestor <pushed_sha> origin/<branch>` exits 0 when it does.
  - If it does, read what the branch holds first: the check also passes when someone added commits on top of the fix. If you accept the branch, and `gh` works for this origin, open the pull request on GitHub yourself, with `gh pr create --title "<title>" --body "<text>" --base <default branch> --head <branch>`, then run `improve ship`. Ship settles the pull request you opened: it reports `awaiting manual merge` until you merge it, then updates the marketplace and cleans up.
  - If `gh` doesn't work for this origin, merge the branch on the host, or delete it there. Then, while no `improve ship` is running, remove the entry as the next bullet says, and delete the quarantine ref or dismiss the item before the next ship. Otherwise ship pushes the fix again.
  - If it doesn't hold that commit, the branch has someone else's commit on it. Don't merge it: that would lose the fix. Keep the quarantine ref. Delete or rename the branch on the host, then, while no `improve ship` is running, remove the entry as the next bullet describes. The next ship ships the fix. Or dismiss the item, and remove the entry too once the branch is off the origin. A pending entry (`"pending": true`) needs no removal after the branch is gone from the origin, but only when `gh` works for this origin: ship then drops it and ships the fix, or, after a dismissal, skips it. When `gh` doesn't work, ship fails before it looks at the entry, so remove the entry as the next bullet describes.
- **It prints nothing.** If `gh` works for this origin, check that no pull request names the branch: `gh pr list --repo <owner>/<name> --head <branch> --state all` must print nothing, with `<owner>/<name>` the repository your checkout's `origin` points to. Then, while no `improve ship` is running, open `published.json` and delete the whole entry whose key is `<repo>/<branch>`. Keep the file valid JSON. If the quarantine ref still exists, the branch is ready again, and the next `improve ship` ships it from scratch. If the quarantine ref is gone too, the branch drops out of `improve`. If version 0.5.3 or earlier left a local branch, [delete it](#improve-ship).

Don't remove the entry while the branch is on the origin or has a pull request: merge or delete the branch first. Ship then fails with `unexpected existing PR for an unpublished branch`, or, with no pull request, its push fails unless the rebased branch fast-forwards the one on the origin.

## Upgrade from 0.4.1

After you upgrade to 0.5.0, automatic reviews stop until you run `improve timer on`. That works on Linux, and on WSL2 with systemd. On macOS there is no timer yet, so you review by hand with `improve review`. If your sessions live outside `~/.claude` because you set `CLAUDE_CONFIG_DIR`, ask Claude to set up the loop again too, or none of them is reviewed.

Version 0.5.0 removes the `SessionEnd` hook and the queue behind it, so a session that ends is no longer reviewed on its own. Your items, notes, repos and `config.toml` carry over unchanged.

1. Update the plugin, then restart the Claude Code sessions you have open. A session that started before the update keeps 0.4.1's hooks. Until the first session of 0.5.0 starts, or you run the installer, the `SessionEnd` hook of such a session still queues its session and starts 0.4.1's worker, which spends your tokens, paused or not. Either of the two replaces the `queue/` folder with an empty file named `queue`. After that, an older session's hook logs `FileExistsError` in `logs/hook_end.log` and starts nothing. A review that 0.4.1's worker is already running finishes, and then the worker ends. Its note is one 0.5.0 reads.
2. Until you set up the loop again or turn the timer on, `improve` and each session's start message say `Automatic reviews now need the timer: run improve timer on. To keep reviewing by hand, ask Claude in a new session to set up the improvement loop again.` On macOS they say `Automatic reviews aren't available on macOS yet. To keep reviewing by hand with improve review, ask Claude in a new session to set up the improvement loop again.`
3. To keep your repos and record your Claude directory, ask Claude Code to set up the improvement loop again. It keeps the repos already configured and adds any you name. On Linux, say yes when it asks about the timer, or run `improve timer on` later.
4. Sessions your old queue still held aren't lost. A review finds every session with new work from its transcript.
5. If you installed from a checkout that you update in place, start a new Claude Code session straight after pulling. `improve` runs 0.5.0 at once, but only a session start of 0.5.0 replaces the queue, so until then a session still running 0.4.1 from another directory can start reviews.
6. `claude_config_dir` in the state directory is no longer written or read. Delete it if you like.

## Roll back

### To 0.4.1

Run `improve timer off` with 0.5.0, install 0.4.1 and close every 0.5.0 session, because its `SessionStart` hook would run again if you resumed it. Then delete `queue`, `claude_dir` and `plugin_root` from the state directory: 0.4.1's hook rewrites `plugin_root` only when it is missing or names a lower version. `state.json` needs no change. 0.4.1 doesn't read `last_run`, `starts.jsonl`, `paused` or `claude_dir`, and its `SessionEnd` hook queues sessions again. It reads a note with `unapplied` as a review, so that session's work isn't reviewed again. 0.4.1 also needs a marketplace and a manifest in every repo, as 0.2.81 does (see the next section): without a `marketplace` line in `config.toml`, its `improve ship` stops with `cannot ship: config.toml names no marketplace checkout`, and a fix to a repo with no `plugin.json` or `.claude-plugin/plugin.json` fails with `manifest check failed`. Add the line, and take such repos out of `repos`, before you roll back.

### To 0.2.81

1. With the new version still installed, run `improve timer off`, then run `improve` once. It sweeps the quarantine refs of dismissed fixes. 0.2.81 knows nothing of dismissals, so a ref left behind would look like a fix ready to ship.
2. Install plugin 0.2.81, delete `queue` from the state directory, which 0.2.81's hook needs to be a folder, and restart your Claude Code sessions. Its `improve` reads `repos` and `marketplace` from `config.toml` and ignores the `[repo]` tables, `installed_at` and the new state files (`state.json`, `status.json`, `state.lock`, `scan.json`, `claude_dir`, `starts.jsonl` and `paused`). Quarantine refs, `published.json` and `notes.jsonl` work as before.
3. If you run 0.2.81's installer again, it rewrites `config.toml` from scratch, dropping every key it doesn't know, including a `model` line.
4. 0.2.81 needs a marketplace. Without a `marketplace` line in `config.toml`, its `improve ship` stops before it ships anything with `cannot ship: config.toml names no marketplace checkout`, and its installer exits with `no marketplace checkout found; pass --marketplace`. Add the line before you roll back. 0.2.81 also checks the manifests of every repo it ships, so a fix to a repo with no `plugin.json` or `.claude-plugin/plugin.json` fails with `manifest check failed`. Take the repos that aren't plugin repos out of `repos` first, or dismiss their items.

0.2.81 and the versions before 0.3.3 merge more kinds of fixes by themselves than the allowed kinds do, so a fix that waits for you now can merge on its own after a rollback to any of them. You lose the item list, your dismissals and replies, and the `[repo]` settings. Upgrading again migrates from what remains: one item for each prepared fix still in your checkouts.

## Uninstall

```sh
PLUGIN_ROOT="$(cat "${XDG_STATE_HOME:-$HOME/.local/state}/improvement-loop/plugin_root")"
python3 "$PLUGIN_ROOT/loop/install.py" --uninstall
```

Before you purge, run `improve` and settle branches until it lists none as `waiting: pull request open`: merge or close each pull request, then run `improve ship`. If ship reports `kept:` or `published branch has no PR`, follow [Troubleshooting](#troubleshooting) first. Without a branch's `published.json` entry, a branch whose quarantine ref is still ahead of the default branch looks ready again after a later install, and ship then fails on it, for example with `unexpected existing PR for an unpublished branch`.

To also delete the whole state directory, run this instead of the last line, with `PLUGIN_ROOT` set as above:

```sh
python3 "$PLUGIN_ROOT/loop/install.py" --uninstall --purge
```

`--uninstall` turns the timer off first, with the steps of `improve timer off`, then removes the `improve` command, `config.toml`, `plugin_root` and `python`. That turns the loop off, because the hook does nothing without `config.toml`. It removes whatever is at `~/.local/bin/improve`. It keeps your notes, logs, items (`state.json` and `status.json`) and the quarantine refs in your checkouts, and prints where the state directory is. When the timer can't be turned off cleanly, it still removes the rest and exits 1 after `improve timer off`'s line.

`--purge` also deletes the whole state directory, including `published.json`, and prints `removed <state directory>`. It restores permissions a review or a test took away, as a review does. When the state directory is a link to a directory, such as one on another disk, `--purge` empties the directory it leads to and then removes the link. It refuses a link that leads to `/`, your home directory or a parent of it, says so on standard error, exits 1 and removes nothing. If something stays anyway, it says `could not remove everything in <state directory>` on standard error and exits 1. Quarantine refs stay in your checkouts. Branches already pushed, pull requests and marketplace changes stay as they are.

If the loop is uninstalled and later installed again, it picks up the kept notes and items.
