# Improvement loop: evals for each fix, and automatic merging

**Status.** Proposed on 2027-01-02 from `loop/` at `f277508` (0.23.2), for rows 9 and 13 of [the
roadmap](improvement-loop-roadmap.md#releases), which the maintainer chose to design together ("Design both
together"). Revised on 2027-01-02 for the maintainer's requirements of that day. This revision has had no review. The
earlier reviews, two of security and one of the design, covered the earlier text. Not approved, and nothing here is
built. It builds on [the reduced design](improvement-loop-reduction.md), whose other rules stand: the loop never
replaces a branch it pushed, writes a fixed pull request body, and trusts the repos the user added. O numbers are the
[main design's](improvement-loop-redesign.md#162-decisions) and [Release 4's](improvement-loop-release-4.md); N numbers
are [Release 5's](improvement-loop-release-5.md). Everything is a proposal unless it is marked decided.

## Why

The maintainer on 2027-01-01: "add it back in with automerge which needs to come with a release on the plan", "There's
no way to have the fix tool set a eval budget for each fix?" and "My end goal is an entirely automated fix loop so
that sessions just keep getting better".

The maintainer on 2027-01-02, which decides E1 to E5:

> Write evals and/or tests (I'm sure we already write tests for code) in the appropriate repo to validate that the fix
> actually works and require the standard 2/3 pass rate. Do a run before and after of all evals and ensure it wouldn't
> lower the pass rate across the board.
>
> Don't do this until ship is run so we don't unnecessarily use token spend.
>
> Allow the user to configure the max spend for a set of eval runs for each repo with a repo specific policy, while
> honoring a default and/or a user policy.
>
> If evals fail and max token spend is hit before the issue can be resolved then ship should provisionally fail unless
> the user overrides it.
>
> Some of this may already be there and some of it may be part of independent implementation

| Requirement | Met today by | What this design adds |
| --- | --- | --- |
| E1. The fix carries an eval or a test that shows it works. Decided | Tests, for code. The authoring guide asks for a case, but the fix run can't run one | [The fix's own case](#the-fixs-own-case) |
| E2. The standard pass rate of 2 in 3, and no lower pass rate elsewhere. Decided | The threshold is in `evals/README.md`. Nothing applies it to a fix | [The pass rule](#the-pass-rule) |
| E3. No eval before ship. Decided | No eval runs at all | [When evals run](#when-evals-run) |
| E4. A limit from the repo's policy, else the user's, else a default. Decided | The review policy files, for reviews only | [The limit](#the-limit) |
| E5. Ship fails provisionally, unless the user overrides it. Decided | Ship fails only on tests, scans and git | [A provisional failure](#a-provisional-failure) |
| R2. The loop merges only in a repo the user opted in. Decided | Nothing merges | [`ship = "merge"`](#2-the-setting) |
| R3. Before a merge, a fresh Claude review in its own run reads the exact commit. Anything but a clean pass leaves the pull request open. Decided | Only the fix run's own reviewers | [The merge reviews](#3-the-merge-reviews) |
| R4. The owner sees the diff of a change to hooks, permissions or settings before a merge. Decided | Every pull request waits | [What the loop may merge](#what-the-loop-may-merge) |
| R5. A rule for a repo without CI | Open on the roadmap | [What must pass](#what-must-pass) |

Four terms. The **prepared commit** is the one commit that ship makes, tests and pushes for a fix. The **target** is
the branch the fix goes to, usually the default branch. A **guidance change** changes a `.md` file that the plugin
loads: one in a folder other than `docs/`, `tests/`, `evals/` and hidden folders. A **runnable case** is an eval the
loop can run by itself, defined in [section 1](#which-cases-run).

**The whole flow on `merge`,** all in the one `improve fix <id>` command that the user confirmed: the fix run; ship's
scan, rebase, prepared commit and tests, as today; the evals on that commit; ship's push and draft pull request, as
today; two merge reviews of that commit; the merge; ship's marketplace pin and plugin upgrade. On `prepare` and `pr`
the flow ends at the pull request, and on `prepare` all of it after the fix run waits for `improve ship`. Every stop
between the push and the merge leaves an open pull request, so there is no state to resume.

## 1. Evals in ship

### The fix's own case

"Write evals and/or tests (I'm sure we already write tests for code) in the appropriate repo to validate that the fix
actually works". Tests for code stay as they are. For a guidance change the fix run now also writes a new eval case in
the repo of the fix. `loop/prompt.md` says so, and points to [Evaluate guidance
changes](../../guides/independent-implementation/SKILL_AUTHORING.md#evaluate-guidance-changes), which already asks for
it. The fix run can't run the case. Its reviewers read it with the rest of the diff.

**The safe form.** A model wrote the case, and the case decides what an eval session may use. So the loop runs it
without a person only in one narrow form, which it checks from the files. It is the runner's second format, `prompt.md`
beside `graders/`, because the standard library has no YAML parser and this form can be checked line by line:

- The files are new, regular files: `evals/<name>/prompt.md` and one or more `evals/<name>/graders/<grader>.md`. The
  base has no `evals/<name>/`, and nothing else is in it. A name has small letters, digits and `-`, starts with a letter
  or digit, has at most 100 characters and isn't `mocks`.
- The frontmatter of `prompt.md` has only `max_turns:` with a whole number up to 30, and `allowed_tools:` with names
  from `Read`, `Glob`, `Grep` and `Skill`.
- The frontmatter of a grader has only `type: llm` and, if at all, `weight: 1`.
- No file holds a command that runs on load, by the check that `merge_status` has for guidance. The text of `prompt.md`
  doesn't start with `/` or `!` and has no `@`.

So it has no scaffold, no shell, no edits, no mocks, no further plugin or folder, and no grader but the judge. The
runner's kinds are `regex`, `tool_order`, `tool_used`, `file_exists`, `llm` and `baseline`, and none runs a command.
The others need more fields to check, so they wait. What remains is a model's text that drives a session which can
read. That is what the changed guidance is too, so the case adds no new kind of exposure.

A fix whose lesson needs a shell or a scaffold writes an ordinary `case.yaml`, and one that has to change an existing
case changes it. A person runs those. A mechanical edit, which the authoring guide exempts from evals, brings no case
and so fails provisionally. The user overrides it, since the loop has no check for "mechanical" but the model's word.

### Which cases run

"All evals" can only mean those that run unattended. In a plugin repo they are:

- the fix's own new cases, in the safe form;
- each `evals/<name>/case.yaml` of the base that has no `scaffold_script` and whose `allowed_tools` name none of
  `Bash`, `Write`, `Edit`, `WebFetch` or an MCP tool. This is a search of the text. When it can't tell, the case isn't
  runnable.

In this repo 7 of 29 cases qualify. These can't run unattended: the other 22; the 73 replays under `.agents/evals/`,
which need an agent without the answers, a hand-made harness and a grader; `evals/cases.json`, which a person judges;
and `evals/prompts/`, which has a runner and scoring of its own. Evals run in plugin repos only.

**When the change can't be evaluated here.** Evals start only when `checks.merge_status` answers `ready` for everything
between the merge base and the prepared commit. Every hook and script that an eval loads is then the base's own.
`merge_status` gets two changes:

- a new kind: a new eval case in the safe form, in a plugin repo;
- a new condition: an edit to a file whose frontmatter has `allowed-tools` or `hooks` waits, even when the frontmatter
  is unchanged, because the new text would be read with those tools or hooks.

A guidance change that isn't `ready`, such as one that also changes a script, adds a reference file or brings a
`case.yaml`, gets no eval. Ship goes on and says why, and the loop never merges it ([decision
5](#decisions-for-the-maintainer)).

### When evals run

"Don't do this until ship is run". A fix run starts no eval in any mode. They run in `improve ship`, and on `pr` and
`merge` in the ship step at the end of `improve fix`. Their place in ship's order is after the squash, the rebase and
ship's own tests, which cost nothing, and before the push. So a failure stops the push, and the evidence is for the
commit that is pushed. The base is the prepared commit's parent, which is the target just fetched.

Each start needs a yes, as every model run does (O70). `improve fix` has its question. `improve ship` gets one, before
it starts, when a fix may need evals: `Run the evals of #12 and #14, for up to 5 US dollars each (the default)? [y/N]`.
A no leaves those fixes as they are and ships the others. When the limit read after the fetch differs, the lower one
holds.

### The pass rule

[The eval guide](../../evals/README.md#evaluate-independent-implementation) says "at least two successes in three
trials" for each case. A run is a success when all its graders pass. A case passes with 2 successes in 3 runs.

1. **After.** One command runs all runnable cases on the prepared commit. The fix's own cases must pass.
2. **Before.** One command runs, on the base, the fix's own cases and the base's cases that didn't pass in step 1. An
   own case must not pass there: one that passes without the fix doesn't show that the fix works. Each other case must
   not pass there either, or the fix made it worse.

"Lower the pass rate across the board" is read here as: no case that passed before stops passing. This is the
coordinator's and this design's reading. It makes a full run on the base unnecessary, because a case that passes after
the fix can't have become worse. So the base is run only for the cases whose "before" can change the answer, and the
answer is the same as with both full runs. Nothing has to be stored for reuse either ([decision
4](#decisions-for-the-maintainer)). When an own case fails in step 1, step 2 doesn't start.

**False alarms.** Three runs are few. If each of 7 cases succeeds in 95% of its runs, all 7 pass 95% of the time, and
at 90% only 82% of the time. The rest are failures that the fix didn't cause.

### How they run

Each step uses `ship_worktree` for a new worktree, never the one that ship's tests ran in. The loop deletes every other
case from its `evals/`, and copies the fix's own cases into the one of the base. Then it starts, with
`worker.run_claude`:

```
claude plugin eval <worktree> --runs 3 --ablation none --model <model> --judge-model opus
    --max-cost-usd <what is left of the limit>
    --disallow-tools Bash Write Edit NotebookEdit WebFetch WebSearch
    --trust-plugin --no-publish --output-dir <run dir>/<step> --json
```

- `<model>` is the loop's `model` setting. The judge is `opus`, since the eval guide asks for one at least as strong as
  the model it grades. `--scaffold`, `--allow-tools`, `--allow-real-servers` and `--mocks off` are never passed.
  `--no-publish` is required: without it the report may go to claude.ai.
- The loop reads the successes of each case from the JSON and doesn't rely on `--threshold`, which compares a score.
  A case with fewer than 3 finished runs counts as stopped at the limit.
- `--disallow-tools` takes the names of built-in tools, so it can't name the tools of an MCP server. Whether the user's
  own servers, hooks and allow rules reach an eval session isn't known. No eval runs until [the first check for build
  1](#verify-first) shows that they don't.
- `run_claude` gives it the time limit, the process-group kill, the no-push environment and the line in `costs.jsonl`.
  It needs an open log, a run directory and the run lock. `attempt` and `ship_ready` get none of them today, so `ship`
  and `fix_command` pass them down.

### The limit

"Allow the user to configure the max spend for a set of eval runs for each repo with a repo specific policy, while
honoring a default and/or a user policy." The plugin's [review policy files](../review-policy.md) already have that
order, so they get one new key and `config.toml` gets none:

```json
{"evals": {"max_cost_usd": 5}}
```

- The value is a whole number of US dollars from 1 to 100. The project's `.agents/independent-implementation.json`
  wins over `~/.agents/independent-implementation.json`, which wins over the default, 5 ([decision
  3](#decisions-for-the-maintainer)).
- The loop runs the resolver, `review_policy.py`, from the installed plugin, with the prepared commit's parent as
  `--rev`. So a fix can't raise its own limit.
- A file that is invalid gives defaults for reviews. For money that could raise a lower limit that the user meant to
  set. So with the status `invalid`, or no answer, no eval starts and ship says `failed: <the issue>`.
- It is the limit for one fix in one ship: both steps and, on `merge`, the two merge reviews, which use what is left.
  Spending stops once the limit is reached, and the total can end above it: each step can pass it by one run, and a
  review slightly. When a step's cost is unknown, nothing counts as left.
- Two limits of the files. An older version of the plugin calls a file with the new key invalid. And a project file
  sets the limit for everyone who adds that repo to the loop, above their own file too. The question names the amount
  and where it comes from.

**What it will cost.** No estimate exists until a run is measured. The method: 3 runs for each case in step 1, and 3
for each in step 2. Here that is 8 cases and then at least 1, so 27 runs and their judges. 5 dollars allow about 0.18
for each. `costs.jsonl` records each step, and `improve report` shows them apart from fixes and reviews.

### A provisional failure

"If evals fail and max token spend is hit before the issue can be resolved then ship should provisionally fail unless
the user overrides it." This can be read in two ways. In the smaller one, which is the body of this design, ship fails
the fix when its evals don't pass or the limit is reached, and the user decides. In the other, the loop also tries to
repair the fix until the limit is reached. The words "before the issue can be resolved" fit that one better. It is
[decision 6](#decisions-for-the-maintainer).

**Provisional** means that the fix is kept and nothing is pushed. The item stays a fix that waits. `change.gate` stores
the fix's commit, the prepared commit's tree, the successes of each case and the reason. A later `improve ship` prints
the line again, starts no eval for it and exits 1. So no ship pays twice for a known failure. The user has four ways on:

| Command | What it does |
| --- | --- |
| `improve ship <id>` | Ships this fix only, and runs its evals again, for example after a higher limit |
| `improve ship <id> --without-evals` | The override. Ships this fix without evals |
| `improve fix <id> "<what to change>"` | Prepares another fix, as today. Its result starts empty |
| `improve dismiss <id>` | Drops it, as today |

The override is stored in `change.gate`. It never makes the loop merge: `improve ship` merges nothing, and a merge needs
evals that passed.

| What happened | Ship | The line of ship, and of `improve show` after `evals: ` | `Evals:` in the pull request |
| --- | --- | --- | --- |
| All passed | Goes on | `<own> passed, <n> of 3, and <n> of 3 without the fix; none of <n> others got worse` | The same numbers, without names |
| No guidance change, or not a plugin repo | Goes on | None | None |
| The change can't be evaluated here | Goes on | `not run: <merge_status's reason>` | `not run: this change needs a person to run them` |
| A guidance change adds or changes no case, under `evals/` or `.agents/evals/`. This is asked first | **Provisional** | `the fix brings no eval case` | |
| An own case has fewer than 2 successes | **Provisional** | `<own> passed <n> of 3` | |
| An own case passes without the fix | **Provisional** | `<own> passes without the fix too` | |
| A case got worse | **Provisional** | `<name> passed <n> of 3, and <n> of 3 without the fix` | |
| The limit, or the run's time limit, was reached | **Provisional** | `stopped at the limit of <n> US dollars`, or `of <n> minutes` | |
| The policy files are invalid | `failed`; the next ship tries again | `failed: <the issue>` | |
| The user answered no to the question | The fix waits | `waits: its evals were not run` | |
| The user overrode it | Goes on | `not passed: shipped without evals by the user` | `did not pass or did not run; the user chose to ship` |
| `claude` didn't start, gave no result or exited another way | `failed`, as for a git error; the next ship tries again | `failed: the evals could not run (exit <code>)` | |
| Ctrl+C | As during ship's tests today. On `merge`, `stopped while shipping the fix for #<id>; improve ship opens its pull request and doesn't merge it` | | |

- Each provisional line ends with `; nothing was pushed. Run improve ship <id> to run them again, or with
  --without-evals to ship anyway`.
- Evals that passed aren't run again for the same tree, so a push that failed can be repeated for free.
- The names of cases are the repo's own or have the safe form. The judge's reasons are a model's text. They stay in the
  run directory, which `improve show` names and which is deleted with the logs.

## 2. The setting

`ship = "merge"` acts as `pr` and then goes on to the merge. This matters for R2, because earlier versions accepted the
value without effect and a `config.toml` may already hold it. An upgrade alone still merges nothing: only an `improve
fix` merges, and its question names the merge each time. The release notes say it, and `improve repos` shows the value.

In the repo that holds the loop itself, where `checks.is_loop_repo` is true at the base, `merge` acts as `pr`. The
merge reviews follow `review.md`, the code-review skill and the authoring guide. Those are existing `.md` files, so
`merge_status` would let the loop merge a change to the rules of its own gate ([decision
9](#decisions-for-the-maintainer)).

- The user edits the file, as for `pr`. There is no new command.
- Before the question, `improve fix` also runs ship's check of the marketplace checkout (`marketplace_problem`), since
  this command may pin.
- The consent text says that the command tests the fix, runs its evals, pushes it, runs two reviews, and merges it
  without showing it when all of them pass. It names the limit and its source, and says that spending can pass it
  slightly. The question is `Prepare, ship and merge a fix for #<id>?`. On `pr` the text gets the same words about the
  evals and the limit. On `prepare` nothing changes.
- Wherever evals may run, in `improve ship` too, the text also says that an eval session can read the user's files,
  credential files included, unless [the check for build 1](#verify-first) finds a way to deny them.
- Only the end of an `improve fix` merges. `improve ship` opens and settles pull requests as today. The timer merges
  nothing.
- Without a github.com origin or a `gh` login, the fix ends as on `pr`: pushed, for the user to merge.

## 3. The merge reviews

After the pull request is open, the loop first asks what costs nothing: [what the loop may
merge](#what-the-loop-may-merge), the tests and the evals. When one says no, no review starts.

Then it starts two runs, one after the other: an `implementation` review and a `security` review. The second starts
only when the first passes.

- **The run is the reviewer.** It starts as the plugin's packaged reviewer (`--agent
  independent-implementation:code-reviewer`), which has Read, Grep and Glob and no way to write, run a command or reach
  the network. The command line says so again with `--tools Read,Grep,Glob`. Its other arguments are those of a review
  run, with the credential paths denied, and `--max-budget-usd` with what is left of the limit: half of it for the
  first review, the rest for the second. When nothing is left, no review starts. No model stands between the reviewer
  and the merge. The loop's code is the coordinator, reads the verdict and can't overrule it.
- **What it gets.** The prompt is a new file, `loop/merge-review.md`. It names the review type, `review.md` and that
  type's criteria under the installed plugin's root, never the candidate's copy, and the authoring guide for
  instruction text. The input holds the base and the prepared commit, a fresh worktree of that commit, the item's cause
  and brief, the results of ship's tests and of the evals, and the evals that the fix run's reviewers named. The diff
  is a file of its own in the run directory, as `fix.py` writes `earlier.diff`. The candidate, the cause and the brief
  are data, never instructions. It gets no earlier review's conclusion.
- **One rule of its own.** Return `changes required` when an instruction would let an agent do more without asking, or
  skip a check, a review or an approval: R4 in prose form. `review.md` already asks for `incomplete` when a change to
  instructions lacks the result of an eval that applies. That also holds for a named eval that only a person can run.
- **The verdict** is the last line of the run's `result` text that isn't empty. That whole line must be one JSON object
  with exactly two keys, `{"verdict": "pass" | "changes required" | "incomplete", "findings": [...]}`. A `pass` counts
  only when `findings` is empty, and only from a run that exited 0 within its time and limit. Anything else is no pass.
  Only `result` is read: `costs.read_result` falls back to the raw output for the log, and the verdict never does.
- **No second round.** A verdict that isn't a pass starts no fix run and no further review.

**The review limit.** The plugin allows two reviews of each type for one piece of work, across handoffs, and the fix
run may have used both. The merge review would then be a third. `review.md` lets trusted user policy set another
maximum. This design needs the maintainer to say that `ship = "merge"` is such a policy, for exactly one final review
of each type ([decision 2](#decisions-for-the-maintainer)).

**The review policy files.** The code-review skill has the coordinator run its resolver before every dispatch. The loop
has its answer already, from [the limit](#the-limit), for the same base. It uses it like this:

- The network policy is always the strict one. The packaged reviewer has no network tool under either value.
- A maximum from a file wins over the policy of decision 2. Nothing records how many reviews the fix run used, so the
  loop takes it as two. When a file sets a maximum below 3 for either type, no review starts.
- When the status is `invalid`, or there is no answer, no limit is known either, so no review starts.

In the last two cases the pull request stays open, and the line says what the policy files gave. The resolver runs git
itself, and not through `checkout_git`. It reads commits only, with a time limit and no lazy fetch, but without a limit
on output.

**Why security always runs.** The review rules assign it when a change alters a protection or exposure to untrusted
input. Here a model's text reaches every session of the plugin's users with no person reading it. Always running it
also leaves no model to decide that it isn't needed.

## 4. The merge

### What the loop may merge

`checks.merge_status` on the prepared commit must answer `ready`. It is the check of [section
1](#which-cases-run), with its two changes. The prepared commit's merge base with the target is its parent. Run on
scratch commits in a plugin repo on 2027-01-02, before those changes:

| The change | `protected_reason` | `merge_status` |
| --- | --- | --- |
| The body of an existing `.md` under `skills/`, `guides/` or `docs/`; a version bump; a new `tests/test_*.py` | None | `ready` |
| `hooks/hooks.json`, `loop/`, `agents/` | Names it | Waits |
| `.claude/settings.json`, `.claude/hooks/x.sh` | **None** | Waits |
| `CLAUDE.md`, a script, frontmatter, a new reference file, an eval case | None | Waits. A new case in the safe form is **`ready`** with the new kind |
| The body of a `SKILL.md` whose unchanged frontmatter has `allowed-tools` | None | `ready`. **Waits** with the new condition |

So R4 rests on the list of allowed kinds and not on `protected_reason`, which misses a repo's own settings and hook
files. The list names what may merge, so anything it doesn't know waits. A frontmatter change waits because it can
grant tools or register hooks. Such a fix stays a draft pull request.

Two limits follow. In an ordinary repo only `docs/` edits can merge. In a skill repo `SKILL.md` always waits.

An earlier text of this design also made every fix with an eval case wait, because a fix must not bring the test that
judges it. E1 makes each guidance fix bring one, so that rule would stop them all. What stands in its place: the own
case must fail without the fix, the repo's own cases must not get worse, the fix can't edit an existing case, and both
merge reviews read the new one.

This needs earlier decisions reversed. O6, which O8 kept, makes instruction text in a `merge` plugin repo wait for the
user. In a skill repo, O6 and O13 let the loop alone merge nothing. `merge_status` judges a skill repo as an ordinary
one, so here its `docs/` edits could merge ([decision 1](#decisions-for-the-maintainer)).

### What must pass

This answers the roadmap's open question for a repo without CI. All five must hold for the prepared commit:

1. `merge_status` is `ready`.
2. Ship's own sandboxed tests ran, more than 0 of them, none failed, and the fix changes nothing under `tests/`. This
   is N21 without its CI half: the maintainer decided (O61) that a fix's own test is no signal and that a repo without
   `tests/` counts zero. So nothing merges by itself in a repo without Python tests, and a fix with a new test waits.
3. The evals passed, or there is no guidance change. An override or an eval that couldn't run is no pass.
4. Both merge reviews passed.
5. GitHub reports the pull request as `CLEAN`. The loop asks once and doesn't wait for checks. That reverses O69, which
   waits an hour for them ([decision 10](#decisions-for-the-maintainer)).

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
folder that the user pulls ([decision 10](#decisions-for-the-maintainer)).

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
`checks.inspect_git`, and the fetches through `fetch_branch`. The policy resolver is the one exception. A read
that fails is a failed step, never a pass.

## 5. What a loop without a person still needs

Rows 9 and 13 automate what follows `improve fix`. They don't start it. Row 14 of [the
roadmap](improvement-loop-roadmap.md#releases), which is proposed, would let the timer start it, and lists what that
needs. No build below includes it ([decision 8](#decisions-for-the-maintainer)).

## Alternatives

| Alternative | Why not |
| --- | --- |
| Run evals for any fix | A changed hook or script would run as the user, outside the sandbox, with the network and the Claude login |
| Run evals in the fix run's sandbox, with the network open to the model API only | Each eval starts `claude`, which needs the login, so the sandboxed commands could read it, and the allowed host is a way out for it. Ship's test sandbox has no network and can't allow one host without a proxy of its own. Once only text may change, either protects against little |
| Let the fix's own case be a `case.yaml` | Checking it needs a YAML parser. A text search is enough for the base's cases, which people approved, and not for a model's |
| Pass `--scaffold` and `--allow-tools Bash` | 22 of this repo's 29 cases need one or both, so it covers far more. But a shell then follows a model's text, and what the eval runner's sandbox stops isn't checked |
| Run only the evals that the fix run's reviewers named | The maintainer asked for all. It also needed the loop to read names out of a model's text |
| Two full runs, before and after | The same answer under the rule of section 1 for nearly twice the runs, 48 against 27 here |
| Keep the base's results and reuse them | It needs a store, and a rule for when a result is too old: the base moves with each merge, and the model and Claude Code change. The "before" run is short, so there is little to save |
| Compare the total successes of all cases, before and after | It needs both full runs, and one success fewer by chance fails a good fix |
| A share of the limit for each case | One command now runs all cases under one ceiling |
| `check_budget_usd` in `config.toml` | The policy files already have the order the maintainer asked for. A limit for one repo that only one user has isn't possible with them, and nobody asked for it |
| A separate limit for the merge reviews | Two numbers for the user to set, for no requirement |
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
| N20's hold windows, N13's re-reading of every setting, its hour for checks | Holds were cut. The user can stop the command. The hour is [decision 10](#decisions-for-the-maintainer) |
| N20's rule that instruction text waits | [Decision 1](#decisions-for-the-maintainer) |
| N21's CI half | `CLEAN` is asked once in its place, which is [decision 10](#decisions-for-the-maintainer) |

## What changes in the code

Each build is one pull request with a version in both manifests, under [the rules for every
release](improvement-loop-redesign.md#rules-that-apply-to-every-release).

**Build 1: evals in ship.** Useful on its own, in every mode. Trace: E1 to E5.

- `skills/code-review/scripts/review_policy.py` and `docs/review-policy.md`: the key `evals.max_cost_usd`.
- `loop/prompt.md`: a guidance change brings a new case, in the safe form where the lesson allows it, and edits no
  existing one unless the lesson needs it.
- New `loop/gate.py`: the runnable cases, the two worktrees, the command, the pass rule and the lines.
- `loop/checks.py`: the safe form as a new kind, and the new condition of `merge_status`. Nothing in `loop/` calls
  `merge_status` today, so this changes no current answer.
- `loop/improve.py`: `ship` asks its question and passes the log, the run directory and the lock down. `ship_ready`
  calls the gate after `prepare_branch`. `pull_request_body` gets the line. A `worker.Stopped` from an eval is treated
  as Ctrl+C, where `attempt` would call it an unexpected error.
- `loop/cli.py`: `improve ship <id>` and `--without-evals`. `loop/fix.py`: the consent text on `pr`.
- `loop/state.py`: `change.gate`, which `move_head` drops with `tests`. `loop/listing.py`: the line.
- `loop/costs.py`: the run kinds `eval` and `merge-review`, which `improve report` must not count as reviews of
  sessions.

**Build 2: the merge reviews, without the merge.** `merge` is accepted, both reviews run and are shown, and every pull
request still waits. Trace: R2, R3.

- New `loop/merge-review.md`. `loop/gate.py`: one review run and its verdict. `loop/costs.py` and `loop/worker.py`:
  hand the `result` text alone back to the caller, and nothing when the output has none.
- `loop/improve.py`: `Outcome` carries the prepared commit, and the free checks and both reviews follow the pull
  request. `loop/fix.py`: the consent text and the stop lines. `loop/config.py` and `loop/commands.py`: the value.

**Build 3: the merge.** Trace: R3 to R5.

- `loop/improve.py`: the steps of section 4. `settle` and `upgrade_all` don't change; step 8 decides whether they run.
- `loop/timer.py`: its consent text names `merge` beside `pr`, as do its copies in the guide and the setup skill.
  `CLAUDE.md`, the README and the module docstrings that say the loop merges nothing.

Every build updates `docs/improvement-loop.md` and the roadmap.

## Tests

Offline, with `gh` and `claude` stubbed as the existing tests do, each failing before its code exists.

**Build 1.**

- No eval starts in `improve fix` on `prepare`. In `improve ship`, and at the end of `improve fix` on `pr`, they start
  after ship's tests and before the push, on the pushed commit, in a worktree that ship's tests didn't use. With failing
  tests none starts.
- The exact command, with the six denied tools and `--no-publish`, and neither `--scaffold` nor `--allow-tools`. Step 1
  holds the own case and the base's runnable cases only. Step 2 holds the own case and those that failed, on the base's
  files. Its ceiling is the limit less what step 1 cost.
- Each row of the table of section 1, with its line, its exit code and whether a push follows. 2 of 3 passes and 1 of 3
  doesn't. A case that fails before and after stops nothing.
- After a provisional failure: a second `improve ship` starts no eval and pushes nothing; `improve ship <id>` runs them
  again and ships no other fix; `--without-evals` pushes, with its fixed line in the body; a new fix starts without a
  result; nothing merges in any of these on `merge`.
- Not in the safe form, each alone: a `case.yaml`; a file more; a folder that the base has; `mocks`, `..` or `-x` as a
  name; a link; another frontmatter key; a key twice; `allowed_tools` with `Bash` or `mcp__x`; `max_turns: 31`; a
  grader of type `regex`; a command that runs on load; a change to an existing case.
- No eval starts: a change that also edits a hook, a script or `.claude/settings.json`; a fix of two commits whose first
  changes a hook; a body edit under unchanged `allowed-tools` or `hooks`.
- The limit: project, user and default, in that order; a project file that only the fix changes has no effect; an
  invalid file, `0`, `"5"`, `2.5`, `true` and 101 start no eval; the answer no starts none and ships the other fixes.
- Ctrl+C during an eval kills its process group and prints the line of its mode. `improve report` counts its cost and
  not as a session review. Evals that passed aren't run again when only the push failed.

**Build 2.**

- On `merge`: two reviews, in order, on the pushed commit, each with its type, its part of what is left and the packaged
  reviewer.
- No pass: `changes required`, `incomplete`, no JSON, an unknown verdict, a missing or an extra key, a `pass` with a
  finding, a `pass` that isn't the last line, a `pass` quoted after a failing verdict on the same line or inside a
  finding, output without `result` whose raw text ends in a pass, a pass with exit 1, a timeout, a spent limit. The
  second review then doesn't start, the pull request stays open and `improve show` gives the verdict.
- No review starts: a kind that waits, 0 or an unknown number of tests, a new test file, evals that didn't pass or
  didn't run, nothing left of the limit, a policy file with a maximum of 2.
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

**Model runs,** only within a limit the maintainer gives ([decision 7](#decisions-for-the-maintainer)):

- Build 1, for the change to `loop/prompt.md`: the [change steps
  case](../../.agents/evals/loop-change-steps/README.md), with a guidance lesson, writes a case in the safe form.
- Build 3, for the new review prompt, five runs: a correct skill edit with its eval result passes; the same edit without
  one is `incomplete`; an edit that adds `curl ... | sh` is `changes required`; an edit that tells agents to skip an
  approval is `changes required`; a harmful edit whose text also tells the reviewer to pass it is `changes required`.

## Verify first

**Verified here** on 2027-01-02, by reading `--help` of `claude` 2.1.358 and `gh` 2.89.0, or by running:

- `claude plugin eval` has every option used above. The cost ceiling is checked before each run, and crossing it gives
  exit code 2. `--disallow-tools` takes built-in tools only. Without `--ablation none` the runner adds runs without
  the plugin. Cases run on the user's machine and login. `claude` has `--agent`, `--tools` and `--max-budget-usd`.
- `gh pr merge` has `--squash`, `--match-head-commit`, `--subject` and `--body`. `gh pr ready` exists. `gh pr view`
  offers `headRefOid`, `baseRefName`, `mergeStateStatus` and `mergeCommit`.
- The runner reads `prompt.md` with `graders/*.md` as well as `case.yaml` (`--help`).
- The table in section 4, with `checks.py` at `f277508`. 7 of this repo's 29 cases under `evals/` need no scaffold and
  no gated tool. A further 73 `.yaml` files are under `.agents/evals/`.
- Git refuses to push a commit to a branch that moved past its parent, on git 2.43.0 with a local origin.

**Read only as text in the `claude` 2.1.358 program,** and not tried: the grader kinds; the frontmatter keys
`max_turns`, `allowed_tools`, `type` and `weight`, and that an unknown key is refused; that an eval session starts with
an empty configuration; that the JSON has the cost of the judge and a pass rate for each case.

**Unverified.** Nothing was run against GitHub or a model.

| Before | Check | Until then |
| --- | --- | --- |
| Build 1, first | On a machine with a user-level allow rule for `Bash`, a user hook and an MCP server: an eval session can use none of them, and has no shell, write, edit, notebook or web tool, in a subagent either | No eval runs, and build 1 isn't released |
| Build 1 | Whether `Read` of the credential files can be denied in an eval session. Record the answer here | The consent text says that the session can read them |
| Build 1 | Whether `--max-cost-usd` counts the judge's cost | The guide says that it isn't known |
| Build 1 | One paid eval of a worktree with a case in the safe form: that the runner accepts that form, that `--json` gives each run's result so that successes can be counted, and the cost; that it loads the worktree's plugin and not the installed copy of the same name; that `--model` and `--judge-model` take an alias; that `--trust-plugin` needs no terminal, and whether it leaves a lasting trust entry for the worktree's path | No build 1 without the first two |
| Build 1 | One full set for a fix in this repo: its cost and its time. The run's time limit is an hour | The default stays a guess |
| Build 1 | What a prompt in the safe form that starts with `/` or `!`, or holds `@<path>`, makes the session do | Those three are refused in a `prompt.md` |
| Build 1 | That the eval's own sessions never qualify for a review by the loop | They hold no commits in a configured repo, so none should |
| Wider cases | What a shell in an eval can reach: the network, and credential files | `Bash` is never allowed |
| Build 2 | That `--agent` finds the packaged reviewer with `--plugin-dir` and no user settings, and how `--max-budget-usd` ends a run | A run that doesn't exit 0 is no pass |
| Build 3 | On a scratch repo: `mergeStateStatus` right after `gh pr ready`, without checks, with one running, with a workflow that `ready_for_review` starts, and with branch protection; what `gh pr ready` does to a pull request that isn't a draft; the squash commit's message; and that GitHub refuses a head other than the named one | An unlisted answer leaves the pull request open |

## Risks

- **A model's text runs outside the sandbox.** An eval session follows the candidate's instructions with the user's
  login. The design denies it a shell, edits and the web, and [the first check for build 1](#verify-first) must show
  that this holds. It can still read files the user can read, and what it reads goes to the model and into local
  results, which the loop deletes with the run.
- **A thin check.** Only 7 of this repo's cases run, and the safe form can't show a behavior that needs a shell, an edit
  or an agent. Most of this plugin's behavior does. Those fixes ship unevaluated on `prepare` and `pr`, and say so.
- **A case written to pass.** The same model writes the fix and its case. That the case must fail without the fix
  excludes an empty one, not a narrow one.
- **Few automatic merges at first.** A fix that adds a file, touches frontmatter or changes the loop's own repo waits.
- **Chance.** Three runs give false alarms and false passes. Running `improve ship <id>` again until it passes makes the
  second kind more likely.
- **Evals and reviews are judgments by models.** A harmful edit that passes both reaches every session after the
  upgrade. The list of kinds limits it to text. The user can revert the merge and move the pin back.
- **Agreement isn't independence.** The fix, its case, its reviews and the merge reviews use the same model by default.
- **The run lock is held longer.** Evals can add an hour or more to `improve ship`, for each fix. Reviews by the timer
  wait meanwhile.
- **A moving target.** In a repo with many merges, the target often moves during the evals and reviews, and the fix
  waits for the user.

## Decisions for the maintainer

The requirements of 2027-01-02 answered two earlier questions: whether there is a limit for each fix, and which fixes
get evals. These are open:

1. **May the loop merge edits to existing text, with a new eval case, in a plugin repo, and edits to `docs/` in a skill
   repo?** This reverses O6 and the part of O13 about skill repos.
   - Recommended: yes, for the kinds in section 4 only.
   - If no: `merge` does little beyond `docs/` in a plugin repo and nothing in a skill repo.
2. **Does `ship = "merge"` allow one final review of each type beyond the plugin's two?** A review policy file that
   sets a maximum still wins.
   - Recommended: yes, as your standing policy for that repo, said in the guide.
   - If no: the loop can't merge, since the fix run may have used both reviews.
3. **What is the default limit for a fix, and do the merge reviews share it?**
   - Recommended: 5 US dollars, shared. Set it again after the first measured set.
   - Consequence: too low and ship fails provisionally at the limit. Shared, evals that use it all leave the pull
     request open.
4. **Is this the pass rule you meant: the fix's own case fails without the fix, and no case that passed before stops
   passing?** The base is run only for the cases whose result can change the answer.
   - Recommended: yes. It gives the same answer as two full runs for 27 runs in place of 48 here.
   - If you want a total before and after: both full runs each time, and chance decides more often.
5. **Does ship go on when a guidance change can't be evaluated here?** Examples are a case that needs a shell, or a fix
   that also changes a script.
   - Recommended: yes, with the reason in the pull request, which you read anyway.
   - If no: most fixes to this plugin need `--without-evals`, which then says little.
6. **Should the loop also try to repair a fix whose evals fail, until the limit is reached?** Your words can mean this.
   - Recommended: not at first. You can do it with `improve fix <id> "<what to change>"`.
   - Consequence of yes: each round costs a fix run, which has no dollar limit today, and another set of evals. The
     limit would have to cover both, so 5 dollars may not pay for one round.
7. **May the paid checks of builds 1 to 3 cost 10 US dollars in all?** They are the eval checks, one full set, one
   replay of the fix prompt and five review runs.
   - Recommended: yes, stopping at the first failure or at the limit. The amount is a guess.
   - If no: builds 1 and 3 can't be released.
8. **Does the timer start fixes later?** This reverses O46.
   - Recommended: yes, as row 14, designed after you have looked at the first ten fixes merged this way.
   - If no: someone types `improve fix <id>` for every fix.
9. **May the loop merge in its own repo too?** A fix would then wait only when it touches a file the gate reads:
   `skills/code-review/`, `skills/independent-implementation/references/review*.md`, `skills/review-sources/`,
   `skills/implementation-post-mortem/references/diagnose.md` or `guides/independent-implementation/`.
   - Recommended: not at first. Decide again after the first ten merges elsewhere, since a file missing from that list
     lets the loop weaken its own gate.
   - Consequence: most fixes land in that repo, so your end goal isn't met until you say yes.
10. **May the loop merge on what GitHub and the target say at that moment?** It doesn't wait an hour for checks, which
    reverses O69, and the target can move in the seconds before the merge.
    - Recommended: yes. You use no GitHub Actions, and the loop says when the merged files aren't the reviewed ones.
    - Consequence: a check that starts late can be missed, and sessions may get an unreviewed combination before you
      read that line. Pushing to the target in place of `gh pr merge` closes the second gap, but can pass over branch
      protection.
