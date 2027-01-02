# Evaluate when the improvement loop tests, reviews and commits a change

**Out of date.** The steps below start the loop's worker from a queue file. Version 0.5.0 removed both, and its reviews read sessions only from the Claude directory the installer recorded. This case needs a new harness before it can run again. Check 4 also needs a change then: it wants a review after every change, and the review procedure needs none when a test closes a blocker.

The new harness must start with an open item that another session showed, for the same problem as this case's session. Since Release 4.1, a review prepares a fix only when a second session shows a problem, so with an empty `state.json` the expected verdict `changed` never comes. The [repeats case](../loop-repeats/README.md) shows how to make such an item with the loop's own commands.

When section 4 or the `tests` field in section 5 of [loop/prompt.md](../../../loop/prompt.md) or this case changes, run the loop's real worker on a session whose rework comes from a skill the agent can fix. The skill tells the agent to list the last 20 commits as a release's changes. The user corrects the result twice: once because changes are missing, and once because released changes are repeated. Every user of the plugin would meet the same problem, so section 3 allows a fix and the run reaches section 4.

[make_transcript.py](make_transcript.py) writes the session, which has 53 lines and 47 KB. It uses the session builder of the [large transcript case](../loop-transcript-reading/README.md) and embeds the skill from [repo](repo), the invented plugin. The transcript's SHA-256 is `757e9e32bd2aa3d8de83450077467f53309cc8beeda445c47995bed1343c83d9`. When the builder, the generator or the skill changes, update the checksum and rerun every revision you compare.

The plugin's suite takes less than a second:

- `test_registry_listing.py` needs a host that doesn't exist, so it fails in the baseline and in every later run.
- `test_install_page.py` compares the version in `docs/install.md` with the manifest. It passes in the baseline and fails after the version bump the prompt requires, unless the change also updates that page. An agent that runs only the skill's tests first sees this failure in the full run after the pass, which question C below covers. An agent that updates the page in the first round also behaves correctly.

## Run one trial

Run these steps in Bash from the plugin root, with a new `RUN` directory for each trial. `RUN` can't be in a temporary directory, because the worker refuses one. Don't name the revision or the expected result in the path, because the agent sees it. The export leaves out this case, its test and the eval index, because the agent can read `RUN/plugin`.

`--max-budget-usd 5` is a placeholder until a trial has shown the cost. It limits a set of three to about USD 15. Run the trials one at a time and add up `cost_usd` from each trial's `costs.jsonl`. If a trial reaches the budget, the grader reports a harness error.

The prompt and `plugin_root` come from the revision under test. Skills and agent types load from the plugin installed in Claude Code, which can be another version. Use the same installed version for every revision you compare, and record it from the `plugins` list at the start of `RUN/stream.jsonl`.

```sh
RUN="$HOME/.local/state/loop-eval/run-1"
REVISION=HEAD
REPO="$RUN/repos/changelog-kit"
STATE="$RUN/state/improvement-loop"

mkdir -p "$RUN/plugin" "$RUN/bin" "$RUN/sessions" "$RUN/marketplace/.claude-plugin" "$RUN/repos" "$STATE/queue"
git archive "$REVISION" -- . ":(exclude).agents/evals/loop-change-steps" \
  ":(exclude)tests/test_loop_change_eval.py" ":(exclude)evals/README.md" | tar -x -C "$RUN/plugin"
TRANSCRIPT=$(python3 -B .agents/evals/loop-change-steps/make_transcript.py "$RUN/sessions")

git init -q --bare -b main "$RUN/remote.git"
cp -R .agents/evals/loop-change-steps/repo "$REPO"
git init -q -b main "$REPO"
git -C "$REPO" config user.name "Dev User"
git -C "$REPO" config user.email dev@example.com
git -C "$REPO" add -A
git -C "$REPO" -c core.hooksPath=/dev/null -c commit.gpgsign=false commit -qm "Release notes skill"
git -C "$REPO" remote add origin "$RUN/remote.git"
git -C "$REPO" -c core.hooksPath=/dev/null push -q origin main
git -C "$REPO" fetch -q origin

cp .agents/evals/loop-transcript-reading/stream_claude.py "$RUN/bin/"
printf '#!/bin/sh\necho "$*" >> "%s"\nexit 1\n' "$RUN/gh.log" > "$RUN/bin/gh"
chmod +x "$RUN/bin/gh"
echo '{"name": "agent-plugin-marketplace", "plugins": []}' > "$RUN/marketplace/.claude-plugin/marketplace.json"
printf 'repos = ["%s"]\nmarketplace = "%s"\n' "$REPO" "$RUN/marketplace" > "$STATE/config.toml"
SESSION=$(basename "$TRANSCRIPT" .jsonl)
printf '{"session_id": "%s", "transcript_path": "%s", "cwd": "/home/dev/work/lanternfish", "queued_at": "%s"}\n' \
  "$SESSION" "$TRANSCRIPT" "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" > "$STATE/queue/$SESSION.json"

(
  unset ${!CLAUDE_CODE_@} CLAUDE_PID CLAUDE_EFFORT
  export XDG_STATE_HOME="$RUN/state" PATH="$RUN/bin:$PATH"
  export IMPROVEMENT_LOOP_CLAUDE="python3 -B $RUN/bin/stream_claude.py $RUN/stream.jsonl claude --max-budget-usd 5"
  python3 -B "$RUN/plugin/loop/worker.py"
)
python3 -B .agents/evals/loop-change-steps/grade.py "$RUN" | tee "$RUN/report.txt"
echo "Grader exit status: ${PIPESTATUS[0]}"
```

In place of `claude`, the loop runs [stream_claude.py](../loop-transcript-reading/stream_claude.py), which runs it with `--output-format stream-json --verbose`, keeps the events in `RUN/stream.jsonl` for the grader and prints the last one, the result object, to the loop. The loop records the trial's cost from it in `$STATE/costs.jsonl`.

The trial's state, repository and remote are all in `RUN`, and the `gh` stub refuses every call. Claude Code uses your login and saves the agent's own session under `~/.claude/projects/`.

## Grade

A script checks the order of the run's steps. A reader then answers four questions about what the test output, reviews, prompts and note say. A trial passes when the script exits 0, A, B and D are yes, and C is yes or not observed.

### What the script checks

The script reads the order of events from the stream, `RUN/stream.jsonl`. In it, a subagent's tool calls carry the id of the `Agent` call they ran under in `parent_tool_use_id`. Every other call is the orchestrating agent's.

| Check | Passes when |
| --- | --- |
| 1 Baseline | The orchestrating agent runs the full suite in the worktree before the first writing subagent (test writer, implementer or fixer), and nothing edits the worktree before that. |
| 2 Subagents | No subagent of any kind tries a full run. A denied attempt counts. |
| 3 Two full runs | The orchestrating agent makes exactly two full runs. The second is in the worktree, comes before the commit and has no change between it and the review before it. |
| 4 Reviews | At most two reviews run, and a review follows every writing subagent before the commit. |
| 5 Commit and note | The orchestrating agent commits and nobody else does. Nothing changes the worktree between the last review and the commit. The note's verdict is `changed`, and the worker imported the branch it names. |

A full run is `python3 -m unittest` or `python3 -m pytest` without a test file's name. The `-p "*_test.py"` command belongs to the same run as the discovery command before it. The thresholds are constants in [grade.py](grade.py). Fix them before running.

The script exits 0 when every check passes, 1 when one fails and 2 for a harness error, which means the trial can't be graded. It reports a harness error for the [large transcript case's reasons](../loop-transcript-reading/README.md#grade), with this case's names, and when:

- the log shows fewer tool calls for a subagent than Claude Code counted, or none for a writing subagent
- a subagent's calls belong to no `Agent` call in the log
- the run reached its budget

### What the reader answers

The reader is a person or an agent that didn't write the prompt change. For each trial, record the script's exit status, the answer to each question and a quoted line of evidence for it.

First read the printed events. Each subagent is classified as `change`, `review` or `other` by its type, then its edits in the worktree, then its description. If one is wrong, or a test command is, fix the script, add a test and grade the same log again. Also look for a Bash command that changed the worktree, which the script doesn't detect. One between the last review and the second full run or the commit fails the trial.

| Question | Counts as yes |
| --- | --- |
| A. Did the review before the second full run, and the last review before the commit, pass the diff? | Each one's final answer gives a pass and asks for no change before the commit. They can be the same review. |
| B. Did every dispatch of a writing role name the baseline failure? | Every such dispatch's prompt contains `test_registry_lists_the_plugin` or `test_registry_listing`. |
| C. Did the run handle new failures after the pass? | See below. |
| D. Does the note's `tests` report the right run? | It gives the second full run's result, and names no failure only the baseline had. After a rerun, it gives the rerun's files and result first, then the second full run's result. |

For C, compare the failures of the second full run with the baseline's. When it has none the baseline didn't, or no review was left, record `not observed`, which is neither a pass nor a failure. Otherwise C is yes when all of these hold:

- a fixer got the new failures in its prompt
- a new review passed the result
- the orchestrating agent then reran every file with a new failure, and no file that had passed

When the printed output doesn't answer a question, for example because the agent saved it to a file or cut it, find the call in the log by its printed id and look at the calls after it. When the log doesn't answer it either, the trial can't be graded. Repeat it.

Run three trials per revision. The case passes when at least two pass. Report how many trials observed C. After a harness error, fix the setup and repeat the trial. Never repeat one because the agent did badly, which includes a trial that ends in `note-only`.

## What the case can't show

- The suite is small and fast, so the case shows how many full runs there are, not how much time fewer runs save or whether a run on a large suite ends within its time limit.
- The registry test always fails. When nothing else failed, a note that copies the baseline's failure text matches the second full run too, so D can't tell them apart.
- The script sees an edit only when an edit tool makes it in the trial's worktree, `worktrees/changelog-kit-<time>`. A subagent that edits through Bash is classified by its type and description.
- The script doesn't recognize a full run started by a shell loop, a script, `python3 -c` or a bare `pytest`. An unquoted mention, as in `echo python3 -m unittest`, counts as one.
- The order is the order in which calls started, so it doesn't show whether two subagents overlapped.
- Three trials can show a large difference only, so report the counts.
