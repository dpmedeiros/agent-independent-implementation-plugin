# Improvement loop: fixes behind their target branch

**Status.** Proposed on 2027-01-01 from `loop/` at `535ac47` (0.21.4), for rows 11 and 12 of [the
roadmap](improvement-loop-roadmap.md#releases). An earlier text, built on `improve ship <id> --onto <branch>`, had two
independent reviews that day, and the second passed it. The maintainer then chose `improve fix <id> --rebase`
([decided](#decisions-for-the-maintainer)). This is the rewrite for that choice. A third review that day asked for one
change, made here: where ship reads the pull request's text from. That correction has had no review of its own. The
maintainer approved the design that day ("Approve, build both parts"). Its first build, section 1 and the rebase onto
the default branch, is in version 0.22.0, and its second, the named branch and the stored target, in 0.23.0. It builds on [the reduced design](improvement-loop-reduction.md), whose rules stand: the loop
merges nothing, never replaces a branch it pushed, and trusts the repos the user added and the user's git configuration.

## Why

The maintainer on 2027-01-01: "improve show should be able to indicate that a fix is out of date with the current
changes on the target branch. there should be a command to reconcile or rebase onto a different branch. these can be
improvements added to the plan".

| Requirement | Met today by | What this design adds |
| --- | --- | --- |
| `improve show` says that a fix is out of date | Nothing. The user learns it when `improve ship` stops | [A `base:` line](#1-improve-show-says-where-the-fix-stands) |
| Reconcile a fix with its target | `improve ship`, which rebases just before the push and stops on a conflict | [`improve fix <id> --rebase`](#2-the-rebase): a plain rebase, and a model run only for a conflict |
| Rebase a fix onto a different branch | Nothing | [`improve fix <id> --rebase <branch>`](#3-the-stored-target), which the fix remembers |

The **target** of a fix is the branch stored on it, or else the default branch, which `common.base_ref` reads from
`origin/HEAD`. A **ready fix** is an item that is `waiting` or `blocked`, has a change and isn't unsettled.

## 1. `improve show` says where the fix stands

For a ready fix, `improve show <id>` prints one line just before `diff:`. `improve fix` shows the item before it asks,
so it prints the line too.

| What git says | The line |
| --- | --- |
| The target has no commit that the fix lacks | `base: up to date with origin/main, as last fetched` |
| It has some | `base: 3 commits behind origin/main, as last fetched; improve fix 7 --rebase rebases the fix now, and improve ship does before it pushes` |
| The count can't be read | `base: can't be compared with origin/main: <reason>` |

One commit is `1 commit behind`. The branch's name is the origin owner's text, so the line passes `listing.clean`.
When the default branch can't be told, or the repo is not added to the loop, there is no `base:` line: the line in
place of the diff already says why.

1. **No fetch.** The line compares with the local `origin/<name>`. `show` works inside an agent session and offline, and
   changes nothing but a check that was due. The words `as last fetched` say what that leaves out.
2. **The count** is `git rev-list --count <head>..<target>`, with the head the diff uses, through `common.checkout_git`:
   one local read, within the 20 seconds and 64 MiB of a bounded read. It doesn't say whether the rebase will conflict
   ([decision 2](#decisions-for-the-maintainer)).
3. **Only here.** `improve`, `improve --json` and the pane don't change. The list would need this read for every fix at
   every listing. `improve show --json` prints the stored item, and a stored count would be wrong after the next fetch.

An item with an open pull request has no `base:` line. What was pushed is the rebased commit and not the quarantine
ref, and GitHub shows whether it conflicts.

## 2. The rebase

```
improve fix <id> --rebase [<branch>]
```

It brings a ready fix onto the newest commit of its target. With `<branch>`, that branch of the origin becomes the
target first. The plain rebase asks nothing: it uses no tokens, pushes nothing and changes only the loop's own ref. It
runs no tests, which ship runs before it pushes. It refuses inside an agent session, as every `improve fix` does, and
holds the run lock while it works.

**Arguments.** `--rebase` takes no instruction: an argument after the branch is an unknown argument, and so is a branch
that starts with `-`. To change what a fix does, the user runs `improve fix <id> <instruction>`, which then starts from
the fix's target.

**Refusals,** on stderr with exit 2, before any fetch:

- `improve: no item 7`, as today, and today's line for an item whose repo is not added to the loop.
- `improve: #7 has an open pull request; close it and run improve ship, then improve fix 7 and improve fix 7 --rebase`,
  with the branch after it when one was given. The close deletes the fix's ref, as today, so it has to be prepared
  again.
- `improve: #7 has no fix to rebase; run improve show 7`, for any other item that isn't a ready fix.
- `improve: <branch> is not a branch name`, when `git check-ref-format refs/heads/<branch>` refuses it, as it does `*`,
  `a:b` and `main~3`, and for `HEAD`, since `origin/HEAD` is a symbolic ref that a fetch would write through.

**The plain rebase:**

1. **Measure the fix first.** Its net change is the diff that `improve show` prints, from its merge base with the
   default branch, or with the stored base of [section 3](#3-the-stored-target). That merge base is read before the
   fetch, so a target whose history was rewritten can't add commits to the fix. Then `require_no_ci_changes` reads the
   fix, as ship has it do before any checkout: a fix that changes CI or git configuration stops here, with its `blocked:
   ...` text.
2. **Fetch the one branch by name:** `git fetch --quiet --no-recurse-submodules origin
   +refs/heads/<branch>:refs/remotes/origin/<branch>`, through `run_step`, since a bounded read allows no transport. An
   ordinary fetch doesn't prune, so `origin/<branch>` can outlive a branch that was deleted on the origin, perhaps to
   withdraw private text, and a push on top of it would publish those commits again. A fetch that fails ends the
   command.
3. **Stop when there is nothing to do:** the target stays the same and the fix already holds its newest commit.
4. **Squash and move.** `git commit-tree` makes one commit of the net change on the merge base from step 1, and `git
   rebase --onto <target> HEAD^` moves it in a detached worktree of ship's (`ship_worktree`). Nothing but the shown diff
   moves. Conflicts in a plugin's manifests are resolved as ship resolves them (`rebase_onto_base`). The commit has the
   message of the fix's first commit, cut at `BODY_LIMIT`, since ship puts that in the pull request, and the fix's time.
5. **Replace the ref.** In one hold of the state lock, when the item and its ref are still what step 1 read, `git
   update-ref` moves the quarantine ref from the old commit to the new one, and the item takes the new head and target.
   It becomes `waiting: ready to ship` without a check or a test result, so the next load checks it, as for any ref that
   moved. The reduced design lets the loop replace a fix until it is pushed.

**What is kept.** `logs/worker.log` names the old commit before the ref moves, as it names a branch that wasn't kept.
The commit stays in the checkout until git prunes it. No other copy is made.

| What happened | The line | Exit |
| --- | --- | --- |
| Rebased | `rebased the fix for #7 onto origin/main; run improve show 7` | 0 |
| Nothing to do | `the fix for #7 is up to date with origin/main` | 0 |
| The target holds the change | `#7: no change is left on top of origin/main; to drop it, run improve dismiss 7`, and the fix stays as it was | 1 |
| The fetch fails | `#7: could not fetch <branch> from origin: <git's text>`, and the fix stays as it was | 1 |
| Another step fails | `#7: <reason>`, and the fix stays as it was | 1 |
| A conflict | `the fix for #7 conflicts with origin/main in a.py, b.py`, and then the question below | The run's |
| Another run holds the lock | As today | 3 |

**The model run, only for a conflict.** The command lets go of the lock and goes on as `improve fix 7 <instruction>`
does today, from the new target: it prints the item, asks `Prepare a fix for #7? [y/N]`, and starts one run with the
earlier diff. The run gets a fixed instruction, `Redo this fix on the current code, and keep what it does.`, which isn't
saved among the item's replies, since the user didn't write it. A fix it keeps replaces the old one, with the new
target. After an `n`, a failed run or a run that keeps nothing, the old fix and its old target stay. Without a terminal
it prints today's `improve fix asks you to confirm; run it in a terminal` and exits 2.

**In a repo on `ship = pr`,** the plain rebase still pushes nothing. The model run asks today's question for such a
repo, which says that the command also ships the fix.

**Ship's line for a conflict** names the command, when git lists conflicted paths:

```
failed: rebase onto origin/main failed (conflicts: a.py); rebase aborted: <git's text>; run improve fix 7 --rebase
```

## 3. The stored target

One optional field on the item's `change`: `"target": {"branch": "release/1.2", "base": "<commit>"}`. `base` is the
commit of the target that the fix was last put on. The fix's own commits are `<base>..<head>`, also after the branch
moved, was rewritten or was deleted. Nothing checks that a run's branch really starts at `base`, so the diff and every
squash start at `git merge-base <base> <head>`, as they do from the default branch today. Without the field the target
is the default branch, and everything works as today.

**How it goes away.** `--rebase` with the default branch's name removes it. It is part of the change, so it also goes
when the change does, such as after a pull request closes unmerged: the next `improve fix` starts from the default
branch. `--rebase` without a branch keeps the target and renews `base`.

**Who reads it:**

| Reader | With a target |
| --- | --- |
| `improve show` | The diff starts at the merge base with `base`. The `base:` line counts against `origin/<branch>` |
| The listing's checks (`checks.evaluate`) | The privacy scan, the CI block and the protected paths read from `base`, so they never read or block on the target's own commits |
| `improve fix <id> <instruction>`, and the model run of `--rebase` | The run starts from the target, as below |
| `improve ship` | The scans, the rebase, the pull request and the pin, as below |

**A fix run that starts from a target.** The run's clone already calls its base `origin/main` whatever its name is, so
`loop/prompt.md` doesn't change. These take the target in place of the default branch, for the item's own repo only:

- `worker.create_clone`, whose second fetch puts the target at the clone's `origin/main`;
- the repo's `kind` in the run's input (`worker.kind_of`);
- `review.candidate_branches`, which asks whether the new branch has commits over its base, and `inspect_candidates`,
  which runs the checks;
- `listing.diff_output`, for the earlier diff, from the fix's old base;
- `review.attach`, which stores the new target with the commit `worker.clone_base` read before the run.

The import (`refs.stage`) stays as it is: it leaves out what the default branch holds, which makes its pack larger for
another target and nothing else. That is little beyond what the checks need anyway, so this isn't left for later.

**Ship.**

1. The first scan reads the fix from `base`.
2. After its ordinary fetch, ship fetches the target by name, as in step 2 above. A target that is gone stops the fix
   before anything is pushed: `failed: could not fetch release/1.2 from origin: <git's text>; to use another branch, run
   improve fix 7 --rebase <branch>`.
3. It squashes on the merge base of `base` and the fix, where the shown diff starts, so it can't push a reversal that
   the diff doesn't show. It moves that commit with `git rebase --onto`, and takes the repo's kind, the manifests, the
   next version and the question whether a change is left from the target. For the default branch its rebase command
   doesn't change, so a fix that was cherry-picked there is still recognized.
4. The second scan reads the prepared commit over the target just fetched. That is its one parent, so the scan covers
   exactly what the push adds, and not the target's own commits.
5. `gh pr create` gets `--base=<branch>`. The message in the pull request's body is the first of `<base>..<fix>`, with
   the stored commit and not the branch (`pull_request_body`). Those are the commits the first scan read. Read from a
   branch that was rewritten, the first message could be one of its withdrawn commits, which no scan reads. The line
   ends `; its base is release/1.2`, and on the push path it is `pushed to origin as <name>; merge it into release/1.2
   there`, with the host's link after it.
6. A refused push keeps today's words, `delete that branch there, then run improve ship`: the stored target makes them
   right for every fix.

**After its merge,** ship moves no marketplace entry and upgrades nothing for a fix whose target isn't the default
branch, and finishes the rest as today: `merged <url>; its target is release/1.2, not main, so the marketplace isn't
moved`. Otherwise a commit of a release branch would be pinned for every user, or the pin would fail at every ship with
`refusing to move ... backwards` and the item would never settle. The change is still on the item then, so ship knows
the target without asking `gh`.

**Older versions.** The schema stays 1, and an older version keeps the field but doesn't read it. It would show the
target's commits in the diff and ship the fix to the default branch. Before going back to one, the user runs
`improve fix <id> --rebase <default branch>`. The guide says so.

## Alternatives

| Alternative | Why not |
| --- | --- |
| `improve ship <id> --onto <branch>`, used once and stored nowhere, as the earlier text had | The maintainer chose the option on `improve fix`. A conflict with another branch had no way on, `improve show` never showed the fix on that branch, and a failed ship forgot the branch, so a plain `improve ship` sent the fix to the default one |
| A command of its own, `improve rebase` | The conflict path is a fix run, with its question, lock and consent |
| Only the branch's name as the stored target | Every read would need the merge base with a branch that can move, be rewritten or be deleted |
| Asking `gh` for the pull request's base before a pin, as the earlier text had | The stored target answers it without a new field from `gh`, and a renamed default branch then loses no pin. What it loses: when the user changes such a pull request's base to the default branch on GitHub, the merge isn't pinned and the line names the wrong target. Today that merge is pinned |
| A `base` setting for each repo | `git remote set-head origin <branch>` in the checkout already makes a branch the loop's default, for the fixes prepared after it |

## What changes in the code

- `loop/listing.py`: the `base:` line, and `diff_output` takes a base.
- `loop/cli.py`: `--rebase [<branch>]` in `parse_fix`, and the help.
- `loop/improve.py`: the plain rebase, which shares squashing and moving with `prepare_branch`. `ship_ready`, the pull
  request's base, the lines and `finish_merged` read the target. `change_is_left` takes the merge base it is given.
- `loop/fix.py`, `loop/worker.py`, `loop/review.py`: the fixed instruction, and the target where section 3 names it.
- `loop/checks.py`: `evaluate`, `privacy_hits`, `require_private_text_free`, `require_no_ci_changes` and
  `kind_of_checkout` take an optional base. `loop/reconcile.py` passes it. `common.CHECK_RULES` stays.
- `loop/state.py`: the field's shape. `loop/shiplog.py`: the target beside the item's number.
- `docs/improvement-loop.md`: the line, the option, its refusals, the target and older versions.

Two builds. The first is section 1 and section 2 without `<branch>`. The second is `<branch>` and section 3. Each bumps
the version in both manifests and follows [the rules for every
release](improvement-loop-redesign.md#rules-that-apply-to-every-release).

## Tests

Offline, with `gh` and `claude` stubbed, each failing before its code exists.

- **Show:** each row of the table; one commit; no line for an open pull request; `improve --json` unchanged; no ref,
  file or state changed.
- **Plain rebase:** each row of its table; the fix's change is the same before and after; several commits become one,
  with the first one's message; a manifest conflict is resolved; no question, no model run and no push, also on `ship =
  pr`; the log names the old commit; a fix that changed meanwhile is left alone; one blocked for its CI changes is never
  checked out; each refusal, also in an agent session.
- **Conflict:** the question; `n`, a failed run and no terminal keep the old fix and target; a kept fix replaces it; the
  instruction isn't saved as a reply; ship's line names the command.
- **Target:** the target left the default branch before the fix did, and the diff stays the fix's own; a target with its
  own CI commits blocks nothing, and private text in the fix still does; `--rebase` keeps it, the default's name and a
  closed pull request remove it; an instructed run and the run after a conflict start from it; a run's branch that
  doesn't start at `base` ships the shown diff; the version is the next one over the target's.
- **A target that changed on the origin:** deleted there and still in the checkout, `--rebase` changes nothing and ship
  pushes nothing; rewritten there, the withdrawn commits are not in what is pushed, and none of their messages is in the
  pull request's body.
- **Ship and after:** the base in `gh pr create`; both lines; after the merge no pin moves and the item is done; an item
  without a target pins as today.
- **Existing tests that change:** the help text in `test_loop_acceptance.py`, and any that compare the whole output of
  `improve show` for a ready fix.

## What row 9 can reuse

Automatic merging needs the same question about the commit it would merge. It can use the count of section 1, but only
after a fetch and on the pull request's head, since `as last fetched` and the quarantine ref are not enough to merge on.
It must read the pull request's real base from GitHub, which the user can change there. The target can still move
between the question and the merge, and how to close that gap is for row 9's design.

## Verify first

Tried in a scratch repository on git 2.43.0 on 2027-01-01: `git rebase --onto <target> HEAD^` on a detached `HEAD` drops
a commit the target already holds and exits 0, and a fetch of `+refs/heads/<branch>:...` for a branch the origin lacks
exits 128 with `couldn't find remote ref`. Not confirmed: that a fix run redoes a conflicting fix well from the earlier
diff and the fixed instruction. Instructed runs have had no model run yet, and one would need the maintainer's yes.

## Risks

- **Nobody fetches for the user.** `up to date ... as last fetched` can be old. `--rebase` and ship fetch.
- **A crash between the ref and the item.** Git's ref and `state.json` can't change as one. When the process is killed
  between the two writes of a rebase onto another branch, the item has the new commit and the old target. `improve show`
  then prints the branch's commits in the diff, and a plain `improve ship` would push them to the old target in the pull
  request. `git update-ref` with the old commit from the log puts the fix back.
- **A lost `state.json`.** A ref without an item gets a new one without a target, so its diff shows the branch's commits
  too. The user dismisses it.

## Decisions for the maintainer

**Decided on 2027-01-01.** After asking "Can't the reconcile/rebase be invoked via an option to fix (or another command
we can add)?", the maintainer chose "Yes, `improve fix <id> --rebase`" on a decision card: a plain rebase first, a model
run only on a conflict, and an optional branch that is stored on the fix. It replaces `improve ship <id> --onto`.

Still open:

1. **Does `improve show` fetch?** Proposed: no, and the line says `as last fetched`. Fetching gives the current answer,
   but makes `show` wait on the network and move refs, also inside agent sessions.
2. **Does `improve show` also predict a conflict?** Not proposed: `--rebase` finds it without tokens. `git merge-tree`
   could, but it writes objects and may run merge drivers in a command that only reads, needs an exception for the
   manifests that ship resolves, and can report a conflict for a cherry-picked fix that ship recognizes.
3. **Does only `improve show` say that a fix is behind?** Proposed: yes. In the list and the pane it would cost a git
   read for every fix each time.
4. **Does a plain rebase push in a repo on `ship = pr`?** Proposed: no, because it asks nothing first. The user runs
   `improve ship`.
