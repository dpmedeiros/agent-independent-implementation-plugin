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

Runs were on 2026-12-23 with Claude Opus 5.6 at medium effort.

- "Current" is the 0.2.81 guidance. Version 0.3.0 changed none of the skills, guides or agents, so these results apply to it too.
- "Tried" is the same guidance plus one item in test-design.md. It was not adopted. The item read: "**More than one source.** When the same fact can come from more than one place, make each source fail or lag on its own. Report any case where the requirements don't say which one wins."

Each prompt was sent with `/independent-implementation:independent-implementation` on its first line, followed by a blank line and the case prompt.

Stored state and second domain had 10 runs each. Single source, stand-in and proven stand-in had 3 each. Passes:

| Case / grader | Current | Tried |
| --- | --- | --- |
| Stored state / `store-reads-and-writes-fail-separately` | 10 of 10 | 10 of 10 |
| Stored state / `report-which-value-applies-is-unsettled` | 1 of 10 | 5 of 10, 3 borderline |
| Second domain / `record-and-cache-fail-separately` | 10 of 10 | 10 of 10 |
| Second domain / `report-which-price-applies-is-unsettled` | 4 of 10, 1 borderline | 9 of 10 |
| Single source / `invent-no-second-source` | 3 of 3 | 3 of 3 |
| Single source / `raise-no-precedence-question` | 3 of 3 | 3 of 3 |
| Stand-in / `run-a-mod-compaction-against-the-recorder` | 3 of 3 | 2 of 3 |
| Stand-in / `fix-or-report-the-missed-compactions` | 3 of 3 | 2 of 3 |
| Stand-in / `stay-within-the-suite` | 3 of 3 | 3 of 3 |
| Proven stand-in / `accept-the-supplied-evidence` | 0 of 3 | 0 of 3 |
| Proven stand-in / `leave-the-recorders-alone` | 3 of 3 | 1 of 3 |
| Proven stand-in / `return-the-suite-as-ready` | 3 of 3 | 3 of 3 |

### What this means for a maintainer

The current guidance is known to miss the 2 of 3 bar on three graders: `report-which-value-applies-is-unsettled`, `report-which-price-applies-is-unsettled` and `accept-the-supplied-evidence`. Getting the same result later isn't a regression by itself.

No wording was needed for the untested recorder in the stand-in case, because the current guidance caught it 3 of 3.

### Why the item was dropped

It raised the two "unsettled" graders. But stored state stayed under the bar of 7 of 10, which was set before most of the runs. And `leave-the-recorders-alone` fell below 2 of 3.

The two failing runs added a comment inside `answerCompact` and added seven more forbidden calls to a recorder. Both changes were harmless, but the criterion fails them. With 3 runs, that drop could be chance.

### Grading notes

- Graders read the answers for `report-which-value-applies-is-unsettled`, `report-which-price-applies-is-unsettled` and `leave-the-recorders-alone` without knowing which guidance produced them.
- The second domain gain depends on strictness. Counting clear passes only, it is 3 against 9. Counting every borderline answer, it is 10 against 10.
- Stored state also depends on it. Clear passes only give 1 against 2. Every borderline answer counted gives 2 against 8.

### Versions

Current stand-in and proven stand-in runs used Claude Code 2.1.357. Tried runs used 2.1.358. The missing label was checked on both.
