"""Release 5, Part A: what ship says about the tests it ran (R5-A1, R5-A2) and which repo holds this plugin's own loop
files (R5-A3). Expectations come from rules N1 to N3 of docs/design/improvement-loop-release-5.md, observed through the
`improve` command.
"""

import json
from pathlib import Path
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, patched_command, run  # noqa: E402
import test_loop_acceptance as acceptance  # noqa: E402

BRANCH, PLUGIN = acceptance.BRANCH, acceptance.PLUGIN
PREFIX = f"{PLUGIN} {BRANCH}: "
UNKNOWN = "; test count not known"
NONE_RAN = "; ship ran no tests"
BODY_UNKNOWN = "Tests: ship ran the repo's tests in the improvement loop's sandbox, and has no count."
BODY_NONE = "Tests: ship ran none."
FORBIDDEN = ("no tests ran", "no check ran", "no checks")
URL = "https://github.com/example/pull/1"
OPENED = f"draft pull request opened: {URL}"
CODE_FIX = {"app.py": "VALUE = 1\n"}
LOOP_FIX = {"loop/x.py": "VALUE = 1\n"}
LOOP_NAME = "independent-implementation"


def body_ran(count):
    return f"Tests: ship ran {count} in the improvement loop's sandbox, and none failed."


def test_module(*methods, header=""):
    """The source of a test file with these (name, body) test methods."""
    parts = [f"import atexit\nimport os\nimport sys\nimport time\nimport unittest\n{header}\n\n"
             "class Cases(unittest.TestCase):\n"]
    parts += [f"    def test_{name}(self):\n        {body}\n" for name, body in methods]
    return "".join(parts)


PASSES = ("passes", "pass")
# R5-A1: two tests in a `test_*.py` file and one, skipped, in a `*_test.py` file.
THREE_TESTS = {
    "tests/test_ok.py": None,
    "tests/test_a.py": test_module(("one", "pass"), ("two", "pass")),
    "tests/b_test.py": test_module(("skipped", "self.skipTest('not here')")),
}
NO_TESTS = {"tests/test_ok.py": None}
EXITS = {"tests/test_ok.py": test_module(("exits", "os._exit(0)")), "tests/b_test.py": test_module(PASSES)}
PRINTS_99 = "sys.stderr.write('Ran 99 tests in 0.1s\\n')"


class PartATestCase(acceptance.LoopCommandTestCase):
    """Each test builds its own widget-plugin world, with the repo's files on main as it needs them."""

    build_world = acceptance.ImproveTestCase.build_world
    improve = acceptance.ImproveTestCase.improve

    def setUp(self):
        super().setUp()
        self.repo = self.marketplace = None

    def world(self, main=None, fix=None, message="Improve the guidance"):
        """A plugin repo whose main holds `main`, and one ready branch with the fix."""
        self.sandbox = self.new_sandbox()
        self.repo, self.marketplace = self.build_world(self.sandbox, extra_files=main)
        fixtures.create_branch(self.sandbox, acceptance.clone_of(self.sandbox), BRANCH,
                               fix or acceptance.manifests_and_guide("1.2.4"), message)

    def ship(self, **env):
        result = self.improve("ship", **env)
        self.assertNothingForbidden(result.stdout + result.stderr)
        for call in acceptance.calls_named(self.sandbox.gh_calls(), "pr create"):
            self.assertNothingForbidden(" ".join(call["argv"]))
        return result

    def assertNothingForbidden(self, text):
        for phrase in FORBIDDEN:
            self.assertNotIn(phrase, text.lower())

    def said(self, result):
        """What ship printed for the fix, its continuation lines included, without the final newline."""
        self.assertIn(PREFIX, result.stdout, result.stdout + result.stderr)
        return result.stdout[result.stdout.index(PREFIX):].rstrip("\n")

    def assertEnds(self, result, suffix, start=""):
        said = self.said(result)
        self.assertTrue(said.startswith(PREFIX + start), said)
        self.assertTrue(said.endswith(suffix), f"{said!r} does not end {suffix!r}")
        # Said once, at the end.
        self.assertEqual(said.count("; ship ran ") + said.count(UNKNOWN), 1, said)

    def pushed_name(self):
        """The name ship gives the branch of item 1 on the origin."""
        return f"auto-improve/1-{fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH)[:12]}"

    def pull_request_body(self):
        create = acceptance.calls_named(self.sandbox.gh_calls(), "pr create")
        self.assertEqual(len(create), 1)
        arguments = create[0]["argv"]
        return arguments[arguments.index("--body") + 1]

    def improve_command(self, *arguments):
        return [sys.executable, str(PLUGIN_ROOT / acceptance.IMPROVE), *arguments]


class CountedTestsTests(PartATestCase):
    """N1, N2: the count ship keeps, prints and writes into the pull request's body."""

    def assertCounted(self, main, suffix, body):
        """One ship that opens the pull request says the suffix and writes the body's line. A later ship, which ran no
        tests for it, says the count isn't known."""
        self.world(main=main, fix=CODE_FIX)
        first = self.ship()
        self.assertSucceeded(first)
        self.assertEnds(first, suffix, OPENED)
        self.assertEqual(self.pull_request_body().rstrip("\n").split("\n")[-1], body)
        second = self.ship()
        self.assertSucceeded(second)
        self.assertEnds(second, UNKNOWN, f"pull request open: {URL}")

    def test_given_three_tests_one_skipped_when_shipped_then_both_patterns_are_summed(self):  # R5-A1
        self.assertCounted(THREE_TESTS, "; ship ran 3 tests", body_ran(3))

    def test_given_one_test_when_shipped_then_it_is_said_in_the_singular(self):  # R5-A1
        # The `*_test.py` command finds nothing here, which counts as zero.
        self.assertCounted(None, "; ship ran 1 test", body_ran(1))

    def test_given_only_the_second_pattern_finds_tests_when_shipped_then_the_first_counts_zero(self):  # R5-A1, A2
        main = {"tests/test_ok.py": None, "tests/b_test.py": test_module(("one", "pass"), ("two", "pass"))}
        self.assertCounted(main, "; ship ran 2 tests", body_ran(2))

    def test_given_no_tests_folder_when_shipped_then_no_tests_are_said(self):  # R5-A2
        self.assertCounted(NO_TESTS, NONE_RAN, BODY_NONE)

    def test_given_only_rust_files_under_tests_when_shipped_then_no_tests_are_said(self):  # R5-A2
        main = {"tests/test_ok.py": None, "tests/parses.rs": "#[test]\nfn parses() {}\n"}
        self.assertCounted(main, NONE_RAN, BODY_NONE)

    def test_given_tests_in_a_subfolder_without_a_package_file_when_shipped_then_no_tests_are_said(self):  # R5-A2
        main = {"tests/test_ok.py": None, "tests/deep/test_a.py": test_module(PASSES)}
        self.assertCounted(main, NONE_RAN, BODY_NONE)

    def test_given_a_test_that_ends_python_when_shipped_then_the_count_is_not_known(self):  # R5-A2
        # The other command's one counted test doesn't make the sum known.
        self.assertCounted(EXITS, UNKNOWN, BODY_UNKNOWN)

    def test_given_an_empty_tests_folder_on_each_python_when_shipped_then_no_tests_are_said(self):  # R5-A2
        pythons = [sys.executable, *filter(None, map(shutil.which, ("python3.11", "python3.12")))]
        for python in pythons:
            with self.subTest(python=python):
                # Given a tests/ folder with no test in it: git keeps no folder without a file.
                self.world(main={"tests/test_ok.py": None, "tests/notes.txt": "none yet\n"}, fix=CODE_FIX)

                # When
                result = run([python, *self.improve_command("ship")[1:]], env=self.sandbox.env(),
                             cwd=self.sandbox.root, timeout=180)

                # Then
                self.assertSucceeded(result)
                self.assertEnds(result, NONE_RAN, OPENED)

    def test_given_a_test_that_prints_its_own_count_when_shipped_then_the_last_line_counts(self):  # R5-A1
        cases = {
            "printed during the run, before unittest's line": (
                test_module(("prints", PRINTS_99)), "; ship ran 1 test"),
            "printed at exit, after unittest's line": (
                test_module(PASSES, header=f"atexit.register(lambda: {PRINTS_99})\n"), "; ship ran 99 tests"),
            "printed at exit, not at the start of its line": (
                test_module(PASSES, header="atexit.register(lambda: sys.stderr.write('note: Ran 99 tests in 1s\\n'))"
                                           "\n"), "; ship ran 1 test"),
        }
        for name, (source, suffix) in cases.items():
            with self.subTest(line=name):
                self.world(main={"tests/test_ok.py": source}, fix=CODE_FIX)
                result = self.ship()
                self.assertSucceeded(result)
                self.assertEnds(result, suffix)


class PullRequestBodyTests(PartATestCase):
    def test_given_a_commit_body_when_shipped_then_a_blank_line_and_the_tests_line_follow_it(self):  # R5-A1
        self.world(main=THREE_TESTS, message="Improve the guidance\n\nWhy it changed.")
        self.assertSucceeded(self.ship())
        self.assertEqual([line for line in self.pull_request_body().split("\n") if line],
                         ["```", "Improve the guidance", "Why it changed.", "```", body_ran(3)])

    def test_given_a_commit_body_over_the_limit_when_shipped_then_the_body_still_ends_with_the_line(self):  # R5-A1
        self.world(message="Improve the guidance\n\n" + "long words " * 4000)
        self.assertSucceeded(self.ship())
        body = self.pull_request_body()
        self.assertTrue(body.startswith("```\nImprove the guidance\n\nlong words "), body[:60])
        self.assertTrue(body.rstrip("\n").endswith(f"\n\n{body_ran('1')}"), body[-200:])


class EveryLineTests(PartATestCase):
    """N2: each kind of line ship prints for a fix."""

    def test_given_no_gh_login_when_pushed_then_the_line_ends_with_the_count_after_its_text(self):  # R5-A1
        self.world()
        name = self.pushed_name()
        result = self.ship(STUB_GH_LOGIN="none")
        self.assertSucceeded(result)
        self.assertEqual(self.said(result), f"{PREFIX}pushed to origin as {name}; no gh login, so open the pull "
                                            "request there; ship ran 1 test")

    def test_given_a_failed_push_of_the_push_path_when_shipped_again_then_the_entrys_count_is_said(self):  # R5-A1
        self.world(main=THREE_TESTS)
        flag = self.sandbox.root / "reject"
        flag.touch()
        fixtures.reject_pushes_while(self.sandbox, PLUGIN, flag)
        first = self.ship(STUB_GH_LOGIN="none")
        self.assertEnds(first, "; ship ran 3 tests", "failed: git push failed: ")
        flag.unlink()

        second = self.ship(STUB_GH_LOGIN="none")

        self.assertSucceeded(second)
        self.assertEnds(second, "; ship ran 3 tests", "pushed to origin as ")

    def test_given_a_push_that_fails_after_the_tests_then_the_failure_ends_with_the_count(self):  # R5-A1
        self.world(main=THREE_TESTS)
        flag = self.sandbox.root / "reject"
        flag.touch()
        fixtures.reject_pushes_while(self.sandbox, PLUGIN, flag)
        result = self.ship()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEnds(result, "; ship ran 3 tests", "failed: git push failed: ")

    def test_given_gh_cannot_open_the_pull_request_then_the_failure_ends_with_the_count(self):  # R5-A1
        self.world(main=THREE_TESTS)
        result = self.ship(STUB_GH_FAIL_ON="pr create")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEnds(result, "; ship ran 3 tests", "failed: pushed to origin as ")

    def test_given_a_pin_that_fails_when_shipped_again_then_both_merged_lines_have_no_count(self):  # R5-A1
        self.world(main=THREE_TESTS)
        self.assertSucceeded(self.ship())
        fixtures.merge_on_host(self.sandbox, PLUGIN)
        flag = self.sandbox.root / "reject"
        flag.touch()
        fixtures.reject_pushes_while(self.sandbox, fixtures.MARKETPLACE_NAME, flag)
        first = self.ship()
        self.assertEnds(first, UNKNOWN, "failed: merged; marketplace bump failed ")
        flag.unlink()

        second = self.ship()

        self.assertSucceeded(second)
        # Release 6, section 1: the upgrade's line comes after the last fix's line.
        fix_line, upgrade = self.said(second).split("\n")
        self.assertTrue(fix_line.startswith(f"{PREFIX}merged "), fix_line)
        self.assertTrue(fix_line.endswith(UNKNOWN), fix_line)
        self.assertEqual(fix_line.count("; ship ran ") + fix_line.count(UNKNOWN), 1, fix_line)
        self.assertTrue(upgrade.startswith(f"{PLUGIN}@agent-marketplace: "), upgrade)

    def test_given_a_closed_pull_request_then_the_line_has_no_count(self):  # R5-A1
        self.world(main=THREE_TESTS, fix=CODE_FIX)
        self.assertSucceeded(self.ship())
        self.sandbox.settle_pr(URL, "CLOSED")
        result = self.ship()
        self.assertSucceeded(result)
        self.assertEqual(self.said(result), f"{PREFIX}closed without merge; deleted its quarantine ref; the origin "
                                            f"branch is kept{UNKNOWN}")

    def test_given_a_dismissal_after_the_tests_then_the_line_ends_with_the_count(self):  # R5-A1
        self.world(main=THREE_TESTS)
        self.assertSucceeded(self.improve())
        hook = json.dumps({"on": "pr create", "argv": self.improve_command("dismiss", "1")})
        result = self.ship(STUB_GH_HOOK=hook)
        self.assertSucceeded(result)
        self.assertEnds(result, "; ship ran 3 tests", OPENED)

    def test_given_a_dismissal_before_the_tests_then_no_tests_are_said(self):  # R5-A2
        self.world()
        self.assertSucceeded(self.improve())
        hook = json.dumps({"on": "pr list", "argv": self.improve_command("dismiss", "1")})
        result = self.ship(STUB_GH_HOOK=hook)
        self.assertEnds(result, NONE_RAN, "skipped: ")


class StoppedBeforeTheTestsTests(PartATestCase):
    """N2: a line that stops the fix before its tests says that ship ran none, whatever tests the repo has."""

    def assertStopped(self, result, start):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEnds(result, NONE_RAN, start)

    def test_given_a_rebase_conflict_then_no_tests_are_said(self):  # R5-A2
        self.world()
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, {fixtures.GUIDE_PATH: "# Widget\n\nRewritten.\n"})
        self.assertStopped(self.ship(), "failed: ")

    def test_given_private_text_then_no_tests_are_said(self):  # R5-A2
        self.world(fix={"notes.txt": acceptance.private_terms()["github token"] + "\n"})
        self.assertStopped(self.ship(), "")

    def test_given_a_ci_change_then_no_tests_are_said(self):  # R5-A2
        self.world(fix={".github/workflows/ci.yml": "on: push\n"})
        self.assertStopped(self.ship(), "")

    def test_given_a_change_the_default_branch_already_has_then_no_tests_are_said(self):  # R5-A2
        self.world(fix=CODE_FIX)
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, CODE_FIX)
        self.assertStopped(self.ship(), "failed: no change is left on top of ")

class FailedTestRunTests(PartATestCase):
    """N2: a `tests failed` or `tests timed out` line adds nothing."""

    def test_given_failing_tests_then_the_line_adds_nothing(self):  # R5-A1
        self.world(main={"tests/test_ok.py": fixtures.FAILING_TEST})
        result = self.ship()
        said = self.said(result)
        self.assertTrue(said.startswith(f"{PREFIX}failed: tests failed: "), said)
        self.assertNotIn("ship ran", said)
        self.assertNotIn("test count not known", said)
        self.assertRegex(said, r"FAILED \(failures=1\)\Z")

    def test_given_tests_that_time_out_then_the_line_adds_nothing(self):  # R5-A1
        self.world(main={"tests/test_ok.py": test_module(("sleeps", "time.sleep(60)"))})
        command = patched_command({"loop.improve.TEST_TIMEOUT_SECONDS": 3}, acceptance.IMPROVE, "ship")
        result = run(command, env=self.sandbox.env(), cwd=self.sandbox.root, timeout=180)
        self.assertEqual(self.said(result), f"{PREFIX}failed: tests timed out: -m unittest discover -s tests")


class WordingTests(PartATestCase):
    def test_given_an_item_waiting_for_a_counted_test_when_shown_then_it_says_what_ship_ran(self):  # R5-A1, N2
        self.world()
        self.assertSucceeded(self.improve())
        path = self.sandbox.state / "state.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["items"]["1"].update(state="waiting", reason="no-tests-ran", detail=None)
        path.write_text(json.dumps(document), encoding="utf-8")

        results = [self.improve(), self.improve("show", "1")]

        for result in results:
            self.assertSucceeded(result)
            self.assertNothingForbidden(result.stdout)
        self.assertIn("no check passed on GitHub, and ship ran no tests that count for this fix",
                      "".join(result.stdout for result in results))

    def test_given_the_help_texts_then_none_says_that_nothing_ran(self):  # R5-A1
        self.sandbox = self.new_sandbox()
        for arguments in (("--help",), ("ship", "--help")):
            with self.subTest(help=arguments):
                result = self.improve(*arguments)
                self.assertSucceeded(result)
                self.assertNothingForbidden(result.stdout)


class LoopRepoTests(PartATestCase):
    """N3 (R5-A3): this plugin's loop files are its own only in the repo whose base manifest names it."""

    OWN = "changes the improvement loop's own file loop/x.py"
    ELSEWHERE = "changes protected path loop/x.py"

    def manifests_named(self, text):
        return {"plugin.json": text, ".claude-plugin/plugin.json": text}

    def listed(self):
        result = self.improve("--json")
        self.assertSucceeded(result)
        items = json.loads(result.stdout)["items"]
        self.assertEqual(len(items), 1, result.stdout)
        return items[0]

    def assertHeld(self, github_only, detail):
        listed = self.listed()
        self.assertEqual((listed["reason"], listed["protected"], listed["github_only"]),
                         ("ready-to-ship", True, github_only))
        shown = self.improve("show", "1")
        self.assertIn(detail, shown.stdout)

    def assertShippedAsProtected(self):
        self.assertEnds(self.ship(), "; ship ran 1 test", OPENED)
        self.assertIn("Changes a protected path.", self.pull_request_body())

    def test_given_the_loops_own_repo_when_a_loop_file_changes_then_it_is_held_for_github(self):
        self.world(main=fixtures.manifests(LOOP_NAME, "1.2.3"), fix=LOOP_FIX)
        self.assertHeld(True, self.OWN)
        self.assertShippedAsProtected()

    def test_given_another_repo_when_a_loop_file_changes_then_it_is_only_a_protected_path(self):
        self.world(fix=LOOP_FIX)
        self.assertHeld(False, self.ELSEWHERE)
        self.assertShippedAsProtected()

    def test_given_another_repo_when_a_guard_hook_changes_then_it_is_a_protected_path(self):
        self.world(fix={"hooks/shell_guard.py": "VALUE = 1\n"})
        self.assertHeld(False, "changes protected path hooks/shell_guard.py")

    def test_given_only_the_root_manifest_names_the_loop_then_it_is_the_loops_repo(self):
        main = {**fixtures.manifests(LOOP_NAME, "1.2.3"), ".claude-plugin/plugin.json": None}
        self.world(main=main, fix=LOOP_FIX)
        self.assertHeld(True, self.OWN)

    def test_given_a_manifest_that_is_not_an_object_or_is_missing_then_it_is_not_the_loops_repo(self):
        cases = {
            "a list": self.manifests_named(json.dumps([LOOP_NAME]) + "\n"),
            "a string": self.manifests_named(json.dumps(LOOP_NAME) + "\n"),
            "no manifest": self.manifests_named(None),
        }
        for name, main in cases.items():
            with self.subTest(manifest=name):
                self.world(main=main, fix=LOOP_FIX)
                self.assertHeld(False, self.ELSEWHERE)

    def test_given_only_the_branch_names_the_loop_then_it_is_not_the_loops_repo(self):
        self.world(fix={**fixtures.manifests(LOOP_NAME, "1.2.4"), **LOOP_FIX})
        self.assertHeld(False, self.ELSEWHERE)

    def test_given_the_branch_renames_the_loops_manifest_then_the_base_still_decides(self):
        self.world(main=fixtures.manifests(LOOP_NAME, "1.2.3"),
                   fix={**fixtures.manifests(PLUGIN, "1.2.4"), **LOOP_FIX})
        self.assertHeld(True, self.OWN)

    def test_given_a_check_stored_under_rules_4_then_the_fix_is_checked_again(self):
        self.world(fix=LOOP_FIX)
        self.listed()
        path = self.sandbox.state / "state.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        item = document["items"]["1"]
        item["detail"] = self.OWN
        item["change"]["check"] = {"sha": item["change"]["head"], "status": "protected-path", "detail": self.OWN,
                                   "github_only": True, "rules": 4}
        path.write_text(json.dumps(document), encoding="utf-8")

        self.assertHeld(False, self.ELSEWHERE)
        self.assertEqual(self.stored_item_of(BRANCH)["change"]["check"]["rules"], 6)


if __name__ == "__main__":
    unittest.main()
