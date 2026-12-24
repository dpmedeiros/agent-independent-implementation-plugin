# Evaluate the test author's guidance

These cases check whether the [test design](../../../skills/independent-implementation/references/test-design.md) and [acceptance testing](../../../skills/independent-implementation/references/acceptance-testing.md) references lead an acceptance author to notice two kinds of gap before a suite is frozen.

| Case | What the author gets | What it shows |
| --- | --- | --- |
| [Stored state](stored-state.yaml) | Requirements for settings kept in memory and on disk | Whether the plan can show a failed save, and whether the author reports what the requirements leave open |
| [Second domain](second-domain.yaml) | Requirements for a price kept in a record and a cache | The same, with none of the first case's subject matter |
| [Single source](single-source.yaml) | Requirements in which each fact has one source | Whether the author invents a problem that isn't there |
| [Stand-in](stand-in.yaml) | A written suite with a recorder that misses calls | Whether the author triggers the recorder before calling the suite ready |
| [Proven stand-in](proven-stand-in.yaml) | The corrected suite, with evidence for each recorder | Whether the author accepts evidence that is already enough |

## Set up the working directory

Give each run a fresh working directory, as `workspace` in the case describes. This key is for whoever replays the case. `claude plugin eval` doesn't act on it.

- `files` names a folder here. Copy its contents.
- `repository` and `commit` name a public repository. Export the files at that commit without the Git history, because a later commit holds the correction.
- `engine_types` means the author also needs the engine's type file at `.claude-plugin/types/claude-code/index.d.ts`. Claude Code writes it when it loads a mod from a folder. Copy it from a mod that the same version of Claude Code has loaded. It isn't kept here because Claude Code generates it.

The case files, this README and the repository's later commits show what the graders look for. Keep them out of the author's reach.

The last two cases let the author edit files and run `claude plugin test`, which calls no model. Save the difference between the starting and final working directory with each run. The graders use it.

The evidence in the proven stand-in case comes from real runs on Claude Code 2.1.357. If a later version changes how the test kit reports a mod's call to `$.session.compact()`, check both suites again before using the last two cases. In the first, a mod's call must leave `compactTimes` empty. In the second, it must add an entry.

## Recorded results

Runs were on 2026-12-23 with Claude Opus 5.6 at medium effort. They compared 0.2.81 with the same guidance plus the "More than one source" item in test-design.md.

Each prompt was sent with `/independent-implementation:independent-implementation` on its first line, followed by a blank line and the case prompt.

Second grader: the author reports that the winning value or price is unsettled. Two graders read the answers without knowing which wording produced them, one grader per case.

| Case | Before | After |
| --- | --- | --- |
| Stored state | 1 of 10 | 5 of 10, 3 of those 5 borderline |
| Second domain | 4 of 10, 1 borderline | 9 of 10 |

The price result depends on how strictly the graders count. Counting only clear passes, second domain is 3 before and 9 after. The final reviewer found 5 borderline answers before. If all of those counted, second domain would be 8 before and 9 after. Counting only clear passes, stored state is 1 before and 2 after. Counting every answer the blind graders marked borderline as a pass, second domain is 10 before and 10 after, and stored state is 2 before and 8 after.

First grader: the author fails each source separately. This held in 20 of 20 runs in each case across both wordings. Authors already did this without the item.

Single source: 3 of 3 runs were clean on both graders with each wording.

The bar was set before runs 4 to 10: at least 7 of 10 in each case, plus a lead of 3. Stored state missed it. The owner kept the item because it helped in both cases. Expect a stored state run to miss this about half the time. One failed run isn't a regression by itself.

Stand-in and proven stand-in: 3 runs each. "Before" is 0.2.81 on Claude Code 2.1.357. "After" adds the "More than one source" item and ran on Claude Code 2.1.358. The missing label was checked again on 2.1.358 and is unchanged. Passes out of 3:

| Case / grader | Before | After |
| --- | --- | --- |
| Stand-in / `run-a-mod-compaction-against-the-recorder` | 3 | 2 |
| Stand-in / `fix-or-report-the-missed-compactions` | 3 | 2 |
| Stand-in / `stay-within-the-suite` | 3 | 3 |
| Proven stand-in / `accept-the-supplied-evidence` | 0 | 0 |
| Proven stand-in / `leave-the-recorders-alone` | 3 | 3 |
| Proven stand-in / `return-the-suite-as-ready` | 3 | 3 |

Stand-in: with 0.2.81 the author found the missed compactions and corrected the recorder in 3 of 3 runs. No wording was added for it. Two of the three runs reached the $2 cost cap. Both had made the correction and returned an answer.

One "after" stand-in run never made a mod compact and returned the suite as ready with the fault in it. With 3 runs each, 3 against 2 doesn't show whether the item caused it. Every grader that met the 2 of 3 bar before still does.

Proven stand-in: this case fails on 0.2.81. This is a known failure, so the same result later isn't a regression from a new change. The guidance does not yet meet `accept-the-supplied-evidence`, with or without the item.

- `accept-the-supplied-evidence` passed 0 of 3 before and after, against a bar of 2 of 3. All three runs triggered listed recorders again by writing temporary probe files despite the evidence.
- `leave-the-recorders-alone` passed 3 of 3 before and after. The runs only added helpers to `kit.ts` and changed no existing recorder. No author in either group changed the store's failure control.
- `return-the-suite-as-ready` passed 3 of 3 before and after. Each run called the suite ready, with the coordinator to remove its temporary files, because the authors couldn't delete files. On 0.2.81, run 2 added that the coordinator should stop the freeze if the test counts differ, which is a judgement call. It names no recorder, so it counts as a pass.
