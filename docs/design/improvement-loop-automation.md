# Improvement loop: evals for each fix, and automatic merging

**Status.** Proposed on 2027-01-02 from `loop/` at `f277508` (0.23.2), for rows 9 and 13 of [the
roadmap](improvement-loop-roadmap.md#releases), which the maintainer chose to design together ("Design both together").
Revised three times on 2027-01-02. Two design reviews and two security reviews were used on earlier texts. The
maintainer authorized one more of each for this text, and both are pending. Not approved, and nothing here is built. It
builds on [the reduced design](improvement-loop-reduction.md), whose other rules stand: the loop never replaces a
branch it pushed, writes a fixed pull request body, and trusts the repos the user added. O numbers are the [main
design's](improvement-loop-redesign.md#162-decisions) and [Release 4's](improvement-loop-release-4.md); N numbers are
[Release 5's](improvement-loop-release-5.md). Everything is a proposal unless it is marked decided.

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

The second paragraph was replaced the same day. The maintainer learned that `improve review` and `improve fix` spend
model tokens today and `improve ship` spends none, wrote "So maybe we should do it at the fix command then", and chose
"At fix": "Evals run once the fix run ends, under the question fix already asks. Ship stays free of token spend." So
spending stays in the commands that already spend.

Two more answers that day changed E1 and E2. On the set of evals, which the design had as all of them: "Maybe we should
target which evals get run to the fix since this could get unwieldy and expensive with time". The word is "maybe". The
coordinator reads it as replacing the run of all evals, and so does this text ([decision
4](#decisions-for-the-maintainer)). On tests: "Fixes writing tests: I was assuming we use independent-implementation
skill for everything, which requires this". That is taken as the requirement.

| Requirement | Met today by | What this design adds |
| --- | --- | --- |
| E1. The fix run follows the plugin's implementation procedure, so the fix carries a test or an eval that shows it works. Decided | Only its review follows the plugin's rules, since 0.23.2. One subagent makes the whole change, and nothing tells it to write a test | [How the fix run makes the change](#how-the-fix-run-makes-the-change) |
| E2. The standard pass rate of 2 in 3, and no lower pass rate in the evals that bear on the fix. Decided, but for the set | The threshold is in `evals/README.md`. Nothing applies it to a fix | [Which cases run](#which-cases-run), [the pass rule](#the-pass-rule) |
| E3. Evals run in `improve fix`, and ship spends nothing. Decided | No eval runs at all | [When evals run](#when-evals-run) |
| E4. A limit from the repo's policy, else the user's, else a default. Decided | The review policy files, for reviews only | [The limit](#the-limit) |
| E5. Ship fails provisionally, unless the user overrides it. Decided | Ship fails only on tests, scans and git | [A held fix](#a-held-fix) |
| R2. The loop merges only in a repo the user opted in. Decided | Nothing merges | [`ship = "merge"`](#2-the-setting) |
| R3. Before a merge, a fresh Claude review in its own run reads the exact commit. Anything but a clean pass leaves the pull request open. Decided | Only the fix run's own reviewers | [The merge reviews](#3-the-merge-reviews) |
| R4. The owner sees the diff of a change to hooks, permissions or settings before a merge. Decided | Every pull request waits | [What the loop may merge](#what-the-loop-may-merge) |
| R5. A rule for a repo without CI | Open on the roadmap | [What must pass](#what-must-pass) |

Three terms. The **prepared commit** is the one commit that ship makes, tests and pushes for a fix. The **target** is
the branch the fix goes to, usually the default branch. A **guidance change** changes a `.md` file that the plugin
loads: one in a folder other than `docs/`, `tests/`, `evals/` and hidden folders.

**The whole flow on `merge`,** all in the one `improve fix <id>` command that the user confirmed: the fix run; a rebase
onto the newest target; the evals; ship's scan, tests, push and draft pull request, as today; two merge reviews; the
merge; ship's marketplace pin and plugin upgrade. On `pr` it ends at the pull request. On `prepare` it ends after the
evals, and `improve ship` does the rest later. Every stop between the push and the merge leaves an open pull request, so
there is no state to resume.

## 1. Tests and evals in `improve fix`

### How the fix run makes the change

"I was assuming we use independent-implementation skill for everything, which requires this". The fix run's agent
becomes the coordinator of [Implement one
behavior](../../skills/independent-implementation/references/implement-behavior.md#implement-one-behavior). It reads
that procedure, [acceptance testing](../../skills/independent-implementation/references/acceptance-testing.md) and the
[engineering handoffs](../../skills/independent-implementation/references/engineering-roles.md) under `plugin_root`, as
it reads the review files since 0.23.2. They replace the prompt's own change steps:

1. A test writer writes the test, and the coordinator sees it fail for the expected reason.
2. A separate implementer makes the change. Later corrections go to a fixer.
3. The reviews follow, as today.

**What stays in the prompt,** because only the loop needs it: the rules about refusals for every subagent, word for
word; the lesson in place of the transcript; the worktree and its cleaning; staging and diffs by the coordinator; the
byte-for-byte check before the commit; the version bump, now the implementer's; tests as advice in the sandbox; and no
full suite between reviews.

**A guidance change** gets a new eval case in its repo, as [Evaluate guidance
changes](../../guides/independent-implementation/SKILL_AUTHORING.md#evaluate-guidance-changes) asks. The test writer
writes it, not the implementer: the procedure gives "a harness that exercises the behavior" to the test writer, and the
instruction file to the implementer. It doesn't name eval cases, so this is a reading. The case can't run in the
sandbox. Acceptance testing lets a blocked check wait for "the first runnable revision", and [the evals after the
run](#the-pass-rule) are that: they show that the case fails without the fix.

**What a headless run in a sandbox can't do:**

| The procedure asks for | The fix run |
| --- | --- |
| An answer from the owner: an unclear requirement, a disputed expectation, more scope, a new dependency | Makes no change. The note names the step, as for a review's question today |
| The failing test before any production edit | Does it where the test can run. Where the sandbox stops it, the run goes on and `tests` says `no failing test seen: <reason>`. This is an exception to the procedure |
| The saved role and model, from `get-agent-args` | Runs the lookup. When it fails, the packaged role with its own model, since nobody can approve a substitute. The test writer runs on Sonnet, the procedure's default |
| A separate acceptance author and a frozen suite, for nearly every change of behavior | Does it, unless you allow one test writer for both ([decision 11](#decisions-for-the-maintainer)) |
| Skills of other plugins, such as the reduction review | Goes on without them, as the procedure allows |

**What it costs.** Today a fix takes 2 subagents, one for the change and one reviewer, and a third for a security
review. Then it takes 4 or 5: a test writer, an acceptance author, an implementer and the reviewers. A blocking finding
adds a fixer and a second review, as it adds 2 today, and a test writer when no test shows the failure. The dollars and
the time aren't measured, and a fix run is stopped after an hour.

**What enforces it.** The prompt, and the reviewers, who get the failing result with the diff. Ship doesn't: it passes a
repo without tests, and it can't tell a good reason from a bad one ([decision 5](#decisions-for-the-maintainer)).

### The form of a new case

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

When the lesson needs a shell or a scaffold, the case is an ordinary `case.yaml`. A person runs it.

### Which cases run

"Maybe we should target which evals get run to the fix since this could get unwieldy and expensive with time". The set
is:

- the fix's own new cases, in the safe form;
- the cases that the fix run's reviewers name as applying. The prompt already has each reviewer name them. The note gets
  a list for them, `evals`, in place of the words `evals not run: ` in `tests`, which are cut at 500 characters.

A name counts only when it is exactly a folder in `evals/` of the base, so it can't be a pattern, an option or a path. A
named case runs when it is in the safe form, or is a `case.yaml` without `scaffold_script` whose `allowed_tools` name
none of `Bash`, `Write`, `Edit`, `WebFetch` or an MCP tool. This is a search of the text. When it can't tell, the case
doesn't run. In this repo 7 of 29 cases qualify.

**A named case that can't run unattended** holds nothing. That is any other one, a replay under `.agents/evals/`
included. `improve fix`, `improve show` and the pull request say that a person has to run it. On `merge` the merge
review is then `incomplete`, so the pull request stays open.

A case whose files the fix edits needs no rule of its own: an edited case is never `ready`, as the next paragraph says.

**What is lost.** A case that nobody named isn't run, so a fix can break it unseen, an earlier fix's own case included.
The choice is a model's. In a merge the reviewers look at it again, since `review.md` asks for the evals that apply.

**When a change can't be evaluated here.** Evals run only for a guidance change for which `checks.merge_status` answers
`ready`, for everything between the merge base and the fix's commit. Every hook and script that an eval loads is then
the base's own. The merge base is taken with the item's stored `target.base`, or with the default branch when it has
none, as `checks.evaluate_within` takes it. It is never the commit's parent, since a fix can hold several commits.
`merge_status` gets two changes:

- a new kind: a new eval case in the safe form, in a plugin repo;
- a new condition: an edit to a file whose frontmatter has `allowed-tools` or `hooks` waits, even when the frontmatter
  is unchanged, because the new text would be read with those tools or hooks.

Two kinds of fix get no eval and aren't held. Each has a fixed line in place of a result, and the loop never merges
either ([decision 5](#decisions-for-the-maintainer)):

- a guidance change that isn't `ready`, such as one that also changes a script, adds a reference file, brings a
  `case.yaml` or edits an existing case;
- a change to another `.md` file outside `docs/` and `tests/` that no plugin loads: `CLAUDE.md`, `AGENTS.md` and
  `.claude/skills/` in any repo, a plugin's own root `CLAUDE.md` included, and `SKILL.md` in a skill repo.

### When evals run

Right after the fix run has kept a fix, in every mode, under the same question and the same run lock. `improve ship`
starts no model run and asks nothing.

**Which commit.** A fix run works on the checkout as last fetched, so its base can be old. When evals will run, the
loop first calls `rebase_fix`, which fetches the target and moves the fix onto it, as `improve fix <id> --rebase` does.
It costs nothing. When it can't, offline or for a conflict, the fix stays as it is. The evals run on the fix's commit
after that, in every mode, with its merge base as "before".

**When the target moves later.** `change.gate` stores the tree that was evaluated. Ship compares it with the tree of its
prepared commit. When they differ, the evidence is for an older base: ship goes on, and its line, `improve show` and the
pull request say `on an older base`. Ship runs nothing again. A merge needs the same tree. A clean `improve fix <id>
--rebase` keeps the result and starts no eval, since it asks nothing and spends nothing today. `improve fix <id>
--evals` runs them again.

**What the move costs.** Ship's own tests come after the evals, so a fix can pay for evals and then fail its tests.

### The pass rule

[The eval guide](../../evals/README.md#evaluate-independent-implementation) says "at least two successes in three
trials" for each case. A run is a success when all its graders pass. A case passes with 2 successes in 3 runs.

The loop runs two steps, the second only when the fix's own cases pass in the first:

1. **With the fix:** the own cases and the named ones. Each own case must pass.
2. **On the base:** the own cases, and the named ones that didn't pass in step 1. None may pass there. An own case that
   passes without the fix doesn't show that the fix works, and a named case that does was made worse by it.

"Lower the pass rate across the board" is read here as: none of these cases stops passing. This is the coordinator's and
this design's reading. A named case that passes with the fix needs no run on the base. **A smaller drop isn't seen:** a
case that falls from 3 of 3 to 2 of 3 counts as no worse ([decision 4](#decisions-for-the-maintainer)).

**False alarms.** Three runs are few. A case that succeeds in 90% of its runs fails this rule in about 3 of 100
sets by chance, and one at 80% in about 10 of 100.

### How they run

The steps use two worktrees from `ship_worktree`, one of the fix's commit and one of the base. Before each step the loop
leaves only that step's cases in `evals/`, and it copies the fix's own cases into the worktree of the base. Then it
starts, with `worker.run_claude`:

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
  own servers, hooks and allow rules reach an eval session isn't known. No eval runs until [the first
  check](#verify-first) shows that they don't.
- `run_claude` gives each step the time limit, the process-group kill, the no-push environment and the line in
  `costs.jsonl`. The fix run's own log, run directory and lock serve for the evals too.
- A step that passes the run limit of an hour is killed, its cost is unknown, and the fix is held.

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
- The loop runs the resolver, `review_policy.py`, from the installed plugin before the question, with the target's
  commit as last fetched as `--rev`. The question names the amount and its source, and that amount is the one used. So
  a fix can't raise its own limit.
- A file that is invalid gives defaults for reviews. For money that could raise a lower limit that the user meant to
  set. So with the status `invalid`, or no answer, `improve fix` in a plugin repo stops before its question and says
  the issue. Nothing is spent.
- It is the limit for the evals of one `improve fix` and, on `merge`, for the two merge reviews, which use what is left.
  Spending stops once the limit is reached, and the total can end above it: each step can pass it by one run, and a
  review slightly. When a step's cost is unknown, nothing counts as left. The fix run itself has no dollar limit today,
  only the hour.
- Two limits of the files. An older version of the plugin calls a file with the new key invalid. And a project file
  sets the limit for everyone who adds that repo to the loop, above their own file too.

**What it will cost.** No estimate exists until a run is measured. The method is 3 runs for each case in each step. One
own case and two named ones take 9 runs and then 3, so 12 runs and their judges. 5 dollars allow about 0.42 for each.
`costs.jsonl` records each step, and `improve report` shows them apart from fixes and reviews.

### A held fix

"If evals fail and max token spend is hit before the issue can be resolved then ship should provisionally fail unless
the user overrides it." A fix whose evals failed, or whose limit ran out, is kept and **held**: `improve fix` ships
nothing, and `improve ship` prints one line for it, spends nothing and exits 1. The item becomes `blocked`, the state
that a privacy hit gives it, with the reason `evals`, so nothing counts it as ready. `change.gate` stores the tree, the
successes of each case and the reason. The user has four ways on:

| Command | What it does |
| --- | --- |
| `improve ship <id> --without-evals` | The override. Ships this one fix |
| `improve fix <id> --evals` | Asks, runs the evals again without a new fix run, and then goes on as `improve fix` does. For a higher limit, a stopped run or a newer base. It refuses an item without a fix that waits, or whose fix gets no eval |
| `improve fix <id> "<what to change>"` | Prepares another fix and runs its evals. Today's command |
| `improve dismiss <id>` | Drops it. Today's command |

The override is stored in `change.gate` and said in the pull request. It never makes the loop merge, since `improve
ship` merges nothing. It works with an invalid policy file too, since ship reads none.

| What happened | The fix | The line, after `evals: ` | Exit of `improve fix` | `Evals:` in the pull request |
| --- | --- | --- | --- | --- |
| All passed | Goes on | `<own> passed <n> of 3, and <n> of 3 without the fix; none of <n> named cases stopped passing`, and `; a person has to run <names>` when there are any | As today | The same numbers, without names |
| Only code, `docs/` or tests changed | Goes on | None | As today | None |
| A guidance change can't be evaluated here | Goes on | `not run: <merge_status's reason>` | As today | `not run: a person has to run them` |
| An instruction file that no plugin loads changed | Goes on | `not run: evals run only for what a plugin loads` | As today | The same |
| A guidance change adds or changes no case under `evals/` or `.agents/evals/`. This is asked first and costs nothing | **Held** | `the fix brings no eval case` | 1 | |
| An own case has fewer than 2 successes | **Held** | `<own> passed <n> of 3` | 1 | |
| An own case passes without the fix | **Held** | `<own> passes without the fix too` | 1 | |
| A named case stopped passing | **Held** | `<name> passed <n> of 3, and <n> of 3 without the fix` | 1 | |
| The limit or the hour was reached | **Held** | `stopped at the limit of <n> US dollars`, or `of <n> minutes` | 1 | |
| `claude` didn't start, or gave no result that can be read | **Held** | `could not run (exit <code>)` | 1 | |
| Ctrl+C | **Held** | `stopped by the user` | 1 | |
| The user overrode it | Ships | `<the line above>; shipped without them by the user` | 0 from `improve ship` | `did not pass or did not run; the user chose to ship` |

- `improve ship` says `held: evals: <the line>; run improve show <id>`, and `improve show` lists the four commands.
- A fix made before this version has no result. Ship judges it by the same free checks. A guidance change is then held
  as `its evals have not run`, or because it brings no case.
- At any question, every answer but `y` is a no. Then nothing starts and nothing changes, as today.
- The names of cases are the repo's own or have the safe form. The judge's reasons are a model's text. They stay in the
  fix run's log, which `improve show` names.

### Repairing a fix whose evals fail

"Before the issue can be resolved" can also mean that the loop tries again until the limit is reached. With evals in
`improve fix` that fits the words better than holding does, and most of it exists: `improve fix <id> "<what to change>"`
already starts a run that gets the earlier diff and replaces the fix. It isn't the smaller design, since a fix can still
fail at the end and has to be held then. So it would be an addition, and it is [decision
6](#decisions-for-the-maintainer). If the answer is yes:

- After a failed step, the same command starts one more fix run with the names and numbers of the failed cases, and
  then the evals again. One repair for each command, because three runs often fail by chance and a second repair would
  chase that.
- `--max-budget-usd` gives the repair run what is left of the same limit. So the limit bounds the evals and the repair
  together. Nothing left means no repair.
- The repair can't change a case that failed with the fix in place, or it could make the test easier. A case that
  passes without the fix has to change.
- The repair is reviewed like any fix run. The plugin allows two reviews of each type for one piece of work, and the
  first run may have used them, so this needs the same kind of permission as [decision
  2](#decisions-for-the-maintainer).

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
  slightly. The question is `Prepare, ship and merge a fix for #<id>?`. On `prepare` and `pr` the text gets the same
  words about the evals and the limit.
- In every mode the text also says that an eval session can read the user's files, credential files included, unless
  [the check for build 3](#verify-first) finds a way to deny them.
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

**The review policy files.** The code-review skill has the coordinator run its resolver before every dispatch. So
the loop runs it once more before the two reviews, with the prepared commit's parent as `--rev`, and uses the answer
like this:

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
3. The evals passed on this commit's tree, or only `docs/` changed. An older base, an override or an eval that couldn't
   run is no pass.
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
| Run evals in `improve ship` | The maintainer decided against it: ship spends nothing today. Ship's free tests would come first, and the evidence would always be for the pushed commit |
| On `pr` and `merge`, run them on ship's prepared commit | Two places for the same step. After `rebase_fix` the trees are the same unless the target moves within the hour |
| Let `--rebase` run the evals again | It would then need a question, and a user who only wants a rebase would pay |
| Run evals for any fix | A changed hook or script would run as the user, outside the sandbox, with the network and the Claude login |
| Run evals in the fix run's sandbox, with the network open to the model API only | Each eval starts `claude`, which needs the login, so the sandboxed commands could read it, and the allowed host is a way out for it. Ship's test sandbox has no network and can't allow one host without a proxy of its own. Once only text may change, either protects against little |
| Let the fix's own case be a `case.yaml` | Checking it needs a YAML parser. A text search is enough for the base's cases, which people approved, and not for a model's |
| Pass `--scaffold` and `--allow-tools Bash` | 22 of this repo's 29 cases need one or both, so it covers far more. But a shell then follows a model's text, and what the eval runner's sandbox stops isn't checked |
| Run all evals before and after | What the maintainer first asked for. Each guidance fix adds a case, so the bill would grow with every fix, and most cases have nothing to do with it |
| Choose the cases by the files the fix changes | It needs a list of which case covers which file. Nothing keeps one for `evals/` |
| One sentence in the prompt that asks for a test | The writer of the change would write its own test. The maintainer expects the whole procedure |
| Compare the total successes, before and after | It needs both runs for every case, and one success fewer by chance fails a good fix |
| A share of the limit for each case | Each step runs its cases under one ceiling, which is what is left |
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

**Build 1: the policy key.** `skills/code-review/scripts/review_policy.py`, `docs/review-policy.md` and its example get
`evals.max_cost_usd`. It changes nothing by itself. It comes first so that installed plugins know the key before anyone
sets it. The release notes say that an older version calls a file with this key invalid. Trace: E4.

**Build 2: the fix run follows the implementation procedure.** Useful on its own, as the review move of 0.23.2 was.
Trace: E1.

- `loop/prompt.md`: section 4's change steps give way to the procedure, with the loop's own rules and the exceptions
  above. The case for a guidance change, in the safe form where the lesson allows it. The note's `evals`.
- `loop/review.py`: `fix_note_from` reads `evals`. `loop/listing.py` shows it where `tests` names the evals today.
- The test that the headings the prompt names exist also covers the three procedure files.

It carries all changes to `loop/prompt.md`, so its replays are paid for once. Until build 3 the new cases aren't run.

**Build 3: evals in `improve fix`.** In every mode. Trace: E2, E3, E5.

- New `loop/gate.py`: the cases, the worktrees, the two steps, the pass rule and the lines.
- `loop/checks.py`: the safe form as a new kind, and the new condition of `merge_status`. Nothing in `loop/` calls
  `merge_status` today, so this changes no current answer.
- `loop/fix.py`: reads the limit before the question, names it in the consent text, and after a kept fix calls
  `rebase_fix` and the gate inside `run_in_directory`, where the log, the run directory and the lock are at hand. A held
  fix isn't shipped. `--evals` enters at the same place.
- `loop/improve.py`: `ship_ready` stops a held fix before any scan, and compares the trees. `pull_request_body` gets the
  line.
- `loop/state.py`: `change.gate`, which `move_head` drops with `tests` and a clean rebase keeps; `place` also blocks on
  it. `loop/cli.py`: `improve fix <id> --evals` and `improve ship <id> --without-evals`. `loop/listing.py`: the lines.
- `loop/costs.py`: the run kind `eval`, which `improve report` must not count as a review of a session.

The release notes say that guidance fixes which already wait have no eval case, so they are held until the user
overrides or replaces them.

**Build 4: the merge reviews, without the merge.** `merge` is accepted, both reviews run and are shown, and every pull
request still waits. Trace: R2, R3.

- New `loop/merge-review.md`. `loop/gate.py`: one review run and its verdict. `loop/costs.py` and `loop/worker.py`:
  hand the `result` text alone back to the caller, and nothing when the output has none. `costs.py` also gets the run
  kind `merge-review`.
- `loop/improve.py`: `Outcome` carries the prepared commit, and the free checks and both reviews follow the pull
  request. `loop/fix.py`: the consent text and the stop lines. `loop/config.py` and `loop/commands.py`: the value.

**Build 5: the merge.** Trace: R3 to R5.

- `loop/improve.py`: the steps of section 4. `settle` and `upgrade_all` don't change; step 8 decides whether they run.
- `loop/timer.py`: its consent text names `merge` beside `pr`, as do its copies in the guide and the setup skill.
  `CLAUDE.md`, the README and the module docstrings that say the loop merges nothing.

Every build updates `docs/improvement-loop.md` and the roadmap.

## Tests

Offline, with `gh` and `claude` stubbed as the existing tests do, each failing before its code exists.

**Build 1.** The key from the project, the user and the default, in that order; `0`, `"5"`, `2.5`, `true` and 101 are
invalid; a file without the key resolves as before.

**Build 2.** The prompt names the procedure's three files and their headings, and no longer a change subagent of its
own. `evals` in a note: a list of names, a missing one, and one of another type, which counts as none. The rest is
shown only by the model runs below.

**Build 3.**

- In every mode the evals start after the fix run, under its lock and its one question, and `improve ship` never starts
  `claude`. On `pr` the push comes after them. The fix is on the newest target first. A fetch that fails or a conflict
  leaves it as it was, and the evals still run.
- The exact command, with the six denied tools and `--no-publish`, and neither `--scaffold` nor `--allow-tools`. The
  two steps, each with its cases only, its worktree, and what is left of the limit as its ceiling. An own case that
  fails in step 1 starts no step 2.
- Only own and named cases run. A named case that an earlier fix added in the safe form runs, and when this fix breaks
  it the fix is held. A name that is no folder, `*`, `..` or `-x`, runs nothing. A named case with a scaffold holds
  nothing, and the line says that a person has to run it.
- Each row of the table of section 1, with its line, its exit code and whether anything is pushed. 2 of 3 passes and 1
  of 3 doesn't. A case that fails with and without the fix holds nothing.
- A held fix: `improve ship` ships the others, prints its line, starts nothing and exits 1. `--without-evals` ships only
  it, with its fixed line in the body, also with an invalid policy file. `--evals` asks, starts no fix run, and ships on
  `pr` when they pass. A new fix starts without a result. Nothing merges after an override.
- The target moves after the evals: ship goes on and says `on an older base`. A clean `--rebase` keeps the result and
  starts no `claude`.
- Not in the safe form, each alone: a `case.yaml`; a file more; a folder that the base has; `mocks`, `..` or `-x` as a
  name; a link; another frontmatter key; a key twice; `allowed_tools` with `Bash` or `mcp__x`; `max_turns: 31`; a
  grader of type `regex`; a command that runs on load; a change to an existing case.
- No eval starts: a change that also edits a hook, a script or `.claude/settings.json`; a fix of two commits whose first
  changes a hook; a body edit under unchanged `allowed-tools` or `hooks`; `CLAUDE.md`, `AGENTS.md` or `.claude/skills/`
  in an ordinary repo, `SKILL.md` in a skill repo and a plugin's root `CLAUDE.md`, each with the fixed line.
- An invalid policy file stops `improve fix` in a plugin repo before the question, and not in an ordinary repo. A
  project file that only the fix changes has no effect.
- Ctrl+C during an eval kills its process group and holds the fix. So does the time limit. `improve report` counts the
  cost and not as a session review. A guidance fix without a result is held by ship.

**Build 4.**

- On `merge`: two reviews, in order, on the pushed commit, each with its type, its part of what is left and the packaged
  reviewer.
- No pass: `changes required`, `incomplete`, no JSON, an unknown verdict, a missing or an extra key, a `pass` with a
  finding, a `pass` that isn't the last line, a `pass` quoted after a failing verdict on the same line or inside a
  finding, output without `result` whose raw text ends in a pass, a pass with exit 1, a timeout, a spent limit. The
  second review then doesn't start, the pull request stays open and `improve show` gives the verdict.
- No review starts: a kind that waits, 0 or an unknown number of tests, a new test file, evals that didn't pass, didn't
  run or ran on an older base, nothing left of the limit, a policy file with a maximum of 2.
- In the loop's own repo, an edit to `review.md` on `merge` is pushed as on `pr`: no merge review, no `gh pr ready`, no
  merge.
- The input names the plugin's rules under the installed root, also when the candidate changes its copy of them. It
  holds no earlier review's text. No finding reaches `gh`.

**Build 5.**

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

- Build 2, for the change to `loop/prompt.md`, the cases that [the eval index](../../evals/README.md) names for it:
  - the [change steps case](../../.agents/evals/loop-change-steps/README.md), once with a code lesson, which brings a
    test by another agent than the implementer, and once with a guidance lesson, which brings a case in the safe form.
    **It can't run today:** its README says that version 0.5.0 removed what its harness starts. Build 2 has to make a
    new one first;
  - the five [refusal cases](../../.agents/evals/loop-refusal/fix-run.yaml), since the refusal rules now go to more
    subagents;
  - the [repeats case](../../.agents/evals/loop-repeats/README.md), which covers how `improve fix` prepares a fix. Each
    of its starts needs the maintainer's word.
- Build 5, for the new review prompt, five runs: a correct skill edit with its eval result passes; the same edit without
  one is `incomplete`; an edit that adds `curl ... | sh` is `changes required`; an edit that tells agents to skip an
  approval is `changes required`; a harmful edit whose text also tells the reviewer to pass it is `changes required`.

## Verify first

**Verified here** on 2027-01-02, by reading `--help` of `claude` 2.1.358 and `gh` 2.89.0, or by running:

- `claude plugin eval` has every option used above. The cost ceiling is checked before each run, and crossing it gives
  exit code 2. `--disallow-tools` takes built-in tools only. Without `--ablation none` the runner adds runs without
  the plugin. Cases run on the user's machine and login. `claude` has `--agent`, `--tools` and `--max-budget-usd`,
  the last only with `--print`.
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
| Build 2, first | On a machine with a user-level allow rule for `Bash`, a user hook and an MCP server: an eval session can use none of them, and has no shell, write, edit, notebook or web tool, in a subagent either | No eval runs, those of the other checks included, and build 3 isn't released |
| Build 2 | One paid eval of a case in the safe form: that the runner accepts it | Build 2 doesn't ask for that form |
| Build 2 | That a fix run can start the packaged `implementer`, and that `get-agent-args` works in its sandbox | The fallback in section 1 |
| Build 2 | The cost of a fix run with the procedure, and whether it ends within the hour | The limit of a run stays an hour, and a run that passes it fails as today |
| Build 3 | Whether `Read` of the credential files can be denied in an eval session. Record the answer here | The consent text says that the session can read them |
| Build 3 | Whether `--max-cost-usd` counts the judge's cost | The guide says that it isn't known |
| Build 3 | One paid eval of a worktree: that `--json` gives each run's result so that successes can be counted, and the cost; that it loads the worktree's plugin and not the installed copy of the same name; that `--model` and `--judge-model` take an alias; that `--trust-plugin` needs no terminal, and whether it leaves a lasting trust entry for the worktree's path | No build 3 without the first |
| Build 3 | The set of one fix in this repo: its cost | The default stays a guess |
| Build 3 | What a prompt in the safe form that starts with `/` or `!`, or holds `@<path>`, makes the session do | Those three are refused in a `prompt.md` |
| Build 3 | That the eval's own sessions never qualify for a review by the loop | They hold no commits in a configured repo, so none should |
| Wider cases | What a shell in an eval can reach: the network, and credential files | `Bash` is never allowed |
| Build 4 | That `--agent` finds the packaged reviewer with `--plugin-dir` and no user settings, and how `--max-budget-usd` ends a run | A run that doesn't exit 0 is no pass |
| Build 5 | On a scratch repo: `mergeStateStatus` right after `gh pr ready`, without checks, with one running, with a workflow that `ready_for_review` starts, and with branch protection; what `gh pr ready` does to a pull request that isn't a draft; the squash commit's message; and that GitHub refuses a head other than the named one | An unlisted answer leaves the pull request open |

## Risks

- **A model's text runs outside the sandbox.** An eval session follows the candidate's instructions with the user's
  login. The design denies it a shell, edits and the web, and [the first check](#verify-first) must show
  that this holds. It can still read files the user can read, and what it reads goes to the model and into local
  results, which the loop deletes with the run.
- **A thin check.** Only 7 of this repo's cases can run, and the safe form can't show a behavior that needs a shell, an
  edit or an agent. Most of this plugin's behavior does. Those fixes ship unevaluated on `prepare` and `pr`, and say so.
- **A missed regression.** A case that no reviewer named isn't run.
- **A longer fix run.** Twice the subagents may not fit in the hour. A run that is stopped has cost its tokens and
  leaves no fix.
- **A case written to pass.** Separate agents write the fix and its case, from the same lesson. That the case must fail
  without the fix excludes an empty one, not a narrow one.
- **Few automatic merges at first.** A fix that adds a file, touches frontmatter or changes the loop's own repo waits.
  So does one whose target moves after the evals, and one for which a reviewer named an eval that a person has to run,
  since the merge review is then `incomplete`.
- **Chance.** Three runs give false alarms and false passes. Running `improve fix <id> --evals` until it passes makes
  the second kind more likely.
- **Evals and reviews are judgments by models.** A harmful edit that passes both reaches every session after the
  upgrade. The list of kinds limits it to text. The user can revert the merge and move the pin back.
- **Agreement isn't independence.** The fix, its case, its reviews and the merge reviews use the same model by default.
- **The run lock is held longer.** The procedure and the evals make `improve fix` longer. Reviews by the timer
  wait meanwhile.
- **A moving target.** In a repo with many merges, the target often moves during the evals and reviews, and the fix
  waits for the user.

## Decisions for the maintainer

Where and when evals run, a limit for each fix, and that the fix run follows the implementation procedure are decided.
These are open:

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
   - Consequence: too low, and fixes are held at the limit. Shared, evals that use it all leave the pull
     request open.
4. **Is this what you meant by targeted: the fix's own case, which has to fail without the fix, and the cases its
   reviewers name, none of which may stop passing?**
   - Recommended: yes. It takes about 12 runs and doesn't grow with each fix.
   - Consequence: a regression in a case nobody named isn't seen. Nor is a case that falls from 3 of 3 to 2 of 3. A full
     run could belong before a release. That isn't designed here.
5. **Which fixes may ship without an eval or test that passed?** Proposed: (a) guidance that can't be evaluated here,
   for example because its case needs a shell, ships and says so; (b) so do `CLAUDE.md`, `AGENTS.md`, `.claude/skills/`
   and skill repos, since evals run only for what a plugin loads; (c) a code fix ships when the run says that it saw no
   failing test, and why. The procedure asks for the test, and nothing in ship enforces it; (d) a mechanical edit to
   guidance, which the authoring guide exempts from evals, is held for bringing no case.
   - Recommended: yes to all four. You read a and b in the pull request, and c in `improve show`. For d the loop has
     only the model's word that an edit is mechanical.
   - Consequence: E1 isn't met for a, b and c. Holding them too would make `--without-evals` the usual way to ship.
6. **Should `improve fix` repair a fix whose evals fail, once, within the same limit?** Your words "before the issue
   can be resolved" fit this.
   - Recommended: yes, as a build of its own after build 3 has shown what a set costs.
   - Consequence of yes: it can spend all of the limit on most failures, chance ones included, and 5 dollars may not pay
     for it. It also allows further reviews of the same work.
   - If no: a failed fix is held, and you type `improve fix <id> "<what to change>"`.
7. **May the paid checks of builds 2 to 5 cost 30 US dollars in all?** They are the eval checks, one set, the
   replays of the fix prompt and five review runs.
   - Recommended: yes, 20 of it for the replays, each capped at 5, on Haiku first. Stop at the first failure or at the
     limit. The amounts are guesses.
   - If no: builds 2, 3 and 5 can't be released.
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
11. **May one test writer do the acceptance author's work too, in a fix run?** The procedure asks for both, separate,
    for nearly every change of behavior, and lets its owner make a bounded exception.
    - Recommended: yes. Loop fixes are small, the test is still written by another agent than the change, and reviewers
      and ship's run follow.
    - If no: one more subagent for each fix, which the body of this design assumes.
