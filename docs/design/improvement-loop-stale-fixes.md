# Improvement loop: fixes behind their target branch

**Status.** Proposed on 2027-01-01 from `loop/` at `535ac47` (0.21.4), for rows 11 and 12 of
[the roadmap](improvement-loop-roadmap.md#releases). One independent review read it that day and asked for changes: a
fetch of the branch `--onto` names, and no conflict prediction in `show`. A second review read the corrections and
passed them. Nothing here is built, and the maintainer hasn't approved it. It builds on
[the reduced design](improvement-loop-reduction.md), whose rules stand: the loop merges nothing, never replaces a branch
it pushed, and trusts the repos the user added and the user's git configuration.

## Why

The maintainer on 2027-01-01: "improve show should be able to indicate that a fix is out of date with the current
changes on the target branch. there should be a command to reconcile or rebase onto a different branch. these can be
improvements added to the plan".

| Requirement | Met today by | What this design adds |
| --- | --- | --- |
| `improve show` says that a fix is out of date | Nothing. The user learns it when `improve ship` stops | [A `base:` line](#1-improve-show-says-where-the-fix-stands) |
| Reconcile a fix with its target, without a conflict | `improve ship`, which fetches and rebases every time | Nothing |
| Reconcile a fix with its target, with a conflict | `improve fix <id> <instruction>`, which starts from the current default branch with the old fix's diff. Nothing tells the user so | [The command, printed](#2-reconciling-a-conflict) by `improve ship` |
| Rebase a fix onto a different branch | Nothing | [`improve ship <id> --onto <branch>`](#3-another-target-branch) |

The **target** is the default branch, which `common.base_ref` reads from `origin/HEAD`, unless `--onto` names another.

## 1. `improve show` says where the fix stands

For a ready fix, `improve show <id>` prints one line just before `diff:`. A ready fix is an item that is `waiting` or
`blocked`, has a change and isn't unsettled. `improve fix <id> <instruction>` prints the item before it asks, so it
shows the line too.

| What git says | The line |
| --- | --- |
| The target has no commit that the fix lacks | `base: up to date with origin/main, as last fetched` |
| It has some | `base: 3 commits behind origin/main, as last fetched; improve ship rebases the fix, and stops if that conflicts` |
| The count can't be read | `base: can't be compared with origin/main: <reason>` |

One commit is `1 commit behind`. The branch's name is the origin owner's text, so the line passes `listing.clean`.
When the default branch can't be told, or the repo is not added to the loop, there is no `base:` line: the line in
place of the diff already says why.

1. **No fetch.** The line compares with the local `origin/<name>`. `show` works inside an agent session and offline, and
   changes nothing but a check that was due. The words `as last fetched` say what that leaves out. Reviews and fix runs
   start from the same ref, so `improve fix` redoes the change on the commits the line counted, or later ones.
2. **The count** is `git rev-list --count <head>..<base>`, with the head the diff uses, through `common.checkout_git`:
   one local read, within the 20 seconds and 64 MiB of a bounded read. It doesn't say whether the rebase will conflict
   ([decision 2](#decisions-for-the-maintainer)).
3. **Only here.** `improve`, `improve --json`, the pane and `improve show --json` don't change. The list would need this
   read for every fix at every listing. `--json` prints the stored item, and a stored answer would be wrong after the
   next fetch.

An item with an open pull request has no `base:` line. What was pushed is the rebased commit and not the quarantine
ref, and GitHub shows whether it conflicts.

## 2. Reconciling a conflict

`improve fix <id> <instruction>` already does this. The run starts from the current default branch, gets the earlier
diff, keeps what the instruction doesn't change, has the result reviewed, and replaces the ready fix. If it keeps
nothing, the old fix stays ready. So no command is added, and ship's line for the conflict names this one:

```
failed: rebase onto origin/main failed (conflicts: a.py); rebase aborted: <git's text>; to redo the fix there, run improve fix 7 "redo this fix on the current default branch"
```

The added words come only when git lists conflicted paths, the target is the default branch and the item's number can
be read. Ship has just fetched, so the run starts from the code that conflicted. It is a model run that uses tokens and
asks first. In a repo on `ship = pr` the same command then ships the result.

To resolve it by hand, the user applies the diff that `improve show` prints to a branch of their own, pushes that, and
runs `improve dismiss <id>`. The guide says so.

## 3. Another target branch

```
improve ship <id> --onto <branch>
```

It ships one ready fix, as `improve ship` ships each, with `origin/<branch>` in place of the default branch. It
refuses inside an agent session, holds the run lock and uses ship's exit codes. It touches no other item's fix or
pull request. **Nothing is stored:** the quarantine ref and `improve show` stay on the default branch. When the command
fails before the push, the fix is still ready, and a plain `improve ship` sends it to the default branch.

1. **Arguments.** Only this order is taken. `improve ship 7` stays an unknown argument, since nothing asked for it.
   `--onto` without a value prints ``improve: --onto needs a branch of origin; run `improve --help` for usage``, and a
   value that starts with `-` is an unknown argument. Both exit 2.
2. **What it refuses,** on stderr with exit 2, before any fetch:
   - `improve: no item 7`, as today.
   - `improve: #7 has an open pull request; close it and run improve ship, then improve fix 7 and improve ship 7 --onto
     <branch>`. The close deletes the fix's quarantine ref, as today, so it has to be prepared again.
   - `improve: #7 has no fix ready to ship; run improve show 7`, for any other item that isn't a ready fix.
   - `improve: #7: repo <key> is not added to the loop; run improve repos add <path>`.
3. **The branch** is fetched by name, after ship's ordinary fetch: `git fetch --quiet --no-recurse-submodules origin
   +refs/heads/<branch>:refs/remotes/origin/<branch>`. Ship's ordinary fetch doesn't prune, so `origin/<branch>` can
   outlive a branch that was deleted on the origin, perhaps to withdraw private text. A push on top of it would publish
   those commits again, and no scan reads them. A fetch that fails stops the fix: `failed: could not fetch <branch> from
   origin: <git's text>`. Before it, `git check-ref-format refs/heads/<branch>` refuses `*`, `:`, `main~3` and any other
   text that isn't one branch's name: `failed: <branch> is not a branch name`. `HEAD` is refused
   the same way, since `origin/HEAD` is a symbolic ref that a fetch would write through. The fetch runs as ship's
   ordinary one does, through `run_step`, since a bounded read allows no transport. The default branch's own name is
   allowed.
4. **The rebase.** The fix is squashed, as today, on its merge base with the **default** branch, and that one commit is
   moved with `git rebase --onto <target> HEAD^`. So what is pushed is the diff `improve show` printed, moved. Taking
   the merge base with the target instead would publish the default branch's own commits whenever the target left it
   earlier. Without `--onto` the rebase command doesn't change, so a fix that was cherry-picked is still recognized.
5. **What is judged at the target.** The repo's kind, the manifests and their next version, and whether any change is
   left. The fix's own side of that last question uses the merge base from step 4.
6. **The second scan** for private text and CI files reads the prepared commit over its parent, and not over the default
   branch. Otherwise it would read the target's own published commits and block on their CI files. For a plain ship the
   two are the same commits.
7. **The pull request** gets `--base=<branch>` through `open_pull_request`, as built. The text for its body is still
   read over the default branch. Ship's lines end with the target: `draft pull request opened: <url>; its base is
   <branch>`, and on the push path `pushed to origin as <name>; merge it into <branch> there`, with the host's link
   after it, as today.
8. **A conflict** stops as today, without the words of section 2: a fix run starts only from the default branch, so it
   can't redo the change on another. The user makes that change by hand.
9. **A branch already on the origin.** When the push is refused because the origin has the fix's branch at another
   commit, the line names the command that was used: `failed: origin already has <name>; delete that branch there, then
   run improve ship 7 --onto <branch>; <git's text>`. Today's words would send the fix to the default branch.

### After its merge

Today ship pins the marketplace to any merged pull request. A commit on a release branch would pin users to that branch,
or fail at every ship with `refusing to move ... backwards`, and the item would never settle. So ship asks `gh` for
`baseRefName` as well, in `gh pr view` and `gh pr list`. When it isn't the default branch's name, ship pins and
upgrades nothing and finishes the rest as today: `merged <url>; its base is <branch>, not main, so the marketplace isn't
moved`. This also covers a base that the user changed on GitHub. A reply without the field counts as the default branch.

### Every fix of a repo

A repo whose work goes to `develop` needs no setting: `git remote set-head origin develop` in the checkout makes it the
loop's default branch for reviews, fix runs, `improve show` and the pull request's base. The guide gains that sentence.
It is for the fixes prepared after it: an earlier one may then show `main`'s commits in its diff.

## A fix that is already pushed

The loop never replaces a branch it pushed, so neither command touches an open pull request. To bring it up to date, the
user updates or resolves it on GitHub. To change its target, the user follows the refusal in section 3. A fix pushed on
the push path is `done`, and its host has the branch.

## Alternatives

| Alternative | Why not |
| --- | --- |
| A stored target for each item | It adds a state field, a command to clear it, and a second base for every check and diff. The option is needed once, at the push |
| A `base` setting for each repo | `git remote set-head` does it, and every reader of `common.base_ref` follows already |
| `improve rebase <id>`, which rewrites the loop's own ref | Without a conflict, ship does the same at the next step. With one, it stops where ship stops |
| `improve fix <id> --onto <branch>` | The clone, the prompt, the import, the checks and the diff all take the default branch as the base. It is the only way to have a model resolve a conflict with another branch, and waits until someone needs that |
| Saying in `show` that the target already has the change | Not asked for. Ship says it, with the command that drops the fix |

## Failure, recovery and compatibility

- `show` exits 0 whatever the count says, as it does for a diff that can't be read.
- A failure of `--onto` before the push publishes nothing. When `gh pr create` fails after the push, the same command
  again pushes the same commit and opens the pull request, or says to delete the branch, as today. A plain `improve
  ship` prepares another commit, so git refuses its push: it can't send that branch to the wrong base.
- When an earlier ship opened a pull request for this fix and stopped before recording it, `--onto` records and settles
  that one. When its base isn't the branch asked for, the line names it: `pull request open: <url>; its base is main`.
- There is no new state field, setting, file or dependency. `common.CHECK_RULES` stays, since no listing check changes.
  An older version reads the same state.

## What changes in the code

- `loop/listing.py`: the `base:` line.
- `loop/cli.py`: `ship <id> --onto <branch>`, `Request.onto`, and both help texts.
- `loop/improve.py`: `ship_fix`, `ship_ready`, `prepare_branch`, `rebase_onto_base` and `push_fix` take the target.
  `ship` runs the one fix in place of `ship_all`, after `ship_checks`. `change_is_left` takes the merge base that
  `prepare_branch` already found, in place of finding it again. `PR_FIELDS`, `view_pull_request` and `PullRequest` gain
  the base.
- `loop/checks.py`: `privacy_hits`, `require_private_text_free` and `require_no_ci_changes` take an optional base.
- `docs/improvement-loop.md`: the line, the command, the refusals, `set-head` and resolving by hand.

Two builds: section 1 with section 2, then section 3. Each bumps the version in both manifests and follows
[the rules for every release](improvement-loop-redesign.md#rules-that-apply-to-every-release).

## Tests

Offline, with `gh` stubbed, each failing before its code exists.

- **Show:** each row of the table; one commit; no line for an open pull request; `show --json` and the list unchanged;
  no ref, file or state changed.
- **Ship's line:** the words of section 2 after a conflict, and none after another failure.
- **`--onto`:** the target left the default branch before the fix did, and the pushed diff equals the shown one; a
  target deleted on the origin, whose `origin/<branch>` is still in the checkout, pushes nothing; a target with its own
  CI commits isn't blocked; private text in the fix still is; the version is the next one over the target's; a conflict,
  a branch that never was, `*`, `a:b` and `main~3` push nothing; another ready fix stays; each refusal; the base in
  `gh pr create`; the command in the line after a refused push; an existing pull request with another base; a plain ship
  afterwards uses the default branch.
- **After a merge:** another base moves no pin and the item is done; the default base pins as today; no `baseRefName`.
- **Existing tests that change:** the exact `gh pr view` arguments in `test_loop_ship_draft_acceptance.py` (line 529),
  the fields of `loop_acceptance_support/stub_gh.py`, and the help text in `test_loop_acceptance.py`. The case `ship
  extra` there stays an unknown argument.

## What row 9 can reuse

Automatic merging needs the same question about the commit it would merge. It can use the count of section 1, but only
after a fetch and on the pull request's head, since `as last fetched` and the quarantine ref are not enough to merge
on. `baseRefName` tells it which branch to ask about. The target can still move between the question and the merge, and
how to close that gap is for row 9's design.

## Verify first

Tried in a scratch repository on git 2.43.0 on 2027-01-01: `git rebase --onto <target> HEAD^` on a detached `HEAD`
drops a commit the target already holds and exits 0, and a fetch of `+refs/heads/<branch>:...` for a branch the origin
lacks exits 128 with `couldn't find remote ref`. These couldn't be confirmed offline:

- That `git fetch origin` leaves an `origin/HEAD` the user set alone. Newer git has `remote.<name>.followRemoteHEAD`.
- That `gh pr view` and `gh pr list` give `baseRefName` as a bare branch name, after the base branch is deleted too.

## Risks

- **Nobody fetches for the user.** `up to date ... as last fetched` can be old. Ship fetches, so what is pushed is never
  older than that.
- **A renamed default branch.** Until the user runs `git remote set-head origin --auto`, GitHub's base name differs from
  the local one, and a merge moves no marketplace entry. The same happens when `origin/HEAD` changes while a pull
  request is open and that is then merged into the old default branch. Today both would move it. The line says so,
  and the next merge into the default branch moves the entry past it, when it holds the earlier one.

## Decisions for the maintainer

1. **Does `improve show` fetch?** Proposed: no, and the line says `as last fetched`. Fetching gives the current answer,
   but makes `show` wait on the network and move refs, also inside agent sessions.
2. **Does `improve show` also predict a conflict?** Not proposed: ship finds it. `git merge-tree` could, but it writes
   objects and may run merge drivers in a command that only reads, needs an exception for the manifests that ship
   resolves, and can report a conflict for a cherry-picked fix that ship recognizes.
3. **Is a model run the way to reconcile a conflict?** Proposed: yes, through today's `improve fix`, with the command
   printed by ship. There is then no rebase command of its own: rebasing happens only as part of shipping. Such a
   command would stop at the same conflict.
4. **Is another target an option of ship that is used once?** Proposed: yes, `improve ship <id> --onto <branch>`. So a
   fix can't be rebased onto another branch without shipping it, a conflict there is left to the user, and the loop
   forgets the branch if the ship fails. A stored target would hold, at the cost in [Alternatives](#alternatives).
5. **Does only `improve show` say that a fix is behind?** Proposed: yes. In the list and the pane it would cost a git
   read for every fix each time.
