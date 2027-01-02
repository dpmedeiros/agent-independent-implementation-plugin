# Improvement loop roadmap

This file says what to build next. It is the current record of the order and status of the loop's releases. Older
design files describe their status when they were written, so use this file where they differ.

The whole-loop review's first round found no path that publishes without a person; 0.21.1 fixed the failed reads and other faults it found and removed the code it found unused.

**Next: the [Verify first](improvement-loop-automation.md#verify-first) checks, then build 3 of [the design of evals for
each fix](improvement-loop-automation.md) (row 13 of [Releases](#releases)), in which `improve fix` runs the evals.
Build 1, the spending limit in the policy files, is built in 0.23.3, and build 2, in which fix runs follow the
implementation procedure, in 0.23.4. The maintainer approved the design and its six decisions on 2027-01-02.** On 2027-01-02 the maintainer split automatic merging (row 9) off into [a parked
draft](improvement-loop-merging.md), which waits for the evals builds. Three design and three security reviews covered
earlier texts of the evals design, and a last security review of its corrections passed. Last comes the pane that starts fixes (row 10). The final review rounds of the whole loop are still to run; the full suite passed on 0.21.4. Version 0.21.0 built [the pane](improvement-loop-reduction.md#5-release-8-a-pane-that-lists), build 5 of [the
order of the builds](improvement-loop-reduction.md#order-of-the-builds). `claude plugin validate` passed on it; it
hasn't been loaded or drawn in a session, and `claude plugin test` hasn't run. Version 0.21.4 marks the items of a
repo not added to the loop, wherever they are listed, and `improve ship` names what it skips there. Version 0.20.0 built Release 6, both of its builds, on the
recommended option of each of its three decisions. Its two [Verify first](improvement-loop-release-6.md#what-was-checked-by-running)
checks haven't run, and its tests stand in for `gh` and `claude`. Version 0.19.0 built the rest of
that design's second build, the [`ship` setting](improvement-loop-reduction.md#the-ship-setting), and its third, [an
instruction for `improve fix`](improvement-loop-reduction.md#4-release-7-an-instruction-is-an-argument). The change to
the fix run's prompt has had no model run. Version 0.18.0 built the start of the second build: `improve ship` pushes
one commit with a fixed message, opens a draft pull request on GitHub, settles it on a later run and merges nothing.
Its tests stand in for `gh`, so the design's two [Verify first](improvement-loop-reduction.md#verify-first) checks
against GitHub haven't run. The first build, cut 3 (no folders without git), is built in version 0.17.5. The maintainer
chose the reduction on 2027-01-01 ("1 to 5 is fine. Stop part b") and approved the design that day ("Approved"). It
replaces Release 5's Parts B to E and the designs of Releases 7 and 8: build nothing from those. The maintainer also decided that the loop merges nothing until a release brings automatic merging back
with a fresh review (row 9 of [Releases](#releases)), that follow-up 1 of the 0.16.5 security review is fixed, and that
its follow-ups 2 and 3 are closed as the user's environment. Part B's stopped work is on the branch
`claude/loop-release-5b` at `30ff36f`, unmerged. [The handoff](improvement-loop-handoff.md) still describes the earlier
plan.

**Before the reduction.** Release 5's Part A is built in version 0.17.0, as its row says. Release 4.6 is built in version
0.16.0; its row says which of its model evals have run. Release 4.5 is built and its paid runs have passed. Release 4.3 is complete. Release 4.4 waits for a
GitLab account.

**Fixed in 0.14.14.** The loop's prompt forbids a brief, a suggestion or a change that proposes another tool, command
or route past what Claude Code refused, unless the refusal or the user named it, and one that loosens a permission rule,
hook or setting to let a refused call through, unless nothing was written to block it. A review records what was refused
in `evidence`, and a fix run gives the rules to each change and reviewer subagent. The loop's code doesn't check them.

**Fixed in 0.14.15.** The review model defaults to the Claude Code alias `opus` in place of the pinned
`claude-opus-5-5`, so it follows the model Claude Code currently calls Opus. A `model` in `config.toml` still wins.

**Built in 0.23.2.** A fix run reviews its change under the `code-review` skill and
[review.md](../../skills/independent-implementation/references/review.md), in place of the prompt's own procedure of three
reviews that sent back major findings. Only a blocking finding sends a change back, and a step that needs a person
discards the change. Model evals that can't run are noted on the fix and don't block it. The run reads both files under the installed plugin's root. The maintainer said yes on
2027-01-01. No model run has checked it.

**Fixed in 0.14.6.** A path that git lists for a folder with a `.` or `..` part, or starting with `/`, makes the folder
unreadable (K10), so a hand-written index can't make the loop read or write outside it.

**Fixed in 0.14.4.** A folder whose `.gitignore` git takes from its index and whose object is missing is unreadable
(K10), so `improve apply <id> --undo` refuses before it writes, on every git version. From 0.14.7 that refusal, and
every other `apply` or `--undo` refusal for a folder that can't be read, also names the backup when the item has one.

**Fixed in 0.14.8.** `common.HARDENING` sets `core.fsmonitor=` and not `core.fsmonitor=false`: git 2.32 to 2.35 read
`false` as a program's name and ran a `false` found on `PATH`, which a repository's own file could be when an entry was
empty or relative. A git without the fix for CVE-2024-32465 ran a partial-clone checkout's
`remote.<name>.uploadpack` program when it fetched a missing object, and `GIT_NO_LAZY_FETCH` alone doesn't stop that
before git 2.44. `GIT_ALLOW_PROTOCOL=none` didn't stop a repository from running a program either, since `none` is an
ordinary transport name that `remote.<name>.vcs`, an alias, `help.autocorrect` or a `git-remote-none` file on an empty or
relative `PATH` entry can stand for. Every bounded read of a checkout (`common.BOUNDED_ENVIRONMENT`) and a review's two
clone fetches (`--upload-pack=GIT_ALLOW_PROTOCOL=<common.NO_TRANSPORT> GIT_NO_LAZY_FETCH=1 git-upload-pack`) now set
`GIT_ALLOW_PROTOCOL` to `common.NO_TRANSPORT`, 4096 slashes. Exec fails on a name that long with ENAMETOOLONG before git
looks for an alias or an autocorrection. A single slash is not enough: it fires through `help.autocorrect`. The value
relies on the system's path limit (PATH_MAX is 4096 on Linux and 1024 on macOS); macOS is untested. `improve show` diffed
in the configured checkout without the bounded environment, so a partial clone fetched with its configured upload-pack
program on any git. It now reads the diff with `common.checkout_git`: a diff that needs a missing object, or that passes
the limits of a bounded read, prints `the change can't be read: <reason>`.

**Fixed in 0.16.1.** A read that fails while `apply` makes its backup, and a permission error under a directory git
ignores, end in a refusal and no longer in a traceback. Such a refusal exits 1. A write that stops part way, at a link,
a file, a changed path or an OS error, names the backup when the item has one. `common.no_push_environment` sets
`GIT_SSH_COMMAND` to `/usr/bin/false` and not `false`, which git looked up on `PATH`, so an empty or `.` entry could run
a checkout's own `false`.

**Built in 0.17.0.** Release 5's Part A. `run_tests` counts the tests that ship's two unittest commands ran, and
`improve ship` ends every line about a fix with `; ship ran <n> tests`, `; ship ran no tests` or `; test count not
known`, and its pull request body with a `Tests:` line; nothing it says claims that no check or test ran, since an agent
or a git hook may have run some. `checks.is_loop_repo` reads the base manifest: only a repo named
`independent-implementation` had `github_only` changes then (a rule since removed), and elsewhere the same paths were
protected as `changes protected path <path>`. `common.CHECK_RULES` is 5.

**Fixed in 0.16.5.** The loop started `bwrap`, `sandbox-exec`, `gh`, `git`, `claude` and `socat` by name, often in a
checkout or an agent's worktree, so an empty or relative `PATH` entry (`.`, `tools`) ahead of the real folder could
run a file of that name from the branch or the checkout, outside the sandbox. `improve` and the installer now call
`common.keep_absolute_path_entries` first, which drops every entry that isn't an absolute path; a `PATH` left with none
becomes `/dev/null`, and an unset one stays unset. The installed launcher (`loop/launcher.py`) no longer starts `cat`
or any program by name: it reads `python` and `plugin_root` with the shell's own `read` and runs Python, whose
`improve.py` cleans `PATH` itself. Existing installs get the new launcher at the next Claude Code session start after
the update: the hook of the recorded copy of the plugin replaces the earlier launcher, silently, when it is a regular
file whose bytes are the earlier text. Until then, and wherever the file was edited or is a link, the old launcher
stays and still runs a `cat` found on `PATH`; running the installer again replaces it.

## Follow-ups from 0.14.7 and 0.14.8

Recorded on 2026-12-31, with their outcomes.

1. **`improve ship` can run an agent-edited script** through your own git configuration's filter programs and merge
   drivers. The maintainer accepted this on 2026-12-31 as the user's own configuration, not a defect to fix. No design
   guards against the user's own git configuration. Accepted risk (O68): Release 5 keeps it, and
   `improvement-loop-ship-programs.md` is withdrawn.
2. **A bundle URL bypassing the blocked transport** was investigated and refuted: the transport was blocked on git
   2.32.0 and 2.43.0.
3. **macOS is untested** for `common.NO_TRANSPORT`, which relies on PATH_MAX, and for the `GIT_SSH_COMMAND` value
   `/usr/bin/false`. It waits for the maintainer's machine.
4. **Test gaps: closed.** The old-git tests now refuse a binary not named `git`, and are still skipped unless
   `LOOP_TEST_OLD_GIT` is set. `improve show` past a read limit is tested. The mid-write refusal of `apply` for a folder
   that can't be read is tested, and those cases skip as root.
5. **Refusals of `apply` and `--undo` that predate 0.14.7:** fixed in 0.16.1.
6. **`GIT_SSH_COMMAND=false`:** fixed in 0.16.1.

## Follow-ups from the 0.16.5 security review

Found on 2027-01-01. None is still open.

1. **An empty or relative `PYTHONPATH` entry** could make Python import a checkout's file when `improve` ran there,
   before `common.keep_absolute_path_entries` had run. The maintainer decided on 2027-01-01 to fix it. **Fixed in
   0.17.4.** Every entry that isn't absolute is dropped, absolute ones stay in order and an unset variable stays unset.
   The launcher, the `SessionStart` registration and the setup skill's commands do it in `sh` before Python starts
   (`loop/pythonpath.sh`), and
   `improve.py` and `install.py`, started directly, before their other imports (`loop/pythonpath.py`), so no program
   the loop starts gets such an entry. Existing installs get the new launcher as in 0.16.5. Not covered: on a start of
   `python3` that doesn't go through the launcher, the hook command or the setup skill's commands, Python's own startup
   modules (such as `encodings` and `sitecustomize`) are imported before the loop can clean anything. The `routing.py`
   hook, which is not part of the loop, is not covered either.
2. **`python3` in `hooks/hooks.json` is started by name**, so the hook runs whatever `python3` the session's `PATH`
   finds first. Closed on 2027-01-01 by the maintainer as the user's environment.
3. **A relative `XDG_STATE_HOME` at install time** is written into the launcher and the units without being made
   absolute, so the `improve` command then depends on the directory it is started from, and runs what the `python` and
   `plugin_root` files there name. Older than this change; not fixed. Closed on 2027-01-01 by the maintainer as the user's environment.

## Releases

Build them in this order. "Main design" is [the redesign](improvement-loop-redesign.md).

| Release | What it adds | Status | Design | Before its build starts |
| --- | --- | --- | --- | --- |
| 1 to 4.2 | Items, session selection, the timer, counting repeats, shipping to any git remote | Built; 4.2 is version 0.7.0 | [Main design](improvement-loop-redesign.md#14-delivery-plan), [Release 4](improvement-loop-release-4.md) | Nothing |
| 4.3 | Any git repo with an `origin`; fixes only on request; folders without git or `origin`; an optional marketplace; cleanup and `improve clear` | Built. Part A, the rebuilt import and limits, in version 0.8.0; B, any git repo, in 0.10.0; E, fixes only on request with the issues file, briefs and associated files, in 0.12.1; D, cleanup and `improve clear`, in 0.12.2; C, folders without git or `origin`, `improve apply` and suggestions, in 0.12.3 | [Release 4.3](improvement-loop-release-4.md#release-43-any-repo) | Nothing. Paid runs: B's runs 1 and 3 passed (pull request #94). Part E's run E1 failed at commit `0366fb7` on 2026-12-30; after the matching rule changed (O52), E1 and E2 passed at `db0a6d4`. Part C's run 2 passed on 2026-12-30 on Haiku at commit `a0ef7c4`, with a subagent on Sonnet as the maintainer had accepted, for $0.07. No start that O31 allows is left |
| 4.4 | Merge requests on GitLab | Postponed by the maintainer on 2026-12-30: there is no GitLab account to test with. Release 4.5 goes first | [Plan](improvement-loop-release-4.md#release-44-merge-requests-on-gitlab) | A GitLab account. Then write its design, and test the push option on a real GitLab project |
| 4.5 | A check for problems that return after a fix, and a cost record | Built, and its paid runs have passed. Part 1, the repeat check, is in version 0.12.4, and part 2, the cost record, in 0.14.2. Version 0.14.2 also fixes the loop's import crash on Python 3.11 to 3.13 | [Release 4.5](improvement-loop-release-4-5.md) | Nothing. Paid runs: S1 and S2 (O35) passed on 2026-12-31 on Haiku at commit `a9850ce`, for $0.011 each. No start that O35 allows is left |
| 4.6 | A review may diagnose that a project's hooks, permissions or settings caused a problem, and propose the change in its finding. It changes no project file, and preparing such fixes isn't part of it | Built in version 0.16.0. Paid runs on 2026-12-31 at `94c9cc8`, on Haiku: E1 passed ($0.023), C2 passed ($0.168, its reviewer on Opus), and 10 of the 15 `loop-refusal` replays passed ($0.071); the five failures led to one prompt sentence and completed case facts in 0.16.1. Not run yet: the 15 replays again, one start of E2 (O94) and O53's two review runs, because the cloud session of 2027-01-01 had no Claude login. The design was updated for #113's refusal rules and #114's default review model, re-reviewed in three rounds and passed on 2026-12-31. It changes what a review records about a project's hooks, permissions and settings and what `improve show` prints, and no file in a repo | [Release 4.6](improvement-loop-release-4-6.md) | Nothing to build. Model evals still to run, all on Haiku, each after the maintainer's yes, which O53 to O55 give except for the next release case: O53's two review runs, the five `loop-refusal` cases with three runs each, one start each of E1 and C2 of the repeats case, and the next release case replayed. The starts so far add these lines to the maintainer's own ledger: `{"kind": "real", "run": "E1", "world": "world-E1", "at": "2026-12-31T22:56:39.913586+00:00"}` and `{"kind": "real", "run": "C2", "world": "world-C2", "at": "2026-12-31T23:00:08.543689+00:00"}`. E2 continues E1's finished world and O53 has its own runner; both were in `docs/design/handoff-files/` at commit `c7a976c` and are no longer in the tree |
| 5 | Approvals, and shipping without the user where a repo allows it. **Parts B to E are replaced by the reduced design** | Part A is built in version 0.17.0: every line ship prints for a fix says how many tests ship ran, or that it ran none or doesn't know the count, and only the repo whose manifest names this plugin holds the loop's files as its own. Parts B to E are not to be built from this design: the reduced design's build 1, cut 3, is built in version 0.17.5, its build 2 in `improve ship` in 0.18.0 and the `ship` setting in 0.19.0, and row 9 takes the merge. The design passed its independent review in round 5, at `c90236d`, on 2027-01-01 | [Release 5](improvement-loop-release-5.md), Part A only; [the reduced design](improvement-loop-reduction.md) for the rest | The reduced design's "Verify first" checks, not run yet |
| 6 | Plugin upgrades after a merge, lines about plugins the marketplace added, removed or moved, and cloning plugin repos at install | Built in version 0.20.0 from the design written again on 2027-01-01, which replaces the earlier approved one (O102). The maintainer accepted its three decisions that day ("Accept all three"). That design's one review asked for changes, and no design review checked the corrections | [Release 6](improvement-loop-release-6.md) | Nothing to build. Its "Verify first" checks, in a container and on GitHub, haven't run |
| 7 | Instructions to the loop, and discussions about an item. **Replaced by the reduced design** | The instruction is built in version 0.19.0, from the reduced design. Nothing is built from this design, which passed its independent review in round 4, on 2027-01-01 | [An instruction is an argument](improvement-loop-reduction.md#4-release-7-an-instruction-is-an-argument) | The reduced design's builds 1 and 2. It is build 3. There are no discussions, so `improve report` needs no line about them (U7) |
| 8 | The mod, which shows the loop's items inside Claude Code. **Replaced by the reduced design** | The reduced design's pane is built in version 0.21.0. The maintainer saw it draw in Claude Code 2.1.358 on 2027-01-01 (counts, List, rows, Pause). Nothing is built from this design, which passed its independent review in round 5, on 2027-01-01 | [A pane that lists](improvement-loop-reduction.md#5-release-8-a-pane-that-lists) | Nothing to build. It was build 5. The prototype gate's results are in [the earlier design](improvement-loop-release-8.md) |
| 11 (number and place proposed) | `improve show` says when a fix is behind its target branch. The maintainer on 2027-01-01: "improve show should be able to indicate that a fix is out of date with the current changes on the target branch. there should be a command to reconcile or rebase onto a different branch. these can be improvements added to the plan" | Built in 0.22.0: a `base:` line in `improve show` that counts the commits the fix is behind the default branch, without a fetch. Since 0.23.0 it counts against the fix's own target | [Fixes behind their target branch](improvement-loop-stale-fixes.md) | Nothing |
| 12 (number and place proposed) | A command to reconcile a fix with its target branch or rebase it onto a different branch. The maintainer on 2027-01-01: "improve show should be able to indicate that a fix is out of date with the current changes on the target branch. there should be a command to reconcile or rebase onto a different branch. these can be improvements added to the plan" | `improve fix <id> --rebase [<branch>]`, which the maintainer chose on 2027-01-01 ("Yes, improve fix <id> --rebase"), approving the design that day ("Approve, build both parts"). Built, in two builds. 0.22.0: a plain git rebase onto the default branch first, and a fix run only on a conflict. 0.23.0: a named branch, stored on the fix for `improve show`, its checks, fix runs and `improve ship` | [Fixes behind their target branch](improvement-loop-stale-fixes.md) | The design's remaining "Verify first" check |
| 9 (number proposed; built after 11 and 12) | Automatic merging: a `merge` setting for a repo, with a Claude review in a run of its own that reads the exact commit before the loop merges it. The maintainer on 2027-01-01: "add it back in with automerge which needs to come with a release on the plan" | Parked. Drafted on 2027-01-02 together with row 13, and split off that day by the maintainer's decision. Not approved, and reviewed only in earlier forms. It is to be redesigned after the evals builds have produced real costs and false-alarm rates. It takes the merge half of "Autonomous delivery" below, and what is still needed of Release 5's Part E and its gate (N16, N18 to N21) | [Automatic merging, a parked draft](improvement-loop-merging.md) | The three builds of row 13, released and used. Then a new design, its reviews, and the maintainer's approval of it |
| 13 (number and place proposed) | Evals for each fix, in `improve fix`: a guidance fix brings its own eval case, and once the fix run ends, the same command runs that case and the ones its reviewers named, within a spending limit from the policy files. A fix whose evals don't pass is held, and `improve ship` skips it unless the user overrides that. The maintainer on 2027-01-01: "There's no way to have the fix tool set a eval budget for each fix?" and "Ok we should add to the plan. My end goal is an entirely automated fix loop so that sessions just keep getting better". On 2027-01-02 the maintainer chose "At fix": "Evals run once the fix run ends, under the question fix already asks. Ship stays free of token spend". On the set: "Maybe we should target which evals get run to the fix since this could get unwieldy and expensive with time". On tests: "I was assuming we use independent-implementation skill for everything, which requires this" | Designed on 2027-01-02. Three design and three security reviews were used on earlier texts, and a security review of the last corrections passed. Approved by the maintainer on 2027-01-02. Since 0.23.2 a fix run notes the evals it could not run and doesn't stop for them. The design's build 1, the policy files' key `evals.max_cost_usd`, is built in 0.23.3. Its build 2, which moves the fix run to the implementation procedure, is built in 0.23.4 and has had no model run; its build 3 runs the evals | [Evals for each fix](improvement-loop-automation.md) | Its "Verify first" checks, for builds 2 and 3 |
| 14 (number and place proposed) | The timer starts fixes: it picks one open finding with a planned change, in a repo with `ship = "merge"`, and runs the flow of `improve fix` for it without a person | Not designed, and not approved. It reverses O46, the maintainer's answer on 2026-12-30 to preparing fixes unasked: "No. Don't waste the users tokens". Its design has to settle a dollar limit for a day and one for the fix run, one try for each finding, the user's `git` and `gh` logins in the systemd service, and who looks when a merge was wrong | None yet | Rows 13 and 9, and the maintainer's [decision 3 of the parked draft](improvement-loop-merging.md#decisions-for-the-maintainer) |
| 10 (number proposed; last, by the maintainer on 2027-01-01: "I would make it dead last after we have worked everything else out") | Choosing from the pane: the user moves through the findings, views one, and selects what to fix, inside Claude Code. The maintainer on 2027-01-01: "in a future phase: let's allow the user to navigate and view the findings and select what to fix from the UI" | Not designed. The reduced pane starts no fix, so this reopens that part of its paragraph, and the earlier Release 8 design's rules for buttons that run loop commands | None yet | Everything else on this plan. Then its design, with a reduction review |

The Release 4.3 design lists what it moved, under "What is removed" and O30.

## Before any build

1. Follow the [rules that apply to every release](improvement-loop-redesign.md#rules-that-apply-to-every-release). A merge needs the maintainer's authorization.
1. Build on the branch `improvement-loop`, and open the pull request against it: `main` no longer holds the loop. A loop release stays on that branch. Don't merge it to `main`, and don't move the marketplace or a companion pin to it, whatever the rules above or a release's design say. `main` has its own versions from 0.11.0 on. It was merged into `improvement-loop` at 0.14.1, so loop releases no longer use a separate 0.12.x line: each takes a later version than the one the branch holds. Ask the maintainer which version a new loop release takes.
1. Check open pull requests and remote branches for work on the same release.
1. Read the release's design, and settle anything its row lists.
1. Get an independent design review of the design as it will be built. A review recorded for that text counts.
1. Ask the maintainer before a paid model run the design doesn't already allow.

## After Release 8

The maintainer decided on 2026-12-25 to deliver every release above first. Only item 4 below has a design.

1. **Skill re-checks, in the first release after 8.** When models change, test whether each enabled skill or plugin still
   helps, and recommend keeping, changing or retiring it. A skill can have versions for different models.
2. **Autonomous delivery, in a later release.** Agents resolve review findings and merge without a person, where the
   user chose that. Changes to hooks, permissions and settings need a separate opt-in. Its merge half is row 9 of
   the table above, whose parked draft proposes [what must pass](improvement-loop-merging.md#what-must-pass) before a
   merge in a repo that has no CI.
   The maintainer on 2027-01-01 named the end goal: "an entirely automated fix loop so that sessions just keep getting
   better". Row 13 is its eval half.
3. **A test command for each repo (proposed on 2026-12-31, not decided).** Ship and fix runs find only Python's
   `unittest` tests under `tests/`. A setting in `config.toml` would let a repo in another language name its own command.
   To settle in its design: who may set it, how its tools and packages reach the sandbox, which has no network, and
   its time limit.
4. **The timer on macOS.** Reviews there run only by hand. The [main design](improvement-loop-redesign.md#11-the-timer)
   describes the timer, but the maintainer decided on 2026-12-24 to leave it out until it is tested on a Mac. Before its
   build: M15 and M16 of [the checks to run on a Mac](improvement-loop-redesign.md#153-to-test-on-a-mac).
5. **A first report from past sessions.** Within a minute of the install and without a model call, show the mistakes
   that repeat in the sessions already on the computer, each with a suggested fix. It would change P4, which reviews
   only sessions active after the install, so the maintainer decides that first. The hard part is to tell a repeated
   mistake from an ordinary failing test, with almost no false findings.
6. **Codex.** Read Codex sessions as well as Claude Code's. It would change D17, which leaves Codex out because the
   loop's hooks, sandbox and scheduler exist only for Claude Code, so the maintainer decides that first.
7. **Item tokens (dropped from Release 5 by O66).** A finding's random token, written `Improvement-Loop-Item: <token>`
   in a pull request the user opened, so that `improve` finds the pull request and moves the item to `resolved`, and
   back to `open` if it closes unmerged (D4, P6; [the main design](improvement-loop-redesign.md#67-transitions-and-rules)).
   Release 5 doesn't build it.

The maintainer asked on 2026-12-31 to add items 4 to 6 to this plan, and item 7 by O66. P4 and D17 stand until they
are changed.

## Keeping this current

Update this file in the same pull request as the work: the release's row, and the **Next** line when the next step
changes. When only part of a release is built, name the parts that are done.
