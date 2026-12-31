# Improvement loop roadmap

This file says what to build next. It is the current record of the order and status of the loop's releases. Older
design files describe their status when they were written, so use this file where they differ.

**Next: Release 4.6.** Its design's review rounds 1 to 4 each required changes, and round 5 passed on 2026-12-31; the
maintainer had it merged that day. It isn't built. Before a build, update the design and get it reviewed again for
#113's refusal rules in `loop/prompt.md`, which are wider than its ban, and #114's `opus` default review model. Building
then needs the maintainer's yes and a version, and its paid runs a separate yes. Release 4.5 is built and its paid runs
have passed. Release 4.3 is complete. Release 4.4 waits for a GitLab account.

**Fixed in 0.14.14.** The loop's prompt forbids a brief, a suggestion or a change that proposes another tool, command
or route past what Claude Code refused, unless the refusal or the user named it, and one that loosens a permission rule,
hook or setting to let a refused call through, unless nothing was written to block it. A review records what was refused
in `evidence`, and a fix run gives the rules to each change and reviewer subagent. The loop's code doesn't check them.

**Fixed in 0.14.15.** The review model defaults to the Claude Code alias `opus` in place of the pinned
`claude-opus-5-5`, so it follows the model Claude Code currently calls Opus. A `model` in `config.toml` still wins.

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

## Follow-ups from 0.14.7 and 0.14.8

Recorded on 2026-12-31 and not started. None has a design or a place in the release order. The maintainer decides which
to take, and when.

1. **Open defect: `improve ship` can run an agent-edited script.** It runs the filter programs and merge drivers that
   your own git configuration names (`filter.<name>.clean`, `merge.<name>.driver` and the like, selected by
   `.gitattributes`). When such a command is a script inside the repository, an agent's branch can edit it, and ship
   runs it outside the sandbox. A configured clean filter running during ship was reproduced; the edited script was
   not.
2. **Unverified: a bundle URL may bypass the blocked transport.** A reviewer believes, from git's source, that a
   promisor URL naming a local bundle file doesn't check `GIT_ALLOW_PROTOCOL`, so a git without `GIT_NO_LAZY_FETCH`
   would read it and then run automatic gc with the repository's configuration. Try it first. If it runs a program,
   `-c gc.auto=0 -c maintenance.auto=false` in `common.HARDENING` may close it.
3. **macOS is untested** for `common.NO_TRANSPORT`, which relies on PATH_MAX.
4. **Test gaps.** Nothing runs the old-git cases unless `LOOP_TEST_OLD_GIT` is set, and with a binary not named `git`
   they can pass without testing it. No test takes `improve show` past a read limit. No test reaches the mid-write
   refusal of `apply` for a folder that can't be read.
5. **Refusals of `apply` and `--undo` that predate 0.14.7.** A read error while the backup is made, or a permission
   error under a directory git ignores, can end in a traceback. A write that stops at a link, a file or an OS error
   doesn't name the backup.
6. **`GIT_SSH_COMMAND=false`** in `common.no_push_environment` is a bare program name, found on `PATH`. The agent and
   ship's tests get it inside a sandbox.

## Releases

Build them in this order. "Main design" is [the redesign](improvement-loop-redesign.md).

| Release | What it adds | Status | Design | Before its build starts |
| --- | --- | --- | --- | --- |
| 1 to 4.2 | Items, session selection, the timer, counting repeats, shipping to any git remote | Built; 4.2 is version 0.7.0 | [Main design](improvement-loop-redesign.md#14-delivery-plan), [Release 4](improvement-loop-release-4.md) | Nothing |
| 4.3 | Any git repo with an `origin`; fixes only on request; folders without git or `origin`; an optional marketplace; cleanup and `improve clear` | Built. Part A, the rebuilt import and limits, in version 0.8.0; B, any git repo, in 0.10.0; E, fixes only on request with the issues file, briefs and associated files, in 0.12.1; D, cleanup and `improve clear`, in 0.12.2; C, folders without git or `origin`, `improve apply` and suggestions, in 0.12.3 | [Release 4.3](improvement-loop-release-4.md#release-43-any-repo) | Nothing. Paid runs: B's runs 1 and 3 passed (pull request #94). Part E's run E1 failed at commit `0366fb7` on 2026-12-30; after the matching rule changed (O52), E1 and E2 passed at `db0a6d4`. Part C's run 2 passed on 2026-12-30 on Haiku at commit `a0ef7c4`, with a subagent on Sonnet as the maintainer had accepted, for $0.07. No start that O31 allows is left |
| 4.4 | Merge requests on GitLab | Postponed by the maintainer on 2026-12-30: there is no GitLab account to test with. Release 4.5 goes first | [Plan](improvement-loop-release-4.md#release-44-merge-requests-on-gitlab) | A GitLab account. Then write its design, and test the push option on a real GitLab project |
| 4.5 | A check for problems that return after a fix, and a cost record | Built, and its paid runs have passed. Part 1, the repeat check, is in version 0.12.4, and part 2, the cost record, in 0.14.2. Version 0.14.2 also fixes the loop's import crash on Python 3.11 to 3.13 | [Release 4.5](improvement-loop-release-4-5.md) | Nothing. Paid runs: S1 and S2 (O35) passed on 2026-12-31 on Haiku at commit `a9850ce`, for $0.011 each. No start that O35 allows is left |
| 4.6 (proposed) | A review may diagnose that a project's hooks, permissions or settings caused a problem, and propose the change in its finding. It changes no project file, and preparing such fixes isn't part of it | Designed on 2026-12-31. Review rounds 1 to 4 each required changes, and round 5 passed on 2026-12-31; the maintainer had it merged that day. Not built. It changes what a review records about a project's hooks, permissions and settings and what `improve show` prints, and no file in a repo. The maintainer wants them in their own small release before the loop goes into full use. Its number and its place, after 4.5 and before 5, are proposed | [Release 4.6](improvement-loop-release-4-6.md) | Update the design for two later changes: the refusal rules that pull request #113 adds to `loop/prompt.md` are wider than this design's ban, since they also cover fix runs, loosening a guard and routes the user names, and pull request #114 makes the `opus` alias the default review model in place of `claude-opus-5-5`, and get it independently reviewed again. The build needs the maintainer's yes and a version. Paid runs: per O53, at most two on Haiku after the build, started only after a separate yes from the maintainer |
| 5 | Approvals, and shipping without the user where a repo allows it | Designed before 4.3 to 4.5 | [Main design](improvement-loop-redesign.md#release-5-approvals-and-automatic-shipping) | Per O46, no repo prepares a fix unasked: `pr` and `merge` push or merge only a fix the user asked for with `improve fix`. Update the design: add what 4.3 moved here (hold windows, `repos set`, `push_reason` and the `github_only` rewording) and the cost record for its gate run. Decide the proposal of 2026-12-31 on what ship says when no tests ran, at the start of this release's section. Before `push_reason` is written, settle whether the protected `scripts/` row matches at any depth. Run its "Verify first" checks |
| 6 | Marketplace pins and plugin upgrades after a merge | Designed before 4.3 to 4.5 | [Main design](improvement-loop-redesign.md#release-6-marketplace-and-upgrades) | Update the design: add what 4.3 moved here (cloning repos for the user, delivery kinds). Run its "Verify first" checks |
| 7 | Instructions to the loop, and discussions about an item | Designed before 4.3 to 4.5 | [Main design](improvement-loop-redesign.md#release-7-instructions-and-discussions) | Update the design: drop asking for an early fix through `answer`, which `improve fix` does (O42); add questions in notes, moved from 4.3, and the cost record for its model runs. Once discussions exist, `improve report` needs its line saying discussions aren't counted (U7). Run its "Verify first" checks |
| 8 | The mod, which shows the loop's items inside Claude Code | Designed before 4.3 to 4.5 | [Main design](improvement-loop-redesign.md#release-8-the-mod) | Update the design. Pass the [prototype gate](improvement-loop-redesign.md#106-prototype-gate), which needs the maintainer |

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
   user chose that. Changes to hooks, permissions and settings need a separate opt-in. Release 5 keeps its current
   rules (O6, O9, D11). Still open: what must pass before a merge in a repo that has no CI.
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

The maintainer asked on 2026-12-31 to add items 4 to 6 to this plan. P4 and D17 stand until they are changed.

## Keeping this current

Update this file in the same pull request as the work: the release's row, and the **Next** line when the next step
changes. When only part of a release is built, name the parts that are done.
