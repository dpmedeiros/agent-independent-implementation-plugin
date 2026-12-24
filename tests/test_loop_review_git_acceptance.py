"""Acceptance tests for the git commands of a review (Release 3 of the improvement-loop redesign): the run clones,
submodules, inherited git variables and ship's flags.

GitHub is a local bare repository that the checkout's own `.git/config` serves. The requirements are R3-11, R3-15, R3-16
and "Acceptance for Release 3" in docs/design/improvement-loop-redesign.md; A-n names a case there. What a review prints
otherwise is in tests/test_loop_review_acceptance.py.
"""

import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import REAL_CAT, REAL_GIT, install_git_call_logger, read_json_lines, write_executable  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, IMPROVE, INSTALL, PLUGIN, ImproveTestCase, calls_named,
)
from test_loop_review_acceptance import (  # noqa: E402
    AUTO, BY_HAND, ManualReviewTestCase,
)

ORIGIN_REFS = "refs/remotes/origin/"
URL = re.compile(r"\w://|^[\w.-]+@[\w.-]+:")
SCRATCH_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CONFIG", "GIT_TEMPLATE_DIR")


def subcommand(argv):
    """The git command among a call's arguments, after git's own options."""
    index = 0
    while index < len(argv) and argv[index].startswith("-"):
        index += 2 if argv[index] in ("-C", "-c", "--git-dir", "--work-tree") else 1
    return argv[index] if index < len(argv) else None


class ReviewGitTestCase(ManualReviewTestCase):
    """A session to review, and a log of the git commands the loop runs."""

    def session_to_review(self):
        return self.agent_writes(self.session_with_work())

    def logged(self):
        """The environment that logs git calls, for run_path."""
        environment, self.git_log = install_git_call_logger(self.sandbox)
        return environment

    def the_clone(self, name="api", run=0):
        clones = {Path(path).name: clone for path, clone in self.sandbox.claude_runs()[run]["clones"].items()}
        self.assertIn(name, clones, self.worker_log())
        return clones[name]

    def ref(self, checkout, name):
        return fixtures.ref_sha(self.sandbox, checkout, name)

    def refs(self, checkout, prefix):
        listing = self.git(checkout, "for-each-ref", "--format=%(refname) %(objectname)", prefix)
        return dict(line.split(" ") for line in listing.splitlines())

    def set_config(self, checkout, **settings):
        """Set keys given with `__` for a dot, such as fetch__prune="true"."""
        for name, value in settings.items():
            self.git(checkout, "config", name.replace("__", "."), value)

    def first_error_line(self, directory, *arguments):
        """The first line this git prints on stderr for a command that fails, run as the loop would."""
        result = subprocess.run([REAL_GIT, *arguments], cwd=directory, capture_output=True, text=True, timeout=60,
                                env=self.sandbox.env(GIT_CONFIG_GLOBAL="/dev/null"), check=False)
        self.assertNotEqual(result.returncode, 0, "the command was to fail")
        return result.stderr.strip().splitlines()[0]

    def notes_printed(self, result, transcript):
        start = f"{transcript.short_id}  note: "
        return [line.removeprefix(start) for line in result.stdout.splitlines() if line.startswith(start)]

    def assertReviewed(self, result, transcript):
        self.assertSucceeded(result)
        self.assertEqual(self.runs(), [transcript.session_id], self.worker_log())
        self.assertEqual(self.only_note()["verdict"], "clean")


class CloneFromCheckoutTests(ReviewGitTestCase):
    """A25."""

    def refs_of_the_user(self):
        """Every ref of the checkout but the loop's own."""
        return {name: sha for name, sha in self.refs(self.api, "refs/").items()
                if not name.startswith("refs/improvement-loop/")}

    def test_given_a_newer_commit_on_github_when_reviewed_then_the_clone_has_the_checkouts_refs(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given a branch the checkout has fetched, and a commit that only GitHub has.
                transcript = self.session_with_work()
                branch = self.agent_makes_a_fix(transcript)
                bare = fixtures.bare_path(self.sandbox, "api")
                self.git(bare, "update-ref", "refs/heads/feature/x", "refs/heads/main")
                self.git(self.api, "fetch", "-q", "origin")
                fetched = self.ref(self.api, f"{ORIGIN_REFS}main")
                newest = fixtures.push_upstream_commit(self.sandbox, "api", {"NEW.md": "new\n"})
                self.set_config(self.api, user__name="Checkout User", user__email="checkout@example.com")
                self.commit(self.api, "Mine", self.ago(minutes=20), email="checkout@example.com")
                before = self.refs_of_the_user()

                # When
                result = self.run_path(path, transcript, **self.logged())

                # Then the clone holds origin's refs and nothing else, checked out at origin/main.
                self.assertSucceeded(result)
                clone = self.the_clone()
                self.assertEqual(clone["refs"], {name: sha for name, sha in before.items()
                                                 if name.startswith(ORIGIN_REFS)})
                self.assertEqual(clone["refs"][f"{ORIGIN_REFS}feature/x"], fetched)
                self.assertEqual((clone["remotes"], clone["origin_url"]), ([], None))
                self.assertEqual((clone["head_ref"], clone["head_sha"]), (None, fetched))
                self.assertNotIn("NEW.md", clone["files"])
                self.assertEqual((clone["user_name"], clone["user_email"]),
                                 ("Checkout User", "checkout@example.com"))

                # And the checkout got the agent's branch and nothing else.
                self.assertIsNotNone(self.ref(self.api, fixtures.quarantine_ref("api", branch)), self.worker_log())
                self.assertEqual(self.refs_of_the_user(), before)
                self.assertFalse(fixtures.has_commit(self.sandbox, self.api, newest))

                # And nothing could reach the network or sign in to it.
                calls = [call["argv"] for call in read_json_lines(self.git_log)]
                self.assertTrue(any(subcommand(argv) == "fetch" for argv in calls))
                self.assertEqual([argv for argv in calls if any(map(URL.search, argv))], [])
                self.assertNotIn("credential", json.dumps(calls))
                self.assertEqual(self.sandbox.gh_calls(), [])

    def assertSubmoduleUntouched(self, contacts, sha):
        self.assertFalse(contacts.exists(), "the submodule's remote was read")
        self.assertFalse(fixtures.has_commit(self.sandbox, self.api / fixtures.SUBMODULE_PATH, sha),
                         "the submodule's new commit was fetched")

    def test_given_an_agent_that_moves_a_submodule_when_its_branch_is_staged_then_that_remote_is_not_read(self):
        for setting in (None, "true"):
            for path in BY_HAND:
                with self.in_new_world(path, setting):
                    # Given
                    contacts = fixtures.add_submodule(self.sandbox, self.api)
                    transcript = self.session_with_work()
                    branch = self.agent_makes_a_fix(transcript)
                    moved = fixtures.commit_to_submodule_host(self.sandbox, "second\n")
                    self.agent_commits[-1]["gitlinks"] = {fixtures.SUBMODULE_PATH: moved}
                    if setting:
                        self.set_config(self.api, fetch__recurseSubmodules=setting)

                    # When
                    result = self.run_path(path, transcript)

                    # Then the fix was kept, with the moved submodule in it.
                    self.assertSucceeded(result)
                    kept = fixtures.quarantine_ref("api", branch)
                    self.assertIsNotNone(self.ref(self.api, kept), self.worker_log())
                    self.assertEqual(self.git(self.api, "rev-parse", f"{kept}:{fixtures.SUBMODULE_PATH}"), moved)
                    self.assertSubmoduleUntouched(contacts, moved)


class FailedCloneTests(ReviewGitTestCase):
    """A26."""

    def test_given_a_checkout_without_origin_main_when_reviewed_then_only_the_others_are_cloned(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given a repo whose only branch on GitHub is trunk.
                docs = self.new_repo("docs")
                bare = fixtures.bare_path(self.sandbox, "docs")
                self.git(bare, "branch", "-m", "main", "trunk")
                self.git(docs, "update-ref", "-d", f"{ORIGIN_REFS}main")
                self.configure(docs, self.api)
                transcript = self.session_to_review()
                empty = self.sandbox.root / "empty"
                self.git(self.sandbox.root, "init", "-q", str(empty))
                problem = "git checkout failed: " + self.first_error_line(
                    empty, "checkout", "--quiet", "--no-recurse-submodules", "--detach", f"{ORIGIN_REFS}main")

                # When
                result = self.run_path(path, transcript)

                # Then
                self.assertReviewed(result, transcript)
                (data,) = self.inputs()
                self.assertEqual(data["user_repos"], [str(self.api)])
                self.assertEqual([Path(repo).name for repo in data["repos"]], ["api"])
                self.assertIn(f"skipping {docs}: {problem}", self.worker_log())
                self.assertEqual(self.notes_printed(result, transcript),
                                 [f"docs wasn't available to the review: {problem}"])


class PlantedFilterTests(ReviewGitTestCase):
    """A26."""

    def test_given_a_filter_from_the_user_or_a_template_when_cloned_then_it_does_not_run(self):
        for source in ("global", "template"):
            for path in BY_HAND:
                with self.in_new_world(source, path):
                    # Given
                    transcript = self.session_to_review()
                    fixtures.push_upstream_commit(self.sandbox, "api", {".gitattributes": "*.txt filter=planted\n",
                                                                        "data.txt": "plain\n"})
                    self.git(self.api, "fetch", "-q", "origin")
                    marker, program = self.sandbox.root / "filter-ran", self.sandbox.root / "filter"
                    write_executable(program, f"#!/bin/sh\necho ran >> {shlex.quote(str(marker))}\n"
                                              f"exec {shlex.quote(REAL_CAT)}\n")
                    template = self.sandbox.root / "template"
                    template.mkdir()
                    config = {"global": self.sandbox.home / ".gitconfig", "template": template / "config"}[source]
                    self.git(self.api, "config", "--file", str(config), "filter.planted.smudge", str(program))
                    settings = {"GIT_TEMPLATE_DIR": str(template)} if source == "template" else {}

                    # When
                    result = self.run_path(path, transcript, **settings)

                    # Then
                    self.assertReviewed(result, transcript)
                    self.assertEqual(self.the_clone()["files"]["data.txt"], "plain\n")
                    self.assertFalse(marker.exists(), "the filter's program ran")

                    # And the fixture would show it: the user's own clone runs it.
                    subprocess.run([REAL_GIT, "clone", "-q", str(fixtures.bare_path(self.sandbox, "api")),
                                    str(self.sandbox.root / "control")], env=self.sandbox.env(**settings),
                                   capture_output=True, timeout=60, check=True)
                    self.assertTrue(marker.exists())


class UnusualCheckoutBase(ReviewGitTestCase):
    def clone_with(self, name, *options):
        """Replace a repo's checkout by the user's own clone of its origin with these options."""
        bare = fixtures.bare_path(self.sandbox, name)
        self.git(bare, "config", "uploadpack.allowFilter", "true")
        self.git(bare, "config", "uploadpack.allowAnySHA1InWant", "true")
        checkout = self.sandbox.root / "cloned" / name
        self.git(self.sandbox.root, "clone", "-q", *options, bare.as_uri(), str(checkout))
        fixtures.serve_github_from(self.sandbox, checkout)
        self.git(checkout, "remote", "set-url", "origin", fixtures.ssh_url(name))
        return checkout

    def without_ssh_command(self):
        """The environment of a run, in which the checkout's core.sshCommand decides."""
        environment = self.sandbox.env(**self.agent_environment())
        del environment["GIT_SSH_COMMAND"]
        return environment


class UnusualCheckoutTests(UnusualCheckoutBase):
    """A26: shallow and partial checkouts."""

    def record_lazy_fetches(self, checkout, contacts):
        """Have missing objects come from a remote of their own, which adds a line to `contacts` when git asks it."""
        for name in ("promisor", "partialclonefilter"):
            self.git(checkout, "config", "--unset", f"remote.origin.{name}")
        self.set_config(checkout, extensions__partialClone="objects", remote__objects__promisor="true",
                        remote__objects__partialclonefilter="blob:none",
                        remote__objects__url=str(fixtures.bare_path(self.sandbox, checkout.name)),
                        remote__objects__uploadpack=fixtures.recording_upload_pack(self.sandbox, contacts))

    def test_given_a_shallow_checkout_when_reviewed_then_it_is_cloned(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                fixtures.push_upstream_commit(self.sandbox, "api", {"README.md": "second\n"})
                shallow = self.clone_with("api", "--depth", "1")
                self.assertEqual(self.git(shallow, "rev-parse", "--is-shallow-repository"), "true")
                self.configure(shallow)
                transcript = self.agent_writes(self.session_with_work(repo=shallow))

                # When
                result = self.run_path(path, transcript)

                # Then
                self.assertReviewed(result, transcript)
                clone = self.the_clone()
                self.assertEqual((clone["head_ref"], clone["head_sha"]),
                                 (None, fixtures.origin_ref(self.sandbox, "api", "refs/heads/main")))
                self.assertEqual(clone["files"]["README.md"], "second\n")
                self.assertTrue(clone["shallow"])

    def test_given_partial_checkouts_when_reviewed_then_only_one_that_lacks_an_object_is_left_out(self):
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given `lacking`, whose older commit held another README.md, and `whole`, with one commit.
                for name in ("lacking", "whole"):
                    self.new_repo(name)
                fixtures.push_upstream_commit(self.sandbox, "lacking", {"README.md": "second\n"})
                lacking, whole = (self.clone_with(name, "--filter=blob:none") for name in ("lacking", "whole"))
                missing = self.git(lacking, "rev-list", "--objects", "--all", "--missing=print").count("?")
                self.assertEqual(missing, 1)
                contacts = self.sandbox.root / "lazy-fetches"
                for checkout in (lacking, whole):
                    self.record_lazy_fetches(checkout, contacts)
                self.configure(lacking, whole, self.api)
                transcript = self.session_to_review()

                # When
                result = self.run_path(path, transcript, **self.logged())

                # Then
                self.assertReviewed(result, transcript)
                self.assertEqual(self.inputs()[0]["user_repos"], [str(whole), str(self.api)])
                self.assertEqual(self.the_clone("whole")["files"]["README.md"], "whole\n")
                self.assertRegex(self.worker_log(), rf"skipping {re.escape(str(lacking))}: git fetch failed: \S")
                (note,) = self.notes_printed(result, transcript)
                self.assertRegex(note, r"^lacking wasn't available to the review: git fetch failed: \S")

                # And no clone step fetched the missing object.
                self.assertFalse(contacts.exists(), "an object was fetched from the promisor remote")
                self.assertIn("?", self.git(lacking, "rev-list", "--objects", "--all", "--missing=print"))

                # And the fixture would show it: a command that needs the object fetches it.
                self.assertEqual(self.git(lacking, "show", "HEAD~1:README.md"), "lacking")
                self.assertTrue(contacts.exists())


class StagingFetchTests(UnusualCheckoutBase):
    """A25: the staging fetch runs in the checkout, so nothing its `.git/config` names runs or reaches a remote
    (R3-11, T1, T14)."""

    # What a setting of the checkout would do to the fetch of the clone's path. A rewrite sends it to another transport.
    REWRITES = ("ext:: rewrite", "ssh:// rewrite")
    SETTINGS = (*REWRITES, "alternate refs command", "recent objects hook")

    def make_recorder(self):
        """A program that adds a line to `self.recorded` when anything runs it, and then fails."""
        self.recorded = self.sandbox.root / "recorded"
        self.recorder = self.sandbox.root / "recorder"
        write_executable(self.recorder, f'#!/bin/sh\necho "$0 $*" >> {shlex.quote(str(self.recorded))}\nexit 1\n')

    def configure_ext_rewrite(self, checkout):
        self.git(checkout, "config", "protocol.ext.allow", "always")
        self.git(checkout, "config", f"url.ext::{self.recorder} .insteadOf", "/")

    def configure_ssh_rewrite(self, checkout):
        self.git(checkout, "config", "core.sshCommand", shlex.quote(str(self.recorder)))
        self.git(checkout, "config", "url.ssh://git@example.invalid/.insteadOf", "/")

    def configure_alternate_refs(self, checkout):
        alternate = self.sandbox.root / "alternate"
        self.git(self.sandbox.root, "init", "-q", "-b", "main", str(alternate))
        self.commit(alternate, "Elsewhere", self.ago(days=60))
        (checkout / ".git" / "objects" / "info").mkdir(exist_ok=True)
        (checkout / ".git" / "objects" / "info" / "alternates").write_text(f"{alternate}/.git/objects\n")
        self.git(checkout, "config", "core.alternateRefsCommand", str(self.recorder))

    def configure_recent_objects_hook(self, checkout):
        """Automatic gc is due, so the fetch's maintenance runs it, and gc asks the hook which of the unreachable
        objects are recent, which it does only when they are old enough to prune (`gc.pruneExpire`)."""
        for name, value in (("gc.auto", "1"), ("gc.autoDetach", "false"), ("maintenance.autoDetach", "false"),
                            ("gc.recentObjectsHook", str(self.recorder)), ("gc.cruftPacks", "true"),
                            ("gc.pruneExpire", "now"), ("maintenance.strategy", "gc")):
            self.git(checkout, "config", name, value)
        for number in range(6):
            self.write_loose_object_under_17(checkout, f"loose {number}")

    def write_loose_object_under_17(self, checkout, text):
        """Git counts the loose objects under objects/17/ to tell whether gc is due, so find a blob that lands there."""
        for salt in range(100000):
            body = f"{text} {salt}\n".encode()
            if hashlib.sha1(b"blob %d\0" % len(body) + body).hexdigest().startswith("17"):
                subprocess.run([REAL_GIT, "-C", str(checkout), "hash-object", "-w", "--stdin"], input=body,
                               capture_output=True, timeout=30, check=True)
                return
        self.fail("no blob lands under objects/17/")

    def apply_setting(self, setting, checkout):
        {"ext:: rewrite": self.configure_ext_rewrite, "ssh:// rewrite": self.configure_ssh_rewrite,
         "alternate refs command": self.configure_alternate_refs,
         "recent objects hook": self.configure_recent_objects_hook}[setting](checkout)

    def two_sessions_the_first_with_a_fix(self):
        """Two sessions that qualify, the first reviewed first. Return the first's branch and both sessions."""
        first, second = (self.agent_writes(self.saved_session(self.api, end=self.ago(hours=hours)))
                         for hours in (3, 4))
        self.commit(self.api, "By hand", self.ago(minutes=40))
        return self.agent_makes_a_fix(first), [first, second]

    def review_everything(self):
        return self.run_command(IMPROVE, ["review"], env=self.without_ssh_command())

    def assertNothingRecorded(self, what):
        ran = self.recorded.read_text() if self.recorded.exists() else ""
        self.assertEqual(ran, "", f"{what} ran a program or reached a remote that the checkout's settings name")

    def test_given_a_setting_that_names_a_program_when_a_fix_is_staged_then_nothing_runs_and_a_rewrite_loses_it(self):
        for setting in self.SETTINGS:
            with self.in_new_world(setting):
                # Given
                self.make_recorder()
                branch, sessions = self.two_sessions_the_first_with_a_fix()
                self.apply_setting(setting, self.api)

                # When
                result = self.review_everything()

                # Then nothing ran, though two clones were made and the staging was swept.
                self.assertSucceeded(result)
                self.assertEqual(self.runs(), [each.session_id for each in sessions], self.worker_log())
                self.assertNothingRecorded("the review")

                # And without a rewrite the fix was staged, and with one it was lost and the log says so.
                kept = self.ref(self.api, fixtures.quarantine_ref("api", branch))
                if setting in self.REWRITES:
                    self.assertIsNone(kept)
                    self.assertIn(f"could not import {branch} into {self.api}", self.worker_log())
                else:
                    self.assertIsNotNone(kept, self.worker_log())

                # And the next listing, which sweeps, runs nothing either.
                self.assertSucceeded(self.run_command(IMPROVE, [], env=self.without_ssh_command()))
                self.assertNothingRecorded("the listing")

    def test_given_a_partial_checkout_and_a_shallow_tip_in_the_clone_when_staged_then_no_remote_is_asked(self):
        # Given the user's blob:none checkout, whose origin is an SSH URL whose command records each use.
        self.make_recorder()
        self.api = self.clone_with("api", "--filter=blob:none")
        self.configure(self.api)
        self.git(self.api, "config", "core.sshCommand", shlex.quote(str(self.recorder)))
        transcript = self.session_with_work(repo=self.api)
        branch = self.agent_makes_a_fix(transcript)
        self.agent_commits[-1]["shallow_tip"] = True

        # When
        result = self.run_command(IMPROVE, ["review"], env=self.without_ssh_command())

        # Then the fetch asked no remote for what the shallow file left out, and the fix wasn't staged.
        self.assertSucceeded(result)
        self.assertEqual(self.runs(), [transcript.session_id], self.worker_log())
        self.assertNothingRecorded("the review")
        self.assertIsNone(self.ref(self.api, fixtures.quarantine_ref("api", branch)))


class MissingBlobTests(UnusualCheckoutBase):
    """A30: the checks fetch no object that a partial checkout lacks (R3-20)."""

    def setUp(self):
        super().setUp()
        # Given a file that only a tag of the repo holds, so a run clone, which has origin/* alone, can be made.
        self.git(self.api, "switch", "-q", "--detach")
        fixtures.write_files(self.api, {"old.md": "Only the tag has this.\n"})
        fixtures.commit_all(self.sandbox, self.api, "Old")
        self.git(self.api, "tag", "v0")
        self.git(self.api, "push", "-q", "origin", "v0")
        self.blob = self.git(self.api, "rev-parse", "v0:old.md")

        # And the user's partial checkout, whose SSH command records each use before it answers.
        self.api = self.clone_with("api", "--filter=blob:none")
        self.configure(self.api)
        self.contacts = self.sandbox.root / "ssh-contacts"
        ssh = self.sandbox.root / "recording-ssh"
        write_executable(ssh, f'#!/bin/sh\necho "$@" >> {shlex.quote(str(self.contacts))}\n'
                              f'exec {shlex.quote(str(self.sandbox.bin / "ssh"))} "$@"\n')
        self.git(self.api, "config", "core.sshCommand", shlex.quote(str(ssh)))
        self.assertTrue(self.lacks_the_blob())

    def lacks_the_blob(self):
        return f"?{self.blob}" in self.git(self.api, "rev-list", "--objects", "--all", "--missing=print").splitlines()

    def assertUncheckedAndUnfetched(self, branch):
        self.assertFalse(self.contacts.exists(), "a check asked the remote for the missing blob")
        self.assertTrue(self.lacks_the_blob())
        self.assertIsNone(self.stored_item_of(branch)["change"]["check"])

    def test_given_a_fix_that_names_a_missing_blob_when_reviewed_and_listed_then_no_remote_is_asked(self):
        # Given
        transcript = self.session_with_work(repo=self.api)
        branch = self.agent_makes_a_fix(transcript)
        self.agent_commits[-1]["absent_blobs"] = {"docs/crafted.md": self.blob}

        # When
        result = self.run_command(IMPROVE, ["review"], env=self.without_ssh_command())

        # Then the fix was staged, and its checks gave no result.
        self.assertSucceeded(result)
        head = self.ref(self.api, fixtures.quarantine_ref("api", branch))
        self.assertIsNotNone(head, result.stdout + self.worker_log())
        self.assertEqual(self.git(self.api, "rev-parse", f"{head}:docs/crafted.md"), self.blob)
        self.assertUncheckedAndUnfetched(branch)

        # When / Then the listing, which tries again, asks nobody either.
        self.assertSucceeded(self.run_command(IMPROVE, [], env=self.without_ssh_command()))
        self.assertUncheckedAndUnfetched(branch)

        # And the fixture would show it: a command that needs the blob fetches it over that SSH command.
        subprocess.run([REAL_GIT, "-C", str(self.api), "cat-file", "blob", self.blob], env=self.without_ssh_command(),
                       capture_output=True, timeout=60, check=True)
        self.assertTrue(self.contacts.exists())


class InheritedVariableTests(ReviewGitTestCase):
    """A27."""

    def scratch(self):
        """A repo, a configuration file and a template that inherited variables name, and those variables."""
        repo = self.sandbox.root / "scratch"
        self.git(self.sandbox.root, "init", "-q", "-b", "main", str(repo))
        self.commit(repo, "Scratch", self.ago(days=1), files={"scratch.txt": "scratch\n"})
        self.git(repo, "remote", "add", "origin", "https://gitlab.example.com/acme/scratch.git")
        config = self.sandbox.root / "scratch.config"
        config.write_text("[user]\n\tname = Scratch\n\temail = scratch@example.com\n", encoding="utf-8")
        template = self.sandbox.root / "scratch-template"
        template.mkdir()
        (template / "planted").write_text("planted\n", encoding="utf-8")
        values = (repo / ".git", repo, repo / ".git" / "index", config, template)
        return repo, config, {name: str(value) for name, value in zip(SCRATCH_VARIABLES, values)}

    def contents(self, repo, config):
        return self.sandbox.snapshot(repo), config.read_bytes()

    def test_given_exported_git_variables_when_reviewed_then_the_repo_they_name_is_left_alone(self):
        for path in (*BY_HAND, AUTO):
            with self.in_new_world(path):
                # Given
                transcript = self.session_with_work()
                branch = self.agent_makes_a_fix(transcript)
                self.turn_timer_on()
                repo, config, variables = self.scratch()
                before = self.contents(repo, config)
                # The stub agent uses git itself, so it would follow a variable that reaches it.

                # When
                result = self.run_path(path, transcript, **variables)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(self.contents(repo, config), before)
                self.assertEqual(self.runs(), [transcript.session_id], self.worker_log())
                (run,) = self.sandbox.claude_runs()
                self.assertEqual([name for name in SCRATCH_VARIABLES if name in run["env"]], [])
                clone = self.the_clone()
                self.assertEqual((clone["head_sha"], clone["user_email"]),
                                 (self.ref(self.api, f"{ORIGIN_REFS}main"), "tester@example.com"))
                self.assertIsNotNone(self.ref(self.api, fixtures.quarantine_ref("api", branch)))

    def test_given_exported_git_variables_when_installed_then_the_named_checkouts_are_read(self):
        # Given
        marketplace = fixtures.create_marketplace(self.sandbox, [])
        repo, config, variables = self.scratch()
        before = self.contents(repo, config)
        self.config.unlink()

        # When
        result = self.run_command(
            INSTALL, ("--repos", str(self.api), "--marketplace", str(marketplace), "--yes"),
            env=self.sandbox.env(**variables))

        # Then: the scratch repo's origin isn't on GitHub, so reading it would refuse the install.
        self.assertSucceeded(result)
        self.assertIn(str(self.api), self.config.read_text(encoding="utf-8"))
        self.assertEqual(self.contents(repo, config), before)

class ShipFlagsTests(ImproveTestCase):
    """A27."""

    def test_given_submodules_and_bundles_when_shipped_then_only_github_is_reached(self):
        # Given a submodule in both checkouts, recursion on, a bundle URI, and moves of the submodule on GitHub.
        sandbox = self.sandbox
        bundle = sandbox.root / "refs.bundle"
        fixtures.git(sandbox, self.repo, "bundle", "create", "--quiet", str(bundle), "main")
        contacts = []
        for checkout in (self.repo, self.marketplace):
            contacts.append(fixtures.add_submodule(sandbox, checkout))
        fixtures.git(sandbox, self.clone, "pull", "-q", "origin", "main")
        fixtures.create_branch(sandbox, self.clone, BRANCH, {fixtures.GUIDE_PATH: "# Widget\n\nClearer.\n"})
        moved = fixtures.commit_to_submodule_host(sandbox, "second\n")
        for checkout in (self.repo, self.marketplace):
            fixtures.push_upstream_gitlink(sandbox, checkout.name, moved)
            fixtures.git(sandbox, checkout, "config", "submodule.recurse", "true")
            fixtures.git(sandbox, checkout, "config", "fetch.bundleURI", str(bundle))
        host = sandbox.root / "elsewhere" / "lib.git"
        before = fixtures.local_refs(sandbox, host), sandbox.snapshot(host)
        environment, log = install_git_call_logger(sandbox)

        # When
        result = self.improve("ship", **environment)

        # Then the fix shipped and was pinned.
        self.assertSucceeded(result)
        self.assertEqual([pull_request["state"] for pull_request in sandbox.prs()], ["MERGED"])
        self.assertEqual(self.marketplace_document()["plugins"][0]["source"]["sha"],
                         fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main"))
        self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr merge")), 1)

        # And neither the submodule's remote nor the bundle was used.
        self.assertEqual((fixtures.local_refs(sandbox, host), sandbox.snapshot(host)), before)
        self.assertEqual([path.name for path in contacts if path.exists()], [])
        for checkout in (self.repo, self.marketplace):
            with self.subTest(checkout=checkout.name):
                self.assertNotIn("refs/bundles/", fixtures.local_refs(sandbox, checkout))
                self.assertFalse(fixtures.has_commit(sandbox, checkout / fixtures.SUBMODULE_PATH, moved))

        # And every fetch, pull and push passed the flags.
        seen = set()
        for argv in (call["argv"] for call in read_json_lines(log)):
            name = subcommand(argv)
            if name in ("fetch", "pull", "push"):
                seen.add(name)
                self.assertIn("--recurse-submodules=no" if name == "push" else "--no-recurse-submodules", argv)
            if name in ("fetch", "pull"):
                self.assertIn(("-c", "fetch.bundleURI="), list(zip(argv, argv[1:])))
        self.assertEqual(seen, {"fetch", "pull", "push"})


if __name__ == "__main__":
    unittest.main()
