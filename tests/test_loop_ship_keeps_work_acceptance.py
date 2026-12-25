"""Black-box acceptance tests for the work of the user's that `improve ship` must keep.

Ship works in two repositories the user may be working in at the same time: the plugin's and the marketplace's. Each
test runs the real command against scratch repositories and then looks at what the user would find there. What the user
does during a ship happens at a known point of it: in the fix's own tests, in the gh stand-in's `pr merge`, which runs
before the marketplace is changed, just before one of ship's git calls, or in a program that git starts.

S-n names a rule of release 0.5.4 in docs/design/improvement-loop-redesign.md.
"""

import http.server
import itertools
import json
from pathlib import Path
import re
import shlex
import signal
import sys
import threading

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
CATALOG_FOLDER, CATALOG_NAME = MARKETPLACE_FILE.split("/")
TITLE_LIMIT = 256
BODY_LIMIT = 32_000
GH_READS = {("auth", "status"), ("pr", "list"), ("pr", "view")}
SECOND_BRANCH = loop_branch(PLUGIN, 1)
SECOND_CHANGE = {fixtures.GUIDE_PATH: "# Widget\n\nFirst line, improved.\nSecond line.\n"}
# What a checkout's user can see change, apart from the files' contents: where HEAD is, every local branch, what is
# staged and what is modified.
STATE_COMMANDS = (
    ("rev-parse", "HEAD"), ("rev-parse", "--symbolic-full-name", "HEAD"), ("for-each-ref", "refs/heads"),
    ("ls-files", "--stage"), ("status", "--porcelain"),
)
SCOPED_ADDRESS = "plugins@example.org"
SIGNING_KEY = "0123456789ABCDEF"
# A gpg.program that signs with a block holding the arguments git gave it, the key among them.
SIGN = """cat > /dev/null
printf '%s\\n' '[GNUPG:] BEGIN_SIGNING' '[GNUPG:] SIG_CREATED ' >&2
printf '%s\\n' '-----BEGIN PGP SIGNATURE-----' '' "signed with $*" '-----END PGP SIGNATURE-----'
"""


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
        self.acted, self.late = self.sandbox.root / "acted", self.sandbox.root / "too-late"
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

    def sign_marketplace_commits_with(self, script):
        """Sign the marketplace's commits with this program. Return a function that turns signing off again."""
        program = self.sandbox.root / "signing-program"
        write_executable(program, script)
        fixtures.git(self.sandbox, self.marketplace, "config", "gpg.program", str(program))
        fixtures.git(self.sandbox, self.marketplace, "config", "commit.gpgsign", "true")

        def stop_signing():
            fixtures.git(self.sandbox, self.marketplace, "config", "commit.gpgsign", "false")
        return stop_signing

    def configure_globally(self, text):
        """Add settings to the user's global git configuration, which win over the ones it has."""
        with open(self.sandbox.home / ".gitconfig", "a", encoding="utf-8") as configuration:
            configuration.write(text)

    def configure_where(self, condition, text):
        """Add settings to the global configuration that apply only where this includeIf condition holds."""
        scoped = self.sandbox.home / "scoped.gitconfig"
        scoped.write_text(text, encoding="utf-8")
        self.configure_globally(f'[includeIf "{condition}"]\n\tpath = {scoped}\n')

    def once_before_the_pin(self, *lines):
        """One line of shell that runs these as the user the first time it is reached, and leaves the file `acted`. When
        the marketplace's main has moved by then, it leaves the file `late` instead."""
        read_main = git_line(fixtures.bare_path(self.sandbox, MARKETPLACE), "rev-parse", "refs/heads/main")
        unmoved = f'[ "$({read_main})" = {self.origin_main_of(MARKETPLACE)} ]'
        acted, late = shlex.quote(str(self.acted)), shlex.quote(str(self.late))
        act = f"{shlex.join(self.user_command(*lines))} < /dev/null > /dev/null && : > {acted}"
        return f"if [ ! -e {acted} ] && [ ! -e {late} ]; then if {unmoved}; then {act}; else : > {late}; fi; fi"

    def ship_acting_before_call(self, number, *lines):
        """Ship while the user does this just before one of ship's git calls, by its number since the merge began."""
        merging, count = self.sandbox.root / "merging", self.sandbox.root / "git-calls"
        count.write_text("0\n", encoding="utf-8")
        write_executable(self.sandbox.bin / "git", f"""#!/bin/sh
if [ -e {shlex.quote(str(merging))} ]; then
    read -r count < {shlex.quote(str(count))}
    count=$((count + 1))
    echo "$count" > {shlex.quote(str(count))}
    if [ "$count" -eq {number} ]; then {self.once_before_the_pin(*lines)}; fi
fi
exec {shlex.quote(REAL_GIT)} "$@"
""")
        return self.ship_with_hook("pr merge", ["/bin/sh", "-c", f": > {shlex.quote(str(merging))}"])

    def ships_acting_at_every_point(self, prepare):
        """Ship once in a new world for each git call from the merge until the pin is on the marketplace's origin, while
        the user acts just before that call. prepare() makes the world ready and returns the user's lines of shell.
        Yield each number and result."""
        for number in itertools.count(1):
            self.setUp()
            result = self.ship_acting_before_call(number, *prepare())
            if not self.acted.exists():
                break
            yield number, result
        self.assertTrue(self.late.exists(), f"at git call {number} the pin wasn't out, and what the user did failed or "
                                            "ship never got there")
        self.assertGreater(number, 2, "nothing was done between the marketplace's fetch and its push")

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

    def assertNotPinned(self, result, before, reason=""):
        """The fix merged, its pin failed for this reason, and the marketplace's origin is as it was."""
        self.assertEqual(self.origin_main_of(MARKETPLACE), before)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertStates("MERGED")
        self.assertIn(f"merged; marketplace bump failed (sha {self.origin_main_of(PLUGIN)}): {reason}", result.stdout)

    def pin_commit(self):
        """The commit on the marketplace's main as git stores it."""
        return fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, MARKETPLACE), "cat-file", "commit", "main")

    def assertPinHasScopedAddress(self):
        people = re.findall(r"^(author|committer) (.*) <(.*)> \d+ \S+$", self.pin_commit(), re.MULTILINE)
        self.assertEqual(people, [("author", "Loop Tester", SCOPED_ADDRESS),
                                  ("committer", "Loop Tester", SCOPED_ADDRESS)])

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

    NOT_ON_MAIN = r"^it is not on branch main"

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

    def assertPinsOnlyOnMain(self, *lines):
        # Given
        self.prepared_branch()

        # When
        result, left = self.ship_while_user(self.marketplace, *lines)

        # Then nothing is published, and nothing of the user's moved.
        self.assertEqual(self.state_of(self.marketplace), left)
        self.assertSwitchStoppedThePin(result)

        # And the next ship pins once main is checked out again.
        self.assertPinsBackOnMain()

    def assertSwitchStoppedThePin(self, result):
        reason = f"left the marketplace checkout {self.marketplace} as it was: it is not on branch main"
        self.assertNotPinned(result, self.before, reason)
        self.assertIn(f"{PLUGIN}/{BRANCH}", fixtures.read_published(self.sandbox))

    def assertPinsBackOnMain(self):
        fixtures.git(self.sandbox, self.marketplace, "switch", "-q", "main")
        self.assertShipped(self.improve("ship"))
        self.assertPinAlone(self.before, self.document)

    def test_given_another_branch_checked_out_during_a_ship_when_shipped_then_nothing_is_pinned_until_main_is(self):
        self.assertPinsOnlyOnMain(git_line(self.marketplace, "switch", "-q", "-c", "my-work"), *self.commit_lines())

    def test_given_a_detached_head_during_a_ship_when_shipped_then_nothing_is_pinned_until_main_is_back(self):
        self.assertPinsOnlyOnMain(git_line(self.marketplace, "switch", "-q", "--detach"))

    def assertNoBranchMoved(self):
        """Both main and the branch that the user made from it are where they were before the ship."""
        listing = fixtures.git(self.sandbox, self.marketplace, "for-each-ref",
                               "--format=%(refname:short) %(objectname)", "refs/heads")
        self.assertEqual(listing.splitlines(), [f"main {self.before}", f"my-work {self.before}"])

    def test_given_another_branch_checked_out_while_the_pin_is_pushed_when_shipped_then_the_pin_is_out(self):
        # Given
        self.prepared_branch()
        switch = self.user_command(git_line(self.marketplace, "switch", "-q", "-c", "my-work"))
        write_executable(fixtures.bare_path(self.sandbox, MARKETPLACE) / "hooks" / "pre-receive",
                         f"#!/bin/sh\nexec {shlex.join(switch)}\n")

        # When
        result = self.improve("ship")

        # Then
        self.assertNoBranchMoved()
        self.assertShipped(result)
        self.assertPinAlone(self.before, self.document)
        self.assertCheckoutLeft(result, self.NOT_ON_MAIN)

    def test_given_no_entry_to_pin_when_the_user_leaves_main_during_a_ship_then_no_branch_moves(self):
        # Given a marketplace that dropped the plugin.
        text = json.dumps({**self.document, "plugins": self.document["plugins"][1:]}, indent=2) + "\n"
        upstream = fixtures.push_upstream_commit(self.sandbox, MARKETPLACE, {MARKETPLACE_FILE: text})
        self.prepared_branch()

        # When
        result, _ = self.ship_while_user(self.marketplace, git_line(self.marketplace, "switch", "-q", "-c", "my-work"))

        # Then
        self.assertNoBranchMoved()
        self.assertShipped(result)
        self.assertEqual(self.origin_main_of(MARKETPLACE), upstream)
        self.assertCheckoutLeft(result, self.NOT_ON_MAIN)

    def sign_after(self, *lines):
        """Sign the marketplace's commits with a program that first does this as the user."""
        act = shlex.join(self.user_command(*lines))
        self.sign_marketplace_commits_with(f"#!/bin/sh\n{act} < /dev/null >&2\n{SIGN}")

    def test_given_a_signing_program_that_returns_to_main_when_shipped_then_no_pin_has_another_branchs_address(self):
        # Given
        switch = self.prepare_switch()
        self.sign_after(git_line(self.marketplace, "switch", "-q", "main"))

        # When
        result, _ = self.ship_while_user(self.marketplace, *switch)

        # Then
        self.assertSwitchStoppedThePin(result)
        self.assertNoBranchMoved()

        # And the next ship's pin has the address for main.
        self.assertPinsBackOnMain()
        self.assertPinHasScopedAddress()

    def test_given_a_signing_program_that_leaves_main_when_shipped_then_nothing_is_pinned_until_main_is_back(self):
        # Given
        self.prepared_branch()
        self.sign_after(git_line(self.marketplace, "switch", "-q", "-C", "my-work"))

        # When
        result = self.improve("ship")

        # Then
        self.assertSwitchStoppedThePin(result)
        self.assertNoBranchMoved()

        # And the next ship pins, with a program that stays on main.
        self.sign_marketplace_commits_with(f"#!/bin/sh\n{SIGN}")
        self.assertPinsBackOnMain()

    def test_given_a_main_that_is_gone_from_the_origin_when_shipped_then_none_is_made_and_the_pin_waits(self):
        renamed = [("branch", "-m", "main", "trunk")], [("branch", "-m", "trunk", "main")]
        deleted = [("update-ref", "-d", "refs/heads/main")], [("update-ref", "refs/heads/main", "{before}")]
        for way, (remove, restore) in {"renamed": renamed, "deleted": deleted}.items():
            with self.subTest(way):
                # Given a checkout that still has the origin/main of before.
                self.setUp()
                self.prepared_branch()
                self.on_origin(remove)
                bare = fixtures.bare_path(self.sandbox, MARKETPLACE)
                refs, left = fixtures.local_refs(self.sandbox, bare), self.state_of(self.marketplace)

                # When
                result = self.improve("ship")

                # Then
                self.assertEqual(fixtures.local_refs(self.sandbox, bare), refs)
                self.assertNotPinned(result, None)
                self.assertIn("failed to push some refs", result.stdout)
                self.assertIn(f"{PLUGIN}/{BRANCH}", fixtures.read_published(self.sandbox))
                self.assertEqual(self.state_of(self.marketplace), left)

                # And the next ship pins once main is back.
                self.on_origin(restore)
                self.assertShipped(self.improve("ship"))
                self.assertPinAlone(self.before, self.document)

    def on_origin(self, commands):
        """Run git commands in the marketplace's origin; {before} stands for the main it had."""
        for command in commands:
            fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, MARKETPLACE),
                         *(word.format(before=self.before) for word in command))

    def prepare_switch(self):
        """Prepare a fix, and an address for main alone. Return the lines that check out another branch."""
        self.prepared_branch()
        self.configure_where("onbranch:main", f"[user]\n\temail = {SCOPED_ADDRESS}\n")
        return [git_line(self.marketplace, "switch", "-q", "-c", "my-work")]

    def test_given_an_address_for_main_alone_when_the_user_leaves_main_at_any_point_then_no_pin_has_another(self):
        for number, result in self.ships_acting_at_every_point(self.prepare_switch):
            with self.subTest(switched_before_git_call=number):
                self.assertNoBranchMoved()
                if result.returncode == 0:
                    self.assertCheckoutLeft(result, self.NOT_ON_MAIN)
                else:
                    self.assertSwitchStoppedThePin(result)
                    self.assertPinsBackOnMain()
                self.assertPinAlone(self.before, self.document)
                self.assertPinHasScopedAddress()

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

    def assertCheckoutAtPin(self, result):
        """The marketplace checkout has main at the pin on origin, with nothing staged, modified or left to say."""
        pin = self.origin_main_of(MARKETPLACE)
        self.assertEqual(self.pinned_sha(), self.origin_main_of(PLUGIN))
        self.assertEqual(fixtures.git(self.sandbox, self.marketplace, "status", "--porcelain"), "")
        self.assertEqual(self.state_of(self.marketplace).splitlines()[:2], [pin, "refs/heads/main"])
        self.assertNotIn("left the marketplace checkout", result.stdout)
        self.assertSucceeded(result)

    def test_given_merge_options_of_the_users_for_main_when_shipped_then_the_checkout_is_exactly_at_the_pin(self):
        for options in ("--squash", "--no-ff", "-s ours"):
            with self.subTest(merge_options=options):
                # Given
                self.setUp()
                self.prepared_branch()
                self.configure_globally(f'[branch "main"]\n\tmergeOptions = {options}\n')

                # When
                result = self.improve("ship")

                # Then
                self.assertPinAlone(self.before, self.document)
                self.assertCheckoutAtPin(result)
                if options == "--squash":
                    self.assertSecondFixShips()

    def assertSecondFixShips(self):
        fixtures.git(self.sandbox, self.clone, "fetch", "-q", "origin")
        fixtures.create_branch(self.sandbox, self.clone, SECOND_BRANCH, SECOND_CHANGE)
        result = self.improve("ship")
        self.assertStates("MERGED", "MERGED")
        self.assertCheckoutAtPin(result)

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


class MarketplaceCatalogTests(KeepsWorkTestCase):
    """S-4: the pin changes a regular marketplace.json that is UTF-8 text on origin/main, and nothing beside it."""

    NOT_REGULAR = f"{MARKETPLACE_FILE} is not a regular file on the marketplace's origin/main"

    def setUp(self):
        super().setUp()
        self.document = self.marketplace_document()
        self.catalog = (self.marketplace / MARKETPLACE_FILE).read_bytes()

    def restore_catalog(self, clone):
        """Make the marketplace's catalog a regular file in a real folder again."""
        folder = clone / CATALOG_FOLDER
        if folder.is_symlink():
            folder.unlink()
        folder.mkdir(exist_ok=True)
        (folder / CATALOG_NAME).unlink(missing_ok=True)
        (folder / CATALOG_NAME).write_bytes(self.catalog)

    def assertPinsOnceRestored(self):
        """The next ship pins the merged fix once origin/main holds the catalog as a regular file."""
        restored = fixtures.push_upstream_change(self.sandbox, MARKETPLACE, self.restore_catalog, "Restore the catalog")
        self.assertShipped(self.improve("ship"))
        self.assertPinAlone(restored, self.document)

    def assertLinkRefused(self, make, target=None, user_lines=()):
        """Ship while origin/main has the link that make(clone) puts there. target is a file outside the marketplace's
        repository that the link leads to, and user_lines are what the user does during the ship."""
        # Given
        linked = fixtures.push_upstream_change(self.sandbox, MARKETPLACE, make, "Link the catalog")
        self.prepared_branch()

        # When
        result, left = self.ship_while_user(self.marketplace, *user_lines, *self.copy_lines(target))

        # Then
        if target is not None:
            self.assertEqual(target.read_bytes(), self.copy_of_target().read_bytes())
        self.assertEqual(self.state_of(self.marketplace), left)
        self.assertNotPinned(result, linked, self.NOT_REGULAR)
        self.assertEqual((self.own_entries(self.marketplace), self.run_directories()), ([], []))

    def copy_of_target(self):
        return self.sandbox.root / "target-the-user-left.json"

    def copy_lines(self, target):
        """Shell that keeps a copy of the link's target as it is just before the fix is merged."""
        return [] if target is None else [f"cat {shlex.quote(str(target))} > {shlex.quote(str(self.copy_of_target()))}"]

    def link_catalog_to(self, target):
        """The change of a marketplace that replaces marketplace.json with a link."""
        def make(clone):
            (clone / MARKETPLACE_FILE).unlink()
            (clone / MARKETPLACE_FILE).symlink_to(target)
        return make

    def test_given_a_catalog_that_links_outside_the_repository_when_shipped_then_the_target_stays_as_it_was(self):
        target = self.sandbox.root / "elsewhere" / "catalog.json"
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(self.catalog)
        self.assertLinkRefused(self.link_catalog_to(target), target)
        self.assertPinsOnceRestored()

    def test_given_a_catalog_that_links_to_the_users_checkout_when_they_edit_it_then_their_edit_stays(self):
        # Given an edit that leaves the catalog valid, with the entry to pin in it.
        target = self.marketplace / MARKETPLACE_FILE
        entry = fixtures.marketplace_entry("my-plugin", "https://github.com/acme/my-plugin.git")
        text = json.dumps({**self.document, "plugins": [*self.document["plugins"], entry]}, indent=4) + "\n"

        # When / Then
        self.assertLinkRefused(self.link_catalog_to(target), target, [write_line(target, text)])
        self.assertEqual(target.read_text(encoding="utf-8"), text)

        # And the next ship pins, once the edit is put away.
        fixtures.git(self.sandbox, self.marketplace, "stash", "-q")
        self.assertPinsOnceRestored()

    def test_given_a_catalog_that_links_to_another_file_of_the_repository_when_shipped_then_nothing_is_pushed(self):
        def make(clone):
            (clone / MARKETPLACE_FILE).rename(clone / "catalog.json")
            (clone / MARKETPLACE_FILE).symlink_to("../catalog.json")
        self.assertLinkRefused(make)
        self.assertPinsOnceRestored()

    def test_given_a_catalog_folder_that_is_a_link_when_shipped_then_nothing_is_pushed(self):
        def make(clone):
            (clone / CATALOG_FOLDER).rename(clone / "catalogs")
            (clone / CATALOG_FOLDER).symlink_to("catalogs", target_is_directory=True)
        self.assertLinkRefused(make)
        self.assertPinsOnceRestored()

    def test_given_a_catalog_with_a_byte_that_is_not_utf8_when_shipped_then_it_is_never_replaced_or_pushed(self):
        # Given
        changed = self.catalog.replace(b'"Example"', b'"Caf\xe9"', 1)
        self.assertNotEqual(changed, self.catalog)
        upstream = fixtures.push_upstream_change(
            self.sandbox, MARKETPLACE, lambda clone: (clone / MARKETPLACE_FILE).write_bytes(changed))
        self.prepared_branch()
        before = self.state_of(self.marketplace)

        # When
        result = self.improve("ship")

        # Then
        self.assertNotPinned(result, upstream)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertEqual(self.state_of(self.marketplace), before)
        self.assertPinsOnceRestored()

    def entries_on_origin(self, commit):
        """The mode, type and object of every file and link in a commit of the marketplace, by its unquoted path."""
        bare = fixtures.bare_path(self.sandbox, MARKETPLACE)
        listing = fixtures.git(self.sandbox, bare, "ls-tree", "-r", "-z", commit)
        pairs = (line.split("\t", 1) for line in listing.split("\0") if line)
        return {path: entry.split(" ") for entry, path in pairs}

    def add_odd_entries(self, clone):
        """Files that are easy to lose or change while a tree is rewritten, at the root and beside the catalog, which
        becomes executable itself."""
        odd_name = "ø name with spaces\tand a tab.txt"
        fixtures.write_files(clone, {
            "tools/check.sh": "#!/bin/sh\n", odd_name: "root\n", f"{CATALOG_FOLDER}/{odd_name}": "beside\n",
            f"{CATALOG_FOLDER}/run.sh": "#!/bin/sh\n", f"{CATALOG_FOLDER}/marketplace/deep/notes.md": "Nested.\n",
        })
        for path in ("tools/check.sh", f"{CATALOG_FOLDER}/run.sh", MARKETPLACE_FILE):
            (clone / path).chmod(0o755)
        (clone / "elsewhere").symlink_to("/nowhere/at all")
        (clone / CATALOG_FOLDER / "readme").symlink_to("../README.md")

    def test_given_other_entries_of_every_kind_when_pinned_then_only_the_catalogs_content_changes(self):
        # Given
        upstream = fixtures.push_upstream_change(self.sandbox, MARKETPLACE, self.add_odd_entries)
        before = self.entries_on_origin(upstream)
        self.assertEqual({entry[0] for entry in before.values()}, {"100644", "100755", "120000"})
        self.assertEqual(before[MARKETPLACE_FILE][0], "100755")
        self.prepared_branch()

        # When
        result = self.improve("ship")

        # Then
        self.assertShipped(result)
        self.assertPinAlone(upstream, self.document)
        after = self.entries_on_origin("main")
        self.assertEqual(after[MARKETPLACE_FILE][:2], before[MARKETPLACE_FILE][:2])
        self.assertNotEqual(after.pop(MARKETPLACE_FILE), before.pop(MARKETPLACE_FILE))
        self.assertEqual(after, before)

    def use_partial_clone(self, objects):
        """Replace the marketplace checkout with a clone that gets the objects this filter names when git needs them."""
        bare = fixtures.bare_path(self.sandbox, MARKETPLACE)
        for setting in ("uploadpack.allowFilter", "uploadpack.allowAnySHA1InWant"):
            fixtures.git(self.sandbox, bare, "config", setting, "true")
        self.marketplace.rename(self.sandbox.root / "full-clone")
        fixtures.git(self.sandbox, self.sandbox.root, "clone", "-q", f"--filter={objects}",
                     fixtures.ssh_url(MARKETPLACE), str(self.marketplace))
        fixtures.serve_github_from(self.sandbox, self.marketplace)

    def missing_objects(self):
        """The objects of origin/main that the marketplace checkout knows of and doesn't have."""
        listing = fixtures.git(self.sandbox, self.marketplace, "rev-list", "--no-walk", "--objects",
                               "--missing=print", "refs/remotes/origin/main")
        return {line.removeprefix("?") for line in listing.splitlines() if line.startswith("?")}

    def test_given_a_partial_clone_that_lacks_other_files_new_contents_when_pinned_then_their_changes_stay(self):
        changes = {README: "# Plugins\n\nNews.\n", f"{CATALOG_FOLDER}/notes.md": "Beside the catalog.\n"}
        for objects in ("blob:none", "tree:0"):
            with self.subTest(filter=objects):
                # Given changes at the root and beside the catalog, of which the checkout has only the commit.
                self.setUp()
                self.use_partial_clone(objects)
                upstream = fixtures.push_upstream_commit(self.sandbox, MARKETPLACE, changes)
                fixtures.git(self.sandbox, self.marketplace, "fetch", "-q", "origin")
                entries = self.entries_on_origin(upstream)
                lacking = {entries[path][2] for path in changes}
                if objects == "tree:0":
                    lacking = {fixtures.origin_ref(self.sandbox, MARKETPLACE, f"{upstream}^{{tree}}")}
                self.assertEqual(self.missing_objects(), lacking)
                self.prepared_branch()

                # When
                result = self.improve("ship")

                # Then
                self.assertShipped(result)
                self.assertPinAlone(upstream, self.document)
                self.assertEqual(self.state_of(self.marketplace).splitlines()[0], self.origin_main_of(MARKETPLACE))
                self.assertEqual({path: (self.marketplace / path).read_text(encoding="utf-8") for path in changes},
                                 changes)

    def serve_bundle(self):
        """Serve a bundle of the marketplace over HTTP on this computer. Return its address and a list that gets the
        path of each request."""
        bundle = self.sandbox.root / "marketplace.bundle"
        fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, MARKETPLACE), "bundle", "create", "--quiet",
                     str(bundle), "main")
        content, requests = bundle.read_bytes(), []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)

            def log_message(self, *arguments):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{server.server_port}/marketplace.bundle", requests

    def test_given_a_partial_clone_with_a_bundle_address_when_pinned_then_nothing_asks_for_the_bundle(self):
        # Given a checkout that lacks the tree of origin/main, so git gets it whenever a command reads it.
        self.use_partial_clone("tree:0")
        upstream = fixtures.push_upstream_commit(self.sandbox, MARKETPLACE, {README: "# Plugins\n\nNews.\n"})
        fixtures.git(self.sandbox, self.marketplace, "fetch", "-q", "origin")
        self.assertEqual(self.missing_objects(),
                         {fixtures.origin_ref(self.sandbox, MARKETPLACE, f"{upstream}^{{tree}}")})
        self.prepared_branch()
        address, requests = self.serve_bundle()
        fixtures.git(self.sandbox, self.marketplace, "config", "fetch.bundleURI", address)

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(requests, [])
        self.assertNotIn("refs/bundles/", fixtures.local_refs(self.sandbox, self.marketplace))
        self.assertShipped(result)
        self.assertPinAlone(upstream, self.document)

    def test_given_a_marketplace_in_a_subdirectory_when_shipped_then_ship_stops_before_it_publishes_anything(self):
        # Given a repository with a catalog at its root and another in the configured subdirectory.
        nested = self.marketplace / "nested"
        self.add_to_marketplace({f"nested/{MARKETPLACE_FILE}": self.catalog.decode("utf-8")})
        self.sandbox.write_config([self.repo], nested)
        fix = self.prepared_branch()
        before = self.origin_main_of(PLUGIN), self.origin_main_of(MARKETPLACE), self.state_of(self.marketplace)

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"cannot ship: the marketplace checkout {nested} is not the root of a git checkout",
                      result.stderr)
        self.assertNotShipped(sha=fix)
        self.assertLessEqual({tuple(call["argv"][:2]) for call in self.sandbox.gh_calls()}, GH_READS)
        self.assertEqual((self.origin_main_of(PLUGIN), self.origin_main_of(MARKETPLACE),
                          self.state_of(self.marketplace)), before)

    def test_given_a_marketplace_in_a_linked_worktree_when_shipped_then_the_pin_goes_out(self):
        # Given a worktree with main, whose .git is a file, while the repository's first folder has another branch.
        worktree = self.sandbox.root / "elsewhere" / "marketplace-main"
        fixtures.git(self.sandbox, self.marketplace, "switch", "-q", "-c", "my-work")
        fixtures.git(self.sandbox, self.marketplace, "worktree", "add", "-q", str(worktree), "main")
        self.sandbox.write_config([self.repo], worktree)
        before = self.origin_main_of(MARKETPLACE)
        self.prepared_branch()

        # When
        result = self.improve("ship")

        # Then
        self.assertShipped(result)
        self.assertPinAlone(before, self.document)
        self.assertEqual(self.state_of(worktree).splitlines()[0], self.origin_main_of(MARKETPLACE))


class MarketplaceSettingsTests(KeepsWorkTestCase):
    """S-4: the pin has the identity and the signature of a commit the user would make in the marketplace checkout."""

    OTHER_KEY = "FEDCBA9876543210"

    def setUp(self):
        super().setUp()
        self.document = self.marketplace_document()
        self.before = self.origin_main_of(MARKETPLACE)
        # The includeIf conditions that hold in the marketplace checkout, by what they look at.
        self.conditions = {"folder": f"gitdir:{self.marketplace}/.git", "branch": "onbranch:main"}
        self.prepared_branch()

    def ship_the_pin(self):
        self.assertShipped(self.improve("ship"))
        self.assertPinAlone(self.before, self.document)
        return self.pin_commit()

    def signing_settings(self, key, script, sign):
        """Settings that sign with this key and program when `sign`, a value as git writes them, says so."""
        program = self.sandbox.root / f"sign-with-{key}"
        write_executable(program, "#!/bin/sh\n" + script)
        return f"[user]\n\tsigningKey = {key}\n[gpg]\n\tprogram = {program}\n[commit]\n\tgpgSign = {sign}\n"

    def assertAddressUsedWhere(self, condition):
        self.configure_where(self.conditions[condition], f"[user]\n\temail = {SCOPED_ADDRESS}\n")
        self.ship_the_pin()
        self.assertPinHasScopedAddress()

    def test_given_an_address_for_the_checkouts_folder_when_pinned_then_author_and_committer_have_it(self):
        self.assertAddressUsedWhere("folder")

    def test_given_an_address_for_the_branch_main_when_pinned_then_author_and_committer_have_it(self):
        self.assertAddressUsedWhere("branch")

    def assertSigned(self, pin, key):
        self.assertRegex(pin, r"(?m)^gpgsig -----BEGIN PGP SIGNATURE-----$")
        self.assertRegex(pin, rf"(?m)^ signed with .*\b{key}$")

    def assertPinSignedWhere(self, condition):
        """The checkout's own settings sign, with another key and program than the global ones, which don't."""
        # Given
        self.configure_globally(self.signing_settings(self.OTHER_KEY, "exit 1\n", "false"))
        self.configure_where(self.conditions[condition], self.signing_settings(SIGNING_KEY, SIGN, "true"))

        # When / Then
        self.assertSigned(self.ship_the_pin(), SIGNING_KEY)

    def test_given_signing_for_the_checkouts_folder_when_pinned_then_its_program_signs_with_its_key(self):
        self.assertPinSignedWhere("folder")

    def test_given_signing_for_the_branch_main_when_pinned_then_its_program_signs_with_its_key(self):
        self.assertPinSignedWhere("branch")

    def test_given_signing_everywhere_when_pinned_then_the_pin_is_signed(self):
        self.configure_globally(self.signing_settings(SIGNING_KEY, SIGN, "yes"))
        self.assertSigned(self.ship_the_pin(), SIGNING_KEY)

    def test_given_a_key_and_signing_off_when_pinned_then_the_pin_is_not_signed(self):
        self.configure_globally(self.signing_settings(SIGNING_KEY, SIGN, "no"))
        self.assertNotIn("gpgsig", self.ship_the_pin())

    def test_given_signing_everywhere_but_in_the_checkout_when_pinned_then_the_pin_is_not_signed(self):
        self.configure_globally(self.signing_settings(SIGNING_KEY, SIGN, "true"))
        self.configure_where(self.conditions["folder"], "[commit]\n\tgpgSign = false\n")
        self.assertNotIn("gpgsig", self.ship_the_pin())

    def test_given_a_signing_setting_that_is_neither_on_nor_off_when_shipped_then_no_unsigned_pin_goes_out(self):
        # Given
        fixtures.git(self.sandbox, self.marketplace, "config", "commit.gpgSign", "maybe")

        # When / Then
        self.assertNotPinned(self.improve("ship"), self.before)

        # And the next ship pins once the setting is mended.
        fixtures.git(self.sandbox, self.marketplace, "config", "commit.gpgSign", "false")
        self.ship_the_pin()


class MarketplaceRaceTests(KeepsWorkTestCase):
    """S-4: a commit that someone else publishes in the marketplace while ship makes the pin stays on main."""

    def prepare_race(self, fetched=True):
        """Prepare a fix, and someone else's commit that adds an entry to the catalog and a file. Return the lines that
        publish it, and with `fetched` bring it to the user's checkout."""
        self.prepared_branch()
        someone = self.sandbox.root / "elsewhere" / "their-marketplace"
        someone.parent.mkdir(exist_ok=True)
        fixtures.git(self.sandbox, self.sandbox.root, "clone", "-q", fixtures.ssh_url(MARKETPLACE), str(someone))
        document = self.marketplace_document()
        entry = fixtures.marketplace_entry("their-plugin", "https://github.com/acme/their-plugin.git")
        self.document = {**document, "plugins": [*document["plugins"], entry]}
        fixtures.write_files(someone, {
            MARKETPLACE_FILE: json.dumps(self.document, indent=2) + "\n", "NEWS.md": "Another plugin.\n"})
        self.theirs = fixtures.commit_all(self.sandbox, someone, "Add their plugin")
        publish = git_line(someone, "push", "-q", "origin", "HEAD:refs/heads/main")
        return [publish, git_line(self.marketplace, "fetch", "-q", "origin")] if fetched else [publish]

    def assertBothPublished(self, result):
        """Their commit is on main, with the pin alone on top of it now or after the next ship."""
        if result.returncode != 0:
            self.assertNotPinned(result, self.theirs)
            result = self.improve("ship")
        self.assertShipped(result)
        self.assertPinAlone(self.theirs, self.document)

    def test_given_a_commit_published_while_the_pin_is_signed_when_shipped_then_it_stays_under_the_pin(self):
        for fetched in (False, True):
            with self.subTest(fetched_into_the_checkout=fetched):
                # Given
                self.setUp()
                race = self.once_before_the_pin(*self.prepare_race(fetched))
                self.sign_marketplace_commits_with(f"#!/bin/sh\n{race}\n{SIGN}")

                # When
                result = self.improve("ship")

                # Then
                self.assertTrue(self.acted.exists(), "their commit was never published")
                self.assertBothPublished(result)

    def test_given_a_commit_published_at_any_point_of_the_pin_when_shipped_then_it_stays_under_the_pin(self):
        for number, result in self.ships_acting_at_every_point(self.prepare_race):
            with self.subTest(published_before_git_call=number):
                self.assertBothPublished(result)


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


class OpenPullRequestTests(KeepsWorkTestCase):
    """The outcome of an open pull request gives the reason its newest known commit has for a manual merge."""

    def assertAwaitsManualMerge(self, reason):
        result = self.improve("ship")
        self.assertSucceeded(result)
        self.assertStates("OPEN")
        self.assertRegex(result.stdout, rf"awaiting manual merge: {re.escape(self.sandbox.prs()[0]['url'])}; "
                                        rf"reason: [^;\n]*{re.escape(reason)}")

    def test_given_a_commit_added_to_a_pull_request_when_shipped_then_the_reason_is_of_the_newest_commit_there(self):
        # Given a commit that someone added elsewhere, which leaves the pull request with another reason.
        self.prepared_branch(files=AGENT_CHANGE)
        self.assertAwaitsManualMerge("agents/helper.md")
        fixtures.git(self.sandbox, self.clone, "fetch", "-q", "origin", BRANCH)
        fixtures.git(self.sandbox, self.clone, "switch", "-q", "--detach", "FETCH_HEAD")
        fixtures.write_files(self.clone, {"agents/helper.md": None, "loop/helper.py": "VALUE = 1\n"})
        head = fixtures.commit_all(self.sandbox, self.clone, "Add a helper")
        fixtures.git(self.sandbox, self.clone, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
        entry = {**self.sandbox.prs()[0], "headRefOid": head}
        self.sandbox.gh_log.with_suffix(".prs.json").write_text(json.dumps([entry]), encoding="utf-8")

        # When / Then the user's clone doesn't have it, so the reason is that of the commit ship pushed.
        self.assertAwaitsManualMerge("agents/helper.md")
        self.assertFalse(fixtures.has_commit(self.sandbox, self.repo, head))

        # And once the clone has it, the reason is that commit's.
        fixtures.git(self.sandbox, self.repo, "fetch", "-q", "origin", BRANCH)
        self.assertAwaitsManualMerge("loop/helper.py")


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

    def prepare_fix_with_body(self, body):
        """Prepare a fix with a message that is too long for a command's argument."""
        self.prepared_branch()
        message = self.sandbox.root / "message.txt"
        message.write_text(f"{self.SUBJECT}\n\n{body}\n", encoding="utf-8")
        fixtures.git(self.sandbox, self.clone, "switch", "-q", BRANCH)
        fixtures.git(self.sandbox, self.clone, "commit", "-q", "--amend", "-F", str(message))
        fixtures.import_quarantine(self.sandbox, PLUGIN)

    def test_given_a_body_of_40000_four_byte_characters_when_shipped_then_it_is_cut_and_the_fix_ships(self):
        body = "".join(chr(0x1F600 + index % 64) for index in range(40_000))
        self.prepare_fix_with_body(body)
        self.assertPullRequestText(self.SUBJECT, body[:BODY_LIMIT], ["Bump version to 1.2.4", self.SUBJECT])
        self.assertStates("MERGED")

    def test_given_a_body_of_the_longest_length_when_shipped_then_it_is_whole(self):
        body = "é" * (BODY_LIMIT - 1) + "x"
        self.prepare_fix_with_body(body)
        self.assertPullRequestText(self.SUBJECT, body, ["Bump version to 1.2.4", self.SUBJECT])
