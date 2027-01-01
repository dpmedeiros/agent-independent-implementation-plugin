"""An item whose repo isn't configured says so wherever it is listed, with the command that fixes it, and `improve ship`
names what it skipped.

The repo is dropped by editing config.toml, since `improve repos remove` deletes the repo's items. Nothing then stores
the checkout's path, so the command is expected with `<path>` as typed here. Wording other than the command, the repo's
name, item numbers and counts is left free.
"""

import json
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, write_executable  # noqa: E402
from terminal import run_on_terminal  # noqa: E402
from test_loop_acceptance import BRANCH, PLUGIN, item_document, loop_branch, merged_change, write_state  # noqa: E402
from test_loop_items_acceptance import OTHER_PLUGIN, ItemsTestCase  # noqa: E402

ADD = "improve repos add <path>"
IMPROVE = str(PLUGIN_ROOT / "loop" / "improve.py")


class UnconfiguredRepoTestCase(ItemsTestCase):
    def configure(self, *repos):
        """config.toml as the user's edit leaves it."""
        self.sandbox.write_config(list(repos), self.marketplace)

    def ready_fixes(self, count=1):
        """Prepare this many fixes for widget-plugin, list them once, and return their numbers."""
        for index in range(count):
            self.prepared_branch(*([loop_branch(PLUGIN, index)] if index else []))
        numbers = sorted(self.listed())
        self.assertEqual(len(numbers), count)
        return numbers

    def drop_widget_plugin(self):
        self.configure()

    def text_of(self, number, listing=None):
        """The item's row in the list and the indented lines under it."""
        if listing is None:
            result = self.improve()
            self.assertSucceeded(result)
            listing = result.stdout
        found = re.search(rf"(?m)^#{number} .*(?:\n[ \t]+.*)*", listing)
        self.assertIsNotNone(found, listing)
        return found.group(0)

    def hook_line(self):
        """SessionStart's message, run with a git that records that it was called."""
        called = self.sandbox.root / "hook-called-git"
        git = self.sandbox.bin / "git"
        real = git.read_text(encoding="utf-8")
        write_executable(git, f'#!/bin/sh\necho "$@" >> "{called}"\nexit 1\n')
        try:
            result = self.run_command("hooks/hook_start.py", env=self.hook_env())
        finally:
            write_executable(git, real)
        self.assertSucceeded(result)
        self.assertFalse(called.exists(), "the hook ran git")
        return json.loads(result.stdout)["systemMessage"] if result.stdout.strip() else ""

    def assertWaitsForRepo(self, line, count):
        what = "1 fix" if count == 1 else f"{count} fixes"
        self.assertRegex(line, rf"\b{what}\b[^,;]*\brepo\b")


class ListingTests(UnconfiguredRepoTestCase):
    def test_given_a_ready_fix_and_a_finding_of_a_dropped_repo_when_listed_then_each_says_how_to_add_it(self):
        (fix,) = self.ready_fixes()
        finding = self.seed()
        other = self.add_other_plugin()
        kept = self.seed(OTHER_PLUGIN)
        nowhere = self.seed(None)
        self.configure(other)

        listing = self.improve()

        self.assertSucceeded(listing)
        for number in (fix, finding):
            with self.subTest(number=number):
                self.assertIn(ADD, self.text_of(number, listing.stdout))
                self.assertIn(PLUGIN, self.text_of(number, listing.stdout))
        for number in (kept, nowhere):
            with self.subTest(unmarked=number):
                self.assertNotIn("repos add", self.text_of(number, listing.stdout))

    def test_given_a_dropped_repo_when_listed_as_json_then_only_its_items_are_marked_not_configured(self):
        (fix,) = self.ready_fixes()
        finding = self.seed()
        other = self.add_other_plugin()
        kept = self.seed(OTHER_PLUGIN)
        nowhere = self.seed(None)
        self.configure(other)

        items = self.listed()

        self.assertEqual({number: items[number].get("repo_configured") for number in (fix, finding)},
                         {fix: False, finding: False})
        for number in (kept, nowhere):
            self.assertIn(items[number].get("repo_configured", True), (True,))


class ShowTests(UnconfiguredRepoTestCase):
    def test_given_a_ready_fix_of_a_dropped_repo_when_shown_then_its_first_line_does_not_say_it_is_ready(self):
        (number,) = self.ready_fixes()
        self.drop_widget_plugin()

        result = self.improve("show", str(number))

        self.assertSucceeded(result)
        first = result.stdout.splitlines()[0]
        self.assertTrue(first.startswith(f"#{number} fix"), first)
        self.assertNotIn("ready to ship", first)
        self.assertIn("improve repos add", result.stdout)


class ShowTests(UnconfiguredRepoTestCase):
    def shown(self, number):
        result = self.improve("show", str(number))
        self.assertSucceeded(result)
        self.assertIn("not added to the loop", result.stdout)
        self.assertIn(ADD, result.stdout)
        return result.stdout

    def test_given_a_finding_of_a_dropped_repo_when_shown_then_it_says_how_to_add_it_and_offers_no_fix_run(self):
        number = self.seed()
        self.drop_widget_plugin()

        self.assertNotIn("run improve fix", self.shown(number))

    def test_given_a_prepared_fix_of_a_dropped_repo_when_shown_then_it_says_how_to_add_it(self):
        (number,) = self.ready_fixes()
        self.drop_widget_plugin()

        self.shown(number)


class HookCountTests(UnconfiguredRepoTestCase):
    def test_given_one_fix_of_a_dropped_repo_when_a_session_starts_then_it_waits_for_the_repo(self):
        self.ready_fixes()
        self.drop_widget_plugin()
        self.status()

        line = self.hook_line()

        self.assertNotIn("ready to ship", line)
        self.assertWaitsForRepo(line, 1)

    def test_given_two_such_fixes_and_one_ready_when_a_session_starts_then_they_are_counted_apart(self):
        self.ready_fixes(2)
        other = self.add_other_plugin()
        self.prepare_other_branch()
        self.configure(other)
        self.status()

        line = self.hook_line()

        self.assertIn("1 fix ready to ship", line)
        self.assertWaitsForRepo(line, 2)


class ShipTests(UnconfiguredRepoTestCase):
    def assertNamesSkipped(self, output, *numbers):
        self.assertIn("improve repos add", output)
        self.assertIn(PLUGIN, output)
        for number in numbers:
            self.assertRegex(output, rf"#{number}\b")

    def test_given_only_fixes_of_a_dropped_repo_when_shipped_then_they_are_named_and_ship_exits_1(self):
        numbers = self.ready_fixes(2)
        self.drop_widget_plugin()
        before = self.items()

        result = self.improve("ship")

        # 1 is what ship returns today when a configured repo can't be read.
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNamesSkipped(result.stdout + result.stderr, *numbers)
        self.assertEqual(self.sandbox.prs(), [])
        self.assertEqual(self.items(), before)

    def test_given_a_ready_fix_in_a_configured_repo_too_when_shipped_then_it_ships_and_the_other_is_named(self):
        (skipped,) = self.ready_fixes()
        other = self.add_other_plugin()
        self.prepare_other_branch()
        self.status()
        self.configure(other)

        result = self.improve("ship")

        self.assertEqual(len(self.sandbox.prs()), 1, result.stdout + result.stderr)
        self.assertNamesSkipped(result.stdout + result.stderr, skipped)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_given_an_open_pull_request_of_a_dropped_repo_when_shipped_then_it_is_named(self):
        pull_request = {"number": 41, "url": "https://github.com/acme/widget-plugin/pull/41", "state": "OPEN",
                        "by_loop": True, "opened_at": "2026-12-20T10:00:00+00:00"}
        write_state(self.sandbox, item_document(6, "waiting", reason="pull-request-open",
                                                change=merged_change("5" * 40), pr=pull_request))
        self.drop_widget_plugin()

        result = self.improve("ship")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNamesSkipped(result.stdout + result.stderr, 6)

    def test_given_only_a_finding_and_a_dismissed_fix_of_a_dropped_repo_when_shipped_then_nothing_was_skipped(self):
        (fix,) = self.ready_fixes()
        self.dismiss(fix)
        self.seed()
        self.drop_widget_plugin()

        result = self.improve("ship")

        self.assertSucceeded(result)
        self.assertNotIn("repos add", result.stdout + result.stderr)


class FixRefusalTests(UnconfiguredRepoTestCase):
    def test_given_a_finding_of_a_dropped_repo_when_fixed_then_it_is_refused_with_the_command(self):
        number = self.seed()
        self.drop_widget_plugin()

        result = run_on_terminal([sys.executable, IMPROVE, "fix", str(number)], self.sandbox.env(),
                                 self.sandbox.root, "y\n")

        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 2, output)
        self.assertIn("improve repos add", output)
        self.assertEqual(self.sandbox.claude_runs(), [])


class RepoAddedAgainTests(UnconfiguredRepoTestCase):
    def assertNormal(self, number):
        self.assertNotIn("repos add", self.text_of(number))
        self.assertIn(self.listed()[number].get("repo_configured", True), (True,))

    def test_given_the_config_edited_back_when_listed_then_no_mark_is_left(self):
        (number,) = self.ready_fixes()
        self.drop_widget_plugin()
        self.assertIn(ADD, self.text_of(number))

        self.configure(self.repo)

        self.assertNormal(number)
        line = self.hook_line()
        self.assertIn("1 fix ready to ship", line)
        self.assertNotRegex(line, r"\brepo\b")

    def test_given_repos_add_when_the_next_session_starts_then_the_fix_is_ready_again(self):
        (number,) = self.ready_fixes()
        self.drop_widget_plugin()
        self.assertWaitsForRepo((self.status(), self.hook_line())[1], 1)

        added = run_on_terminal([sys.executable, IMPROVE, "repos", "add", str(self.repo)], self.sandbox.env(),
                                self.sandbox.root, "y\n")
        self.assertEqual(added.returncode, 0, added.stdout + added.stderr)
        line = self.hook_line()  # Before any other loop command.

        self.assertIn("1 fix ready to ship", line)
        self.assertNotRegex(line, r"\brepo\b")
        self.assertNormal(number)
        self.assertSucceeded(self.improve("ship"))
        self.assertEqual(len(self.sandbox.prs()), 1)


if __name__ == "__main__":
    unittest.main()
