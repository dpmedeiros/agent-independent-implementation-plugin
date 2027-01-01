"""Black-box acceptance tests for the `base:` line of `improve show` and for `improve fix <id> --rebase`.

The contract is docs/design/improvement-loop-stale-fixes.md: section 1, and section 2 without `<branch>`.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import REAL_GIT, install_git_call_logger, install_stub_git, read_json_lines  # noqa: E402
from test_loop_acceptance import BRANCH, PLUGIN, loop_branch, manifests_with  # noqa: E402
from test_loop_any_repo_acceptance import STORED_BRIEF  # noqa: E402
from test_loop_items_acceptance import SKILL_CHANGE  # noqa: E402
from test_loop_setting_instruction_acceptance import (  # noqa: E402
    PR_QUESTION, REVISED, FixAndShipTestCase,
)
from test_loop_ship_draft_acceptance import BUMPED, changed_lines  # noqa: E402

UP_TO_DATE = "base: up to date with origin/main, as last fetched"
BEHIND = ("base: {} behind origin/main, as last fetched; improve fix 1 --rebase rebases the fix now, "
          "and improve ship does before it pushes")
CANNOT_COMPARE = "base: can't be compared with origin/main: "
REBASED = "rebased the fix for #1 onto origin/main; run improve show 1"
NOTHING_TO_DO = "the fix for #1 is up to date with origin/main"
NO_CHANGE_LEFT = "#1: no change is left on top of origin/main; to drop it, run improve dismiss 1"
NOT_FETCHED = "#1: could not fetch main from origin: "
AGENT_REFUSAL = "run `improve fix` in your own terminal; it starts a model run"
NO_TERMINAL = "improve fix asks you to confirm; run it in a terminal"
QUESTION = "Prepare a fix for #1? [y/N]"
INSTRUCTION = "Redo this fix on the current code, and keep what it does."
CONFLICT = "the fix for #1 conflicts with origin/main in docs/guide.md, skills/example/SKILL.md"
FIX = {fixtures.GUIDE_PATH: "# Widget\n\nFirst line, fixed.\nSecond line.\n",
       fixtures.SKILL_PATH: fixtures.SKILL_FRONTMATTER + "Prefer the shorter form.\n"}
UPSTREAM = {fixtures.GUIDE_PATH: "# Widget\n\nFirst line, upstream.\nSecond line.\n",
            fixtures.SKILL_PATH: fixtures.SKILL_FRONTMATTER + "Prefer either form.\n"}
REDONE = {fixtures.GUIDE_PATH: "# Widget\n\nFirst line, upstream and fixed.\nSecond line.\n"}


class RebaseTestCase(FixAndShipTestCase):
    def fix_of(self, files=None, **options):
        """A listed fix, item 1, with a brief. Return its commit."""
        sha = self.prepared_branch(files=SKILL_CHANGE if files is None else files, **options)
        self.only_listed_item()
        self.edit_item(1, brief=STORED_BRIEF)
        return sha

    def ship_on_pr(self):
        self.sandbox.write_config([self.repo], self.marketplace)
        with open(self.sandbox.state / "config.toml", "a", encoding="utf-8") as config:
            config.write(f'\n[repo."{self.repo}"]\nkey = "{PLUGIN}"\nship = "pr"\n')

    def move_main(self, files=None, number=0, fetch=False):
        sha = fixtures.push_upstream_commit(self.sandbox, PLUGIN, files or {f"UPSTREAM{number}.md": "upstream\n"})
        if fetch:
            self.in_repo("fetch", "-q", "origin")
        return sha

    def in_repo(self, *arguments):
        return fixtures.git(self.sandbox, self.repo, *arguments)

    def show(self, **env):
        result = self.improve("show", "1", **env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout.splitlines()

    def assertBaseLine(self, line, **env):
        lines = self.show(**env)
        self.assertIn("diff:", lines)
        self.assertEqual(lines[lines.index("diff:") - 1], line)

    def assertNoBaseLine(self):
        self.assertFalse([line for line in self.show() if line.startswith("base:")])

    def rebase(self, **env):
        """The plain rebase, with no terminal: it asks nothing."""
        result = self.improve("fix", "1", "--rebase", **{**self.agent(), **env})
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("[y/N]", result.stdout)
        self.assertEqual((self.fix_runs(), self.branches()), ([], ["main"]))
        return result

    def assertSaid(self, result, line, code):
        self.assertIn(line, (result.stdout + result.stderr).splitlines(), result.stdout + result.stderr)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)


class ShowBaseLineTests(RebaseTestCase):
    def test_given_a_ready_fix_when_shown_then_the_line_counts_what_was_last_fetched_and_changes_nothing(self):
        sha = self.fix_of()
        self.assertBaseLine(UP_TO_DATE)
        self.move_main()
        refs = fixtures.local_refs(self.sandbox, self.repo)
        state = self.stored_state()

        self.assertBaseLine(UP_TO_DATE)  # No fetch.
        self.assertEqual((fixtures.local_refs(self.sandbox, self.repo), self.stored_state()), (refs, state))

        self.in_repo("fetch", "-q", "origin")
        self.assertBaseLine(BEHIND.format("1 commit"))
        self.move_main(number=1)
        self.move_main(number=2, fetch=True)
        self.assertBaseLine(BEHIND.format("3 commits"))
        self.assertEqual(self.quarantine(), sha)
        elsewhere = self.improve().stdout + self.improve("--json").stdout + self.improve("show", "1", "--json").stdout
        self.assertNotIn("behind", elsewhere)

    def test_given_a_count_that_cannot_be_read_when_shown_then_the_line_says_why(self):
        self.fix_of()
        install_stub_git(self.sandbox.bin, self.sandbox.root,
                         {"words": ["rev-list", "--count"], "fail": "fatal: refused for the test"})

        lines = self.show()

        self.assertIn("diff:", lines)
        line = lines[lines.index("diff:") - 1]
        self.assertTrue(line.startswith(CANNOT_COMPARE), line)
        self.assertIn("refused for the test", line)

    def test_given_no_default_branch_or_a_removed_repo_when_shown_then_there_is_no_line(self):
        self.fix_of()
        self.assertBaseLine(UP_TO_DATE)
        other = fixtures.create_plugin_repo(self.sandbox, "other-plugin")
        self.sandbox.write_config([other], self.marketplace)
        self.assertNoBaseLine()
        self.sandbox.write_config([self.repo], self.marketplace)
        for ref in ("refs/remotes/origin/HEAD", "refs/remotes/origin/main"):
            self.in_repo("update-ref", "--no-deref", "-d", ref)
        self.assertNoBaseLine()

    def test_given_an_open_pull_request_when_shown_then_there_is_no_line(self):
        self.prepare()
        self.assertBaseLine(UP_TO_DATE)
        self.ship()
        self.assertPullRequestOpen()
        self.assertNoBaseLine()


class PlainRebaseTests(RebaseTestCase):
    def test_given_a_fix_of_several_commits_behind_main_when_rebased_then_one_commit_holds_the_same_change(self):
        # Given a repo on `ship = pr`, and a default branch that moved on the origin only.
        self.prepared_branch(extra_env={"GIT_COMMITTER_DATE": "2026-12-20T10:00:00+05:30"})
        fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"docs/notes.md": "# About notes\nMore.\n"})
        self.only_listed_item()
        self.ship_on_pr()
        old = self.quarantine()
        diff = changed_lines("\n".join(self.show()).split("\ndiff:\n")[1])
        committed = self.in_repo("log", "-1", "--format=%cI", old)
        moved = self.move_main()

        result = self.rebase()

        self.assertSaid(result, REBASED, 0)
        new = self.quarantine()
        self.assertEqual(self.in_repo("log", "-1", "--format=%P%n%cI%n%B", new).split("\n"),
                         [moved, committed, "Improve the guidance"])
        item = self.item(1)
        self.assertEqual((item["state"], item["reason"], item["change"]["head"]), ("waiting", "ready-to-ship", new))
        self.assertIn(old[:12], self.worker_log())
        self.assertBaseLine(UP_TO_DATE)
        self.assertEqual(changed_lines("\n".join(self.show()).split("\ndiff:\n")[1]), diff)
        self.assertEqual(self.commands(), [])

    def test_given_manifests_that_conflict_when_rebased_then_they_take_the_next_version(self):
        self.fix_of(BUMPED)
        self.move_main(manifests_with("1.2.7"))

        self.assertSaid(self.rebase(), REBASED, 0)

        for manifest in ("plugin.json", ".claude-plugin/plugin.json"):
            self.assertIn('"version": "1.2.8"', self.in_repo("show", f"{self.quarantine()}:{manifest}"))

    def test_given_no_newer_commit_or_a_target_that_holds_the_change_when_rebased_then_the_fix_stays(self):
        sha = self.fix_of()
        before = self.items()

        self.assertSaid(self.rebase(), NOTHING_TO_DO, 0)
        self.assertEqual((self.quarantine(), self.items()), (sha, before))

        self.move_main(SKILL_CHANGE)
        self.assertSaid(self.rebase(), NO_CHANGE_LEFT, 1)
        self.assertEqual((self.quarantine(), self.item(1)["change"]["head"]), (sha, sha))

    def test_given_a_fetch_or_a_later_step_that_fails_when_rebased_then_the_fix_stays(self):
        sha = self.fix_of()
        self.move_main()
        bare = fixtures.bare_path(self.sandbox, PLUGIN)
        away = bare.with_name("away.git")
        bare.rename(away)
        result = self.improve("fix", "1", "--rebase")
        self.assertIn(NOT_FETCHED, result.stdout + result.stderr)
        self.assertEqual((result.returncode, self.quarantine()), (1, sha), result.stderr)
        away.rename(bare)
        install_stub_git(self.sandbox.bin, self.sandbox.root,
                         {"words": ["commit-tree"], "fail": "fatal: refused for the test"})

        result = self.rebase()

        self.assertRegex(result.stdout + result.stderr, r"(?m)^#1: .*")
        self.assertIn("refused for the test", result.stdout + result.stderr)
        self.assertEqual((result.returncode, self.quarantine(), self.item(1)["change"]["head"]), (1, sha, sha))

    def test_given_a_comparison_that_cannot_be_read_when_rebased_then_it_fails_and_the_fix_stays(self):
        sha = self.fix_of()
        before = self.items()
        base = "refs/remotes/origin/main"
        install_stub_git(self.sandbox.bin, self.sandbox.root, *(
            {"words": words, "fail": "fatal: refused for the test"}
            for words in (["merge-base", "--is-ancestor", base, sha], ["rev-list", "--count", f"{sha}..{base}"])))

        result = self.rebase()

        self.assertRegex(result.stdout + result.stderr, r"(?m)^#1: ")
        self.assertNotIn("rebased", result.stdout)
        self.assertEqual((result.returncode, self.quarantine(), self.items()), (1, sha, before))

    def test_given_a_ref_that_moves_during_the_fetch_when_rebased_then_the_new_commit_is_left_alone(self):
        sha = self.fix_of()
        self.move_main()
        other = self.in_repo("commit-tree", f"{sha}^{{tree}}", "-p", f"{sha}^", "-m", "Someone else's")
        install_stub_git(self.sandbox.bin, self.sandbox.root, {
            "words": ["fetch"], "once": str(self.sandbox.root / "moved-once"),
            "run": [REAL_GIT, "-C", str(self.repo), "update-ref", fixtures.quarantine_ref(PLUGIN, BRANCH), other]})

        result = self.rebase()

        self.assertTrue((self.sandbox.root / "moved-once").exists(), result.stdout + result.stderr)
        self.assertNotIn(REBASED, result.stdout)
        self.assertEqual(self.quarantine(), other)

    def test_given_a_fix_that_changes_ci_when_rebased_then_it_is_never_checked_out(self):
        sha = self.fix_of({**SKILL_CHANGE, ".github/workflows/x.yml": "on: push\n"})
        self.move_main()
        logger, log = install_git_call_logger(self.sandbox)

        result = self.rebase(**logger)

        self.assertIn("blocked: changes CI or git configuration", result.stdout + result.stderr)
        self.assertEqual((result.returncode, self.quarantine()), (1, sha))
        self.assertFalse([call["argv"] for call in read_json_lines(log)
                          if {"fetch", "worktree", "checkout", "rebase"} & set(call["argv"])])

    def test_given_another_run_that_holds_the_lock_when_rebased_then_the_fix_stays(self):
        sha = self.fix_of()
        self.move_main()

        with self.held_run_lock():
            result = self.rebase()

        self.assertEqual((result.returncode, self.quarantine()), (3, sha), result.stdout + result.stderr)


class RefusalTests(RebaseTestCase):
    def assertRefused(self, line, number=1, **env):
        """The line is on stderr, the command exits 2, and git never fetched."""
        logger, log = install_git_call_logger(self.sandbox)
        result = self.improve("fix", str(number), "--rebase", **logger, **env)
        self.assertIn(line, result.stderr, result.stdout)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertFalse([call["argv"] for call in read_json_lines(log) if "fetch" in call["argv"]])

    def test_given_an_item_without_a_ready_fix_when_rebased_then_it_is_refused(self):
        number = self.seed(files=[], brief=STORED_BRIEF, last_fix=None)
        self.assertRefused(f"improve: #{number} has no fix to rebase; run improve show {number}", number)
        self.dismiss(number)
        self.assertRefused(f"improve: #{number} has no fix to rebase; run improve show {number}", number)
        self.assertRefused("improve: no item 7", 7)

    def test_given_an_agent_session_or_a_removed_repo_when_rebased_then_it_is_refused(self):
        sha = self.fix_of()
        self.assertRefused(AGENT_REFUSAL, CLAUDECODE="1")
        other = fixtures.create_plugin_repo(self.sandbox, "other-plugin")
        self.sandbox.write_config([other], self.marketplace)
        self.assertRefused("#1 isn't in a repo you added; run improve repos add <path>")
        self.assertEqual(self.quarantine(), sha)

    def test_given_an_open_pull_request_when_rebased_then_the_user_is_told_how_to_go_on(self):
        self.opened()
        self.assertRefused("improve: #1 has an open pull request; close it and run improve ship, then improve fix 1 "
                           "and improve fix 1 --rebase")


class ConflictTests(RebaseTestCase):
    def conflicting_fix(self):
        sha = self.fix_of(FIX)
        self.move_main(UPSTREAM)
        return sha

    def assertKept(self, result, sha, code):
        self.assertIn(CONFLICT, (result.stdout + result.stderr).splitlines(), result.stdout + result.stderr)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertEqual((self.quarantine(), self.item(1)["change"]["head"], self.fix_runs()), (sha, sha, []))

    def test_given_a_conflict_without_a_terminal_when_rebased_then_the_fix_stays(self):
        sha = self.conflicting_fix()

        result = self.improve("fix", "1", "--rebase", **self.agent())

        self.assertKept(result, sha, 2)
        self.assertIn(NO_TERMINAL, result.stderr)

    def test_given_a_conflict_in_a_pr_repo_answered_no_when_rebased_then_the_item_is_shown_and_kept(self):
        sha = self.conflicting_fix()
        self.ship_on_pr()

        result = self.fix("--rebase", typed="n\n")

        self.assertKept(result, sha, 1)
        self.assertIn(PR_QUESTION, result.stdout)
        self.assertIn(BEHIND.format("1 commit"), result.stdout.splitlines())
        self.assertLess(result.stdout.index(CONFLICT), result.stdout.index("diff:"))

    def test_given_a_conflict_and_a_run_that_keeps_nothing_when_rebased_then_the_old_fix_stays(self):
        sha = self.conflicting_fix()

        result = self.fix("--rebase", changed=False)

        self.only_fix_run(result)
        self.assertEqual((result.returncode, self.quarantine(), self.item(1)["change"]["head"]), (1, sha, sha))

    def test_given_a_conflict_and_a_kept_fix_when_rebased_then_it_replaces_the_old_one_from_the_new_target(self):
        self.fix_of(FIX)
        moved = self.move_main(UPSTREAM)

        result = self.fix("--rebase", branch=REVISED, files=REDONE)

        self.assertIn(CONFLICT, result.stdout.splitlines(), result.stdout + result.stderr)
        self.assertIn(QUESTION, result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        run = self.only_fix_run(result)
        self.assertGiven(run, INSTRUCTION)
        self.assertGiven(run, "+First line, fixed.")
        head = self.committed(REVISED)
        self.assertEqual(self.in_repo("rev-parse", f"{head}^"), moved)
        self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, REVISED): head})
        self.assertNotIn(INSTRUCTION, [reply["text"] for reply in self.item(1).get("replies", [])])

    def test_given_a_conflict_when_shipped_then_the_line_names_the_rebase_command(self):
        self.prepare(FIX)
        self.move_main(UPSTREAM)

        result = self.ship()

        self.assertLineStarts(result, "failed: rebase onto origin/main failed (conflicts: docs/guide.md, "
                              "skills/example/SKILL.md); rebase aborted: ")
        self.assertIn("; run improve fix 1 --rebase", result.stdout)


if __name__ == "__main__":
    import unittest
    unittest.main()
