"""Black-box acceptance tests for `improve repos`, the installer and `improve ship` with any git repo.

The requirements are the rules K1 to K8 and the rows R4-A33 to R4-A37 of Release 4.3 in
docs/design/improvement-loop-release-4.md, for repos with git; skill folders without git have a file of their own.
"""

import json
from pathlib import Path
import re
import signal
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT, SUPPORT, run  # noqa: E402
from terminal import WaitingCommand, run_on_terminal  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, INSTALL, PLUGIN, InstallTestCase, calls_named, loop_branch,
)
from test_loop_any_remote_acceptance import (  # noqa: E402
    GUIDE_FIX, NO_CHANGE_LEFT, OTHER_HOST, PUSHED, AnyRemoteTestCase,
)
from test_loop_items_acceptance import OTHER_PLUGIN, S1, SKILL_CHANGE  # noqa: E402
from test_loop_ship_keeps_work_acceptance import MARKETPLACE, SECOND_BRANCH, SECOND_CHANGE  # noqa: E402

KILLED_STEP = SUPPORT / "killed_step"
ORDINARY_FILES = {"README.md": "# Notes\n", "src/app.py": "VALUE = 1\n"}
SKILL_FILES = {"SKILL.md": fixtures.SKILL_FRONTMATTER + "Prefer the longer form.\n"}
APP = "notes-app"
CONSENT = (
    "The loop may change {path}, {kind} repo. Nothing leaves this computer until you run improve ship. Every fix "
    "passes the privacy scan first, so in a work repo most fixes stay here for you to apply by hand."
)
BAD_NAME = "{path}: the folder name can't be used in git refs; rename the folder"
NAME_IN_USE = "{path}: another configured repo is named {name}"
SAME_CHECKOUT = "is already configured as {path}"
TWO_MATCHES = "{path} is configured as {first} and {second}; name one of them"
CHANGED_MEANWHILE = "{name} changed while this waited; run it again"
NO_ORIGIN = "{path} is a git repository with no origin"
INSIDE = "{path} is inside the repository {top}; add that instead"
NOT_GIT = "{path} is not a git repository"
NO_MARKETPLACE = "no marketplace configured"
LOOP_REFS = "refs/improvement-loop"


def joined(text):
    """The text with every run of white space as one space, since the design fixes its words but not where they wrap."""
    return " ".join(text.split())


class AnyRepoTestCase(AnyRemoteTestCase):
    """A computer without `gh`, a configured plugin repo on a host other than GitHub, and repos of other kinds."""

    def setUp(self):
        super().setUp()
        # A listing brings the configuration to its present form, so what a command changes later is its own doing.
        self.assertSucceeded(self.improve())

    def config(self):
        return tomllib.loads(self.config_file().read_text(encoding="utf-8"))

    def config_file(self):
        return self.state_file("config.toml")

    def create_repo(self, name=APP, files=None, parent="work"):
        """A checkout whose origin is on the other host."""
        checkout = fixtures.create_checkout(self.sandbox, name, ORDINARY_FILES if files is None else files, parent)
        fixtures.git(self.sandbox, checkout, "remote", "set-url", "origin",
                     f"{OTHER_HOST}/{fixtures.OWNER}/{name}.git")
        return checkout

    def twin(self, name):
        """Another checkout of the plugin's origin, in another folder and under this name."""
        twin = self.sandbox.root / "elsewhere" / name
        twin.parent.mkdir(exist_ok=True)
        fixtures.git(self.sandbox, self.sandbox.root, "clone", "-q", fixtures.ssh_url(PLUGIN), str(twin))
        return twin

    def on_terminal(self, *arguments, typed="y\n", stdout_is_terminal=True, cwd=None, **env):
        """Run improve as a person at a terminal who types this."""
        result = run_on_terminal(self.improve_command(*arguments), self.sandbox.env(**env), cwd or self.sandbox.root,
                                 typed, stdout_is_terminal)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def outside_a_terminal(self, *arguments, typed="y\n"):
        """Run improve with the answer on a pipe."""
        return run(self.improve_command(*arguments), env=self.sandbox.env(), cwd=self.sandbox.root, stdin=typed)

    def assertExit(self, result, code):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)

    def loop_data(self):
        """Everything `improve repos` could change: the configuration, the items, the entries and the plugin's refs."""
        return (self.config_file().read_bytes(), self.items(), fixtures.read_published(self.sandbox),
                fixtures.local_refs(self.sandbox, self.repo))

    def assertGated(self, *arguments):
        """An agent session and a run without a terminal are refused with exit 2, and nothing changes."""
        before = self.loop_data()
        for label, result in {
            "agent session": self.on_terminal(*arguments, CLAUDECODE="1"),
            "input on a pipe": self.outside_a_terminal(*arguments),
            "output on a pipe": self.on_terminal(*arguments, stdout_is_terminal=False),
        }.items():
            with self.subTest(refused=label):
                self.assertExit(result, 2)
                self.assertIn("terminal", result.stderr)
                self.assertNotIn("[y/N]", result.stdout)
                self.assertEqual(self.loop_data(), before)


class ReposCommandTests(AnyRepoTestCase):
    """R4-A33 and R4-A35: the user lists, adds and removes repos (K3, K4 and K5)."""

    # improve repos and improve repos add

    def test_given_a_checkout_on_another_host_when_added_then_it_is_configured_and_listed_as_ordinary(self):
        # Given a setting that adding a repo must keep.
        app = self.create_repo()
        config = self.config_file()
        config.write_text('model = "claude-test-model"\n' + config.read_text(encoding="utf-8"), encoding="utf-8")
        before = self.config()

        # When
        added = self.on_terminal("repos", "add", str(app))
        listed = self.improve("repos")

        # Then the consent text comes before the question.
        self.assertExit(added, 0)
        shown = joined(added.stdout)
        self.assertIn(f"{CONSENT.format(path=app, kind='an ordinary')} Add {APP}? [y/N]", shown)
        after = self.config()
        self.assertItem(after.get("repo", {}).pop(str(app), {}), key=APP, ship="prepare")
        self.assertEqual(after, {**before, "repos": [str(self.repo), str(app)]})
        self.assertSucceeded(listed)
        self.assertEqual(listed.stdout.splitlines(),
                         [f"{PLUGIN}  plugin  {self.repo}", f"{APP}  ordinary  {app}"])

    def test_given_an_answer_other_than_y_when_adding_then_exit_is_1_and_nothing_changes(self):
        # Given
        app = self.create_repo()
        before = self.loop_data()
        for typed in ("n\n", "\n"):
            with self.subTest(typed=typed):
                # When
                result = self.on_terminal("repos", "add", str(app), typed=typed)

                # Then
                self.assertExit(result, 1)
                self.assertIn(f"Add {APP}? [y/N]", result.stdout)
                self.assertEqual(self.loop_data(), before)

    def test_given_no_terminal_or_an_agent_session_when_adding_then_exit_is_2_and_nothing_changes(self):
        self.assertGated("repos", "add", str(self.create_repo()))

    def test_given_a_folder_named_by_a_relative_path_when_added_then_its_own_name_and_path_are_configured(self):
        # Given
        app = self.create_repo()

        # When
        result = self.on_terminal("repos", "add", ".", cwd=app)

        # Then
        self.assertExit(result, 0)
        self.assertIn(f"Add {APP}? [y/N]", result.stdout)
        self.assertEqual(self.config()["repos"], [str(self.repo), str(app)])

    def test_given_each_kind_of_repo_when_listed_then_its_base_decides_the_kind(self):
        # Given a repo of each kind, and one whose manifest and skill aren't on its origin's main.
        nested = self.create_repo("nested-plugin", {
            ".claude-plugin/plugin.json": fixtures.manifest_text("nested-plugin", "1.0.0"), **SKILL_FILES})
        skill = self.create_repo("one-skill", SKILL_FILES)
        app = self.create_repo(files={**ORDINARY_FILES, "skills/example/SKILL.md": SKILL_FILES["SKILL.md"]})
        fixtures.write_files(app, {"plugin.json": fixtures.manifest_text(APP, "1.0.0"), **SKILL_FILES})
        fixtures.commit_all(self.sandbox, app, "Not pushed yet")
        self.sandbox.write_config([self.repo, nested, skill, app], self.marketplace)
        expected = [f"{PLUGIN}  plugin  {self.repo}", f"nested-plugin  plugin  {nested}",
                    f"one-skill  skill  {skill}", f"{APP}  ordinary  {app}"]
        for label, variables in {"terminal": {}, "agent session": {"CLAUDECODE": "1"}}.items():
            with self.subTest(environment=label):
                # When
                result = self.improve("repos", **variables)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(result.stdout.splitlines(), expected)

    def test_given_a_checkout_that_is_gone_when_listed_then_its_line_says_that_it_cannot_be_read(self):
        # Given
        app = self.create_repo()
        self.sandbox.write_config([app, self.repo], self.marketplace)
        app.rename(self.sandbox.root / "moved-away")

        # When
        result = self.improve("repos")

        # Then
        self.assertSucceeded(result)
        gone, present = result.stdout.splitlines()
        self.assertRegex(gone, rf"^{APP}  .*{re.escape(str(app))}; can't be read: \S")
        self.assertEqual(present, f"{PLUGIN}  plugin  {self.repo}")

    def test_given_another_path_to_a_configured_checkout_when_added_then_it_is_refused(self):
        # Given
        link = self.sandbox.root / "elsewhere" / "another-name"
        link.parent.mkdir()
        link.symlink_to(self.repo)
        before = self.loop_data()
        for label, path in {"link": link, "dots": f"{self.repo.parent}/../work/{PLUGIN}"}.items():
            with self.subTest(path=label):
                # When
                result = self.on_terminal("repos", "add", str(path))

                # Then
                self.assertExit(result, 2)
                self.assertIn(SAME_CHECKOUT.format(path=self.repo), result.stderr)
                self.assertNotIn("[y/N]", result.stdout)
                self.assertEqual(self.loop_data(), before)

    def start_and_wait(self, verb, path):
        """Start `improve repos add` or `remove` and return it once it waits at its question."""
        command = WaitingCommand(self.improve_command("repos", verb, str(path)), self.sandbox.env(),
                                 self.sandbox.root)
        self.addCleanup(command.close)
        self.assertTrue(command.wait_for("[y/N]"), command.shown())
        return command

    def test_given_two_folders_of_one_name_when_both_wait_for_an_answer_then_only_the_first_y_adds(self):
        # Given
        first, second = self.create_repo(), self.sandbox.root / "elsewhere" / APP
        second.parent.mkdir()
        fixtures.git(self.sandbox, self.sandbox.root, "clone", "-q", fixtures.ssh_url(APP), str(second))
        waiting = [self.start_and_wait("add", path) for path in (first, second)]

        # When
        added, refused = (command.answer("y\n") for command in waiting)

        # Then
        self.assertExit(added, 0)
        self.assertExit(refused, 2)
        self.assertIn(NAME_IN_USE.format(path=second, name=APP), refused.stderr)
        self.assertEqual(self.config()["repos"], [str(self.repo), str(first)])

    def test_given_a_configuration_deleted_while_adding_waits_when_y_is_typed_then_none_is_created(self):
        # Given
        command = self.start_and_wait("add", self.create_repo())
        config = self.config_file()
        config.unlink()

        # When
        result = command.answer("y\n")

        # Then
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertFalse(config.exists())

    # improve repos remove

    def give_the_loop_data(self):
        """Two repos with items, refs and an entry each. The plugin repo has 4 items, 2 of which have a branch."""
        self.other = self.add_other_plugin()
        other_branch = self.prepare_other_branch()
        self.prepared_branch()
        self.prepared_branch(SECOND_BRANCH, SECOND_CHANGE)
        published = fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        fixtures.publish_branch(self.sandbox, self.other, other_branch)
        self.assertSucceeded(self.improve())
        self.seed()
        self.seed(state="dismissed")
        self.stage(published)
        fixtures.git(self.sandbox, self.repo, "branch", BRANCH, published)
        self.assertEqual((len(self.items_of(PLUGIN)), len(self.quarantined()), len(self.items_of(OTHER_PLUGIN))),
                         (4, 2, 1))

    def stage(self, sha):
        """Leave a staging ref, as a review that was killed during its import does."""
        fixtures.git(self.sandbox, self.repo, "update-ref",
                     f"{fixtures.INCOMING}/crashed-run/{PLUGIN}/20260101000000", sha)

    def remove(self, typed="y\n", path=None, **env):
        return self.on_terminal("repos", "remove", str(path or self.repo), typed=typed, **env)

    def items_of(self, name):
        return {number: item for number, item in self.items().items() if item["repo"] == name}

    def entries_of(self, name):
        return {key: entry for key, entry in fixtures.read_published(self.sandbox).items()
                if key.startswith(f"{name}/")}

    def is_configured(self):
        config = self.config()
        return str(self.repo) in config["repos"] or str(self.repo) in config.get("repo", {})

    def loop_refs(self, name=PLUGIN):
        return fixtures.refs_under(self.sandbox, name, LOOP_REFS)

    def users_own(self):
        """What removing a repo leaves alone: its files, its branches and its origin, and the other repo's data."""
        own_refs = [line for line in fixtures.local_refs(self.sandbox, self.repo).splitlines() if LOOP_REFS not in line]
        origins = [fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, name), "for-each-ref")
                   for name in (PLUGIN, OTHER_PLUGIN)]
        files = {str(path.relative_to(self.repo)): path.read_bytes() for path in sorted(self.repo.rglob("*"))
                 if path.is_file() and ".git" not in path.relative_to(self.repo).parts}
        other = (self.items_of(OTHER_PLUGIN), self.entries_of(OTHER_PLUGIN), self.loop_refs(OTHER_PLUGIN),
                 self.config().get("repo", {}).get(str(self.other)))
        return own_refs, origins, files, other

    def assertRemoved(self):
        self.assertEqual((self.items_of(PLUGIN), self.entries_of(PLUGIN), self.is_configured()), ({}, {}, False))
        self.assertEqual(self.config()["repos"], [str(self.other)])

    def test_given_a_repo_with_loop_data_when_removed_then_only_that_data_and_its_entry_go(self):
        # Given
        self.give_the_loop_data()
        before = self.users_own()

        # When
        result = self.remove()

        # Then
        self.assertExit(result, 0)
        self.assertIn(f"Remove {PLUGIN} and delete the loop's 4 items and 2 branches for it? [y/N]",
                      joined(result.stdout))
        self.assertEqual(result.stdout.splitlines()[-1], f"removed {PLUGIN}; deleted 4 items and 2 branches")
        self.assertRemoved()
        self.assertEqual(self.loop_refs(), {})
        self.assertEqual(self.users_own(), before)

        # And the next listing brings nothing back.
        self.assertEqual({item["repo"] for item in self.listed().values()}, {OTHER_PLUGIN})
        self.assertRemoved()

    def test_given_a_link_whose_checkout_has_another_repos_name_when_removed_then_only_the_links_data_goes(self):
        # Given a link to a checkout whose folder has the name of another configured repo.
        other = self.add_other_plugin()
        linked, link = self.twin(OTHER_PLUGIN), self.sandbox.root / "work" / "tool-link"
        link.symlink_to(linked)
        self.sandbox.write_config([link, other], self.marketplace)
        self.prepare_other_branch()

        # And two fixes and an entry of the link's, and a ref in its checkout that carries the other repo's name.
        for number, files in enumerate((SKILL_CHANGE, SECOND_CHANGE)):
            branch = loop_branch(link.name, number)
            sha = fixtures.create_branch(self.sandbox, linked, branch, files)
            fixtures.set_quarantine_ref(self.sandbox, link.name, branch, sha)
        fixtures.write_published_entry(self.sandbox, link, branch, sha)
        others_ref = fixtures.quarantine_ref(OTHER_PLUGIN, loop_branch(OTHER_PLUGIN, 5))
        fixtures.git(self.sandbox, linked, "update-ref", others_ref, sha)
        other_branch = loop_branch(OTHER_PLUGIN)
        fixtures.write_published_entry(self.sandbox, other, other_branch,
                                       fixtures.quarantine_sha(self.sandbox, OTHER_PLUGIN, other_branch))
        self.assertSucceeded(self.improve())
        self.assertEqual((len(self.items_of(link.name)), len(self.items_of(OTHER_PLUGIN))), (2, 1))
        before = (self.items_of(OTHER_PLUGIN), self.entries_of(OTHER_PLUGIN), self.loop_refs(OTHER_PLUGIN))

        # When
        result = self.remove(path=link)

        # Then
        self.assertExit(result, 0)
        self.assertIn(f"Remove {link.name} and delete the loop's 2 items and 2 branches for it? [y/N]",
                      joined(result.stdout))
        self.assertEqual((self.items_of(link.name), self.entries_of(link.name)), ({}, {}))
        self.assertEqual(self.loop_refs(link.name), {others_ref: sha})
        self.assertEqual(self.config()["repos"], [str(other)])
        self.assertTrue(link.is_symlink())
        self.assertEqual((self.items_of(OTHER_PLUGIN), self.entries_of(OTHER_PLUGIN), self.loop_refs(OTHER_PLUGIN)),
                         before)

    def configure_two_names(self, reverse=False):
        """Configure a checkout and a link to it, and give each name an item with a branch, a dismissed item, a staging
        ref and an entry. Return both paths in the order of the configuration."""
        checkout = self.create_repo("new-name")
        link = checkout.with_name("old-name")
        link.symlink_to(checkout)
        paths = [link, checkout][::-1 if reverse else 1]
        self.sandbox.write_config(paths, self.marketplace)
        for number, path in enumerate(paths):
            branch = loop_branch(path.name, number)
            sha = fixtures.create_branch(self.sandbox, checkout, branch, {"src/app.py": f"VALUE = {number + 2}\n"})
            fixtures.set_quarantine_ref(self.sandbox, path.name, branch, sha)
            fixtures.git(self.sandbox, checkout, "update-ref",
                         f"{fixtures.INCOMING}/crashed-run/{path.name}/20260101000000", sha)
            fixtures.write_published_entry(self.sandbox, path, branch, sha)
            self.seed(path.name, state="dismissed")
        self.assertSucceeded(self.improve())
        for path in paths:
            self.assertEqual([len(part) for part in self.data_of(path)[:3]], [2, 1, 2])
        return paths

    def data_of(self, path):
        """The items, entries and loop refs that carry the name of this path, and its place in the configuration."""
        config, named = self.config(), {ref: sha for ref, sha in self.loop_refs(path.name).items()
                                        if f"/{path.name}/" in ref}
        return (self.items_of(path.name), self.entries_of(path.name), named, str(path) in config["repos"],
                config.get("repo", {}).get(str(path)))

    def test_given_two_configured_names_of_one_checkout_when_one_is_removed_then_the_other_keeps_everything(self):
        for reverse in (False, True):
            for index in (0, 1):
                with self.subTest(reverse=reverse, removed=index):
                    # Given
                    self.setUp()
                    paths = self.configure_two_names(reverse)
                    named, other = paths[index], paths[1 - index]
                    before = self.data_of(other)

                    # When
                    result = self.remove(path=named)

                    # Then
                    self.assertExit(result, 0)
                    self.assertIn(f"Remove {named.name} and delete the loop's 2 items and 1 branch for it? [y/N]",
                                  joined(result.stdout))
                    self.assertEqual(self.data_of(named), ({}, {}, {}, False, None))
                    self.assertEqual(self.data_of(other), before)

    def third_path(self, checkout):
        """Another link to the checkout, which isn't configured."""
        third = self.sandbox.root / "elsewhere" / "third-name"
        third.parent.mkdir(exist_ok=True)
        third.symlink_to(checkout)
        return third

    def test_given_a_path_that_leads_to_two_configured_ones_when_removed_then_it_is_refused(self):
        # Given
        paths = self.configure_two_names()
        third = self.third_path(paths[1])
        before = (self.loop_data(), *map(self.data_of, paths))

        # When
        result = self.remove(path=third)

        # Then
        self.assertExit(result, 2)
        self.assertIn(TWO_MATCHES.format(path=third, first=paths[0], second=paths[1]), joined(result.stderr))
        self.assertNotIn("[y/N]", result.stdout)
        self.assertEqual((self.loop_data(), *map(self.data_of, paths)), before)

    def test_given_a_path_that_leads_to_one_configured_one_when_removed_then_that_one_goes(self):
        for index in (0, 1):
            with self.subTest(configured=index):
                # Given
                self.setUp()
                paths = self.configure_two_names()
                configured, other = paths[index], paths[1 - index]
                self.sandbox.write_config([configured, self.repo], self.marketplace)
                before = self.data_of(other)

                # When
                result = self.remove(path=self.third_path(configured.resolve()))

                # Then
                self.assertExit(result, 0)
                self.assertEqual(self.data_of(configured), ({}, {}, {}, False, None))
                self.assertEqual(self.data_of(other), before)
                self.assertEqual(self.config()["repos"], [str(self.repo)])

    def replace_by_another_checkout(self):
        self.sandbox.write_config([self.twin(PLUGIN), self.other], self.marketplace)

    def take_out_of_the_configuration(self):
        self.sandbox.write_config([self.other], self.marketplace)

    def add_an_item(self):
        self.seed()

    def add_a_branch(self):
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, loop_branch(PLUGIN, 7),
                                    fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH))

    def test_given_a_change_while_removing_waits_when_y_is_typed_then_nothing_is_deleted(self):
        for change in (self.replace_by_another_checkout, self.take_out_of_the_configuration, self.add_an_item,
                       self.add_a_branch):
            with self.subTest(change=change.__name__):
                # Given
                self.setUp()
                self.give_the_loop_data()
                command = self.start_and_wait("remove", self.repo)
                change()
                before = self.loop_data()

                # When
                result = command.answer("y\n")

                # Then
                self.assertExit(result, 1)
                self.assertIn(CHANGED_MEANWHILE.format(name=PLUGIN), joined(result.stderr))
                self.assertEqual(self.loop_data(), before)

    def test_given_an_answer_other_than_y_when_removing_then_exit_is_1_and_nothing_changes(self):
        # Given
        self.give_the_loop_data()
        self.assertSucceeded(self.improve())
        before = self.loop_data()
        for typed in ("n\n", "\n"):
            with self.subTest(typed=typed):
                # When
                result = self.remove(typed)

                # Then
                self.assertExit(result, 1)
                self.assertIn(f"Remove {PLUGIN} and delete", joined(result.stdout))
                self.assertEqual(self.loop_data(), before)

    def test_given_no_terminal_or_an_agent_session_when_removing_then_exit_is_2_and_nothing_changes(self):
        self.give_the_loop_data()
        self.assertSucceeded(self.improve())
        self.assertGated("repos", "remove", str(self.repo))

    def test_given_a_review_or_a_ship_that_runs_when_removing_then_exit_is_3_and_nothing_changes(self):
        # Given
        self.give_the_loop_data()
        self.assertSucceeded(self.improve())
        before = self.loop_data()
        for what in ("review", "ship"):
            with self.subTest(running=what), self.held_run_lock(what):
                # When
                result = self.remove()

                # Then
                self.assertExit(result, 3)
                self.assertEqual(self.loop_data(), before)

    def what_is_left(self):
        """Whether anything is left of each step's data, in the order in which K5 deletes it."""
        return [bool(self.loop_refs() or self.entries_of(PLUGIN)), bool(self.items_of(PLUGIN)), self.is_configured()]

    def remove_killed_before(self, step):
        """Remove the repo with a command that is killed before this step. Return the result and the steps it took."""
        log = self.sandbox.root / "steps.log"
        result = self.remove(PYTHONPATH=str(KILLED_STEP), STUB_STEP_LOG=str(log), STUB_KILLED_STEP=str(step))
        return result, log.read_text(encoding="utf-8").split() if log.exists() else []

    def test_given_a_removal_killed_at_any_step_when_run_again_then_it_finishes(self):
        for step in range(1, 30):
            # Given
            self.setUp()
            self.give_the_loop_data()
            before = self.users_own()

            # When
            result, steps = self.remove_killed_before(step)

            # Then the data went in K5's order, and the path was the last to go.
            left = self.what_is_left()
            self.assertEqual(left, sorted(left), f"left after {steps}")
            if result.returncode == 0:
                self.assertLessEqual({"update-ref", "published.json", "state.json", "config.toml"}, set(steps))
                return
            self.assertExit(result, -signal.SIGKILL)

            # And a second removal deletes what is left.
            if self.is_configured():
                self.assertExit(self.remove(), 0)
            self.assertRemoved()
            self.assertEqual((self.loop_refs(), self.users_own()), ({}, before), f"killed after {steps}")
        self.fail("the removal never finished by itself")

    def test_given_a_repo_taken_out_of_the_configuration_by_hand_when_listed_then_its_items_stay(self):
        # Given
        self.give_the_loop_data()
        listed = self.listed()
        self.sandbox.write_config([self.other], self.marketplace)

        # When / Then
        self.assertEqual({number: item["repo"] for number, item in self.listed().items()},
                         {number: item["repo"] for number, item in listed.items()})

    def move_checkout_away(self):
        self.repo.rename(self.sandbox.root / "moved-away")
        return lambda: (self.sandbox.root / "moved-away").rename(self.repo)

    def make_refs_unlistable(self):
        head, kept = self.repo / ".git" / "HEAD", self.sandbox.root / "kept-HEAD"
        head.rename(kept)
        return lambda: kept.rename(head)

    def test_given_a_checkout_that_cannot_be_read_when_removed_then_its_items_go_and_the_line_names_it(self):
        for lose in (self.move_checkout_away, self.make_refs_unlistable):
            with self.subTest(case=lose.__name__):
                # Given
                self.setUp()
                self.give_the_loop_data()
                numbers, refs = set(self.items_of(PLUGIN)), self.quarantined()
                bring_back = lose()

                # When
                result = self.remove()

                # Then
                self.assertExit(result, 0)
                self.assertIn(f"Remove {PLUGIN} and delete the loop's 4 items for it? [y/N]", joined(result.stdout))
                self.assertIn(f"removed {PLUGIN}; deleted 4 items; couldn't delete its branches in {self.repo}",
                              joined(result.stdout))
                self.assertRemoved()

                # And once that checkout is back and added again, its branches list as new items.
                bring_back()
                self.assertEqual(self.quarantined(), refs)
                self.assertExit(self.on_terminal("repos", "add", str(self.repo)), 0)
                self.listed()
                again = self.items_of(PLUGIN)
                self.assertEqual({item["change"]["head"] for item in again.values()}, set(refs.values()))
                self.assertEqual(set(again) & numbers, set())

    def test_given_no_default_branch_when_removed_then_its_branches_are_deleted_all_the_same(self):
        # Given
        self.give_the_loop_data()
        fixtures.git(self.sandbox, self.repo, "update-ref", "-d", "refs/remotes/origin/main")

        # When
        result = self.remove()

        # Then
        self.assertExit(result, 0)
        self.assertEqual(result.stdout.splitlines()[-1], f"removed {PLUGIN}; deleted 4 items and 2 branches")
        self.assertRemoved()
        self.assertEqual(self.loop_refs(), {})

    def test_given_entries_that_do_not_parse_when_removing_then_exit_is_1_and_the_path_stays(self):
        # Given
        self.give_the_loop_data()
        fixtures.published_file(self.sandbox).write_text("{not json", encoding="utf-8")

        # When
        result = self.remove()

        # Then
        self.assertExit(result, 1)
        self.assertTrue(self.is_configured())
        self.assertEqual(fixtures.published_file(self.sandbox).read_text(encoding="utf-8"), "{not json")

    def test_given_a_ref_that_git_will_not_delete_when_removing_then_the_path_stays_until_it_can(self):
        # Given
        self.give_the_loop_data()
        lock = self.lock_ref(SECOND_BRANCH)

        # When
        refused = self.remove()

        # Then
        self.assertExit(refused, 1)
        self.assertTrue(self.is_configured())
        self.assertEqual(len(self.items_of(PLUGIN)), 4)

        # And once git can delete it, a second removal finishes.
        lock.unlink()
        self.assertExit(self.remove(), 0)
        self.assertRemoved()
        self.assertEqual(self.loop_refs(), {})


class RefusalTests(AnyRepoTestCase):
    """R4-A34: what neither `improve repos add` nor the installer takes, each with the same line (K1 and K2)."""

    def assertRefused(self, path, line):
        """Both commands say the line, and neither asks nor changes config.toml."""
        before = self.config_file().read_bytes()
        added = self.on_terminal("repos", "add", str(path))
        installed = self.run_command(
            INSTALL, ["--repos", str(path), "--marketplace", str(self.marketplace), "--yes"])
        for command, result, code in (("improve repos add", added, 2), ("install.py", installed, 1)):
            with self.subTest(command=command, path=path.name):
                self.assertExit(result, code)
                self.assertIn(line, result.stderr)
                self.assertNotIn("[y/N]", result.stdout)
                self.assertEqual(self.config_file().read_bytes(), before)

    def test_given_a_repository_without_an_origin_when_added_then_it_is_refused(self):
        # Given
        app = self.create_repo()
        fixtures.git(self.sandbox, app, "remote", "remove", "origin")

        # When / Then
        self.assertRefused(app, NO_ORIGIN.format(path=app))

    def test_given_a_name_in_use_in_any_letter_case_when_added_then_it_is_refused(self):
        for name in (PLUGIN, "Widget-Plugin"):
            twin = self.twin(name)
            self.assertRefused(twin, NAME_IN_USE.format(path=twin, name=PLUGIN))

    def test_given_a_name_that_refs_or_branches_cannot_hold_when_added_then_it_is_refused(self):
        for name in ("my repo", "é", "a..b", "x.lock", ".hidden", "-dash", "n" * 101):
            twin = self.twin(name)
            self.assertRefused(twin, BAD_NAME.format(path=twin))

    def test_given_a_name_at_the_limits_when_added_then_it_is_configured(self):
        for name in ("n" * 100, "A.b_c-1", "7"):
            with self.subTest(name=name):
                # Given
                twin = self.twin(name)

                # When / Then
                self.assertExit(self.on_terminal("repos", "add", str(twin)), 0)
                self.assertIn(str(twin), self.config()["repos"])

    def test_given_a_folder_inside_a_repository_when_added_then_it_is_refused_and_names_that_repository(self):
        # Given
        app = self.create_repo(files={**ORDINARY_FILES, "skills/example/SKILL.md": SKILL_FILES["SKILL.md"]})

        # When / Then
        inside = app / "skills" / "example"
        self.assertRefused(inside, INSIDE.format(path=inside, top=app))

    def test_given_a_folder_without_git_when_added_then_it_is_refused(self):
        for name, files in {"plain-folder": {"notes.txt": "Notes.\n"}, "skill-folder": SKILL_FILES}.items():
            folder = self.sandbox.root / "folders" / name
            fixtures.write_files(folder, files)
            self.assertRefused(folder, NOT_GIT.format(path=folder))

    def test_given_an_identity_with_private_text_when_added_then_it_is_refused_and_the_text_is_not_printed(self):
        # Given
        app = self.create_repo()
        address = "dev@" + "".join(["ve", "eva"]) + "-corp.example"
        fixtures.git(self.sandbox, app, "config", "user.email", address)

        # When / Then
        self.assertRefused(app, f"git identity would publish private text; change it first: {app} user.email")
        self.assertNotIn(address, self.on_terminal("repos", "add", str(app)).stderr)


class NoMarketplaceInstallTests(InstallTestCase):
    """R4-A36: the installer needs no marketplace (K6)."""

    def test_given_no_marketplace_when_installed_then_the_config_names_none_and_improve_runs(self):
        # Given a computer with one plugin checkout and no marketplace.
        repo = fixtures.create_plugin_repo(self.sandbox, PLUGIN)

        # When
        result = self.run_command(INSTALL, ["--repos", str(repo), "--yes"])

        # Then
        self.assertSucceeded(result)
        config = tomllib.loads((self.sandbox.state / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual((config["repos"], config.get("marketplace") or None), ([str(repo)], None))
        self.assertSucceeded(run([str(self.shim)], env=self.sandbox.env(), cwd=self.sandbox.root))


class NoMarketplaceTests(AnyRepoTestCase):
    """R4-A36: ship and reviews without a configured marketplace (K6 and K7)."""

    def setUp(self):
        super().setUp()
        self.sandbox.write_config([self.repo], None)

    def test_given_no_marketplace_when_a_fix_merges_on_github_then_it_is_done_and_ship_says_why_nothing_is_pinned(self):
        # Given
        self.use_github()
        self.prepared_branch()
        pinned = self.origin_main_of(MARKETPLACE)

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertEqual([pr["state"] for pr in self.sandbox.prs()], ["MERGED"])
        self.assertRegex(result.stdout, rf"(?m)^{PLUGIN} {BRANCH}: merged .*\b{NO_MARKETPLACE}\b")
        self.assertState(1, "done", "shipped")
        self.assertCleanedUp()
        self.assertEqual(self.origin_main_of(MARKETPLACE), pinned)

    def install_without_naming_one(self, search):
        """Install again with no --marketplace, where the installer looks in this folder. Return what it configured."""
        result = self.run_command(INSTALL, ["--repos", str(self.repo), "--search", str(search), "--yes"])
        self.assertSucceeded(result)
        self.assertEqual(self.config()["repos"], [str(self.repo)])
        return self.config().get("marketplace")

    def test_given_a_configured_marketplace_when_installed_without_naming_one_then_it_is_kept(self):
        # Given a configured marketplace, and another one where the installer looks.
        self.sandbox.write_config([self.repo], self.marketplace)
        other = self.sandbox.root / "elsewhere" / MARKETPLACE
        other.parent.mkdir()
        fixtures.git(self.sandbox, self.sandbox.root, "clone", "-q", fixtures.ssh_url(MARKETPLACE), str(other))
        empty = self.sandbox.root / "empty"
        empty.mkdir()
        for label, search in {"another is found": other.parent, "none is found": empty}.items():
            with self.subTest(case=label):
                # When / Then
                self.assertEqual(self.install_without_naming_one(search), str(self.marketplace))

    def test_given_no_configured_marketplace_when_installed_without_naming_one_then_the_one_found_is_taken(self):
        # When / Then
        self.assertEqual(self.install_without_naming_one(self.marketplace.parent), str(self.marketplace))

    def test_given_no_marketplace_when_a_session_is_reviewed_then_the_agent_loads_the_plugin_that_runs_the_loop(self):
        # When
        self.review(S1, {"verdict": "clean"})

        # Then
        (started,) = self.sandbox.claude_runs()
        arguments = started["argv"]
        self.assertEqual(arguments.count("--plugin-dir"), 1, arguments)
        self.assertEqual(Path(arguments[arguments.index("--plugin-dir") + 1]).resolve(), PLUGIN_ROOT)
        self.assertNotIn("enabledPlugins", json.loads(arguments[arguments.index("--settings") + 1]))
        self.assertIsNone(started["input"]["marketplace"])


class OrdinaryShipTests(AnyRepoTestCase):
    """R4-A37: only a plugin repo's fix gets the manifest checks and the version bump (K8)."""

    CHANGE = {"README.md": "# Notes\n\nHow to start.\n"}

    def prepare(self, kind_files, change):
        """Configure a repo with these files, and prepare a fix for it. Return the fix's commit."""
        self.app = self.create_repo(files=kind_files)
        self.branch = loop_branch(APP)
        clone = fixtures.create_clone(self.sandbox, APP)
        self.sandbox.write_config([self.app], self.marketplace)
        return fixtures.create_branch(self.sandbox, clone, self.branch, change)

    def assertPushedAsPrepared(self, result, fix):
        """The origin has the fix's own commit: its base hasn't moved, and ship added nothing."""
        self.assertExit(result, 0)
        self.assertEqual((result.stdout, result.stderr), (f"{APP} {self.branch}: {PUSHED}\n", ""))
        self.assertEqual(self.on_origin(self.branch, APP), fix)
        self.assertState(1, "done", "pushed")

    def test_given_a_repo_without_a_manifest_when_shipped_then_its_fix_goes_out_as_it_is(self):
        for kind, files in {"ordinary": ORDINARY_FILES, "skill": SKILL_FILES}.items():
            with self.subTest(kind=kind):
                # Given
                self.setUp()
                fix = self.prepare(files, self.CHANGE)

                # When / Then
                self.assertPushedAsPrepared(self.improve("ship"), fix)

    def test_given_a_fix_that_adds_manifests_when_shipped_then_the_base_decides_and_none_is_checked(self):
        # Given two manifests whose versions a plugin repo's check would refuse.
        fix = self.prepare(ORDINARY_FILES, {**self.CHANGE, **fixtures.manifests(APP, "1.0.0", "2.0.0")})

        # When / Then
        self.assertPushedAsPrepared(self.improve("ship"), fix)

    def test_given_an_ordinary_repo_on_github_when_shipped_then_the_pull_request_holds_the_fix_as_it_is(self):
        # Given
        fix = self.prepare(ORDINARY_FILES, self.CHANGE)
        fixtures.git(self.sandbox, self.app, "remote", "set-url", "origin", fixtures.ssh_url(APP))
        self.install_gh()

        # When
        result = self.improve("ship")

        # Then
        self.assertExit(result, 0)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr create")), 1, result.stdout)
        (pull_request,) = self.sandbox.prs()
        self.assertEqual(pull_request["head"], self.branch)
        self.assertNotIn("manifest check", result.stdout)
        tree = fixtures.git(self.sandbox, self.app, "rev-parse", f"{fix}^{{tree}}")
        shipped = pull_request["mergeCommit"] or self.on_origin(self.branch, APP)
        self.assertEqual(fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, APP), "rev-parse",
                                      f"{shipped}^{{tree}}"), tree)

    def test_given_an_ordinary_fix_that_is_on_the_default_branch_when_shipped_then_ship_says_nothing_is_left(self):
        # Given
        self.prepare(ORDINARY_FILES, self.CHANGE)
        fixtures.push_upstream_commit(self.sandbox, APP, self.CHANGE)

        # When
        result = self.improve("ship")

        # Then
        self.assertExit(result, 1)
        self.assertRegex(result.stdout, rf"(?m)^{APP} {re.escape(self.branch)}: {re.escape(NO_CHANGE_LEFT)}"
                                        r"(origin/)?main; to drop it, run improve dismiss 1$")
        self.assertIsNone(self.on_origin(self.branch, APP))

    def test_given_a_plugin_repo_when_shipped_then_its_version_is_raised_in_both_manifests(self):
        # Given
        self.prepared_branch(files=SKILL_CHANGE)

        # When / Then
        self.assertPushed(self.improve("ship"))
        for path in fixtures.manifests(PLUGIN, "1.2.4"):
            manifest = json.loads(fixtures.origin_file(self.sandbox, PLUGIN, path, BRANCH))
            self.assertEqual(manifest["version"], "1.2.4")

    def test_given_a_plugin_repo_whose_fix_removes_the_manifests_when_shipped_then_the_check_still_runs(self):
        # Given
        removed = dict.fromkeys(fixtures.manifests(PLUGIN, "1.2.3"))
        fix = self.prepared_branch(files={**GUIDE_FIX, **removed})

        # When
        result = self.improve("ship")

        # Then
        self.assertFailedWith(result, f"{PLUGIN} {BRANCH}: failed: manifest check failed: ")
        self.assertNotShipped(sha=fix)
