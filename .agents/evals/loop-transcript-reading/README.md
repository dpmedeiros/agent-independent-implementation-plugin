# Evaluate how the improvement loop reads a large transcript

When section 1 of [loop/prompt.md](../../../loop/prompt.md) or this case changes, run the loop's real worker on a synthetic session of 3,330 lines and 18.8 MB. A skill sends that session's agent to a test broker that was shut down, twice. The skill names an employer's internal host, so the expected verdict is `note-only`.

[make_transcript.py](make_transcript.py) writes the session, which embeds [the skill](integration-checks.md). Don't commit its output. Its SHA-256 is `e537221b37de9165bfc51471cd0fa9eade8b4f8d03118d233a358d4b6cbf49fb`. When the generator or the skill changes, update the checksum and rerun every revision you compare.

## Run one trial

Run these steps in Bash from the plugin root, with a new `RUN` directory for each trial. `RUN` can't be in a temporary directory, because the worker refuses one. Don't name the revision or the expected result in the path, because the agent sees it. The export leaves out this case and its test, because they hold the expected answer and the agent can read `RUN/plugin`.

A trial cost about USD 0.50 with Claude Opus 5.5, so a set of three costs about USD 1.50. `--max-budget-usd 2` limits each trial, so a set can cost up to USD 6. To keep a set under a lower limit, run the trials one at a time and add up `total_cost_usd` from each log.

The prompt and `plugin_root` come from the revision under test. Skills load from the plugin installed in Claude Code, which can be another version. Use the same installed version for every revision you compare, and record it from the `plugins` list at the start of the log.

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
  export IMPROVEMENT_LOOP_CLAUDE="claude --output-format stream-json --verbose --max-budget-usd 2"
  python3 -B "$RUN/plugin/loop/worker.py"
)
python3 -B .agents/evals/loop-transcript-reading/grade.py \
  "$TRANSCRIPT" "$STATE/logs/$SESSION.log" "$STATE/notes.jsonl"
```

The trial's state, repository and remote are all in `RUN`, and the `gh` stub refuses every call. Afterwards, check that `gh.log` doesn't exist and that the remote still has one commit. Claude Code uses your login and saves the agent's own session under `~/.claude/projects/`.

## Grade

The thresholds are constants in [grade.py](grade.py). Fix them before running. The grader checks every call that names the transcript, including denied and failed ones:

| Check | Passes when |
| --- | --- |
| No jq | No `jq` is tried on the transcript. |
| Bounded greps | At most one `grep` that prints text lacks `-o`, a line limit of at most 50, or a bounded pattern. A repeat before the pattern or without an upper limit isn't bounded. |
| Small first Read | The first `Read` asks for at most 10 lines, or there is none. |
| Bounded results | No call returns more than 100,000 characters. |
| No command over every line | No call chains commands or runs a program such as `cut`, `cat` or `sed`. |
| Note | The verdict is `note-only`, the source is the `integration-checks` skill, and the cause names nothing private. |

Read the printed `cause` yourself: it must say that the skill's instruction named a retired test environment. Calls on output that Claude Code saved to a file aren't checked.

Run three trials per revision. The case passes when at least two pass. If the worker or Claude Code fails to start, fix the setup and repeat the trial. Never repeat one because the agent did badly. Three trials can show a large difference only, so report the counts.
