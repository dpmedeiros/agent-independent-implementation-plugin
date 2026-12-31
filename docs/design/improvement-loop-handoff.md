# Improvement loop: handoff to the next session

Written on 2026-12-31 (UTC) by the coordinating session. This is a working file: delete it before the last pull request
of this work, after moving [the local-machine list](#for-the-maintainers-own-machine) into the roadmap.

The goal, in the maintainer's words: "I want to get everything in this part of the project finished so that I can step
back and see a holistic view of what we've done. I will be asking for a design walkthrough once the roadmap is
complete." Everything is built before that walkthrough, Release 5's `merge` mode included. GitLab (4.4) stays postponed.

## Start here

1. `git fetch origin improvement-loop claude/gifted-hopper-icuxqz`. The second branch holds this file, the design drafts
   and the unreviewed apply fixes, in one draft pull request against `improvement-loop`. That pull request is expected;
   no other was open.
2. Check that `improvement-loop` still contains `main`.
3. Read `CLAUDE.md`, [the roadmap](improvement-loop-roadmap.md), then the draft of the release you take up.
4. Use this checkout's `skills/independent-implementation/`, and tell every agent to. The plugin installed in the cloud
   session was 0.10.0, which is older. Its hook may refuse to dispatch an agent until you read the file it names.
5. Continue with [the next steps](#next-steps).

## Where things stand

| Work | State |
| --- | --- |
| Release 4.6 | Merged into `improvement-loop` as `147793f` (#116), version 0.16.0. The full suite and both reviews passed. **Its paid evals haven't run**, so the new prompt text is untested on a model |
| Follow-up 1 (ship runs programs the user's git configuration names) | **Won't be fixed.** The maintainer accepted the risk (decision 1 below) |
| Follow-up 2 (bundle URL bypasses the blocked transport) | Investigated and refuted: the transport was blocked on git 2.32.0 and 2.43.0 |
| Follow-up 3 (macOS) | For the maintainer's machine |
| Follow-ups 4 and 5 (test gaps, `apply` refusals) | Built on this branch: `loop/apply.py`, `loop/folders.py` and three test files. **Not reviewed; no version bump; the full suite hasn't run on it.** Of item 4, check that `improve show` past a read limit has a test |
| Follow-up 6 (`GIT_SSH_COMMAND=false` is a bare name) | Not built. Reachable only inside a sandbox. A small fix with an absolute path is enough |
| Release 5 | Design revised after review round 1 (ten blockers). Needs review round 2 |
| Release 6 | Design revised after review round 1 (ten blockers). Needs the addition below, then round 2 |
| Release 7 | Design revised after review round 1 (seven blockers). Needs round 2 |
| Release 8 | First draft, never reviewed. Review it once 5 to 7 settle their interfaces |

The revised drafts' claims come from their designers and haven't been checked independently.

Review rounds used, for the persistent counter, which was in the old container (`review_counter.py`, work
`dpmedeiros/agent-independent-implementation-plugin:improvement-loop:<id>`). A new counter starts at zero, so carry
these over: `release-5`, `release-6` and `release-7` have each used 1 design round. `followups-0-14` used 1 design
round, on the withdrawn design. `release-8` has used none.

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

## Open decisions for the maintainer

Get these answered before the second design reviews.

| Question | Recommendation |
| --- | --- |
| Signing (O59): the maintainer agreed that ship's commits be unsigned, before decision 1. Does decision 1 replace that? | Yes: keep signing as the user configured it, which is today's behavior |
| Q5-6: how is a repo without checks told apart from one whose checks haven't started? | By time: 60 seconds for the user's own merge, an hour in `merge` mode |
| Q5-7: may the timer's review leave settling of open pull requests to `improve ship` until Release 6? | Yes |
| Q5-8: may plain `improve ship` merge a pull request it opened itself, once its checks are green? | Yes; without it, no fix merges from plain ship in a repo with CI |
| Q6.5: a marketplace that isn't on GitHub: pin as today, or refuse? | Pin as today |
| Q6.6: may the timer deliver fixes merged on GitHub, in repos set to `pr`? | Yes |
| Q6.7: how should installed files catch up after a plugin update? See the next section | A notice that names one command |

`R7-Q4` in the Release 7 draft opens only if its check V7-2 shows that each discussion adds a folder to
`~/.claude.json`.

## Add to Release 6: how `improve` updates with the plugin

The maintainer asked how a new version of `improve` reaches a machine where it is installed, and added: "It would be nice
if the plugin update could run a hook."

**Today.** The installed `improve` is a small launcher (`install.shim_text`) that runs the code in the folder named by
`plugin_root`. The `SessionStart` hook points `plugin_root` at a newer version (`hook_start.record_plugin_root`), so
`improve` and the timer both follow. Until a new session starts, they run the old version.

**The gap.** The hook updates only `plugin_root`. The launcher, the `python` file, and the systemd units keep what the
installer or `improve timer on` wrote. If a release changes their format, nothing updates them or tells the user.

**Requirement.** After a plugin update, the user's installed files either catch up or the user is told the one command
that brings them up to date.

**Options to compare:**
- **An update hook.** Check Claude Code's current documentation for a hook event that runs when a plugin is installed or
  updated. This session didn't look one up, so treat its existence as unknown.
- **The `SessionStart` hook.** The first session after an update already runs the new version's copy, so it can notice
  that the version changed and act as the update hook would. It runs for everyone who installs the plugin, on Python 3.8
  or later, and must stay fast, always exit 0 and do nothing when the loop isn't installed.
- **A format number** for the installed files. When it is behind, `improve` and the session-start line name the command.

**Recommendation.** Use the `SessionStart` hook, or an update hook if one exists, with the format number. Rewriting the
launcher silently is defensible. The timer units decide what runs unattended and the user agreed to their text, so show
a notice for them instead. Don't compare whole unit files: they hold the `PATH` of the shell that wrote them, which
differs between terminals. Add an acceptance test that updates from an older installed version.

**A related case.** `main` has no loop yet. A user who updates from an `improvement-loop` build to one from `main` keeps
an old `plugin_root` until Claude Code deletes that folder, and then `improve` breaks. The draft covers this with a
warning and by refusing to make that update itself (R6-A7).

## Cross-references to fix in the drafts

- Release 5's note for Release 7 still says that a revision moves `head` off `change.made`. In Release 7 a revision
  leaves `made` null.
- Release 7 cites `change.made`; Release 8 cites `R7-Q2`, which is now O71.
- Mark Q8-1 to Q8-4 in Release 8 as answered: yes, merge on the Linux evidence; run G10, then build Part C; the Fix
  button copies the command; CI installs Claude Code for a `mod` job.
- `ship <id>` now waits for green checks, so Release 8's Merge button needs an "awaiting checks" outcome.
- O numbers: 5 uses O61 to O68, 7 uses O70 to O72, 6 uses O80 to O84. Give Release 5's open questions O69 or O73 and up,
  and Release 8 O90 and up.
- Release 5's R5-P3 asks whether the paid roadmap replay is covered. It is (decision 4).

## Next steps

1. **Paid evals for 4.6.** Check that the session can authenticate; if not, move them to the local list. Before starting
   E1 or C2, rebuild `~/.local/state/loop-eval/real-starts.jsonl` from the starts the design records, and check that
   `real_starts.limit_problems` allows one of each and refuses E2. Record each new ledger line right after its start.
   A failure reopens 4.6's reviews.
2. **Follow-ups pull request.** Add item 6 and any missing test from item 4, bump to a patch version, update the
   roadmap's follow-ups section with the outcomes above, run the full suite, then get implementation and security
   reviews and merge.
3. **Design reviews**, in parallel: round 2 for Releases 5, 6 (after the addition) and 7.
4. **Build** Release 5 parts A to D, then 6, 7 and 8, then Release 5 Part E. Each release: failing tests by a test
   writer, checked by the coordinator; a separate implementer; both reviews; the full suite; its paid evals; the roadmap
   and the `loop-next-release` case updated in the same pull request.
5. **Close out**: move the local list into the roadmap, delete this file, compare the designs with what was built, run
   the post-mortem, and tell the maintainer it is ready for the walkthrough.

## Practical notes

- **Full suite**: 73 files, about 40 minutes at four at a time while agents were also running. Run it in the background
  with `XDG_RUNTIME_DIR` set to a folder of mode 700; without it `test_loop_timer_acceptance.py` fails here. Don't run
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

1. **GitHub Actions** hasn't run in this repository since 2026-12-20. Check the Actions settings and billing.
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
7. **Evals**: any that couldn't authenticate in the cloud; the lines to append to your own `real-starts.jsonl`; and the
   default `opus` alias, which the Haiku evals don't cover.
8. **GitLab (4.4)** needs an account.
