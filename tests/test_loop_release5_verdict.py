"""Release 5, Part B: what happens before every merge, through plain `improve ship` (rules N6 and N7 of
docs/design/improvement-loop-release-5.md; rows R5-B5 to R5-B9 and R5-B11). `improve ship <id>` appears only where a row
needs it.

Time is a test hook: the file IMPROVEMENT_LOOP_CLOCK names holds the time in whole seconds since the epoch. Ship reads
the time from it for a pull request's `pr.opened_at` and for N6's and O69's limits, and a wait adds its seconds to the
file instead of sleeping.
"""

from datetime import datetime
import json
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, install_stub_git, patched_command, run  # noqa: E402
from terminal import run_on_terminal  # noqa: E402
import test_loop_acceptance as acceptance  # noqa: E402
import test_loop_items_acceptance as items  # noqa: E402

BRANCH, PLUGIN, IMPROVE = acceptance.BRANCH, acceptance.PLUGIN, acceptance.IMPROVE
URL = "https://github.com/example/pull/1"
PREFIX = f"{PLUGIN} {BRANCH}: "
ONE_TEST, UNKNOWN_COUNT = "; ship ran 1 test", "; test count not known"
VIEW_FIELDS = "headRefOid,mergeStateStatus,statusCheckRollup"
API = f"repos/{fixtures.OWNER}/{PLUGIN}/actions"
PERMISSIONS_CALL = ["api", "--hostname", "github.com", f"{API}/permissions"]
WORKFLOWS_CALL = ["api", "--hostname", "github.com", f"{API}/workflows?per_page=100"]
UNREAD_CHECKS = "GitHub didn't let gh's login read its checks"
MERGED_UNREAD = "; GitHub didn't let gh's login read the checks, so ship merged without them"
ACTIONS_OFF = "; GitHub Actions is turned off for this repo"
NO_WORKFLOWS = "; the repo has no active GitHub Actions workflows"
NEVER_APPEARED = "; no check appeared on GitHub"
WAITS_ACTIVE = ("no check has appeared on GitHub yet, and the repo has active GitHub Actions workflows; from an hour "
                "after it opened, ship merges it without one")
WAITS_UNREAD = ("no check has appeared on GitHub yet, and its GitHub Actions workflows can't be read; from an hour "
                "after it opened, ship merges it without one")
NO_LOGIN_PUSH = "pushed to origin; no gh login, so open the pull request there"
NOT_SIGNED_IN = "gh isn't signed in; run gh auth login, then improve ship"
REFUSALS = ("GraphQL: Resource not accessible by personal access token (repository.pullRequest.statusCheckRollup)",
            "GraphQL: Resource not accessible by integration")
SCRIPT_FIX = {"scripts/x.sh": "echo 1\n"}
SKIPPED_CHECKS = "a commit message asks GitHub to skip its checks"
EMPTY = {"rollup": []}


def check(status="COMPLETED", conclusion="SUCCESS", name="ci"):
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": conclusion}


def context(state, name="ci"):
    return {"__typename": "StatusContext", "context": name, "state": state}


def workflows(*states, total=None):
    entries = [{"id": number, "name": f"w{number}", "state": state} for number, state in enumerate(states)]
    return {"body": {"total_count": len(entries) if total is None else total, "workflows": entries}}


RUNNING = {"rollup": [check("IN_PROGRESS", "")]}
ACTIVE = workflows("disabled_manually", "active", "disabled_inactivity")


class VerdictTestCase(items.ItemsTestCase):
    """The widget-plugin world with a clock the test sets."""

    def setUp(self):
        super().setUp()
        self.clock_file = self.sandbox.root / "clock"
        self.set_clock(int(time.time()))

    def set_clock(self, seconds):
        self.clock_file.write_text(str(seconds), encoding="utf-8")

    def now(self):
        return int(self.clock_file.read_text(encoding="utf-8"))

    def opened_at(self):
        return int(datetime.fromisoformat(self.item(1)["pr"]["opened_at"]).timestamp())

    def env(self, **extra):
        return {"IMPROVEMENT_LOOP_CLOCK": str(self.clock_file), **extra}

    def dismissal(self):
        return [sys.executable, str(PLUGIN_ROOT / IMPROVE), "dismiss", "1"]

    def assertDismissed(self):
        path = self.sandbox.gh_log.with_suffix(".runs.json")
        self.assertTrue(path.is_file(), "ship never made the read during which the item is dismissed")
        runs = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual([json.loads(line)["returncode"] for line in runs], [0], runs)
        self.assertEqual(self.item(1)["state"], "dismissed")

    def fix(self, files=None):
        """A listed fix, item 1, ready to ship."""
        self.prepared_branch(files=files or acceptance.manifests_and_guide("1.2.4"))
        self.status()

    # Running ship, and what it did

    def gh(self, *command):
        return acceptance.calls_named(self.sandbox.gh_calls()[self.seen:], " ".join(command))

    def ship(self, patches=None, **env):
        """Plain `improve ship`. `self.gh` then reads only this run's calls."""
        self.seen = len(self.sandbox.gh_calls())
        if patches:
            result = run(patched_command(patches, IMPROVE, "ship"), env=self.sandbox.env(**self.env(**env)),
                         cwd=self.sandbox.root, timeout=180)
        else:
            result = self.improve("ship", **self.env(**env))
        self.assertSafe(result)
        return result

    def ship_one(self, **env):
        """`improve ship 1` at a terminal, answered yes."""
        self.seen = len(self.sandbox.gh_calls())
        command = [sys.executable, str(PLUGIN_ROOT / IMPROVE), "ship", "1"]
        result = run_on_terminal(command, self.sandbox.env(**self.env(**env)), self.sandbox.root, "y\n", timeout=180)
        self.assertSafe(result)
        return result

    def assertSafe(self, result):
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertNotIn("unexpected error", result.stdout)
        for call in self.sandbox.gh_calls():
            self.assertNotIn("--admin", call["argv"])

    def line(self, result):
        lines = [line for line in result.stdout.splitlines() if line.startswith(PREFIX)]
        self.assertEqual(len(lines), 1, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}")
        return lines[0].removeprefix(PREFIX)

    def pushed(self):
        (pull_request,) = self.sandbox.prs()
        return pull_request["headRefOid"]

    def entry(self):
        return fixtures.read_published(self.sandbox).get(f"{PLUGIN}/{BRANCH}")

    def checks_read(self):
        """This run's `pr view` calls for N6, each checked for its arguments."""
        calls = [call for call in self.gh("pr", "view") if VIEW_FIELDS in call["argv"]]
        for call in calls:
            self.assertEqual(sorted(acceptance.without_repo_flag(call["argv"])),
                             sorted(["pr", "view", URL, "--json", VIEW_FIELDS]))
        return calls

    def api_calls(self):
        return [call["argv"] for call in self.sandbox.gh_calls()[self.seen:] if call["argv"][0] == "api"]

    def assertOneMergeCall(self, sha):
        merges = self.gh("pr", "merge")
        self.assertEqual([sorted(acceptance.without_repo_flag(call["argv"])) for call in merges],
                         [sorted(["pr", "merge", URL, "--squash", "--match-head-commit", sha])])
        return merges[0]

    def assertMerged(self, result, ending=ONE_TEST):
        """One merge at the pushed commit, and the fix is done."""
        self.assertSucceeded(result)
        self.assertOneMergeCall(self.pushed())
        line = self.line(result)
        self.assertTrue(line.startswith(f"merged {URL}; "), line)
        self.assertTrue(line.endswith(ending), f"{line!r} does not end {ending!r}")
        self.assertState(1, "done", "shipped")
        self.assertIsNone(self.entry())

    def assertLeftOpen(self, result, reason, *endings):
        """No merge; the pull request and entry stay, the item waits with the reason and ship says one of the lines."""
        self.assertSucceeded(result)
        self.assertEqual(self.gh("pr", "merge"), [])
        self.assertEqual([entry["state"] for entry in self.sandbox.prs()], ["OPEN"])
        self.assertIsNotNone(self.entry())
        self.assertState(1, "waiting", reason)
        if endings:
            self.assertIn(self.line(result), endings)

    def awaiting_checks(self, detail, count=ONE_TEST):
        return f"awaiting checks: {URL}; {detail}; run improve ship 1 once they pass{count}"

    def awaiting_manual(self, detail, count=ONE_TEST):
        return f"awaiting manual merge: {URL}; reason: {detail}{count}"

    def open_pull_request_left_waiting(self, files=None):
        """An earlier plain ship opened the pull request and left it for its running check."""
        self.fix(files)
        self.sandbox.script_gh(views=[RUNNING])
        first = self.ship()
        self.assertSucceeded(first)
        self.assertEqual(self.gh("pr", "merge"), [], "the first ship merged over a running check")
        return first


class CheckResultTests(VerdictTestCase):  # R5-B5, O63
    def test_given_a_failed_check_when_shipped_then_it_stays_open_and_names_the_check(self):
        failed = {
            "FAILURE": check(conclusion="FAILURE"), "CANCELLED": check(conclusion="CANCELLED"),
            "TIMED_OUT": check(conclusion="TIMED_OUT"), "ACTION_REQUIRED": check(conclusion="ACTION_REQUIRED"),
            "status ERROR": context("ERROR"), "status FAILURE": context("FAILURE"),
        }
        for name, entry in failed.items():
            for state in ("CLEAN", "UNSTABLE") if name == "FAILURE" else ("CLEAN",):
                with self.subTest(check=name, state=state):
                    # Given a passed check ahead of the failed one
                    self.setUp()
                    self.fix()
                    self.sandbox.script_gh(views=[{"rollup": [check(name="lint"), entry], "state": state}])

                    # When
                    result = self.ship()

                    # Then: N6's line for checks, which a later ship merges once they pass (O63).
                    self.assertLeftOpen(result, "checks-failed", self.awaiting_checks("ci failed"))
                    self.assertEqual(len(self.checks_read()), 1)

    def test_given_an_unfinished_or_unreadable_check_when_shipped_then_it_waits_and_names_it(self):
        unfinished = {
            "IN_PROGRESS": (check("IN_PROGRESS", ""), "ci"), "QUEUED": (check("QUEUED", ""), "ci"),
            "PENDING run": (check("PENDING", ""), "ci"), "status PENDING": (context("PENDING"), "ci"),
            "status EXPECTED": (context("EXPECTED"), "ci"),
            "unknown type": ({"__typename": "Deployment", "name": "ci"}, "a check the loop can't read"),
            "not an object": ("green", "a check the loop can't read"),
        }
        for name, (entry, named) in unfinished.items():
            with self.subTest(check=name):
                self.setUp()
                self.fix()
                self.sandbox.script_gh(views=[{"rollup": [check(name="lint"), entry]}])
                started = self.now()

                result = self.ship()

                self.assertLeftOpen(result, "waiting-for-checks", self.awaiting_checks(f"{named} is still running"))
                self.assertEqual(self.now(), started, "a running check isn't waited for")

    def test_given_a_check_that_failed_earlier_when_all_are_green_then_ship_and_ship_id_merge(self):
        for command in ("ship", "ship_one"):
            with self.subTest(command=command):
                # Given an earlier ship that found the check failed, and `ship <id>` or `ship` that still does
                self.setUp()
                self.fix()
                self.sandbox.script_gh(views=[{"rollup": [check(conclusion="FAILURE")]}])
                self.assertSucceeded(self.ship())
                again = getattr(self, command)()
                self.assertSucceeded(again)
                self.assertEqual(self.gh("pr", "merge"), [])
                self.assertState(1, "waiting", "checks-failed")

                # When every check is green at that commit
                self.sandbox.script_gh(views=[{"rollup": [
                    check(), check(conclusion="NEUTRAL", name="a"), check(conclusion="SKIPPED", name="b"),
                    context("SUCCESS", "c")]}])
                result = getattr(self, command)()

                # Then
                self.assertSucceeded(result)
                self.assertOneMergeCall(self.pushed())
                self.assertState(1, "done", "shipped")


class WaitAndStateTests(VerdictTestCase):  # R5-B6
    def test_given_a_check_that_appears_after_50_seconds_when_shipped_then_it_merges_without_asking_about_actions(self):
        for name, empty in {"empty": EMPTY, "null": {"rollup": None}}.items():
            with self.subTest(rollup=name):
                self.setUp()
                self.fix()
                self.sandbox.script_gh(views=[empty] * 5 + [{}])
                started = self.now()

                result = self.ship()

                self.assertMerged(result)
                self.assertEqual([call["clock"] - started for call in self.checks_read()], [0, 10, 20, 30, 40, 50])
                self.assertEqual(self.api_calls(), [])

    def test_given_no_check_and_no_workflow_when_60_seconds_passed_then_it_merges_and_says_so(self):
        for name, empty in {"empty": EMPTY, "null": {"rollup": None}}.items():
            with self.subTest(rollup=name):
                self.setUp()
                self.fix()
                self.sandbox.script_gh(views=[empty])
                started = self.now()

                result = self.ship()

                self.assertMerged(result, NO_WORKFLOWS + ONE_TEST)
                self.assertEqual(self.gh("pr", "merge")[0]["clock"] - started, 60)
                self.assertEqual(self.api_calls(), [PERMISSIONS_CALL, WORKFLOWS_CALL])

    def test_given_an_earlier_pull_request_a_day_old_when_shipped_then_the_new_one_still_waits_60_seconds(self):
        # Given the item's record of an earlier pull request
        self.fix()
        opened = datetime.fromtimestamp(self.now() - 86400).astimezone().isoformat(timespec="seconds")
        self.edit_item(1, pr={"number": 41, "url": "https://github.com/example/pull/41", "state": "CLOSED",
                              "by_loop": True, "opened_at": opened})
        self.sandbox.script_gh(views=[EMPTY])
        started = self.now()

        # When
        result = self.ship()

        # Then
        self.assertMerged(result, NO_WORKFLOWS + ONE_TEST)
        self.assertEqual(self.gh("pr", "merge")[0]["clock"] - started, 60)
        self.assertEqual(self.opened_at(), started)

    def test_given_a_merge_state_that_forbids_it_when_every_check_is_green_then_it_is_left_as_blocked(self):
        no_state = "GitHub gives no merge state the loop knows"
        cases = {
            **{state: ({"state": state}, [f"GitHub reports the pull request as {state.lower()}"])
               for state in ("BLOCKED", "BEHIND", "DIRTY", "DRAFT")},
            "NEW_STATE": ({"state": "NEW_STATE"}, [no_state, "GitHub reports the pull request as new_state"]),
            "null": ({"state": None}, [no_state]),
            "missing": ({"omit": ["mergeStateStatus"]}, [no_state]),
        }
        for name, (reply, details) in cases.items():
            with self.subTest(state=name):
                self.setUp()
                self.fix()
                self.sandbox.script_gh(views=[reply])

                result = self.ship()

                self.assertLeftOpen(result, "github-blocked", *map(self.awaiting_manual, details))

    def test_given_an_unknown_merge_state_for_over_a_minute_when_shipped_then_it_reads_again_then_leaves_it(self):
        self.fix()
        self.sandbox.script_gh(views=[{"state": "UNKNOWN"}])
        started = self.now()

        result = self.ship()

        self.assertLeftOpen(result, "github-blocked",
                            self.awaiting_manual("GitHub reports the pull request as unknown"),
                            self.awaiting_manual("GitHub gives no merge state the loop knows"))
        self.assertEqual([call["clock"] - started for call in self.checks_read()], [0, 10, 20, 30, 40, 50, 60])

    def test_given_an_unknown_merge_state_that_turns_clean_when_shipped_then_it_merges(self):
        self.fix()
        self.sandbox.script_gh(views=[{"state": "UNKNOWN"}, {}])

        result = self.ship()

        self.assertMerged(result)
        self.assertEqual(len(self.checks_read()), 2)

    def test_given_a_head_that_moved_when_every_check_is_green_then_it_is_left_as_blocked(self):
        self.fix()
        self.sandbox.script_gh(views=[{"head": "a" * 40}])

        result = self.ship()

        detail = f"its head on GitHub isn't {self.pushed()[:12]}"
        self.assertLeftOpen(result, "github-blocked", self.awaiting_manual(detail))

    def test_given_a_state_that_allows_a_merge_when_every_check_is_green_then_it_merges(self):
        for state in ("CLEAN", "HAS_HOOKS", "UNSTABLE"):
            with self.subTest(state=state):
                self.setUp()
                self.fix()
                self.sandbox.script_gh(views=[{"state": state}])

                result = self.ship()

                self.assertMerged(result)
                self.assertEqual(len(self.checks_read()), 1)


class ActionsTests(VerdictTestCase):  # R5-B6a, O69
    def ship_without_checks(self, permissions, listed, patches=None):
        self.setUp()
        self.fix()
        replies = {"views": [EMPTY], "workflows": listed}
        if permissions is not None:
            replies["permissions"] = permissions
        self.sandbox.script_gh(**replies)
        self.started = self.now()
        return self.ship(patches)

    def assertWaits(self, result, detail):
        self.assertLeftOpen(result, "waiting-for-checks", self.awaiting_checks(detail))

    def assertNothingPrintedOfFailure(self, result):
        for text in ("403", "Must have admin", "timed out", "Timeout"):
            self.assertNotIn(text, result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")

    def test_given_actions_turned_off_when_shipped_then_it_merges_at_60_seconds_without_reading_the_list(self):
        result = self.ship_without_checks({"body": {"enabled": False}}, ACTIVE)

        self.assertMerged(result, ACTIONS_OFF + ONE_TEST)
        self.assertEqual(self.gh("pr", "merge")[0]["clock"] - self.started, 60)
        self.assertEqual(self.api_calls(), [PERMISSIONS_CALL])

    def test_given_no_definite_off_when_shipped_then_the_workflow_list_decides_and_nothing_else_is_said(self):
        answers = {
            "on": ({"body": {"enabled": True}}, None), "a string": ({"body": {"enabled": "false"}}, None),
            "null": ({"body": {"enabled": None}}, None), "missing": ({"body": {}}, None),
            "refused": ({"fail": "gh: Must have admin rights to Repository. (HTTP 403)"}, None),
            "hanging": ({"sleep": 6}, {"loop.improve.ACTIONS_TIMEOUT_SECONDS": 2}),
            "a list": ({"body": []}, None),
        }
        for name, (reply, patches) in answers.items():
            with self.subTest(enabled=name):
                result = self.ship_without_checks(reply, ACTIVE, patches)

                self.assertWaits(result, WAITS_ACTIVE)
                self.assertNothingPrintedOfFailure(result)
                self.assertEqual(self.api_calls(), [PERMISSIONS_CALL, WORKFLOWS_CALL])
        with self.subTest(enabled="refused, no workflow"):
            result = self.ship_without_checks(answers["refused"][0], workflows())
            self.assertMerged(result, NO_WORKFLOWS + ONE_TEST)
            self.assertNothingPrintedOfFailure(result)

    def test_given_an_active_or_unreadable_list_when_shipped_then_it_waits_and_merges_after_an_hour(self):
        lists = {
            "one active": (ACTIVE, WAITS_ACTIVE, None),
            "refused": ({"fail": "gh: Must have admin rights to Repository. (HTTP 403)"}, WAITS_UNREAD, None),
            "hanging": ({"sleep": 6}, WAITS_UNREAD, {"loop.improve.ACTIONS_TIMEOUT_SECONDS": 2}),
            "a list": ({"body": []}, WAITS_UNREAD, None),
            "101 workflows": (workflows(*["disabled_manually"] * 100, total=101), WAITS_UNREAD, None),
        }
        for name, (listed, detail, patches) in lists.items():
            with self.subTest(list=name):
                # Given / When
                result = self.ship_without_checks({"body": {"enabled": True}}, listed, patches)

                # Then
                self.assertWaits(result, detail)
                self.assertNothingPrintedOfFailure(result)
                if name not in ("one active", "a list"):
                    continue
                opened = self.opened_at()
                self.assertEqual(opened, self.started)
                # Just short of 59 minutes, so that a 60 s wait can't reach the hour.
                self.set_clock(opened + 59 * 60 - 1)
                self.assertWaits(self.ship(), detail)
                self.set_clock(opened + 61 * 60)
                self.assertMerged(self.ship(), NEVER_APPEARED + ONE_TEST)
                self.assertEqual(self.gh("pr", "merge")[0]["clock"], opened + 61 * 60)

    def test_given_only_disabled_workflows_when_shipped_then_it_merges_at_60_seconds(self):
        result = self.ship_without_checks(None, workflows("disabled_manually", "disabled_manually"))

        self.assertMerged(result, NO_WORKFLOWS + ONE_TEST)
        self.assertEqual(self.gh("pr", "merge")[0]["clock"] - self.started, 60)

    def test_given_a_head_that_moves_during_the_actions_read_when_shipped_then_github_refuses_the_merge(self):
        # Given a pull request whose head moves as ship asks whether Actions is on
        self.fix()
        self.sandbox.script_gh(views=[EMPTY], permissions={"body": {"enabled": False}, "move_head": "a" * 40})

        # When
        result = self.ship()

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        pushed = fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}")
        self.assertOneMergeCall(pushed)
        self.assertIn("; branch kept", self.line(result))
        self.assertEqual([entry["state"] for entry in self.sandbox.prs()], ["OPEN"])
        self.assertEqual(self.entry()["pushed_sha"], pushed)

        # And the next ship sees the other head.
        again = self.ship()
        self.assertLeftOpen(again, "github-blocked",
                            self.awaiting_manual(f"its head on GitHub isn't {pushed[:12]}"))


class MissingOrFailingGhTests(VerdictTestCase):  # R5-B6b
    def remove_gh(self):
        (self.sandbox.bin / "gh").unlink()

    def test_given_no_gh_or_no_login_when_shipped_then_it_pushes_and_merges_nothing(self):
        for gh in ("missing", "without a login"):
            for command in ("ship", "ship_one"):
                with self.subTest(gh=gh, command=command):
                    self.setUp()
                    self.fix()
                    env = {}
                    if gh == "missing":
                        self.remove_gh()
                    else:
                        env = {"STUB_GH_LOGIN": "none"}

                    result = getattr(self, command)(**env)

                    self.assertSucceeded(result)
                    self.assertEqual(self.line(result), NO_LOGIN_PUSH + ONE_TEST)
                    self.assertIsNotNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))
                    self.assertEqual({tuple(call["argv"][:2]) for call in self.sandbox.gh_calls()}
                                     - {("auth", "token")}, set())

    def test_given_a_pull_request_gh_opened_when_gh_or_its_login_is_gone_then_nothing_changes(self):
        for gh in ("missing", "without a login"):
            with self.subTest(gh=gh):
                self.setUp()
                self.open_pull_request_left_waiting()
                before = self.item(1), self.entry(), self.sandbox.prs()
                env = {}
                if gh == "missing":
                    self.remove_gh()
                else:
                    env = {"STUB_GH_LOGIN": "none"}

                result = self.ship(**env)

                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(self.line(result), f"failed: {NOT_SIGNED_IN}{ONE_TEST}")
                self.assertEqual((self.item(1), self.entry(), self.sandbox.prs()), before)
                self.assertEqual(self.gh("pr", "merge"), [])

    def assertChecksUnread(self, result, message=""):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        line = self.line(result)
        self.assertTrue(line.startswith(f"failed: GitHub's checks can't be read: {message}"), line)
        # gh's message may take more than one line.
        self.assertIn(f"; merge {URL} on GitHub, or run improve ship again", result.stdout)
        self.assertEqual(self.gh("pr", "merge"), [])
        self.assertEqual([entry["state"] for entry in self.sandbox.prs()], ["OPEN"])
        self.assertIsNotNone(self.entry())

    def test_given_gh_removed_during_the_wait_when_shipped_then_the_checks_cannot_be_read(self):
        self.fix()
        self.sandbox.script_gh(views=[{"rollup": [], "remove": str(self.sandbox.bin / "gh")}])

        result = self.ship()

        self.assertChecksUnread(result)

    def test_given_a_checks_read_that_fails_when_shipped_then_nothing_is_merged(self):
        failures = {
            "network": ({"fail": "error connecting to api.github.com"}, "error connecting to api.github.com"),
            "502": ({"fail": "HTTP 502"}, "HTTP 502"),
            "GitHub": ({"fail": "GraphQL: Something went wrong"}, "GraphQL: Something went wrong"),
            "not JSON": ({"raw": "x"}, ""),
        }
        for name, (reply, message) in failures.items():
            with self.subTest(read=name):
                self.setUp()
                self.fix()
                self.sandbox.script_gh(views=[reply])

                result = self.ship()

                self.assertEqual(len(self.checks_read()), 1)
                self.assertChecksUnread(result, message)
                self.assertTrue(self.line(result).endswith(ONE_TEST), self.line(result))

    def test_given_a_gh_that_refuses_the_head_flag_when_shipped_then_the_merge_fails_once(self):
        self.fix()
        self.sandbox.script_gh(merge={"fail": "unknown flag: --match-head-commit"})

        result = self.ship()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertOneMergeCall(self.pushed())
        self.assertIn("; branch kept", self.line(result))
        self.assertEqual(self.sandbox.prs()[0]["state"], "OPEN")
        self.assertIsNotNone(self.entry())


class ForbiddenChecksTests(VerdictTestCase):  # R5-B6c and R5-B11, O95
    def assertMergedUnread(self, result, count, started):
        self.assertMerged(result, MERGED_UNREAD + count)
        self.assertEqual(len(self.checks_read()), 1)
        self.assertEqual(self.api_calls(), [])
        self.assertEqual(self.now(), started, "ship waited")
        calls = [call["argv"][:2] for call in self.sandbox.gh_calls()[self.seen:]]
        self.assertEqual(calls.index(["pr", "merge"]),
                         max(index for index, call in enumerate(calls[:calls.index(["pr", "merge"])])
                             if call == ["pr", "view"]) + 1)

    def test_given_checks_the_login_cannot_read_when_ship_opens_the_pull_request_then_it_merges_at_once(self):
        for message in REFUSALS:
            for case in ("ready fix", "entry without a pull request", "ship id of a script fix"):
                with self.subTest(case=case, message=message):
                    self.setUp()
                    self.fix(SCRIPT_FIX if case == "ship id of a script fix" else None)
                    if case == "entry without a pull request":
                        fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
                    self.sandbox.script_gh(views=[{"fail": message}])
                    started = self.now()

                    result = self.ship_one() if case.startswith("ship id") else self.ship()

                    self.assertMergedUnread(result, ONE_TEST, started)

    def test_given_no_check_yet_and_then_a_refused_read_when_shipped_then_it_merges_with_the_flag(self):
        self.fix()
        self.sandbox.script_gh(views=[EMPTY, {"fail": REFUSALS[0]}])

        result = self.ship()

        self.assertMerged(result, MERGED_UNREAD + ONE_TEST)
        self.assertEqual(len(self.checks_read()), 2)
        self.assertEqual(self.api_calls(), [])

    def test_given_an_open_pull_request_and_checks_the_login_cannot_read_when_shipped_then_nothing_merges(self):
        for message in REFUSALS:
            for command in ("ship", "ship_one"):
                with self.subTest(command=command, message=message):
                    self.setUp()
                    self.open_pull_request_left_waiting()
                    self.sandbox.script_gh(views=[{"fail": message}])

                    result = getattr(self, command)()

                    self.assertLeftOpen(result, "pull-request-open")
                    self.assertEqual(self.line(result), self.awaiting_manual(UNREAD_CHECKS))
                    self.assertEqual(len(self.checks_read()), 1)

    def test_given_a_merge_github_refuses_when_shipped_again_then_it_stays_open_and_says_why(self):
        # Given the first ship, whose merge GitHub refuses
        self.fix()
        self.sandbox.script_gh(views=[{"fail": REFUSALS[0]}],
                               merge={"fail": "GraphQL: Base branch policy prohibits the merge"})
        first = self.ship()
        self.assertEqual(first.returncode, 1, first.stdout + first.stderr)
        self.assertOneMergeCall(self.pushed())
        self.assertIn("; branch kept", self.line(first))
        self.assertEqual(self.sandbox.prs()[0]["state"], "OPEN")

        # When / Then
        for number, command in enumerate((self.ship, self.ship, self.ship_one), 2):
            with self.subTest(ship=number):
                result = command()
                self.assertLeftOpen(result, "pull-request-open")
                self.assertEqual(self.line(result), self.awaiting_manual(UNREAD_CHECKS))
                self.assertEqual(len(self.checks_read()), 1)


class OpenPullRequestSettlingTests(VerdictTestCase):  # R5-B7, N7
    def test_given_its_own_pull_request_left_for_its_checks_when_they_are_green_then_plain_ship_merges(self):
        first = self.open_pull_request_left_waiting()
        self.assertLeftOpen(first, "waiting-for-checks", self.awaiting_checks("ci is still running"))
        self.sandbox.script_gh()

        result = self.ship()

        self.assertMerged(result)
        self.assertEqual(len(self.checks_read()), 1)
        self.assertEqual(self.gh("pr", "create"), [])

    def published(self, files=None, pull_request=True, **entry_fields):
        """A fix an earlier run pushed, with its published.json entry changed by these fields (None drops one)."""
        self.fix(files)
        head = fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        if pull_request:
            self.sandbox.seed_pr(BRANCH, "OPEN", head_oid=head)
        entries = fixtures.read_published(self.sandbox)
        entry = {**entries[f"{PLUGIN}/{BRANCH}"], **entry_fields}
        entries[f"{PLUGIN}/{BRANCH}"] = {key: value for key, value in entry.items() if value is not None}
        fixtures.published_file(self.sandbox).write_text(json.dumps(entries), encoding="utf-8")
        return head

    def test_given_an_unattended_entry_when_shipped_then_it_is_left_for_the_user_to_read(self):
        for pull_request, count in ((True, UNKNOWN_COUNT), (False, ONE_TEST)):
            with self.subTest(pull_request=pull_request):
                self.setUp()
                self.published(pull_request=pull_request, unattended=True)

                result = self.ship()

                self.assertSucceeded(result)
                self.assertEqual(self.gh("pr", "merge"), [])
                self.assertEqual(len(self.gh("pr", "create")), 0 if pull_request else 1)
                self.assertEqual(self.line(result), f"pull request open: {URL}; read it, then merge it there or run "
                                                    f"improve ship 1{count}")
                self.assertIs(self.entry().get("unattended"), True)
                self.assertEqual([entry["state"] for entry in self.sandbox.prs()], ["OPEN"])

    def test_given_a_ready_fix_the_separate_review_turned_down_when_shipped_then_it_is_skipped(self):
        self.fix()
        change = self.item(1)["change"]
        gate = {"head": change["head"], "sha": change["head"], "verdict": "changes-required",
                "findings": ["The step is unclear."], "at": "2026-12-20T10:00:00+00:00"}
        self.edit_item(1, change={**change, "gate": gate}, reason="gate-changes-requested")

        result = self.ship()

        self.assertSucceeded(result)
        self.assertEqual(self.line(result), "skipped: the separate review asked for changes; see improve show 1, then "
                                            "improve ship 1; ship ran no tests")
        self.assertNotShipped()

    def assertNotMerged(self, result):
        self.assertSucceeded(result)
        self.assertEqual(self.gh("pr", "merge"), [])
        self.assertEqual([entry["state"] for entry in self.sandbox.prs()], ["OPEN"])
        self.assertIsNotNone(self.entry())

    def test_given_a_pushed_script_change_when_everything_is_green_then_it_is_not_merged_whatever_the_head_is(self):
        with self.subTest(head="the pushed commit"):
            self.published(SCRIPT_FIX)
            result = self.ship()
            self.assertNotMerged(result)
            line = self.line(result)
            self.assertTrue(line.startswith(f"awaiting manual merge: {URL}; reason: "), line)
            self.assertIn("scripts/x.sh", line)
        with self.subTest(head="a commit with an allowed change only"):
            self.setUp()
            self.published(SCRIPT_FIX)
            other = fixtures.create_branch(self.sandbox, self.clone, acceptance.loop_branch(PLUGIN, 30),
                                           acceptance.manifests_and_guide("1.2.4"))
            # The user's repo keeps the commit, and no branch is ready.
            fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, acceptance.loop_branch(PLUGIN, 30))
            path = self.sandbox.gh_log.with_suffix(".prs.json")
            path.write_text(json.dumps([{**self.pull_request(), "headRefOid": other}]), encoding="utf-8")
            result = self.ship()
            self.assertNotMerged(result)
            self.assertIn(URL, result.stdout)

    def test_given_a_pushed_commit_that_cannot_be_read_when_shipped_then_it_is_not_merged(self):
        cant = "the pushed commit can't be read"
        for case in ("missing from the repo", "not recorded", "its read fails"):
            with self.subTest(case=case):
                self.setUp()
                if case == "missing from the repo":
                    self.published(pushed_sha="f" * 40)
                    path = self.sandbox.gh_log.with_suffix(".prs.json")
                    path.write_text(json.dumps([{**self.pull_request(), "headRefOid": "f" * 40}]), encoding="utf-8")
                elif case == "not recorded":
                    self.published(pushed_sha=None)
                else:
                    head = self.published()
                    # The commit stays, and its tree can't be read.
                    tree = fixtures.git(self.sandbox, self.repo, "rev-parse", f"{head}^{{tree}}").strip()
                    (self.repo / ".git" / "objects" / tree[:2] / tree[2:]).unlink()

                result = self.ship()

                # Only for the missing commit does the branch's tip differ from the published one with no commit to
                # count from.
                uncounted = "; local commits after it can't be counted" if case == "missing from the repo" else ""
                self.assertNotMerged(result)
                self.assertEqual(self.line(result), self.awaiting_manual(cant + uncounted, UNKNOWN_COUNT))


class SkippedChecksTests(VerdictTestCase):  # a commit message that asks GitHub to run no checks
    def ready(self, message, follow_up=None):
        self.setUp()
        self.prepared_branch(files=acceptance.manifests_and_guide("1.2.4"), message=message)
        if follow_up:
            fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {fixtures.GUIDE_PATH: "Clearer still.\n"},
                                       follow_up)
        self.status()
        self.sandbox.script_gh(views=[EMPTY])

    def test_given_a_skip_marker_in_any_of_the_fixs_messages_when_shipped_then_it_is_never_merged(self):
        subject = "Improve the guidance"
        cases = {
            **{marker: (f"{subject}\n\nWhy it changed {marker}.", None)
               for marker in ("[skip ci]", "[ci skip]", "[no ci]", "[skip actions]", "[actions skip]")},
            "in the subject": (f"{subject} [skip ci]", None),
            "trailer": (f"{subject}\n\nWhy it changed.\n\nskip-checks: true", None),
            "in a later commit": (subject, "Say it better [skip ci]"),
        }
        for name, (message, follow_up) in cases.items():
            with self.subTest(marker=name):
                self.ready(message, follow_up)

                result = self.ship()

                self.assertSucceeded(result)
                self.assertEqual(len(self.gh("pr", "create")), 1)
                self.assertEqual(self.gh("pr", "merge"), [])
                self.assertEqual(self.line(result),
                                 self.awaiting_manual(f"{SKIPPED_CHECKS}; the change needs a manual merge"))

                # And an hour later, with still no check.
                self.set_clock(self.now() + 3700)
                again = self.ship()
                self.assertSucceeded(again)
                self.assertEqual(self.gh("pr", "merge"), [])
                self.assertEqual(self.line(again), self.awaiting_manual(SKIPPED_CHECKS))
                self.assertEqual([entry["state"] for entry in self.sandbox.prs()], ["OPEN"])

    def test_given_a_message_that_only_resembles_a_skip_marker_when_shipped_then_it_merges_as_usual(self):
        self.ready("Improve the guidance\n\nDon't skip ci, and skip-checks: false stays. [skip the ci]")
        self.sandbox.script_gh()

        result = self.ship()

        self.assertMerged(result)


class UnreadableManifestTests(VerdictTestCase):  # N3: a failed read of the base's manifest is never "not the loop's"
    def break_manifest_read(self):
        """Fail git's read of the plugin manifest on origin's default branch, and nothing else."""
        main = fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main")
        install_stub_git(self.sandbox.bin, self.sandbox.root,
                         {"words": ["cat-file", "-p", f"{main}:.claude-plugin/plugin.json"], "fail": "fatal: broken"})

    def test_given_a_base_manifest_that_cannot_be_read_when_a_ready_fix_is_shipped_then_it_fails(self):
        self.fix()
        self.break_manifest_read()

        result = self.ship()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.line(result), f"failed: could not read .claude-plugin/plugin.json{ONE_TEST}")
        self.assertEqual(self.gh("pr", "merge"), [])

    def test_given_a_base_manifest_that_cannot_be_read_when_an_open_pull_request_is_settled_then_it_stays(self):
        self.open_pull_request_left_waiting()
        self.sandbox.script_gh()
        self.break_manifest_read()

        result = self.ship()

        self.assertLeftOpen(result, "pull-request-open", self.awaiting_manual("the pushed commit can't be read"))


class DismissalTests(VerdictTestCase):  # R5-B8 and R5-B9
    def assertStaysOpen(self, result, start):
        self.assertSucceeded(result)
        self.assertEqual(self.gh("pr", "merge"), [])
        self.assertEqual(self.line(result), f"{start}: {URL}{ONE_TEST}")
        self.assertEqual([entry["state"] for entry in self.sandbox.prs()], ["OPEN"])
        self.assertIsNotNone(self.entry())
        self.assertEqual(self.item(1)["state"], "dismissed")

    def test_given_a_dismissal_before_a_later_green_ship_when_shipped_then_the_pull_request_stays_open(self):
        # Given
        first = self.open_pull_request_left_waiting()
        self.assertLeftOpen(first, "waiting-for-checks")
        self.dismiss(1)
        self.sandbox.script_gh()

        # When
        result = self.ship()

        # Then
        self.assertEqual(len(self.checks_read()), 1)
        self.assertStaysOpen(result, "dismissed; the pull request stays open")

        # And `ship 1` refuses it.
        refused = self.ship_one()
        self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
        self.assertIn("#1 is dismissed", refused.stderr)
        self.assertEqual(self.gh("pr", "merge"), [])

    def test_given_a_dismissal_while_ship_waits_or_reads_when_it_would_merge_then_it_does_not(self):
        cases = {
            "the second checks read": {"views": [EMPTY, {"rollup": [], "run": None}, {}]},
            "the actions read": {"views": [EMPTY], "permissions": {"body": {"enabled": False}, "run": None}},
            "a refused checks read": {"views": [{"fail": REFUSALS[0], "run": None}]},
            "the wait of ship id": {"views": [EMPTY, {"rollup": [], "run": None}, {}]},
        }
        for name, replies in cases.items():
            with self.subTest(dismissed_in=name):
                # Given
                self.setUp()
                self.fix()
                for reply in [*replies["views"], replies.get("permissions", {})]:
                    if "run" in reply:
                        reply["run"] = self.dismissal()
                self.sandbox.script_gh(**replies)

                # When
                result = self.ship_one() if name == "the wait of ship id" else self.ship()

                # Then
                self.assertDismissed()
                self.assertStaysOpen(result, "dismissed while it shipped; the pull request stays open")


if __name__ == "__main__":
    unittest.main()
