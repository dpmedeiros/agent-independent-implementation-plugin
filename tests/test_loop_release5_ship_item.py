"""Release 5, Part B: `improve ship <id>` (rules N4 and N5, its exact texts, and rows R5-B1 to R5-B4 and the `ship 7`
halves of R5-B8 and R5-B9 of docs/design/improvement-loop-release-5.md). N5's rule for a published.json entry is the one
docs/design/improvement-loop-release-8.md gives ("Only the shown commit", R8-2). Everything is observed through the
`improve` command, on a pseudo-terminal where it asks.
"""

import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, REAL_GIT, Sandbox, patched_command, write_executable  # noqa: E402
from terminal import WaitingCommand, run_on_terminal  # noqa: E402
import test_loop_acceptance as acceptance  # noqa: E402
import test_loop_folders_acceptance as folder_tests  # noqa: E402

BRANCH, PLUGIN = acceptance.BRANCH, acceptance.PLUGIN
KEY = f"{PLUGIN}/{BRANCH}"
LOOP_NAME = "independent-implementation"
SECONDS = 180

# A fix the user merges: without the OK, ship opens its pull request and leaves it.
SCRIPT_FIX = {"scripts/x.sh": "#!/bin/sh\necho fixed\n"}
CODE_FIX = {"app.py": "VALUE = 1\n"}
LATER = {"later.py": "LATER = 1\n"}
LOOP_FIX = {"loop/x.py": "VALUE = 1\n"}

CANCELLED = "Cancelled; nothing was shipped."
AFTER_SAVE = ("Then merge or close the earlier one's pull request on GitHub, if there is one, and run improve ship. It "
              "won't ship this version unless the earlier push failed or was cut off, and if you closed the pull "
              "request, it deletes the loop's copy of this version.")


def question(number, sha):
    return (f"Ship #{number} at {sha}? Ship tests it in a sandbox, pushes it unless origin has it, opens its pull "
            "request and merges it if its checks have passed, and may also merge it when no check appears. A pull "
            "request it opens now merges at once if GitHub doesn't let gh's login read its checks. [y/N]")


def github_only_question(number, sha):
    return (f"#{number} changes the improvement loop's own files, which merge only on GitHub. Ship #{number} at {sha}? "
            "Ship tests it in a sandbox, pushes it unless origin has it, and opens its pull request. [y/N]")


def open_question(number, sha, url):
    return (f"Ship #{number} at {sha}? Its pull request is {url}. If it is still open, ship merges it if its checks "
            "have passed, and may also merge it when no check appears. [y/N]")


def open_github_only_question(number, sha, url):
    return (f"#{number} changes the improvement loop's own files, which merge only on GitHub. Ship #{number} at {sha}? "
            f"Its pull request is {url}; ship leaves it for you to merge there. [y/N]")


def push_question(number, sha):
    return f"Ship #{number} at {sha}? Ship tests it in a sandbox and pushes it to origin. [y/N]"


def flat(text):
    """The text with its line breaks and indentation folded, since a build may rewrap it."""
    return " ".join(text.split())


class ShipItemTestCase(acceptance.LoopCommandTestCase):
    """A widget-plugin world with one ready fix, listed as an item. The sandbox's path holds a space."""

    build_world = acceptance.ImproveTestCase.build_world
    improve = acceptance.ImproveTestCase.improve

    def new_sandbox(self):
        directory = tempfile.TemporaryDirectory(prefix="ship item ")
        self.addCleanup(directory.cleanup)
        sandbox = Sandbox(directory.name)
        sandbox.install_tools()
        return sandbox

    def world(self, fix=None, main=None, message="Improve the guidance"):
        self.sandbox = self.new_sandbox()
        self.repo, self.marketplace = self.build_world(self.sandbox, extra_files=main)
        self.clone = acceptance.clone_of(self.sandbox)
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, fix or SCRIPT_FIX, message)
        self.assertSucceeded(self.improve())
        self.number = self.stored_item_of(BRANCH)["id"]

    # Running the command

    def command(self, *arguments):
        return [sys.executable, str(PLUGIN_ROOT / acceptance.IMPROVE), *arguments]

    def ship_item(self, typed="y\n", number=None, command=None, **env):
        """Run `improve ship <id>` at a terminal with the answer waiting."""
        command = command or self.command("ship", str(self.number if number is None else number))
        return run_on_terminal(command, self.sandbox.env(**env), self.sandbox.root, typed, timeout=SECONDS)

    def waiting_ship(self):
        """Start `improve ship <id>` and return once it has asked."""
        waiting = WaitingCommand(self.command("ship", str(self.number)), self.sandbox.env(), self.sandbox.root)
        self.addCleanup(waiting.close)
        self.assertTrue(waiting.wait_for("[y/N]"), waiting.shown())
        return waiting

    def plain_ship(self, code=0, **env):
        result = self.improve("ship", **env)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    # What there is

    def head(self):
        return fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH)

    def entry(self):
        return fixtures.read_published(self.sandbox).get(KEY)

    def write_entry(self, **fields):
        """Replace published.json with one entry of the fix's branch; a field given as None is left out."""
        entry = {"repo": str(self.repo), "branch": BRANCH, **fields}
        path = fixtures.published_file(self.sandbox)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({KEY: {k: v for k, v in entry.items() if v is not None}}), encoding="utf-8")

    def set_pull_request(self, **fields):
        prs = self.sandbox.prs()
        prs[-1].update(fields)
        self.sandbox.gh_log.with_suffix(".prs.json").write_text(json.dumps(prs), encoding="utf-8")

    def add_later_commit(self):
        return fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, LATER)

    def origin_refs(self):
        return [fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, name), "for-each-ref")
                for name in (PLUGIN, fixtures.MARKETPLACE_NAME)]

    def gh(self, command):
        return acceptance.calls_named(self.sandbox.gh_calls(), command)

    def checks_reads(self):
        return [call for call in self.gh("pr view") if any("statusCheckRollup" in word for word in call["argv"])]

    def url(self):
        return self.sandbox.prs()[-1]["url"]

    def outward(self):
        """Everything a ship that does nothing must leave as it was."""
        return (self.origin_refs(), self.sandbox.prs(), len(self.gh("pr create")), len(self.gh("pr merge")),
                self.head(), self.entry())

    # Assertions

    def assertAsked(self, result, text):
        self.assertIn(flat(text), flat(result.stdout), result.stdout + result.stderr)
        self.assertEqual(result.stdout.count("[y/N]"), 1, result.stdout)

    def assertLine(self, result, line, code):
        shown = result.stdout + result.stderr
        self.assertEqual(result.returncode, code, shown)
        self.assertIn(line, shown.splitlines(), shown)
        self.assertNotIn("Traceback", shown)

    def assertMergedAt(self, sha):
        merges = self.gh("pr merge")
        self.assertEqual(len(merges), 1, self.sandbox.gh_calls())
        # Every gh call of the loop also carries `--repo <origin>`, which `without_repo_flag` drops.
        self.assertEqual(acceptance.without_repo_flag(merges[0]["argv"]),
                         ["pr", "merge", self.url(), "--squash", "--match-head-commit", sha])
        self.assertTrue(self.checks_reads(), "merged without N6's read")

    def assertShipped(self):
        item = self.stored_items()[self.number]
        self.assertEqual((item["state"], item["reason"]), ("done", "shipped"))


class RefusalTests(ShipItemTestCase):
    """N4, R5-B1: refusals before the question, each with exit 2, no gh call and nothing pushed."""

    def assertRefusedBeforeAsking(self, line, number=None, starts=False):
        before = (self.origin_refs(), len(self.sandbox.gh_calls()))
        result = self.ship_item(number=number)
        shown = result.stdout + result.stderr
        self.assertEqual(result.returncode, 2, shown)
        if starts:
            self.assertTrue(any(each.startswith(line) and len(each) > len(line) for each in shown.splitlines()), shown)
        else:
            self.assertIn(line, shown.splitlines(), shown)
        self.assertNotIn("Traceback", shown)
        self.assertNotIn("[y/N]", shown)
        self.assertEqual((self.origin_refs(), len(self.sandbox.gh_calls())), before)

    def test_given_no_terminal_when_shipping_an_item_then_it_says_to_run_it_in_one(self):  # R5-B1
        self.world()
        before = self.origin_refs()

        result = self.improve("ship", str(self.number))

        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(f"run improve ship {self.number} in your own terminal; it asks first", result.stderr)
        self.assertEqual((self.sandbox.gh_calls(), self.origin_refs()), ([], before))

    def test_given_an_agent_session_when_shipping_an_item_then_it_refuses(self):  # R5-B1
        self.world()
        before = self.origin_refs()

        result = self.ship_item(CLAUDECODE="1")

        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("agent sessions must not push", result.stderr)
        self.assertNotIn("[y/N]", result.stdout)
        self.assertEqual((self.sandbox.gh_calls(), self.origin_refs()), ([], before))

    def test_given_a_broken_test_sandbox_when_shipping_an_item_then_it_refuses_as_ship_does(self):  # R5-B1, N4
        self.world()
        for tool in ("bwrap", "sandbox-exec"):
            write_executable(self.sandbox.bin / tool, "#!/bin/sh\necho 'no namespaces' >&2\nexit 1\n")
        plain = self.improve("ship")
        self.assertEqual(plain.returncode, 2, plain.stdout + plain.stderr)

        self.assertRefusedBeforeAsking(plain.stderr.splitlines()[0])

    def test_given_no_such_item_when_shipped_then_it_says_so(self):  # R5-B1
        self.world()
        self.assertRefusedBeforeAsking("improve: no item 99", number=99)

    def test_given_a_dismissed_item_when_shipped_then_it_says_so(self):  # R5-B1
        self.world()
        self.assertSucceeded(self.improve("dismiss", str(self.number)))
        self.assertRefusedBeforeAsking(f"#{self.number} is dismissed")

    def test_given_a_done_item_when_shipped_then_it_says_so(self):  # R5-B1
        self.world(fix=acceptance.manifests_and_guide("1.2.4"))
        self.plain_ship()
        self.assertShipped()
        self.assertRefusedBeforeAsking(f"#{self.number} is done")

    def test_given_a_finding_without_a_fix_when_shipped_then_it_names_improve_fix(self):  # R5-B1
        self.world()
        finding = acceptance.seed_finding(self.sandbox)
        self.assertRefusedBeforeAsking(f"#{finding} has no fix to ship; run improve fix {finding}", number=finding)

    def test_given_a_repo_no_longer_added_when_shipped_then_it_says_so(self):  # R5-B1
        self.world()
        self.sandbox.write_config([], self.marketplace)
        self.assertRefusedBeforeAsking(f"#{self.number} isn't in a repo you added")

    def test_given_a_diff_with_a_missing_object_when_shipped_then_nothing_is_asked(self):  # R5-B1
        self.world(fix=CODE_FIX)
        blob = fixtures.git(self.sandbox, self.repo, "rev-parse", f"{self.head()}:app.py").strip()
        loose = self.repo / ".git" / "objects" / blob[:2] / blob[2:]
        self.assertTrue(loose.is_file(), "the fixture needs a loose object")
        loose.unlink()

        self.assertRefusedBeforeAsking(f"#{self.number}: the change can't be read: ", starts=True)

    def test_given_a_diff_past_the_read_limit_when_shipped_then_nothing_is_asked(self):  # R5-B1
        self.world(fix={"big.txt": "a line of the fix\n" * 20_000})
        command = patched_command({"loop.common.OUTPUT_LIMIT": 100_000}, acceptance.IMPROVE, "ship", str(self.number))
        before = (self.origin_refs(), self.sandbox.gh_calls())

        result = self.ship_item(command=command)

        shown = result.stdout + result.stderr
        self.assertEqual(result.returncode, 2, shown)
        self.assertIn(f"#{self.number}: the change can't be read: ", shown)
        self.assertNotIn("[y/N]", shown)
        self.assertNotIn("a line of the fix", shown)
        self.assertEqual((self.origin_refs(), self.sandbox.gh_calls()), before)


class FolderRefusalTests(folder_tests.FolderTestCase):
    def test_given_a_folders_fix_when_shipped_then_it_names_improve_apply(self):  # R5-B1
        self.build_world(self.sandbox)
        self.prepare({"notes.md": "Better notes.\n"})
        command = [sys.executable, str(PLUGIN_ROOT / acceptance.IMPROVE), "ship", "1"]

        result = run_on_terminal(command, self.sandbox.env(), self.sandbox.root, "y\n", timeout=SECONDS)

        shown = result.stdout + result.stderr
        self.assertEqual(result.returncode, 2, shown)
        self.assertIn("#1 is a folder's fix; run improve apply 1", shown.splitlines(), shown)
        self.assertNotIn("[y/N]", shown)
        self.assertEqual(self.sandbox.gh_calls(), [])


class QuestionTests(ShipItemTestCase):
    def test_given_a_script_fix_when_not_answered_y_then_the_item_is_shown_and_nothing_changes(self):  # R5-B2
        self.world()
        shown = self.improve("show", str(self.number))
        self.assertSucceeded(shown)
        for answer in ("n\n", "\n", "no\n"):
            with self.subTest(answer=answer):
                before = (self.outward(), self.stored_items())

                result = self.ship_item(typed=answer)

                self.assertLine(result, CANCELLED, 1)
                self.assertAsked(result, question(self.number, self.head()[:12]))
                # The item as `improve show` prints it, diff included, before the question.
                self.assertIn(shown.stdout, result.stdout)
                self.assertIn("+echo fixed", result.stdout)
                self.assertLess(result.stdout.index("+echo fixed"), result.stdout.index("[y/N]"))
                self.assertEqual((self.outward(), self.stored_items()), before)

    def test_given_a_script_fix_when_answered_y_then_it_is_pushed_merged_at_that_commit_and_done(self):  # R5-B2
        self.world()
        sha = self.head()[:12]

        result = self.ship_item()

        self.assertSucceeded(result)
        self.assertAsked(result, question(self.number, sha))
        self.assertEqual(len(self.gh("pr create")), 1)
        pushed = self.sandbox.prs()[-1]["headRefOid"]
        self.assertIsNotNone(pushed)
        self.assertMergedAt(pushed)
        self.assertShipped()

    def test_given_two_ready_fixes_when_one_is_shipped_then_the_other_is_left(self):  # N4
        self.world()
        other = "auto-improve/other-fix"
        fixtures.create_branch(self.sandbox, self.clone, other, CODE_FIX, "Another fix")
        self.assertSucceeded(self.improve())

        self.assertSucceeded(self.ship_item())

        self.assertEqual(len(self.gh("pr create")), 1)
        self.assertNotIn(other, self.origin_refs()[0])
        self.assertNotIn(f"{PLUGIN}/{other}", fixtures.read_published(self.sandbox))
        self.assertEqual(self.stored_item_of(other)["state"], "waiting")

    def test_given_a_held_run_lock_when_answered_y_then_it_exits_3_and_ships_nothing(self):  # N4
        self.world()
        before = self.outward()
        with acceptance.held_worker_lock(self.sandbox, acceptance.lock_content("ship", "user")):
            result = self.ship_item()

        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertAsked(result, question(self.number, self.head()[:12]))
        self.assertEqual(self.outward(), before)

    def test_given_the_ref_moves_after_the_question_when_answered_y_then_nothing_is_shipped(self):  # R5-B3
        self.world()
        shown = self.head()
        waiting = self.waiting_ship()
        later = self.add_later_commit()
        self.assertNotEqual(shown, later)
        before = self.origin_refs()

        result = waiting.answer("y\n", timeout=SECONDS)

        self.assertLine(result, f"#{self.number} changed since it was shown; nothing was shipped", 1)
        self.assertEqual((self.origin_refs(), self.gh("pr create"), self.gh("pr merge")), (before, [], []))

    def test_given_a_dismissal_after_the_question_when_answered_y_then_nothing_is_shipped(self):  # N4
        self.world()
        before = self.origin_refs()
        waiting = self.waiting_ship()
        self.assertSucceeded(self.improve("dismiss", str(self.number)))

        result = waiting.answer("y\n", timeout=SECONDS)

        self.assertLine(result, f"#{self.number} changed since it was shown; nothing was shipped", 1)
        self.assertEqual((self.origin_refs(), self.gh("pr create"), self.gh("pr merge")), (before, [], []))

    def test_given_no_gh_login_when_asked_then_it_asks_to_push_only_and_pushes(self):  # N4, push path
        self.world()
        sha = self.head()[:12]

        result = self.ship_item(STUB_GH_LOGIN="none")

        self.assertSucceeded(result)
        self.assertAsked(result, push_question(self.number, sha))
        self.assertIn("pushed to origin; no gh login, so open the pull request there; ship ran 1 test", result.stdout)
        self.assertIn(BRANCH, self.origin_refs()[0])
        self.assertEqual((self.gh("pr create"), self.gh("pr merge")), ([], []))


class LoginDuringTheQuestionTests(ShipItemTestCase):
    def test_given_gh_signs_in_while_it_asks_when_answered_y_then_it_only_pushes(self):  # what the question said
        self.world(fix=CODE_FIX)
        sha = self.head()[:12]
        signed_in = self.sandbox.root / "gh-signed-in"
        words = shlex.join([sys.executable, str(PLUGIN_ROOT / "tests/loop_acceptance_support/stub_gh.py")])
        write_executable(self.sandbox.bin / "gh", f'#!/bin/sh\n[ -e {shlex.quote(str(signed_in))} ] || '
                                                  f'export STUB_GH_LOGIN=none\nexec {words} "$@"\n')
        waiting = self.waiting_ship()
        self.assertIn(flat(push_question(self.number, sha)), flat(waiting.shown()))

        signed_in.touch()
        result = waiting.answer("y\n", timeout=SECONDS)

        self.assertSucceeded(result)
        self.assertIn(BRANCH, self.origin_refs()[0])
        self.assertEqual((self.gh("pr create"), self.gh("pr merge")), ([], []), result.stdout + result.stderr)


class LoopFilesTests(ShipItemTestCase):
    """N5, R5-B3: a fix of the loop's own files gets a pull request and never a merge."""

    def loop_world(self):
        self.world(main=fixtures.manifests(LOOP_NAME, "1.2.3"), fix=LOOP_FIX)

    def assertOpenedAndNotMerged(self, result):
        self.assertSucceeded(result)
        self.assertEqual((len(self.gh("pr create")), self.gh("pr merge")), (1, []), result.stdout + result.stderr)
        self.assertEqual(self.sandbox.prs()[-1]["state"], "OPEN")
        self.assertIn(self.url(), result.stdout)
        self.assertIsNotNone(self.entry())

    def test_given_a_loop_file_fix_when_answered_y_then_the_pull_request_opens_and_stays_open(self):  # R5-B3
        self.loop_world()
        sha = self.head()[:12]

        result = self.ship_item()

        self.assertAsked(result, github_only_question(self.number, sha))
        self.assertOpenedAndNotMerged(result)

        # The next `ship <id>` finds the pull request open, and says it leaves it.
        again = self.ship_item()

        self.assertSucceeded(again)
        self.assertAsked(again, open_github_only_question(self.number, sha, self.url()))
        self.assertEqual(self.gh("pr merge"), [])

    def test_given_a_stored_check_that_says_otherwise_when_shipped_then_the_commit_decides(self):  # R5-B3
        self.loop_world()
        path = self.sandbox.state / "state.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        check = document["items"][str(self.number)]["change"]["check"]
        self.assertTrue(check["github_only"])
        check["github_only"] = False
        path.write_text(json.dumps(document), encoding="utf-8")

        result = self.ship_item()

        self.assertAsked(result, github_only_question(self.number, self.head()[:12]))
        self.assertOpenedAndNotMerged(result)

    def test_given_an_open_entry_whose_pushed_commit_is_missing_when_shipped_then_it_is_not_merged(self):  # R5-B3
        self.world(fix=CODE_FIX)
        self.plain_ship()
        self.write_entry(**{**self.entry(), "pushed_sha": "f" * 40})

        result = self.ship_item()

        self.assertAsked(result, open_github_only_question(self.number, self.head()[:12], self.url()))
        self.assertEqual(self.gh("pr merge"), [], result.stdout + result.stderr)
        self.assertEqual(self.sandbox.prs()[-1]["state"], "OPEN")


class OpenPullRequestTests(ShipItemTestCase):
    def test_given_a_pull_request_an_earlier_ship_opened_when_answered_y_then_it_merges_at_pushed_sha(self):  # R5-B4
        self.world()
        self.plain_ship()
        self.assertEqual((len(self.gh("pr create")), self.gh("pr merge")), (1, []))
        pushed, sha = self.entry()["pushed_sha"], self.head()[:12]

        result = self.ship_item()

        self.assertSucceeded(result)
        self.assertAsked(result, open_question(self.number, sha, self.url()))
        asked = flat(result.stdout)[flat(result.stdout).index(f"Ship #{self.number} at "):]
        for words in ("tests it", "pushes it"):
            self.assertNotIn(words, asked[:asked.index("[y/N]")])
        self.assertEqual(len(self.gh("pr create")), 1)
        self.assertMergedAt(pushed)
        self.assertShipped()


class ShownCommitTests(ShipItemTestCase):
    """R8-2 in place of N5's sentence: an entry of the fix's branch needs the shown commit as its `imported_sha`."""

    def save_line(self, sha):
        ref = fixtures.quarantine_ref(PLUGIN, BRANCH)
        return (f"#{self.number}: nothing was shipped: an earlier ship may have pushed another version of this fix. "
                f"Save this one first: git -C {shlex.quote(str(self.repo))} branch fix-{self.number}-{sha[:12]} "
                f"{shlex.quote(ref)}")

    def assertOnlyShownRefused(self, shown, **env):
        """`ship <id>` answered `y` prints the two lines, exits 1 and does nothing outward."""
        before = self.outward()

        result = self.ship_item(**env)

        self.assertLine(result, self.save_line(shown), 1)
        self.assertLine(result, AFTER_SAVE, 1)
        self.assertEqual(self.outward(), before)
        return result

    def open_then_move(self):
        self.world(fix=CODE_FIX)
        self.plain_ship()
        self.assertEqual(self.sandbox.prs()[-1]["state"], "OPEN")
        later = self.add_later_commit()
        self.assertSucceeded(self.improve())
        return later

    def test_given_an_open_pull_request_of_an_earlier_version_when_shipped_then_it_is_refused(self):  # R5-B4, R8-2
        later = self.open_then_move()
        self.assertOnlyShownRefused(later)

    def test_given_an_entry_without_imported_sha_when_shipped_then_it_is_refused(self):  # R8-2
        self.world(fix=CODE_FIX)
        self.plain_ship()
        self.write_entry(**{**self.entry(), "imported_sha": None})
        self.assertOnlyShownRefused(self.head())

    def test_given_an_earlier_versions_merged_pull_request_when_shipped_then_nothing_is_pinned_or_deleted(self):
        # R8-2: the earlier version merged on GitHub.
        later = self.open_then_move()
        pushed = self.entry()["pushed_sha"]
        fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, PLUGIN), "update-ref", "refs/heads/main", pushed)
        self.set_pull_request(state="MERGED", mergeCommit=pushed)
        self.assertOnlyShownRefused(later)

    def test_given_an_entry_without_a_pull_request_after_the_ref_moved_when_shipped_then_none_is_opened(self):  # R8-2
        self.world(fix=CODE_FIX)
        self.plain_ship(code=1, STUB_GH_FAIL_ON="pr create")
        self.assertEqual(self.sandbox.prs(), [])
        self.assertIsNotNone(self.entry())
        later = self.add_later_commit()
        self.assertSucceeded(self.improve())

        self.assertOnlyShownRefused(later)

    def test_given_a_pending_unpushed_entry_of_the_shown_commit_when_shipped_then_it_ships(self):  # R8-2
        self.world(fix=CODE_FIX)
        sha = self.head()
        self.write_entry(pushed_sha=sha, imported_sha=sha, pending=True)

        result = self.ship_item()

        self.assertSucceeded(result)
        self.assertEqual(len(self.gh("pr create")), 1, result.stdout + result.stderr)
        self.assertMergedAt(self.sandbox.prs()[-1]["headRefOid"])
        self.assertShipped()

    def test_given_a_pending_unpushed_entry_of_another_commit_when_shipped_then_it_is_refused(self):  # R8-2
        paths = (("pull request", {}, {}), ("push", {"push_only": True}, {"STUB_GH_LOGIN": "none"}))
        for path, fields, env in paths:
            with self.subTest(path=path):
                self.world(fix=CODE_FIX)
                earlier = self.head()
                later = self.add_later_commit()
                self.assertSucceeded(self.improve())
                self.write_entry(pushed_sha=earlier, imported_sha=earlier, pending=True, **fields)

                self.assertOnlyShownRefused(later, **env)

    def test_given_the_printed_save_command_when_run_then_the_later_commit_outlives_the_cleanup(self):  # R8-2
        later = self.open_then_move()
        self.assertIn(" ", str(self.repo))
        result = self.assertOnlyShownRefused(later)
        line = next(each for each in (result.stdout + result.stderr).splitlines() if "Save this one first: " in each)
        command = line.split("Save this one first: ", 1)[1]
        saved = f"refs/heads/fix-{self.number}-{later[:12]}"

        # When the user saves it, closes the pull request and ships
        save = subprocess.run(command, shell=True, env=self.sandbox.env(), cwd=self.sandbox.root, capture_output=True,
                              text=True, timeout=60, check=False)
        self.assertEqual(save.returncode, 0, command + "\n" + save.stderr)
        self.assertEqual(fixtures.ref_sha(self.sandbox, self.repo, saved), later)
        self.set_pull_request(state="CLOSED")
        self.plain_ship()

        # Then the loop's copy is gone and the saved branch still holds the later commit.
        self.assertIsNone(self.head())
        self.assertEqual(fixtures.ref_sha(self.sandbox, self.repo, saved), later)


class DismissalTests(ShipItemTestCase):
    def test_given_an_open_pull_request_of_a_dismissed_item_when_shipped_then_it_refuses(self):  # R5-B8
        self.world(fix=CODE_FIX)
        self.plain_ship()
        self.assertEqual(self.sandbox.prs()[-1]["state"], "OPEN")
        self.assertSucceeded(self.improve("dismiss", str(self.number)))
        before = (self.origin_refs(), self.sandbox.gh_calls())

        result = self.ship_item()

        self.assertLine(result, f"#{self.number} is dismissed", 2)
        self.assertNotIn("[y/N]", result.stdout)
        self.assertEqual((self.origin_refs(), self.sandbox.gh_calls()), before)

    def test_given_a_dismissal_during_the_wait_for_checks_when_they_pass_then_nothing_is_merged(self):  # R5-B9
        self.world(fix=CODE_FIX)
        # The second read dismisses the item; the third, the default, has every check passed. The clock file makes
        # ship's waits take no real time.
        empty = {"rollup": []}
        self.sandbox.script_gh(views=[empty, {**empty, "run": self.command("dismiss", str(self.number))}, {}])
        clock = self.sandbox.root / "clock"
        clock.write_text(str(int(time.time())), encoding="utf-8")

        result = self.ship_item(IMPROVEMENT_LOOP_CLOCK=str(clock))

        self.assertGreaterEqual(len(self.checks_reads()), 2, result.stdout + result.stderr)
        self.assertSucceeded(result)
        self.assertEqual(self.gh("pr merge"), [], result.stdout + result.stderr)
        self.assertIn(f"dismissed while it shipped; the pull request stays open: {self.url()}", result.stdout)
        self.assertEqual(self.sandbox.prs()[-1]["state"], "OPEN")


class SquashedChangeTestCase(ShipItemTestCase):
    """Ship squashes the fix to its net change, merge base to head, which is what the view shows, and applies that one
    change onto the current base."""

    # Ship raises a plugin's version itself, on top of the shown change.
    MANIFESTS = (":(exclude)plugin.json", ":(exclude).claude-plugin/plugin.json")

    def changed(self, checkout, revisions):
        return fixtures.git(self.sandbox, checkout, "diff", "--name-status", "--no-renames", revisions, "--", ".",
                            *self.MANIFESTS).splitlines()

    def ship_the_shown_change(self, shown):
        """Answer `y`: ship merges, and origin's main changes by `shown`, the `git diff --name-status` of the view,
        each file being as the fix's head has it."""
        head = self.head()
        self.assertEqual(self.changed(self.repo, f"origin/main...{head}"), shown)
        bare = fixtures.bare_path(self.sandbox, PLUGIN)
        before = fixtures.git(self.sandbox, bare, "rev-parse", "main")

        result = self.ship_item()

        self.assertIn("[y/N]", result.stdout, result.stdout + result.stderr)
        self.assertSucceeded(result)
        self.assertShipped()
        self.assertEqual(self.changed(bare, f"{before}..main"), shown, result.stdout + result.stderr)
        for line in shown:
            path = line.split("\t")[1]
            self.assertEqual(fixtures.origin_blob(self.sandbox, PLUGIN, path).rstrip("\n"),
                             fixtures.git(self.sandbox, self.repo, "show", f"{head}:{path}").rstrip("\n"), path)


class MergeCommitTests(SquashedChangeTestCase):
    """A fix with a merge commit ships what its view shows, also what the merge's resolution removed or altered."""

    def merge_with(self, resolve):
        """A fix that adds scripts/x.sh, then merges a side branch, with `resolve(clone)` changing the merge commit."""
        self.world()
        clone = self.clone
        fixtures.git(self.sandbox, clone, "switch", "-q", "-c", "side", "origin/main")
        fixtures.write_files(clone, {"side.txt": "side\n"})
        fixtures.commit_all(self.sandbox, clone, "Side work")
        fixtures.git(self.sandbox, clone, "switch", "-q", BRANCH)
        fixtures.git(self.sandbox, clone, "merge", "-q", "--no-ff", "--no-commit", "side")
        resolve(clone)
        fixtures.commit_all(self.sandbox, clone, "Merge side")
        fixtures.git(self.sandbox, clone, "switch", "-q", "main")
        fixtures.import_if_agent_clone(self.sandbox, clone, BRANCH)
        self.assertSucceeded(self.improve())
        self.assertEqual(self.stored_item_of(BRANCH)["change"]["head"], self.head())
        return fixtures.git(self.sandbox, self.repo, "diff", f"origin/main...{self.head()}")

    def test_given_a_merge_that_removes_an_added_script_when_shipped_then_the_script_stays_out(self):
        self.merge_with(lambda clone: (clone / "scripts" / "x.sh").unlink())

        self.ship_the_shown_change(["A\tside.txt"])

    def test_given_a_merge_that_alters_an_added_script_when_shipped_then_its_shown_form_ships(self):
        self.merge_with(lambda clone: fixtures.write_files(clone, {"scripts/x.sh": "#!/bin/sh\necho shown\n"}))

        self.ship_the_shown_change(["A\tscripts/x.sh", "A\tside.txt"])


# A file long enough for changes far apart.
NOTES = "".join(f"line {index}\n" for index in range(1, 41))


def notes(**edits):
    """NOTES with lines replaced: line_10="text\\n"."""
    lines = NOTES.splitlines(keepends=True)
    for name, text in edits.items():
        lines[int(name.removeprefix("line_")) - 1] = text
    return "".join(lines)


# origin/main's commit X adds a line.
X = {"notes.txt": notes(line_10="line 10\nX line\n")}


def flags(first, second):
    """A file with the same setting twice, too far apart for one hunk."""
    return f"[one]\nenabled = {first}\n{NOTES}[two]\nenabled = {second}\n"


class LinearHistoryTests(SquashedChangeTestCase):
    """The branch forks before X, applies X's change (commit A) and takes it back (B). Replaying B onto X would revert
    X; the net change doesn't touch it."""

    def forked_world(self, main, a, b, x, *later):
        """A fix of commits A, B and `later` on main's files, after which X lands on origin's main."""
        self.world(main=main, fix=a)
        for files in (b, *later):
            fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, files)
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, x)
        fixtures.git(self.sandbox, self.repo, "fetch", "-q", "origin")
        self.assertSucceeded(self.improve())

    def test_given_a_branch_that_applies_and_reverts_the_bases_commit_when_shipped_then_the_base_keeps_it(self):
        main = {"notes.txt": NOTES, "more.txt": "more\n"}
        cases = {"the same patch": (X, ["A\tlater.py"]),
                 "one more line": ({**X, "more.txt": "more\nand one more\n"}, ["M\tmore.txt", "A\tlater.py"])}
        for name, (a, shown) in cases.items():
            with self.subTest(a=name):
                # B takes back X's line only.
                self.forked_world(main, a, {"notes.txt": NOTES}, X, LATER)

                self.ship_the_shown_change(sorted(shown, key=lambda line: line.split("\t")[1]))

                self.assertIn("X line\n", fixtures.origin_blob(self.sandbox, PLUGIN, "notes.txt"))

    def test_given_a_base_that_already_holds_the_net_change_when_shipped_then_no_change_is_left(self):
        # X swaps the two settings. The fix applies X's change and turns the second back, so it only turns on the first.
        swapped = flags(True, False)
        self.forked_world({"flags.ini": flags(False, True)}, {"flags.ini": swapped}, {"flags.ini": flags(True, True)},
                          {"flags.ini": swapped})
        diff = fixtures.git(self.sandbox, self.repo, "diff", "-U0", f"origin/main...{self.head()}")
        self.assertEqual(diff.count("\n+enabled"), 1, diff)
        before = self.origin_refs()

        result = self.ship_item()

        shown = result.stdout + result.stderr
        self.assertIn("[y/N]", result.stdout, shown)
        self.assertIn(f"no change is left on top of origin/main; to drop it, run improve dismiss {self.number}", shown)
        self.assertEqual(result.returncode, 1, shown)
        self.assertEqual((self.origin_refs(), self.gh("pr create"), self.gh("pr merge")), (before, [], []))
        self.assertEqual(fixtures.origin_blob(self.sandbox, PLUGIN, "flags.ini").rstrip("\n"), swapped.rstrip("\n"))


class SameVersionTests(ShipItemTestCase):
    def test_given_two_fixes_raising_to_one_version_when_the_second_is_shipped_then_it_is_raised_again(self):
        self.world(fix=acceptance.manifests_and_guide("1.2.4"))
        other = "auto-improve/other-fix"
        fixtures.create_branch(self.sandbox, self.clone, other, {**fixtures.manifests(PLUGIN, "1.2.4"), **CODE_FIX},
                               "Another fix")
        self.assertSucceeded(self.improve())
        self.assertSucceeded(self.ship_item())
        self.assertShipped()
        number = self.stored_item_of(other)["id"]

        result = self.ship_item(number=number)

        self.assertSucceeded(result)
        self.assertEqual(self.stored_items()[number]["state"], "done", result.stdout + result.stderr)
        self.assertEqual(fixtures.origin_blob(self.sandbox, PLUGIN, "app.py").rstrip("\n"), "VALUE = 1")
        for path in fixtures.manifests(PLUGIN, "1.2.5"):
            manifest = json.loads(fixtures.origin_blob(self.sandbox, PLUGIN, path))
            self.assertEqual(manifest["version"], "1.2.5", path)


class MovedBaseTests(ShipItemTestCase):
    """The base moves after the fix was made and the rebase is clean: the change is still the one shown."""

    def test_given_a_base_that_moved_elsewhere_when_shipped_then_it_ships(self):
        # The fix raises the version itself, so ship adds nothing of its own to it.
        fix = {**fixtures.manifests(PLUGIN, "1.2.4"), "notes.txt": notes(line_20="line 20, fixed\n")}
        moves = {"another file": {"other.txt": "upstream\n"},
                 "lines added far above": {"notes.txt": notes(line_2="line 2\nnew\nlines\n")},
                 "a context line changed": {"notes.txt": notes(line_18="line 18, upstream\n")}}
        for name, upstream in moves.items():
            with self.subTest(moved=name):
                self.world(main={"notes.txt": NOTES}, fix=fix)
                fixtures.push_upstream_commit(self.sandbox, PLUGIN, upstream)

                result = self.ship_item()

                self.assertSucceeded(result)
                self.assertShipped()
                self.assertIn("line 20, fixed\n", fixtures.origin_blob(self.sandbox, PLUGIN, "notes.txt"))


class AnswerBindsTests(ShipItemTestCase):
    def test_given_a_pushed_commit_fetched_only_after_y_when_asked_github_only_then_it_is_not_merged(self):
        fix = {**fixtures.manifests(PLUGIN, "1.2.4"), **CODE_FIX}
        self.world(fix=fix)
        # The branch on origin holds the same change, made elsewhere, which the user's repo doesn't have.
        other = self.sandbox.root / "elsewhere"
        fixtures.git(self.sandbox, self.sandbox.root, "clone", "-q", fixtures.ssh_url(PLUGIN), str(other))
        fixtures.write_files(other, fix)
        pushed = fixtures.commit_all(self.sandbox, other, "Improve the guidance")
        fixtures.git(self.sandbox, other, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        with self.assertRaises(RuntimeError):
            fixtures.git(self.sandbox, self.repo, "cat-file", "-e", pushed)
        self.write_entry(pushed_sha=pushed, imported_sha=self.head())
        sha = self.head()[:12]

        result = self.ship_item()

        self.assertAsked(result, github_only_question(self.number, sha))
        self.assertSucceeded(result)
        self.assertEqual((len(self.gh("pr create")), self.gh("pr merge")), (1, []), result.stdout + result.stderr)
        self.assertEqual(self.sandbox.prs()[-1]["state"], "OPEN")


class UnreadableOriginTests(ShipItemTestCase):
    def test_given_a_pending_entry_and_an_unreadable_origin_when_shipped_then_it_says_origin_cant_be_read(self):
        self.world(fix=CODE_FIX)
        self.write_entry(pushed_sha=self.head(), imported_sha=self.head(), pending=True)
        flag = self.sandbox.root / "origin-down"
        fixtures.fail_git_while(self.sandbox, flag, "ls-remote")
        flag.touch()
        before = (self.origin_refs(), self.entry())

        result = self.ship_item()

        shown = result.stdout + result.stderr
        self.assertEqual(result.returncode, 2, shown)
        start = f"#{self.number}: origin can't be read: "
        self.assertTrue(any(line.startswith(start) and "refused for the test" in line for line in shown.splitlines()),
                        shown)
        self.assertNotIn("the change can't be read", shown)
        self.assertNotIn("[y/N]", shown)
        self.assertEqual((self.origin_refs(), self.entry()), before)
        self.assertEqual((self.gh("pr create"), self.gh("pr merge")), ([], []))


class SkippedChecksTests(ShipItemTestCase):
    """A commit message that asks GitHub to skip its checks is a manual-merge reason, said before the question."""

    REASON = "a commit message asks GitHub to skip its checks"
    # A fix of an allowed kind, which has no other manual-merge reason.
    ALLOWED = acceptance.manifests_and_guide("1.2.4")

    def asked_after(self):
        """Answer `y` and return what was printed before the question."""
        result = self.ship_item()
        self.assertSucceeded(result)
        self.assertIn("[y/N]", result.stdout)
        self.assertShipped()  # The user's OK covers the reason.
        return flat(result.stdout[:result.stdout.index("[y/N]")])

    def test_given_a_skip_marker_in_a_commit_message_when_shipped_then_the_reason_comes_before_the_question(self):
        messages = [f"Improve the guidance {marker}" for marker in
                    ("[skip ci]", "[ci skip]", "[no ci]", "[skip actions]", "[actions skip]")]
        messages.append("Improve the guidance\n\nWhy it changed.\n\nskip-checks: true")
        for message in messages:
            with self.subTest(message=message):
                self.world(fix=self.ALLOWED, message=message)

                self.assertIn(self.REASON, self.asked_after())

    def test_given_a_skip_marker_in_an_earlier_commit_when_shipped_then_the_reason_is_said(self):
        self.world(fix=self.ALLOWED, message="Improve the guidance\n\n[skip ci]")
        self.add_later_commit()
        self.assertSucceeded(self.improve())
        result = self.ship_item()
        self.assertIn("[y/N]", result.stdout, result.stdout + result.stderr)
        self.assertIn(self.REASON, flat(result.stdout[:result.stdout.index("[y/N]")]))

    def test_given_a_skip_trailer_ending_in_a_tab_or_cr_when_shipped_then_the_reason_is_said(self):
        for ending in ("\t", "\r"):
            with self.subTest(ending=ending):
                self.world(fix=self.ALLOWED)
                message = f"Improve the guidance\n\nskip-checks: true{ending}\n"
                fixtures.git(self.sandbox, self.clone, "switch", "-q", BRANCH)
                # Any other cleanup mode strips the ending from the message.
                fixtures.git(self.sandbox, self.clone, "commit", "-q", "--amend", "--cleanup=verbatim", "-m", message)
                fixtures.git(self.sandbox, self.clone, "switch", "-q", "main")
                fixtures.import_if_agent_clone(self.sandbox, self.clone, BRANCH)
                self.assertSucceeded(self.improve())
                stored = subprocess.run([REAL_GIT, "cat-file", "commit", self.head()], cwd=self.repo,
                                        env=self.sandbox.env(), capture_output=True, check=True).stdout
                self.assertIn(f"skip-checks: true{ending}\n".encode(), stored)

                self.assertIn(self.REASON, self.asked_after())

    def test_given_no_skip_marker_when_shipped_then_no_such_reason_is_said(self):
        self.world(fix=self.ALLOWED, message="Improve the guidance\n\nDon't skip ci; [ci] and skip-checks stay.")

        self.assertNotIn(self.REASON, self.asked_after())


class QuestionFollowsTheHeadTests(ShipItemTestCase):
    """An entry that ship drops, to ship the fix as ready, doesn't decide the question: the head does."""

    MISSING = "f" * 40

    def assertAsksTheOrdinaryQuestionAndMerges(self, **fields):
        self.world(fix=CODE_FIX)
        head = self.head()
        self.write_entry(pushed_sha=self.MISSING, imported_sha=head, pending=True, **fields)

        result = self.ship_item()

        self.assertAsked(result, question(self.number, head[:12]))
        self.assertSucceeded(result)
        self.assertMergedAt(self.sandbox.prs()[-1]["headRefOid"])
        self.assertShipped()

    def test_given_a_pending_push_entry_without_its_commit_when_shipped_then_the_ordinary_question_is_asked(self):
        self.assertAsksTheOrdinaryQuestionAndMerges(push_only=True)

    def test_given_a_pending_unpushed_entry_without_its_commit_when_shipped_then_the_ordinary_question_is_asked(self):
        self.assertAsksTheOrdinaryQuestionAndMerges()

    def test_given_a_loop_fix_and_a_pending_entry_of_a_harmless_commit_when_shipped_then_the_head_is_judged(self):
        self.world(main=fixtures.manifests(LOOP_NAME, "1.2.3"), fix=LOOP_FIX)
        main = fixtures.git(self.sandbox, self.repo, "rev-parse", "origin/main")
        self.write_entry(pushed_sha=main, imported_sha=self.head(), pending=True)

        result = self.ship_item()

        self.assertAsked(result, github_only_question(self.number, self.head()[:12]))
        self.assertSucceeded(result)
        self.assertEqual(self.gh("pr merge"), [])


class LastGuardTests(ShipItemTestCase):
    def test_given_the_ref_moves_after_the_reread_when_shipping_then_nothing_is_pushed(self):  # N5's `expected`
        self.world(fix=CODE_FIX)
        shown = self.head()
        later = self.add_later_commit()
        ref = fixtures.quarantine_ref(PLUGIN, BRANCH)
        fixtures.git(self.sandbox, self.repo, "update-ref", ref, shown)
        # `pr list` is ship's first gh call about the branch, after its re-read under the run lock.
        hook = {"on": "pr list", "argv": [REAL_GIT, "-C", str(self.repo), "update-ref", ref, later]}
        before = self.origin_refs()

        result = self.ship_item(STUB_GH_HOOK=json.dumps(hook))

        ran = json.loads(self.sandbox.gh_log.with_suffix(".hook.json").read_text(encoding="utf-8"))
        self.assertEqual((ran["returncode"], self.head()), (0, later), ran)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"#{self.number} changed since it was shown", result.stdout + result.stderr)
        self.assertEqual((self.origin_refs(), self.gh("pr create"), self.gh("pr merge")), (before, [], []))


class UserOkTests(ShipItemTestCase):
    """What stops plain ship, and the user's `y` to `ship <id>` covers (N7)."""

    def test_given_an_unattended_open_entry_of_the_shown_commit_when_answered_y_then_it_is_merged(self):
        self.world(fix=CODE_FIX)
        self.plain_ship()
        self.write_entry(**{**self.entry(), "unattended": True})
        pushed = self.entry()["pushed_sha"]

        result = self.ship_item()

        self.assertSucceeded(result)
        self.assertMergedAt(pushed)
        self.assertShipped()

    def test_given_a_fix_the_separate_review_turned_down_when_answered_y_then_it_ships_after_showing_that(self):
        self.world(fix=CODE_FIX)
        path = self.sandbox.state / "state.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        item = document["items"][str(self.number)]
        item["reason"] = "gate-changes-requested"
        item["change"]["gate"] = {"head": self.head(), "sha": self.head(), "verdict": "changes-required",
                                  "findings": ["The step is unclear."], "at": "2026-12-20T10:00:00+00:00"}
        path.write_text(json.dumps(document), encoding="utf-8")
        shown = self.improve("show", str(self.number))
        self.assertSucceeded(shown)
        self.assertIn("the separate review asked for changes", shown.stdout)

        result = self.ship_item()

        self.assertSucceeded(result)
        self.assertMergedAt(self.sandbox.prs()[-1]["headRefOid"])
        self.assertShipped()
        # The item as `improve show` prints it, the stored review included, before the question.
        self.assertIn(shown.stdout, result.stdout[:result.stdout.index("[y/N]")])


class HelpTests(ShipItemTestCase):
    """Part B ships before Parts C and D, so its help says nothing of theirs. Part D's tests assert the whole of
    `cli.SHIP_HELP`."""

    LINE = ("improve ship <id> Show one fix and its diff, then, if you say yes, ship only that fix, merging it even "
            "when it is one you merge yourself.")
    SHIP_SENTENCES = (
        "improve ship improve ship <id> improve ship -h | --help",
        # Before a merge.
        "Squash-merge it once every check GitHub shows for the pushed commit has passed. If one failed or is still "
        "running, ship names it and leaves the pull request open; a later ship merges it once all have passed. If no "
        "check has appeared after a minute, ship merges it when GitHub says that Actions is turned off or has no "
        "active workflow in the repo, and else leaves it to a ship an hour after it opened. If GitHub doesn't let your "
        "gh login read the checks, ship merges a pull request it has just opened at once without them, leaves one "
        "that was already open for you to merge, and says so.",
        # `improve ship <id>`.
        "improve ship <id>: Shows one fix as improve show <id> does, with its diff, and asks before it ships only that "
        "fix, at the commit shown. With your yes, ship also merges, as step 6 says, a fix you would merge yourself, "
        "except a change to the improvement loop's own files, which merges only on GitHub.",
        "or improve ship <id> was cancelled or its fix changed since it was shown.",
        "or improve ship <id> can't ship that item.",
        "improve ship 7 Show fix 7 and its diff, then ship it if you say yes.",
    )

    def assertNothingOfLaterParts(self, text):
        for later in (r"hold window", r"--hold", r"\bheld\b", r"repos set", r"\bpr\b"):
            self.assertNotRegex(text, later)

    def test_given_the_help_then_ship_id_follows_ship(self):  # Exact text
        result = self.improve("--help")

        self.assertSucceeded(result)
        text = flat(result.stdout)
        self.assertIn(self.LINE, text)
        self.assertLess(text.index("improve ship "), text.index(self.LINE))
        self.assertNothingOfLaterParts(text)

    def test_given_ship_help_then_it_describes_ship_id_and_the_checks_before_a_merge(self):  # Exact text
        for arguments in (("ship", "--help"), ("ship", "7", "--help")):
            with self.subTest(arguments=arguments):
                result = self.improve(*arguments)

                self.assertSucceeded(result)
                text = flat(result.stdout)
                for sentence in self.SHIP_SENTENCES:
                    self.assertIn(sentence, text)
                self.assertNothingOfLaterParts(text)


if __name__ == "__main__":
    unittest.main()
