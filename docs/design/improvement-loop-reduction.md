# Improvement loop: the reduced design

**Status.** Approved by the maintainer on 2027-01-01 ("Approved"). Proposed that day from `loop/` and the designs at `bf2dc59` (0.17.1). The maintainer chose its five
cuts that day: "1 to 5 is fine. Stop part b". Nothing here is built, and the first build's design review reads it as a whole. It replaces Parts B to E of
[Release 5](improvement-loop-release-5.md), and the designs of [Release 7](improvement-loop-release-7.md) and
[Release 8](improvement-loop-release-8.md). [Release 6](improvement-loop-release-6.md) keeps its requirements, and
[its design has to be written again](#release-6). One independent review read the first draft and asked for changes
(five blockers, three major findings). A second reviewer checked the answers, found them resolved, and found one new
blocker in the recorded push commit, which this text removes. A third, narrow check of that removal found four
major faults, three of them in replacing a pushed branch for a revision; this text no longer replaces one, and that
answer is unreviewed. The maintainer then decided, on the same day, that the
loop merges nothing until [a later release](#the-loop-merges-nothing) brings automatic merging back together with a
fresh review, and that the `PYTHONPATH` follow-up is fixed while the other two are closed. It also takes up the
four findings that Part B's reviews left for any design that pushes a model's branch. D, P and O numbers are the
[main design's](improvement-loop-redesign.md#2-requirements); N numbers are Release 5's.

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

For each ready fix, in one pass under the run lock:

1. Stop if the item was dismissed.
2. Scan the quarantine ref for private text and for CI or git configuration changes, as today
   (`require_private_text_free`, `require_no_ci_changes`, `require_regular_manifests`). The scan also refuses a commit
   message that holds one of GitHub's markers for skipping checks (`[skip ci]`, `[ci skip]`, `[no ci]`,
   `[skip actions]`, `[actions skip]`, a `skip-checks:` trailer).
3. Prepare and test (`prepare_branch`). Fetch. **Squash the fix to its net change:** one commit on the merge base,
   with the fix's tree and its first commit's message, made with `git commit-tree`. Rebase that one commit onto the
   default branch in ship's own worktree, settle a plugin's version, run the tests in the OS sandbox and count them.
   What is pushed is then the diff `improve show` printed, moved onto the default branch: a merge commit, or a commit
   that is repeated and reverted, can't add content nobody was shown. The rebase has one stop at most, so
   `MAX_REBASE_STOPS` and the rules about merges go. The manifest conflict resolver runs only when the fix changes
   nothing in a manifest but `version`; any other manifest conflict fails as every other conflict does today.
4. Scan the prepared commit again and ask once more whether the item was dismissed (`require_pushable`, unchanged):
   `improve dismiss` takes no run lock, and the tests can run for an hour.
5. Push the prepared commit to the item's branch on the origin, as today (`push_branch`): a plain push, which git
   refuses when the origin has that branch at a commit the push doesn't descend from. Ship then says `origin already
   has <branch>; delete that branch there, then run improve ship`. One case is not refused: when the origin's branch
   holds a commit with the prepared commit's parent and tree, an earlier ship pushed this fix and stopped, so ship
   pushes nothing and goes on. The loop stores no pushed commit and never replaces a branch.
6. **On the GitHub path** (a github.com origin and a `gh` login, as today): read the branch's open pull request with
   `gh pr list --head`. With none, `gh pr create --draft`. Its title is fixed text, `Improvement loop: fix for
   #<id>`, and its body is the squashed commit's message inside a code block, then the `Tests:` line, then one more
   line when `checks.merge_reason` gives a reason, such as `Changes a protected path: <path>`. The model's text then
   mentions nobody and closes no issue from the pull request. If GitHub refuses `--draft`, ship creates an ordinary
   pull request and says so. Ship records the address on the item, which becomes `waiting: pull request open`.
   **On the push path** (any other origin, or no login): the item is `done` with `pushed to origin; merge it there`,
   as today, and ship deletes the quarantine ref.

The quarantine ref of an item with an open pull request stays until that pull request is merged or closed. It is not
ready: a ready fix is a quarantine ref ahead of the default branch whose item isn't `pull request open`, which
`common.ready_branches` reads from the item where it reads `published.json` today.

Before the ready fixes, ship reads each item that is `waiting: pull request open`, or `merged; marketplace not
updated`, with one `gh pr view <address> --json state,mergeCommit`:

- `MERGED`: pin the marketplace when one is configured (`ship_to_marketplace`, unchanged until Release 6), delete the
  branch on the origin and the quarantine ref, and the item is `done`. A failed pin leaves `merged; marketplace not
  updated`, as today.
- `CLOSED`: ship deletes the quarantine ref, and the item is `open` again with its change cleared. The branch on the
  origin is left, as today.
- `OPEN`, or a read that fails: ship prints the address, or the failure, and changes nothing.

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
  and never opens a pull request. The ship step runs inside the run lock that `improve fix` already holds. Ship's
  checks of the sandbox and the marketplace run before the consent question, and the question says that the run will
  push.
- Any other value, `merge` included, acts as `prepare`, and `improve repos` names it: `config.toml` has held the
  value without effect, and the main design's example shows `merge`.

### The loop merges nothing

The maintainer decided on 2027-01-01: "Drop it now but add it back in with automerge which needs to come with a
release on the plan". So this design has no `merge` setting and calls `gh pr merge` nowhere. The merge that today's
ship makes right after `gh pr create`, for a change of an allowed kind, goes too. Every pull request waits for the
user, whatever it changes.

Automatic merging and D11's review, a Claude run of its own that reads the exact commit before the loop merges it,
come back together in [their own release](improvement-loop-roadmap.md#releases). `checks.merge_reason` and its rules
stay in the code, unchanged: this design uses them for the line in the pull request, and that release decides with
them what may merge.

### What goes

- From `loop/improve.py`: `ship_published`, `ship_published_without_pr`, `settle_pushed`, `entry_is_outdated`,
  `finish_pushed`'s and `finish_merged`'s comparison of the quarantine tip, `unpushed_note`, `published_merge_reason`,
  `imported_sha`, `rerun_published_tests`, `record_published`, `forget_published`, `published_entry`,
  `needs_marketplace`'s entry cases, and `merge_pull_request` and `merge_and_finish`.
- `published.json`, its helpers in `loop/common.py`, and its readers: `reconcile.apply` and `store_checks`,
  `state.place`, `cleanup.py`, `commands.py` and `fix.py`. `reconcile` today marks an unfinished item with no entry as
  `ready-to-ship` or `gone`; it leaves an item that holds a pull request address as it is, and `improve clear` keeps
  such an item where it keeps one with an entry today.
- The reasons `changed since your OK` and `changes a protected path` as item states. The second becomes a line in the
  pull request and in `improve show`.
- The dismissal checks between the push and the pull request, and before the merge. Those at the start and before
  the push stay.
- Release 5's Parts B to E: `improve ship <id>` and its OK (N4, N5), the verdict read before every merge and the wait
  for checks (N6, N7), `repos set` and hold windows (N8, N9, `holds.py`), the unattended step in `review --auto`
  (N12), `authorized` (N13), `push_reason` (N15), the gate (N16) and the loop's own merge from the timer (N19, N20).

**Migration.** Only the maintainer's install exists, and it has shipped nothing since the collection period began. If
`published.json` holds entries, `improve ship` exits 1 with `cannot ship: published.json holds branches an earlier
version pushed; finish them on the host, then delete the file`.

### What is lost

| Lost | Requirement | What the user does instead |
| --- | --- | --- |
| Merging from a terminal through `improve`, and today's merge of an allowed kind right after ship opens its pull request | D14, O2, O6, O8 to O13 | Merges on GitHub, or with `gh pr merge`, until the automatic merge release |
| Hold windows | P8 | Doesn't run `improve ship`, or leaves the repo on `prepare` |
| The loop waiting for checks before a merge | O69, O73, O74 | Reads the checks on the pull request before merging it |
| A Claude review in a run of its own before a push the loop makes alone | D11, N16 | Leaves the repo on `prepare`. On `pr`, the only review before the push is the fix run's reviewer, a step its own prompt asks for, inside the run this design distrusts |
| Recovery when ship dies between a push and the pull request, and the default branch moves before the next ship | today's `pending` entries | Deletes the branch on the origin, as ship's message says, which closes a pull request that was opened for it |
| The model's wording as the pull request's title | today's `open_pull_request` | Reads it in the body |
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
Release 4.3's Part B built. `improve repos add <path>` refuses anything else with exit 2: `improve: <path> needs git
and an origin; run git init and git remote add origin <address> there, then add it again`. An `origin` can be a path
on the same machine.

A problem that a review traces to a file outside the configured repos, such as a skill under `~/.claude/skills/`, is
recorded as a [suggestion](../improvement-loop.md#suggestions-outside-your-repos), as today: the file, the change and
whether the fix needs it. The user makes the change by hand. Apart from the refusal's text, this cut only removes.

**What goes.** `loop/folders.py`, `loop/apply.py`, `improve apply`, `improve show --patch`, the store, the backup, the
`.improve-tmp` name, the `folder` kind in `config.toml`, the installer and the listing, the rule that counts changed
files as a session's work, `evaluate_folder` and the `unsafe-file` check, and the folder branches in the other
modules. Their tests are `test_loop_folders_acceptance.py`, `test_loop_apply_acceptance.py` and
`test_loop_folder_safety_acceptance.py` (4,056 lines) and the folder cases elsewhere.

**Migration.** A `config.toml` entry for a folder lists among the repos that can't be read, with `needs git and an
origin`, through the listing that exists for those. `improve repos remove` deletes its store, as today.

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

Its requirements stand (D10, D12, D13, P10, P11). Its design doesn't: its rules N2, N3, N5, N9 and N11 call
`improve.authorized`, hold windows, `published.json` entries and `ship_unattended`, its Part C makes `question` items,
it treats a checkout without an `origin` as a folder, and N17 cites Release 8's rules. It is written again from this
file before its build, with its own reduction review. That design decides what replaces Part C's questions.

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
4. Release 6, after its design is written again.
5. The pane.
6. Automatic merging with its review, which has no design yet.

Each is one pull request into `improvement-loop` with its own version, tests first, as the roadmap says.

## Verify first

- Whether `gh pr create --draft` is refused on a private repo of the maintainer's plan, and what the refusal says.
- That GitHub notifies nobody and links no issue for a mention or a `closes #n` inside a code block of a pull
  request's body.

## Risks

- **A push and no pull request.** If ship stops between step 5 and recording the pull request, the next ship finds
  its own fix on the origin by parent and tree, pushes nothing, and opens or finds the pull request. If the default
  branch moved in between, the parent differs, git refuses the push, and the user deletes the branch on the origin.
- **Closing keywords in a code block.** The body relies on GitHub reading no mention and no `closes #n` inside a code
  block. It is in "Verify first".
- **The size estimates** come from line counts of whole files and functions. Cut 1 removes roughly 300 to 400 lines of
  `improve.py` and most of what Releases 5, 7 and 8 would have added; no count was made of the tests it removes.
- **Three independent reviews**, as the status says. The answer to the third is unreviewed.
