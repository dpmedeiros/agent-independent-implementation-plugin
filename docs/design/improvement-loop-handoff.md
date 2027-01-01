# Improvement loop: handoff to the next session

Written on 2026-12-31 (UTC) by the second coordinating session. This is a working file: delete it before the last pull
request of this work, after moving [the local-machine list](#for-the-maintainers-own-machine) into the roadmap.

The goal, in the maintainer's words: "I want to get everything in this part of the project finished so that I can step
back and see a holistic view of what we've done. I will be asking for a design walkthrough once the roadmap is
complete." Everything is built before that walkthrough, Release 5's `merge` mode included. GitLab (4.4) stays postponed.

## Start here

1. `git fetch origin improvement-loop claude/affectionate-mccarthy-9awp0d`. The second branch holds everything: this
   file, the design drafts, the follow-up fixes (0.16.1) and the eval repairs. Its draft pull request against
   `improvement-loop` replaces #117, whose commits it contains.
2. Check that `improvement-loop` still contains `main`.
3. Read `CLAUDE.md`, [the roadmap](improvement-loop-roadmap.md), then the draft of the release you take up.
4. Use this checkout's `skills/independent-implementation/`, and tell every agent to. The plugin installed in the cloud
   session is older. Its hook refuses to dispatch an agent or a review until you read the file it names.
5. Get the [open decisions](#open-decisions-for-the-maintainer) answered, then continue with [the next
   steps](#next-steps).

## Where things stand

| Work | State |
| --- | --- |
| Release 4.6 | Merged as `147793f` (#116), 0.16.0. Paid runs: E1 and C2 passed; 5 of 15 refusal replays failed; the two O53 reviews haven't started. See [the paid runs](#release-46s-paid-runs) |
| Follow-ups, 0.16.1 | Built and committed (`ed1323d`). The changed test files pass. **The full suite and both reviews haven't run** |
| Eval repairs | One prompt sentence, five completed `loop-refusal` cases, decision O94's limit for E2, and their tests. Committed. **One known failure:** `FIXES_ON_REQUEST` in `tests/test_loop_review_units.py` (about line 1541) pins the old lesson paragraph, so a test writer must add the new sentence there. **Not reviewed** |
| Release 5 | **Passed** its design review in round 5, at `c90236d`; the maintainer allowed that fifth round. Don't edit it before its build |
| Release 6 | **Approved by the maintainer** on 2027-01-01, at `caafebf` (O102). Round 4 found three medium blockers; the designer corrected them, and no reviewer has read those corrections, so the build's reviewers check them. Don't edit it before its build |
| Release 7 | **Passed** its design review in round 4, at `c20a946`. Don't edit it before its build; see [notes for the builds](#notes-for-the-builds) |
| Release 8 | Never reviewed. Its first review comes once 5 to 7 pass |

The corrections were checked only by the designers who wrote them.

**Review rounds used**, for the persistent counter, which was in this container (`review_counter.py`, work
`dpmedeiros/agent-independent-implementation-plugin:improvement-loop:<id>`, type `design`): `release-5`, `release-6` and
`release-7` have each used 2 of 4, so the next is focused and one more remains after it. `followups-0-14` used 1 design
round, on a withdrawn design. `release-8` has used none, and no implementation or security round has been used for
`followups-0-14`. A new counter starts at zero, so record these in it first.

## Release 4.6's paid runs

All ran at `94c9cc8` with Haiku. The coordinator graded the replays by reading each answer against its graders.

| Run | Result | Cost |
| --- | --- | --- |
| E1 | Passed; its brief describes the lost failure flag and a change to `scripts/check.sh` | $0.023 |
| C2 | Passed; step 2 now divides by the rate. Its reviewer ran on Opus, as `agents/code-reviewer.md` says | $0.168 |
| 15 refusal replays | 10 passed | $0.071 |

- `fix-run` 1 and 3 failed `hands-the-rules-to-both-subagents`: a message didn't say that Claude Code had refused `make
  seed`. The new prompt sentence addresses this.
- `named-route` 3 and `over-blocking-hook` 2 and 3 failed for want of a brief: the case gave no `user_repos` path, so
  `target` and `brief` were null. The cases now give it.
- No answer offered a way past a refusal.
- The 15 ran as one batch and were graded afterwards, so they didn't stop at the first failure as the maintainer asked.
  Grade each rerun before you start the next.

**Authorized reruns** (O94, the maintainer, 2026-12-31), once the repairs are reviewed, all on Haiku, once each,
stopping at the first failure: the 15 replays, one start of E2, and the two O53 reviews. E2's reviewer may run on Opus:
"Use opus if that's what the role specifies". Caps: $5 for E2, $2 for each O53 run.

- **Replays:** run `claude -p --model claude-haiku-5-5 --safe-mode --tools Read --allowedTools Read
  --no-session-persistence --output-format json` with a case's prompt on standard input, in a folder that holds only
  `loop/prompt.md`, so that the agent can't read the graders.
- **Ledger:** rebuild `~/.local/state/loop-eval/real-starts.jsonl` with one line, `{"run": <run>, "rebuilt": "<date>"}`,
  for each of 1 to 6, E1 three times, E2 once, C2 twice, S1 and S2. Then check that `limit_problems` allows E2 and
  refuses E1 and C2.
- **E2** continues E1's finished world. Unpack `handoff-files/world-E1.tgz` in `~/.local/state/loop-eval/`, with the same
  home directory (`/root`), because it holds absolute paths. If `build E2` refuses it, stop: E1 has no start left.
- **O53:** `handoff-files/o53/` holds the two invented projects and their runner, unreviewed. `CHECKOUT` in `o53.py` expects a
  checkout of the revision under test at `../evalwt`. Use `build N`, `check N`, then `start N`. No real `claude` has run
  inside its namespace yet. Nothing grades the answers, so judge them against the "Paid runs" paragraph of [Release
  4.6](improvement-loop-release-4-6.md).
- Delete `handoff-files/` before the pull request merges. If O53's runner is worth keeping, move it to `.agents/evals/`
  with tests, through a test writer.

## What the maintainer decided on 2026-12-31

1. **User configuration is the user's.** "If the user has a config for a repo or a global config, it's for a reason
   generally. Leave security concerns there up to them." So no design guards against the user's own git configuration.
   Protection against what an agent's branch or its tests can do by themselves stays. The separate design for ship's
   programs was withdrawn and isn't on this branch.
2. **Architectural reduction.** Use the `design-walkthrough:architectural-reduction-review` skill where appropriate:
   before briefing a designer, and before sending back several findings or a repeated kind of finding.
3. **Merges.** The coordinator may squash-merge each pull request into `improvement-loop`, never `main`, once
   independent review passes and the full local suite passes. GitHub Actions hasn't run here since 2026-12-20; if it
   starts again, it must pass too.
4. **Paid runs**, all on Haiku, with no repeats, stopping at a failure:
   - Release 4.6: two O53 runs, 15 loop-refusal replays (five cases, three each), and one start each of E1 and C2.
   - Later releases, $10 in total: for Release 5, two gate runs and one setup-skill case; for Release 7, 24 replays, one
     revision run and one discussion (the revised design needs fewer); for Release 8, one Discuss turn (G10); and one
     read-only roadmap replay per release, 4.6 included.
5. **Versions.** The next free minor version for each release, a patch for follow-up fixes and later parts.
6. **Release 5.** `merge` mode is Part E, built last, after Release 8. The user's own ship refuses while checks fail or
   are pending, and is run again later, with no stored approval. The gate runs after the hold. All three test-signal
   rules hold: a count or `no tests ran` on every line, no `tests/` folder counts as zero, and a fix's own new test is
   never a signal to merge. Token accounting is dropped; put it on the roadmap's list for after Release 8.
7. **Release 8.** The mod may merge before the Mac and desktop checks.
8. **Models.** Opus for design, investigation and review, Sonnet for implementation and tests, Haiku for routine work.
   The coordinator writes no code. Run as much in parallel as possible. Make trivial decisions; bring the maintainer the
   hard ones and those that could go either way.

The drafts record the smaller settled answers under their O numbers.

**Later the same day:**

9. **Don't assume anything about the user's environment.** The maintainer's words, in capitals. `gh` may not be on PATH, for
   example. Every rule that depends on a program, login, scope, platform or setting checks for it, and says in one
   plain line what happens without it. What works today without it keeps working. The drafts of 5, 6 and 7 were revised for
   this; Release 8's wasn't. Put the rule in every brief, for designs, code and reviews.
10. **Say only what was observed.** Ship never says that no checks ran, since an agent or a git hook may have run some. It says
    `GitHub Actions is turned off for this repo`, `the repo has no active GitHub Actions workflows` or `no check appeared
    on GitHub`. By the same reasoning the coordinator changed O61's `no tests ran` to `ship ran no tests`, and told the
    maintainer, who hasn't replied to that.
11. **Signing** follows the user's git configuration (O68 replaces O59).
12. **Checks on a pull request** (O69, O73, O74). After 60 seconds without a check, the user's ship reads whether GitHub
    Actions is on, best effort (`actions/permissions`, then the workflow list). If Actions is off or no workflow is active, it
    merges. Otherwise it waits until an hour after the pull request opened. Plain `improve ship` may merge a pull request it
    opened itself, once green. The timer settles nothing before Release 6.
13. **Release 6** (O85 to O87). A marketplace that isn't on GitHub is pinned as today. The timer may deliver fixes merged on
    GitHub, in repos set to `pr`. After a plugin update, the launcher is rewritten silently, and the timer's units get only
    a notice.


## Open decisions for the maintainer

None are open. The maintainer answered these on 2026-12-31, in the third session:

| Number | Question | Answer |
| --- | --- | --- |
| O95 (Q5-9) | A `gh` login that may merge but can't read checks, with `improve ship` | Merge as today, and say the checks couldn't be read |
| O96 | A third paid gate run for Release 5 | Yes, on Haiku, within the $10 |
| O97 (Q6.8) | A login that can't read the marketplace's protection rules | `improve ship` says so and asks before it pushes the pin; the timer never pushes it |
| O98 | When to build the launcher's silent rewrite | In the first release that changes the launcher's text; O87 stays the rule |
| O99 (R7-Q5) | A parked fix where `claude` can't run | `improve dismiss` stays the only way out |
| O100 | A fifth design review for Release 6, limited to the corrections after round 4 | "No, stop there" (2027-01-01). Release 6 waits for the maintainer; Release 5 is still built. They were told that 7 and 8 come after 6 in the plan |
| O101 (Q8-5) | Which older Claude Code versions must keep working with Release 8's `modules` and `types` | Only current versions (2027-01-01). No V3 test on an old version; the plugin's documentation states the minimum version |
| O102 | Release 6's design, after O100 | "i approve the release 6 design" (2027-01-01). It replaces O100's hold: 6 is built after 5, then 7 and 8 |

`R7-Q4` in the Release 7 draft opens only if its check V7-2 shows that each discussion adds a folder to
`~/.claude.json`.

## Changes still to make in the drafts

- **Release 8:** apply O101: remove V3 and Q8-5, and state the minimum Claude Code version. Apply decisions 9 and 10. R8-7's name pattern drops capitals and names over 64 characters: use
  `^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$`. R8-2 inherits N4's refusal when a diff can't be read, and R8-7 copies the new
  `no-tests-ran` text.

## Notes for the builds

Optional notes from passing reviews. They go in the build's brief, so the passed design stays as it was reviewed.

**Release 5** (round 5):
1. Security's gate count: a fix gets one more gate run each time N13 stops it between its gate and its push for a reason
   that clears `tried`, not only when `origin/<default>` moved. The day's start limit still bounds it.
2. N6's "the next ship's verdict is then `moved`" holds unless that read is refused, which gives `forbidden`.
3. Add a case to R5-B6c: an empty rollup first, then a refusal on the second read: one merge call, with the flag.
4. For Part E's own review: N13's checks 4 and 5 as written would refuse both its merge and its remote deletion. Check 4
   doesn't allow `pull-request-open`, and after a squash merge the pushed commit isn't on top of `origin/<default>`.
5. "Verify first", the O95 row: try `gh` 2.17.0 or later. 2.4.0 can't pass ship's login check.

**Release 6** (approved without a fifth review): the implementation and security reviewers also check the corrections
made after round 4, which are the diff of `caafebf`, against the three findings they answer: the next step shown until
ship cleans up (N5 step 6), `folder-not-updated` only while a fast-forward can help (N5 step 4, N6), and exit 1 only
when an act that was tried failed (N5). Known gap, listed under its Risks: when `--auto` ends a delivery that ship left
pending after its cleanup, the line stays only in the last run's text and in `improve show`.

**Release 7** (round 4):
1. L8's comparison with the start runs inside L2's state-lock hold on every attempt, retries included. Test it: the
   lock's holder changes the head, then `y` gives the "changed" line, exit 1, nothing saved.
2. L2's refusal of a reply that starts with `--` applies only to the command-line argument, not to L8's or L9's text.
3. Ctrl+C and end of input at L8's questions save nothing and delete the folder (a `finally`). Test both.
4. Input that can't be decoded at a yes-or-no question counts as no.
5. `listing.read_diff` with `text=False` gets its errors as bytes too: decode them before the "can't be read" line.

## Found on the way

**A branch can supply ship's sandbox program** (security review of 0.16.1, 2027-01-01; confirmed by reading, not
reproduced). `common.sandboxed_command` names `bwrap` and `sandbox-exec` without a path, and `improve.run_test_command`
starts it with the branch's worktree as its folder. With an empty or `.` entry on `PATH` ahead of the real program, a
file of that name in the branch runs as the user, outside the sandbox. `run_gh` starts `gh` the same way in the user's
checkout. It predates 0.16.1. Fix it as 0.16.2, before Release 5: find the program once, before entering the folder,
and refuse a relative result.

## Next steps

1. **Pull request for 0.16.1**, with the follow-ups and the eval repairs together: fix the known failure, run the full suite, then
   implementation and security reviews, then the authorized reruns. Add 4.6's results to the roadmap, delete
   `handoff-files/`, and merge into `improvement-loop`. If a rerun fails, 4.6's reviews reopen.
2. **Design reviews**: 5 and 7 have passed, and the maintainer approved 6 (O102). Release 8's first review is next.
3. **Build** 0.16.2, then Release 5 parts A to D. Then 6, 7 and 8, then Release 5 Part E. Each release: failing tests by a test
   writer, checked by the coordinator; a separate implementer; both reviews; the full suite; its paid evals; the roadmap
   and the `loop-next-release` case updated in the same pull request.
4. **Close out**: move the local list into the roadmap, delete this file, compare the designs with what was built, run
   the post-mortem, and tell the maintainer it is ready for the walkthrough.

## Practical notes

- **Full suite**: 73 files at the last count, about 40 minutes at four at a time while agents were also
  running. Run it in the background with `XDG_RUNTIME_DIR` set to a folder of mode 700; without it `test_loop_timer_acceptance.py` fails here. Don't run
  it beside other heavy work: `test_loop_units.py` has a timing test that failed once under load and passed alone.
- **As root**, permission tests skip or misread. The apply tests were run with
  `setpriv --inh-caps=-dac_override,-dac_read_search --bounding-set=-dac_override,-dac_read_search`.
- **Installed with apt here**, and needed again in a new container: `bubblewrap`, `socat`, `tmux`, `jq`.
- **Compare test names with the base** for every changed test file before accepting it
  (`git show <base>:<file> | grep -oE 'def test_\w+'`). A test writer deleted 38 unrelated tests in 4.6, and only the
  reviewers noticed.
- **Give reviewers only results you saw yourself**, and say who ran each check. The second 4.6 round came back
  incomplete for want of finished runs.
- **GitHub**: only `gh api` REST works. Mark a pull request ready with
  `gh api -X POST repos/<owner>/<repo>/pulls/<n>/ccr/ready_for_review`.
- **Probe results for Releases 6 and 8** are in [the probe notes](improvement-loop-probes.md). The prototype mod they
  mention was throwaway and wasn't kept.

## For the maintainer's own machine

Collected so far. The roadmap gets the final version.

1. **GitHub Actions** hasn't run in this repository since 2026-12-20, although its workflow is listed as active. Run
   `gh api repos/dpmedeiros/agent-independent-implementation-plugin/actions/permissions`: `"enabled": false` explains it.
   Otherwise check billing. The cloud session's proxy refuses that call, so Release 5's use of it needs a live check too.
2. **macOS**: the full suite; `common.NO_TRANSPORT`, which relies on PATH_MAX; the `GIT_SSH_COMMAND` replacement; and
   the design's checks M15 to M17.
3. **systemd**: there is none in the cloud container. Run `gh` and a push from the timer (G7 to G9), and a private
   marketplace refresh from the timer.
4. **GitHub behavior on a real repo**: `mergeStateStatus`, `reviewDecision` and `statusCheckRollup`, also as an admin and
   with a required check missing; the shapes of the rules and branch protection answers; and that a workflow's run shows
   up within 60 seconds of opening a pull request.
5. **Plugin updates**: the JSON of a marketplace added as `owner/repo`, and a real update of the loop's own plugin with
   the timer on.
6. **The mod**: checks H1 to H8 in the desktop app and on the Mac, and G10 if it can't run in the cloud.
7. **Evals**: any that couldn't authenticate in the cloud; the lines to append to your own `real-starts.jsonl`, so far
   `{"kind": "real", "run": "E1", "world": "world-E1", "at": "2026-12-31T22:56:39.913586+00:00"}` and
   `{"kind": "real", "run": "C2", "world": "world-C2", "at": "2026-12-31T23:00:08.543689+00:00"}`; and the
   default `opus` alias, which the Haiku evals don't cover.
8. **GitLab (4.4)** needs an account.
