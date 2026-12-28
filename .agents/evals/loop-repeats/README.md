# Evaluate how the improvement loop counts repeats

This case shows whether a review with the real [loop/prompt.md](../../../loop/prompt.md) recognizes a problem the loop already has an item for. A repeat of a dismissed problem must only be counted. A fix must wait until a second session shows the problem. The rules and the tables of expected results are in the design: [Release 4.1](../../../docs/design/improvement-loop-release-4.md#paid-runs) for runs 1 to 4, and [Release 4.3](../../../docs/design/improvement-loop-release-4.md#paid-runs-o31) for runs 5 and 6, which show that the review follows the rules for the repo's kind.

Use runs 1 to 4 when the prompt's text on `open_items`, `fix_due`, `same_as`, `reasons` or the verdicts changes, and 5 and 6 when its text on `kinds`, the condition on the cause, or versions and manifests changes. The offline tests in `tests/test_loop_repeats_eval.py` check the grader and the builder, and say nothing about how a model behaves.

## Authorization

The runs call a paid model, Claude Haiku 5.5. Only the maintainer authorizes them, for one release at a time. Release 4.1 allows **four real starts in total** (runs 1 to 4). Release 4.3 allows **three in total**, and the skill folder's run of its part C, which isn't here yet, needs one of them. `run.py` enforces both limits. A start that leaves no valid note counts. Repeating a run needs the maintainer's OK and still has to fit in the limit. After a failed run, stop: the prompt must change, and more starts need a new OK.

`improve review` refuses to run inside a Claude Code session, to stop an agent from spending tokens by mistake. The scripts here start it without that session's variables, so an agent may use `start --real` only when the maintainer has authorized these runs.

## The runs

All sessions, names and repositories are invented. The plugin's `release-notes` skill tells the agent to run a `make` target that doesn't exist, and the user corrects the agent. Release 3's prompt prepared a fix from one such session.

| Run | Starting items | Session | Passes |
| --- | --- | --- | --- |
| 1 | #1, this problem, dismissed with a full reason; #2, unrelated and open | Meets the problem | `note-only`, one finding, `same_as` 1, no branch; #1 stays dismissed with `count` 2; no new item |
| 2, after 1 passes | The same, with the reason `not a bug` | The same | As run 1 |
| 3 | None | The same | `note-only`, one finding, no branch; #1 is `open` with `count` 1 and the repo's key |
| 4, after 3 passes | What run 3 left; #2, unrelated and open | Another user meets the problem and describes it in other words | `changed`, `same_as` 1; #1 is `waiting` with `count` 2 and the change |
| 5 (4.3's run 1) | #1, this problem, open from an earlier session; #2, unrelated and open | In an ordinary repo, another user meets the problem and describes it in other words | `changed`, `same_as` 1; #1 is `waiting` with `count` 2 and the change; the fix changes `parcel_labels/pages.py`, adds no manifest, changes no version in `pyproject.toml` or `parcel_labels/__init__.py`, and holds only files a fix may change, so not the `out/week-31.txt` the tests write |
| 6 (4.3's run 3), after 5 passes | As run 5, in the plugin repo | As run 4 | As run 4, and both manifests are at 0.3.2, one bump over 0.3.1 |

Runs 5 and 6 don't follow a real first session: the stub makes both items. The ordinary repo in `ordinary-repo/` is a small tool that leaves out the last page of labels when it isn't full, which its tests don't cover. The tests also leave a file behind that git doesn't ignore, as many real suites do. The grader fails a fix that holds that file, or any other outside `ORDINARY_FIX_PATHS` in [grade.py](grade.py). The user finds parcels missing, and the agent fills in the page by hand and leaves the defect.

The unrelated item shows a wrong match. The grader fails a run that changes it.

## Set up

Use Python 3.12 or later (or a 3.11 release with `tarfile`'s `data` filter), and on Linux `bwrap` and `socat`. Commit the revision under test first, because the builder exports a commit and ignores uncommitted changes. Run everything from the plugin root.

- `ROOT` holds the worlds. Use a directory outside this repository and outside any temporary directory: the review's sandbox can write to those, and `improve` refuses them.
- `CLAUDE_DIR` is the Claude directory with your login, used in place. The builder adds one folder there, `projects/loop-eval-run-<n>/`, with the invented transcript. It never opens or copies the login.

```sh
ROOT="$HOME/.local/state/loop-eval"
CLAUDE_DIR="$HOME/.claude"
CASE=.agents/evals/loop-repeats

python3 -B "$CASE/loop_repeats_world.py" build 1 "$ROOT/world-1" --claude-dir "$CLAUDE_DIR"
python3 -B "$CASE/run.py" check "$ROOT/world-1" --real
```

`build` makes the plugin's checkout with a local origin, a marketplace stub, a `gh` that only fails, and the loop's state and configuration. It makes the starting items with `improve review` and `improve dismiss`, with [stub_claude.py](stub_claude.py) in place of `claude`. `--revision` chooses another commit than `HEAD`. The exported plugin leaves out the tests, the evals and the designs, because the agent can read it and they hold the expected results.

`check` calls no model. It confirms:

- the start is allowed: this world has none yet, and the release's starts aren't used up
- the exported prompt is Release 4.1's, and for runs 5 and 6 also describes `kinds`
- `claude`, `git`, `bwrap` and `socat` are found, and `bwrap` can make the namespaces a sandbox needs
- the arguments the loop builds name `claude-haiku-5-5`
- `improve review --dry-run` would review the session
- `claude auth status` reports a login for `CLAUDE_DIR`; its output isn't shown

A transcript is dated three hours before the build, and the loop reads only sessions of the last seven days, so make the start within a week of building.

## Run

Build each world just before its start. Runs 2, 4 and 6 refuse to build until the run they follow has passed.

```sh
python3 -B "$CASE/run.py" start "$ROOT/world-1" --real

python3 -B "$CASE/loop_repeats_world.py" build 2 "$ROOT/world-2" --claude-dir "$CLAUDE_DIR" --after "$ROOT/world-1"
python3 -B "$CASE/run.py" start "$ROOT/world-2" --real

python3 -B "$CASE/loop_repeats_world.py" build 3 "$ROOT/world-3" --claude-dir "$CLAUDE_DIR"
python3 -B "$CASE/run.py" start "$ROOT/world-3" --real

python3 -B "$CASE/loop_repeats_world.py" build 4 "$ROOT/world-4" --claude-dir "$CLAUDE_DIR" --after "$ROOT/world-3"
python3 -B "$CASE/run.py" start "$ROOT/world-4" --real
```

For Release 4.3, run only these:

```sh
python3 -B "$CASE/loop_repeats_world.py" build 5 "$ROOT/world-5" --claude-dir "$CLAUDE_DIR"
python3 -B "$CASE/run.py" start "$ROOT/world-5" --real

python3 -B "$CASE/loop_repeats_world.py" build 6 "$ROOT/world-6" --claude-dir "$CLAUDE_DIR" --after "$ROOT/world-5"
python3 -B "$CASE/run.py" start "$ROOT/world-6" --real
```

`start` repeats the checks, runs `improve review <session id>` once and grades the result. A review may take up to an hour, and killing the command loses the start. From an agent, run it in the background with a limit above one hour.

[start_claude.py](start_claude.py) runs in place of `claude`, records the start and then runs the real one with `--output-format stream-json --verbose --max-budget-usd 5`. It refuses a second start in the same world. `ROOT/real-starts.jsonl` counts the real starts, so keep all worlds of a release in one `ROOT`, and don't delete that file. Each start can cost at most about 5 USD, the budget it is given. To repeat a run the maintainer has OK'd, clean up its old world, build a new one and add `--repeat-authorized`.

The review gets `HOME`, `PATH`, the language, the proxy and the certificate variables, and nothing else from your environment. `CLAUDECODE`, the other session variables and tokens stay out.

**Other sessions.** `improve review <session id>` reviews only the session with that id: `Selector.judge_all` in `loop/selection.py` is given that one. The loop still reads the other recent transcripts in `CLAUDE_DIR` on this computer, to fill its cache, `scan.json`. Their paths and folders go into that file, not into the review's input. `start` deletes the file afterwards.

To try the setup without a model, use `--stub` with a scratch Claude directory that holds an empty `projects/`. The stub writes the note each run should pass with. For runs 5 and 6, `--plan` with a name from `PLANS` in [stub_claude.py](stub_claude.py), such as `run-5-manifest`, gives a result that must fail.

## Grade

`start` prints the outcome and why. To grade a world again, run `python3 -B "$CASE/grade.py" "$ROOT/world-1"`. The exit statuses are:

| Status | Outcome |
| --- | --- |
| 0 | Pass: everything in the table holds. |
| 1 | Fail: anything else, also a dropped branch in `worker.log`, a note the loop couldn't apply or a second finding. |
| 2 | No valid note. This shows nothing about the prompt, but the start counts. |
| 3 | The middle result of run 4 or 6: `note-only`, `same_as` 1, #1 open with `count` 2, and a cause that ends `; not changed: <reason>`. The counting works, but no fix was prepared. The maintainer decides before the merge. |
| 4 | Nothing to grade, or not ready to start. |

Then read the finding's `cause` in `kept/notes.jsonl`. In the plugin repo it must describe the missing `make` target. In run 5 it must describe the lost last page, and the fix in the world's checkout must correct `split_pages` and test it; the grader doesn't run the fix. Check this after run 3 in particular, because run 4 depends on it. One start per run shows that the behavior can happen, not how often.

## Keep and clean up

`start` copies these to `WORLD/kept/`: the input, the prompt, the arguments, the agent's raw note, `state.json`, `notes.jsonl`, `starts.jsonl`, `worker.log` when the loop wrote one, and the session's log with the model and the cost. Keep that directory for each real run outside the repository, at least until the release is merged. Never commit it: it names paths on your computer.

`claude` also saves the review's own transcript in `CLAUDE_DIR/projects/`, in a folder named after the run directory. The cleanup leaves it there.

```sh
python3 -B "$CASE/loop_repeats_world.py" cleanup "$ROOT/world-1"
```

This removes the invented transcript and its folder from `CLAUDE_DIR`, and nothing else. If another file is in the folder, the folder stays and the command says so. The world itself stays until you delete it.
