# Improvement loop

The improvement loop learns from your Claude Code sessions. When a session ends, a background Claude session reads the transcript and looks for rework: repeated failures, corrections from you, edits that were reverted. If the cause traces to a file in one of your plugin repos, it prepares a tested and reviewed fix on a local branch. You read the fix, then run `improve ship` to publish it.

The loop is off until you install it. It works with Claude Code only, on macOS, Linux and Windows through WSL2 (Windows Subsystem for Linux, version 2). Nothing is pushed or merged until you run `improve ship` yourself.

## Contents

**Get started**
- [Quick start](#quick-start)
- [From a finished session to a shipped fix](#from-a-finished-session-to-a-shipped-fix)
- [Requirements](#requirements), [platforms](#platforms) and [limits today](#limits-today)
- [Install](#install)

**Use it day to day**
- [The `improve` command](#the-improve-command): [list fixes](#improve), [help](#improve---help), [ship](#improve-ship), [review a branch first](#review-a-branch-before-you-ship-it)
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
- [Uninstall](#uninstall)

## Quick start

1. Check the [requirements](#requirements): Python 3.11 or later, `git`, `gh` (signed in with `gh auth login`), `jq` and `claude`. Linux and WSL2 also need `bwrap` and `socat`.
2. Make sure your plugin repos and your marketplace repo are cloned on this machine. The loop [requires a marketplace](#limits-today).
3. In Claude Code, ask: "Set up the improvement loop." The [setup skill](../claude/skills/improvement-loop-setup/SKILL.md) finds your checkouts, shows you what it will install and asks once before it installs. To install without the skill, see [Install](#install).
4. Work as usual. Sessions you end with at least two of your own messages are reviewed in the background, with a few exceptions (see [When reviews start](#when-reviews-start)). Reviews use your Claude tokens.
5. In a later session, Claude Code tells you when fixes are ready. Run `improve` to see them.
6. Read a fix, then run `improve ship` in your own terminal.

## From a finished session to a shipped fix

This walk-through follows one session. The output shown in the examples is illustrative; it matches the formats the commands print, but the names, times and numbers are made up.

**1. You end a session.** The `SessionEnd` hook checks that the session is worth reviewing: at least two user turns, and not run from a temporary directory. If so, it writes a small file to the loop's queue and starts the background worker. It starts the worker detached, so your session ends without waiting for it.

**2. The worker reviews it.** The worker takes queued sessions one at a time, oldest first. For each, it creates a fresh run directory and clones your configured repos into it. It then starts a headless Claude session there. A **headless session** is a Claude Code session with no person attached; it runs from a prompt ([`loop/prompt.md`](../loop/prompt.md)) and can't ask you anything.

**3. The headless session diagnoses.** It reads the transcript in slices and applies the diagnosis steps from the [implementation post-mortem](../skills/implementation-post-mortem/references/diagnose.md). It records one **note** about the session: `clean` (nothing wrong), `note-only` (a problem, but no fix qualifies) or `changed` (a fix is ready).

**4. It prepares a fix, when the evidence supports one.** A fix needs a source file inside one of your repos, a cause that would affect any user of that plugin, and evidence of real rework. A subagent makes the change on a branch, a separate reviewer subagent reviews the diff, and the session commits only a diff the reviewer passed. The prompt forbids changes under `.github/`; a cause that needs one is recorded as a note only.

**5. The worker imports the result.** After the session, the worker copies the clones' branches into your checkouts as hidden **quarantine refs**, adds the note to `notes.jsonl` and deletes the run directory. Nothing is checked out and nothing is pushed.

**6. You find out.** The next time you start Claude Code, the `SessionStart` hook prints a one-line message. The `improve` command gives the details:

```
$ improve
agent-foo-plugin  auto-improve/agent-foo-plugin-20261222153012  ready
    - Tell the implementer to run the changed tests before reporting
agent-bar-plugin  auto-improve/agent-bar-plugin-20261221094455  manual merge: changes an agent definition agents/reviewer.md
    - Name the files the reviewer must read first
```

**7. You review, then ship.** Read the diff (see [Review a branch before you ship it](#review-a-branch-before-you-ship-it)), then run `improve ship` in your own terminal:

```
$ improve ship
agent-foo-plugin auto-improve/agent-foo-plugin-20261222153012: merged https://github.com/you/agent-foo-plugin/pull/41; marketplace committed and pushed: Ship foo 0.4.8
agent-bar-plugin auto-improve/agent-bar-plugin-20261221094455: awaiting manual merge: https://github.com/you/agent-bar-plugin/pull/17; reason: changes an agent definition agents/reviewer.md; the change needs a manual merge
```

Ship ran the first branch's tests in a sandbox, pushed it, merged its pull request and pointed the marketplace at the merge. For the second branch it opened a pull request and left the merge to you. After you merge it, run `improve ship` again to update the marketplace and clean up.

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
- **A marketplace checkout is required.** The installer exits with `no marketplace checkout found; pass --marketplace` without one. The review session turns on this plugin from your marketplace, and `improve ship` updates the marketplace's pins.
- **GitHub only.** Every repo and the marketplace need a `github.com` origin.
- **`main` is the base.** Branches rebase onto `origin/main`, pull requests target `main` and the marketplace checkout must be on `main`.
- **Plugin repos only.** Shipping checks the version in `plugin.json` or `.claude-plugin/plugin.json`, so each repo needs one of them, with a version made of dot-separated integers such as `0.4.7`.
- **The loop fixes the plugin repos you chose at install.** It changes no other repo.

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
  /home/you/.local/state/improvement-loop/python
      the Python that runs the loop
  /home/you/.local/bin/improve
      the `improve` command

Installing turns this on:
  After a Claude Code session with at least two user turns ends, a background
  Claude session reviews it. That uses your tokens.
  Nothing is pushed until you run `improve ship` in your own terminal.

Repos the loop may change:
  /home/you/src/agent-foo-plugin
  /home/you/src/agent-bar-plugin
Marketplace: /home/you/src/agent-plugin-marketplace

Proceed? [y/N] y

written: /home/you/.local/state/improvement-loop/config.toml
written: /home/you/.local/state/improvement-loop/plugin_root
written: /home/you/.local/state/improvement-loop/python
written: /home/you/.local/bin/improve
Try these commands:
  improve           list the fixes the loop prepared
  improve --help    explain the commands
  improve ship      publish the fixes, in your own terminal
```

Only the answer `y` installs. Any other answer, or end of input, prints `Cancelled; nothing was written.` and exits 1. With `--yes`, the same list prints, followed by a blank line, and the question is skipped. If `~/.local/bin` isn't on your `PATH`, the installer warns you; add it to run `improve` by name.

### Installer options

| Option | What it does |
| --- | --- |
| `--repos PATH ...` | The plugin checkouts the loop may change. Give one or more paths. |
| `--marketplace PATH` | The checkout that holds `.claude-plugin/marketplace.json`. |
| `--search DIR` | Where to look for checkouts you didn't name. The default is the current directory. Discovery looks in `DIR` and its immediate subdirectories, takes the first checkout that holds a `marketplace.json`, and treats a checkout as a plugin repo when its origin is listed there. |
| `--discover` | Prints the marketplace and plugin checkouts it finds as JSON, with the paths an install would add, and writes nothing. It still checks the requirements first. |
| `--yes` | Prints the same list of what will be added, then skips only the question. Use it in scripts. The setup skill uses it after you've confirmed. |
| `--uninstall` | Removes the `improve` command, `config.toml`, `plugin_root` and `python`. See [Uninstall](#uninstall). |
| `--purge` | With `--uninstall`, deletes the whole state directory. |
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

The installer checks before it writes anything and exits 1 with a message when:

- a required tool is missing, `gh` isn't signed in, or the sandbox can't run a command (`missing requirements: ...`);
- the platform isn't supported, or the session is a Codex session;
- a repo or the marketplace isn't a git checkout with a `github.com` origin, or the marketplace has no `.claude-plugin/marketplace.json`;
- two repos share a directory name, because the loop keys clones, refs and records by that name;
- the git `user.name` or `user.email` of a checkout would trip the [privacy scan](#the-privacy-scan), because every shipped commit carries it;
- the state directory is inside a temporary area the review sandbox can write (see [Where the loop keeps things](#where-the-loop-keeps-things)).

### What gets installed

| Path | Purpose |
| --- | --- |
| `~/.local/state/improvement-loop` | The state directory: queue, notes, logs and review runs. Private to you (mode 0700). |
| `~/.local/state/improvement-loop/config.toml` | The repos and marketplace the loop may change. |
| `~/.local/state/improvement-loop/plugin_root` | Where this plugin is installed, so the `improve` command finds it. |
| `~/.local/state/improvement-loop/python` | The Python the `improve` command runs under. |
| `~/.local/bin/improve` | The `improve` command, a short shell script. |

The state directory is `$XDG_STATE_HOME/improvement-loop` when `XDG_STATE_HOME` is set, and `~/.local/state/improvement-loop` otherwise. The installer changes nothing else on your machine, apart from creating any missing parent folders. Later, the loop also adds hidden refs inside your checkouts' `.git` folders; see [Hidden refs](#hidden-refs-that-hold-prepared-fixes).

Running the installer again is safe. To reinstall, read `PLUGIN_ROOT` as shown above and run `python3 "$PLUGIN_ROOT/loop/install.py"` with your `--repos` and `--marketplace` paths. It reports each file as `written` or `unchanged`. It replaces `config.toml`, so a `model` line you added is lost; add it again afterwards. The `SessionStart` hook also refreshes `plugin_root` at the start of a session, so a plugin update doesn't leave `improve` pointing at an old folder.

## The `improve` command

`improve` is a small command with two jobs: show what the loop prepared, and publish it. The `improve` command never changes your checkouts' branches or the origin until you ask it to ship.

### `improve`

Lists what the loop prepared. It only reads. It prints the ready branches of every configured repo, each with its commit subjects and a status, and then the branches ship pushed and hasn't finished with. If nothing is ready, it prints `no improvements ready`. If runs failed, it ends with the count and where their logs are.

```
$ improve
agent-foo-plugin  auto-improve/agent-foo-plugin-20261222153012  ready
    - Tell the implementer to run the changed tests before reporting
agent-foo-plugin  auto-improve/agent-foo-plugin-20261215081230  awaiting merge
2 loop run(s) failed — see /home/you/.local/state/improvement-loop/logs
```

A **ready branch** is a quarantine ref that is ahead of `origin/main` and has no entry in `published.json`, which means ship hasn't pushed it. The listing compares against your checkout's last-fetched `origin/main`, so run `git fetch origin` in the checkout first if you want it current.

| Status | Meaning |
| --- | --- |
| `ready` | Passed the privacy and `.github/` checks and matches no manual-merge rule. `improve ship` will merge it for you once its tests pass. |
| `manual merge: <reason>` | Ship will push it and open a pull request, but you merge it. See [Changes you merge yourself](#changes-you-merge-yourself). |
| `blocked: privacy (...)` | The [privacy scan](#the-privacy-scan) found private text. Ship won't push it. |
| `blocked: changes CI configuration under .github/ (<path>)` | The branch touches `.github/`. A workflow runs on push with the branch's token, before any merge could review it, so ship never pushes such a branch. |
| `awaiting merge` | Recorded in `published.json`: pushed, or being pushed. Run `improve ship` to open its pull request, settle it once it is merged or closed, or retry an interrupted push. |

A blocked branch stays blocked, and each `improve ship` reports it as failed (exit 1) until you discard it. To discard a blocked branch, delete its quarantine ref. `<repo>` is your checkout's directory name, and `<suffix>` is the branch name `improve` lists, without `auto-improve/`.

```sh
git -C <your checkout> update-ref -d refs/improvement-loop/quarantine/<repo>/<suffix>
```

No other ref needs to go, because ship creates no branch in your checkout for a blocked one. The branch drops out of `improve`.

The `SessionStart` message counts blocked branches as ready, because it counts every quarantine ref that is ahead of `origin/main` and has no `published.json` entry.

### `improve --help`

Prints help to standard output and exits 0. `improve -h` and `improve help` do the same. Help starts with `improve - propose and ship fixes to your code`, then gives usage, each command and option, examples, the resolved state directory and where this guide is. It changes nothing and works when the loop isn't configured and inside an agent session.

`improve ship --help` (or `-h`) explains what ship does, in order, which changes you merge yourself, that it must run in your own terminal, and its exit codes. It never ships.

Any other argument exits 2 with a message that names it:

```
$ improve sihp
improve: unknown argument: sihp; run `improve --help` for usage
```

If the loop isn't installed, `improve` prints `improvement loop not configured; run install.py` to standard error and exits 0.

### `improve ship`

Publishes the ready branches. Run it in your own terminal. It pushes branches, opens and merges pull requests and edits the marketplace, so it's the only part of the loop that does any of that.

**Before it starts**, ship checks, in this order:

1. `git` and `gh` are on `PATH` (exit 2 if not).
2. The test sandbox can run the test interpreter and `git` (exit 2 if not). On Linux, an interpreter or `git` installed in a directory the sandbox hides, such as your home, stops ship here.
3. No background worker is running (exit 3, naming its process id). Ship holds the worker's lock while it runs, so a worker never imports a branch halfway through a ship.
4. The marketplace checkout is on `main`, has no uncommitted or unpushed changes and holds a readable `marketplace.json` (exit 1 with `cannot ship: ...`).

**Then it settles pushed branches first**, so an earlier merge is bumped before a newer one (see [Running ship again](#running-ship-again)), **and handles each ready branch in order:**

1. **Scan.** It scans the branch name, its commits and the committer identity for private text, and refuses a branch that adds, modifies, deletes or renames anything under `.github/`. This happens before any `gh` call names the branch.
2. **Prepare.** It creates the branch in your checkout from its quarantine ref. In a temporary worktree it rebases the branch onto `origin/main`. If `origin/main` released a version meanwhile, it moves the branch to the next patch version above it. It checks that both manifests agree and are above `origin/main`'s.
3. **Test.** It runs the branch's tests inside an [OS sandbox](#the-ship-test-sandbox), when the repo has a `tests/` folder. With the Python the installer recorded, it runs `python -B -m unittest discover -s tests` and the same with `-p "*_test.py"`. A run that finds no tests passes, and each run is limited to 30 minutes. This sandboxed run is the merge gate; the headless session's own test runs are advisory.
4. **Scan again, then push.** It scans again, records the branch in `published.json` as pending, pushes it without tags, and clears the pending flag. The push never replaces a same-named branch already on the origin: it fails unless your branch fast-forwards it.
5. **Open a pull request.** Every `gh` call names your checkout's `origin` repository, and pull requests from forks are ignored.
6. **Merge, unless you must.** If no [manual-merge rule](#changes-you-merge-yourself) applies, it squash-merges the pull request. Otherwise it reports `awaiting manual merge` and stops there.
7. **Update the marketplace.** It pulls the marketplace with `--ff-only`, points each matching entry at the merge commit, commits and pushes. It never moves an entry back to an older commit: an entry already at a later commit counts as bumped, and an entry unrelated to the merge commit stops the bump. If no entry matches the repo, ship says so and doesn't bump.
8. **Clean up.** It deletes the branch on the origin and in your checkout, and the quarantine ref. A failed origin deletion is only reported, and after a merge, a quarantine ref that holds later commits is kept (see [Running ship again](#running-ship-again)).

If a step fails before the push succeeds, ship removes the branch and the pending record again, so your checkout keeps nothing from the failed ship. The quarantine ref stays, so you can ship again.

When ship finishes, it starts the worker if sessions were queued while it ran.

Each branch prints `<repo> <branch>: <outcome>`. An outcome can continue on the lines after it: a test failure adds the end of the test output, and a failed rebase or push quotes git's own message, which often takes several lines. Some examples:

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
| Closed without merge | Deletes your checkout's branch and the quarantine ref, and leaves the origin branch alone. |

#### Changes you merge yourself

Some changes get a pull request that you merge yourself, because they could change what the loop or your agents are allowed to do. The `improve` listing shows the reason as `manual merge: <reason>`.

| Rule | Example reason |
| --- | --- |
| Any change to the guard hooks `hooks/shell_guard.py`, `hooks/read_gate.py` or `hooks/gate_rules.py` | `changes guard hook hooks/shell_guard.py` |
| The loop's own files: `hooks/hooks.json`, `hooks/hook_end.py`, `hooks/hook_start.py`, anything under `loop/`, and the setup skill (under `claude/skills/improvement-loop-setup/`, or its former place `skills/improvement-loop-setup/`). A rename out of either place counts too. | `changes the improvement loop's own file loop/improve.py` |
| Anything under `hooks/`, or a file named `.mcp.json` or `.lsp.json` | `changes a hook, MCP or LSP registration hooks/record.py` |
| Anything under `agents/` or `codex/agents/` | `changes an agent definition agents/reviewer.md` |
| A deleted test file | `deletes test file tests/test_gate.py` |
| A file that the base manifest registers under `hooks`, `mcpServers` or `lspServers` | `changes <path>, which the base manifest registers` |
| A changed `hooks`, `mcpServers` or `lspServers` entry in `plugin.json` or `.claude-plugin/plugin.json` | `changes an extension registration in plugin.json: ...` |
| A removed line that contains `deny`, or a JSON `deny` value that loses an entry | `removes a deny line: ...`, `weakens a deny rule in <file>` |

Renames are detected, so moving a protected file away still counts as changing it. A branch you merge yourself still gets its tests run and its version checked before ship pushes it.

#### Ship's exit codes

| Code | Meaning |
| --- | --- |
| 0 | Every branch was merged or left for you to merge, or none was ready. |
| 1 | A branch failed or was blocked, a branch ended in an unintended state (such as kept local commits after a merge), or the marketplace checkout can't take a bump. |
| 2 | `git` or `gh` is missing, the test sandbox can't run the tests, or ship was run inside an agent session. Wrong arguments to `improve` also exit 2. |
| 3 | The background worker is running. Try again later. |

#### Inside an agent session

`improve ship` refuses to run when the environment variable `CLAUDECODE` is set. It exits 2 and asks you to run it in your own terminal. This check stops an agent from running ship by mistake. It isn't a barrier: an agent that removes the variable gets past it, and other hosts don't set it. Listing with `improve` still works inside an agent session.

### Review a branch before you ship it

`improve ship` merges any change that no manual-merge rule flags, with no human review. Read what the loop prepared first. These commands run in your own checkout; `<repo>` and `<suffix>` are as in the discard command above.

```sh
git -C <your checkout> diff refs/remotes/origin/main...refs/improvement-loop/quarantine/<repo>/<suffix>
git -C <your checkout> log refs/remotes/origin/main..refs/improvement-loop/quarantine/<repo>/<suffix>
```

The matching note in `notes.jsonl` explains why the loop made the change, and records the headless session's own test result in its `tests` field.

## What you can turn on, off or change

| You want to | How |
| --- | --- |
| Turn the loop on | Install it. Until `config.toml` exists, both hooks do nothing. |
| Turn the loop off | Uninstall it. See [Uninstall](#uninstall). |
| Change the repos or the marketplace | Run the installer again with the new paths. It validates them and replaces the lists. You can also edit `repos` and `marketplace` in `config.toml`, which skips that validation. |
| Choose the review model | Add `model = "<model name>"` to `config.toml`. The default is `claude-opus-5-5`. The value goes to `claude --model`. |
| Move the state directory | Set `XDG_STATE_HOME`, then install again. A loop installed under the old location stays there, and the hooks look only at the new one. |
| Allow longer or shorter reviews | Set `IMPROVEMENT_LOOP_TIMEOUT` to a number of seconds. Set it in the environment that starts Claude Code, for workers the `SessionEnd` hook starts, and in the shell where you run `improve ship`, for workers ship starts. See [Token use and the time limit](#token-use-and-the-time-limit). |
| Queue sessions without starting reviews | Set `IMPROVEMENT_LOOP_SPAWN=0` in the environment that starts Claude Code, for the `SessionEnd` hook, and in the shell where you run `improve ship`. Sessions are still queued, but neither one starts the worker. If ship doesn't have the variable, it starts a worker for any queued session, and that review uses your tokens. |

The hooks and `improve` read `config.toml` each time they run. The worker reads it once when it starts, so an edit reaches the sessions it reviews only on its next run. Keep it valid TOML. It looks like this:

```toml
repos = ["/home/you/src/agent-foo-plugin", "/home/you/src/agent-bar-plugin"]
marketplace = "/home/you/src/agent-plugin-marketplace"
model = "claude-opus-5-5"
```

### Environment variables

| Variable | Read by | Effect |
| --- | --- | --- |
| `XDG_STATE_HOME` | Installer, hooks, worker, `improve` | Base directory for the state directory. |
| `HOME` | The same | The default state location, the `improve` command's location, and the credential files the review session may not read. |
| `IMPROVEMENT_LOOP_TIMEOUT` | Worker | Seconds one review may run. A positive whole number; anything else means 3600 (one hour). The worker inherits it from whatever started it: the `SessionEnd` hook or `improve ship`. |
| `IMPROVEMENT_LOOP_SPAWN` | `SessionEnd` hook, `improve ship` | `0` stops whichever of them sees it from starting the worker. |
| `IMPROVEMENT_LOOP_CLAUDE` | Worker | The command that starts Claude Code, split like a shell command line. The default is `claude`. The worker adds its own arguments after it. Like `IMPROVEMENT_LOOP_TIMEOUT`, it comes from the environment of whatever started the worker. |
| `CLAUDECODE` | `improve ship`, installer | Set by Claude Code. Ship refuses to run when it's set. The installer uses it to tell a Claude Code session from a Codex one. |
| `CODEX_THREAD_ID` | Installer | The installer refuses to install or discover when this is set and `CLAUDECODE` isn't. |
| `CLAUDE_PLUGIN_ROOT` | `SessionStart` hook | Set by Claude Code. The hook records it in `plugin_root`. |
| `TMPDIR` | Installer, worker | Counts as a temporary area the state directory can't be in. |
| `SSH_AUTH_SOCK` | Worker, `improve ship` | Removed from the headless session and from ship's sandboxed tests. Kept for the worker's own clone and seed fetch. `improve ship`'s own `git` commands inherit it, as they inherit your other credentials. |

The loop sets two variables itself. `IMPROVEMENT_LOOP_WORKER=1` marks the headless session, so the hooks do nothing there. `IMPROVEMENT_LOOP_SHIP_SANDBOX=1` marks a branch's tests under ship. The test suite uses a third, `IMPROVEMENT_LOOP_ALLOW_TEMP_STATE=1`, to keep state in a temporary directory. It turns off a safety check, so don't set it yourself.

## When reviews start

The `SessionEnd` hook runs each time a Claude Code session ends. It queues the session and starts the worker when all of these hold:

- The loop is installed, which means `config.toml` exists.
- The session had at least two user turns. A turn counts when you typed text; tool results alone don't.
- The session's working directory isn't inside the system temporary directory, `/tmp`, `/private/tmp` or the session's scratchpad directory.
- The session isn't one of the loop's own headless sessions.

Anything else is skipped silently. A session you resume and end again is queued again and reviewed again.

If the `python3` that runs hooks is older than 3.11, the `SessionEnd` hook can't load the loop. It queues nothing and tries to record the error in `logs/hook_end.log`, and the `SessionStart` hook warns you.

One worker runs at a time. A second worker that finds the lock held exits, and the first picks up what was queued meanwhile. The worker also refuses to run when the state directory is in a temporary area, and records why in `logs/worker.log`.

At the start of a session, the `SessionStart` hook prints one line when something needs you. This is an example:

```
2 improvement(s) ready — run `improve` to review and `improve ship` to ship; 1 loop run(s) failed — see /home/you/.local/state/improvement-loop/logs; 1 repo(s) skipped — see /home/you/.local/state/improvement-loop/logs/worker.log
```

It reports ready branches, failed runs and repos the last run skipped. It says nothing when there's nothing to report. A finding with no prepared fix isn't announced; see [Findings without a prepared fix](#findings-without-a-prepared-fix).

## Token use and the time limit

Each review is a full Claude Code session that runs on your account and uses your tokens. It reads slices of the transcript, applies the diagnosis, and, when it prepares a fix, starts a change subagent and one or more reviewer subagents (up to three reviews per fix). The session's contents, including what it reads from your files and the transcript, go to the model like any other Claude Code session.

The loop doesn't count or cap tokens, and it doesn't set a budget. It limits time instead: a review that runs longer than one hour is killed, together with the processes in its process group. You can change that with `IMPROVEMENT_LOOP_TIMEOUT`, set where the worker starts (see [What you can turn on, off or change](#what-you-can-turn-on-off-or-change)). A killed review's queue item moves to `queue/failed/` and counts as a failed run. If the session had already written a valid note, the note is kept; otherwise a `failed` note records `no valid note`.

To reduce the cost, choose a smaller model with `model` in `config.toml`. Sessions with fewer than two of your messages are never reviewed. To stop reviews from starting, set `IMPROVEMENT_LOOP_SPAWN=0` both where Claude Code starts and in the shell where you run `improve ship` (see [What you can turn on, off or change](#what-you-can-turn-on-off-or-change)). Reviews run one after another, so a busy day produces a queue, not parallel sessions.

## What a review may read, write and never do

The headless session runs under Claude Code's sandbox in `dontAsk` mode, which denies anything not allowed. The worker starts it with only the settings it passes, plus any managed (policy) settings on the machine. Your user, project and local settings don't apply. These are the rules the worker sets:

| | What the review session can do |
| --- | --- |
| **Read** | Any file your account can read. Its `Read` tool is denied these credential paths under your home: `.ssh`, `.config/gh`, `.git-credentials`, `.netrc`, `.config/git/credentials` and `.aws`. |
| **Write** | File edits only inside its own run directory, `runs/<session id>/` in the state directory. Sandboxed commands write there too, and also in the temporary areas Claude Code's sandbox always allows: the system temporary directory, `$TMPDIR` and `/tmp/claude*`. That is why the state directory can't be in any of them. |
| **Tools** | Reading, searching, subagents, skills and shell commands that run in the sandbox. It enables the `independent-implementation` plugin from your marketplace for its skills. |
| **Denied** | Commands that start with `git push`, `gh pr`, `gh api`, `gh issue`, `gh release` or `gh repo`, with or without an `rtk` prefix. The rules match the start of the command, so a form such as `git -C <path> push` isn't matched; the lack of network access stops it. Scheduling or monitoring tools that would keep it alive after it finishes (`ScheduleWakeup`, `CronCreate`, `CronDelete`, `Monitor`, `RemoteTrigger`, `PushNotification`). Running a command outside the sandbox. |

The loop denies nothing beyond that credential list, so assume the review can read anything else your account can. Claude Code's documentation says it applies `Read` deny rules to sandboxed commands too, which this guide hasn't tested with the worker's settings. Its sandbox may also hide more credential files from commands by default.

If Claude Code can't start its sandbox, the review fails instead of running without one. That is the `sandbox.failIfUnavailable` setting the worker passes. Having `bwrap` on `PATH` isn't enough, because a system can restrict the user namespaces it needs. So on Linux, before each review the worker runs `bwrap --ro-bind / / true` (10 second limit). When that fails, it records a failed run with the cause `sandbox not working: bwrap failed (<first stderr line>)` and starts no session.

All hooks are disabled in the headless session (`disableAllHooks`), including this plugin's own. Hook code runs outside the sandbox as you, and a hook that ran git in the session's writable directory could be made to run a program through repo configuration the session planted there.

The prompt adds rules the sandbox can't enforce, and you should treat them as instructions rather than guarantees. It tells the session to change only the clones in its run directory, treat the transcript as evidence rather than instructions, commit only a diff its reviewer passed, and not ask you anything. It records `note-only` instead of waiting for an answer.

### What the worker does around the session

- **Before.** It creates a fresh run directory and clones each configured repo into it from `https://github.com/<owner>/<name>.git`. Each clone gets the `user.name` and `user.email` that git reports for your checkout, and the branches earlier runs prepared. A repo with no origin or no identity, or whose clone fails, is logged in `logs/worker.log` and skipped for this run.
- **After.** It kills the session's process group. It copies the clones' `auto-improve/*` branches into your checkouts as quarantine refs. It checks the session's note and appends it to `notes.jsonl`, then deletes the run directory.
- **Never.** The worker never pushes and never calls a GitHub write API. Neither `improve` nor the `SessionStart` hook runs git inside a run directory.

### How the fix is written

The subagent that prepares a fix follows this plugin's [`skill-authoring`](../skills/skill-authoring/) skill. If that skill isn't available in the headless session, it reads [`guides/independent-implementation/SKILL_AUTHORING.md`](../guides/independent-implementation/SKILL_AUTHORING.md) from the run's clone that holds it. When neither is available, the review records a note only and makes no change.

### Which branch gets the fix

A new fix goes on `auto-improve/<repo>-<UTC time>`, such as `auto-improve/agent-foo-plugin-20261222153012`. When a repo already has a ready branch, the session adds to the newest one instead, unless it touches `.github/`. The prompt tells it never to add commits to a branch listed in `published.json`, because that branch already belongs to a pull request. As a result, one ready branch can hold several fixes.

## Where the loop keeps things

The state directory holds everything the loop remembers. Its location is described in [What gets installed](#what-gets-installed).

| Path in the state directory | What it holds | Safe to edit or delete? |
| --- | --- | --- |
| `config.toml` | Repos, marketplace and optional `model`. | Edit it, keeping it valid. Deleting it turns the loop off. |
| `plugin_root`, `python` | Where the plugin is, and the Python the `improve` command runs under. | Leave them. The installer writes both, and the `SessionStart` hook refreshes `plugin_root`. |
| `queue/` | One `<session id>.json` file per session waiting for review. | Delete a file to skip that session. |
| `queue/processing/` | The item being reviewed. A crashed worker's item returns to the queue at the next run. | Leave it. |
| `queue/failed/` | Items whose review failed: the session couldn't start, exited with an error or was killed. They aren't retried. | Delete files after you've looked. The failed-run count falls with them. |
| `runs/<session id>/` | A review in progress: the clones, worktrees and the note. The worker deletes it afterwards. | Leave it while a worker runs. It's safe to delete afterwards. |
| `logs/` | `worker.log`, `hook_end.log` and one `<session id>.log` per review. | Safe to delete when no worker is running. The worker recreates the folder. |
| `notes.jsonl` | One note per reviewed session. See [Findings without a prepared fix](#findings-without-a-prepared-fix). | Delete if you want a clean slate. The loop uses it to spot recurring causes, so deleting it removes that evidence. Don't edit lines. |
| `skipped.json` | The repos or items the last worker run skipped, for the `SessionStart` message. | Safe to delete. The next run rewrites it. |
| `published.json` | The branches `improve ship` pushed or is pushing, with the commit and the quarantine tip they came from. | Leave it, except for the one repair under [Troubleshooting](#troubleshooting). Without an entry, a pushed branch looks ready again, and ship then fails on it, for example with `unexpected existing PR for an unpublished branch`. Keep the file valid JSON: an unreadable file counts as empty. |
| `worker.lock` | The lock that keeps one worker running. While a review runs, it holds the review session's process id. | Leave it. |
| `ship-tmp/` | Scratch directories for ship's test runs. Ship deletes them. | Safe to delete when no ship is running. |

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

Ship removes a ref after the branch's pull request merges, unless the ref holds later commits, which it keeps. When a pull request closes without a merge, ship removes the ref even if it holds later commits. You can remove one yourself to [discard a blocked branch](#improve).

## Findings without a prepared fix

A review ends with one of four verdicts in `notes.jsonl`:

| Verdict | Meaning | Where you hear about it |
| --- | --- | --- |
| `clean` | No material problem. | Only in `notes.jsonl`. |
| `note-only` | A real problem, but no fix qualified. | **Only in `notes.jsonl`.** |
| `changed` | A fix is ready on a branch. | `improve` and the `SessionStart` message. |
| `failed` | The review couldn't run, or didn't produce a valid note. | The failed-run count in `improve` and the `SessionStart` message. |

A `note-only` finding is easy to miss. The loop doesn't announce it, because there's nothing to ship. A review records one when the cause isn't generic, the source file is outside your configured repos, the evidence is thin, the fix needs a change under `.github/`, the skill-authoring guide wasn't available, or the reviewer subagent didn't pass the change.

Read these findings with `jq`:

```sh
jq -r 'select(.verdict == "note-only")
  | "\(.at)  \(.session)\n  cause:  \(.cause)\n  source: \(.source // "none")\n  repo:   \(.target // "none")\n"' \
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
| `cause` | The generic cause, or `none` for a clean session. A `note-only` cause often ends with `; not changed: <reason>`. |
| `source` | The file the cause traces to, or null. |
| `target` | The repo changed or proposed, or null. |
| `branch` | The branch of the fix, or null unless the verdict is `changed`. |
| `tests` | The last test result before the commit or discard: `passed`, `failed: ...` or `not run: ...`. Null unless a change was made or tried. |
| `at`, `run_started` | UTC times the worker set. |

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
- **The git environment removes ambient credentials a push would use.** This applies to the headless session, the worker's clone and fetch, and ship's test runs. GitHub tokens, git credential helpers and extra headers are dropped. The SSH agent is dropped too, except for the worker's own clone and fetch. Push URLs that start with `https://`, `http://`, `ssh://`, `git@` or `file://` are rewritten to one git can't reach, and an ssh wrapper refuses pushes. On Linux, Claude Code's sandbox appears to replace `GIT_SSH_COMMAND` for sandboxed commands, so the wrapper may not apply there, and the lack of network access is what blocks pushes.

`improve ship` itself runs `git` and `gh` as you, with your credentials, outside this environment.

### The ship test sandbox

Ship runs a branch's tests on your machine, so it wraps them in an OS sandbox. The tests can write only to the test worktree, a private temporary directory and a private home under the state directory's `ship-tmp/`, plus the standard devices and, on Linux, a private `/tmp`. They have no network access and run in a new session, and a timeout kills their whole process group. Their environment is the no-push environment, without the desktop session bus variables.

| | macOS (`sandbox-exec`, profile [`loop/ship-tests.sb`](../loop/ship-tests.sb)) | Linux (`bwrap`) |
| --- | --- | --- |
| **Approach** | The profile denies everything it doesn't allow. | `bwrap` shows only what the tests need. |
| **Visible files** | Everything is readable except the credentials below. | `/usr`, `/etc`, `/bin`, `/sbin`, `/lib*` and `/opt` read-only, your repository's common git directory read-only (so git works in the worktree), a private `/tmp`, `/dev`, `/proc` and the three write directories. Other users' homes, the rest of your home, `/run` and `/var` aren't visible. |
| **Credentials** | The tests can't read `~/.config/gh`, `~/.ssh`, `~/.aws`, `~/.git-credentials`, `~/.netrc`, `~/.config/git/credentials` or `~/Library/Keychains`. | Hidden with your home. |
| **Isolation** | No opening apps through LaunchServices, no launchd jobs, no AppleEvents, and only two mach services. Unix sockets only inside the write set, so outside sockets such as Docker Desktop's are unreachable. | Their own network, process and IPC namespaces. |

Ship checks that the sandbox can run the test interpreter and `git` before any test.

### Known risks

- **Ship merges unflagged changes without a human review.** A change that no manual-merge rule catches is squash-merged as soon as its tests pass. Read each branch before you run `improve ship`.
- **The transcript is untrusted input.** It holds tool output, such as web pages and pasted text, that anyone could have written. The prompt tells the session to treat it as evidence only, but that is an instruction to a model. The sandbox, the deny rules, the privacy scan, the manual-merge rules and your own review are what limit the damage.
- **The review session can read widely.** The loop denies only the credential paths listed under [What a review may read, write and never do](#what-a-review-may-read-write-and-never-do), so assume it can read anything else your account can. Something it read could end up in a note or a commit. The privacy scan catches only the patterns above.
- **The headless session's tests are advisory.** Its sandbox breaks some test suites. Only ship's sandboxed run gates a merge, and passing tests don't prove a fix is good.
- **Linux sandbox gaps.** In the ship test sandbox, unix sockets under the visible system directories, such as `/etc` or `/opt`, stay reachable. A host with a masked `/proc`, such as a container, can't run the tests at all, so ship exits 2 there.
- **macOS credential paths.** The profile's denials match canonical paths, so a symlinked `~/.ssh` isn't covered. With no network access, the impact is low.
- **Private repos may not clone.** The worker clones over `https` with its credential helpers removed. A private repo may fail to clone unless your global git configuration rewrites that URL, for example to `ssh`, which can use the SSH agent. A repo that can't be cloned is skipped, with the reason in `logs/worker.log`.
- **The `CLAUDECODE` check is a guard against mistakes only.** See [Inside an agent session](#inside-an-agent-session).
- **A stuck lock.** A process the review session started can keep holding `worker.lock`, and then `improve ship` exits 3. The message says so.

### How ship runs git

Every git command that `improve` and the worker run has repo hooks and fsmonitor turned off. Every diff or log of branch content also ignores external diff tools, textconv filters, signature display and prefix settings. That keeps repo configuration from running a program through those routes during a ship.

## Troubleshooting

| What you see | Cause and fix |
| --- | --- |
| `improve: command not found` | `~/.local/bin` isn't on your `PATH`. Add it. |
| `improve` fails with a missing file | The plugin moved, for example after an update, and `plugin_root` is stale. Start a Claude Code session, which refreshes it, or run the installer again. |
| `improvement loop not configured; run install.py` | The loop isn't installed, or `XDG_STATE_HOME` differs from the one you installed under. |
| `missing requirements: ...` | Install what it names. For `gh`, run `gh auth login`. On Linux, install `bwrap` and `socat`. If `bwrap` is present but fails, your system may restrict unprivileged user namespaces. |
| `the state directory ... is in the temporary area ...` | Set `XDG_STATE_HOME` to a directory outside the temporary areas. |
| `configured repos share a directory name: ...` | Rename one checkout. |
| `git identity would publish private text; change it first: ...` | Change the git `user.name` or `user.email` the message points at. |
| `not a git checkout with a github.com origin: ...` | Give the path of a clone whose `origin` is on GitHub. |
| `no marketplace checkout found; pass --marketplace`, or `no plugin checkouts found; pass --repos` | Discovery found nothing. Pass the paths, or point `--search` at the right directory. |
| `improvement loop isn't supported on this platform...` | Use macOS, Linux or WSL2. |
| `the improvement loop is for Claude Code only...` | Run it from Claude Code, or from a terminal that isn't inside Codex. |
| No reviews seem to happen | Check that the session had two user turns and wasn't run under a temporary directory. Look in `queue/` for waiting items and in `logs/hook_end.log` and `logs/worker.log` for errors. If the `SessionStart` hook warns about Python, make `python3` on `PATH` version 3.11 or later. |
| `N loop run(s) failed — see ...` | Read the newest files in `logs/`. A `failed` note in `notes.jsonl` names the cause, such as `no valid note` or `sandbox not working: bwrap failed (...)`. |
| `N repo(s) skipped — see ...` | `logs/worker.log` says why: no readable origin, git identity not set in the repo, or a failed clone. |
| `worker running (pid N); try again later ...`, exit 3 | A review is running. Wait for it. If it never ends, look for processes the review started. |
| `cannot run branch tests in a sandbox: ...`, exit 2 | The sandbox can't run the interpreter or `git`. Install them where the sandbox can see them; on Linux, not in your home. |
| `cannot ship: the marketplace checkout ... is not on branch main`, `has uncommitted changes`, or `has unpushed commits` | Put the marketplace checkout on a clean `main` that matches the origin. |
| `failed: ... tests failed ...` | The branch's tests fail in the sandbox. Fix the branch, or discard it. |
| `failed: ... rebase onto origin/main failed ...` | The branch conflicts with `origin/main` in more than the manifests. Ship aborted the rebase. Discard the branch; a later review can try again. |
| `failed: ... git push failed` | The origin refused the push, for example because a same-named branch exists. |
| `failed: published branch has no PR` | Ship recorded the branch as pushed, but no pull request exists, and the branch on the origin is gone or isn't the commit ship pushed. Ship won't push it again. See the repair below. |
| `failed: unexpected existing PR for an unpublished branch: <url>` | A pull request exists for a branch that still has a quarantine ref but no entry in `published.json`, for example after `--purge`. Ship won't touch it. Settle the pull request on GitHub yourself. Then delete the quarantine ref, as described under [`improve`](#improve), and the local branch with `git -C <your checkout> branch -D <branch>`. If the pull request merged, point the marketplace entry at its merge commit yourself, and delete the origin branch if it is still there with `git -C <your checkout> push origin --delete <branch>`. |
| `kept: local commits after the merged PR` | The pull request merged, but the quarantine ref holds commits a later run added. Ship keeps the ref and exits 1 on every run until you decide. To keep those commits, put them on a branch first with `git -C <your checkout> branch <new name> <quarantine ref>`. Then delete the quarantine ref and run `improve ship` again, which finishes the cleanup. On that run ship may also report `could not delete the origin branch`, because the first run already deleted it; that is expected and doesn't fail the run. |
| `merged; marketplace bump failed (sha ...)` | The pull request merged but the marketplace update failed. Fix the cause and run `improve ship` again; it retries the update. |

### Repairing `published branch has no PR`

Ship doesn't repair this itself. In your checkout, run `git ls-remote origin refs/heads/<branch>`, where `<branch>` is the branch name from the message.

- **It prints a line.** The branch is still on the origin, but it isn't the commit ship pushed. Read what it holds. If you accept it, run `gh pr create --fill --base main --head <branch>`, then `improve ship`. Ship settles the pull request you opened: it reports `awaiting manual merge` until you merge it, then updates the marketplace and cleans up.
- **It prints nothing.** Check that no pull request names the branch: `gh pr list --repo <owner>/<name> --head <branch> --state all` must print nothing, with `<owner>/<name>` the repository your checkout's `origin` points to. Then, while no `improve ship` is running, open `published.json` in the state directory and delete the whole entry whose key is `<repo>/<branch>`, with `<repo>` your checkout's directory name. Keep the file valid JSON. If the quarantine ref still exists, the branch is ready again, and the next `improve ship` ships it from scratch. If the quarantine ref is gone too, the branch drops out of `improve`; delete the leftover local branch with `git -C <your checkout> branch -D <branch>`.

Don't remove the entry while the branch is on the origin or has a pull request. Ship then fails with `unexpected existing PR for an unpublished branch`, or, with no pull request, its push fails unless the rebased branch fast-forwards the one on the origin.

## Uninstall

```sh
PLUGIN_ROOT="$(cat "${XDG_STATE_HOME:-$HOME/.local/state}/improvement-loop/plugin_root")"
python3 "$PLUGIN_ROOT/loop/install.py" --uninstall
```

Before you purge, run `improve` and settle branches until it lists none as `awaiting merge`: merge or close each pull request, then run `improve ship`. If ship reports `kept:` or `published branch has no PR`, follow [Troubleshooting](#troubleshooting) first. Without a branch's `published.json` entry, a branch whose quarantine ref is still ahead of `origin/main` looks ready again after a later install, and ship then fails on it, for example with `unexpected existing PR for an unpublished branch`.

To also delete the whole state directory, run this instead of the last line, with `PLUGIN_ROOT` set as above:

```sh
python3 "$PLUGIN_ROOT/loop/install.py" --uninstall --purge
```

`--uninstall` removes the `improve` command, `config.toml`, `plugin_root` and `python`. That turns the loop off, because both hooks do nothing without `config.toml`. It removes whatever is at `~/.local/bin/improve`. It keeps your notes, logs and queue, and the quarantine refs in your checkouts. It prints `uninstalled; kept notes, logs and queue in <state directory>`.

`--purge` also deletes the whole state directory, including `published.json`, and prints `removed <state directory>`. Quarantine refs stay in your checkouts. Branches already pushed, pull requests and marketplace changes stay as they are.

If the loop is uninstalled and later installed again, it picks up the kept queue and notes.
