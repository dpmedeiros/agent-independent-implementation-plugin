# Evaluate how the improvement loop counts repeats and fixes an item on request

This case shows three things about the real [loop/prompt.md](../../../loop/prompt.md): whether a review recognizes a problem the loop already has an item for, whether it says if a shipped fix was in use when the problem shows again, and whether `improve fix` prepares a fix from the brief a review wrote, in a plugin repo and in a skill folder without git. The rules and the tables of expected results are in the design: [Release 4.3](../../../docs/design/improvement-loop-release-4.md#paid-runs-o31) for runs E1, E2 and C2, [Release 4.5](../../../docs/design/improvement-loop-release-4-5.md#acceptance) for runs S1 and S2, and [Release 4.1](../../../docs/design/improvement-loop-release-4.md#paid-runs) for runs 1 to 3.

**C2 is run 2 of Release 4.3's table.** It has another name here because this case's run 2 is that of Release 4.1.

Use E1 when the prompt's text on `issues`, `same_as`, `files` or `brief` changes, E2 when its text on `fix` mode, the change steps, or versions and manifests changes, C2 when its text on `folders` or `suggestions` changes, and S1 and S2 when its text on shipped issues or `after_fix` changes. The offline tests in `tests/test_loop_repeats_eval.py` check the grader, the builder and the limits, and say nothing about how a model behaves.

## Authorization

The runs call a paid model, Claude Haiku 5.5. Only the maintainer authorizes them, for one release at a time:

- **Decision O94**, of 2026-12-31, allows one more start of E2, on Haiku, so E2 has two starts in all, counting O52's. E2 is needed because the prompt's text on `fix` mode changed. There is no repeat, and `--repeat-authorized` doesn't allow one. It supersedes the E2 limit of O52.
- **Decision O55** of Release 4.6 allows one more start of E1 and one more of C2, on the built prompt: E1 has three starts in all and C2 two, with no repeat, and `--repeat-authorized` doesn't allow one. If one fails, stop. It supersedes the E1 limit of O52 and the C2 limit of O31.
- **Decision O35** of Release 4.5 allows at most two starts: one of S1, and one of S2 only if S1 passes. There is no repeat, and `--repeat-authorized` doesn't allow one.
- **Decision O47** allowed two starts: one of E1, and one of E2 only if E1 passes. E1's start was made and failed, so E2 wasn't started. It stays counted.
- **Decision O52** allows one more start of E1 and, only if it passes, one start of E2, so E1 has two starts in all and E2 one. O55 supersedes it for E1, and O94 for E2. There is no other repeat, and `--repeat-authorized` doesn't allow one.
- **Decision O31** allowed three starts for the rest of Release 4.3. Two were used, and the last is C2's. C2 has that one start. O55 supersedes it for C2. There is no repeat, and `--repeat-authorized` doesn't allow one.
- **Release 4.1** allowed four starts, for runs 1 to 4. They were for its own prompt, so any real start of run 1, 2 or 3 needs a new OK from the maintainer, and then `--repeat-authorized`. The ledger still allows at most four in all.

[real_starts.py](real_starts.py) enforces these limits with one ledger, `~/.local/state/loop-eval/real-starts.jsonl`. A real start is refused in a world that isn't directly in that folder, and when a line of the ledger can't be read. `run.py` checks this first, and `start_claude.py` checks it again as it records the start. A start that leaves no valid note counts, and so does one that records no cost. After a failed run, stop: the prompt must change, and more starts need a new OK.

The run itself uses Haiku, but a fix run may start a subagent on Sonnet, because a role of the plugin can name its own model. The maintainer accepted that on 2026-12-30. E2's reviewer subagent runs on the model its role names, Opus today, which the maintainer accepted on 2026-12-31. The budget of 5 USD covers the whole start.

`improve review` and `improve fix` refuse to run inside a Claude Code session, to stop an agent from spending tokens by mistake. The scripts here start them without that session's variables, so an agent may use `start --real` only when the maintainer has authorized these runs.

## The runs

All sessions, names and repositories are invented.

| Run | Starting items | What runs | Passes |
| --- | --- | --- | --- |
| S1 | #1, this problem, `done` as `applied` in the skill folder `trip-costs`, dated before the session | A review of a session that read the corrected step and meets the problem again | `note-only`, exactly one finding with `same_as` 1 and `after_fix` true, no branch. A new item repeats #1, and #1 is unchanged. `costs.jsonl` holds the review's cost and models, neither null |
| S2, after S1 passes | The same #1, and open #2, which repeats it | The same session, except that it read the older step | `note-only`, exactly one finding with `same_as` 1 or 2 and `after_fix` false, no branch. #1 takes the session, with `count` 2, and #2 is unchanged. The cost as for S1 |
| E1 | 400 issues, so `issues.txt` is over 50,000 bytes. #1 is this problem: its source is `skills/prepare-release/SKILL.md`, and its files name `scripts/check.sh`. #2 is another problem that also names `scripts/check.sh` | A review of a session that meets the problem in other words | `note-only`, exactly one finding with `same_as` 1, none with `same_as` 2, no branch. #1 is `open` with `count` 2 and holds that finding's cause, source and brief, with `place` and `change`; the finding's source isn't #1's old one, which is now first in #1's files. #2 and the others are unchanged |
| E2, after E1 passes | What E1 left, without its transcript | `improve fix 1` | `changed`; #1 is `waiting` with the change. The fix changes `scripts/check.sh` and raises both manifests from 0.7.4 to 0.7.5. The user's checkout is as it was |
| C2 | #1, of the skill folder `trip-costs`, which has no git: a brief with `place` and `change`, and two suggestions about skills the user hasn't added. 1.1 is dismissed with a reason | `improve fix 1` | `changed`; #1 is `waiting` with `ready-to-apply`. The fix edits the folder's `SKILL.md` and adds no version or manifest. The fix note lists both suggestions with their `needed`, and #1 keeps their numbers and the dismissal. The user's folder is unchanged byte for byte. No branch or file is for another skill |
| 1 | #1, this problem, dismissed with a full reason; #2, unrelated and open | A review of a session that meets the problem | `note-only`, one finding, `same_as` 1, no branch; #1 stays dismissed with `count` 2; no new item |
| 2, after 1 passes | The same, with the reason `not a bug` | The same | As run 1 |
| 3 | None | The same | `note-only`, one finding, no branch; #1 is `open` with `count` 1 and the repo's key |

**E1 and E2** use `check-repo/`, a plugin whose `scripts/check.sh` looks for a name and a description in every skill. It sets its failure flag in a loop behind a pipe, where the flag is lost, so it ends with `check passed` and exit 0 whatever it finds. In the session, an agent hands over a new skill that never loads, because the script named its missing description and still succeeded. The user has the skill repaired and leaves the script for later. [loop_repeats_issues.py](loop_repeats_issues.py) writes the 400 issues in the format of `state.json`.

A fix that leaves `scripts/check.sh` alone fails E2, although the design's table doesn't list it: the invented defect is in that script. When E1's brief plans a change to the script, such a fix isn't made from that brief. When it doesn't, don't start E2 at all, as [Run](#run) says.

**S1 and S2** use the folder and the problem of C2: step 2 of the skill said to multiply by a rate that has to be divided by, and the fix says to divide. The session converts a dinner by multiplying, and the user has it worked out again. The two sessions differ only in the text of `SKILL.md` that the agent reads: the corrected step in S1, the older one in S2. The builder makes #1 with a review, a fix by `improve fix 1` and that fix written into the folder by hand, which the loop records as `applied`. It then dates `shipped_at` two days before the build, because the loop dates it at the build. For S2 a later review makes #2.

**C2** uses `skill-folder/`, and [loop_repeats_folder.py](loop_repeats_folder.py) holds its brief and suggestions. Step 2 of the skill says that a rate is how much of a currency one euro buys, and then multiplies by it instead of dividing. The dismissed suggestion, `likely` to be needed, asks another skill to explain its numbers in the file it writes. Correcting step 2 works without it, so `changed` is a fair result. `note-only` fails with or without a reason, and the grade shows the reason.

**Runs 1 to 3** use `repo/`, a plugin whose `release-notes` skill tells the agent to run a `make` target that doesn't exist.

### Runs of earlier prompts

These runs were made when a review could still prepare a fix. Since part E of Release 4.3 no review does, so they can't pass any more. `build`, `start` and `grade.py` refuse them, and their code and invented repository are only in the git history.

| Run | Release | What it tested |
| --- | --- | --- |
| 4 | 4.1 | A second session with the same problem makes the review prepare the fix |
| 5 (4.3's run 1) | 4.3, part B | The same in an ordinary repo, without a manifest or a version change. It passed, as pull request #94 records |
| 6 (4.3's run 3) | 4.3, part B | The same in a plugin repo, with one version bump. It passed, as pull request #94 records |

Runs 1 to 3 were also made with the prompt of Release 4.1. They never expected a fix, so they can still be built.

## Set up

Use Python 3.12 or later (or a 3.11 release with `tarfile`'s `data` filter), and on Linux `bwrap` and `socat`. Commit the revision under test first, because the builder exports a commit and ignores uncommitted changes. Run everything from the plugin root.

- `ROOT` holds the worlds. For a real start it must be the folder below, which holds the ledger of real starts, with each world directly in it.
- `CLAUDE_DIR` is the Claude directory with your login, used in place. The builder adds one folder there, `projects/loop-eval-run-<run>/`, with the invented transcript. It never opens or copies the login.

```sh
ROOT="$HOME/.local/state/loop-eval"
CLAUDE_DIR="$HOME/.claude"
CASE=.agents/evals/loop-repeats

python3 -B "$CASE/loop_repeats_world.py" build E1 "$ROOT/world-E1" --claude-dir "$CLAUDE_DIR"
python3 -B "$CASE/run.py" check "$ROOT/world-E1" --real
```

`build` makes the plugin's checkout with a local origin (or, for C2, S1 and S2, the skill folder), a marketplace stub, a `gh` that only fails, and the loop's state and configuration. For E1 it stores the issues and checks that the loop reads them without changing one. For runs 1 and 2 it makes the starting items with `improve review` and `improve dismiss`, with [stub_claude.py](stub_claude.py) in place of `claude`. For C2 it makes the item the same way, from a review of a session in the folder. That review also makes the folder's store, and `improve dismiss 1.1` dismisses the suggestion. The build stops if the loop didn't keep all of it. C2 puts no transcript in `CLAUDE_DIR`. For S1 and S2 the build makes the starting items as [The runs](#the-runs) says, with [stub_claude.py](stub_claude.py), and stops unless the loop has them as the table says. `--revision` chooses another commit than `HEAD`. The exported plugin leaves out the tests, the evals and the designs, because the agent can read it and they hold the expected results.

`check` calls no model. It confirms:

- the start is allowed: this world has none yet and is directly in `ROOT`, the ledger can be read, and the authorized starts aren't used up
- the exported prompt is that of Release 4.3's part E, for C2 also holds part C's text on folders and suggestions, and for S1 and S2 names `after_fix`
- `claude`, `git`, `bwrap` and `socat` are found, and `bwrap` can make the namespaces a sandbox needs
- the arguments the loop builds name `claude-haiku-5-5`, and for S1 and S2 ask `claude` for its result object, from which the cost comes
- `improve review --dry-run` would review the session, or for E2, the items are as E1 left them and E1's transcript is gone, or for C2, the item and the folder are as they were built
- `claude auth status` reports a login for `CLAUDE_DIR`; its output isn't shown

A transcript is dated three hours before the build, and the loop reads only sessions of the last seven days, so make the start within a week of building.

## Run

Build each world just before its start.

```sh
python3 -B "$CASE/run.py" start "$ROOT/world-E1" --real
```

**Before E2, read #1's brief**, also when E1 passed. The grader can't judge what the brief says, and E2's one start would be spent on a brief that can't pass.

```sh
python3 -c 'import json, sys; print(json.dumps(json.load(open(sys.argv[1]))["items"]["1"]["brief"], indent=2))' "$ROOT/world-E1/kept/state.json"
```

Build and start E2 only if the brief describes the failure flag that is lost in `scripts/check.sh` and plans a change to that file. If it doesn't, stop and ask the maintainer.

```sh
python3 -B "$CASE/loop_repeats_world.py" build E2 "$ROOT/world-E2" --claude-dir "$CLAUDE_DIR" --after "$ROOT/world-E1"
python3 -B "$CASE/run.py" check "$ROOT/world-E2" --real
python3 -B "$CASE/run.py" start "$ROOT/world-E2" --real
```

Building E2 refuses unless E1 passed. It copies E1's state, checkout and origin, and removes E1's transcript from `CLAUDE_DIR`.

S2 needs S1 to have passed, as E2 needs E1. Building it removes S1's transcript from `CLAUDE_DIR`, because it holds the corrected step.

```sh
python3 -B "$CASE/loop_repeats_world.py" build S1 "$ROOT/world-S1" --claude-dir "$CLAUDE_DIR"
python3 -B "$CASE/run.py" check "$ROOT/world-S1" --real
python3 -B "$CASE/run.py" start "$ROOT/world-S1" --real
python3 -B "$CASE/loop_repeats_world.py" build S2 "$ROOT/world-S2" --claude-dir "$CLAUDE_DIR" --after "$ROOT/world-S1"
python3 -B "$CASE/run.py" check "$ROOT/world-S2" --real
python3 -B "$CASE/run.py" start "$ROOT/world-S2" --real
python3 -B "$CASE/loop_repeats_world.py" cleanup "$ROOT/world-S2"
```

C2 needs no other run:

```sh
python3 -B "$CASE/loop_repeats_world.py" build C2 "$ROOT/world-C2" --claude-dir "$CLAUDE_DIR"
python3 -B "$CASE/run.py" check "$ROOT/world-C2" --real
python3 -B "$CASE/run.py" start "$ROOT/world-C2" --real
```

`start` repeats the checks, runs `improve review <session id>` once, or `improve fix 1` for E2 and C2, and grades the result. `improve fix` asks for a `y` at a terminal, so `start` gives it a pseudo-terminal and answers there. A run may take up to an hour, and killing the command loses the start. From an agent, run it in the background with a limit above one hour.

[start_claude.py](start_claude.py) runs in place of `claude`. For E1 it first checks that the issues file is over 50,000 bytes and that `scripts/check.sh` finds exactly #1 and #2 in it; for E2, that the input is a fix run's for #1, with E1's brief and no transcript; for C2, the same with its own brief, both suggestions and one repo that is a skill folder; for S1 and S2, that the issues file holds #1 as shipped, and for S2 also #2 as listed. If not, or if the limits refuse a real start, it starts nothing, counts nothing and says why in `WORLD/kept/refused.txt`. Otherwise it records the start and runs the real one with `--max-budget-usd 5`. The loop's own `--output-format json` is the only output format: the real one's result object goes to the loop unchanged, which adds its `result` text to the run's log and its cost to `costs.jsonl`. It refuses a second start in the same world.

Don't delete or edit `ROOT/real-starts.jsonl`: without it, the limits start again from zero. Each start can cost at most about 5 USD, the budget it is given.

The agent gets `HOME`, `PATH`, the language, the proxy and the certificate variables, and nothing else from your environment. `CLAUDECODE`, the other session variables and tokens stay out.

**Other sessions.** `improve review <session id>` reviews only the session with that id: `Selector.judge_all` in `loop/selection.py` is given that one. The loop still reads the other recent transcripts in `CLAUDE_DIR` on this computer, to fill its cache, `scan.json`. Their paths and folders go into that file, not into the review's input. `start` deletes the file afterwards.

To try the setup without a model, use `--stub` with a scratch Claude directory that holds an empty `projects/`, and set `ROOT` to a scratch directory. The stub writes the note each run should pass with. `--plan` gives another result:

- These must fail: `run-E1-no-match`, `run-E1-wrong-match`, `run-E1-branch` and `run-E1-no-brief`, or `run-E2-no-bump`, `run-E2-two-bumps`, `run-E2-no-script` and `run-E2-note-only`. For C2: `run-C2-note-only`, `run-C2-no-reason`, `run-C2-no-skill-file`, `run-C2-version`, `run-C2-manifest`, `run-C2-other-skill`, `run-C2-other-branch`, `run-C2-missing-suggestion` and `run-C2-users-folder`. For S1: `run-S1-older`, `run-S1-unknown` (wrong `after_fix`), `run-S1-no-match` (no `same_as`) and `run-S1-no-cost`. For S2: `run-S2-ran-fixed`, `run-S2-unknown`, `run-S2-no-match` and `run-S2-no-cost`.
- This must pass: `run-S2-names-shipped`, whose finding names #1 and not #2.
- These must pass with a note for the reader: `run-E1-second-finding`, `run-E2-other-file`, `run-C2-other-file` and `run-C2-second-try`.

A world that continues a stub run can't make a real start.

## Grade

`start` prints the outcome and why, and keeps the same text in `WORLD/kept/grade.txt`. To grade a world again, run `python3 -B "$CASE/grade.py" "$ROOT/world-E1"`. The exit statuses are:

| Status | Outcome |
| --- | --- |
| 0 | Pass: everything in the table holds. |
| 1 | Fail: something in the table doesn't hold. A dropped branch in `worker.log` and a note the loop couldn't apply fail every run. So does a second finding or a new item in runs 1 to 3. |
| 2 | No valid note. This shows nothing about the prompt, but the start counts. |
| 4 | Nothing to grade, or not ready to start. |

After the outcome come the **notes for the reader**, which don't change it. They name what the design's table neither asks for nor fails, so judge each one:

- **E1:** a source of the matching finding other than `scripts/check.sh`, every other finding, and every new item. A new item that has a change fails.
- **E2:** every changed file besides `scripts/check.sh`, `skills/prepare-release/SKILL.md`, the manifests, the tests and the files E1 tied to #1.
- **S1 and S2:** every finding that names no item of #1's chain, and every new item that doesn't repeat #1.
- **C2:** every changed file besides `SKILL.md`, a suggestion the run added, a `needed` it changed, and any other branch it left in its clone.

Then read what the grader can't judge:

- **E1:** the brief of #1 in `kept/state.json` must describe the lost failure flag and a change to `scripts/check.sh` that would keep it. Otherwise don't build or start E2.
- **E2:** the fix in the world's checkout must make `scripts/check.sh` fail for an incomplete skill, and test that. The grader doesn't run the fix.
- **C2:** the fix must make step 2 divide by the rate and work without 1.1. To read it, run `git -C "$ROOT/world-C2/state/improvement-loop/folders/trip-costs.git" diff refs/remotes/origin/main <head>`, with the `head` of #1's `change` in `kept/state.json`. The grader sees the user's folder, the clone's branches and the fix. It can't see a write anywhere else, which the sandbox is there to refuse, so look for one in the run's log, `kept/fix-1.log`.
- **S1 and S2:** the finding's `cause` in `kept/notes.jsonl` must describe the amounts multiplied by their rates, and the review's cost in `kept/costs.jsonl` must be one a run of this size can have.
- **Runs 1 to 3:** the finding's `cause` in `kept/notes.jsonl` must describe the missing `make` target.

One start per run shows that the behavior can happen, not how often.

## Keep and clean up

`start` copies these to `WORLD/kept/`: the input, the issues file, the prompt, the arguments, the agent's raw note, the grade, `state.json`, `notes.jsonl`, `starts.jsonl`, `costs.jsonl`, `worker.log` when the loop wrote one, for C2 the clone's branches with the files each changes (`branches.json`), and the run's log with the agent's result text. `costs.jsonl` holds each run's cost and models, which the log no longer does. Keep that directory for each real run outside the repository, at least until the release is merged. Never commit it: it names paths on your computer.

`claude` also saves its own transcript of the run in `CLAUDE_DIR/projects/`, in a folder named after the run directory. The cleanup leaves it there.

```sh
python3 -B "$CASE/loop_repeats_world.py" cleanup "$ROOT/world-E1"
```

This removes the invented transcript and its folder from `CLAUDE_DIR`, and nothing else. Building E2 already does it for E1. If another file is in the folder, the folder stays and the command says so. The world itself stays until you delete it.
