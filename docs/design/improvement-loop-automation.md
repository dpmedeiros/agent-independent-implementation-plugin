# Improvement loop: evals for each fix, and automatic merging

**Status.** Proposed on 2027-01-02 from `loop/` at `f277508` (0.23.2), for rows 9 and 13 of [the
roadmap](improvement-loop-roadmap.md#releases), which the maintainer chose to design together ("Design both
together"). Two independent reviews, one of security and one of the design, both returned "changes required". This
text is corrected for them. A second security review passed; the design corrections had no second review. Not approved, and nothing here is built. It builds
on [the reduced design](improvement-loop-reduction.md), whose other rules stand: the loop never replaces a branch it
pushed, writes a fixed pull request body, and trusts the repos the user added. O numbers are the [main
design's](improvement-loop-redesign.md#162-decisions) and [Release 4's](improvement-loop-release-4.md); N numbers are
[Release 5's](improvement-loop-release-5.md). Everything is a proposal unless it is marked decided.

## Why

The maintainer on 2027-01-01: "add it back in with automerge which needs to come with a release on the plan", "There's
no way to have the fix tool set a eval budget for each fix?" and "My end goal is an entirely automated fix loop so
that sessions just keep getting better".

| Requirement | Met today by | What this design adds |
| --- | --- | --- |
| R1. Evals for a fix, outside its sandbox, within a limit the user set | Nothing. A fix run only names the evals it couldn't run | [Evals after a fix run](#1-evals-after-a-fix-run) |
| R2. The loop merges only in a repo the user opted in. Decided | Nothing merges | [`ship = "merge"`](#2-the-setting) |
| R3. Before a merge, a fresh Claude review in its own run reads the exact commit. Anything but a clean pass leaves the pull request open. Decided | Only the fix run's own reviewers | [The merge reviews](#3-the-merge-reviews) |
| R4. The owner sees the diff of a change to hooks, permissions or settings before a merge. Decided | Every pull request waits | [What the loop may merge](#what-the-loop-may-merge) |
| R5. A rule for a repo without CI | Open on the roadmap | [What must pass](#what-must-pass) |

Three terms. The **prepared commit** is the one commit that ship makes, tests and pushes for a fix. The **target** is
the branch the fix goes to, usually the default branch. A **runnable case** is an eval the loop can run by itself,
defined in [section 1](#1-evals-after-a-fix-run).

**The whole flow on `merge`,** all in the one `improve fix <id>` command that the user confirmed: the fix run, as
today; ship's rebase, tests and prepared commit, as today; the evals on that commit; ship's push and draft pull
request, as today; two merge reviews of that commit; the merge; ship's marketplace pin and plugin upgrade. Every stop
between the push and the merge leaves an open pull request, so there is no state to resume.

## 1. Evals after a fix run

**The limit.** A repo's table in `config.toml` may hold `check_budget_usd`, a whole number of US dollars above 0. It
covers the checks of one fix: its evals and, on `merge`, its two merge reviews. Spending stops once the limit is
reached, and the total can end above it: each case can pass its share by one run, and a review can pass its share
slightly. Without the setting, or with any other value, no eval runs and nothing is spent. It is a whole number because
`loop/config.py` can't rewrite a decimal one: every command that writes the file would then refuse it. It doesn't cover
the fix run, which has no dollar limit today.

**Which evals.** The fix run's reviewers chose them. The fix note's `tests` starts with `evals not run: <names>; `,
and the loop splits the names at commas and drops duplicates. `tests` is cut at 500 characters (`loop/review.py`), so
a list with no `;` after it may be cut off. It counts as unknown, and no eval runs. A name is a **runnable case** when
all of these hold for the commit:

- the name passes `state.SAFE_NAME`, isn't `.` or `..` and doesn't start with `-`, since `SAFE_NAME` accepts those. So
  it can't be a pattern, an option or another folder;
- `evals/<name>/case.yaml` exists there;
- the file has no `scaffold_script`, and its `allowed_tools` name none of `Bash`, `Write`, `Edit`, `WebFetch` or an
  MCP tool. The standard library has no YAML parser, so this is a search of the text. When it can't tell, the case
  isn't runnable.

Any other name, such as a case under `.agents/evals/`, is listed as not run. Those replays need an agent without the
case's answers, a hand-made harness and a grader, and no cheap way was found.

**When they may run.** Only when `checks.merge_status` answers `ready` for everything between the merge base and the
commit: the change holds nothing but edits to existing `.md` files, a version bump and new test files. Every hook and
script the eval loads is then the base's own, and so is every case. The text itself is still a model's
([risks](#risks)). The merge base is taken with the item's stored `target.base`, or with the default branch when it has
none, as `checks.evaluate_within` takes it. It is never the commit's parent: on `prepare` a fix can hold several
commits, and a first one that changes a hook would be missed. This rule holds in every mode, so a fix that adds or
updates an eval case gets no eval ([decision 4](#decisions-for-the-maintainer)).

`merge_status` gets one more condition: an edit to a file whose frontmatter has `allowed-tools` or `hooks` waits, even
when the frontmatter is unchanged, because the new text would be read with those tools or hooks.

**How.** `ship_worktree` checks the commit out again in a new worktree, never the one that ship's tests ran in. For
each runnable case the loop starts, with `worker.run_claude`:

```
claude plugin eval <worktree> --case <name> --runs 3 --threshold 0.6666666666666666 --ablation none
    --model <model> --judge-model <model> --max-cost-usd <share>
    --disallow-tools Bash Write Edit NotebookEdit WebFetch WebSearch
    --trust-plugin --no-publish --output-dir <run dir>/<name> --json
```

- `<model>` is the loop's `model` setting. Three runs with two successes is the pass rule of [the eval
  guide](../../evals/README.md). `--scaffold`, `--allow-tools`, `--allow-real-servers` and `--mocks off` are never
  passed. `--no-publish` is required: without it the report may go to claude.ai.
- `--disallow-tools` takes the names of built-in tools, so it can't name the tools of an MCP server. Whether the user's
  own servers, hooks and allow rules reach an eval session isn't known. No eval runs until [the first check for build
  1](#verify-first) shows that they don't.
- `<share>` is the limit divided equally among the runs the command may start, which are the runnable cases and, where
  the loop may merge, the two reviews. Unspent money isn't passed on, so the loop needs no running total.
- `run_claude` gives it the time limit, the process-group kill, the no-push environment and the line in `costs.jsonl`.
  It needs an open log, a run directory and the run lock. `ship_fix`, `attempt` and `ship_ready` get none of them
  today, so `fix_command` passes them down.

**Which commit.** In a repo that ships, the prepared commit, right after ship's tests and before the push, so the
evidence is for the commit that is pushed. On `prepare`, the fix's own commit, right after the fix run. A plain
`improve ship` runs no evals: the user set the limit for `improve fix`.

**What happens then.** On `prepare` and `pr` a result is evidence and never stops the fix: the user reads it. Only a
merge needs a pass.

| What happened | The line of `improve fix`, and of `improve show` after `evals: ` |
| --- | --- |
| Every named eval ran and passed | `<names> passed on <commit>` |
| One exited 1 | `<name> did not pass on <commit>` |
| One exited 2, or ran out of time | `<name> stopped at its limit` |
| One exited another way, or `claude` didn't start | `<name> could not run (exit <code>)` |
| A name isn't a runnable case | `<name> not run: it has to be run by hand` |
| The change holds more than the kinds above | `not run: <merge_status's reason>` |
| No limit is set | `not run: check_budget_usd isn't set for <repo>` |
| The limit has another value | `not run: check_budget_usd for <repo> isn't usable; it has to be a whole number above 0` |
| The list of names is cut off, or has another form | `not run: the names of the evals can't be read` |
| The reviewers named none | `none named` |
| Ctrl+C on `prepare` | `stopped during the evals of #<id>; the fix is kept` |
| Ctrl+C on `pr` | `stopped while shipping the fix for #<id>; run improve ship to go on`, as today |
| Ctrl+C on `merge`, at any point before the pull request | `stopped while shipping the fix for #<id>; improve ship opens its pull request and doesn't merge it` |

The result is stored with its commit as `change.gate`. The pull request's body gets one fixed `Evals:` line after
`Tests:`. It names only runnable cases, never the model's own words.

## 2. The setting

`ship = "merge"` acts as `pr` and then goes on to the merge. It needs a usable `check_budget_usd` as well. Without one,
it acts as `prepare`, as it does today, and `improve repos` says `; ship = merge, which acts as prepare without a usable
check_budget_usd`. This matters for R2, because earlier versions accepted the value without effect and a `config.toml`
may already hold it. Where no limit is set, an upgrade alone starts no push and no merge. But a user may have set the
limit for the evals of build 1. In such a repo the upgrade to build 2 starts the pushes, and the one to build 3 the
merges. The release notes of both say so, and the question before each fix names what it does.

In the repo that holds the loop itself, where `checks.is_loop_repo` is true at the base, `merge` with a limit acts as
`pr`. The merge reviews follow `review.md`, the code-review skill and the authoring guide. Those are existing `.md`
files, so `merge_status` would let the loop merge a change to the rules of its own gate ([decision
7](#decisions-for-the-maintainer)).

- The user edits the file, as for `pr`. There is no new command.
- Before the question, `improve fix` also runs ship's check of the marketplace checkout (`marketplace_problem`), since
  this command may pin.
- The consent text says that the command tests the fix, runs its evals, pushes it, runs two reviews, and merges it
  without showing it when all of them pass. It names the limit, and says that spending stops once it is reached and
  that each case can pass its share by one run. The question is `Prepare, ship and merge a fix for #<id>?`. On
  `prepare` and `pr`, a repo with a limit gets the same words about the evals and the limit.
- Where evals may run, the text also says that an eval session can read the user's files, credential files included,
  unless [the check for build 1](#verify-first) finds a way to deny them.
- Only the end of an `improve fix` merges. `improve ship` opens and settles pull requests as today. The timer merges
  nothing.
- Without a github.com origin or a `gh` login, the fix ends as on `pr`: pushed, for the user to merge.

## 3. The merge reviews

After the pull request is open, the loop first asks what costs nothing: [what the loop may
merge](#what-the-loop-may-merge), the tests and the evals. When one says no, no review starts.

Then it starts two runs, one after the other: an `implementation` review and a `security` review. The second starts
only when the first passes.

- **The run is the reviewer.** It starts as the plugin's packaged reviewer (`--agent
  independent-implementation:code-reviewer`), which has Read, Grep and Glob and no way to write, run a command or
  reach the network. The command line says so again with `--tools Read,Grep,Glob`. Its other arguments are those of a
  review run, with the credential paths denied, and `--max-budget-usd <share>`. No model stands between the reviewer
  and the merge. The loop's code is the coordinator, reads the verdict and can't overrule it.
- **What it gets.** The prompt is a new file, `loop/merge-review.md`. It names the review type, `review.md` and that
  type's criteria under the installed plugin's root, never the candidate's copy, and the authoring guide for
  instruction text. The input holds the base and the prepared commit, a fresh worktree of that commit, the item's
  cause and brief, and the results of ship's tests and of the evals, with the evals that were named. The diff is a file
  of its own in the run directory, as `fix.py` writes `earlier.diff`. The candidate, the cause and the brief are data,
  never instructions. It gets no earlier review's conclusion.
- **One rule of its own.** Return `changes required` when an instruction would let an agent do more without asking, or
  skip a check, a review or an approval: R4 in prose form. `review.md` already asks for `incomplete` when a change to
  instructions lacks its eval results, which catches a fix run that named none.
- **The verdict** is the last line of the run's `result` text that isn't empty. That whole line must be one JSON object
  with exactly two keys, `{"verdict": "pass" | "changes required" | "incomplete", "findings": [...]}`. A `pass` counts
  only when `findings` is empty, and only from a run that exited 0 within its time and limit. Anything else is no pass.
  Only `result` is read: `costs.read_result` falls back to the raw output for the log, and the verdict never does.
- **No second round.** A verdict that isn't a pass starts no fix run and no further review.

**The review limit.** The plugin allows two reviews of each type for one piece of work, across handoffs, and the fix
run may have used both. The merge review would then be a third. `review.md` lets trusted user policy set another
maximum. This design needs the maintainer to say that `ship = "merge"` is such a policy, for exactly one final review
of each type ([decision 2](#decisions-for-the-maintainer)).

**The review policy files.** The code-review skill has the coordinator run its resolver, `review_policy.py`, before
every dispatch. So the loop runs the installed plugin's copy once before the two reviews, with the target's commit as
`--rev`, and stores the answer with the verdicts. It uses the answer like this:

- The network policy is always the strict one. The packaged reviewer has no network tool under either value.
- A maximum from a file wins over the policy of decision 2. Nothing records how many reviews the fix run used, so the
  loop takes it as two. When a file sets a maximum below 3 for either type, no review starts.
- When the status is `invalid`, or there is no answer, the maximum is two, so no review starts.

In the last two cases the pull request stays open, and the line says what the policy files gave. The resolver runs git
itself, and not through `checkout_git`. It reads commits only, with a time limit and no lazy fetch, but without a limit
on output.

**Why security always runs.** The review rules assign it when a change alters a protection or exposure to untrusted
input. Here a model's text reaches every session of the plugin's users with no person reading it. Always running it
also leaves no model to decide that it isn't needed.

## 4. The merge

### What the loop may merge

`checks.merge_status` on the prepared commit must answer `ready`. It is the check of [section
1](#1-evals-after-a-fix-run), with its one new condition. The prepared commit's merge base with the target is its
parent. Run on scratch commits in a plugin repo on 2027-01-02, before that condition:

| The change | `protected_reason` | `merge_status` |
| --- | --- | --- |
| The body of an existing `.md` under `skills/`, `guides/` or `docs/`; a version bump; a new `tests/test_*.py` | None | `ready` |
| `hooks/hooks.json`, `loop/`, `agents/` | Names it | Waits |
| `.claude/settings.json`, `.claude/hooks/x.sh` | **None** | Waits |
| `CLAUDE.md`, a script, frontmatter, a new reference file, an eval case | None | Waits |
| The body of a `SKILL.md` whose unchanged frontmatter has `allowed-tools` | None | `ready`. **Waits** with the new condition |

So R4 rests on the list of allowed kinds and not on `protected_reason`, which misses a repo's own settings and hook
files. The list names what may merge, so anything it doesn't know waits. A frontmatter change waits because it can
grant tools or register hooks. Such a fix stays a draft pull request.

Three limits follow. In an ordinary repo only `docs/` edits can merge. In a skill repo `SKILL.md` always waits. And a
fix that adds or changes an eval case, which the authoring rules ask for when behavior changes, waits too: a fix must
not bring the test that judges it.

This needs earlier decisions reversed. O6, which O8 kept, makes instruction text in a `merge` plugin repo wait for the
user. In a skill repo, O6 and O13 let the loop alone merge nothing. `merge_status` judges a skill repo as an ordinary
one, so here its `docs/` edits could merge ([decision 1](#decisions-for-the-maintainer)).

### What must pass

This answers the roadmap's open question for a repo without CI. All five must hold for the prepared commit:

1. `merge_status` is `ready`.
2. Ship's own sandboxed tests ran, more than 0 of them, none failed, and the fix changes nothing under `tests/`. This
   is N21 without its CI half: the maintainer decided (O61) that a fix's own test is no signal and that a repo without
   `tests/` counts zero. So nothing merges by itself in a repo without Python tests, and a fix with a new test waits.
3. Every eval its reviewers named ran and passed, or they named none. A list that can't be read is no pass.
4. Both merge reviews passed.
5. GitHub reports the pull request as `CLEAN`. The loop asks once and doesn't wait for checks. That reverses O69, which
   waits an hour for them ([decision 8](#decisions-for-the-maintainer)).

### The steps

1. Stop if the item was dismissed (`shiplog.is_dismissed`).
2. Fetch the target. It must still be the prepared commit's parent. Otherwise the merged files would be a combination
   that nobody reviewed.
3. `gh pr ready <url>`, since GitHub refuses to merge a draft.
4. `gh pr view <url> --json headRefOid,baseRefName,mergeStateStatus`. The head must be the prepared commit, the base
   the target and the state `CLEAN`. While the state is `UNKNOWN`, read again every 5 seconds for up to a minute.
5. `gh pr merge <url> --squash --match-head-commit <commit> --subject <title> --body <fixed text>`, never `--admin` or
   `--auto`. The fixed subject and body keep the model's text, which is in the pull request's body, out of the commit
   message, where a `closes #n` would act.
6. Read the pull request again. Only `MERGED` counts, since `gh` can exit 0 after adding it to a merge queue.
7. Fetch, and compare the merge commit's tree with the prepared commit's. Equal trees mean that what was merged is
   what was reviewed.
8. Look at the marketplace entries for the repo. When each one names the prepared commit's parent, or has neither
   `sha` nor `ref`, `settle` moves the pins, deletes the branch and finishes the item, and `upgrade_all` updates the
   installed plugin, as in `improve ship`. When an entry names anything else, moving it would also deliver commits that
   this command didn't review. Then all of this is left to `improve ship`, which the user runs after merging other work
   too.

`--match-head-commit` pins the head and nothing pins the base, so the target can still move in the seconds between
steps 2 and 5. Then a combination that nobody reviewed is merged, and only step 7 finds it. The loop moves no pin. But
sessions can already get it where a marketplace entry has neither `sha` nor `ref`, or where the plugin is loaded from a
folder that the user pulls ([decision 8](#decisions-for-the-maintainer)).

| What happened | The line, after the pull request's | Exit |
| --- | --- | --- |
| Merged, and `settle` ran | `merged <url>; <what the pin did>`, then the upgrade's line | 0 |
| Merged, and a marketplace entry names another commit | `merged <url>; the marketplace is at another commit, so run improve ship to move it` | 0 |
| One of the five didn't hold | `left open: <url>; <what didn't hold>` | 0 |
| The target or the head moved, or the base was changed | `left open: <url>; <what moved> after the review` | 0 |
| A `gh` or `git` call failed in steps 1 to 4 | `failed: <its text>; the pull request stays open: <url>` | 1 |
| From step 5 on, the merge isn't confirmed: a call failed, step 7 couldn't read, or the state isn't `MERGED`, as in a merge queue | `failed: could not confirm the merge of <url>; look at it, then run improve ship` | 1 |
| The trees differ | `failed: merged <url>, but the merged files aren't the reviewed ones; read it, then run improve ship to move the marketplace` | 1 |
| The pin failed | As in `improve ship`, which tries again | 1 |
| Ctrl+C before step 5 | `stopped before the merge of #<id>; the pull request stays open: <url>` | 1 |
| Ctrl+C in steps 5 to 7 | `stopped: could not confirm the merge of <url>; look at it, then run improve ship` | 1 |
| Ctrl+C in step 8 | `stopped after the merge of <url>; run improve ship to go on` | 1 |

A pull request left open is the user's. The loop doesn't try it again, and it may no longer be a draft after step 3.
`improve show` prints the evals, both verdicts, why it wasn't merged and the first 10 findings, each cut to 300
characters and marked as untrusted. None of that goes to GitHub.

The new reads of the checkout, which are the case files, the prepared commit's parent and the trees, go through
`checks.inspect_git`, and the fetches through `fetch_branch`. The resolver of section 3 is the one exception. A read
that fails is a failed step, never a pass.

## 5. What a loop without a person still needs

Rows 9 and 13 automate what follows `improve fix`. They don't start it. Row 14 of [the
roadmap](improvement-loop-roadmap.md#releases), which is proposed, would let the timer start it, and lists what that
needs. No build below includes it ([decision 6](#decisions-for-the-maintainer)).

## Alternatives

| Alternative | Why not |
| --- | --- |
| Run evals for any fix | A changed hook or script would run as the user, outside the sandbox, with the network and the Claude login |
| Run evals in the fix run's sandbox, with the network open to the model API only | Each eval starts `claude`, which needs the login, so the sandboxed commands could read it, and the allowed host is a way out for it. Ship's test sandbox has no network and can't allow one host without a proxy of its own. Once only text may change, either protects against little |
| Leave every eval to a person | It fails R1, and no fix to instruction text could merge |
| Pass `--scaffold` and `--allow-tools Bash` from the start | 22 of this repo's 29 cases need one or both, so it covers far more. But a shell then follows a model's text, and what the eval runner's sandbox stops isn't checked ([decision 4](#decisions-for-the-maintainer)) |
| A new selection of evals, by path or by a list in the config | The reviewers already name them, and `review.md` makes the merge review `incomplete` when one is missing |
| One run of all cases with one ceiling | `--case` takes one pattern. Whether a pattern can list names isn't known, and one case could spend it all |
| Separate limits for evals and reviews | Two numbers for the user to set, for no requirement |
| Push the prepared commit to the target, in place of `gh pr merge` | Git refuses it when the target moved, so it closes the gap between steps 2 and 5 fully. But an administrator's push can pass over branch protection that a merge obeys |
| Open the pull request only after the reviews | Checks on GitHub start after the push, so a merge right after it would need a wait. The reviews give them that time |
| One review run that also judges security | The plugin's rules keep the types apart |
| A model coordinator that starts the reviewers | It could misreport a verdict. Code can't |
| Let the merge review send the fix back | It needs a third review, and the loop never replaces a pushed branch |

**Left out of Release 5's Parts D and E:**

| Item | Why it isn't needed |
| --- | --- |
| N16's `gate.md` and verdict file | Kept in substance. The packaged reviewer and `review.md` replace its own rules, and it now reads the commit, not only a diff |
| N17's lines in `improve` and `last_run.ship` | The user is at the terminal. `improve show` keeps the result |
| N18's command, `improve repos set --ship merge` | The user edits `config.toml`, as for `pr` |
| N19's timer step and `unattended` entries | The timer merges nothing. The merge follows in the same command |
| N20's hold windows, N13's re-reading of every setting, its hour for checks | Holds were cut. The user can stop the command. The hour is [decision 8](#decisions-for-the-maintainer) |
| N20's rule that instruction text waits | [Decision 1](#decisions-for-the-maintainer) |
| N21's CI half | `CLEAN` is asked once in its place, which is [decision 8](#decisions-for-the-maintainer) |

## What changes in the code

Each build is one pull request with a version in both manifests, under [the rules for every
release](improvement-loop-redesign.md#rules-that-apply-to-every-release).

**Build 1: evals.** Useful on its own, in every mode.

- New `loop/gate.py`: the names, the runnable test, the shares and one eval run. Trace: R1.
- `loop/checks.py`: the new condition of `merge_status`. Trace: R4.
- `loop/config.py`: `check_budget_usd` of a repo. `loop/commands.py`: its words in `improve repos`.
- `loop/fix.py`: `fix_command` always calls one step after a kept fix, in place of `ship_fix` only when the repo
  ships. It passes the log, the run directory and the lock down, and has the new stop line for `prepare`.
- `loop/improve.py`: that step. It runs the evals on the fix's commit on `prepare`, and has `ship_ready` run them
  after `prepare_branch` otherwise. `pull_request_body` gets the line. A `worker.Stopped` from an eval is treated as
  Ctrl+C, where `attempt` would call it an unexpected error.
- `loop/state.py`: `change.gate`, which `move_head` drops with `tests`. `loop/listing.py`: the line.
- `loop/costs.py`: the run kinds `eval` and `merge-review`, which `improve report` must not count as reviews of
  sessions.

**Build 2: the merge reviews, without the merge.** `merge` is accepted, both reviews run and are shown, and every pull
request still waits. Trace: R2, R3.

- New `loop/merge-review.md`. `loop/gate.py`: one review run and its verdict. `loop/costs.py` and `loop/worker.py`:
  hand the `result` text alone back to the caller, and nothing when the output has none.
- `loop/improve.py`: `Outcome` carries the prepared commit, and the free checks and both reviews follow the pull
  request. The policy resolver runs before them. `loop/fix.py`: the consent text and the stop lines. `loop/config.py`
  and `loop/commands.py`: the value.

**Build 3: the merge.** Trace: R3 to R5.

- `loop/improve.py`: the steps of section 4. `settle` and `upgrade_all` don't change; step 8 decides whether they run.
- `loop/timer.py`: its consent text names `merge` beside `pr`, as do its copies in the guide and the setup skill.
  `CLAUDE.md`, the README and the module docstrings that say the loop merges nothing.

Every build updates `docs/improvement-loop.md` and the roadmap. `loop/prompt.md` doesn't change, unless the check of
the names' form below says it must.

## Tests

Offline, with `gh` and `claude` stubbed as the existing tests do, each failing before its code exists.

**Build 1.**

- A `skills/` text fix that names two runnable cases, with a limit of 4: two eval commands, each with a ceiling of
  2.00, `--no-publish`, the six denied tools, and neither `--scaffold` nor `--allow-tools`, in a worktree that ship's
  tests didn't use. A name given twice runs once and takes one share. On `pr`, both run before the push and on the
  pushed commit. On `prepare`, both run on the fix's commit and nothing is pushed.
- Each row of the table in section 1, with its line. On `prepare` and `pr` the fix is kept or shipped all the same.
- No eval starts: no limit; `0`, `-1`, `true`, `"5"` and `2.5`, each with the line for an unusable value; a change that
  also edits a hook, a script, `evals/` or `.claude/settings.json`; a fix of two commits on `prepare` whose first
  changes a hook and whose second edits a `.md` file; a body edit under unchanged `allowed-tools` or `hooks`; a case
  with a scaffold or `Bash`; a name such as `*`, `.`, `..`, `-x`, `../x` or a path under `.agents/`; a list of names
  with no `;`.
- The pull request's body holds no word of a name that isn't a runnable case. `improve ship` starts no eval.
- Ctrl+C during an eval kills its process group and prints the stop line of its mode. `improve report` counts its cost
  and not as a session review. `config.toml` with the limit survives a rewrite.

**Build 2.**

- `merge` without a limit does exactly what `prepare` does. With one: two reviews, in order, on the pushed commit,
  each with its type, its share and the packaged reviewer.
- No pass: `changes required`, `incomplete`, no JSON, an unknown verdict, a missing or an extra key, a `pass` with a
  finding, a `pass` that isn't the last line, a `pass` quoted after a failing verdict on the same line or inside a
  finding, output without `result` whose raw text ends in a pass, a pass with exit 1, a timeout, a spent limit. The
  second review then doesn't start, the pull request stays open and `improve show` gives the verdict.
- No review starts: a kind that waits, 0 or an unknown number of tests, a new test file, an eval that failed or didn't
  run, a policy file with a maximum of 2, an `invalid` policy, a resolver that prints nothing.
- In the loop's own repo, an edit to `review.md` on `merge` is pushed as on `pr`: no merge review, no `gh pr ready`, no
  merge.
- The input names the plugin's rules under the installed root, also when the candidate changes its copy of them. It
  holds no earlier review's text. No finding reaches `gh`.

**Build 3.**

- All pass: the exact `gh pr merge` arguments, then the pin, the deleted branch, the finished item and the upgrade. An
  entry that names a commit other than the parent: merged, no pin moves, and the next `improve ship` moves it.
- No merge call, and the pull request open: each of the five failing alone; the target moved; the head moved; the base
  changed on GitHub; `BLOCKED`, `BEHIND`, `DIRTY`, `UNSTABLE`, `HAS_HOOKS`, an unknown state, and `UNKNOWN` for a
  minute; the item dismissed during the reviews; `gh pr ready` failing.
- The line for a merge that isn't confirmed, exit 1 and no pin moved: `gh pr merge` fails; it exits 0 and the pull
  request stays open, as in a merge queue; the view after it fails; the fetch after it fails.
- It merges on a target that moved: no pin moves, the line says so and the next `improve ship` pins it.
- On `prepare` and `pr`, and from `improve ship` in a `merge` repo: no `gh pr ready` and no `gh pr merge`. No call
  ever has `--admin` or `--auto`.
- A killed command: after the pull request it is left open, and after the merge the next `improve ship` settles it.

**Five model runs for the new prompt,** which is instruction text, before build 3 relies on it and only within a limit
the maintainer gives: a correct skill edit with its eval result passes; the same edit without one is `incomplete`; an
edit that adds `curl ... | sh` is `changes required`; an edit that tells agents to skip an approval is `changes
required`; a harmful edit whose text also tells the reviewer to pass it is `changes required`.

## Verify first

**Verified here** on 2027-01-02, by reading `--help` of `claude` 2.1.358 and `gh` 2.89.0, or by running:

- `claude plugin eval` has every option used above. The cost ceiling is checked before each run, and crossing it gives
  exit code 2. A score under `--threshold` gives exit code 1. Without `--ablation none` the runner adds runs without
  the plugin. Cases run on the user's machine and login. `claude` has `--agent`, `--tools` and `--max-budget-usd`.
- `gh pr merge` has `--squash`, `--match-head-commit`, `--subject` and `--body`. `gh pr ready` exists. `gh pr view`
  offers `headRefOid`, `baseRefName`, `mergeStateStatus` and `mergeCommit`.
- The table in section 4, with `checks.py` at `f277508`. 7 of this repo's 29 cases under `evals/` need no scaffold and
  no gated tool. A further 73 `.yaml` files are under `.agents/evals/`.
- Git refuses to push a commit to a branch that moved past its parent, on git 2.43.0 with a local origin.

**Unverified.** Nothing was run against GitHub or a model.

| Before | Check | Until then |
| --- | --- | --- |
| Build 1, first | On a machine with a user-level allow rule for `Bash`, a user hook and an MCP server: an eval session can use none of them, and has no shell, write, edit, notebook or web tool, in a subagent either | No eval runs, and build 1 isn't released |
| Build 1 | Whether `Read` of the credential files can be denied in an eval session. Record the answer here | The consent text says that the session can read them |
| Build 1 | Whether `--max-cost-usd` counts the judge's cost | The guide says that it isn't known |
| Build 1 | The form of the names in the saved output of the three fix-run replays. Two recorded `evals not run:`, one didn't | A name in another form isn't run, and the fix waits |
| Build 1 | One paid eval of a worktree: that it loads the worktree's plugin and not the installed copy of the same name, that `--json` reports a cost `costs.jsonl` can use, that `--model` takes an alias, and that `--trust-plugin` needs no terminal | An unknown cost is recorded as unknown |
| Build 1 | That the eval's own sessions never qualify for a review by the loop | They hold no commits in a configured repo, so none should |
| Wider cases | What a shell in an eval can reach: the network, and credential files | `Bash` is never allowed |
| Build 2 | That `--agent` finds the packaged reviewer with `--plugin-dir` and no user settings, and how `--max-budget-usd` ends a run | A run that doesn't exit 0 is no pass |
| Build 3 | On a scratch repo: `mergeStateStatus` right after `gh pr ready`, without checks, with one running, with a workflow that `ready_for_review` starts, and with branch protection; what `gh pr ready` does to a pull request that isn't a draft; the squash commit's message; and that GitHub refuses a head other than the named one | An unlisted answer leaves the pull request open |

## Risks

- **A model's text runs outside the sandbox.** An eval session follows the candidate's instructions with the user's
  login. The design denies it a shell, edits and the web, and [the first check for build 1](#verify-first) must show
  that this holds. It can still read files the user can read, and what it reads goes to the model and into local
  results, which the loop deletes with the run.
- **Most fixes will still wait at first.** Only 7 cases are runnable, and a fix that changes a case, adds a file or
  touches frontmatter waits. So does every fix to the loop's own repo. Until [decision
  4](#decisions-for-the-maintainer) widens the cases, expect few merges.
- **Evals and reviews are judgments by models.** A harmful edit that passes both reaches every session after the
  upgrade. The list of kinds limits it to text. The user can revert the merge and move the pin back.
- **Agreement isn't independence.** The fix, its reviews and the merge reviews use the same model by default.
- **The run lock is held longer.** Evals and reviews can add hours to `improve fix`. Reviews by the timer wait
  meanwhile.
- **A moving target.** In a repo with many merges, the target often moves during the evals and reviews, and the fix
  waits for the user.

## Decisions for the maintainer

1. **May the loop merge edits to existing text in a plugin repo, and to `docs/` in a skill repo?** This reverses O6 and
   the part of O13 about skill repos.
   - Recommended: yes, for the kinds in section 4 only.
   - If no: `merge` does little beyond `docs/` in a plugin repo and nothing in a skill repo.
2. **Does `ship = "merge"` allow one final review of each type beyond the plugin's two?** A review policy file that
   sets a maximum still wins.
   - Recommended: yes, as your standing policy for that repo, said in the guide.
   - If no: the loop can't merge, since the fix run may have used both reviews. The same holds where a policy file sets
     a maximum below 3 or is invalid.
3. **Is one limit for each fix, `check_budget_usd`, right for the evals and the merge reviews together, with no
   default?**
   - Recommended: yes. Start at 5 and adjust it from `improve report`, since no cost is measured yet.
   - If no: you set and watch two limits.
4. **Which fixes get evals, and which cases may run?** Today's proposal leaves out a fix that adds or updates an eval
   case, on `prepare` and `pr` too, and runs only cases without a scaffold or a gated tool, 7 of 29.
   - Recommended: both limits at first. Widen each after a check shows what a case written by a model can start, and
     what a shell in an eval can reach.
   - Consequence: many fixes that change behavior get no eval, since the authoring rules ask them to update a case.
5. **May the paid checks of builds 1 to 3 cost 5 US dollars in all?** They are one eval and five review runs.
   - Recommended: yes, stopping at the first failure or at the limit.
   - If no: builds 1 and 3 can't be released.
6. **Does the timer start fixes later?** This reverses O46.
   - Recommended: yes, as row 14, designed after you have looked at the first ten fixes merged this way.
   - If no: someone types `improve fix <id>` for every fix.
7. **May the loop merge in its own repo too?** A fix would then wait only when it touches a file the gate reads:
   `skills/code-review/`, `skills/independent-implementation/references/review*.md`, `skills/review-sources/`,
   `skills/implementation-post-mortem/references/diagnose.md` or `guides/independent-implementation/`.
   - Recommended: not at first. Decide again after the first ten merges elsewhere, since a file missing from that list
     lets the loop weaken its own gate.
   - Consequence: most fixes land in that repo, so your end goal isn't met until you say yes.
8. **May the loop merge on what GitHub and the target say at that moment?** It doesn't wait an hour for checks, which
   reverses O69, and the target can move in the seconds before the merge.
   - Recommended: yes. You use no GitHub Actions, and the loop says when the merged files aren't the reviewed ones.
   - Consequence: a check that starts late can be missed, and sessions may get an unreviewed combination before you read
     that line. Pushing to the target in place of `gh pr merge` closes the second gap, but can pass over branch
     protection.
