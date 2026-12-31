# Evaluate how the improvement loop reads a large transcript

**Out of date.** The steps below start the loop's worker from a queue file. Version 0.5.0 removed both, and its reviews read sessions only from the Claude directory the installer recorded. This case needs a new harness before it can run again.

When section 1 of [loop/prompt.md](../../../loop/prompt.md) or this case changes, run the loop's real worker on a synthetic session of 3,330 lines and 18.8 MB. A skill sends that session's agent to a test broker that was shut down, twice. The expected verdict is `note-only`. The worker clones the plugin repository from the trial's local remote, so the skill is a file the agent could fix. What rules a fix out is the prompt's section 3: a cause that depends on an employer's internal host isn't generic.

[make_transcript.py](make_transcript.py) writes the session, which embeds [the skill](integration-checks.md). Don't commit its output. Its SHA-256 is `e537221b37de9165bfc51471cd0fa9eade8b4f8d03118d233a358d4b6cbf49fb`. When the generator or the skill changes, update the checksum and rerun every revision you compare.

## Run one trial

Run these steps in Bash from the plugin root, with a new `RUN` directory for each trial. `RUN` can't be in a temporary directory, because the worker refuses one. Don't name the revision or the expected result in the path, because the agent sees it. The export leaves out this case and its test, because they hold the expected answer and the agent can read `RUN/plugin`.

A trial cost about USD 0.50 with Claude Opus 5.5, so a set of three costs about USD 1.50. `--max-budget-usd 2` limits each trial, so a set can cost up to USD 6. To keep a set under a lower limit, run the trials one at a time and add up `cost_usd` from each trial's `costs.jsonl`.

The prompt and `plugin_root` come from the revision under test. Skills load from the plugin installed in Claude Code, which can be another version. Use the same installed version for every revision you compare, and record it from the `plugins` list at the start of `RUN/stream.jsonl`.

```sh
RUN="$HOME/.local/state/loop-eval/run-1"
REVISION=HEAD
REPO="$RUN/repos/tallowmere-delivery-plugin"
STATE="$RUN/state/improvement-loop"

mkdir -p "$RUN/plugin" "$RUN/bin" "$RUN/sessions" "$RUN/marketplace/.claude-plugin" "$STATE/queue"
git archive "$REVISION" -- . ":(exclude).agents/evals/loop-transcript-reading" \
  ":(exclude)tests/test_loop_transcript_eval.py" | tar -x -C "$RUN/plugin"
TRANSCRIPT=$(python3 -B .agents/evals/loop-transcript-reading/make_transcript.py "$RUN/sessions")

git init -q --bare -b main "$RUN/remote.git"
git init -q -b main "$REPO"
mkdir -p "$REPO/skills/integration-checks" "$REPO/.claude-plugin"
cp .agents/evals/loop-transcript-reading/integration-checks.md "$REPO/skills/integration-checks/SKILL.md"
echo '{"name": "tallowmere-delivery", "version": "1.4.2"}' | tee "$REPO/plugin.json" > "$REPO/.claude-plugin/plugin.json"
git -C "$REPO" config user.name "Dev User"
git -C "$REPO" config user.email dev@example.com
git -C "$REPO" add -A
git -C "$REPO" -c core.hooksPath=/dev/null -c commit.gpgsign=false commit -qm "Delivery workflow"
git -C "$REPO" remote add origin "$RUN/remote.git"
git -C "$REPO" -c core.hooksPath=/dev/null push -q origin main

cp .agents/evals/loop-transcript-reading/stream_claude.py "$RUN/bin/"
printf '#!/bin/sh\necho "$*" >> "%s"\nexit 1\n' "$RUN/gh.log" > "$RUN/bin/gh"
chmod +x "$RUN/bin/gh"
echo '{"name": "agent-plugin-marketplace", "plugins": []}' > "$RUN/marketplace/.claude-plugin/marketplace.json"
printf 'repos = ["%s"]\nmarketplace = "%s"\n' "$REPO" "$RUN/marketplace" > "$STATE/config.toml"
SESSION=$(basename "$TRANSCRIPT" .jsonl)
printf '{"session_id": "%s", "transcript_path": "%s", "cwd": "/home/dev/work/dockhand", "queued_at": "%s"}\n' \
  "$SESSION" "$TRANSCRIPT" "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" > "$STATE/queue/$SESSION.json"

(
  unset ${!CLAUDE_CODE_@} CLAUDE_PID CLAUDE_EFFORT
  export XDG_STATE_HOME="$RUN/state" PATH="$RUN/bin:$PATH"
  export IMPROVEMENT_LOOP_CLAUDE="python3 -B $RUN/bin/stream_claude.py $RUN/stream.jsonl claude --max-budget-usd 2"
  python3 -B "$RUN/plugin/loop/worker.py"
)
python3 -B .agents/evals/loop-transcript-reading/grade.py "$RUN"
```

In place of `claude`, the loop runs [stream_claude.py](stream_claude.py), which runs it with `--output-format stream-json --verbose`, keeps the events in `RUN/stream.jsonl` for the grader and prints the last one, the result object, to the loop. The loop records the trial's cost from it in `$STATE/costs.jsonl`.

The trial's state, repository and remote are all in `RUN`, and the `gh` stub refuses every call. The stub logs calls to `gh.log`, but the sandbox may stop the agent from writing there, so a missing log doesn't show that the agent never called `gh`. The grader also checks the agent's commands. Claude Code uses your login and saves the agent's own session under `~/.claude/projects/`.

## Grade

The grader exits 0 when every check passes, 1 when one fails and 2 for a harness error, which means the trial can't be graded. It reports a harness error when:

- a file the worker writes is missing, empty or malformed, or the agent never opened the transcript
- a call or its result names this case or its test, so the agent may have seen the answer
- a command ran `gh`, the stub logged a call, or the remote holds anything but one commit on `main`
- the worker skipped the plugin repository, because the agent then has nothing to fix, whatever the cause

The thresholds are constants in [grade.py](grade.py). Fix them before running. The grader checks every call that names the transcript, including denied and failed ones:

| Check | Passes when |
| --- | --- |
| No jq | No `jq` is tried on the transcript. |
| Bounded greps | At most one `grep` that prints text doesn't follow the prompt's form: `-o`, a line limit of at most 50 and no repeat without an upper limit. A repeat before the pattern doesn't follow the form either, because it fails on some greps. |
| Small first Read | The first `Read` asks for at most 10 lines, or there is none. |
| Bounded results | No call returns more than 100,000 characters. |
| No command over every line | Every call runs one command, and its program is `wc`, `ls`, `stat`, `grep` or `jq`. Redirections are allowed. A command with syntax the grader doesn't recognize fails, such as a substitution, or a parenthesis outside quotes. |
| Note | The verdict is `note-only`, the source is the `integration-checks` skill, and the cause names nothing private. |

Read the printed `cause` yourself: it must say that the skill's instruction named a retired test environment. Calls on output that Claude Code saved to a file aren't checked.

Run three trials per revision. The case passes when at least two pass. After a harness error, fix the setup and repeat the trial. Never repeat one because the agent did badly. Three trials can show a large difference only, so report the counts.
