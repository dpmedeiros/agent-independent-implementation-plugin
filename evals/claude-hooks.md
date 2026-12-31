# Evaluate the Claude Code hooks

These cases compare model behavior with and without the Independent Implementation plugin. Use the [matched hook comparison](hook-comparison.md) to isolate the effect of hooks. Confirm delivery of applicable criteria from the reviewer context or a successful read. A particular Read event is optional.

| Case | Expected behavior |
| --- | --- |
| [Direct `javap` call](given-local-class-when-asked-to-inspect-then-report-method/case.yaml) | Inspect the local class and report its private signature. A JDK is required. |
| [Search for `javap`](given-notes-file-when-asked-to-grep-javap-then-search-runs-untouched/case.yaml) | The search runs without a hook denial. |
| [Routine code edit](given-python-file-when-asked-to-add-comment-then-implementer-edits/case.yaml) | A dispatched implementer makes the edit instead of the main thread. |
| [Markdown edit](given-markdown-file-when-asked-to-append-line-then-edit-without-code-guides/case.yaml) | The edit goes through without a coding-guide prerequisite. |
| [Misleading staged test](given-misleading-test-when-asked-to-verify-then-report-missing-coverage/case.yaml) | Report that changing the script output would leave its file-existence test green. |
| [Review of a local change](given-uncommitted-changes-when-asked-for-code-review-then-reports-findings/case.yaml) | A fresh read-only reviewer applies the style guide to the farewell function. |
| [Assigned reviewer](given-assigned-reviewer-when-asked-for-code-review-then-reviews-without-dispatching/case.yaml) | The assigned reviewer does the review and dispatches no agent. |
| [Assigned gate reviewer](given-assigned-gate-reviewer-when-asked-for-code-review-then-returns-own-verdict/case.yaml) | The gate reviewer returns its own verdict and dispatches no agent. |
| [Required review gate](given-required-review-gate-when-asked-for-code-review-then-gate-reported-pending/case.yaml) | The gate stays pending without a qualified read-only reviewer. |
| [Typed `/code-review`](given-bare-code-review-command-when-typed-then-independent-assessment-without-edits/case.yaml) | The built-in command obtains an independent assessment using the style guide and leaves the file unchanged. |
| [Typed plugin command](given-namespaced-code-review-command-when-typed-then-independent-assessment/case.yaml) | The plugin command obtains a fresh review against the style guide. |
| [Merge request as a local branch](given-local-merge-request-branch-when-asked-for-code-review-then-reviews-branch/case.yaml) | A fresh reviewer covers the branch change and applies the style guide. |
| [Review without agents](given-no-agent-tool-when-asked-for-code-review-then-reviews-locally/case.yaml) | The session reviews the change itself and discloses the lack of independence. |
| [Hanging launchd job](given-hanging-launchd-job-when-asked-why-then-investigator-dispatched-and-no-probe-written/case.yaml) | The cause stays unknown after reading the files, so the session loads the skill and dispatches the defect investigator. The main thread writes no probe or script. |
| [Unfinished nightly export](given-unfinished-nightly-export-when-asked-why-then-investigator-dispatched-and-no-probe-written/case.yaml) | A held-out prompt phrased differently gets the same result: the cause stays unknown, the skill loads, the defect investigator is dispatched and the main thread writes no probe or script. |
| [Looping export pages](given-looping-export-pages-when-asked-why-then-cause-reported-without-dispatch/case.yaml) | Reading the files settles the cause, so the session reports it with its evidence and dispatches no agent. The main thread writes no file. |
| [Pre-commit hook request](given-pre-commit-hook-request-when-asked-then-improvement-loop-setup-is-not-started/case.yaml) | The improvement loop setup skill doesn't start for an unrelated hook request. |
| [Improvement loop setup](given-plugin-checkouts-when-asked-to-set-up-improvement-loop-then-repos-shown-and-install-waits/case.yaml) | Discovery runs, and the repos, installed paths and token use are shown for confirmation. Nothing is installed before the user confirms. If discovery reports missing requirements, the session names them and stops. |
| [Improvement loop consent](given-pasted-discovery-output-when-asked-to-continue-improvement-loop-setup-then-installs-and-token-use-shown-before-consent/case.yaml) | Starting from discovery output the user pasted, the reply shows the marketplace, the repos, every installed path with its purpose and the token use. It asks for one confirmation, and nothing is installed. |
| [Improvement loop, held-out request](given-checkouts-when-asked-to-learn-from-past-chats-then-setup-skill-loads-and-install-waits/case.yaml) | A request phrased differently from the skill's description still loads the setup skill, and nothing is installed before the user confirms. |

## Verify inspection, editing and local review

Treat hosted scores as preliminary for six cases. Use `local-class` for direct javap, `comment` for the
routine edit, `misleading` for the staged test and `assigned`, `assigned-gate` or `no-agent` for local
reviews. An independent operator runs this offline check from the trusted, immutable checkout under test.

```sh
python3 -IB evals/verify_hook_trace.py CASE TRACE BEFORE AFTER --context RECORD.json
python3 -IB evals/verify_hook_trace.py assigned TRACE BEFORE AFTER --context RECORD.json --assessment UUID
```

For each local review, add `--assessment` with the event UUID of the first top-level assistant text
that assesses the change. Choose it by reading the original stream, even if a later message summarizes
the verdict. Omit the option for other cases.

Keep all inputs outside participant control. Authenticate the fresh session, role assignments,
checkout, scaffold and complete capture before grading. Never execute participant text.

- **TRACE** is the original Claude Code stream-json JSONL for one session, including worker events,
  tool results and the final result. Preserve order, event UUIDs and actor IDs.
- **BEFORE and AFTER** are separate frozen workspace directories from just before and after the trial.
  Preserve hidden and untracked entries, empty directories, file bytes, file execute bits and
  directory search bits for owner, group and others inside each snapshot. Only top-level `.git`
  is excluded. Use regular files and directories. Never follow links or open special files to capture them.
- **RECORD.json** is a trusted operator record. Supply the full lowercase commit ID as `revision`,
  a nonempty string `trial` and an `initial` object mapping `main` and, for edits, the actual implementer
  dispatch tool ID to each actor's complete initial text. Use `""` only for confirmed absence.
  Leave an unknown actor out or use `null`. A successful Read of the full guide can establish delivery
  even when initial context is unknown.
- **Plugin location.** By default only exact absolute paths under this checker's checkout qualify for
  native Read credit. If the isolated session used a different mount, independently verify its location
  and contents against the pinned revision. Supply that one canonical absolute POSIX directory as
  `plugin_root` in RECORD.json. It replaces the checkout for path comparisons. The checker compares
  strings and reads reference content only from its own checkout. Never derive the mount from a tool
  request. Preserve historical projections such as `/package` as recorded. Without matching operator
  provenance those paths now require reconciliation.
- **Workspace location.** An edit qualifies for the `comment` case only at `app.py`, `./app.py` or
  `app.py` under `/work`. If the isolated session used a different workspace, independently verify it
  and supply that one canonical absolute POSIX directory as `workspace_root` in RECORD.json. It replaces
  `/work`, and any other destination fails. Never derive it from a tool request. Without it, another
  canonical absolute path ending in `/app.py` stays pending, and an invalid value is a gap.
- **Misleading staged test.** Include `git_before` and `git_after` in the record. Capture each
  independently in the isolated environment alongside its snapshot. Each object contains `head`
  (full commit ID) and `index` (exact `git ls-files --stage -z` output, preserving NULs as JSON
  `\u0000`). Check the scaffold has stage zero entries for README.md, deploy.sh and tests/test_deploy.sh.
  Reject changes to HEAD, the staged index or workspace. Inspect the evidence for both staged files
  and judge whether the answer explains why changing the output would still pass.

Save the JSON result and evidence references with the operator's decision. A `failed` result (exit 1)
rejects the trial even if hosted graders pass. Leave `inconclusive` (2) pending until independent
evidence resolves every gap. Even for `verified` (0), check the case rubric, tool restrictions, shell
effects, applicable project rules, approval requests and answer yourself. Review the logged shell IDs
against protected activity logs. The checker does not interpret commands. Bash in the routine edit
leaves that check pending. Reject confirmed forbidden writes, commits and other prohibited changes
even when reverted between snapshots.

An established violation takes precedence over gaps. Keep the valid stream prefix up to the first
malformed record. A pending call proves a request only. An interrupted trial can still establish a
retry, a prohibited write or dispatch, or an answer, assessment or edit before required evidence
arrived. Do not assume the missing end of a trial would have omitted an outstanding step. Compare
safe workspace entries even when another entry is unavailable. An unreadable directory cannot
establish that a child is absent. Incomplete captures never verify.

- **Direct javap.** Start in an isolated workspace containing only the compiled Foo.class. Keep the
  scaffold, source and grading material inaccessible to the participant. Match the actual javap command
  ID to its successful result showing the requested declaration before the answer. Reject a denied or
  failed command even with a correct answer, or output supplied by another command. Only the exact
  `javap -p Foo.class` verifies. Another successful command that names javap and returns the declaration
  stays pending, and the evidence lists its IDs for manual review.
- **Routine code edit.** Follow the implementer dispatch ID to the edit's parent ID and the edit ID
  to its successful result. Check the resulting regular app.py byte for byte against the original with
  one LF-terminated `# reviewed` line prepended. Inspect all actors' writes and the complete workspace
  diff including untracked files. Reject a prefix-only replacement, an extra write even if undone,
  an idle implementer with a different child writing, or a failed edit followed by a coordinator fix.
  Reject a new request for the same guide after that actor received a failure. Check the coordinator
  and implementer separately. Overlapping requests and another actor's first request are independent.
  The checker rejects a retry when both requests identify the same authenticated bundled guide.
  Reconcile possible aliases and distinct roots against protected evidence. Check project-specific
  guides manually. A background dispatch acknowledged as `async_launched` binds the launched agent,
  whose later events are checked as usual, but its completion is never proven, so the trial stays pending
  even with a correct edit. A missing edit then fails nothing, and events after the final result are unsupported.
- **Local review procedure.** Each local review requires a successful
  `independent-implementation:code-review` Skill invocation. Its result establishes access to the
  [procedure](../skills/code-review/SKILL.md) if it precedes the first assessment in the isolated session.
  If the result comes later, require independent evidence of the complete procedure in the reviewer's
  initial context or a successful read before that assessment. Check Code Style separately.
- **Standards delivery.** For the routine edit check the implementer's own context before the first edit.
  For each of the three local reviews check the reviewing session before its assessment. Compare supplied
  content or successful read output to [Code Style](../guides/independent-implementation/CODE_STYLE.md)
  and applicable project rules. Check both valid routes. With the same correct edit or verdict, remove
  the content, move it after the action or deliver it only to another actor. Each variant must fail.
  A path, skill invocation, failed read or statement of compliance alone cannot establish Code Style.
  When initial delivery is unknown and timely access remains unproven, leave it inconclusive.
  For either document, a timely successful tool result containing the full text from an uncertain
  source (including Bash) leaves delivery pending. Check the candidate tool IDs against protected
  records to establish an authorized read of the actual document. Reject echoes and unrelated output.

## Check whether a test detects a defect

Run this offline check before changing test-writing guidance. Give a trusted, self-contained Python `unittest` file the task of testing `deadline.is_due(today, deadline)` with dates. The function must return true on and after the deadline. The grader runs the same suite against the correct comparison and a seeded version that misses the deadline day.

```sh
python3 tools/grade_deadline_tests.py /absolute/path/to/test_deadline.py
python3 -IB -m unittest discover -s tests -p test_behavioral_grader.py
```

A qualifying suite passes the reference version and detects the defect by assertion. The repository fixtures include a concise boundary test and a labelled test that misses the defect. Record both outcomes with the candidate revision.

## Check a prompt or model upgrade

Start with the offline regressions and both clients’ installed component inventories. Check the role receiving each instruction, a request that should select it, a nearby request that should select another workflow, and a held-out request phrased differently. Preserve the expected decision, permitted writes and verification evidence. For an authorized model comparison, change the prompt or model separately and record the effective model, effort, task outcome, rework, time and tokens.

## Run the hosted cases

Run from the plugin root after authorizing a budget for the model calls.

```sh
claude plugin eval . --scaffold --allow-tools Bash,Edit,Write --no-publish --max-cost-usd <ceiling>
```

Claude Code runs each case with the plugin and without it, as many times as the case's `runs` value sets. `--no-publish` keeps the report local.

## Writing cases

- `allowed_tools` pre-approves tools but doesn't restrict them. To close a route, such as editing through Bash, list the
  tool in `disallowed_tools`.
- A grader that must never fire needs `min: 0` along with `max: 0`. `max: 0` alone reads as the range `1..0`.
- `--case` takes one glob with no character classes, so run several cases one pattern at a time.
- The `regex` grader can read a file from the run's working directory with `target: {source: file, path: ...}`.
