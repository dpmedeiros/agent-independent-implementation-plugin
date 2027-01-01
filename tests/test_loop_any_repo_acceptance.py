"""Black-box acceptance tests for `improve repos`, the installer and `improve ship` with any git repo.

The requirements are the rules K1 to K8 and the rows R4-A33 to R4-A37 of Release 4.3 in
docs/design/improvement-loop-release-4.md, for repos with an `origin`;
tests/test_loop_no_folders_acceptance.py has the refusal of any other folder.
`improve fix` follows the rules K38 to K40 and the rows R4-A59 and R4-A60.
"""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import sys
import tomllib
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import (  # noqa: E402
    PLUGIN_ROOT, REAL_GIT, SUPPORT, install_stub_git, read_json_lines, run, write_executable,
)
from session_fixtures import Transcript  # noqa: E402
from terminal import WaitingCommand, run_on_terminal  # noqa: E402
import timer_fixtures as timers  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, EARLIER_SESSION, INSTALL, PLUGIN, InstallTestCase, calls_named, credential_environment, lock_is_free,
    item_document, loop_branch, process_alive, session_entry, wait_until,
)
from test_loop_any_remote_acceptance import (  # noqa: E402
    GUIDE_FIX, NO_CHANGE_LEFT, OTHER_HOST, PUSHED, AnyRemoteTestCase,
)
from test_loop_auto_acceptance import noon_zone  # noqa: E402
from test_loop_items_acceptance import (  # noqa: E402
    AGENT_CHANGE, CI_CHANGE, HIDDEN_TEXT, NO_PLAN, OTHER_PLUGIN, S1, S2, SKILL_CHANGE, commit, finding,
)
from test_loop_program_lookup_acceptance import binding_modes_prefix  # noqa: E402
from test_loop_review_acceptance import CONTROL_TEXT, MORE_THAN_ANY_DISK  # noqa: E402
from test_loop_ship_keeps_work_acceptance import MARKETPLACE, SECOND_BRANCH, SECOND_CHANGE  # noqa: E402

KILLED_STEP = SUPPORT / "killed_step"
# A sitecustomize.py that refuses the private directory each agent gets, as a full disk does, once STUB_STARTS_FILE
# has a line.
FULL_DISK_AFTER_THE_START = """\
import errno, os, sys


def refuse(event, arguments):
    if event == "tempfile.mkdtemp" and "improvement-loop-gh-" in str(arguments[0]):
        if os.path.getsize(os.environ["STUB_STARTS_FILE"]):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), arguments[0])


sys.addaudithook(refuse)
"""
# A sitecustomize.py that presses Ctrl+C on improve itself, once, at the step STUB_STOP_AT names: `clones`, the first
# clone of a run; `removal`, when the run directory's own entry goes; or `sweep`, the first git command after that. It
# writes the file STUB_STOPPED_FILE as it does.
STOP_AT_A_STEP = """\
import os, signal, sys

STEP, STOPPED = os.environ.get("STUB_STOP_AT"), os.environ.get("STUB_STOPPED_FILE")
seen = set()


def stop(event, arguments):
    if event == "os.rmdir" and arguments[0] == "fix-1":
        seen.add("removal")
    elif event == "subprocess.Popen" and "removal" in seen:
        seen.add("sweep")
    elif event == "subprocess.Popen" and "init" in arguments[1]:
        seen.add("clones")
    if STEP in seen and "stopped" not in seen:
        seen.add("stopped")
        open(STOPPED, "x").close()
        os.kill(os.getpid(), signal.SIGINT)


if STEP:
    sys.addaudithook(stop)
"""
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
INSIDE = "{path} is inside the repository {top}; add that instead"
NO_MARKETPLACE = "no marketplace configured"
LOOP_REFS = "refs/improvement-loop"
FIX_CONSENT = (
    f"This starts a model run that prepares a fix for #1 in a copy of {PLUGIN}. Nothing in your files changes until "
    "you run improve ship."
)
FIX_HELP = ("improve fix <id> Prepare a fix for an item: a model run that follows its brief. Nothing changes until you "
            "ship it.")
FIX_PREPARED = "prepared a fix for #{number}; run improve show {number}"
FIX_REFUSED = "not kept: the branch was refused"
# A brief as a review's finding gives it, and as the loop stores one (K42).
BRIEF = {
    "place": "The section on releases", "evidence": "The session repeated the release step twice.", "lines": [4, 9],
    "change": "Name the release step once.", "ruled_out": "A new section, which would repeat it again.",
    "verify": "Read the section from the start.",
}
STORED_BRIEF = {**BRIEF, "session": EARLIER_SESSION, "base": "a" * 40, "at": "2026-12-20T10:00:00+00:00"}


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

    def test_given_a_checkout_the_user_cannot_enter_when_listed_or_removed_then_it_counts_as_unread(self):
        prefix = binding_modes_prefix()
        if prefix is None:
            self.skipTest("modes don't bind this process, and setpriv can't drop the capabilities that override them")
        # Given
        self.give_the_loop_data()
        refs = self.quarantined()
        mode = self.repo.stat().st_mode
        self.addCleanup(os.chmod, self.repo, mode)
        os.chmod(self.repo, 0)

        def bound(*arguments):
            return run_on_terminal([*prefix, *self.improve_command(*arguments)], self.sandbox.env(),
                                   self.sandbox.root, "y\n")

        # When
        listed, removed = bound("repos"), bound("repos", "remove", str(self.repo))

        # Then
        self.assertExit(listed, 0)
        (line,) = [line for line in listed.stdout.splitlines() if line.startswith(f"{PLUGIN} ")]
        self.assertIn("; can't be read: ", line)
        self.assertNotIn("needs git and an origin", line)
        self.assertExit(removed, 0)
        self.assertIn(f"Remove {PLUGIN} and delete the loop's 4 items for it? [y/N]", joined(removed.stdout))
        self.assertIn(f"removed {PLUGIN}; deleted 4 items; couldn't delete its branches in {self.repo}",
                      joined(removed.stdout))
        os.chmod(self.repo, mode)
        self.assertEqual(self.quarantined(), refs)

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


class ConfiguredCheckoutTests(AnyRepoTestCase):
    """O38, R3-19: a git command the loop runs in a configured checkout has no transport and no lazy fetch."""

    BOUNDED = {"GIT_ALLOW_PROTOCOL": "/" * 4096, "GIT_NO_LAZY_FETCH": "1"}

    def git(self, checkout, *arguments):
        return fixtures.git(self.sandbox, checkout, *arguments)

    def test_given_a_partial_checkout_with_unpeeled_packed_refs_when_reviewed_then_deleting_staging_runs_nothing(self):
        # Given a leftover staging ref, packed beside a tag of a missing object in a file that says nothing about peeled
        # tags: deleting the ref rewrites the file, and git then reads the tag's object to peel it.
        checkout = self.create_repo("tools")
        self.sandbox.write_config([checkout], self.marketplace)
        contacts, program = self.sandbox.root / "contacts", self.sandbox.root / "serve"
        write_executable(program, f"#!/bin/sh\necho contacted >> {shlex.quote(str(contacts))}\nexit 1\n")
        for key, value in (("core.repositoryFormatVersion", "1"), ("extensions.partialClone", "objects"),
                           ("remote.objects.promisor", "true"), ("remote.objects.partialclonefilter", "blob:none"),
                           ("remote.objects.url", str(checkout)), ("remote.objects.uploadpack", str(program)),
                           ("core.sshCommand", str(program))):
            self.git(checkout, "config", key, value)
        staging = "refs/improvement-loop/incoming/old/tools/fix"
        packed = f"{self.git(checkout, 'rev-parse', 'HEAD')} {staging}\n{'1' * 40} refs/tags/gone\n"
        (checkout / ".git" / "packed-refs").write_text(packed, encoding="utf-8")
        control = self.sandbox.root / "control"
        shutil.copytree(checkout, control)
        run([REAL_GIT, "-C", str(control), "update-ref", "-d", staging], self.sandbox.env())
        if not contacts.exists():
            self.skipTest("this git fetches nothing while it peels, so it can't show the fault")
        contacts.unlink()

        # When
        self.assertExit(self.improve("review"), 0)

        # Then
        self.assertFalse(contacts.exists(), "a program of the repository's ran")
        self.assertEqual(self.git(checkout, "for-each-ref", "refs/improvement-loop/incoming/"), "")

    def test_given_a_configured_checkout_when_any_command_but_ship_uses_it_then_every_git_call_there_is_bounded(self):
        """`improve ship` fetches by design and is not run here. Two other kinds of call are not bounded this way, and
        each is named below: the clone's fetch and the import of a fix."""
        # Given
        folder, added = self.create_repo("tools"), self.create_repo("other-tools")
        self.sandbox.write_config([folder], self.marketplace)
        self.seed("tools")
        head = self.git(folder, "rev-parse", "HEAD")
        held = self.git(folder, "commit-tree", "HEAD^{tree}", "-p", head, "-m", "Held")
        log = install_stub_git(self.sandbox.bin, self.sandbox.root)
        # The clone's fetch runs in the clone and names the checkout. Its upload-pack command bounds the checkout's side.
        upload_pack = "--upload-pack=" + " ".join(f"{name}={value}" for name, value in self.BOUNDED.items())
        upload_pack += " git-upload-pack"
        loose, seen, imports = set(), set(), []

        def inside(path):
            return any(Path(path).resolve().is_relative_to(each.resolve()) for each in (folder, added))

        def use(step, command):
            before = len(read_json_lines(log)) if log.exists() else 0
            command()
            for call in read_json_lines(log)[before:] if log.exists() else []:
                argv, env, words = call["argv"], call["env"], list(call["argv"])
                place = Path(call["cwd"])
                if "-C" in words:
                    place /= words[words.index("-C") + 1]
                    del words[words.index("-C"):words.index("-C") + 2]
                while "-c" in words:
                    del words[words.index("-c"):words.index("-c") + 2]
                bounded = {name: env.get(name) for name in self.BOUNDED} == self.BOUNDED
                if inside(place):
                    seen.add((step, words[0]))
                    if not bounded:
                        loose.add((step, " ".join(words[:2])))
                elif inside(env.get("GIT_OBJECT_DIRECTORY", place)):
                    # The import of a fix: it runs in a repository of the loop's own, so it reads no config of the
                    # checkout, and it writes into the checkout's object folder by a fetch over a local path.
                    imports.append((words[0], place.is_relative_to(self.sandbox.state / "runs"),
                                    env.get("GIT_NO_LAZY_FETCH"), env.get("GIT_CONFIG_GLOBAL")))
                elif any(str(each) in word for each in (folder, added) for word in argv):
                    if not (words[0] == "fetch" and upload_pack in words):
                        loose.add((step, "names the checkout: " + " ".join(words[:2])))

        def quarantine(second):
            self.git(folder, "update-ref", fixtures.quarantine_ref("tools", loop_branch("tools", second)), held)

        def leave_staging():
            self.git(folder, "update-ref", "refs/improvement-loop/incoming/old/tools/fix", head)

        def succeeded(*command):
            self.assertExit(self.on_terminal(*command), 0)

        def ran(*command):
            """Run a command whose answer doesn't matter here."""
            self.on_terminal(*command)

        def reviewed():
            leave_staging()
            self.review(S1, {"verdict": "clean"}, cwd=folder)

        def fixed():
            leave_staging()
            branch = loop_branch("tools")
            self.prepare_fix(1, branch, commits=[commit(branch, {"new.md": "New.\n"}, repo="tools")])

        def cleared():
            quarantine(2)
            (number,) = [item["id"] for item in self.status()["items"] if item["id"] != 1]
            succeeded("clear", str(number))

        def cleaned_up():
            branch = loop_branch("tools", 3)
            quarantine(3)
            change = {"branch": branch, "head": held, "head_date": None, "check": None, "shown": None,
                      "tests": None, "gate": None}
            stored = self.stored_state()
            stored["items"]["9"] = item_document(9, "done", reason="shipped", repo="tools", change=change,
                                                 last_seen="2026-01-01", updated="2026-01-01T00:00:00+00:00")
            stored["next_id"] = 10
            self.state_file("state.json").write_text(json.dumps(stored), encoding="utf-8")
            self.assertExit(self.improve("review"), 0)

        def removed():
            quarantine(4)
            leave_staging()
            succeeded("repos", "remove", str(folder))

        # When
        for step, command in (
                ("repos add", lambda: succeeded("repos", "add", added)),
                ("repos", lambda: self.assertExit(self.improve("repos"), 0)),
                ("review --dry-run", lambda: self.assertExit(self.improve("review", "--dry-run"), 0)),
                ("review", reviewed), ("fix", fixed), ("list", self.status),
                ("show", lambda: self.shown(1)), ("show --detail", lambda: self.shown(1, "--detail")),
                ("report", lambda: ran("report")), ("review --auto", lambda: ran("review", "--auto")),
                ("dismiss", lambda: self.dismiss(1)), ("clear", cleared), ("cleanup", cleaned_up),
                ("install", lambda: self.assertExit(self.run_command(INSTALL, ["--repos", str(folder), "--yes"]), 0)),
                ("repos remove", removed)):
            with self.subTest(step):
                use(step, command)

        # Then
        writers = {"review", "fix", "dismiss", "clear", "cleanup", "repos remove"}
        self.assertLessEqual({(step, "update-ref") for step in writers}, seen, "a step deleted or wrote no ref")
        self.assertEqual(self.git(folder, "for-each-ref", "refs/improvement-loop/"), "")
        self.assertIn("fetch", [word for word, *_ in imports], "no fix was imported")
        self.assertEqual({tuple(settings) for _, *settings in imports}, {(True, "1", "/dev/null")})
        self.assertEqual(sorted(loose), [])


class ReservedPlaceTests(AnyRepoTestCase):
    """K2: a git checkout with an origin is added wherever it lies."""

    def test_given_a_checkout_in_the_home_or_claude_directory_when_added_or_installed_then_it_is_configured(self):
        home, claude = self.sandbox.home, self.sandbox.home / ".claude"
        moved = self.create_repo("dotfiles")
        shutil.move(moved / ".git", home / ".git")
        plugin = self.create_repo("app", parent=str((claude / "plugins" / "marketplaces").relative_to(
            self.sandbox.root)))
        start = self.config_file().read_bytes()
        for label, path in {"the home directory": home, "in the Claude directory's plugins": plugin}.items():
            for command, add in (("repos add", lambda: self.on_terminal("repos", "add", str(path))),
                                 ("install.py", lambda: self.run_command(INSTALL, ["--repos", str(path), "--yes"]))):
                with self.subTest(label, command=command):
                    # Given
                    self.config_file().write_bytes(start)

                    # When
                    result = add()

                    # Then
                    self.assertExit(result, 0)
                    self.assertIn(str(path), self.config()["repos"])
                    self.assertIn(f"{path.name}  ordinary  {path}\n", self.improve("repos").stdout)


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
        self.assertEqual((result.stdout, result.stderr), (f"{APP} {self.branch}: {PUSHED}; ship ran no tests\n", ""))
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
                                        r"(origin/)?main; to drop it, run improve dismiss 1; ship ran no tests$")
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


class FixTestCase(AnyRepoTestCase):
    """A person at a terminal asks for a fix of an item, and the claude stub is the agent that prepares it."""

    def seed_brief(self, **fields):
        """Add an open finding with a brief, as a review of an earlier session leaves it. Return its number."""
        return self.seed(**{"files": [], "brief": STORED_BRIEF, "last_fix": None, **fields})

    @staticmethod
    def prepared(branch=BRANCH, **fields):
        return {"verdict": "changed", "branch": branch, "reason": None, "tests": "42 passed", **fields}

    @staticmethod
    def not_prepared(reason="no longer in the current code"):
        return {"verdict": "note-only", "branch": None, "reason": reason, "tests": None}

    def agent(self, note=None, commits=(), number=1, **env):
        """The environment in which the agent of the item's fix run makes these commits and writes this note."""
        notes = {f"fix:{number}": [{"item": number, **note} if isinstance(note, dict) else note]} if note else {}
        return {"IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(), "STUB_CLAUDE_NOTE": json.dumps(notes),
                "STUB_CLAUDE_COMMIT": json.dumps(list(commits)), **env}

    def fix(self, note=None, commits=(), number=1, typed="y\n", **env):
        """Run `improve fix` for the item, and answer its question with this."""
        return self.on_terminal("fix", str(number), typed=typed, **self.agent(note, commits, number, **env))

    def fix_with_commit(self, branch=BRANCH, number=1, **options):
        """Run `improve fix` with an agent that commits a fix on the branch and names it."""
        return self.fix(self.prepared(branch), [commit(branch)], number, **options)

    def start_fix(self, note=None, commits=(), **env):
        """Start `improve fix 1` and return it once it waits at its question."""
        command = WaitingCommand(self.improve_command("fix", "1"), self.sandbox.env(**self.agent(note, commits, **env)),
                                 self.sandbox.root)
        self.addCleanup(command.close)
        if not command.wait_for("[y/N]"):
            ended = command.finish(timeout=5)
            self.fail(f"improve fix didn't ask: {ended.stdout}{ended.stderr}")
        return command

    def start_gated_fix(self, note=None, commits=(), **env):
        """Start a fix run and wait until its agent has done its work. Return it and what lets the agent end."""
        ready, release = (self.sandbox.root / f"fix.{name}" for name in ("ready", "release"))
        gate = json.dumps({"ready": str(ready), "release": str(release), "on": "fix:1"})
        command = self.start_fix(note, commits, STUB_CLAUDE_GATE=gate, **env)
        self.addCleanup(release.touch)
        command.type("y\n")
        wait_until(lambda: ready.exists() or command.process.poll() is not None, 20)
        self.assertTrue(ready.exists(), command.shown())
        return command, release.touch

    # Automatic reviews

    def idle_session(self):
        """A session that `--auto` reviews: idle for three hours, in a repo with a later commit by the user."""
        config = self.config_file()
        config.write_text(re.sub(r"(?m)^installed_at = .*$", 'installed_at = "2026-01-01T00:00:00+00:00"',
                                 config.read_text(encoding="utf-8")), encoding="utf-8")
        now = datetime.now(timezone.utc)
        start, end = now - timedelta(hours=4), now - timedelta(hours=3)
        transcript = Transcript(self.sandbox.home / ".claude")
        transcript.user("Improve the guide.", start, self.repo)
        transcript.assistant("Done.", end, self.repo)
        transcript.write(end)
        self.commit_by_hand(f"docs/{transcript.short_id}.md")
        return transcript.session_id

    def commit_by_hand(self, path):
        fixtures.write_files(self.repo, {path: "By hand.\n"})
        fixtures.commit_all(self.sandbox, self.repo, "By hand")

    def preview(self):
        result = self.improve("review", "--dry-run")
        self.assertSucceeded(result)
        return result.stdout

    def auto(self, session, **env):
        """Run `improve review --auto` as the timer does. Return the sessions it reviewed."""
        before = len(self.sandbox.claude_runs())
        note = json.dumps({session: [{"session": session, "verdict": "clean"}]})
        result = self.improve("review", "--auto", STUB_CLAUDE_NOTE=note,
                              IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command(), **env)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return [entry["session"] for entry in self.sandbox.claude_runs()[before:]]

    def write_starts(self, count):
        """Record this many reviews that started just now, of sessions that no transcript has."""
        at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        lines = [{"session": str(uuid.uuid4()), "run_started": at, "at": at} for _ in range(count)]
        (self.sandbox.state / "starts.jsonl").write_text("".join(f"\n{json.dumps(line)}" for line in lines),
                                                         encoding="utf-8")

    # What is left

    def fix_runs(self):
        return [entry for entry in self.sandbox.claude_runs() if str(entry["session"]).startswith("fix:")]

    def starts(self):
        return read_json_lines(self.sandbox.state / "starts.jsonl")

    def fix_starts(self):
        return [start for start in self.starts() if start.get("kind") == "fix"]

    def shown(self, number=1, **env):
        result = self.improve("show", str(number), **env)
        self.assertSucceeded(result)
        return result.stdout

    def answered(self, result):
        """The lines printed once the question was answered. The design doesn't say which stream has them."""
        _, asked, rest = result.stdout.partition("[y/N]")
        self.assertTrue(asked, f"improve fix didn't ask: {result.stdout}{result.stderr}")
        return [line.strip().removeprefix("improve: ") for line in rest.splitlines() + result.stderr.splitlines()]

    def assertLockIsFree(self):
        self.assertTrue(wait_until(lambda: lock_is_free(self.sandbox.state / "worker.lock"), 10))

    def assertNoRun(self, items):
        """No fix run and no start of one was made, and the items are as they were."""
        self.assertEqual((self.fix_runs(), self.fix_starts(), self.items()), ([], [], items))

    def assertPrepared(self, result, branch=BRANCH, number=1, state="waiting", reason="ready-to-ship"):
        """The branch is the item's change, its ref holds the agent's commit, and the command said so."""
        self.assertIn(FIX_PREPARED.format(number=number), self.answered(result))
        self.assertExit(result, 0)
        self.assertState(number, state, reason)
        head = self.committed(branch)
        self.assertItem(self.item(number)["change"], branch=branch, head=head)
        self.assertEqual(self.quarantined().get(fixtures.quarantine_ref(PLUGIN, branch)), head)
        self.assertNoStagingRefs()

    def assertNotFixed(self, result, outcome, number=1):
        """The command and the item give this result, and the item is open without a change as before."""
        self.assertIn(f"fix: {outcome}", self.answered(result))
        self.assertExit(result, 1)
        item = self.item(number)
        self.assertWithoutChange(item)
        self.assertEqual((set(item["last_fix"]), item["last_fix"]["result"]), ({"at", "result"}, outcome))
        self.assertIsNotNone(datetime.fromisoformat(item["last_fix"]["at"]).tzinfo)
        again = rf"(?m)^fix: {re.escape(outcome)} on \d{{4}}-\d\d-\d\d; run improve fix {number} to try again$"
        self.assertRegex(self.shown(number), again)
        self.assertNoStagingRefs()


class FixCommandTests(FixTestCase):
    """R4-A59: what `improve fix` takes, asks and refuses, before a run starts (K38)."""

    # Consent

    def test_given_a_reviewed_problem_when_a_fix_is_asked_for_then_its_plan_and_the_consent_come_first(self):
        # Given an item that a review with a brief made.
        self.review(S1, self.noted(finding(target=str(self.repo), files=[], brief=BRIEF)))
        shown = self.shown().rstrip("\n")
        items = self.items()

        # When
        result = self.fix(typed="n\n")

        # Then
        self.answered(result)
        before, _, after = result.stdout.partition(shown)
        self.assertEqual(before.strip(), "")
        self.assertEqual(joined(after).strip(), f"{FIX_CONSENT} Prepare a fix for #1? [y/N]")
        for text in (BRIEF["place"], BRIEF["change"]):
            self.assertIn(text, shown)
        self.assertNotIn("improve apply", result.stdout)
        self.assertExit(result, 1)
        self.assertNoRun(items)

    def test_given_an_answer_other_than_y_when_asked_then_exit_is_1_and_nothing_changes(self):
        # Given
        self.seed_brief()
        before = self.loop_data()
        for typed in ("n\n", "\n"):
            with self.subTest(typed=typed):
                # When
                result = self.fix_with_commit(typed=typed)

                # Then
                self.answered(result)
                self.assertExit(result, 1)
                self.assertNoRun(before[1])
                self.assertEqual(self.loop_data(), before)

    def test_given_y_when_asked_then_one_fix_run_starts_under_the_run_lock_and_its_result_is_printed(self):
        # Given
        self.seed_brief()

        # When
        command, release = self.start_gated_fix(self.prepared(), [commit(BRANCH)])

        # Then other commands that need the lock name the fix run.
        for arguments in (("review",), ("ship",)):
            with self.subTest(refused=arguments):
                refused = self.improve(*arguments)
                self.assertExit(refused, 3)
                self.assertRegex(refused.stderr, r"A fix run started at .* is running\.")
        self.assertRegex(self.improve().stdout, r"(?m)^A fix run started at .* is running\.$")
        release()
        self.assertPrepared(command.finish())
        (started,) = self.fix_runs()
        self.assertItem(started["lock"], what="fix", started_by="user")
        self.assertLockIsFree()

    def test_given_a_plan_with_hostile_text_when_shown_then_it_neither_controls_the_terminal_nor_forges_a_line(self):
        # Given
        forged = FIX_PREPARED.format(number=1)
        self.seed_brief(summary=f"A cause.\n{forged}\x1b[2J", source="docs/\u202ex.md\nstate: done",
                        brief={**STORED_BRIEF, "place": f"Here\u2066\n{forged}", "change": f"This\x9b1A\r\n{forged}"})

        # When
        result = self.fix(typed="n\n")

        # Then
        self.answered(result)
        self.assertNotRegex(result.stdout + result.stderr, CONTROL_TEXT)
        lines = result.stdout.splitlines()
        self.assertNotIn(forged, lines)
        self.assertNotIn("state: done", lines)

    # Refusals

    def test_given_no_terminal_or_an_agent_session_when_asked_for_a_fix_then_exit_is_2_and_nothing_changes(self):
        self.seed_brief()
        self.assertGated("fix", "1")
        self.assertEqual((self.fix_runs(), self.fix_starts()), ([], []))

    def assertRefusedFix(self, number, line):
        """The command said this, asked nothing, started no run and changed nothing."""
        before = self.loop_data()
        result = self.fix_with_commit(number=number)
        self.assertExit(result, 2)
        self.assertIn(line, [text.removeprefix("improve: ") for text in result.stderr.splitlines()])
        self.assertNotIn("[y/N]", result.stdout)
        self.assertNoRun(before[1])
        self.assertEqual(self.loop_data(), before)

    def test_given_an_item_that_cannot_get_a_fix_when_asked_then_its_line_says_why_and_nothing_changes(self):
        # Given an item with a fix, and one of each other kind that is refused.
        self.prepared_branch()
        self.assertEqual(set(self.listed()), {1})
        no_plan = {"brief": {**STORED_BRIEF, "place": None, "change": None}}
        dismissed, outside = "#{0} is dismissed", "#{0} isn't in a repo you added"
        cases = {
            "with a fix": (1, "#{0} already has a fix; run improve show {0}"),
            "dismissed": (self.seed_brief(state="dismissed"), dismissed),
            "done": (self.seed_brief(state="done", reason="pushed"), "#{0} is done"),
            "without a repo": (self.seed_brief(repo=None), outside),
            "of a repo that isn't configured": (self.seed_brief(repo="another-repo"), outside),
            "without a planned change": (self.seed_brief(**no_plan), "#{0} has " + NO_PLAN),
            "dismissed, without a planned change": (self.seed_brief(state="dismissed", **no_plan), dismissed),
            "without a repo or a planned change": (self.seed_brief(repo=None, **no_plan), outside),
        }
        for label, (number, line) in cases.items():
            with self.subTest(item=label):
                # When / Then
                self.assertRefusedFix(number, line.format(number))

    def test_given_a_planned_change_of_hidden_text_only_when_asked_then_it_is_refused_as_none(self):
        for label, change in {"hidden": HIDDEN_TEXT, "hidden and spaces": f"{HIDDEN_TEXT} \n{HIDDEN_TEXT}"}.items():
            with self.subTest(change=label):
                # Given an item of an earlier version, whose plan no terminal shows.
                number = self.seed_brief(brief={**STORED_BRIEF, "change": change})

                # When / Then
                self.assertRefusedFix(number, f"#{number} has {NO_PLAN}")
                self.assertNotRegex(self.shown(number), r"(?m)^fix: ")

    def test_given_an_unknown_item_or_wrong_arguments_when_asked_then_exit_is_2_and_no_run_starts(self):
        # Given
        self.seed_brief()
        items = self.items()

        # When / Then
        unknown = self.fix(number=9)
        self.assertExit(unknown, 2)
        self.assertIn("improve: no item 9", unknown.stderr)
        for arguments in ((), ("1", "2"), ("one",)):
            with self.subTest(arguments=arguments):
                result = self.on_terminal("fix", *arguments, **self.agent())
                self.assertExit(result, 2)
                self.assertNotIn("[y/N]", result.stdout)
                self.assertNotIn("unknown argument: fix", result.stderr)
        self.assertNoRun(items)

    def test_given_a_run_in_progress_when_y_is_typed_then_exit_is_3_and_it_names_the_holder(self):
        # Given
        self.seed_brief()
        items = self.items()
        for what in ("review", "ship"):
            with self.subTest(holder=what), self.held_run_lock(what):
                # When
                result = self.fix_with_commit()

                # Then
                self.assertRegex("\n".join(self.answered(result)), rf"A {what} started at .* is running\.")
                self.assertExit(result, 3)
                self.assertNoRun(items)

    def change_while_asked(self, change):
        """Do this while `improve fix` waits, then answer `y`."""
        command = self.start_fix(self.prepared(), [commit(BRANCH)])
        self.assertLockIsFree()
        change()
        return command.answer("y\n")

    def test_given_an_item_that_changes_while_it_asks_when_y_is_typed_then_no_run_starts(self):
        changes = {
            "dismissed": lambda: self.dismiss(1),
            "another plan": lambda: self.edit_item(1, brief={**STORED_BRIEF, "change": "Remove the section."}),
            "another cause": lambda: self.edit_item(1, summary="Another cause."),
            "another session": lambda: self.edit_item(
                1, count=2, sessions=[session_entry(EARLIER_SESSION), session_entry(S1)]),
            "its repo taken out": lambda: self.sandbox.write_config([self.other], self.marketplace),
        }
        for label, change in changes.items():
            with self.subTest(change=label):
                # Given
                self.setUp()
                self.other = self.add_other_plugin()
                self.seed_brief()

                # When
                result = self.change_while_asked(change)

                # Then
                self.assertIn("#1 changed; no run was started", self.answered(result))
                self.assertExit(result, 1)
                self.assertEqual((self.fix_runs(), self.fix_starts(), self.quarantined()), ([], [], {}))
                self.assertIsNone(self.item(1)["last_fix"])

    def test_given_only_another_item_that_changes_while_it_asks_when_y_is_typed_then_the_run_starts(self):
        # Given
        self.seed_brief()
        self.seed_brief()

        # When / Then
        self.assertPrepared(self.change_while_asked(lambda: self.dismiss(2)))

    # Starting

    def fail_two_reviews(self):
        """Record that the last two reviews, of two sessions, failed just now."""
        at = datetime.now(timezone.utc).isoformat()
        notes = [{"session": session, "run": "review", "verdict": "failed", "cause": "no valid note", "at": at,
                  "run_started": at} for session in (S1, S2)]
        (self.sandbox.state / "notes.jsonl").write_text("".join(json.dumps(note) + "\n" for note in notes),
                                                        encoding="utf-8")

    def test_given_what_holds_automatic_reviews_back_when_y_is_typed_then_the_fix_run_still_starts(self):
        zone, _ = noon_zone()
        holds = {"ten starts today": lambda: self.write_starts(10), "a pause": lambda: self.improve("pause"),
                 "two failed reviews": self.fail_two_reviews}
        for label, hold in holds.items():
            with self.subTest(held_by=label):
                # Given an idle session that `--auto` doesn't start.
                self.setUp()
                timers.turn_timer_on(self.sandbox)
                session = self.idle_session()
                self.seed_brief()
                hold()
                self.assertRegex(self.preview(), rf"(?m)^{session[:8]}  .*  would review$")
                self.assertEqual(self.auto(session, TZ=zone), [])

                # When / Then
                self.assertPrepared(self.fix_with_commit(TZ=zone))

    def test_given_two_starts_of_a_timer_run_that_ended_when_y_is_typed_then_the_fix_run_still_starts(self):
        # Given two reviews by `--auto`, which is all that one run of the timer may start, and eight more starts today.
        zone, _ = noon_zone()
        timers.turn_timer_on(self.sandbox)
        self.write_starts(8)
        sessions = {self.idle_session(), self.idle_session()}
        self.assertEqual(set(self.auto(S1, TZ=zone)), sessions)
        self.assertEqual(len(self.starts()), 10)
        self.seed_brief()

        # When / Then
        self.assertPrepared(self.fix_with_commit(TZ=zone))

    def test_given_an_item_of_an_earlier_version_when_y_is_typed_then_a_run_starts_without_a_brief(self):
        # Given an item that has no `files`, `brief` or `last_fix`.
        self.seed()
        self.assertNotIn("brief", self.item(1))

        # When
        result = self.fix(self.not_prepared("the item has no brief"))

        # Then
        self.assertNotFixed(result, "not prepared: the item has no brief")
        (started,) = self.fix_runs()
        self.assertItem(started["input"]["item"], id=1, files=[], brief=None)

    def assertNotStarted(self, result, code, pattern, items):
        self.assertRegex("\n".join(self.answered(result)), pattern)
        self.assertExit(result, code)
        self.assertNoRun(items)
        self.assertLockIsFree()

    def test_given_a_missing_tool_when_y_is_typed_then_it_is_named_and_no_run_starts(self):
        sandbox_tools = ("bwrap", "socat") if sys.platform.startswith("linux") else ()
        for tool in ("claude", *sandbox_tools):
            with self.subTest(missing=tool):
                # Given
                self.setUp()
                self.seed_brief()
                items = self.items()
                (self.sandbox.bin / tool).unlink()
                environment = self.agent(self.prepared(), [commit(BRANCH)])
                if tool == "claude":
                    del environment["IMPROVEMENT_LOOP_CLAUDE"]

                # When / Then
                self.assertNotStarted(self.on_terminal("fix", "1", **environment), 2,
                                      f"missing required tools: {tool}", items)

    @unittest.skipUnless(sys.platform.startswith("linux"), "bwrap is checked on Linux only")
    def test_given_a_sandbox_that_cannot_start_when_y_is_typed_then_it_says_why_and_no_run_starts(self):
        self.seed_brief()
        items = self.items()
        self.assertNotStarted(self.fix_with_commit(STUB_SANDBOX_FAIL="1"), 2, r"sandbox can't start: \S", items)

    def test_given_too_little_free_disk_when_y_is_typed_then_it_says_so_and_no_run_starts(self):
        self.seed_brief()
        items = self.items()
        self.assertNotStarted(self.fix_with_commit(IMPROVEMENT_LOOP_MIN_FREE=MORE_THAN_ANY_DISK), 1,
                              r"only \d+\.\d GiB are free in \S+", items)

    def test_given_a_repo_that_cannot_be_copied_when_y_is_typed_then_only_the_items_own_stops_the_run(self):
        for skipped in (PLUGIN, OTHER_PLUGIN):
            with self.subTest(skipped=skipped):
                # Given a git identity in only one of two repos.
                self.setUp()
                repos = {OTHER_PLUGIN: self.add_other_plugin(), PLUGIN: self.repo}
                self.seed_brief()
                items = self.items()
                del repos[skipped]
                (able,) = repos.values()
                for name, value in {"user.name": "Loop Tester", "user.email": "tester@example.com"}.items():
                    fixtures.git(self.sandbox, able, "config", name, value)
                self.sandbox.write_git_identity(False)

                # When
                result = self.fix_with_commit()

                # Then
                if skipped == PLUGIN:
                    problem = rf"no fix run: {PLUGIN} couldn't be copied: user\.name and user\.email not set"
                    self.assertNotStarted(result, 1, problem, items)
                else:
                    self.assertPrepared(result)

    def test_given_the_help_when_read_then_it_has_the_line_for_fixes(self):
        for argument in ("help", "--help"):
            with self.subTest(argument=argument):
                # When
                result = self.improve(argument)

                # Then
                self.assertSucceeded(result)
                self.assertIn(FIX_HELP, joined(result.stdout))


class FixRunTests(FixTestCase):
    """R4-A60: a fix run's record, its input and what its note does to the item (K39 and K40)."""

    # The record

    def test_given_a_fix_run_when_its_agent_starts_then_its_start_and_its_files_carry_the_item(self):
        # Given
        self.seed_brief()

        # When
        self.assertPrepared(self.fix_with_commit())

        # Then the start was on file before the agent ran.
        (start,) = self.starts()
        self.assertEqual(set(start), {"kind", "item", "run_started", "at"})
        self.assertItem(start, kind="fix", item=1)
        for name in ("run_started", "at"):
            self.assertIsNotNone(datetime.fromisoformat(start[name]).tzinfo)
        (started,) = self.fix_runs()
        self.assertIn(start, [json.loads(line) for line in started["starts"] if line.strip()])

        # And the run directory, which is gone now, and the log have the item's name.
        runs = (self.sandbox.state / "runs").resolve()
        self.assertEqual(Path(started["cwd"]), runs / "fix-1")
        self.assertEqual(list(runs.iterdir()), [])
        self.assertIn("stub-claude-stdout fix:1",
                      (self.sandbox.state / "logs" / "fix-1.log").read_text(encoding="utf-8"))

    def test_given_a_run_directory_that_is_taken_when_a_fix_runs_then_it_gets_another_and_leaves_that_one(self):
        # Given a linked runs/, which no run empties.
        elsewhere = self.sandbox.root / "bigger-disk"
        (elsewhere / "fix-1").mkdir(parents=True)
        (elsewhere / "fix-1" / "mine.txt").write_text("mine\n", encoding="utf-8")
        shutil.rmtree(self.sandbox.state / "runs", ignore_errors=True)
        (self.sandbox.state / "runs").symlink_to(elsewhere)
        self.seed_brief()

        # When
        self.assertPrepared(self.fix_with_commit())

        # Then
        (started,) = self.fix_runs()
        self.assertRegex(Path(started["cwd"]).name, r"^fix-1-\S+$")
        self.assertEqual(self.sandbox.snapshot(elsewhere), {"fix-1/mine.txt": b"mine\n"})

    @staticmethod
    def arguments_of(entry):
        """The agent's arguments without its prompt and its run directory, which differ from run to run."""
        arguments = list(entry["argv"])
        arguments[arguments.index("-p") + 1] = "<prompt>"
        return [argument.replace(entry["cwd"], "<run>") for argument in arguments]

    def test_given_a_fix_run_when_compared_with_a_review_then_it_has_the_same_model_sandbox_and_no_way_to_push(self):
        # Given
        self.sandbox.write_config([self.repo], self.marketplace, model="claude-test-model")
        own_gh_config = self.sandbox.root / "gh-config"
        own_gh_config.mkdir()
        credentials = credential_environment(self.sandbox, own_gh_config)
        self.review(S1, {"verdict": "clean"}, **credentials)
        self.seed_brief()

        # When
        self.assertPrepared(self.fix_with_commit(**credentials))

        # Then
        review, started = self.sandbox.claude_runs()
        self.assertEqual(self.arguments_of(started), self.arguments_of(review))
        self.assertIn("claude-test-model", started["argv"])
        self.assertNoPushEnvironment(started["env"], started["gh_config_entries"], own_gh_config)

    # The day's starts, and the sessions

    def test_given_starts_before_a_fix_when_the_timer_runs_then_the_fix_counts_toward_the_days_ten(self):
        zone, _ = noon_zone()
        for earlier, reviewed in ((9, False), (8, True)):
            with self.subTest(earlier=earlier):
                # Given
                self.setUp()
                timers.turn_timer_on(self.sandbox)
                session = self.idle_session()
                self.seed_brief()
                self.write_starts(earlier)

                # When
                self.assertPrepared(self.fix_with_commit(TZ=zone))

                # Then
                self.assertEqual(self.auto(session, TZ=zone), [session] if reviewed else [])
                self.assertEqual(len(self.starts()), 10)

    def test_given_fix_runs_when_the_items_session_goes_on_then_its_tries_and_its_reading_are_as_before(self):
        # Given a session whose review made the item, and which has new work and a new commit since.
        self.review(S1, self.noted(finding(target=str(self.repo), files=[], brief=BRIEF)))
        (note,) = read_json_lines(self.state_file("notes.jsonl"))
        self.add_session(S1, self.repo)
        self.commit_by_hand("docs/later.md")
        notes, preview = self.state_file("notes.jsonl").read_bytes(), self.preview()
        self.assertRegex(preview, rf"(?m)^{S1[:8]}  .*  would review \(active in the last two hours\)$")

        # When two fix runs leave no note, and one is killed with its command.
        for _ in range(2):
            self.assertNotFixed(self.fix(), "failed")
        self.assertKilled(self.fix_with_commit(STUB_CLAUDE_KILL_PARENT=json.dumps(["fix:1"])))

        # Then no session has a failed try, and the session would be reviewed as before.
        self.assertEqual(len(self.fix_starts()), 3)
        self.assertEqual(self.status()["warnings"]["failed_runs"], 0)
        self.assertEqual(self.preview(), preview)

        # And neither those runs nor one with a note reach notes.jsonl, so the next review reads on from the last one.
        self.assertPrepared(self.fix_with_commit())
        self.assertEqual(self.state_file("notes.jsonl").read_bytes(), notes)
        self.review(S1, {"verdict": "clean"})
        self.assertItem(self.sandbox.claude_runs()[-1]["input"], mode="review", since=note["reviewed_through"])

    # The input

    def test_given_an_item_with_a_history_when_a_fix_runs_then_its_input_holds_it_and_no_session(self):
        # Given an item with two sessions, a long cause and replies, whose transcripts are all deleted.
        self.review(S1, {"verdict": "clean"})
        shutil.rmtree(self.sandbox.home / ".claude" / "projects")
        cause = "The guide repeats a step.\n" + "Each release repeats it. " * 60
        replies = [{"at": "2026-12-20T11:00:00+00:00", "via": "dismiss", "text": "r" * 600},
                   {"at": "2026-12-21T11:00:00+00:00", "via": "terminal", "text": "Keep the first one."}]
        files = [f"{PLUGIN}:docs/guide.md", "~/notes/x.md"]
        self.seed_brief(summary=cause, source="skills/example/SKILL.md", files=files, replies=replies, count=2,
                        sessions=[session_entry(S2, date="2026-12-19"), session_entry(S1, date="2026-12-20")])

        # When
        self.assertNotFixed(self.fix(self.not_prepared()), "not prepared: no longer in the current code")

        # Then
        review, started = (entry["input"] for entry in self.sandbox.claude_runs())
        self.assertEqual(set(started), set(review))
        self.assertLessEqual({"item", "issues"}, set(started))
        self.assertEqual({"open_items", "reasons", "fix_due"} & set(started), set())
        self.assertIsNone(review["item"])
        self.assertItem(started, mode="fix", session_id=None, transcript_path=None, cwd=None, since=None, issues=None,
                        commits=[], post_mortem=[], exclude=[], left_out={"commits": 0})
        self.assertEqual(started["item"], {
            "id": 1, "repo": PLUGIN, "source": "skills/example/SKILL.md", "files": files, "cause": cause, "count": 2,
            "sessions": ["2026-12-19", "2026-12-20"], "brief": STORED_BRIEF,
            "replies": [replies[1], {**replies[0], "text": "r" * 500}], "suggestions": []})
        run_dir = (self.sandbox.state / "runs").resolve() / "fix-1"
        self.assertItem(started, notes_path=str(run_dir / "note.jsonl"), user_repos=[str(self.repo)], kinds=["plugin"],
                        repos=[str(run_dir / "clones" / PLUGIN)])

    def test_given_an_item_stored_with_hidden_text_when_a_fix_runs_then_it_gets_exactly_what_show_prints(self):
        # Given an item of an earlier version, with text no terminal shows in every value that can hold it.
        def hiding(text):
            return text.replace(" ", f"{HIDDEN_TEXT} ")

        plan = {part: hiding(BRIEF[part]) for part in ("place", "evidence", "change", "ruled_out", "verify")}
        self.seed_brief(
            summary=hiding("The guide repeats\n\ta step twice."), source=f"docs/gu{HIDDEN_TEXT}ide.md",
            files=[f"{PLUGIN}:docs/st{HIDDEN_TEXT}eps.md"], brief={**STORED_BRIEF, **plan},
            replies=[{"at": "2026-12-20T11:00:00+00:00", "via": "dismiss", "text": hiding("Keep the\nfirst one.")}])
        result = self.improve("show", "1", "--detail")
        self.assertSucceeded(result)

        # When
        self.assertNotFixed(self.fix(self.not_prepared()), "not prepared: no longer in the current code")

        # Then
        (started,) = self.fix_runs()
        item = started["input"]["item"]
        found = sorted({f"U+{ord(character):04X}" for character in json.dumps(item, ensure_ascii=False)
                        if character in HIDDEN_TEXT})
        self.assertEqual(found, [], "the run's item holds text that show doesn't print")
        (reply,) = item["replies"]
        self.assertEqual((item["cause"], item["source"], item["files"], reply["text"]),
                         ("The guide repeats\n\ta step twice.", "docs/guide.md", [f"{PLUGIN}:docs/steps.md"],
                          "Keep the\nfirst one."))
        self.assertEqual({part: item["brief"][part] for part in plan}, {part: BRIEF[part] for part in plan})
        for text in (item["cause"], item["source"], *item["files"], reply["text"], *(BRIEF[part] for part in plan)):
            for line in text.split("\n"):
                self.assertIn(line, result.stdout)

    # A kept fix

    def test_given_a_branch_for_the_item_when_the_run_ends_then_only_the_item_and_its_ref_change_and_it_ships(self):
        # Given two items, and an agent that also leaves a branch its note doesn't name.
        self.seed_brief()
        self.seed_brief()
        before, refs = self.items(), set(fixtures.local_refs(self.sandbox, self.repo).splitlines())
        unnamed = commit(loop_branch(PLUGIN, 1), {"docs/unnamed.md": "Unnamed.\n"})

        # When
        result = self.fix(self.prepared(), [unnamed, commit(BRANCH)])

        # Then
        self.assertPrepared(result)
        self.assertEqual(self.item(1)["change"]["tests"], {"ran": None, "result": "42 passed"})
        may_change = {"state", "reason", "detail", "change", "updated", "last_fix", "last_seen"}
        self.assertItem(self.item(1), **{name: value for name, value in before["1"].items() if name not in may_change})
        self.assertEqual(self.item(2), before["2"])
        (added,) = set(fixtures.local_refs(self.sandbox, self.repo).splitlines()) ^ refs
        self.assertIn(fixtures.quarantine_ref(PLUGIN, BRANCH), added)

        # And ship pushes it.
        self.assertPushed(self.improve("ship"))

    def test_given_a_change_that_needs_care_when_the_run_ends_then_its_checks_decide_its_state(self):
        cases = {"protected": (AGENT_CHANGE, "waiting", "protected-path"),
                 "continuous integration": (CI_CHANGE, "blocked", "ci-config")}
        for label, (files, state, reason) in cases.items():
            with self.subTest(change=label):
                # Given
                self.setUp()
                self.seed_brief()

                # When / Then
                self.assertPrepared(self.fix(self.prepared(), [commit(BRANCH, files)]), state=state, reason=reason)

    def test_given_a_valid_note_from_an_agent_that_exits_badly_when_the_run_ends_then_the_note_is_applied(self):
        self.seed_brief()
        self.assertPrepared(self.fix_with_commit(STUB_CLAUDE_EXIT_CODES=json.dumps({"fix:1": 3})))

    def test_given_a_note_with_findings_when_the_run_ends_then_they_change_nothing_and_the_log_says_so(self):
        # Given
        self.seed_brief()
        self.seed_brief()
        other = self.item(2)
        findings = [self.repeat(2), finding("A new problem.", target=str(self.repo))]

        # When
        result = self.fix(self.prepared(findings=findings), [commit(BRANCH)])

        # Then
        self.assertPrepared(result)
        self.assertEqual((set(self.items()), self.item(2)), ({"1", "2"}, other))
        self.assertIn("findings", self.worker_log())
        self.assertNotIn("A new problem.", self.worker_log())

    # Anything else

    def test_given_a_note_without_a_change_when_the_run_ends_then_its_reason_is_the_result(self):
        self.seed_brief()
        cases = {
            "gone": (self.not_prepared(), "no longer in the current code"),
            "400 characters": (self.not_prepared("x" * 400), "x" * 300),
            "null": (self.not_prepared(None), "the run gave no reason"),
            "no reason": ({"verdict": "note-only"}, "the run gave no reason"),
        }
        for label, (note, reason) in cases.items():
            with self.subTest(reason=label):
                self.edit_item(1, last_fix=None)
                self.assertNotFixed(self.fix(note), f"not prepared: {reason}")

    def test_given_a_reason_with_hostile_text_when_printed_then_it_is_one_plain_line(self):
        # Given
        self.seed_brief()
        forged = FIX_PREPARED.format(number=1)

        # When
        result = self.fix(self.not_prepared(f"Gone\x1b[2J\u202e\n{forged}\r\n#2 open"))

        # Then
        lines = self.answered(result)
        self.assertExit(result, 1)
        self.assertWithoutChange(self.item(1))
        shown = self.shown()
        for text in (result.stdout + result.stderr, shown):
            self.assertNotRegex(text, CONTROL_TEXT)
        for printed in (lines, shown.splitlines()):
            self.assertEqual(len([line for line in printed if line.startswith("fix: not prepared: Gone")]), 1, printed)
            self.assertNotIn(forged, printed)
            self.assertNotIn("#2 open", printed)

    def test_given_an_earlier_result_when_shown_then_its_date_is_the_local_one(self):
        self.seed_brief(last_fix={"at": "2026-12-20T23:30:00+00:00", "result": "failed"})
        for zone, date in {"UTC": "2026-12-20", "LOC-2": "2026-12-21"}.items():
            with self.subTest(zone=zone):
                self.assertIn(f"fix: failed on {date}; run improve fix 1 to try again",
                              self.shown(TZ=zone).splitlines())

    def test_given_an_item_dismissed_during_the_run_when_it_ends_then_its_branch_is_not_kept(self):
        # Given
        self.seed_brief()
        command, release = self.start_gated_fix(self.prepared(), [commit(BRANCH)])
        self.dismiss(1, "Not worth it.")

        # When
        release()
        result = command.finish()

        # Then
        outcome = "not kept: the item changed during the run"
        self.assertIn(f"fix: {outcome}", self.answered(result))
        self.assertExit(result, 1)
        self.assertItem(self.item(1), state="dismissed", change=None)
        self.assertEqual(self.item(1)["last_fix"]["result"], outcome)
        self.assertEqual((self.quarantined(), self.listed()), ({}, {}))
        self.assertNoStagingRefs()

    def test_given_a_branch_the_item_may_not_have_when_the_run_ends_then_it_is_refused_and_no_repo_has_it(self):
        other_name = loop_branch(OTHER_PLUGIN)
        cases = {
            "none named": (None, [commit(BRANCH)]),
            "never committed": (BRANCH, []),
            "no commits": (BRANCH, [commit(BRANCH, {})]),
            "not a branch of the loop": ("feature/x", [commit("feature/x")]),
            "another repo's name": (other_name, [commit(other_name, repo=PLUGIN)]),
            "in another repo's clone": (BRANCH, [commit(BRANCH, repo=OTHER_PLUGIN)]),
            "another repo's own": (other_name, [commit(other_name, repo=OTHER_PLUGIN)]),
            "not text": (["auto-improve"], [commit(BRANCH)]),
            "control characters": (f"{BRANCH}\x1b[2J\u202e", [commit(BRANCH)]),
        }
        self.add_other_plugin()
        self.seed_brief()
        self.seed_brief(repo=OTHER_PLUGIN)
        bystander = self.item(2)
        for label, (branch, commits) in cases.items():
            with self.subTest(branch=label):
                # Given
                self.edit_item(1, last_fix=None)
                logged = len(self.worker_log())

                # When
                result = self.fix(self.prepared(branch), commits)

                # Then
                self.assertNotFixed(result, FIX_REFUSED)
                self.assertEqual((self.quarantined(), self.quarantined(OTHER_PLUGIN)), ({}, {}))
                self.assertNoStagingRefs(OTHER_PLUGIN)
                self.assertEqual((set(self.items()), self.item(2)), ({"1", "2"}, bystander))
                detail = self.worker_log()[logged:]
                self.assertNotRegex(detail, CONTROL_TEXT)
                if branch in (BRANCH, "feature/x", other_name):
                    self.assertIn(branch, detail)

    def test_given_a_ref_that_git_refuses_when_the_run_ends_then_the_earlier_fix_keeps_its_ref(self):
        # Given an earlier fix whose ref is in the way: a ref can't be a directory of another, nor be made twice.
        earlier = self.prepared_branch()
        self.assertEqual(set(self.listed()), {1})
        number = self.seed_brief()
        first = self.item(1)
        for branch in (f"{BRANCH}/nested", BRANCH):
            with self.subTest(branch=branch):
                self.edit_item(number, last_fix=None)
                logged = len(self.worker_log())

                # When
                result = self.fix(self.prepared(branch), [commit(branch, {"docs/late.md": "Late.\n"})], number)

                # Then
                self.assertNotFixed(result, FIX_REFUSED, number)
                self.assertEqual(self.quarantined(), {fixtures.quarantine_ref(PLUGIN, BRANCH): earlier})
                self.assertEqual(self.item(1), first)
                self.assertIn(branch, self.worker_log()[logged:])

    def test_given_no_valid_note_when_the_run_ends_then_it_failed_and_no_item_changes(self):
        fix = self.prepared()
        cases = {
            "no note": {"note": None},
            "another item": {"note": {**fix, "item": 2}},
            "an unknown item": {"note": {**fix, "item": 3}},
            "true for the item": {"note": {**fix, "item": True}},
            "text for the item": {"note": {**fix, "item": "1"}},
            "a review's verdict": {"note": {**fix, "verdict": "clean"}},
            "a list for the verdict": {"note": {**fix, "verdict": ["changed"]}},
            "a line that isn't an object": {"note": '["changed"]'},
            **{f"a {kind} note": {"STUB_CLAUDE_NOTE_KIND": json.dumps({"fix:1": kind})}
               for kind in ("symlink", "fifo", "large")},
        }
        self.seed_brief()
        self.seed_brief()
        other = self.item(2)
        for label, agent in cases.items():
            with self.subTest(note=label):
                self.edit_item(1, last_fix=None)

                # When
                result = self.fix(commits=[commit(BRANCH)], **agent)

                # Then
                self.assertNotFixed(result, "failed")
                self.assertEqual((set(self.items()), self.item(2), self.quarantined()), ({"1", "2"}, other, {}))

    def test_given_a_run_past_its_time_limit_when_it_ends_then_it_failed_though_its_note_is_valid(self):
        self.seed_brief()
        result = self.fix_with_commit(IMPROVEMENT_LOOP_TIMEOUT="3", STUB_CLAUDE_SLEEP="30")
        self.assertNotFixed(result, "failed")
        self.assertIsNotNone(self.committed(BRANCH))
        self.assertEqual(self.quarantined(), {})

    def test_given_a_run_that_is_stopped_when_it_ends_then_it_failed_though_its_note_is_valid(self):
        stops = {"Ctrl+C": lambda command, agent: command.process.send_signal(signal.SIGINT),
                 "a killed agent": lambda command, agent: os.kill(agent, signal.SIGKILL)}
        for label, stop in stops.items():
            with self.subTest(stopped_by=label):
                # Given
                self.setUp()
                self.seed_brief()
                command, _ = self.start_gated_fix(self.prepared(), [commit(BRANCH)])
                agent = self.fix_runs()[0]["pid"]

                # When
                stop(command, agent)
                result = command.finish()

                # Then
                self.assertNotIn("Traceback", result.stdout + result.stderr)
                self.assertNotFixed(result, "failed")
                self.assertEqual((self.quarantined(), len(self.fix_starts())), ({}, 1))
                self.assertTrue(wait_until(lambda: not process_alive(agent), 5), "the agent still runs")

    def last_result(self):
        return (self.item(1)["last_fix"] or {}).get("result")

    def stop_once(self, reached, command):
        """Press Ctrl+C as soon as the command got this far, and return the ended command."""
        self.assertTrue(wait_until(lambda: reached() or command.process.poll() is not None, 30))
        self.assertIsNone(command.process.poll(), f"improve fix ended before it could be stopped: {command.shown()}")
        command.process.send_signal(signal.SIGINT)
        result = command.finish()
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def test_given_ctrl_c_while_the_note_is_applied_when_the_run_ends_then_it_failed(self):
        # Given a git that takes its time after it staged the branch.
        fixtures.slow_ref_changes(self.sandbox)
        self.seed_brief()
        command, release = self.start_gated_fix(self.prepared(), [commit(BRANCH)], STUB_GIT_DELAY="2")
        self.assertEqual(fixtures.refs_under(self.sandbox, PLUGIN, fixtures.INCOMING), {})

        # When
        release()
        result = self.stop_once(lambda: fixtures.refs_under(self.sandbox, PLUGIN, fixtures.INCOMING), command)

        # Then
        self.assertExit(result, 1)
        self.assertWithoutChange(self.item(1))
        self.assertEqual((len(self.fix_starts()), self.quarantined()), (1, {}))
        self.assertEqual(self.last_result(), "failed")
        self.assertNoStagingRefs()

    def test_given_an_agent_that_cannot_start_when_the_run_ends_then_it_failed(self):
        # Given a disk for temporary files that is full once the start is on file, so the agent's own directory can't be
        # made.
        full_disk = self.sandbox.root / "full_disk"
        full_disk.mkdir()
        (full_disk / "sitecustomize.py").write_text(FULL_DISK_AFTER_THE_START, encoding="utf-8")
        self.seed_brief()

        # When
        result = self.fix_with_commit(PYTHONPATH=str(full_disk),
                                      STUB_STARTS_FILE=str(self.sandbox.state / "starts.jsonl"))

        # Then
        self.assertExit(result, 1)
        self.assertEqual((len(self.fix_starts()), self.fix_runs()), (1, []), result.stdout + result.stderr)
        self.assertWithoutChange(self.item(1))
        self.assertEqual(self.last_result(), "failed")

    def test_given_a_failure_after_the_fix_was_stored_when_the_run_ends_then_the_fix_stays_prepared(self):
        # Given a status.json that can't be replaced, which is written right after state.json.
        self.seed_brief()
        command, release = self.start_gated_fix(self.prepared(), [commit(BRANCH)])
        status = self.sandbox.state / "status.json"
        status.unlink()
        (status / "in-the-way").mkdir(parents=True)

        # When
        release()
        result = command.finish()

        # Then
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertIsNone(self.last_result())
        self.assertPrepared(result)
        self.assertNotIn("fix: failed", self.answered(result))

        # And once it can be written again, the fix is listed.
        shutil.rmtree(status)
        self.assertItem(self.only_listed_item(), state="waiting", reason="ready-to-ship")

    def test_given_ctrl_c_after_the_fix_was_stored_when_the_run_ends_then_it_is_not_called_incomplete(self):
        # Given a git that takes its time to delete the staging refs, which comes after state.json.
        fixtures.slow_ref_changes(self.sandbox)
        self.seed_brief()
        command, release = self.start_gated_fix(self.prepared(), [commit(BRANCH)], STUB_GIT_DELAY="2")

        # When
        release()
        result = self.stop_once(lambda: self.item(1)["change"], command)

        # Then
        self.assertState(1, "waiting", "ready-to-ship")
        self.assertEqual(self.item(1)["change"]["head"], self.committed(BRANCH))
        self.assertIsNone(self.last_result())
        self.assertIn(FIX_PREPARED.format(number=1), self.answered(result))
        self.assertExit(result, 0)
        self.assertNotRegex("\n".join(self.answered(result)), r"not completed|fix: failed")

    def stopped_at(self, step, note=None, commits=()):
        """Run `improve fix 1` and press Ctrl+C on it at this step (see STOP_AT_A_STEP). Return the ended command."""
        support, stopped = self.sandbox.root / "stop", self.sandbox.root / "stopped"
        support.mkdir()
        (support / "sitecustomize.py").write_text(STOP_AT_A_STEP, encoding="utf-8")
        result = self.start_fix(note, commits, PYTHONPATH=str(support), STUB_STOP_AT=step,
                                STUB_STOPPED_FILE=str(stopped)).answer("y\n")
        self.assertTrue(stopped.exists(), f"improve fix never came to this step: {step}")
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def test_given_ctrl_c_while_cleaning_up_after_a_kept_fix_when_the_run_ends_then_the_fix_stays_prepared(self):
        for step in ("removal", "sweep"):
            with self.subTest(stopped_at=step):
                # Given
                self.setUp()
                self.seed_brief()

                # When
                result = self.stopped_at(step, self.prepared(), [commit(BRANCH)])

                # Then
                self.assertNotRegex("\n".join(self.answered(result)), r"stopped;|not completed|fix: failed")
                self.assertPrepared(result)
                self.assertIsNone(self.last_result())

    def test_given_ctrl_c_while_cleaning_up_after_a_failed_run_when_it_ends_then_only_the_failure_is_printed(self):
        for step in ("removal", "sweep"):
            with self.subTest(stopped_at=step):
                # Given an agent that leaves no note.
                self.setUp()
                self.seed_brief()

                # When
                result = self.stopped_at(step)

                # Then
                lines = self.answered(result)
                self.assertNotRegex("\n".join(lines), r"stopped;|not completed")
                self.assertEqual(lines.count("fix: failed"), 1, lines)
                self.assertNotFixed(result, "failed")

    def test_given_ctrl_c_while_the_clones_are_made_when_it_ends_then_no_run_was_started_or_recorded(self):
        # Given
        self.seed_brief()
        items = self.items()

        # When
        result = self.stopped_at("clones", self.prepared(), [commit(BRANCH)])

        # Then
        self.assertIn("stopped; the fix run for #1 was not completed", self.answered(result))
        self.assertExit(result, 1)
        self.assertNoRun(items)
        self.assertIsNone(self.last_result())
        self.assertLockIsFree()

    def test_given_a_run_directory_that_stays_and_no_log_when_a_kept_fix_ends_then_the_result_stands(self):
        # Given a run directory that can't be removed, and a log that can't be told so.
        self.seed_brief()
        command, release = self.start_gated_fix(self.prepared(), [commit(BRANCH)],
                                                PYTHONPATH=str(SUPPORT / "kept_names"),
                                                STUB_KEPT_PREFIXES=json.dumps(["fix-1"]))
        log = self.sandbox.state / "logs" / "worker.log"
        log.unlink(missing_ok=True)
        log.mkdir()

        # When
        release()
        result = command.finish()

        # Then
        self.assertTrue((self.sandbox.state / "runs" / "fix-1").exists(), "the run directory was removed")
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertNotIn("couldn't run the fix", result.stdout + result.stderr)
        self.assertPrepared(result)
        self.assertIsNone(self.last_result())

    def test_given_a_clone_that_cannot_be_read_when_the_run_ends_then_the_item_stays_without_a_change(self):
        """K40 gives `failed` for a note that can't be applied and a refusal for a branch that the import refuses. It
        doesn't say which of the two an import that runs out of time is, so either passes."""
        # Given
        self.seed_brief()
        fifo = json.dumps({"on": "fix:1", "path": "objects/info/alternates"})

        # When
        result = self.fix_with_commit(STUB_CLAUDE_FIFO=fifo, IMPROVEMENT_LOOP_IMPORT_TIMEOUT="1")

        # Then
        self.answered(result)
        outcome = self.item(1)["last_fix"]["result"]
        self.assertIn(outcome, ("failed", FIX_REFUSED))
        self.assertNotFixed(result, outcome)
        self.assertEqual(self.quarantined(), {})

    # Afterwards

    def test_given_a_run_that_failed_when_a_review_repeats_the_problem_then_the_result_stays_and_a_fix_can_follow(self):
        # Given
        self.seed_brief()
        self.assertNotFixed(self.fix(), "failed")
        last = self.item(1)["last_fix"]

        # When
        self.review(S1, self.noted(self.repeat(1)))

        # Then
        self.assertSessions(1, EARLIER_SESSION, S1)
        self.assertEqual(self.item(1)["last_fix"], last)
        self.assertPrepared(self.fix_with_commit())

    def assertKilled(self, result):
        """The command was killed, and nothing it started still holds the lock."""
        self.answered(result)
        self.assertExit(result, -signal.SIGKILL)
        self.assertLockIsFree()

    def assertEachChangeHasItsRef(self):
        """After the next load, every change has its ref and every ref its change. A command killed between the two
        leaves a ref that the load gives an item of its own, as after a killed review, so that work isn't lost."""
        self.assertSucceeded(self.improve())
        changes = [item["change"] for item in self.items().values() if item["change"]]
        self.assertEqual({fixtures.quarantine_ref(PLUGIN, change["branch"]): change["head"] for change in changes},
                         self.quarantined())
        self.assertIn(self.item(1)["state"], ("open", "waiting"))
        self.assertEqual(self.item(1)["state"] == "open", self.item(1)["change"] is None)

    def test_given_a_fix_killed_at_any_step_when_loaded_again_then_each_change_has_its_ref(self):
        for step in range(1, 30):
            # Given
            self.setUp()
            self.seed_brief()
            log = self.sandbox.root / "steps.log"

            # When
            result = self.fix_with_commit(PYTHONPATH=str(KILLED_STEP), STUB_STEP_LOG=str(log),
                                          STUB_KILLED_STEP=str(step))

            # Then
            if result.returncode != -signal.SIGKILL:
                self.assertPrepared(result)
                self.assertLessEqual({"update-ref", "state.json"}, set(log.read_text(encoding="utf-8").split()))
                return
            self.assertEachChangeHasItsRef()
            self.assertEqual(len(self.fix_starts()), len(self.fix_runs()), f"killed before step {step}")
            self.assertEqual(self.status()["warnings"]["failed_runs"], 0)

            # And a second run finishes what the first didn't.
            if self.item(1)["change"] is None:
                self.assertPrepared(self.fix_with_commit(loop_branch(PLUGIN, 1)), loop_branch(PLUGIN, 1))
        self.fail("improve fix never ended by itself")

    def test_given_a_command_killed_during_the_run_when_asked_again_then_the_fix_is_prepared(self):
        # Given
        self.seed_brief()

        # When
        self.assertKilled(self.fix_with_commit(STUB_CLAUDE_KILL_PARENT=json.dumps(["fix:1"])))

        # Then
        self.assertEachChangeHasItsRef()
        self.assertEqual((set(self.items()), self.quarantined()), ({"1"}, {}))
        self.assertWithoutChange(self.item(1))
        self.assertEqual(len(self.fix_starts()), 1)

        # And
        self.assertPrepared(self.fix_with_commit())
        self.assertEqual(list((self.sandbox.state / "runs").iterdir()), [])
