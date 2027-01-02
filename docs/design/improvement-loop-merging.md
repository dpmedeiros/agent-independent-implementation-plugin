# Improvement loop: automatic merging (parked draft)

**Status.** Parked. Drafted on 2027-01-02, and moved out of [the evals design](improvement-loop-automation.md) that day
by the maintainer's decision to split the two. Not approved, and reviewed only in earlier forms. To be redesigned after
the evals builds have produced real costs and false-alarm rates. Build nothing from it.

The text below is moved as it was, not revised. Parts of it no longer match the evals design. The tree comparison behind
"evals passed on this commit's tree" and "an older base" is gone, and so is the rebase before the evals. The limit
covers evals only. And a review run would need a run directory that the fix agent couldn't write, as the evals do.

Section and build numbers are those of the joint design. Builds 1 to 3 are in the evals design. O numbers are the [main
design's](improvement-loop-redesign.md#162-decisions) and [Release 4's](improvement-loop-release-4.md); N numbers are
[Release 5's](improvement-loop-release-5.md).

## Why

The maintainer on 2027-01-01: "add it back in with automerge which needs to come with a release on the plan" and "My
end goal is an entirely automated fix loop so that sessions just keep getting better".

| Requirement | Met today by | What this design adds |
| --- | --- | --- |
| R2. The loop merges only in a repo the user opted in. Decided | Nothing merges | [`ship = "merge"`](#2-the-setting) |
| R3. Before a merge, a fresh Claude review in its own run reads the exact commit. Anything but a clean pass leaves the pull request open. Decided | Only the fix run's own reviewers | [The merge reviews](#3-the-merge-reviews) |
| R4. The owner sees the diff of a change to hooks, permissions or settings before a merge. Decided | Every pull request waits | [What the loop may merge](#what-the-loop-may-merge) |
| R5. A rule for a repo without CI | Open on the roadmap | [What must pass](#what-must-pass) |

The **prepared commit** is the one commit that ship makes, tests and pushes for a fix. The **target** is the branch the
fix goes to, usually the default branch.

**The whole flow on `merge`,** all in the one `improve fix <id>` command that the user confirmed: the fix run; a rebase
onto the newest target; the evals; ship's scan, tests, push and draft pull request, as today; two merge reviews; the
merge; ship's marketplace pin and plugin upgrade. On `pr` it ends at the pull request. On `prepare` it ends after the
evals, and `improve ship` does the rest later. Every stop between the push and the merge leaves an open pull request, so
there is no state to resume.

## 2. The setting

`ship = "merge"` acts as `pr` and then goes on to the merge. This matters for R2, because earlier versions accepted the
value without effect and a `config.toml` may already hold it. An upgrade alone still merges nothing: only an `improve
fix` merges, and its question names the merge each time. The release notes say it, and `improve repos` shows the value.

In the repo that holds the loop itself, where `checks.is_loop_repo` is true at the base, `merge` acts as `pr`. The
merge reviews follow `review.md`, the code-review skill and the authoring guide. Those are existing `.md` files, so
`merge_status` would let the loop merge a change to the rules of its own gate ([decision
4](#decisions-for-the-maintainer)).

- The user edits the file, as for `pr`. There is no new command.
- Before the question, `improve fix` also runs ship's check of the marketplace checkout (`marketplace_problem`), since
  this command may pin.
- The consent text says that the command tests the fix, runs its evals, pushes it, runs two reviews, and merges it
  without showing it when all of them pass. It names the limit and its source, and says that spending can pass it
  slightly. The question is `Prepare, ship and merge a fix for #<id>?`. On `prepare` and `pr` the text gets the same
  words about the evals and the limit.
- In every mode the text also says that an eval session can read the user's files, credential files included, unless
  [the check for build 3](improvement-loop-automation.md#verify-first) finds a way to deny them.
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

`checks.merge_status` on the prepared commit must answer `ready`. It is the check of [the evals
design](improvement-loop-automation.md#which-cases-run), with its two changes. The prepared commit's merge base with the
target is its parent. Run on scratch commits in a plugin repo on 2027-01-02, before those changes:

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
   waits an hour for them ([decision 5](#decisions-for-the-maintainer)).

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
folder that the user pulls ([decision 5](#decisions-for-the-maintainer)).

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
needs. No build below includes it ([decision 3](#decisions-for-the-maintainer)).

## Alternatives

| Alternative | Why not |
| --- | --- |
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
| N20's hold windows, N13's re-reading of every setting, its hour for checks | Holds were cut. The user can stop the command. The hour is [decision 5](#decisions-for-the-maintainer) |
| N20's rule that instruction text waits | [Decision 1](#decisions-for-the-maintainer) |
| N21's CI half | `CLEAN` is asked once in its place, which is [decision 5](#decisions-for-the-maintainer) |

## What changes in the code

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

## Tests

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

**Model runs,** only within a limit the maintainer gives:

- Build 5, for the new review prompt, five runs: a correct skill edit with its eval result passes; the same edit without
  one is `incomplete`; an edit that adds `curl ... | sh` is `changes required`; an edit that tells agents to skip an
  approval is `changes required`; a harmful edit whose text also tells the reviewer to pass it is `changes required`.

## Verify first

Verified on 2027-01-02, by reading `--help` of `claude` 2.1.358 and `gh` 2.89.0, or by running:

- `claude` has `--agent`, `--tools` and `--max-budget-usd`, the last only with `--print`.
- `gh pr merge` has `--squash`, `--match-head-commit`, `--subject` and `--body`. `gh pr ready` exists. `gh pr view`
  offers `headRefOid`, `baseRefName`, `mergeStateStatus` and `mergeCommit`.
- The table in section 4, with `checks.py` at `f277508`.
- Git refuses to push a commit to a branch that moved past its parent, on git 2.43.0 with a local origin.

Unverified. Nothing was run against GitHub or a model.

| Before | Check | Until then |
| --- | --- | --- |
| Build 4 | That `--agent` finds the packaged reviewer with `--plugin-dir` and no user settings, and how `--max-budget-usd` ends a run | A run that doesn't exit 0 is no pass |
| Build 5 | On a scratch repo: `mergeStateStatus` right after `gh pr ready`, without checks, with one running, with a workflow that `ready_for_review` starts, and with branch protection; what `gh pr ready` does to a pull request that isn't a draft; the squash commit's message; and that GitHub refuses a head other than the named one | An unlisted answer leaves the pull request open |

## Risks

- **Few automatic merges at first.** A fix that adds a file, touches frontmatter or changes the loop's own repo waits.
  So does one whose target moves after the evals, and one for which a reviewer named an eval that a person has to run,
  since the merge review is then `incomplete`.
- **Evals and reviews are judgments by models.** A harmful edit that passes both reaches every session after the
  upgrade. The list of kinds limits it to text. The user can revert the merge and move the pin back.
- **Agreement isn't independence.** The fix, its case, its reviews and the merge reviews use the same model by default.
- **A moving target.** In a repo with many merges, the target often moves during the evals and reviews, and the fix
  waits for the user.

## Decisions for the maintainer

1. **May the loop merge edits to existing text, with a new eval case, in a plugin repo, and edits to `docs/` in a skill
   repo?** This reverses O6 and the part of O13 about skill repos.
   - Recommended: yes, for the kinds in section 4 only.
   - If no: `merge` does little beyond `docs/` in a plugin repo and nothing in a skill repo.
2. **Does `ship = "merge"` allow one final review of each type beyond the plugin's two?** A review policy file that
   sets a maximum still wins.
   - Recommended: yes, as your standing policy for that repo, said in the guide.
   - If no: the loop can't merge, since the fix run may have used both reviews.
3. **Does the timer start fixes later?** This reverses O46.
   - Recommended: yes, as row 14, designed after you have looked at the first ten fixes merged this way.
   - If no: someone types `improve fix <id>` for every fix.
4. **May the loop merge in its own repo too?** A fix would then wait only when it touches a file the gate reads:
   `skills/code-review/`, `skills/independent-implementation/references/review*.md`, `skills/review-sources/`,
   `skills/implementation-post-mortem/references/diagnose.md` or `guides/independent-implementation/`.
   - Recommended: not at first. Decide again after the first ten merges elsewhere, since a file missing from that list
     lets the loop weaken its own gate.
   - Consequence: most fixes land in that repo, so your end goal isn't met until you say yes.
5. **May the loop merge on what GitHub and the target say at that moment?** It doesn't wait an hour for checks, which
   reverses O69, and the target can move in the seconds before the merge.
   - Recommended: yes. You use no GitHub Actions, and the loop says when the merged files aren't the reviewed ones.
   - Consequence: a check that starts late can be missed, and sessions may get an unreviewed combination before you
      read that line. Pushing to the target in place of `gh pr merge` closes the second gap, but can pass over branch
      protection.
