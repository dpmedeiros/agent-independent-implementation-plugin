# Improvement loop: evals for each fix

**Status.** Split on 2027-01-02 by the maintainer's decision: this design keeps the evals, and automatic merging is [a
parked draft](improvement-loop-merging.md). Three design reviews and three security reviews were used on earlier texts,
and this text is corrected for the third of each. A security review of these corrections passed; the design corrections had no further review.
Approved by the maintainer on 2027-01-02 ("Approve as recommended"), with the six decisions at the end decided as
recommended. Builds 1 and 2 are built, in 0.23.3 and 0.23.4; build 3 isn't. The maintainer also decided that day:
"I think we postpone transcript replay until we truly find a need for it".

Written from `loop/` at `f277508` (0.23.2), for row 13 of [the roadmap](improvement-loop-roadmap.md#releases). It builds
on [the reduced design](improvement-loop-reduction.md), whose other rules stand. Everything is a proposal unless it is
marked decided.

## Why

The maintainer on 2027-01-01: "There's no way to have the fix tool set a eval budget for each fix?" On 2027-01-02, which
decides E1 to E5:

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

Three later answers that day changed parts of it:

- **When.** `improve review` and `improve fix` spend model tokens today, and `improve ship` spends none. So the
  maintainer chose "At fix": "Evals run once the fix run ends, under the question fix already asks. Ship stays free of
  token spend."
- **Which evals.** "Maybe we should target which evals get run to the fix since this could get unwieldy and expensive
  with time". The word is "maybe". The coordinator and this text read it as replacing the run of all evals ([decision
  2](#decisions-for-the-maintainer)).
- **Tests.** "Fixes writing tests: I was assuming we use independent-implementation skill for everything, which requires
  this". That is taken as the requirement.

| Requirement | Met today by | What this design adds |
| --- | --- | --- |
| E1. The fix run follows the plugin's implementation procedure, so the fix carries a test or an eval that shows it works. Decided | Only its review follows the plugin's rules, since 0.23.2. One subagent makes the whole change, and nothing tells it to write a test | [How the fix run makes the change](#how-the-fix-run-makes-the-change) |
| E2. The standard pass rate of 2 in 3, and no lower pass rate in the evals that bear on the fix. Decided, but for the set | The threshold is in `evals/README.md`. Nothing applies it to a fix | [Which cases run](#which-cases-run), [the pass rule](#the-pass-rule) |
| E3. Evals run in `improve fix`, and ship spends nothing. Decided | No eval runs at all | [When evals run](#when-evals-run) |
| E4. A limit from the repo's policy, else the user's, else a default. Decided | The review policy files, for reviews only | [The limit](#the-limit) |
| E5. Ship fails provisionally, unless the user overrides it. Decided | Ship fails only on tests, scans and git | [A held fix](#a-held-fix) |

A **guidance change** changes a `.md` file that the plugin loads: one in a folder other than `docs/`, `tests/`, `evals/`
and hidden folders.

## How the fix run makes the change

The fix run's agent becomes the coordinator of [Implement one
behavior](../../skills/independent-implementation/references/implement-behavior.md#implement-one-behavior). It reads
that procedure, [acceptance testing](../../skills/independent-implementation/references/acceptance-testing.md) and the
[engineering handoffs](../../skills/independent-implementation/references/engineering-roles.md) under `plugin_root`, as
it reads the review files since 0.23.2. They replace the prompt's own change steps:

1. A test writer writes the test, and the coordinator sees it fail for the expected reason.
2. A separate implementer makes the change. Later corrections go to a fixer.
3. The reviews follow, as today.

**What stays in the prompt,** because only the loop needs it:

- for every role that writes, the rules that each change subagent has today: work only in the worktree, don't commit, no
  `git config` or upstream, never push or call a GitHub write API, and stop and report where a guide says to ask the
  user;
- for every subagent, the rules about refusals, word for word;
- the lesson in place of the transcript, the cleaning of the worktree, staging and diffs by the coordinator, the
  byte-for-byte check before the commit, and the version bump, now the implementer's;
- tests as advice in the sandbox, and no full suite between reviews.

**A guidance change** gets a new eval case in its repo, as [Evaluate guidance
changes](../../guides/independent-implementation/SKILL_AUTHORING.md#evaluate-guidance-changes) asks. The test writer
writes it: the procedure gives "a harness that exercises the behavior" to the test writer. It doesn't name eval cases,
so this is a reading. The case can't run in the sandbox. Acceptance testing lets a blocked check wait for "the first
runnable revision", and [the evals after the run](#the-pass-rule) are that.

**What a headless run in a sandbox can't do:**

| The procedure asks for | The fix run |
| --- | --- |
| An answer from the owner: an unclear requirement, a disputed expectation, more scope, a new dependency | Makes no change. The note names the step, as for a review's question today |
| The failing test before any production edit | Does it where the test can run. Where the sandbox stops it, the run goes on, and the note says `no failing test seen: <reason>`. This is an exception to the procedure |
| The saved role and model, from `get-agent-args` | Runs the lookup. When it fails, the packaged role with its own model, since nobody can approve a substitute. The test writer runs on Sonnet, the procedure's default |
| A separate acceptance author and a frozen suite, for nearly every change of behavior | Does it, unless you allow one test writer for both ([decision 6](#decisions-for-the-maintainer)) |
| Skills of other plugins, such as the reduction review | Goes on without them, as the procedure allows |

**What it costs.** Today a fix takes 2 subagents, or 3 with a security review. Then it takes 4 or 5, and a blocking
finding adds a fixer and a second review. The dollars and the time aren't measured. `IMPROVEMENT_LOOP_TIMEOUT` sets when
a run is stopped, an hour by default. The run time is measured before build 2 is released.

**What enforces it.** The prompt, and the reviewers, who get the failing result with the diff. Ship doesn't: it passes a
repo without tests, and it can't tell a good reason from a bad one ([decision 3](#decisions-for-the-maintainer)).

## The form of a new case

**The safe form.** A model wrote the case, and the case decides what an eval session may use. So the loop runs it
without a person only in one narrow form, which it checks from the files. It is the runner's second format, `prompt.md`
beside `graders/`. The standard library has no YAML parser, and this form can be checked line by line:

- The files are new, regular files: `evals/<name>/prompt.md` and one or more `evals/<name>/graders/<grader>.md`. The
  base has no `evals/<name>/`, and nothing else is in it.
- `<name>` and `<grader>` have small letters, digits and `-`, start with a letter or digit, and have at most 100
  characters. Neither is `mocks`, `claude` or `agents`, since a `claude.md` can be loaded as instructions.
- Every file is UTF-8 without a NUL byte, by the check that `merge_status` has. The frontmatter is ASCII.
- The frontmatter of `prompt.md` has only `max_turns:` with a whole number up to 30, and `allowed_tools:` with names
  from `Read`, `Glob`, `Grep` and `Skill`. That of a grader has only `type: llm` and, if at all, `weight: 1`.
- No file holds a command that runs on load, also by the check of `merge_status`. The text of `prompt.md` doesn't start
  with `/` or `!` and has no `@`.

So it has no scaffold, shell, edits, mocks or further plugin, and no grader but the judge, the model that grades a run.
What remains is a model's text for two readers: a session that can read files, and the judge. Whether the judge can use
a tool isn't known, so no model-written case runs until [the first check](#verify-first) shows that it can't.

When the lesson needs a shell or a scaffold, the case is an ordinary `case.yaml`. A person runs it.

## Which cases run

- The fix's own new cases, in the safe form.
- The cases that the fix run's reviewers name as applying. The prompt already has each reviewer name them. The note gets
  a list for them, `evals`, with the names from all reviewers together. It replaces the words `evals not run: ` in
  `tests`, which are cut at 500 characters. When the list is missing or malformed, the own cases still run, and the line
  adds `no list of evals from the reviewers`.

A name counts only when it is exactly a folder in `evals/` of the base, so it can't be a pattern, an option or a path. A
named case runs when it is in the safe form, or is a `case.yaml` without `scaffold_script` whose `allowed_tools` name
none of `Bash`, `Write`, `Edit`, `WebFetch` or an MCP tool. This is a search of the text. When it can't tell, the case
doesn't run. In this repo 7 of 29 cases qualify.

**Any other named case** holds nothing, a replay under `.agents/evals/` included. `improve fix`, `improve show` and the
pull request say that a person has to run it.

**What is lost.** A case that nobody named isn't run, so a fix can break it unseen, an earlier fix's own case included.

**When a change can't be evaluated here.** Evals run only for a guidance change for which `checks.merge_status` answers
`ready`, for everything between the merge base and the fix's commit. Every hook and script that an eval loads is then
the base's own. The merge base is the one that `checks.evaluate_within` takes, with the item's `target.base` or the
default branch. It is never the commit's parent, since a fix can hold several commits. `merge_status` gets two changes:

- a new kind: a new eval case in the safe form, in a plugin repo;
- a new condition: an edit to a file whose frontmatter has `allowed-tools` or `hooks` waits, even when the frontmatter
  is unchanged, because the new text would be read with those tools or hooks.

Two kinds of fix get no eval and aren't held. Each has a fixed line in place of a result ([decision
3](#decisions-for-the-maintainer)):

- a guidance change that isn't `ready`, such as one that also changes a script, adds a reference file, brings a
  `case.yaml` or edits an existing case;
- a change to another `.md` file outside `docs/` and `tests/` that no plugin loads: `CLAUDE.md`, `AGENTS.md` and
  `.claude/skills/` in any repo, a plugin's own root `CLAUDE.md` included, and `SKILL.md` in a skill repo.

## When evals run

Right after the fix run has kept a fix, in every mode, under the same question and the same run lock. They compare the
fix's commit with its own merge base. Nothing is rebased first. `improve ship` starts no model run and asks nothing.

**When ship rebases.** The checkout can be behind when the fix is made, and the target can move later. When the prepared
commit's parent isn't the base that was evaluated, ship goes on, and its line, `improve show` and the pull request add
`evaluated before ship's rebase`. `improve fix <id> --evals` runs the evals again, when the user wants that.

**What is stored with the change:**

- `change.gate`: the base, the successes of each case, the reason for a hold and the override;
- `change.evals`: the names from the reviewers, which `--evals` needs;
- `change.no_failing_test`: the text `no failing test seen: <reason>`, or null. It is a field of its own in the note.

A clean `improve fix <id> --rebase` keeps all three, and a held fix stays held. That needs code: today `replace_fix` has
`reconcile_item` move the head, `move_head` then clears `change.tests`, and the item becomes `waiting`. When the head
moves in any other way, `change.gate` is dropped, since it describes another commit. A new fix starts without all three.

**What the early run costs.** Ship's own tests come later, so a fix can pay for evals and then fail its tests.

## The pass rule

[The eval guide](../../evals/README.md#evaluate-independent-implementation) says "at least two successes in three
trials" for each case. A run is a success when all its graders pass. A case passes with 2 successes in 3 runs.

The loop runs two steps, the second only when the fix's own cases pass in the first:

1. **With the fix:** the own cases and the named ones. Each own case must pass.
2. **On the base:** the own cases, and the named ones that didn't pass in step 1. None may pass there. An own case that
   passes without the fix doesn't show that the fix works, and a named case that does was made worse by it.

A run that ends in an error is unfinished, in either step. It never counts as "fails without the fix". A case without 3
finished runs gives no result, and the fix is held.

"Lower the pass rate across the board" is read here as: none of these cases stops passing. This is the coordinator's and
this design's reading. A case that falls from 3 of 3 to 2 of 3 counts as no worse ([decision
2](#decisions-for-the-maintainer)).

**False alarms.** A case that succeeds in 90% of its runs fails this rule in about 3 of 100 sets by chance, and one at
80% in about 10 of 100.

## How they run

**A new directory.** The fix agent could write everywhere in the fix run's directory. A `.claude/settings.json`,
`.mcp.json` or link that it left there could reach an eval, because the eval command has none of the options that keep a
fix run safe there (`--setting-sources ""`, `--strict-mcp-config`, `disableAllHooks`). So after the fix run has ended,
the loop makes another directory with `worker.make_run_directory`. It is the evals' working directory and takes their
output, and it is removed afterwards. The log and the lock are the fix run's.

The steps use two worktrees from `ship_worktree`, one of the fix's commit and one of the base. Before each step the loop
leaves only that step's cases in `evals/`, and it copies the fix's own cases into the worktree of the base. Then it
starts, with `worker.run_claude`:

```
claude plugin eval <worktree> --runs 3 --ablation none --model <model> --judge-model opus
    --max-cost-usd <what is left of the limit>
    --disallow-tools Bash Write Edit NotebookEdit WebFetch WebSearch
    --trust-plugin --no-publish --output-dir <evals directory>/<step> --json
```

- `<model>` is the loop's `model` setting. The judge is `opus`, since the eval guide asks for one at least as strong as
  the model it grades. `--scaffold`, `--allow-tools`, `--allow-real-servers` and `--mocks off` are never passed.
  `--no-publish` is required: without it the report may go to claude.ai.
- The loop counts the successes of each case from the JSON. `--threshold` compares a score, so it isn't used.
- `--disallow-tools` takes built-in tools only. Whether the user's own MCP servers, hooks and allow rules reach an eval
  session or its judge isn't known. No eval runs until [the first check](#verify-first) shows that they don't.
- `run_claude` gives each step the time limit, the process-group kill, the no-push environment and the line in
  `costs.jsonl`. A step that passes `IMPROVEMENT_LOOP_TIMEOUT` is killed and its cost is unknown.

## The limit

The plugin's [review policy files](../review-policy.md) already have the order that E4 asks for. They get one new key,
and `config.toml` gets none:

```json
{"evals": {"max_cost_usd": 5}}
```

- The value is a whole number of US dollars from 1 to 100. The project's `.agents/independent-implementation.json`
  wins over `~/.agents/independent-implementation.json`, which wins over the default, 5 ([decision
  1](#decisions-for-the-maintainer)).
- The loop runs the resolver, `review_policy.py`, from the installed plugin before the question, with the target's
  commit as last fetched as `--rev`. So a fix can't raise its own limit. The resolver runs git itself and not through
  `checkout_git`, with a time limit and no lazy fetch.
- The question names the evals, the amount and its source, and says that spending can pass it slightly. It also says
  that an eval session can read the user's files, credential files included, unless a check finds a way to deny them.
- An invalid file gives defaults for reviews. For money that could raise a lower limit that the user meant to set. So
  with the status `invalid`, or no answer, `improve fix` in a plugin repo stops before its question and spends nothing.
  Its message names the file and the problem, and says to correct or remove the file and run `improve fix <id>` again.
- It is the limit for the evals of one command. Spending stops once it is reached, and each step can pass it by one run.
  When a step's cost is unknown, nothing counts as left. The fix run itself has no dollar limit today.
- Two limits of the files. An older version of the plugin calls a file with the new key invalid. And a project file
  sets the limit for everyone who adds that repo to the loop, above their own file too.

**What it will cost.** No estimate exists until a run is measured. One own case and two named ones take 9 runs and then
3, so 12 runs and their judges. 5 dollars allow about 0.42 for each. `improve report` shows evals apart from fixes and
reviews.

## A held fix

A fix whose evals failed, or whose limit ran out, is kept and **held**: `improve fix` ships nothing, and `improve ship`
prints one line for it, spends nothing and exits 1. The item becomes `blocked`, the state that a privacy hit gives it,
with the reason `evals`. The list and the session-start line don't count it as ready to ship. `ready_names` does include
`blocked` items, so ship still sees it and has to skip it by `change.gate`. The user has four ways on:

| Command | What it does |
| --- | --- |
| `improve ship <id> --without-evals` | The override. Ships this one fix, also with an invalid policy file, since ship reads none. The pull request says so. For a fix that isn't held it ships and records nothing, says `#<id> isn't held; run improve ship` and exits 1 |
| `improve fix <id> --evals` | Asks, runs the evals again without a new fix run, and then goes on as `improve fix` does. For a higher limit, a stopped run or a newer base. It refuses an item without a fix that waits, or whose fix gets no eval |
| `improve fix <id> "<what to change>"` | Prepares another fix and runs its evals. Today's command |
| `improve dismiss <id>` | Drops it. Today's command |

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
| The limit or the time limit was reached | **Held** | `stopped at the limit of <n> US dollars`, or `of <n> minutes` | 1 | |
| `claude` didn't start, a run ended in an error, or the result can't be read | **Held** | `did not finish (exit <code>)` | 1 | |
| Ctrl+C | **Held** | `stopped by the user` | 1 | |
| The user overrode it | Ships | `<the line above>; shipped without them by the user` | 0 from `improve ship` | `did not pass or did not run; the user chose to ship` |

- `improve ship` says `held: evals: <the line>; run improve show <id>`, and `improve show` lists the four commands.
- A fix made before this version has no result. Ship judges it by the same free checks. A guidance change is then held
  as `its evals have not run`, or because it brings no case.
- At any question, every answer but `y` is a no. Then nothing starts and nothing changes, as today.
- The judge's reasons are a model's text. They go to the fix run's log, as the raw output of any run without a `result`
  does today, up to 64 KiB. `improve show` names the log, and the user needs the reasons to write an instruction.

## Alternatives

| Alternative | Why not |
| --- | --- |
| Run evals in `improve ship` | The maintainer decided against it: ship spends nothing today |
| Rebase before the evals, and compare trees at ship | More code for evidence that goes stale again when the target moves. One fixed line says it |
| Run evals for any fix | A changed hook or script would run as the user, outside the sandbox, with the network and the Claude login |
| Run evals in the fix run's sandbox, with the network open to the model API only | Each eval starts `claude`, which needs the login, so the sandboxed commands could read it, and the allowed host is a way out for it |
| Let the fix's own case be a `case.yaml` | Checking it needs a YAML parser. A text search is enough for the base's cases, which people approved, and not for a model's |
| Pass `--scaffold` and `--allow-tools Bash` | 22 of this repo's 29 cases need one or both. But a shell then follows a model's text, and what the eval runner's sandbox stops isn't checked |
| Run all evals before and after | What the maintainer first asked for. Each guidance fix adds a case, so the bill would grow with every fix |
| Choose the cases by the files the fix changes | It needs a list of which case covers which file. Nothing keeps one for `evals/` |
| One sentence in the prompt that asks for a test | The writer of the change would write its own test. The maintainer expects the whole procedure |
| Compare the total successes, before and after | It needs both runs for every case, and one success fewer by chance fails a good fix |
| `check_budget_usd` in `config.toml` | The policy files already have the order the maintainer asked for |

## What changes in the code

Each build is one pull request with a version in both manifests, under [the rules for every
release](improvement-loop-redesign.md#rules-that-apply-to-every-release). Every build updates `docs/improvement-loop.md`
and the roadmap.

**Build 1: the policy key.** `skills/code-review/scripts/review_policy.py`, `docs/review-policy.md` and its example get
`evals.max_cost_usd`. It changes nothing by itself. It comes first so that installed plugins know the key before anyone
sets it. The release notes say that an older version calls a file with this key invalid. Trace: E4.

**Build 2: the fix run follows the implementation procedure.** Useful on its own. Trace: E1.

- `loop/prompt.md`: section 4's change steps give way to the procedure, with the loop's own rules and the exceptions
  above, the case for a guidance change, and the note's `evals` and `no_failing_test`.
- `loop/review.py`: `fix_note_from` reads both. `loop/state.py` and `loop/improve.py`: the change stores them, and
  `replace_fix` keeps them. `loop/listing.py` shows them.
- The test that the headings the prompt names exist also covers the three procedure files.

It carries all changes to `loop/prompt.md`, so its replays are paid for once. Until build 3 the new cases aren't run.

**Build 3: evals in `improve fix`.** Trace: E2, E3, E5.

- New `loop/gate.py`: the cases, the worktrees, the two steps, the pass rule and the lines. Its reads of the checkout go
  through `checks.inspect_git`, and a read that fails holds the fix.
- `loop/checks.py`: the safe form as a new kind, and the new condition of `merge_status`. Nothing in `loop/` calls
  `merge_status` today, so this changes no current answer.
- `loop/fix.py`: reads the limit before the question, names it in the consent text, and calls the gate after a kept fix
  with the evals' own directory. Ctrl+C has to work again there, since `run_fix` ignores it once its run has ended.
  `--evals` enters at the same place.
- `loop/improve.py`: `ship_ready` stops a held fix before any scan, `replace_fix` keeps `change.gate`, and
  `pull_request_body` gets the line. `loop/state.py`: `place` also blocks on `change.gate`, and `move_head` drops it.
- `loop/cli.py`: `improve fix <id> --evals` and `improve ship <id> --without-evals`. `loop/listing.py`: the lines.
- `loop/costs.py`: the run kind `eval`, which `improve report` must not count as a review of a session.

The release notes say that guidance fixes which already wait have no eval case, so they are held until the user
overrides or replaces them.

## Tests

Offline, with `gh` and `claude` stubbed as the existing tests do, each failing before its code exists.

**Build 1.** The key from the project, the user and the default, in that order; `0`, `"5"`, `2.5`, `true` and 101 are
invalid; a file without the key resolves as before.

**Build 2.** The prompt names the procedure's three files and their headings, and no change subagent of its own. `evals`
in a note: a list of names, a missing one, and one of another type. `improve fix <id> --rebase`, then `improve show`:
the eval names and the `no failing test seen` text are still there. The rest is shown only by the model runs below.

**Build 3.**

- In every mode the evals start after the fix run, under its lock and its one question, on the fix's commit and its
  merge base, with no fetch or rebase. On `pr` the push comes after them. `improve ship` never starts `claude`.
- A fix run that leaves `.claude/settings.json`, `.mcp.json` and a link named after an eval step in its directory has no
  effect on where the evals run or write. The evals' directory is new and is removed, also after a failure.
- The exact command, with the six denied tools and `--no-publish`, and neither `--scaffold` nor `--allow-tools`. The
  two steps, each with its cases only, its worktree, and what is left of the limit. An own case that fails in step 1
  starts no step 2.
- A named case that an earlier fix added in the safe form runs, and when this fix breaks it the fix is held. A name that
  is no folder, `*`, `..` or `-x`, runs nothing. A named case with a scaffold holds nothing, and the line names it. A
  missing list gives its line.
- Each row of the table of results, with its line, its exit code and whether anything is pushed. 2 of 3 passes and 1
  of 3 doesn't. A case that fails with and without the fix holds nothing. An own case whose base run ends in an error
  holds the fix.
- A held fix: `improve ship` ships the others, prints its line, starts nothing and exits 1. `--without-evals` ships only
  it, with its fixed line in the body, also with an invalid policy file, and refuses a fix that isn't held. `--evals`
  asks, starts no fix run, and ships on `pr` when they pass. A new fix starts without a result.
- `--rebase`, then `improve show`, then `--evals`: the rebase starts no `claude` and keeps the result, a held fix stays
  held, and `--evals` runs the same named cases. A head that moved in another way has no result. A target that moved
  gives `evaluated before ship's rebase`.
- Not in the safe form, each alone: a `case.yaml`; a file more; a folder that the base has; `mocks`, `claude`, `agents`,
  `..` or `-x` as the name of a case or a grader; a link; a NUL byte; text that isn't UTF-8; a letter outside ASCII in
  the frontmatter; another key; a key twice; `allowed_tools` with `Bash` or `mcp__x`; `max_turns: 31`; a grader of type
  `regex`; a command that runs on load; a change to an existing case.
- No eval starts: a change that also edits a hook, a script or `.claude/settings.json`; a fix of two commits whose first
  changes a hook; a body edit under unchanged `allowed-tools` or `hooks`; `CLAUDE.md`, `AGENTS.md` or `.claude/skills/`
  in an ordinary repo, `SKILL.md` in a skill repo and a plugin's root `CLAUDE.md`, each with the fixed line.
- An invalid policy file stops `improve fix` in a plugin repo before the question, with the message that says how to go
  on, and not in an ordinary repo. A project file that only the fix changes has no effect.
- Ctrl+C during an eval kills its process group and holds the fix. So does the time limit. `improve report` counts the
  cost and not as a session review. A guidance fix without a result is held by ship.

**Model runs for build 2,** only within a limit the maintainer gives ([decision 5](#decisions-for-the-maintainer)), are
the cases that [the eval index](../../evals/README.md) names for a change to `loop/prompt.md`:

- the [change steps case](../../.agents/evals/loop-change-steps/README.md), once with a code lesson, which brings a test
  by another agent than the implementer, and once with a guidance lesson, which brings a case in the safe form. **It
  can't run today:** its README says that version 0.5.0 removed what its harness starts. Build 2 has to make a new one;
- the five [refusal cases](../../.agents/evals/loop-refusal/fix-run.yaml), since the refusal rules now go to more
  subagents;
- the [repeats case](../../.agents/evals/loop-repeats/README.md), which covers how `improve fix` prepares a fix. Each of
  its starts needs the maintainer's word.

## Verify first

**Verified here** on 2027-01-02, by reading `--help` of `claude` 2.1.358 or by running:

- `claude plugin eval` has every option used above. The cost ceiling is checked before each run, and crossing it gives
  exit code 2. `--disallow-tools` takes built-in tools only. Without `--ablation none` the runner adds runs without
  the plugin. Cases run on the user's machine and login. It reads `prompt.md` with `graders/*.md` as well as
  `case.yaml`.
- 7 of this repo's 29 cases under `evals/` need no scaffold and no gated tool. A further 73 `.yaml` files are under
  `.agents/evals/`.

**Read only as text in the `claude` 2.1.358 program,** and not tried: the grader kinds, and that none runs a command;
the frontmatter keys `max_turns`, `allowed_tools`, `type` and `weight`, and that an unknown key is refused; that an eval
session starts with an empty configuration; that the JSON has the cost of the judge and a pass rate for each case.

**Unverified.** Nothing was run against a model.

| Before | Check | Until then |
| --- | --- | --- |
| Build 2, first | On a machine with a user-level allow rule for `Bash`, a user hook and an MCP server: an eval session can use none of them, and has no shell, write, edit, notebook or web tool, in a subagent either. And the judge, with a grader that tells it to, can use no tool, hook or MCP server | No eval runs, those of the other checks included, no model-written case runs, and build 3 isn't released |
| Build 2 | One paid eval of a case in the safe form: that the runner accepts it | Build 2 doesn't ask for that form |
| Build 2 | That a fix run can start the packaged `implementer`, and that `get-agent-args` works in its sandbox | The fallback in [the table of exceptions](#how-the-fix-run-makes-the-change) |
| Build 2 | The cost and the time of a fix run with the procedure, and whether it ends within the hour | Build 2 isn't released |
| Build 3 | Whether `Read` of the credential files can be denied in an eval session. Record the answer here | The consent text says that the session can read them |
| Build 3 | Whether `--max-cost-usd` counts the judge's cost | The guide says that it isn't known |
| Build 3 | One paid eval of a worktree: that `--json` gives each run's result, and tells an error from a failed grader, so that successes can be counted, and the cost; that it loads the worktree's plugin and not the installed copy of the same name; that `--model` and `--judge-model` take an alias; that `--trust-plugin` needs no terminal, and whether it leaves a lasting trust entry for the worktree's path | No build 3 without the first two |
| Build 3 | The set of one fix in this repo: its cost | The default stays a guess |
| Build 3 | What a prompt in the safe form that starts with `/` or `!`, or holds `@<path>`, makes the session do | Those three are refused in a `prompt.md` |
| Build 3 | That the eval's own sessions never qualify for a review by the loop | They hold no commits in a configured repo, so none should |

## Risks

- **A model's text runs outside the sandbox.** An eval session follows the candidate's instructions, and the judge reads
  its graders, with the user's login. The design denies the session a shell, edits and the web, and [the first
  check](#verify-first) must show that this holds for both. The session can still read files the user can read. What it
  reads goes to the model and into the results. The loop deletes those with the evals' directory, but the judge's
  reasons can quote them, and they stay in the private log `fix-<n>.log` until it hasn't changed for 14 days.
- **A thin check.** Only 7 of this repo's cases can run, and the safe form can't show a behavior that needs a shell, an
  edit or an agent. Most of this plugin's behavior does. Those fixes ship unevaluated, and say so.
- **A longer fix run.** Twice the subagents may not fit in the hour. A run that is stopped has cost its tokens and
  leaves no fix. Reviews by the timer wait meanwhile, since the run lock is held.
- **A case written to pass.** Separate agents write the fix and its case, from the same lesson and often with the same
  model. That the case must fail without the fix excludes an empty one, not a narrow one.
- **Chance.** Three runs give false alarms and false passes. Running `improve fix <id> --evals` until it passes makes
  the second kind more likely.

## Decisions for the maintainer

Decided on 2027-01-02: the maintainer chose "Approve as recommended", so each recommendation below stands. No paid
check runs before the maintainer is asked again with an amount.

1. **What is the default limit for the evals of a fix?**
   - Recommended: 5 US dollars. Set it again after the first measured set.
   - Consequence: too low, and fixes are held at the limit.
2. **Is this what you meant by targeted: the fix's own case, which has to fail without the fix, and the cases its
   reviewers name, none of which may stop passing?**
   - Recommended: yes. It takes about 12 runs and doesn't grow with each fix.
   - Consequence: a regression in a case nobody named isn't seen. Nor is a case that falls from 3 of 3 to 2 of 3. A full
     run could belong before a release. That isn't designed here.
3. **Which fixes may ship without an eval or test that passed?** Proposed: (a) guidance that can't be evaluated here,
   for example because its case needs a shell, ships and says so; (b) so do `CLAUDE.md`, `AGENTS.md`, `.claude/skills/`
   and skill repos, since evals run only for what a plugin loads; (c) a code fix ships when the run says that it saw no
   failing test, and why. The procedure asks for the test, and nothing in ship enforces it; (d) a mechanical edit to
   guidance, which the authoring guide exempts from evals, is held for bringing no case.
   - Recommended: yes to all four. You read a and b in the pull request, and c in `improve show`. For d the loop has
     only the model's word that an edit is mechanical.
   - Consequence: E1 isn't met for a, b and c. Holding them too would make `--without-evals` the usual way to ship.
   - The maintainer on 2027-01-02, about (b): "You can still eval fixes to CLAUDE.md and skills. You just need to write
     an eval to reproduce the case that failed. Barring that, it's possible to go to the transcript where the issue was
     detected and replay it. But hopefully an eval can be written to validate the fix on an ongoing basis and avoid
     regressions." So (b) is a gap to close, not a rule to keep. What stands in the way is the runner:
     `claude plugin eval` loads a plugin and no `CLAUDE.md`, `AGENTS.md` or project skill (unverified on 2.1.358; see
     "Verify first"), and a fix run gets no transcript. Closing it needs a second way to run a case against a project's
     own guidance, with the same containment as section 1. That is a design of its own, proposed as the next one after
     build 3, and until then such a fix ships with its fixed line.
   - The maintainer on 2027-01-02, about models: "Sonnet can write tests. Opus is really only for design and review".
     That matches decision 6: the test writer and the implementer run on Sonnet, and the reviewers stay on Opus.
4. **Should `improve fix` repair a fix whose evals fail, once, within the same limit?** Your words "before the issue
   can be resolved" fit this.
   - Recommended: yes, as a build of its own, designed after build 3 has shown what a set costs.
   - Consequence of yes: it can spend all of the limit on most failures, chance ones included, and 5 dollars may not pay
     for it. It also needs your permission for reviews beyond the plugin's two of each type.
   - If no: a failed fix is held, and you type `improve fix <id> "<what to change>"`.
5. **May the paid checks of builds 2 and 3 cost 25 US dollars in all?** They are the replays of the fix prompt, the eval
   checks and one set. The amount is a guess.
   - Recommended: yes, 20 of it for the replays, each capped at 5, on Haiku first. Stop at the first failure or at the
     limit.
   - If no: builds 2 and 3 can't be released.
6. **May one test writer do the acceptance author's work too, in a fix run?** The procedure asks for both, separate,
   for nearly every change of behavior, and lets its owner make a bounded exception.
   - Recommended: yes. Loop fixes are small, the test is still written by another agent than the change, and reviewers
     and ship's run follow.
   - If no: one more subagent for each fix, which the body of this design assumes.
   - Either way the model changes: the packaged implementer runs on Sonnet at medium effort, where today's prompt names
     no model for the change subagent.
