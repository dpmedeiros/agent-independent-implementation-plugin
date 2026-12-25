"""Black-box acceptance tests for the work of the user's that `improve ship` must keep.

Ship works in two repositories the user may be working in at the same time: the plugin's and the marketplace's. Each
test runs the real command against scratch repositories and then looks at what the user would find there. What the user
does during a ship happens at a known point of it: in the fix's own tests, in the gh stand-in's `pr merge`, which runs
before the marketplace is changed, or in a program that git starts.

S-n names a rule of release 0.5.4 in docs/design/improvement-loop-redesign.md.
"""

import json
from pathlib import Path
import re
import shlex
import signal
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import REAL_GIT, SUPPORT, read_json_lines, run, write_executable  # noqa: E402
from run_directory_git import install_run_directory_git  # noqa: E402
from test_loop_acceptance import BRANCH, PLUGIN, calls_named, loop_branch  # noqa: E402
from test_loop_items_acceptance import AGENT_CHANGE, SKILL_CHANGE  # noqa: E402
from test_loop_recovery_acceptance import RecoveryTestCase  # noqa: E402

MARKETPLACE = fixtures.MARKETPLACE_NAME
MARKETPLACE_FILE = ".claude-plugin/marketplace.json"
README = "README.md"
KEPT_NAMES = SUPPORT / "kept_names"
TITLE_LIMIT = 256
SECOND_BRANCH = loop_branch(PLUGIN, 1)
SECOND_CHANGE = {fixtures.GUIDE_PATH: "# Widget\n\nFirst line, improved.\nSecond line.\n"}
# What a checkout's user can see change, apart from the files' contents: where HEAD is, every local branch, what is
# staged and what is modified.
STATE_COMMANDS = (
    ("rev-parse", "HEAD"), ("rev-parse", "--symbolic-full-name", "HEAD"), ("for-each-ref", "refs/heads"),
    ("ls-files", "--stage"), ("status", "--porcelain"),
)


def git_line(checkout, *arguments):
    """One line of shell that runs git in a checkout."""
    return shlex.join([REAL_GIT, "-C", str(checkout), *arguments])


def write_line(path, text):
    """One line of shell that writes a file."""
    return f"printf %s {shlex.quote(text)} > {shlex.quote(str(path))}"


def option(argv, name):
    """The value of an option in a command's arguments, or None when it isn't there."""
    return argv[argv.index(name) + 1] if name in argv else None


class KeepsWorkTestCase(RecoveryTestCase):
    """A plugin repo and a marketplace, with the user's actions as shell commands and a ship that can be killed."""

    def setUp(self):
        super().setUp()
        self.area = self.sandbox.state / "ship-tmp"
        self.ship_pid = self.sandbox.root / "ship.pid"
        self.add_to_marketplace({README: "# Plugins\n", ".gitignore": "*.local\n"})

    # The user

    def add_to_marketplace(self, files):
        """Publish files on the marketplace's main and bring the user's checkout level with it."""
        fixtures.push_upstream_commit(self.sandbox, MARKETPLACE, files)
        fixtures.git(self.sandbox, self.marketplace, "pull", "-q", "--ff-only", "origin", "main")

    def user_command(self, *lines):
        """The command that runs these lines of shell with the user's own environment, stopping at a failure."""
        settings = [f"{name}={value}" for name, value in self.sandbox.env().items()]
        return ["/usr/bin/env", "-i", *settings, "/bin/sh", "-ec", "\n".join(lines)]

    def state_lines(self, checkout):
        return [git_line(checkout, *command) for command in STATE_COMMANDS]

    def state_of(self, checkout):
        """The checkout's state as text; one that git can't read comes back as git's message."""
        result = run(self.user_command(*self.state_lines(checkout)), env=self.sandbox.env())
        return result.stdout + result.stderr

    def ship_while_user(self, checkout, *lines):
        """Ship while the user does this just before the fix is merged. Return the result and the checkout's state as
        the user left it."""
        left = self.sandbox.root / "state-the-user-left.txt"
        record = "{ " + "; ".join(self.state_lines(checkout)) + f"; }} > {shlex.quote(str(left))}"
        result = self.ship_with_hook("pr merge", self.user_command(*lines, record))
        return result, left.read_text(encoding="utf-8")

    def commit_on_branch(self, branch=BRANCH):
        """Commit work of the user's on a new local branch and leave main checked out. Return the commit."""
        fixtures.git(self.sandbox, self.repo, "switch", "-q", "-c", branch, "origin/main")
        fixtures.write_files(self.repo, {"docs/mine.md": "My own work.\n"})
        sha = fixtures.commit_all(self.sandbox, self.repo, "My own work")
        fixtures.git(self.sandbox, self.repo, "switch", "-q", "main")
        return sha

    def add_worktree(self, name, *arguments):
        """Add a linked worktree of the plugin repo that holds a file git ignores. Return its path."""
        with open(self.repo / ".git" / "info" / "exclude", "a", encoding="utf-8") as exclude:
            exclude.write("*.local\n")
        worktree = self.sandbox.root / "elsewhere" / name
        fixtures.git(self.sandbox, self.repo, "worktree", "add", "-q", *arguments[:-1], str(worktree), arguments[-1])
        fixtures.write_files(worktree, {"settings.local": "mine\n"})
        return worktree

    def branch_settings(self):
        """What the plugin repo's own configuration says about branches, such as what each one tracks."""
        listing = fixtures.git(self.sandbox, self.repo, "config", "--local", "--list")
        return [line for line in listing.splitlines() if line.startswith("branch.")]

    # The fix and the ship

    def fix_whose_tests(self, *lines):
        """Prepare a fix that merges by itself and whose own tests run these lines of Python once in each ship."""
        body = "".join(f"        {line}\n" for line in lines)
        return self.prepared_branch(files={**SKILL_CHANGE, "tests/test_acts.py": (
            "import os\nimport signal\nimport subprocess\nimport unittest\n\n\nclass Acts(unittest.TestCase):\n"
            f"    def test_acts(self):\n{body}")})

    def killable_ship(self):
        """Ship after writing the command's process id to a file, for whatever kills it."""
        command = ["/bin/sh", "-c", 'echo $$ > "$0"; exec "$@"', str(self.ship_pid), *self.improve_command("ship")]
        return run(command, env=self.sandbox.env(), cwd=self.sandbox.root, timeout=180)

    def kill_ship_script(self):
        """A shell script that kills the ship and then fails."""
        return f'#!/bin/sh\nread -r pid < {shlex.quote(str(self.ship_pid))}\nkill -9 "$pid"\nexit 1\n'

    def assertKilled(self, result):
        self.assertEqual(result.returncode, -signal.SIGKILL, result.stdout + result.stderr)

    def refuse_pushes(self, name):
        """Make an origin refuse pushes until the returned file is deleted."""
        flag = self.sandbox.root / f"refuse-pushes-to-{name}"
        flag.touch()
        fixtures.reject_pushes_while(self.sandbox, name, flag)
        return flag

    # What is there afterwards

    def origin_main_of(self, name):
        return fixtures.origin_ref(self.sandbox, name, "refs/heads/main")

    def files_on_origin(self, commit="main"):
        return fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, PLUGIN), "ls-tree", "-r", "--name-only",
                            commit).splitlines()

    def pushed_files(self):
        """The files of the commit that ship pushed for the only pull request."""
        self.assertEqual(len(self.sandbox.prs()), 1)
        return self.files_on_origin(self.sandbox.prs()[0]["headRefOid"])

    def own_entries(self, checkout):
        """The worktrees under ship's test area that a repository still lists."""
        return [path for path in fixtures.worktree_paths(self.sandbox, checkout)
                if path.is_relative_to(self.area.resolve())]

    def run_directories(self):
        return sorted(path.name for path in self.area.iterdir())

    def assertStates(self, *states):
        """The pull requests opened so far are in these states, oldest first."""
        self.assertEqual([entry["state"] for entry in self.sandbox.prs()], list(states))

    def assertShipped(self, result):
        self.assertSucceeded(result)
        self.assertStates("MERGED")
        self.assertIn("Prefer the shorter form.", fixtures.origin_file(self.sandbox, PLUGIN, fixtures.SKILL_PATH))
        self.assertIsNone(fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH))
        self.assertEqual(fixtures.read_published(self.sandbox), {})

    def assertPinAlone(self, before, document):
        """The marketplace's origin got one commit on the main it had, which changes nothing but the pin."""
        document["plugins"][0]["source"]["sha"] = self.origin_main_of(PLUGIN)
        self.assertEqual(self.marketplace_document(), document)
        self.assertEqual(fixtures.origin_ref(self.sandbox, MARKETPLACE, "main^"), before)
        changed = fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, MARKETPLACE), "diff", "--name-only",
                               "main^", "main")
        self.assertEqual(changed, MARKETPLACE_FILE)

    def assertCheckoutLeft(self, result, reason):
        """The outcome says that the marketplace checkout was left as it was, and why."""
        note = f"; left the marketplace checkout {self.marketplace} as it was: "
        self.assertIn(note, result.stdout)
        self.assertRegex(result.stdout.split(note, 1)[1], reason)


class WorktreeEntryTests(KeepsWorkTestCase):
    """S-3: ship drops the entry of its own worktree and no other."""

    def assertMovedWorktreeSurvives(self, checkout):
        # Given a linked worktree with a staged file, whose folder has the name that ship gives its own.
        worktree = self.sandbox.root / "elsewhere" / "worktree"
        fixtures.git(self.sandbox, checkout, "worktree", "add", "-q", "-b", "my-work", str(worktree), "origin/main")
        fixtures.write_files(worktree, {"staged.txt": "mine\n"})
        fixtures.git(self.sandbox, worktree, "add", "staged.txt")
        before = self.own_state_of(worktree)
        self.assertEqual(before[-1], "A  staged.txt")
        moved = worktree.rename(self.sandbox.root / "moved-away")
        self.prepared_branch()

        # When
        result = self.improve("ship")
        moved.rename(worktree)

        # Then
        self.assertShipped(result)
        self.assertEqual(self.own_state_of(worktree), before)
        self.assertEqual((self.own_entries(self.repo), self.own_entries(self.marketplace)), ([], []))

    def own_state_of(self, worktree):
        """The worktree's state in lines, without main, which ship may move forward in the marketplace checkout."""
        return [line for line in self.state_of(worktree).splitlines() if not line.endswith("refs/heads/main")]

    def test_given_a_plugin_worktree_that_was_moved_away_when_shipped_then_it_works_once_it_is_back(self):
        self.assertMovedWorktreeSurvives(self.repo)

    def test_given_a_marketplace_worktree_that_was_moved_away_when_shipped_then_it_works_once_it_is_back(self):
        self.assertMovedWorktreeSurvives(self.marketplace)


class RunDirectoryTests(KeepsWorkTestCase):
    """S-3: after a fix's tests ran in a run directory, git is never given its name while something is there."""

    KEPT_FILE = "notes.md"  # docs/notes.md is in every worktree of the plugin repo and not in the marketplace.

    def setUp(self):
        super().setUp()
        self.git_log = install_run_directory_git(self.sandbox, self.area, REAL_GIT)

    def prepare_fix(self, *lines):
        """Prepare a fix whose tests note in git's log, in order with the calls, which directory they run in."""
        note = f"open({str(self.git_log)!r}, 'a').write('{{\"tests\": \"' + os.path.realpath('.') + '\"}}\\n')"
        self.fix_whose_tests(note, *lines)

    def ship_keeping(self, *prefixes):
        """Ship while files and folders whose names start like this can be neither removed nor renamed."""
        return self.improve("ship", PYTHONPATH=str(KEPT_NAMES), STUB_KEPT_PREFIXES=json.dumps(prefixes))

    def assertNoGitOnExistingRunDirectory(self):
        """Return the run directory the tests ran in, after checking the calls that came after them."""
        calls = read_json_lines(self.git_log)
        start = next((index for index, call in enumerate(calls) if "tests" in call), None)
        self.assertIsNotNone(start, "the fix's tests never ran")
        directory = str(Path(calls[start]["tests"]).parent)
        later = [call for call in calls[start:] if "argv" in call]
        self.assertTrue(any(directory in call["existing"] for call in calls[:start]), "the log misses run directories")
        self.assertTrue(later, "git ran nothing after the tests")
        self.assertEqual([call["argv"] for call in later if directory in call["existing"]], [])

        removals = [call for call in later if {"worktree", "remove"} <= set(call["argv"])]
        self.assertEqual([call["argv"] for call in removals if call["existing"] or "--force" in call["argv"]], [])
        return Path(directory)

    def test_given_any_way_the_run_directory_ends_when_shipped_then_git_never_names_one_that_exists(self):
        ways = {"removed": (), "renamed": (self.KEPT_FILE,), "kept": ("run-", self.KEPT_FILE)}
        for way, prefixes in ways.items():
            with self.subTest(run_directory=way):
                # Given
                self.sandbox = self.new_sandbox()
                self.repo, self.marketplace = self.build_world(self.sandbox)
                self.clone = fixtures.clone_path(self.sandbox, PLUGIN)
                self.area = self.sandbox.state / "ship-tmp"
                self.git_log = install_run_directory_git(self.sandbox, self.area, REAL_GIT)
                self.prepare_fix()

                # When
                self.ship_keeping(*prefixes)

                # Then
                directory = self.assertNoGitOnExistingRunDirectory()
                self.assertEqual(directory.exists(), way == "kept")
                self.assertStates("MERGED")

    def test_given_a_run_directory_that_cannot_be_removed_when_shipped_then_it_is_renamed_and_its_entry_goes(self):
        # Given
        self.prepare_fix()

        # When
        result = self.ship_keeping(self.KEPT_FILE)

        # Then
        self.assertShipped(result)
        self.assertEqual(len(self.run_directories()), 1, self.run_directories())
        self.assertRegex(self.run_directories()[0], r"^left-behind-[0-9a-f]+$")
        self.assertEqual((self.own_entries(self.repo), self.own_entries(self.marketplace)), ([], []))

    def test_given_a_run_directory_that_stays_in_place_when_shipped_then_its_entry_stays_and_later_fixes_ship(self):
        # Given
        self.prepare_fix()

        # When
        first = self.ship_keeping("run-", self.KEPT_FILE)

        # Then
        directory = self.assertNoGitOnExistingRunDirectory()
        self.assertShipped(first)
        self.assertEqual(self.own_entries(self.repo), [directory / "worktree"])

        # And a later fix isn't held up by it.
        fixtures.git(self.sandbox, self.clone, "fetch", "-q", "origin")
        fixtures.create_branch(self.sandbox, self.clone, SECOND_BRANCH, SECOND_CHANGE)
        self.assertSucceeded(self.improve("ship"))
        self.assertStates("MERGED", "MERGED")

    def test_given_tests_that_put_a_link_to_the_users_worktree_in_place_when_shipped_then_that_worktree_stays(self):
        # Given
        theirs = self.add_worktree("my-work", "-b", "my-work", "origin/main")
        fixtures.write_files(theirs, {"draft.txt": "mine\n"})
        before = self.state_of(theirs)
        self.prepare_fix("here = os.path.realpath('.')", "os.rename(here, here + '-moved')",
                         f"os.symlink({str(theirs)!r}, here)")

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNoGitOnExistingRunDirectory()
        self.assertEqual(self.state_of(theirs), before)
        self.assertEqual((theirs / "settings.local").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual(self.own_entries(self.repo), [])


class MarketplaceEditTests(KeepsWorkTestCase):
    """S-4 and S-5: what the user edits in the marketplace checkout during a ship is neither lost nor published."""

    EDIT = "# Plugins\n\nA line I am writing.\n"

    def setUp(self):
        super().setUp()
        self.prepared_branch()
        self.document = self.marketplace_document()
        self.catalog = (self.marketplace / MARKETPLACE_FILE).read_bytes()
        self.before = self.origin_main_of(MARKETPLACE)

    def edit_lines(self, staged, path=README, text=EDIT):
        lines = [write_line(self.marketplace / path, text)]
        return [*lines, git_line(self.marketplace, "add", path)] if staged else lines

    def assertEditKeptAndPinned(self, staged):
        # When
        result, _ = self.ship_while_user(self.marketplace, *self.edit_lines(staged))

        # Then
        self.assertShipped(result)
        self.assertPinAlone(self.before, self.document)
        self.assertEqual((self.marketplace / README).read_text(encoding="utf-8"), self.EDIT)
        state = self.state_of(self.marketplace).splitlines()
        self.assertEqual(state[-1], f"M  {README}" if staged else f" M {README}")

        # And the checkout, which nothing held back, has the pin too.
        self.assertEqual(state[0], self.origin_main_of(MARKETPLACE))
        self.assertNotIn("left the marketplace checkout", result.stdout)
        self.assertEqual((self.own_entries(self.marketplace), self.run_directories()), ([], []))

    def test_given_an_unstaged_edit_during_a_ship_when_the_pin_is_pushed_then_the_edit_is_there_unstaged(self):
        self.assertEditKeptAndPinned(staged=False)

    def test_given_a_staged_edit_during_a_ship_when_the_pin_is_pushed_then_the_edit_is_there_staged(self):
        self.assertEditKeptAndPinned(staged=True)

    def assertNothingChangedAndPinnedLater(self, staged, stop_the_pin):
        """Ship while the pin can't be published, then again once it can and the user's edit is put away.

        stop_the_pin() makes the pin fail and returns what lets it through again."""
        # Given a marketplace that moved on, so a checkout that was brought level with it shows.
        self.before = fixtures.push_upstream_commit(self.sandbox, MARKETPLACE, {"CHANGELOG.md": "News.\n"})
        allow_the_pin = stop_the_pin()

        # When
        result, left = self.ship_while_user(self.marketplace, *self.edit_lines(staged))

        # Then
        self.assertEqual((self.marketplace / README).read_text(encoding="utf-8"), self.EDIT)
        self.assertEqual(self.state_of(self.marketplace), left)
        self.assertEqual((self.marketplace / MARKETPLACE_FILE).read_bytes(), self.catalog)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"merged; marketplace bump failed (sha {self.origin_main_of(PLUGIN)}): ", result.stdout)
        self.assertEqual(self.origin_main_of(MARKETPLACE), self.before)

        # And the next ship pins.
        allow_the_pin()
        fixtures.git(self.sandbox, self.marketplace, "stash", "-q")
        self.assertShipped(self.improve("ship"))
        self.assertPinAlone(self.before, self.document)

    def refuse_the_pin(self):
        return self.refuse_pushes(MARKETPLACE).unlink

    def fail_the_commit(self):
        return self.sign_marketplace_commits_with("#!/bin/sh\nexit 1\n")

    def test_given_an_unstaged_edit_during_a_ship_when_the_marketplace_push_is_refused_then_nothing_changes(self):
        self.assertNothingChangedAndPinnedLater(False, self.refuse_the_pin)

    def test_given_a_staged_edit_during_a_ship_when_the_marketplace_push_is_refused_then_nothing_changes(self):
        self.assertNothingChangedAndPinnedLater(True, self.refuse_the_pin)

    def sign_marketplace_commits_with(self, script):
        """Sign the marketplace's commits with this program. Return a function that turns signing off again."""
        program = self.sandbox.root / "signing-program"
        write_executable(program, script)
        fixtures.git(self.sandbox, self.marketplace, "config", "gpg.program", str(program))
        fixtures.git(self.sandbox, self.marketplace, "config", "commit.gpgsign", "true")

        def stop_signing():
            fixtures.git(self.sandbox, self.marketplace, "config", "commit.gpgsign", "false")
        return stop_signing

    def test_given_a_staged_edit_during_a_ship_when_the_commit_of_the_pin_fails_then_nothing_changes(self):
        self.assertNothingChangedAndPinnedLater(True, self.fail_the_commit)

    def test_given_a_ship_killed_while_it_commits_the_pin_when_shipped_again_then_the_next_one_pins(self):
        # Given
        before = self.state_of(self.marketplace)
        stop_signing = self.sign_marketplace_commits_with(self.kill_ship_script())
        self.assertKilled(self.killable_ship())
        self.assertStates("MERGED")
        stop_signing()

        # When / Then
        self.assertEqual(self.state_of(self.marketplace), before)
        self.assertShipped(self.improve("ship"))
        self.assertPinAlone(self.before, self.document)

    def test_given_a_marketplace_that_cannot_be_fetched_after_the_merge_when_shipped_then_the_failure_says_so(self):
        # Given an origin that goes away during the ship.
        before = self.state_of(self.marketplace)
        bare, away = fixtures.bare_path(self.sandbox, MARKETPLACE), self.sandbox.root / "away.git"

        # When
        result = self.ship_with_hook("pr merge", [sys.executable, "-c", "import os, sys; os.rename(*sys.argv[1:])",
                                                  str(bare), str(away)])
        away.rename(bare)

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        merged = re.escape(f"merged; marketplace bump failed (sha {self.origin_main_of(PLUGIN)}): ")
        self.assertRegex(result.stdout, merged + r"marketplace git fetch failed: \S")
        self.assertEqual(self.state_of(self.marketplace), before)

        # And the next ship pins.
        self.assertShipped(self.improve("ship"))
        self.assertPinAlone(self.before, self.document)

    def assertCatalogEditStays(self, staged):
        # Given an entry the user is adding.
        entry = fixtures.marketplace_entry("my-plugin", "https://github.com/acme/my-plugin.git")
        text = json.dumps({**self.document, "plugins": [*self.document["plugins"], entry]}, indent=4) + "\n"

        # When
        result, left = self.ship_while_user(self.marketplace, *self.edit_lines(staged, MARKETPLACE_FILE, text))

        # Then
        self.assertEqual((self.marketplace / MARKETPLACE_FILE).read_text(encoding="utf-8"), text)
        self.assertEqual(self.state_of(self.marketplace), left)
        self.assertPinAlone(self.before, self.document)
        self.assertShipped(result)
        self.assertCheckoutLeft(result, r"overwritten by merge")
        self.assertEqual(self.own_entries(self.marketplace), [])

    def test_given_an_edit_of_the_catalog_during_a_ship_when_shipped_then_it_stays_and_the_pin_goes_out_alone(self):
        self.assertCatalogEditStays(staged=False)

    def test_given_a_staged_edit_of_the_catalog_when_shipped_then_it_stays_staged_and_the_pin_goes_out_alone(self):
        self.assertCatalogEditStays(staged=True)

    def test_given_merges_that_stash_edits_by_default_when_the_catalog_is_edited_then_nothing_is_stashed(self):
        fixtures.git(self.sandbox, self.marketplace, "config", "merge.autoStash", "true")
        self.assertCatalogEditStays(staged=False)
        self.assertEqual(fixtures.git(self.sandbox, self.marketplace, "stash", "list"), "")


class MarketplaceBranchTests(KeepsWorkTestCase):
    """S-4 and S-5: ship publishes no commit of the user's from the marketplace checkout, and moves no branch."""

    def setUp(self):
        super().setUp()
        self.document = self.marketplace_document()
        self.before = self.origin_main_of(MARKETPLACE)

    def assertLeftAlone(self, lines, reason):
        # Given
        self.prepared_branch()

        # When
        result, left = self.ship_while_user(self.marketplace, *lines)

        # Then the pin is published, on the main that the origin had, and nothing of the user's moved.
        self.assertPinAlone(self.before, self.document)
        self.assertEqual(self.state_of(self.marketplace), left)
        self.assertShipped(result)
        self.assertCheckoutLeft(result, reason)

    def commit_lines(self):
        return [write_line(self.marketplace / README, "# My plugins\n"),
                git_line(self.marketplace, "commit", "-q", "-a", "-m", "My own work")]

    def test_given_a_commit_on_main_during_a_ship_when_shipped_then_it_is_not_pushed_and_the_pin_is(self):
        self.assertLeftAlone(self.commit_lines(), r"Not possible to fast-forward")

    def test_given_another_branch_checked_out_during_a_ship_when_shipped_then_the_pin_is_pushed_and_none_moves(self):
        lines = [git_line(self.marketplace, "switch", "-q", "-c", "my-work"), *self.commit_lines()]
        self.assertLeftAlone(lines, r"^it is not on branch main")

    def test_given_an_ignored_file_that_the_marketplace_now_has_when_shipped_then_the_users_file_stays(self):
        # Given
        mine = self.marketplace / "settings.local"
        mine.write_text("mine\n", encoding="utf-8")
        before = self.state_of(self.marketplace)

        def add_ignored_file(clone):
            fixtures.write_files(clone, {"settings.local": "theirs\n"})
            fixtures.git(self.sandbox, clone, "add", "-f", "settings.local")
        self.before = fixtures.push_upstream_change(self.sandbox, MARKETPLACE, add_ignored_file)
        self.prepared_branch()

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(mine.read_text(encoding="utf-8"), "mine\n")
        self.assertEqual(self.state_of(self.marketplace), before)
        self.assertShipped(result)
        self.assertPinAlone(self.before, self.document)
        self.assertCheckoutLeft(result, r"settings\.local")

    def test_given_no_entry_to_pin_when_shipped_then_the_checkout_still_moves_forward(self):
        # Given a marketplace that dropped the plugin.
        text = json.dumps({**self.document, "plugins": self.document["plugins"][1:]}, indent=2) + "\n"
        upstream = fixtures.push_upstream_commit(self.sandbox, MARKETPLACE, {MARKETPLACE_FILE: text})
        self.prepared_branch()

        # When
        result = self.improve("ship")

        # Then
        self.assertShipped(result)
        self.assertEqual(self.origin_main_of(MARKETPLACE), upstream)
        self.assertEqual(self.state_of(self.marketplace).splitlines()[0], upstream)
        self.assertEqual((self.marketplace / MARKETPLACE_FILE).read_text(encoding="utf-8"), text)


class LocalBranchTests(KeepsWorkTestCase):
    """S-1: a local branch with the fix's name is the user's."""

    def assertShipsAround(self, *checkouts):
        """Ship the fix, and find every local branch, its settings and these checkouts as they were."""
        # Given
        self.prepared_branch()
        before = [self.state_of(checkout) for checkout in checkouts], self.branch_settings()

        # When
        result = self.improve("ship")

        # Then
        after = [self.state_of(checkout) for checkout in checkouts], self.branch_settings()
        self.assertEqual(after, before)
        self.assertShipped(result)
        self.assertNotIn("docs/mine.md", self.files_on_origin())
        self.assertIsNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))

    def test_given_a_local_branch_of_that_name_when_shipped_then_the_fix_ships_and_the_branch_stays(self):
        self.commit_on_branch()
        self.assertShipsAround(self.repo)

    def test_given_a_local_branch_of_that_name_in_a_worktree_when_shipped_then_the_worktree_stays_too(self):
        self.commit_on_branch()
        worktree = self.add_worktree("my-work", BRANCH)
        self.assertShipsAround(self.repo, worktree)
        self.assertEqual((worktree / "settings.local").read_text(encoding="utf-8"), "mine\n")

    def test_given_a_local_branch_of_that_name_in_the_users_checkout_when_shipped_then_it_stays_checked_out(self):
        self.commit_on_branch()
        fixtures.git(self.sandbox, self.repo, "switch", "-q", BRANCH)
        self.assertShipsAround(self.repo)

    def test_given_a_local_branch_of_that_name_when_the_push_is_refused_then_the_branch_stays(self):
        # Given
        mine = self.commit_on_branch()
        self.prepared_branch()
        self.refuse_pushes(PLUGIN)

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(fixtures.branch_sha(self.sandbox, self.repo, BRANCH), mine)

    def test_given_a_local_branch_that_the_user_moves_during_the_tests_when_shipped_then_it_is_not_pushed(self):
        # Given
        mine = self.commit_on_branch("my-work")
        self.fix_whose_tests(f"subprocess.run({self.user_command(self.move_branch_line(mine))!r}, check=True)")

        # When
        result = self.improve("ship")

        # Then
        self.assertNotIn("docs/mine.md", self.pushed_files(), result.stdout)
        self.assertEqual(fixtures.branch_sha(self.sandbox, self.repo, BRANCH), mine)
        self.assertShipped(result)

    def move_branch_line(self, commit):
        return git_line(self.repo, "update-ref", f"refs/heads/{BRANCH}", commit)

    def test_given_tests_that_commit_in_their_worktree_when_shipped_then_that_commit_is_not_pushed(self):
        # Given
        commit = [REAL_GIT, "-c", "user.name=Tests", "-c", "user.email=tests@example.com", "commit", "-q", "-m", "More"]
        self.fix_whose_tests("open('docs/unchecked.md', 'w').write('Never scanned.\\n')",
                             f"subprocess.run({[REAL_GIT, 'add', 'docs/unchecked.md']!r}, check=True)",
                             f"subprocess.run({commit!r}, check=True)")

        # When
        result = self.improve("ship")

        # Then
        self.assertNotIn("docs/unchecked.md", self.pushed_files(), result.stdout)
        self.assertShipped(result)

    def test_given_a_fix_left_open_when_the_user_switches_to_its_branch_then_git_makes_one_that_tracks_it(self):
        # Given
        self.prepared_branch(files=AGENT_CHANGE)
        before = self.state_of(self.repo)

        # When
        result = self.improve("ship")

        # Then ship recorded what it pushed and made no branch.
        self.assertSucceeded(result)
        self.assertStates("OPEN")
        self.assertEqual(self.state_of(self.repo), before)
        pushed = fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}")
        self.assertEqual(fixtures.read_published(self.sandbox)[f"{PLUGIN}/{BRANCH}"]["pushed_sha"], pushed)

        # And the branch is one command away.
        fixtures.git(self.sandbox, self.repo, "fetch", "-q", "origin")
        fixtures.git(self.sandbox, self.repo, "switch", "-q", BRANCH)
        self.assertEqual(fixtures.branch_sha(self.sandbox, self.repo, BRANCH), pushed)
        self.assertEqual(fixtures.git(self.sandbox, self.repo, "rev-parse", "--abbrev-ref", f"{BRANCH}@{{upstream}}"),
                         f"origin/{BRANCH}")


class InterruptedShipTests(KeepsWorkTestCase):
    """S-1: a ship that failed or was killed leaves nothing that the next one trips over."""

    def assertCanShipAgain(self, first, fix, stop_failing):
        """The first ship published and left nothing, and the second one ships the fix."""
        self.assertEqual(first.returncode, 1, first.stdout + first.stderr)
        self.assertNotShipped(sha=fix)
        self.assertIsNone(fixtures.branch_sha(self.sandbox, self.repo, BRANCH))
        self.assertEqual((self.own_entries(self.repo), self.run_directories()), ([], []))

        stop_failing()
        self.assertShipped(self.improve("ship"))

    def test_given_tests_that_fail_when_shipped_then_the_fix_is_kept_for_the_next_ship(self):
        # Given
        failing = self.sandbox.root / "tests-fail"
        failing.touch()
        fix = self.fix_whose_tests(f"self.assertFalse(os.path.exists({str(failing)!r}))")

        # When / Then
        self.assertCanShipAgain(self.improve("ship"), fix, failing.unlink)

    def test_given_a_push_that_is_refused_when_shipped_then_the_fix_is_kept_for_the_next_ship(self):
        # Given
        fix = self.prepared_branch()
        refused = self.refuse_pushes(PLUGIN)

        # When / Then
        self.assertCanShipAgain(self.improve("ship"), fix, refused.unlink)

    def test_given_a_ship_killed_in_its_tests_when_shipped_again_then_the_fix_ships(self):
        # Given
        kill = self.sandbox.root / "kill-the-ship"
        kill.touch()
        self.fix_whose_tests(f"if os.path.exists({str(kill)!r}):", f"    os.unlink({str(kill)!r})",
                             f"    os.kill(int(open({str(self.ship_pid)!r}).read()), signal.SIGKILL)")
        self.assertKilled(self.killable_ship())
        self.assertEqual(len(self.own_entries(self.repo)), 1, "the killed ship left no worktree entry")
        self.assertEqual(len(self.run_directories()), 1, "the killed ship left no run directory")

        # When / Then
        self.assertShipped(self.improve("ship"))

    def test_given_a_ship_killed_before_its_push_arrived_when_shipped_again_then_the_fix_ships(self):
        # Given
        self.prepared_branch()
        hook = fixtures.bare_path(self.sandbox, PLUGIN) / "hooks" / "pre-receive"
        write_executable(hook, self.kill_ship_script())
        self.assertKilled(self.killable_ship())
        hook.unlink()
        self.assertIs(fixtures.read_published(self.sandbox)[f"{PLUGIN}/{BRANCH}"].get("pending"), True)
        self.assertIsNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))

        # When / Then
        self.assertShipped(self.improve("ship"))

    def test_given_a_push_that_never_arrived_and_a_local_branch_when_shipped_again_then_the_branch_stays(self):
        # Given
        fix = self.prepared_branch()
        fixtures.write_published_entry(self.sandbox, self.repo, BRANCH, fix, pending=True)
        mine = self.commit_on_branch()

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(fixtures.branch_sha(self.sandbox, self.repo, BRANCH), mine)
        self.assertShipped(result)


class CommitsAfterThePushTests(KeepsWorkTestCase):
    """S-6: commits the user adds to a published fix stay on their local branch once its pull request is settled."""

    def setUp(self):
        super().setUp()
        self.prepared_branch(files=AGENT_CHANGE)
        self.assertSucceeded(self.improve("ship"))
        self.assertStates("OPEN")
        fixtures.git(self.sandbox, self.repo, "fetch", "-q", "origin")
        self.worktree = self.add_worktree("fix-review", BRANCH)
        fixtures.write_files(self.worktree, {"docs/mine.md": "My own work.\n"})
        self.mine = fixtures.commit_all(self.sandbox, self.worktree, "My own work")
        self.left = self.state_of(self.worktree)

    def change_pull_request(self, **fields):
        """Change the pull request as someone on GitHub would."""
        entry = {**self.sandbox.prs()[0], **fields}
        self.sandbox.gh_log.with_suffix(".prs.json").write_text(json.dumps([entry]), encoding="utf-8")

    def push_commits(self):
        fixtures.git(self.sandbox, self.worktree, "push", "-q", "origin", BRANCH)
        self.change_pull_request(headRefOid=self.mine)

    def merge_pull_request(self):
        merged = run([str(self.sandbox.bin / "gh"), "pr", "merge", self.sandbox.prs()[0]["url"], "--squash", "--repo",
                      f"{fixtures.OWNER}/{PLUGIN}"], env=self.sandbox.env(), cwd=self.repo)
        self.assertSucceeded(merged)
        self.assertStates("MERGED")

    def assertSettled(self, origin_branch):
        """Ship settles the pull request, and only the user's branch and worktree stay as they were."""
        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(self.state_of(self.worktree), self.left)
        self.assertEqual((self.worktree / "settings.local").read_text(encoding="utf-8"), "mine\n")
        self.assertSucceeded(result)
        self.assertEqual(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"), origin_branch)
        self.assertIsNone(fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH))
        self.assertEqual(fixtures.read_published(self.sandbox), {})
        return result

    def test_given_commits_after_the_push_when_the_pull_request_closed_then_both_branches_stay(self):
        # Given
        self.push_commits()
        self.change_pull_request(state="CLOSED")

        # When / Then
        result = self.assertSettled(origin_branch=self.mine)
        self.assertIn("closed without merge; deleted its quarantine ref; the origin branch is kept", result.stdout)

    def test_given_commits_the_pull_request_lacks_when_it_merged_then_only_the_origin_branch_goes(self):
        # Given
        self.merge_pull_request()

        # When / Then
        self.assertSettled(origin_branch=None)
        self.assertNotIn("docs/mine.md", self.files_on_origin())
        self.assertEqual(self.pinned_sha(), self.origin_main_of(PLUGIN))

    def test_given_commits_the_pull_request_got_when_it_merged_then_only_the_origin_branch_goes(self):
        # Given
        self.push_commits()
        self.merge_pull_request()

        # When / Then
        self.assertSettled(origin_branch=None)
        self.assertIn("docs/mine.md", self.files_on_origin())
        self.assertEqual(self.pinned_sha(), self.origin_main_of(PLUGIN))


class PullRequestTextTests(KeepsWorkTestCase):
    """S-2: the pull request's title and body are those of the fix's first commit."""

    SUBJECT = "Prefer the shorter form"
    BODY = "The longer form repeats the rule.\n\n- One example stays.\n- The other goes."
    RAISED = fixtures.manifests(PLUGIN, "1.2.4")

    def assertPullRequestText(self, title, body, pushed_subjects):
        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        creates = [call["argv"] for call in calls_named(self.sandbox.gh_calls(), "pr create")]
        self.assertEqual(len(creates), 1)
        self.assertNotIn("--fill", creates[0])
        self.assertEqual(option(creates[0], "--title"), title)
        self.assertIn("--body", creates[0])
        self.assertEqual(option(creates[0], "--body").rstrip("\n"), body)
        self.assertEqual((option(creates[0], "--base"), option(creates[0], "--head")), ("main", BRANCH))

        # And those are the commits the pull request holds, newest first.
        head = self.sandbox.prs()[0]["headRefOid"]
        bare = fixtures.bare_path(self.sandbox, PLUGIN)
        subjects = fixtures.git(self.sandbox, bare, "log", "-2", "--format=%s", head).splitlines()
        self.assertEqual(subjects, pushed_subjects)

    def test_given_a_fix_of_one_commit_when_shipped_then_the_pull_request_has_its_subject_and_body(self):
        self.prepared_branch(files={**SKILL_CHANGE, **self.RAISED}, message=f"{self.SUBJECT}\n\n{self.BODY}")
        self.assertPullRequestText(self.SUBJECT, self.BODY, [self.SUBJECT, "Initial commit"])

    def test_given_a_version_commit_on_top_when_shipped_then_the_pull_request_has_the_fixs_subject_and_body(self):
        self.prepared_branch(message=f"{self.SUBJECT}\n\n{self.BODY}")
        self.assertPullRequestText(self.SUBJECT, self.BODY, ["Bump version to 1.2.4", self.SUBJECT])

    def test_given_a_fix_of_two_commits_when_shipped_then_the_pull_request_has_the_first_ones_text(self):
        # Given a main that moved on, so ship makes both commits anew.
        self.prepared_branch(files={**SKILL_CHANGE, **self.RAISED}, message=f"{self.SUBJECT}\n\n{self.BODY}")
        fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, SECOND_CHANGE, "Reword the guide\n\nAnother body.")
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, {"docs/notes.md": "# News\n"})

        # When / Then
        self.assertPullRequestText(self.SUBJECT, self.BODY, ["Reword the guide", self.SUBJECT])

    def test_given_a_subject_of_the_longest_length_and_no_body_when_shipped_then_the_title_is_whole(self):
        subject = "s" * TITLE_LIMIT
        self.prepared_branch(files={**SKILL_CHANGE, **self.RAISED}, message=subject)
        self.assertPullRequestText(subject, "", [subject, "Initial commit"])

    def test_given_a_subject_one_character_too_long_when_shipped_then_the_title_is_cut(self):
        subject = "é" * TITLE_LIMIT + "x"
        self.prepared_branch(files={**SKILL_CHANGE, **self.RAISED}, message=f"{subject}\n\n{self.BODY}")
        self.assertPullRequestText("é" * TITLE_LIMIT, self.BODY, [subject, "Initial commit"])
