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
