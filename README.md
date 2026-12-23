# Independent Implementation

Give a code fix and its tests to separate agents. The test writer shows which check fails before the implementer edits production code. You can reuse an existing test if it already catches the failure. An independent reviewer checks the resulting change and its evidence.

## Install

Install from the [Agent Plugin Marketplace](https://github.com/dpmedeiros/agent-plugin-marketplace). If you installed an older copy from this repository’s marketplace, remove it first.

### Codex

```sh
codex plugin marketplace add dpmedeiros/agent-plugin-marketplace --ref main
codex plugin add independent-implementation@agent-plugin-marketplace
```

Review and trust the plugin’s hooks in `/hooks` or Settings > Hooks. For [Conocidex](https://github.com/dpmedeiros/codex/tree/conocidex), run the same commands with `conocidex`.

### Claude Code

```sh
claude plugin marketplace add dpmedeiros/agent-plugin-marketplace
claude plugin install independent-implementation@agent-plugin-marketplace
```

Open a fresh project session. Run `/independent-implementation:independent-implementation` with your request.

Some Claude Code sessions carry a host rule to start agents only when you ask, so a small fix may stop to ask before it starts the role agents. To avoid that, add this line to your own `CLAUDE.md` or `AGENTS.md`: "When I ask for a code change, use subagents: start the independent-implementation role agents its procedures call for, without asking me first." Role agents add cost, because each one runs its own session.

## Use the skill

Before a coding task, select Independent Implementation in the skills picker or name it in your request. The skill follows your project’s approval and review rules. [Engineering workflows](https://github.com/dpmedeiros/agent-plugin-marketplace/blob/main/docs/engineering-workflows.md)

> Use Independent Implementation to fix the duplicate export. Have a separate test writer check whether our retry test catches it. Show me the failing check before you change production code.

## Use the engineering roles

- **Defect investigator** reproduces a failure and reports what it observed.
- **Designer** prepares a proposal for you to review.
- **Implementer** makes the assigned production change.

| Client      | Make a role available                                                                                                                                                                            |
|-------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| Stock Codex | Use the [setup skill](skills/setup-engineering-roles/SKILL.md) and choose personal or project setup. Open a fresh session. For example, select `independent-implementation-defect-investigator`. |
| Conocidex   | Enable the plugin and open a fresh session. A build with plugin role discovery offers `independent-implementation:defect-investigator`. Older builds use the stock Codex setup.                  |
| Claude Code | Install the plugin and open a fresh session. Select `independent-implementation:defect-investigator`. Use `/tasks` to see the worker’s model and effort.                                         |

> Ask the plugin’s defect investigator to reproduce this test failure. Give me the command and observed failure before anyone edits production code.

Use the [setup skill](skills/setup-engineering-roles/SKILL.md) to set a role’s model. A project choice overrides your personal default. Reset the project choice to inherit the personal setting again. The workflow asks before it substitutes another agent. Host-enforced file assignments in Conocidex are still under development.

If you’re unsure which client is running, use the [host identity check](skills/setup-engineering-roles/SKILL.md#identify-the-running-client).

## Optional Conocidex hooks

Use a dedicated profile if you want approval prompts for commits that add a script without a test. The same profile can check that the host delivered the required coding guides before a patch. [Profile setup and hook limits](docs/hooks.md#optional-conocidex-profile)

## More tools

- [Code Review](skills/code-review/SKILL.md) checks a candidate against its requirements. [Review Sources](skills/review-sources/SKILL.md) governs which sources to inspect.
- [Skill Authoring](skills/skill-authoring/SKILL.md) covers changes to skills, prompts, and hooks.
- [Inspect Java Dependencies](skills/inspect-java-dependencies/SKILL.md) locates the source for the exact dependency version. The Bash hook directs direct `javap` calls to the source archive procedure.
- [Implementation Post-mortem](skills/implementation-post-mortem/SKILL.md) diagnoses what went wrong, identifies who owns the fix and recommends where to make it. The session diagnoses itself by default, and you can ask for a separate agent instead. If a long session has been idle long enough for its prompt cache to expire (about an hour), start a fresh session on the same machine and give the skill the old session’s ID. Reopening the old session reloads its whole context first.

## Improvement loop (opt-in, Claude Code)

The improvement loop is off until you install it. Once installed, the plugin's `SessionEnd` hook queues each Claude Code session with at least two user turns. A background worker then runs a headless `claude` session that triages the transcript with the [implementation post-mortem](skills/implementation-post-mortem/references/diagnose.md) diagnosis and records one note per session. Each session runs in a fresh directory, `runs/<session id>/` in the state directory, under Claude Code's sandbox in `dontAsk` mode: the headless session may read anywhere but can write only inside that directory. The worker clones each configured plugin repo there from `https://github.com/<owner>/<name>.git`, with the `user.name` and `user.email` that git reports for your checkout, and seeds the clone with the branches earlier runs prepared; a repo without an origin or an identity is logged and skipped. When a generic cause traces to a file in one of those repos, a subagent prepares a fix in the clone on an `auto-improve/<repo>-<UTC timestamp>` branch, a separate reviewer subagent reviews the diff, and the headless session commits only the diff the reviewer passed, recording its own test result in the note. After the session, the worker kills anything it left running, copies the clones' `auto-improve/*` branches into your checkout as `refs/improvement-loop/quarantine/<repo>/*` refs, which nothing checks out, checks the session's note and appends it to `notes.jsonl`, then deletes the run directory. The worker never pushes and never calls a GitHub write API. The headless session's effective push barrier is the sandbox's lack of network access. As a second barrier, its settings deny the `Read` tool the credential files under your home: `.ssh`, `.config/gh`, `.git-credentials`, `.netrc`, `.config/git/credentials` and `.aws`. The git settings only remove the ambient credentials a push would use: GitHub tokens, git credential helpers and extra headers are dropped, the SSH agent is kept only for the worker's own clone and fetch, every push URL is rewritten to one git can't reach, and it sets an ssh wrapper that refuses pushes. On Linux, Claude Code's sandbox appears to replace `GIT_SSH_COMMAND` for sandboxed commands, so the wrapper may not apply there, and the lack of network access is what blocks pushes. The `SessionStart` hook tells you when branches are ready, when runs failed and when the last run skipped a repo.

Requirements: Python 3.11 or later for the installer, which records its interpreter for `improve`, `git`, `gh` (authenticated with `gh auth login`), `jq` and `claude` on `PATH`. On Linux, Claude Code's sandbox also needs `bwrap` (bubblewrap) and `socat`: the installer refuses to install without them or when `bwrap` can't run a sandboxed command, and before each session the worker runs `bwrap --ro-bind / / true` (10 s limit) and records a failed run, with the cause `sandbox not working: bwrap failed (<first stderr line>)`, instead of starting a session without a working sandbox. macOS needs nothing extra; `improve ship` uses its built-in `sandbox-exec`, and the installer checks that `sandbox-exec` can run the ship profile. The loop otherwise runs the same way on macOS and Linux. Until you install the loop, both hooks exit at once, on any Python version. Like the plugin's other hooks, they need `python3` on `PATH`. Once it's installed, the `SessionStart` hook warns if the `python3` that runs hooks is older than 3.11.

### Set up

Ask Claude Code to set up the improvement loop, which runs the [setup skill](skills/improvement-loop-setup/SKILL.md), or run the installer yourself:

```sh
python3 <plugin_root>/loop/install.py --discover --search ~/src
python3 <plugin_root>/loop/install.py --repos ~/src/plugin-a ~/src/plugin-b --marketplace ~/src/marketplace
```

`--discover` prints the marketplace checkout and the plugin checkouts it lists, without writing anything. The install step asks for confirmation unless you pass `--yes`. It refuses a git `user.name` or `user.email` the privacy scan would flag, because every shipped commit carries it, and repos whose directory names collide. It writes `config.toml`, `plugin_root` and `python` to `$XDG_STATE_HOME/improvement-loop`, or `~/.local/state/improvement-loop` when that variable is unset, and installs the `improve` command at `~/.local/bin/improve`. An optional `model` in `config.toml` chooses the headless session's model, `claude-opus-5-5` by default. The headless session loads only managed settings, with the `independent-implementation` plugin from your marketplace enabled for its skills. All hooks are disabled there with `disableAllHooks`, including this plugin's own. Hook code runs outside the sandbox as you, and a hook that runs git in the session's writable directory could be made to run a program through repo configuration the session planted there. The installer and the worker refuse a state directory in the system temporary directory, `$TMPDIR`, `/tmp/claude*` or `/private/tmp/claude*`, because the sandbox lets the headless session write there.

The agent that prepares a fix follows this plugin's [`skill-authoring`](skills/skill-authoring/) skill. If the skill isn't available in the headless session, it reads [`guides/independent-implementation/SKILL_AUTHORING.md`](guides/independent-implementation/SKILL_AUTHORING.md) from the run's clone of this plugin.

### Review and ship

- `improve` lists each ready branch, meaning a quarantine ref ahead of `origin/main` whose branch isn't pushed yet, with its commits and status: `ready`, `blocked: privacy (...)`, `blocked: changes CI configuration under .github/ (<path>)` or `manual merge: <reason>`. It lists pushed branches as `awaiting merge`, and gives the number of failed loop runs, whose logs are in the state directory's `logs/`. It changes nothing. The `SessionStart` message reports failed runs too.
- To discard a blocked branch, privacy or CI, delete its quarantine ref: `git -C <your checkout> update-ref -d refs/improvement-loop/quarantine/<repo>/<suffix>`. `<repo>` is the checkout's directory name, and `<suffix>` is the name `improve` lists without `auto-improve/`. No other ref needs to go: ship creates no branch in your checkout for a blocked one. The branch then drops out of `improve`.
- `improve ship` first checks that the marketplace checkout is on `main`, has no uncommitted or unpushed changes and holds a readable `marketplace.json`. It refuses to start while the background worker is running, and names the session's process id. It also refuses, with exit code 2, when the OS sandbox can't run a command built exactly as the test runs are. Then it settles pushed branches, described below, and handles each ready branch. It scans the branch name, commits and committer identity for private text before any `gh` call names the branch. It also refuses a branch that adds, modifies, deletes or renames anything under the repository's `.github/`, before any push, because a workflow runs on push with the branch's token, before any merge could review it. It creates the branch in your checkout from its quarantine ref, and in a temporary worktree rebases the branch onto `origin/main`, checks that the manifest versions agree and are above `origin/main`'s, and runs the branch's tests. The tests run on your machine, inside an OS sandbox: `sandbox-exec` with `loop/ship-tests.sb` on macOS, `bwrap` on Linux. They can write only to the test worktree and a private temp directory and home under the state directory's `ship-tmp/`, which ship deletes afterwards. They run in a new session, and a timeout kills their whole process group. They have no network access, and they run in the same no-push environment as the worker, without the desktop session bus variables. On macOS the profile denies everything it doesn't allow. The tests can't read `~/.config/gh`, `~/.ssh`, `~/.aws`, `~/.git-credentials`, `~/.netrc`, `~/.config/git/credentials` or `~/Library/Keychains`. They can't open apps through LaunchServices, create launchd jobs, send AppleEvents or look up mach services other than the two the profile lists. They can bind and connect unix sockets only inside their write set, so outside sockets such as Docker Desktop's are unreachable. On Linux, `bwrap` shows only `/usr`, `/etc`, `/bin`, `/sbin`, `/lib*` and `/opt` read-only, your repository's common git directory read-only (the test worktree's `.git` file points into it, so git works there), a private `/tmp`, `/dev`, `/proc` and the three write directories; your home, `/run`, `/var` and `/home` aren't visible. The tests get their own network, process and IPC namespaces and a new session. Before any test, ship checks that the sandbox can run the test interpreter and `git`, so an interpreter or `git` installed in a hidden directory such as your home stops ship with exit code 2. Two risks remain on Linux: unix sockets under the visible system directories, such as `/etc` or `/opt`, stay reachable, and a host with a masked `/proc`, such as a container, can't run the tests at all, so ship exits 2 there. This sandboxed run is the merge gate; the headless session's own test runs are advisory. It scans again, records the branch in the state directory's `published.json` as pending, pushes it without tags, clears the pending flag, opens a pull request, squash-merges it and points the marketplace entry at the merge commit, never moving an entry back to an older commit; an entry already at a later commit counts as bumped. Every `gh` call names your checkout's `origin` repository, and pull requests from forks are ignored. Every git command runs with repo hooks and fsmonitor turned off, and every diff and log also ignores external diff tools, textconv filters, signature display and prefix settings. Neither `improve` nor the `SessionStart` hook runs git in a run directory. Changes to anything under `hooks/`, `agents/` or `codex/agents/`, to `.mcp.json`, `.lsp.json`, manifest `hooks`, `mcpServers` or `lspServers` entries or the files they name, or the loop's own files, including renaming them away, and deleted tests, removed `deny` lines and JSON `deny` values that lose an entry get a pull request that you merge yourself.
- `improve ship` refuses to run inside an agent session, where `CLAUDECODE` is set: it exits 2 and asks you to run it in your own terminal. This check stops an agent from running ship by mistake. It is not a barrier: an agent that removes the variable gets past it, and other hosts don't set it. Listing with `improve` still works there.
- If `origin/main` released a version while a branch waited, `improve ship` moves the branch to the next patch version above it.
- Running `improve ship` again settles pushed branches from their pull request. One pushed without a pull request gets one, if the origin branch is still what ship pushed and its tests pass again in the sandbox; a pending one that never reached the origin ships again as ready. An open one is reported as awaiting manual merge, with its manual-merge reason and any later commits it doesn't include. A merged one, including one whose marketplace bump failed, gets the bump and cleanup, which deletes the branch on the origin and in your checkout and removes its quarantine ref; a quarantine ref with commits after the merged pull request is kept. For a closed one, ship deletes your checkout's branch and the quarantine ref and leaves the origin branch alone.
- When `improve ship` finishes, it starts the worker if sessions were queued while it ran.

Nothing is pushed until you run `improve ship`.

### Uninstall

`python3 <plugin_root>/loop/install.py --uninstall` removes the `improve` command, `config.toml`, `plugin_root` and `python`, which turns the loop off. Notes, logs, the queue and the quarantine refs in your checkouts are kept. Add `--purge` to delete the whole state directory.

## Evaluate the plugin

Run the offline suite with Python 3.11 or later. The cases that run a real `bwrap` skip where unprivileged user namespaces are unavailable, for example under the AppArmor restriction on some CI runners. The Ubuntu CI leg installs `bubblewrap` and `socat`.

```sh
python3 -B -m unittest discover -s tests -v
```

See the [evaluation guide](evals/README.md) for test coverage and authorized model trials.

## License

[Apache License 2.0](LICENSE)
