"""Black-box acceptance tests for `improve fix <id> --rebase <branch>` and the fix's stored target.

The contract is docs/design/improvement-loop-stale-fixes.md: section 2 with `<branch>`, and section 3.
"""

from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import install_git_call_logger, read_json_lines  # noqa: E402
from test_loop_acceptance import PLUGIN, manifests_with  # noqa: E402
from test_loop_items_acceptance import SKILL_CHANGE  # noqa: E402
from test_loop_rebase_acceptance import (  # noqa: E402
    BEHIND, FIX, INSTRUCTION, REDONE, UPSTREAM, RebaseTestCase,
)
from test_loop_setting_instruction_acceptance import REVISED  # noqa: E402
from test_loop_ship_draft_acceptance import BUMPED, URL, changed_lines, value_of  # noqa: E402

TARGET = "release/1.2"
MESSAGE = "Improve the guidance"
PRIVATE = {"docs/setup.md": "password: hunter2hunter2\n"}
WORKFLOW = {".github/workflows/x.yml": "on: push\n"}


class TargetTestCase(RebaseTestCase):
    def push_to(self, branch, files, start="main", message="Target change"):
        """Make the origin's `branch` be `start` of the origin plus one commit, forced. Return that commit."""
        parent = Path(tempfile.mkdtemp(dir=self.sandbox.root))
        clone = parent / "clone"
        fixtures.git(self.sandbox, parent, "clone", "-q", fixtures.ssh_url(PLUGIN), str(clone))
        fixtures.git(self.sandbox, clone, "switch", "-q", "-c", "work", f"origin/{start}")
        fixtures.write_files(clone, files)
        sha = fixtures.commit_all(self.sandbox, clone, message)
        fixtures.git(self.sandbox, clone, "push", "-q", "-f", "origin", f"HEAD:refs/heads/{branch}")
        return sha

    def release(self, files=None, **options):
        return self.push_to(TARGET, files or {"RELEASE.md": "release only\n"}, **options)

    def onto(self, *branch, code=0):
        """A plain rebase with no terminal: no question, model run or new branch on the origin."""
        before = self.branches()
        result = self.improve("fix", "1", "--rebase", *branch, **self.agent())
        output = result.stdout + result.stderr
        self.assertNotIn("Traceback", output)
        self.assertNotIn("[y/N]", output)
        self.assertEqual((result.returncode, self.fix_runs(), self.branches()), (code, [], before), output)
        return result

    def on_target(self, files=None, branch=TARGET):
        """A fix of `files` that was rebased onto a new branch of the origin. Return that branch's commit."""
        self.fix_of(files)
        base = self.push_to(branch, {"RELEASE.md": "release only\n"})
        self.onto(branch)
        return base

    def target(self):
        return self.item(1)["change"].get("target")

    def parent(self, sha):
        return self.in_repo("rev-parse", f"{sha}^")

    def shown_change(self):
        return changed_lines("\n".join(self.show()).split("\ndiff:\n")[1])

    def pushed(self):
        (pr,) = self.sandbox.prs()
        return pr["headRefOid"]

    def assertOpenedOnTarget(self, result, branch=TARGET, printed=TARGET):
        self.assertLineStarts(result, f"draft pull request opened: {URL}", code=0, end=f"; its base is {printed}")
        self.assertEqual(value_of(self.gh()[-1], "--base"), branch)

    def assertNothingPushed(self):
        self.assertEqual((self.sandbox.prs(), [b for b in self.branches() if b.startswith("auto-improve/")]), ([], []))


class NamedBranchTests(TargetTestCase):
    def test_given_a_name_that_is_not_a_branch_when_rebased_onto_it_then_it_is_refused_before_any_fetch(self):
        sha = self.fix_of()
        refused = [(name, f"improve: {name} is not a branch name") for name in ("*", "a:b", "main~3", "HEAD")]
        refused += [("-x", "unknown argument: -x")]
        for name, line in refused:
            with self.subTest(name):
                logger, log = install_git_call_logger(self.sandbox)
                log.unlink(missing_ok=True)

                result = self.improve("fix", "1", "--rebase", name, **logger)

                self.assertIn(line, result.stderr, result.stdout)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertFalse([call["argv"] for call in read_json_lines(log) if "fetch" in call["argv"]])
        extra = self.improve("fix", "1", "--rebase", "main", "now")
        self.assertIn("unknown argument: now", extra.stderr)
        self.assertEqual((extra.returncode, self.quarantine()), (2, sha))

    def test_given_a_branch_the_origin_lacks_when_rebased_onto_it_then_the_fix_stays(self):
        sha = self.fix_of()
        before = self.items()

        result = self.onto("nope", code=1)

        output = result.stdout + result.stderr
        self.assertIn("#1: could not fetch nope from origin: ", output)
        self.assertIn("couldn't find remote ref", output)
        self.assertEqual((self.quarantine(), self.items()), (sha, before))

    def test_given_a_branch_when_rebased_onto_it_then_only_it_is_fetched_and_it_is_stored_as_the_target(self):
        self.fix_of()
        diff = self.shown_change()
        tip = self.release()
        self.push_to("other", {"OTHER.md": "other\n"})
        logger, log = install_git_call_logger(self.sandbox)

        environment = self.sandbox.env  # The logging git stays installed, so every later command needs its log.
        self.sandbox.env = lambda **extra: environment(**{**logger, **extra})

        result = self.improve("fix", "1", "--rebase", TARGET)

        self.assertSaid(result, f"rebased the fix for #1 onto origin/{TARGET}; run improve show 1", 0)
        fetches = [call["argv"] for call in read_json_lines(log) if "fetch" in call["argv"]]
        self.assertEqual([argv[argv.index("fetch") + 1:] for argv in fetches],
                         [["--quiet", "--no-recurse-submodules", "origin",
                           f"+refs/heads/{TARGET}:refs/remotes/origin/{TARGET}"]])
        head = self.quarantine()
        self.assertEqual((self.parent(head), self.target()), (tip, {"branch": TARGET, "base": tip}))
        item = self.only_listed_item()
        self.assertEqual((item["state"], item["reason"]), ("waiting", "ready-to-ship"))
        self.assertBaseLine(f"base: up to date with origin/{TARGET}, as last fetched")
        self.assertEqual(self.shown_change(), diff)

        # Without a branch the target stays and `base` is renewed; the default branch's name removes it.
        self.assertSaid(self.onto(), f"the fix for #1 is up to date with origin/{TARGET}", 0)
        moved = self.release({"LATER.md": "later\n"}, start=TARGET)
        self.in_repo("fetch", "-q", "origin")
        self.assertBaseLine(BEHIND.format("1 commit").replace("origin/main", f"origin/{TARGET}"))
        self.assertEqual(self.shown_change(), diff)
        self.onto()
        self.assertEqual((self.parent(self.quarantine()), self.target()), (moved, {"branch": TARGET, "base": moved}))
        self.assertSaid(self.onto("main"), "rebased the fix for #1 onto origin/main; run improve show 1", 0)
        self.assertEqual((self.parent(self.quarantine()), self.target()), (self.origin("main"), None))
        self.assertEqual(self.shown_change(), diff)

    def test_given_a_fix_without_a_target_when_rebased_onto_the_default_branch_then_no_target_is_stored(self):
        sha = self.fix_of()

        self.assertSaid(self.onto("main"), "the fix for #1 is up to date with origin/main", 0)

        self.assertEqual((self.quarantine(), self.target()), (sha, None))

    def test_given_an_open_pull_request_when_rebased_onto_a_branch_then_the_refusal_names_it(self):
        self.on_target()
        self.ship()
        self.assertPullRequestOpen()

        result = self.improve("fix", "1", "--rebase", TARGET)

        self.assertIn("improve: #1 has an open pull request; close it and run improve ship, then improve fix 1 "
                      f"and improve fix 1 --rebase {TARGET}", result.stderr, result.stdout)
        self.assertEqual(result.returncode, 2)
        # Closed unmerged, the change and with it the target go.
        self.sandbox.settle_pr(URL, "CLOSED")
        self.ship()
        self.assertEqual((self.item(1)["state"], (self.item(1).get("change") or {}).get("target")), ("open", None))

    def test_given_a_target_name_with_a_bidirectional_control_then_it_is_printed_without_it(self):
        name = "rel\u202ex"
        self.fix_of()
        self.push_to(name, {"RELEASE.md": "release only\n"})

        outputs = [self.onto(name).stdout, "\n".join(self.show())]
        result = self.ship()
        self.assertOpenedOnTarget(result, name, "relx")

        for output in (*outputs, result.stdout + result.stderr):
            self.assertNotIn("\u202e", output)
        self.assertIn("rebased the fix for #1 onto origin/relx;", outputs[0])
        self.assertIn("base: up to date with origin/relx, as last fetched", outputs[1].splitlines())


class TargetReaderTests(TargetTestCase):
    def test_given_a_target_with_ci_and_private_commits_of_its_own_then_they_block_nothing(self):
        self.fix_of()
        tip = self.release({**WORKFLOW, **PRIVATE})
        self.onto(TARGET)

        item = self.only_listed_item()

        self.assertEqual((item["state"], item["reason"]), ("waiting", "ready-to-ship"))
        self.assertFalse([line for line in self.shown_change() if "hunter2" in line or "on: push" in line])
        self.assertOpenedOnTarget(self.ship())
        self.assertEqual(self.parent(self.pushed()), tip)

    def test_given_private_text_in_the_fix_and_a_target_when_shipped_then_it_is_blocked(self):
        self.on_target({**SKILL_CHANGE, **PRIVATE})
        self.assertEqual(self.target()["branch"], TARGET)

        self.assertEqual(self.only_listed_item()["state"], "blocked")
        self.ship()

        self.assertNothingPushed()

    def test_given_a_target_when_instructed_then_the_run_starts_from_it(self):
        tip = self.on_target()

        result = self.fix(INSTRUCTION, branch=REVISED)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        run = self.only_fix_run(result)
        self.assertNotGiven(run, "+release only")
        head = self.committed(REVISED)
        self.assertEqual(self.parent(head), tip)
        self.assertEqual((self.item(1)["change"]["head"], self.target()), (head, {"branch": TARGET, "base": tip}))

    def test_given_a_conflict_with_a_branch_then_only_a_kept_fix_takes_the_new_target(self):
        sha = self.fix_of(FIX)
        tip = self.release(UPSTREAM)
        conflict = f"the fix for #1 conflicts with origin/{TARGET} in docs/guide.md, skills/example/SKILL.md"

        refused = self.fix("--rebase", TARGET, typed="n\n")

        self.assertIn(conflict, refused.stdout.splitlines(), refused.stdout + refused.stderr)
        self.assertEqual((self.quarantine(), self.target(), self.fix_runs()), (sha, None, []))

        result = self.fix("--rebase", TARGET, branch=REVISED, files=REDONE)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        run = self.only_fix_run(result)
        self.assertGiven(run, INSTRUCTION)
        self.assertGiven(run, "+First line, fixed.")
        head = self.committed(REVISED)
        self.assertEqual((self.parent(head), self.target()), (tip, {"branch": TARGET, "base": tip}))


class TargetShipTests(TargetTestCase):
    def assertPushAdds(self, tip, pushed, shown):
        """Over the target, the push holds the shown diff and the plugin's next version, and nothing else."""
        manifests = ["plugin.json", ".claude-plugin/plugin.json"]
        self.assertEqual(self.in_origin("diff", "--name-only", tip, pushed).split(), sorted([*SKILL_CHANGE, *manifests]))
        others = [f":(exclude){manifest}" for manifest in manifests]
        self.assertEqual(changed_lines(self.in_origin("diff", tip, pushed, "--", *others)), shown)
        for manifest in manifests:
            self.assertEqual(changed_lines(self.in_origin("diff", tip, pushed, "--", manifest)),
                             ['-  "version": "1.2.3",', '+  "version": "1.2.4",'])

    def test_given_a_target_that_left_main_before_the_fix_did_when_shipped_then_the_shown_diff_is_pushed(self):
        tip = self.release()
        self.move_main({"MAINONLY.md": "main only\n"}, fetch=True)
        fixtures.git(self.sandbox, self.clone, "fetch", "-q", "origin")
        self.fix_of()
        diff = self.shown_change()

        self.onto(TARGET)

        self.assertEqual(self.shown_change(), diff)
        self.assertOpenedOnTarget(self.ship())
        pushed = self.pushed()
        self.assertEqual(self.in_origin("rev-list", "--parents", f"{tip}..{pushed}").split(), [pushed, tip])
        self.assertPushAdds(tip, pushed, diff)

    def test_given_a_fix_not_built_on_the_stored_base_when_shipped_then_nothing_the_diff_lacks_is_reversed(self):
        self.fix_of()
        tip = self.release()
        self.in_repo("fetch", "-q", "origin")
        self.edit_item(1, change={**self.item(1)["change"], "target": {"branch": TARGET, "base": tip}})
        diff = self.shown_change()
        self.assertNotIn("-release only", diff)

        self.assertOpenedOnTarget(self.ship())

        self.assertPushAdds(tip, self.pushed(), diff)

    def test_given_a_newer_version_on_the_target_when_shipped_then_the_fix_takes_the_next_one(self):
        self.fix_of(BUMPED)
        self.release(manifests_with("1.5.0"))
        self.onto(TARGET)
        self.release(manifests_with("1.6.0"), start=TARGET)

        self.assertOpenedOnTarget(self.ship())

        for manifest in ("plugin.json", ".claude-plugin/plugin.json"):
            self.assertIn('"version": "1.6.1"', self.in_origin("show", f"{self.pushed()}:{manifest}"))

    def test_given_an_origin_off_github_when_shipped_then_the_line_names_the_branch_to_merge_into(self):
        self.on_target()
        fixtures.git(self.sandbox, self.repo, "remote", "set-url", "origin",
                     str(fixtures.bare_path(self.sandbox, PLUGIN)))

        result = self.ship()

        self.assertRegex(result.stdout, rf"pushed to origin as \S+; merge it into {TARGET} there", result.stderr)
        self.assertEqual(result.returncode, 0)

    def test_given_a_merged_pull_request_into_a_target_when_shipped_then_the_marketplace_is_not_moved(self):
        self.on_target(BUMPED)
        self.ship()
        pinned = self.pinned_sha()
        self.merge_on_host()

        result = self.ship()

        self.assertLineStarts(result, f"merged {URL}; its target is {TARGET}, not main, so the marketplace isn't moved",
                              code=0)
        self.assertEqual(self.pinned_sha(), pinned)
        self.assertEqual((self.standing()[:2], self.quarantine()), (("done", "shipped"), None))


class ChangedTargetTests(TargetTestCase):
    def test_given_a_target_deleted_on_the_origin_then_rebase_changes_nothing_and_ship_pushes_nothing(self):
        self.on_target()
        self.only_listed_item()  # The rebased fix's check is due at the next load.
        sha, before = self.quarantine(), self.items()
        self.in_origin("update-ref", "-d", f"refs/heads/{TARGET}")
        self.assertTrue(self.in_repo("rev-parse", f"origin/{TARGET}"))  # The stale ref is still there.

        rebased = self.onto(code=1)
        self.assertIn(f"#1: could not fetch {TARGET} from origin: ", rebased.stdout + rebased.stderr)
        self.assertEqual((self.quarantine(), self.items()), (sha, before))

        result = self.ship()

        self.assertLineStarts(result, f"failed: could not fetch {TARGET} from origin: ")
        self.assertIn("; to use another branch, run improve fix 1 --rebase <branch>", result.stdout)
        self.assertNothingPushed()
        self.assertEqual(self.branches(), ["main"])

    def withdrawn(self):
        """A fix on a target whose commit is then replaced on the origin. Return both commits."""
        self.fix_of()
        old = self.release({"WITHDRAWN.md": "withdrawn\n"}, message="Withdrawn plan")
        self.onto(TARGET)
        new = self.release({"REPLACED.md": "replaced\n"}, message="Replacement")
        return old, new

    def assertWithoutWithdrawn(self, head, tip, paths):
        self.assertEqual(paths("rev-list", "--parents", f"{tip}..{head}").split(), [head, tip])
        self.assertNotIn("WITHDRAWN.md", paths("ls-tree", "-r", "--name-only", head))

    def test_given_a_target_rewritten_on_the_origin_when_shipped_then_nothing_withdrawn_is_published(self):
        _, new = self.withdrawn()

        self.assertOpenedOnTarget(self.ship())

        self.assertWithoutWithdrawn(self.pushed(), new, self.in_origin)
        body = value_of(self.gh()[-1], "--body")
        self.assertIn(MESSAGE, body)
        self.assertNotIn("Withdrawn plan", body)

    def test_given_a_target_rewritten_on_the_origin_when_rebased_then_the_fix_drops_what_was_withdrawn(self):
        _, new = self.withdrawn()

        self.onto()

        self.assertWithoutWithdrawn(self.quarantine(), new, self.in_repo)
        self.assertEqual(self.target(), {"branch": TARGET, "base": new})


if __name__ == "__main__":
    import unittest
    unittest.main()
