# Improvement loop: the reduced design

**Status.** Approved by the maintainer on 2027-01-01 ("Approved"). Proposed that day from `loop/` and the designs at
`bf2dc59` (0.17.1). The maintainer chose its five cuts that day: "1 to 5 is fine. Stop part b". Nothing here is built,
and the first build's design review reads it as a whole. It replaces Parts B to E of
[Release 5](improvement-loop-release-5.md), and the designs of [Release 7](improvement-loop-release-7.md) and
[Release 8](improvement-loop-release-8.md). [Release 6](improvement-loop-release-6.md) keeps its requirements, and
[its design is written again](#release-6). One independent review read the first draft and asked for changes
(five blockers, three major findings). A second reviewer checked the answers, found them resolved, and found one new
blocker in the recorded push commit, which this text removes. A third, narrow check of that removal found four major
faults, three of them in replacing a pushed branch for a revision; this text no longer replaces one, and that answer was
unreviewed. A fourth review read the whole text at `10b82a6` and asked for changes: two blockers for the first build and
nine for the second. A fifth read the answers and asked for two more, one for each build, and five corrections. This
text answers them, nobody has reviewed the answers to the fifth, and
[what both changed](#changed-after-the-fourth-and-fifth-reviews) of the approved text is listed. The maintainer had
decided, on 2027-01-01, that the loop merges nothing until [a later release](#the-loop-merges-nothing) brings automatic
merging back together with a fresh review, and that the `PYTHONPATH` follow-up is fixed while the other two are closed.
It also takes up the four findings that Part B's reviews left for any design that pushes a model's branch. D, P and O
numbers are the [main design's](improvement-loop-redesign.md#2-requirements); N numbers are Release 5's.

## Why

The loop is about 14,600 lines of Python and 51,000 lines of tests, written in ten days, and four releases were still
to add. Three things made it that size.

1. **It keeps its own copy of a pull request.** A fix lives in a quarantine ref, then in `published.json`, then in an
   item's state, and `improve ship` rebases, tests, pushes, merges, pins and cleans up. Each later `improve ship` has to
   work out how far the last one got: `ship_published`, `ship_published_without_pr`, `settle_pushed`,
   `entry_is_outdated` and the `pending`, `push_only` and `imported_sha` fields exist for that. The rule "an OK covers
   the exact commit seen" (P12) then has to hold on every route between those copies. Release 8's design failed four
   reviews on that rule, each for a new route, and Release 5's Part B failed three.
2. **It supports folders without git.** `loop/folders.py` and `loop/apply.py` are 1,640 lines, 23 other modules have
   branches for folders, and the loop has its own store, backup and undo for them. P10 asked only that the loop "show
   the suggested change" for such a folder.
3. **Every review adds a guard.** The roadmap's "Fixed in" entries from 0.14.4 to 0.16.5 are guards against the user's
   own checkout, git version or `PATH`. The maintainer ruled on 2026-12-31 that the user's configuration is the user's.

## The five cuts

| # | Cut | What replaces it |
| --- | --- | --- |
| 1 | The loop's own record of a pushed fix, and every merge | The pull request on the host. The loop pushes, opens it and records its address |
| 2 | New guards against the user's own checkout and environment | A rule for designs and reviews, below. Little built code goes |
| 3 | Folders without git, checkouts without an `origin`, their store, `improve apply` and `--undo` | A suggestion, which the user applies by hand, or a git repo with an `origin` |
| 4 | Release 7's questions, `improve answer`, `improve discuss` and stored instructions | `improve fix <id> <instruction>`, and comments on the pull request |
| 5 | Release 8's Merge, View changes and Discuss buttons | A pane that lists items and links to pull requests, with Pause |

## 1. The pull request is the approval

### What `improve ship` does

`improve ship` stays the only command that pushes, and it still runs only in the user's own terminal. Until the user
runs it, a fix is a quarantine ref in their own checkout and `improve show <id>` prints its diff. Nothing leaves the
machine before that, on a public repo or a private one.

**The branch on the origin is named by ship,** not by the run that made the fix: `auto-improve/<id>-<commit>`, with the
item's id and the first 12 digits of the quarantine ref's commit, which ship reads once, before step 2. The run's own
name stays what it is today, the name of the quarantine ref, and never leaves the checkout. Another fix is another
commit, so its name is new: a pull request on that name was opened for this fix, and no older one can be taken for it.

For each ready fix, in one pass under the run lock:

1. Stop if the item was dismissed.
2. Scan the quarantine ref for private text and for CI or git configuration changes, as today
   (`require_private_text_free`, `require_no_ci_changes`, `require_regular_manifests`). That scan reads the message of
   every commit of the fix, so it covers the text that step 7 puts in the pull request.
3. **On the GitHub path** (a github.com origin and a `gh` login, as today), list the pull requests of the branch ship
   names, with `gh pr list --head` (`pull_requests`, as today). It comes before the push, so an expired login or an
   outage fails here and leaves no branch on the origin. A pull request in the list, the newest if there are more, is
   one that an earlier ship opened and stopped before recording: ship records its address on the item, goes on with
   [its state](#a-pull-request-that-is-open) and prepares nothing.
4. Prepare and test (`prepare_branch`). Fetch. **Squash the fix to its net change:** one commit on the merge base with
   the fix's tree, made with `git commit-tree`. Rebase that one commit onto the default branch in ship's own worktree,
   and settle a plugin's version, whose change is staged and not committed. Then make **the prepared commit**, again
   with `git commit-tree`: the worktree's tree, the default branch's commit as its one parent, and the message
   `Improvement loop: fix for item <id>`. Ship moves the worktree's `HEAD` to it, checks the manifests, runs the tests
   in the OS sandbox and counts them.
   - What is pushed is then the diff `improve show` printed, moved onto the default branch, but for a manifest conflict
     (below): a merge commit, or a commit that is repeated and reverted, can't add content nobody was shown.
   - The message is fixed, so nothing the model wrote acts through the commit. No `closes #n` and no marker for
     skipping checks (`[skip ci]` and the like) can reach the host in it, and ship scans for neither.
   - Its author and committer times are both copied from the committer time of the fix's last commit, with the time zone
     recorded there (`%cI`): a bare timestamp would take the machine's zone. The same fix on the same default branch
     then gives the same commit id, with or without a version bump, as long as the git identity below is the same and
     the commit isn't signed, or its signature comes out the same.
   - Its author and committer are the checkout's own git identity, and it is signed when the checkout's
     `commit.gpgSign` says so (`signing_options`, as the marketplace pin is). Without an identity git can use, or when
     signing fails, nothing is pushed and the line is `failed: could not make the commit to push: <git's text>`.
   - The rebase has one stop at most, so `MAX_REBASE_STOPS` and the rules about merges go. The manifest conflict
     resolver stays as built: it takes the default branch's manifest at the next version, without the fix's other edits
     to that file, and the pull request shows that.
5. Scan the prepared commit again and ask once more whether the item was dismissed (`require_pushable`, unchanged):
   `improve dismiss` takes no run lock, and the tests can run for an hour.
6. Push the prepared commit to the branch ship names, as today (`push_branch`): a plain push, which git refuses when the
   origin has that branch at a commit the push doesn't descend from. When an earlier ship pushed this fix and stopped,
   and the commit id came out the same, the push changes nothing and succeeds. When it came out different, git refuses,
   and the line says to delete the branch. After any push that succeeds, the branch's tip is the commit ship scanned.
   When a push fails, ship reads the tip with `git ls-remote` (`origin_branch_sha`), never from a tracking ref, which
   outlives a branch deleted on the origin. The loop stores no pushed commit and never replaces a branch.
7. **On the GitHub path**, `gh pr create --draft`. Its title is the commit's message. Its body is the whole message of
   the fix's first commit inside a code block, cut at `BODY_LIMIT`, then the `Tests:` line, then
   `Changes a protected path.` when `checks.protected_reason` gives a reason for the prepared commit. The code block's
   fence is one backtick longer than the longest run of backticks in the message, and at least three, so the message
   can't end it. The model's text then mentions nobody and closes no issue from the pull request. When `gh` fails and
   its text holds the word `draft`, ship runs it once more without `--draft`. Ship records the address on the item,
   which becomes `waiting: pull request open`.
   **On the push path** (any other origin, no `gh`, or no login): the item is `done` with `pushed to origin; merge it
   there`, as today, and ship deletes the quarantine ref.

Each line starts `<repo> <branch>: `, with the run's name for the fix as today, and ends with what ship observed of its
tests, as Release 5's Part A built it. `<name>` is the branch on the origin.

| What happened | The line | The item | Counts as |
| --- | --- | --- | --- |
| The pull request is open | `draft pull request opened: <url>`, or `pull request opened: <url>; GitHub refused a draft` | `waiting: pull request open` | Done |
| Pushed on the push path | `pushed to origin as <name>; merge it there`, or `pushed to origin as <name>; no gh login, so open the pull request there`, and the host's link after it, as today | `done: pushed to origin; merge it there` | Done |
| Dismissed meanwhile | `skipped: dismissed while it shipped; nothing was published`, as today | Stays dismissed | Done |
| `gh pr list` fails: an expired login, no access to the repo, no network | `failed: gh pr list failed: <gh's text>` | Unchanged, still ready. Nothing was pushed | Failed |
| A check, the rebase or the tests fail | As today | As today | Failed |
| The push fails and the origin has the branch at another commit | `failed: origin already has <name>; delete that branch there, then run improve ship; git push failed: <git's text>` | Unchanged, still ready | Failed |
| The push fails otherwise, or the read after it fails too | `failed: git push failed: <git's text>`, as today | Unchanged, still ready | Failed |
| `gh pr create` fails after the push | `failed: pushed to origin as <name>, but gh pr create failed: <gh's text>` | Unchanged, still ready: the next ship pushes again and opens it, or, when its commit differs, says to delete the branch | Failed |

`improve ship` exits 1 when a line is `failed`, or a repo's default branch can't be told, and 0 otherwise. Without
`git`, or without a sandbox that works, it exits 2 before it starts, and 3 while another run holds the lock, all as
today.

### A pull request that is open

An item is **unsettled** while its `pr.state` is `OPEN`, or its `delivery.pinned` is false, which is a merge whose
marketplace pin failed. The address alone says nothing: `pr` stays on an item after the close and the merge. One test
in `loop/state.py` answers it, and it replaces every question to `published.json`:

- A ready fix is a quarantine ref ahead of the default branch whose item is `waiting` or `blocked` and isn't unsettled.
  `common.ready_branches` takes that from the items. A ref with no item isn't ready: the load before ship gives it one.
- `reconcile` leaves an unsettled item as it is, and a check never blocks or moves it.
- The import refuses a name that an unsettled item holds, as it refuses a published one today: ship finds an item by its
  quarantine ref's name.
- `improve clear` and cleanup keep an unsettled item: `it has an open pull request`, as today, or `the marketplace isn't
  updated for its merge yet`.

The quarantine ref of an item with an open pull request stays until that pull request is merged or closed. The ref of a
dismissed item is swept, as today.

Before the ready fixes, ship reads the pull request of each unsettled item of a configured repo, **a dismissed one
included**, with one `gh pr view <address> --json state,mergeCommit,headRefName`. These lines end with `; test count not
known`, since this ship ran none for them.

| State | What ship does | The line | Counts as |
| --- | --- | --- | --- |
| `OPEN` | Nothing | `pull request open: <url>` | Done |
| `MERGED` | Records the merge. Pins the marketplace when one is configured (`ship_to_marketplace`, unchanged until Release 6), deletes the branch `headRefName` on the origin and the quarantine ref, and last makes the item `done: merged` and `delivery.pinned` true | `merged <url>; <what the pin did, or no marketplace configured>`, and, when the host had deleted the branch or refused, `; could not delete the origin branch: <git's text>` | Done |
| `MERGED`, and the pin fails | Leaves the item `merged; marketplace not updated`, as today, so the next ship tries again | `failed: merged; marketplace bump failed (sha <sha>): <why>`, as today | Failed |
| `MERGED`, without a `mergeCommit` | Changes nothing | `failed: merged, but gh reported no merge commit; run improve ship again` | Failed |
| `CLOSED` | Deletes the quarantine ref, then makes the item `open` with its change cleared. The branch on the origin is left, as today | `closed without merge; deleted its quarantine ref; the origin branch is kept`, as today | Done |
| Another state, or text that isn't the JSON asked for | Changes nothing | `failed: pull request <url> is in an unexpected state: <state>`, or `failed: gh pr view printed unreadable JSON: <why>` | Failed |
| The read fails | Changes nothing | `failed: gh pr view failed: <gh's text>` | Failed |
| `gh` has no login | Changes nothing | `failed: gh isn't signed in; run gh auth login, then improve ship`, as today | Failed |
| `gh` isn't on `PATH` | Changes nothing | `failed: gh isn't installed; install it and run gh auth login, then improve ship` | Failed |

A dismissed item stays dismissed through all of it: only its `pr` and `delivery` change, so it can be cleared once its
pull request is closed, or merged and pinned. A quarantine ref that git refuses to delete makes the line `failed`, and
the item stays unsettled, so the next ship tries again. The marketplace checkout is checked first, as today, only when
an unsettled item exists and `gh` has a login: opening a pull request pins nothing (`needs_marketplace`).

The user reads, discusses and merges the pull request on GitHub. GitHub shows the diff of the commit it merges, and
applies the repo's branch protection, so the loop holds no approval and compares no commits.

### The `ship` setting

`config.toml` already has a `ship` value for each repo, which does nothing today. It gets two values. The user edits
the file; there is no `improve repos set`.

| Value | Effect |
| --- | --- |
| `prepare`, the default | As above: nothing is pushed until `improve ship` |
| `pr` | When `improve fix <id>` ends with a fix, the same command goes on to ship that one fix |

- `pr` acts only at the end of an `improve fix` the user started in a terminal, which is O46. The timer never pushes
  and never opens a pull request. It ships that one fix by the seven steps above, and neither another ready fix nor an
  open pull request. `improve.dispatch` hands `fix_command` ship's step, since `loop/improve.py` imports `loop/fix.py`.
- **Before the question**, ship's own checks run: the tools, the sandbox, the repo's default branch and
  `published.json`. One that fails prints ship's line and ends the command with ship's exit code, and no model run
  starts. The marketplace isn't checked, since opening a pull request pins nothing.
- **The question.** The consent text is `This starts a model run that prepares a fix for #<id> in a copy of <repo>. When
  it prepares one, this command tests it in the sandbox and pushes it to origin, and opens a draft pull request when
  origin is on github.com and gh is signed in.` Then it asks `Prepare and ship a fix for #<id>? [y/N]`.
- **The result.** The fix run ends with today's line, `prepared a fix for #<id>; run improve show <id>`, and ship's line
  follows. The command exits 0 when both worked. When the run prepares no fix, nothing is shipped and it exits 1, as
  today. When ship's line is `failed`, it exits 1, and the fix stays ready for `improve ship`.
- **Ctrl+C.** `run_fix` ignores it from the run's outcome on. The ship step starts after the run's cleanup, inside the
  run lock that `improve fix` already holds, and the handler the command found is put back before it. Ctrl+C then stops
  the tests, whose process group ship kills, and the command prints `stopped while shipping the fix for #<id>; run
  improve ship to go on` and exits 1.
- **`improve repos`** ends the line of a repo on `pr` with `; ship = pr`. Any other value, `merge` included, acts as
  `prepare`, and the line ends with `; ship = <value>, which acts as prepare`: `config.toml` has held the value without
  effect, and the main design's example shows `merge`. A repo on `prepare` keeps today's line.

### The loop merges nothing

The maintainer decided on 2027-01-01: "Drop it now but add it back in with automerge which needs to come with a
release on the plan". So this design has no `merge` setting and calls `gh pr merge` nowhere. The merge that today's
ship makes right after `gh pr create`, for a change of an allowed kind, goes too. Every pull request waits for the
user, whatever it changes.

Automatic merging and D11's review, a Claude run of its own that reads the exact commit before the loop merges it, come
back together in [their own release](improvement-loop-roadmap.md#releases). `checks.merge_status` and its rules stay in
the code, unchanged, and that release decides with them what may merge. Ship asks only `checks.protected_reason`, for
the line in the pull request.

### What goes

- From `loop/improve.py`: `ship_published`, `ship_published_without_pr`, `settle_pushed`, `entry_is_outdated`,
  `finish_pushed`'s and `finish_merged`'s comparison of the quarantine tip, `unpushed_note`, `published_merge_reason`,
  `imported_sha`, `rerun_published_tests`, `record_published`, `forget_published`, `published_entry`,
  `needs_marketplace`'s entry cases, `entry_takes_github_path`, and `merge_pull_request` and `merge_and_finish`.
- `published.json`, its helpers in `loop/common.py` but `published_state`, which the migration asks, and its readers:
  `reconcile.apply` and `store_checks`, `state.place`, `cleanup.py`, `commands.py`, `fix.py`, `review.py` and
  `runner.py`, with its refusal to start a review. The messages that it can't be read go too, `improve clear`'s
  included.
- Three reasons as item states. Every pull request waits for the user, so a fix that passes the checks is `waiting:
  ready to ship`, whatever it changes.
  - `changed since your OK` (`commit-changed`): when a quarantine ref moved, `reconcile_unfinished` takes the new head,
    makes the item `ready to ship` and has it checked again.
  - `changes a protected path` becomes the `check:` line of `improve show`, which names the path as today, and the line
    in the pull request.
  - `changes files you merge yourself` (`outside-allowlist`) goes without a replacement: `checks.evaluate` asks
    `protected_reason` in place of `merge_status`, and gives `ready` for such a fix.
- What `improve ship --help`, the guide and the README say of merging and of settling a pushed branch.
- The dismissal checks between the push and the pull request, and before the merge. Those at the start and before
  the push stay.
- Release 5's Parts B to E: `improve ship <id>` and its OK (N4, N5), the verdict read before every merge and the wait
  for checks (N6, N7), `repos set` and hold windows (N8, N9, `holds.py`), the unattended step in `review --auto`
  (N12), `authorized` (N13), `push_reason` (N15), the gate (N16) and the loop's own merge from the timer (N19, N20).

**Migration.** Only the maintainer's install exists, and it has shipped nothing since the collection period began.

- If `published.json` holds entries, `improve ship` exits 1 with `cannot ship: published.json holds branches an earlier
  version pushed; finish them on the host, then delete the file`. One that doesn't parse, or isn't an object, exits 1
  with today's `cannot ship: <path> does not parse; fix or move it away`. A missing file and `{}` are no entries, and a
  file without entries is left where it is. No other command reads it.
- Names need no step. A fix that is ready keeps its quarantine ref under the run's name, and ship names the branch when
  it pushes. An item whose pull request an earlier version opened is settled by its address, and the branch to delete is
  the one GitHub names. A branch an earlier version pushed without a pull request stays on the origin for the user to
  delete: its item is still ready, and ship pushes the fix under the new name.
- Items need no step of their own. `common.CHECK_RULES` takes the next number, since `evaluate` answers differently, so
  each waiting or blocked item that isn't unsettled is checked again at the next load, and a check that finds nothing to
  block makes it `ready to ship`, whatever reason it was stored with. A `waiting` item with a dropped reason reads that
  way from the load, before any check, or `pull request open` when it has one.

### What is lost

| Lost | Requirement | What the user does instead |
| --- | --- | --- |
| Merging from a terminal through `improve`, and today's merge of an allowed kind right after ship opens its pull request | D14, O2, O6, O8 to O13 | Merges on GitHub, or with `gh pr merge`, until the automatic merge release |
| Hold windows | P8 | Doesn't run `improve ship`, or leaves the repo on `prepare` |
| The loop waiting for checks before a merge | O69, O73, O74 | Reads the checks on the pull request before merging it |
| A Claude review in a run of its own before a push the loop makes alone | D11, N16 | Leaves the repo on `prepare`. On `pr`, the only review before the push is the fix run's reviewer, a step its own prompt asks for, inside the run this design distrusts |
| Recovery when ship dies between a push and the pull request, and the commit differs at the next ship: the default branch moved, the git identity changed, or a signature came out different, as `gpg`'s does each time | today's `pending` entries | Deletes the branch on the origin, as ship's message says, which closes a pull request that was opened for it |
| The model's wording as the pull request's title and the commit's message | today's `open_pull_request` | Reads it in the pull request's body |
| Commits the user adds to a quarantine ref after its pull request opened | today's `kept: ...` lines | Adds them to the pull request's branch: ship deletes the ref after the merge or the close |
| `pr` from the timer | N12 | Runs `improve fix <id>`, which O46 already required |
| One list that shows a pull request's state without the network | 6.7 | Runs `improve ship`, which reads it |

A draft pull request on a public repo is public. On `prepare` the user has read the fix before `improve ship` pushes
it. On `pr` the fix is pushed before the user has read it, and the privacy scan is the only thing between
a review's text and the public repo; the guide must say so where it describes the setting.

## 2. The user's checkout and environment are the user's

The code already runs every git read of a configured checkout and of a transcript's folder through one wrapper
(`common.checkout_git`, `git_within`, `BOUNDED_ENVIRONMENT`, `HARDENING`). That wrapper stays as it is: it is one place,
it is tested, and the timer runs it unattended in every folder a session worked in, which can be a stranger's clone.
Reading the code, this cut removes little that is built. Its effect is on what gets added.

**The rule.** The loop distrusts three things: a transcript's text, the commits and files a headless run wrote, and a
folder it reads only because a session worked there. It trusts the repos the user added, the user's git and shell
configuration, and the programs on the user's `PATH`. A design or a review finding that guards against a trusted thing
is out of scope, and a reviewer reports it as a note.

What that settles now:

- The three open follow-ups of the 0.16.5 security review (a relative `PYTHONPATH` entry, `python3` by name in
  `hooks/hooks.json`, a relative `XDG_STATE_HOME`). The maintainer decided on 2027-01-01: the first is fixed, in a small
  pull request of its own, because a shell setup can leave an empty entry in `PYTHONPATH` by accident; the other two
  are the user's environment and are closed as accepted.
- The tests that need an old git in `LOOP_TEST_OLD_GIT` guard configured checkouts against git releases before 2.45.
  They are deleted with the next change to that file.
- Ship's guards against what a branch's tests leave in the worktree (`remove_tree`, `require_unmoved`,
  `write_manifest`) stay. The branch is the run's work.

**Lost.** A user who adds a repo they cloned from a stranger gets no new protection from that repo's git
configuration. Any git command they run there has the same exposure.

## 3. No folders without git

The loop reviews and fixes git checkouts that have an `origin` and a default branch it can tell, which is what
Release 4.3's Part B built. `improve repos add <path>` refuses anything else with exit 2, changes nothing and prints one
line on stderr. An `origin` can be a path on the same machine.

| The path | The line |
| --- | --- |
| Is in `config.toml` already, whatever it lacks. Asked first | `<path> is already configured as <path>`, as today |
| Isn't a directory, lies inside another repository, or has a name the loop can't use | As today |
| Has no `.git` of its own, or no `origin` | `improve: <path> needs git and an origin; run what is missing of these there, then add it again: git init, git add <the files to push>, git commit, git remote add origin <address>, git push origin HEAD, git remote set-head origin <the branch you pushed>` |
| Has an `origin`, and no default branch the loop can tell | `<path> can't be read: can't tell the default branch; run git remote set-head origin --auto`, as today |

The installer refuses the same paths with the same lines, with `error: ` in front in place of `improve: `, exits 1 and
writes nothing (`repo_refusal`). As today, it doesn't ask about the default branch: it adds such a repo, and
`improve repos` says what is missing. It also refuses a path named in `--repos` that is configured already and has no
`.git` or `origin`, as it does for a git repo today. Without `git` on `PATH`, the installer stops at its requirements,
as today.

A problem that a review traces to a file outside the configured repos, such as a skill under `~/.claude/skills/`, is
recorded as a [suggestion](../improvement-loop.md#suggestions-outside-your-repos), as today: the file, the change and
whether the fix needs it. The user makes the change by hand. Apart from the texts and the migration below, this cut only
removes.

**What goes.** `loop/folders.py`, `loop/apply.py`, `improve apply`, `improve show --patch`, the store, the backup, the
`.improve-tmp` name, the `folder` kind in `config.toml`, the installer and the listing, the rule that counts changed
files as a session's work, `evaluate_folder` and the `unsafe-file` check, the refusals of K35 (the loop's data, Claude's
folders, shared files), which were for folders only, and the folder branches in the other modules. `improve apply` and
`--patch` are then unknown arguments, exit 2, inside an agent session too. Their tests are
`test_loop_folders_acceptance.py`, `test_loop_apply_acceptance.py`, `test_loop_folder_safety_acceptance.py`,
`test_loop_dot_path_acceptance.py`, `test_loop_missing_ignore_acceptance.py`, `folder_fixtures.py` and the folder cases
elsewhere.

**Words that go with it.**

- Help: the entries of `improve apply` and `--patch`, and `or apply it` in the entry of `improve fix`, which ends
  `Nothing changes until you ship it.`
- Consent: `improve fix` has the one text for a git repo, unchanged. `improve repos add` and the installer lose the text
  about a folder. The text for a git repo stays, `for you to apply by hand` included: that is a fix the privacy scan
  blocks.
- The README's paragraph, `CLAUDE.md`'s module list, step 4 of the setup skill and the guide's sections.

### Existing installs

**Entries in `config.toml`.** Nothing reads `folder = true` any more. A rewrite of the file keeps it, and it means
nothing. Each entry is a path, judged by what is there now:

- **With a `.git` of its own, an `origin` and a default branch,** it is a git repo like any other, from the next command
  on. So an entry whose path has since gained an origin needs no step, and no second `repos add`.
- **Otherwise the loop can't read it.** `common.base_ref` answers nothing for a path without a `.git` of its own, so an
  entry inside another repository is never taken for that repository. One function in `loop/common.py` gives the
  reason wherever the code prints `NO_DEFAULT_BRANCH` today: `needs git and an origin`, or today's `can't tell the
  default branch; ...`. A missing `.git` (`common.is_checkout`) is tested before any git command runs at the path, in
  `kind_of_checkout` and `create_clone` too, which would otherwise give git's own error or the identity's. A `.git` that
  git can't read gives git's error, as today.
- **Its refs are never an enclosing repository's.** `sweep_repo` and `delete_stale_staging` skip an entry that isn't its
  own checkout (`refs.is_own_checkout`, as cleanup and `improve repos remove` ask today), in place of their folder
  guards.

| Command | What it says of an entry without git or an `origin` |
| --- | --- |
| `improve repos` | `<key>  unknown  <path>; can't be read: needs git and an origin`. Exit 0 |
| `improve` | `can't read <key>; their items are shown as last seen`, as today. Exit 0 |
| `improve review` | Reviews the other repos, and says `<key> wasn't available to the review: needs git and an origin`, as today |
| `improve fix <id>` | After the `y`: `no fix run: <key> couldn't be copied: needs git and an origin`, as today. No model run starts. Exit 1 |
| `improve ship` | `<name>: needs git and an origin`, ships the other repos and exits 1, as for a default branch it can't tell, until the entry is mended or removed |

**Sessions.** An entry without a default branch the loop can tell counts as no configured repo when sessions are
selected (`Selector.configured_repos`), so commits in a checkout without an `origin` are no configured work, and its
manifest or `SKILL.md` no longer makes sessions elsewhere worth a review (`has_configured_plugin`). The dry run then
shows `skipped: no configured repo involved` for a session with commits only there, with a note in the form it has for a
repo git couldn't identify: `the configured repo <key> can't be read: <reason>, so a repo of this session that isn't
known to be configured may be it`. An entry whose read runs out of time counts as configured, as today. A session in a
folder without git shows `skipped: no git repo found in its folders`.

**Items.** The step that corrects old items on each load (`drop_old_details`) does the first row. The other rows need no
code but the text of `applied`.

| The stored item | What becomes of it |
| --- | --- |
| `ready-to-apply` or `unsafe-file` | `open`, without reason, detail, change or approval, last seen today. Its brief stays, so the user makes the change by hand, or runs `improve fix <id>` once the path has an `origin` |
| `done` as `applied` | Stays. The reason keeps its text and its place in `PUBLISHED_REASONS`, so a problem that returns still names it. Nothing sets it again |
| Blocked for another reason, or dismissed, with a change | Stays as last seen. Once the path has an `origin`, a load finds no quarantine ref there, and a blocked one is `done: removed outside the loop`, as today |

`improve clear` and cleanup keep an item with a change while its repo can't be read, as today. `improve repos remove`
deletes them all.

**The store.** Nothing opens `<state>/folders/<name>.git`. `store_path` stays for `improve repos remove`, which deletes
it as today. When it is there, one line comes before the question: `<store> is deleted too.` The
line about `--patch` and the one about `improve apply --undo` go. A directory without a `.git` of its own has no refs to
delete, so the question and the result count `0 branches`, and don't say that branches couldn't be deleted. The guide
gives the command that prints the fixes of a store, `git --git-dir=<store> log -p --all`.

**The backups.** `<state>/backups` holds the user's files as they were before an `improve apply`. The loop no longer
reads, lists or deletes it, and a backup no longer keeps an item from being cleared. The guide says what it is, that
restoring is a copy by hand, and that the user deletes it. `install.py --uninstall --purge` deletes it with the state
directory, as today.

### The prompt and its evals

`loop/prompt.md` loses the `folders` input and the words about it in `repos`, `user_repos`, `after_fix` and the
`.gitignore` condition, and a run's input loses the key. The `loop-refusal` case `fix-run.yaml` loses `folders is
empty`. In `.agents/evals/loop-repeats`:

- **C2 is retired.** It joins `RETIRED` with its own sentence: `run C2 belongs to Release 4.3's part C, when a folder
  without git could be a repo; none can now, and no run takes its place`. Its builder, checks, grader and stub plans go,
  `FOLDER_PROMPT_HOLDS` and the check of `folders` in `start_claude.py` included. `real_starts.py` stays as it is: its
  limits count starts that were made.
- **S1 and S2 keep their problem,** and `loop_repeats_folder.py` with the skill and its brief. Their `trip-costs` is a
  git checkout with a local bare `origin`, whose default branch holds the corrected step, and the builder stores #1 as
  `done: pushed`, dated as today, in place of `applied`.

This design allows no paid run for the build.

**Lost.** Fixes prepared for a folder or for a checkout without an `origin`, and the command that writes one and
takes it back. Sessions that worked only in such a place are no longer reviewed for it.

## 4. Release 7: an instruction is an argument

- `improve fix <id> <instruction>` takes an item with a ready fix that hasn't been pushed, or an `open` item. After
  today's consent question it starts an ordinary fix run from the current default branch, which gets the brief and
  the instruction and, for a ready fix, the earlier diff as bytes, read from the item's quarantine ref. The import
  puts its commit in place of the item's fix, as it stores a first fix today.
- An item whose pull request is open takes no instruction: `improve: #<id> has an open pull request; comment there,
  or close it and run improve ship, then improve fix <id> <instruction>`. After the close the item is `open` and the
  run starts from the brief and the instruction, without the earlier diff. The loop never replaces a branch it
  pushed, so nothing a person added to the pull request can be overwritten.
- The instruction is saved with the item's replies, where a later review reads it through the issues file, as a
  dismissal's reason is today.
- A discussion is the pull request's comments. The loop doesn't read them: they are text anyone can write.

**Not built.** The `question` label, `improve answer`, `improve discuss`, `loop/discuss.md`, parked fixes, and a
record of which reply each run has read.

**Lost.** Revising a fix inside its open pull request, and D15 and P14's dialogue with an agent in a terminal. The user opens an ordinary Claude Code session in the
repo and asks about the diff there.

## 5. Release 8: a pane that lists

The mod shows the counts the `SessionStart` hook prints and one row per item, from `improve --json`: number, label,
state, repo and date, all fixed text (P6). A row with a pull request links to it. A row with a ready fix shows the
command `improve show <id>`. The pane has Pause and Resume (D5), which run `improve pause` and `improve resume`, and
the upgrade row that Release 6 defines (P13). It starts no ship, no fix and no session.

**Not built.** Merge, View changes, Later and Discuss (P12, O2, O4), `ship <id> --commit`, `--detach`, and the rules
that let a button pass the refusal of `improve ship` inside an agent session (5.5).

**Lost.** Merging and discussing from inside Claude Code.

## Release 6

Its requirements stand (D10, D12, D13, P11, and P10 as [changed below](#requirements-that-change)). Its design was
written again from this file on 2027-01-01: [plugin upgrades and marketplace changes](improvement-loop-release-6.md). It
was corrected after one review, and the maintainer accepted its three recommendations on 2027-01-01. In place of the earlier design's questions,
`improve repos` and `improve ship` say where the marketplace and the configured repos differ. It adds no approval, hold,
pending delivery or push from the timer. It defines the data of the pane's upgrade row (P13).

## What stays as built

Session selection, reviews, the issues file and repeats, `improve fix`, suggestions, the cost record, cleanup and
`improve clear`, the timer, the privacy scan, the CI and git configuration refusal, the sandboxed tests and Part A's
test count. Release 4.4 (GitLab) stays postponed, and on the push path it needs nothing new.

## Requirements that change

| Requirement | Change |
| --- | --- |
| D9, P1 | `ship` is set in `config.toml`, `pr` acts at the end of `improve fix`, and `merge` waits for its release |
| D11 | The loop merges nothing, so its review before a merge waits for the automatic merge release. Before a push on `pr` there is only the fix run's reviewer. Branch protection is GitHub's to apply |
| D14 | Questions and merges leave `improve`: there are no questions, and merges happen on the host |
| D15, P14 | Dropped, except that an instruction starts a new fix run |
| D5, P12 | The mod has Pause and links, and no button that merges |
| P8 | Dropped |
| P10 | A folder must be a git checkout with an `origin`; for any other place the loop shows a suggestion |
| O2, O6, O8 to O13, O63, O69, O73, O74, O95, O96 | Wait for the automatic merge release: the loop merges nothing |

## Order of the builds

1. Cut 3.
2. Cut 1 in `improve ship`, then the `ship` setting.
3. The instruction for `improve fix`.
4. [Release 6](#release-6), once the corrections to its new design are checked and the maintainer has decided its open questions.
5. The pane.
6. Automatic merging with its review, which has no design yet.

Each is one pull request into `improvement-loop`, tests first, as the roadmap says. Its version is the next free one
after the version that branch holds when the pull request is opened.

## Changed after the fourth and fifth reviews

What the answers changed in the text approved on 2027-01-01. The rest of what they added was missing, not different.

| Approved | Now | Why |
| --- | --- | --- |
| `improve: <path> needs git and an origin; run git init and git remote add origin <address> there, then add it again`, for every refused path | The line in [section 3](#3-no-folders-without-git), which also names the files to add, the commit, the push and `set-head`. A path with an `origin` and no default branch keeps today's line | The approved steps led to a second refusal |
| Ship refuses a fix whose commit message holds a marker for skipping checks | No such check | Ship writes the commit's message itself |
| The pushed commit has the fix's first message | `Improvement loop: fix for item <id>` | The model's text acted through it |
| The pull request's title ends `#<id>` | It ends `item <id>` | GitHub links `#7` to its own issue 7 |
| A last line in the pull request such as `Changes a protected path: <path>`, for each reason a merge would have waited | `Changes a protected path.`, for a protected path only. `improve show <id>` names it | The path is text the model chose, and every pull request waits now |
| `origin already has <branch>; delete that branch there, then run improve ship` | The same, with the name ship gave the branch, and git's own text after it | A server can also refuse for another reason |
| The branch on the origin has the name the run chose | `auto-improve/<id>-<commit>`, named by ship. The push path's line gives it: `pushed to origin as <name>; ...` | A run that reused a name could take over an older pull request |
| On `pr`, the marketplace is checked before the question | It isn't | Opening a pull request pins nothing |

## Verify first

- Whether `gh pr create --draft` is refused on a private repo of the maintainer's plan, and what the refusal says.
  Ship knows that refusal by the word `draft` in `gh`'s text.
- That GitHub notifies nobody and links no issue for a mention or a `closes #n` inside a code block of a pull
  request's body.

## Risks

- **A push and no pull request.** If ship stops between step 6 and recording the pull request, the next ship either
  finds the pull request in step 3, or prepares the same commit, pushes it without effect and opens one. When the
  default branch moved in between, the git identity changed, or a signing program gives a new signature each time, as
  `gpg` does, the commit differs, git refuses the push, and the user deletes the branch on the origin. With `gpg`
  signing that is so after every `gh pr create` that fails. When the quarantine ref itself moved in between, the fix
  goes out under a new name, and the earlier branch stays on the origin.
- **Closing keywords in a code block.** The body relies on GitHub reading no mention and no `closes #n` inside a code
  block. It is in "Verify first". A repo can be set to squash with the pull request's description as the commit's
  message. The model's text is then in the merge commit, where a code block means nothing, and a `closes #n` or a marker
  for skipping checks acts there. GitHub shows that message to the user before the merge, and the guide says so.
- **The size estimates** come from line counts of whole files and functions. Cut 1 removes roughly 300 to 400 lines of
  `improve.py` and most of what Releases 5, 7 and 8 would have added; no count was made of the tests it removes.
- **Five independent reviews**, as the status says. The answers to the fifth are unreviewed.
