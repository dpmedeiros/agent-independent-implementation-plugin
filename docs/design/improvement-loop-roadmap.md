# Improvement loop roadmap

This file says what to build next. It is the current record of the order and status of the loop's releases. Older
design files describe their status when they were written, so use this file where they differ.

**Next: part C of Release 4.3**, folders without git and git repos with no `origin` (O36, O38). Part D, cleanup with the
findings window and `improve clear` (O43, O50), is built in version 0.12.2, and part E, fixes only on request, with the
issues file and briefs (O42 to O45), in 0.12.1.

## Releases

Build them in this order. "Main design" is [the redesign](improvement-loop-redesign.md).

| Release | What it adds | Status | Design | Before its build starts |
| --- | --- | --- | --- | --- |
| 1 to 4.2 | Items, session selection, the timer, counting repeats, shipping to any git remote | Built; 4.2 is version 0.7.0 | [Main design](improvement-loop-redesign.md#14-delivery-plan), [Release 4](improvement-loop-release-4.md) | Nothing |
| 4.3 | Any git repo with an `origin`; fixes only on request; folders without git or `origin`; an optional marketplace; cleanup and `improve clear` | Part A, the rebuilt import and limits, is built in version 0.8.0, part B, any git repo, in 0.10.0, and part E, fixes only on request with the issues file, briefs and associated files, in 0.12.1, and part D, cleanup and `improve clear`, in 0.12.2. Part C isn't built | [Release 4.3](improvement-loop-release-4.md#release-43-any-repo) | Build C as its own pull request. Parts C and D had their independent design review on 2026-12-30, and its corrections are in the design. Part E's paid run E1 was made on 2026-12-30 on Haiku at commit `0366fb7` and failed. The review found the script defect and saved a brief but made no branch. It judged the finding a new issue, not #1, because the source and place differed, and recorded it as new. Per O47, E2 wasn't run, since it needs E1 to pass. The maintainer then changed the matching rule (O52) and authorized one more E1 start, and one E2 start only if E1 passes. Both were run on 2026-12-30 on Haiku at commit `db0a6d4` and passed their graders: E1 matched #1 and replaced its brief with one for the script, and E2's fix run prepared a branch that waits for the user, because it changes a script. C carries paid run 2 of the design's table, which the repeats case doesn't have yet. B's runs 1 and 3 were made and passed, as pull request #94 records, so one of the three starts that O31 allows is left. On 2026-12-30 the maintainer accepted that run 2 may start a subagent on Sonnet, as E2 did |
| 4.4 | Merge requests on GitLab | Postponed by the maintainer on 2026-12-30: there is no GitLab account to test with. Release 4.5 goes first | [Plan](improvement-loop-release-4.md#release-44-merge-requests-on-gitlab) | A GitLab account. Then write its design, and test the push option on a real GitLab project |
| 4.5 | A check for problems that return after a fix, and a cost record | Designed, not built | [Release 4.5](improvement-loop-release-4-5.md) | Nothing: its "Verify first" checks were made on 2026-12-30, and the design records them |
| 4.6 (proposed) | A review may propose fixes to a project's hooks, permissions and settings. The owner sees the diff before any merge | Planned, not designed. Its number and its place, after 4.5 and before 5, are proposed. Release 4.3's design covers `CLAUDE.md`, `AGENTS.md` and `.claude/skills/` in an ordinary repo, but doesn't name hooks, permissions or settings. The maintainer wants them in their own small release before the loop goes into full use | Not written | Write its design. Get it independently reviewed |
| 5 | Approvals, and shipping without the user where a repo allows it | Designed before 4.3 to 4.5 | [Main design](improvement-loop-redesign.md#release-5-approvals-and-automatic-shipping) | Per O46, no repo prepares a fix unasked: `pr` and `merge` push or merge only a fix the user asked for with `improve fix`. Update the design: add what 4.3 moved here (hold windows, `repos set`, `push_reason` and the `github_only` rewording) and the cost record for its gate run. Before `push_reason` is written, settle whether the protected `scripts/` row matches at any depth. Run its "Verify first" checks |
| 6 | Marketplace pins and plugin upgrades after a merge | Designed before 4.3 to 4.5 | [Main design](improvement-loop-redesign.md#release-6-marketplace-and-upgrades) | Update the design: add what 4.3 moved here (cloning repos for the user, delivery kinds). Run its "Verify first" checks |
| 7 | Instructions to the loop, and discussions about an item | Designed before 4.3 to 4.5 | [Main design](improvement-loop-redesign.md#release-7-instructions-and-discussions) | Update the design: drop asking for an early fix through `answer`, which `improve fix` does (O42); add questions in notes, moved from 4.3, and the cost record for its model runs. Run its "Verify first" checks |
| 8 | The mod, which shows the loop's items inside Claude Code | Designed before 4.3 to 4.5 | [Main design](improvement-loop-redesign.md#release-8-the-mod) | Update the design. Pass the [prototype gate](improvement-loop-redesign.md#106-prototype-gate), which needs the maintainer |

The Release 4.3 design lists what it moved, under "What is removed" and O30.

## Before any build

1. Follow the [rules that apply to every release](improvement-loop-redesign.md#rules-that-apply-to-every-release). A merge needs the maintainer's authorization.
1. Build on the branch `improvement-loop`, and open the pull request against it: `main` no longer holds the loop. A loop release stays on that branch. Don't merge it to `main`, and don't move the marketplace or a companion pin to it, whatever the rules above or a release's design say. `main` has its own versions from 0.11.0 on, but `improvement-loop` now uses 0.12.x, so `main` skips 0.12. Ask the maintainer which version a new loop release takes.
1. Check open pull requests and remote branches for work on the same release.
1. Read the release's design, and settle anything its row lists.
1. Get an independent design review of the design as it will be built. A review recorded for that text counts.
1. Ask the maintainer before a paid model run the design doesn't already allow.

## After Release 8

The maintainer decided on 2026-12-25 to deliver every release above first. Neither item below has a design yet.

1. **Skill re-checks, in the first release after 8.** When models change, test whether each enabled skill or plugin still
   helps, and recommend keeping, changing or retiring it. A skill can have versions for different models.
2. **Autonomous delivery, in a later release.** Agents resolve review findings and merge without a person, where the
   user chose that. Changes to hooks, permissions and settings need a separate opt-in. Release 5 keeps its current
   rules (O6, O9, D11). Still open: what must pass before a merge in a repo that has no CI.

## Keeping this current

Update this file in the same pull request as the work: the release's row, and the **Next** line when the next step
changes. When only part of a release is built, name the parts that are done.
