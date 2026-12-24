# Improvement loop redesign: notes for implementers

The final independent review of [the approved design](improvement-loop-redesign.md) (revision 5) passed with no
blocking findings. It left these notes for whoever builds each release. They are the reviewer's words. Settle the
ones that touch your release, and record what you chose in the design. "The Fn fix" refers to that review's findings,
which the design already resolves.

**Settled in Release 1:** note 8, note 9, and from note 10 the `instruction-text` wording and `change.shown`. The design's
[Choices made while building Release 1](improvement-loop-redesign.md#choices-made-while-building-release-1) records
them. The others belong to later releases: 2, 3, 4, 6, 7 and note 10's O7 entry to Release 4, 1 and note 10's `--commit` line to
Release 5, and 5 to
Release 6.

1. **Unknown checks at the interactive prompt (§5.2 `ship <id>`, §8.7).**
   - "A check that errors counts as protected" is stated only for `--commit`. The interactive prompt prints the diff "for a protected fix".
   - With `protected: null` and a check that errors again, an implementer could ask `[y/N]` without showing the diff. For user-approved merges, the protected guard is "loop alone".
   - §8.4 step 1 reads the same base, so this nearly always fails anyway. Still, state the same rule for the prompt: an unknown or erroring check prints the diff and records `change.shown`. That makes §8.7's "no path…" sentence true as written.

2. **After a failed init commit (§5.2 `repos add`).**
   - A rerun meets a folder that is now the top of a repository with an unborn `HEAD`. Taken as a git checkout, it has no default-branch commit. Kind detection, the base and the run-clone fetch then all fail, so the repo would be permanently `repo-unreadable`, which is safe but stuck.
   - Fix it in two parts:
     - Before `git init`, also require that `user.name` and `user.email` are set, as `create_clone` does. That removes the usual cause.
     - When the folder is the top of a repository with no commits, offer the init commit again, or refuse with what to do.
   - Add "1: the initial commit failed" to the row's errors column.

3. **The new clone's remote (§8.3 Clones).**
   - `github_git` names the URL rather than `origin`. The paragraph never says that the result gets `remote.origin.url` set to the https URL and `refs/remotes/origin/HEAD` set, with the default branch checked out and tracking it.
   - Without an `origin`, §8.1 classifies the clone as `local`, and it never ships. Say it explicitly.
   - Also:
     - `mkdtemp` creates mode 700, so set the user's normal mode before the rename.
     - Say whether `install.py --clone-to DIR` creates a missing `DIR`. As written, "a missing parent fails".

4. **Leftover clone directories and discovery.** `install.discover` treats every immediate subdirectory with `.git` as a checkout. A killed clone's `.<name>.improvement-loop-clone-*` in `clone_to` has an `origin` (note 3), so a later `install.py --search <clone_to>` would configure it as a repo. Skip that pattern, or skip dot-directories, in discovery.

5. **Claim files and dismissals (§6.8).**
   - Don't unlink `answer-<id>.lock` at the end of an answer. Unlinking a flock file lets two processes lock different inodes. Prune claim files only for questions already `done` or `dismissed`.
   - After the clone, the answer should reload and confirm the question is still `open` before applying it. A `dismiss` made during the clone shouldn't then add the repo.

6. **Skill folders inside a dotfiles repo (§5.2, §8.1).**
   - The refusal says `add <root> instead`. But a root with `.claude/skills/foo/` is `ordinary`, so §9.1 lets it fix that skill only for sessions working in that repo. The F4 gap therefore remains for this layout.
   - The refusal also covers folders the parent repository ignores (`git check-ignore`). There, a nested `.git` is harmless.
   - Either state this residual in §2.3 and the guide, or allow `git init` when the parent ignores the folder.

7. **The `local` default branch from `HEAD` (§8.1).**
   - For a non-GitHub repo that has an `origin` (GitLab, for example), adding it while on a feature branch makes that branch the base for good.
   - Prefer `refs/remotes/origin/HEAD`'s name when it exists, and say whether the daily recheck may change the default.

8. **Deriving `github_only` (§6.3).** `manual_merge_reason` returns the first matching reason only. A change that touches `hooks/x.sh` before `loop/y.py` would yield `github_only: false`. Nothing consumes the value before Release 8, but compute it over all changed paths, not from the stored reason.

9. **Text drift from the F3 fix.**
   - §6.6 still says loading is "one `git for-each-ref` per configured repo", and §6.8 lists only `for-each-ref` under the state lock. Both now also include the base `rev-parse` and per-ref `rev-list --count`.
   - In Releases 1 to 3, a repo whose default branch isn't `main` lists `repo-unreadable` permanently. 0.2.81 already ignored such repos. The guide should say so.

10. **Small wording.**
    - The help's `--commit` line should say that a protected fix also needs `improve show <id>` first.
    - The `instruction-text` reason text should read "a plugin's or skill's instructions".
    - §16.2 O7's "Applied in" should add 8.7 and 9.1.
    - Say that `change.shown` is recorded from Release 5, so Release 1's `show` stays read-only.
