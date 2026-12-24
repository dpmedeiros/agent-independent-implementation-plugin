"""Acceptance tests for the git commands of a review by hand (Release 3a of the improvement-loop redesign): the
refresh, the run clones, submodules, inherited git variables and ship's flags.

GitHub is a local bare repository that the checkout's own `.git/config` serves, because the refresh ignores the global
configuration. The requirements are R3-21 and "Acceptance for Release 3a" in docs/design/improvement-loop-redesign.md;
A-n names a case there. What a review prints otherwise is in tests/test_loop_review_acceptance.py.
"""

import itertools
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import REAL_CAT, REAL_GIT, install_git_call_logger, read_json_lines, write_executable  # noqa: E402
from test_loop_acceptance import BRANCH, INSTALL, PLUGIN, ImproveTestCase, calls_named  # noqa: E402
from test_loop_review_acceptance import (  # noqa: E402
    DRAIN, EVERY_PATH, REVIEW, ManualReviewTestCase, loop_function, loop_module,
)

ORIGIN_REFS = "refs/remotes/origin/"
HELPER = ("-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential")
# R3-38: git's own askpass setting is emptied right after the helpers.
SIGN_IN = (*HELPER, "-c", "core.askPass=")
NETWORK_COMMANDS = ("fetch", "pull", "push", "clone", "ls-remote", "remote-https")
SCRATCH_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CONFIG", "GIT_TEMPLATE_DIR")
KEPT_VARIABLES = {
    "GIT_SSH", "GIT_SSH_COMMAND", "GIT_SSH_VARIANT", "GIT_ASKPASS", "GIT_SSL_CAINFO", "GIT_SSL_CAPATH",
    "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL",
    "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
}


def github_url(name):
    return f"https://github.com/{fixtures.OWNER}/{name}.git"


def subcommand(argv):
    """The git command among a call's arguments, after git's own options."""
    index = 0
    while index < len(argv) and argv[index].startswith("-"):
        index += 2 if argv[index] in ("-C", "-c", "--git-dir", "--work-tree") else 1
    return argv[index] if index < len(argv) else None


class ReviewGitTestCase(ManualReviewTestCase):
    """A session to review, a log of the git commands the loop runs, and changes on the stub GitHub."""

    def session_to_review(self):
        return self.agent_writes(self.session_with_work())

    def logged(self):
        """The environment that logs git calls, for run_path."""
        environment, self.git_log = install_git_call_logger(self.sandbox)
        return environment

    def network_calls(self):
        """The logged calls that could reach another repository, as (command, call)."""
        calls = [(subcommand(call["argv"]), call) for call in read_json_lines(self.git_log)]
        return [(name, call) for name, call in calls if name in NETWORK_COMMANDS]

    def refreshes(self, name="api"):
        return [call for _, call in self.network_calls() if github_url(name) in call["argv"]]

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
    """A5."""

    def test_given_a_private_repo_when_reviewed_then_it_is_refreshed_from_github_and_cloned_from_the_checkout(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given a commit and a branch that only GitHub has.
                transcript = self.session_to_review()
                newest = fixtures.push_upstream_commit(self.sandbox, "api", {"NEW.md": "new\n"})
                bare = fixtures.bare_path(self.sandbox, "api")
                self.git(bare, "update-ref", "refs/heads/feature/x", newest)
                self.set_config(self.api, user__name="Checkout User", user__email="checkout@example.com")
                self.commit(self.api, "Mine", self.ago(minutes=20), email="checkout@example.com")

                # When
                result = self.run_path(path, transcript, **self.logged())

                # Then the refresh names the https URL and the gh helper, and writes only origin's branches.
                self.assertReviewed(result, transcript)
                (refresh,) = self.refreshes()
                argv = refresh["argv"]
                self.assertEqual(argv[:8], ["-C", str(self.api), *SIGN_IN])
                self.assertEqual(argv[argv.index("fetch.bundleURI=") - 1:], [
                    "-c", "fetch.bundleURI=", "fetch", "--quiet", "--no-tags", "--no-prune-tags",
                    "--no-recurse-submodules", "--no-auto-maintenance", "--refmap=", "--no-prune", github_url("api"),
                    "+refs/heads/*:refs/remotes/origin/*"])
                self.assertEqual(self.ref(self.api, f"{ORIGIN_REFS}main"), newest)

                # And the clone holds origin's refs and nothing else, checked out at origin/main.
                clone = self.the_clone()
                self.assertEqual(clone["refs"], self.refs(self.api, ORIGIN_REFS))
                self.assertEqual(clone["refs"][f"{ORIGIN_REFS}feature/x"], newest)
                self.assertEqual((clone["remotes"], clone["origin_url"]), ([], None))
                self.assertEqual((clone["head_ref"], clone["head_sha"]), (None, newest))
                self.assertEqual(clone["files"]["NEW.md"], "new\n")
                self.assertEqual((clone["user_name"], clone["user_email"]),
                                 ("Checkout User", "checkout@example.com"))

                # And no other command could reach the network.
                others = [(name, call["argv"]) for name, call in self.network_calls() if call != refresh]
                self.assertEqual([name for name, _ in others], ["fetch"], others)
                self.assertIn(str(self.api), others[0][1])

    def test_given_two_sessions_when_reviewed_in_one_run_then_the_repo_is_refreshed_once(self):
        # Given
        for _ in range(2):
            self.agent_writes(self.saved_session(self.api))
        self.commit(self.api, "By hand", self.ago(minutes=40))

        # When
        result = self.review(**self.logged())

        # Then
        self.assertSucceeded(result)
        self.assertEqual((len(self.runs()), len(self.refreshes())), (2, 1))

    def assertSubmoduleUntouched(self, contacts, sha):
        self.assertFalse(contacts.exists(), "the submodule's remote was read")
        self.assertFalse(fixtures.has_commit(self.sandbox, self.api / fixtures.SUBMODULE_PATH, sha),
                         "the submodule's new commit was fetched")

    def test_given_a_moved_submodule_on_github_when_refreshed_then_the_submodules_remote_is_not_read(self):
        for setting in (None, "true"):
            for path in EVERY_PATH:
                with self.in_new_world(path, setting):
                    # Given
                    contacts = fixtures.add_submodule(self.sandbox, self.api)
                    transcript = self.session_to_review()
                    moved = fixtures.commit_to_submodule_host(self.sandbox, "second\n")
                    newest = fixtures.push_upstream_gitlink(self.sandbox, "api", moved)
                    if setting:
                        self.set_config(self.api, fetch__recurseSubmodules=setting)

                    # When
                    result = self.run_path(path, transcript)

                    # Then
                    self.assertReviewed(result, transcript)
                    self.assertEqual(self.ref(self.api, f"{ORIGIN_REFS}main"), newest, "nothing was refreshed")
                    self.assertSubmoduleUntouched(contacts, moved)

        # And the fixture would show it: the user's own fetch reads that remote.
        fixtures.push_upstream_gitlink(self.sandbox, "api", fixtures.commit_to_submodule_host(self.sandbox, "3\n"))
        self.git(self.api, "fetch", "-q", "origin")
        self.assertTrue(contacts.exists())

    def test_given_an_agent_that_moves_a_submodule_when_its_branch_is_staged_then_that_remote_is_not_read(self):
        for setting in (None, "true"):
            for path in EVERY_PATH:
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


class StaleRefsTests(ReviewGitTestCase):
    """A6."""

    def setUp(self):
        super().setUp()
        self.listener = None

    def fetched_a_day_ago(self):
        """Give the checkout a FETCH_HEAD whose time is a day back, and return that time as the loop words it."""
        self.git(self.api, "fetch", "-q", "origin")
        moment = self.ago(days=1, minutes=7)
        os.utime(self.api / ".git" / "FETCH_HEAD", (moment.timestamp(), moment.timestamp()))
        return self.listed_time(moment)

    def break_github(self, how):
        """Make the refresh of api fail, and return the reason the loop is to give and the settings it needs."""
        self.git(self.api, "config", "--remove-section", f"url.{self.sandbox.remotes.as_uri()}/")
        if how == "fails":
            fixtures.serve_github_from(self.sandbox, self.api, f"{self.sandbox.root}/nowhere/")
            return self.first_error_line(self.sandbox.root, "ls-remote",
                                         f"{self.sandbox.root}/nowhere/{fixtures.OWNER}/api.git"), {}
        # The kernel accepts connections to a listening socket, and nothing ever answers on them.
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.listener.close)
        fixtures.serve_github_from(self.sandbox, self.api, f"http://127.0.0.1:{self.listener.getsockname()[1]}/")
        return "ran out of time after 1 second", {"IMPROVEMENT_LOOP_FETCH_SECONDS": "1", "NO_PROXY": "127.0.0.1"}

    def assertStale(self, result, path, transcript, reason, time):
        self.assertReviewed(result, transcript)
        self.assertEqual(self.inputs()[0].get("stale_refs"), ["api"])
        self.assertIn(f"couldn't fetch api ({reason}); reviewing against origin refs from {time}", self.worker_log())
        if path != DRAIN:
            self.assertEqual(self.notes_printed(result, transcript),
                             [f"couldn't fetch api; reviewing against its refs from {time}"])
        self.assertEqual(self.the_clone()["head_sha"], self.ref(self.api, f"{ORIGIN_REFS}main"))

    def test_given_a_fetch_that_fails_or_never_ends_when_reviewed_then_older_refs_are_used_and_named(self):
        for how in ("fails", "never ends"):
            for path in EVERY_PATH:
                with self.in_new_world(how, path):
                    # Given
                    transcript = self.session_to_review()
                    time = self.fetched_a_day_ago()
                    reason, settings = self.break_github(how)

                    # When
                    result = self.run_path(path, transcript, **settings)

                    # Then
                    self.assertStale(result, path, transcript, reason, time)

    def test_given_no_time_of_the_last_fetch_when_the_fetch_fails_then_it_is_called_unknown(self):
        for state in ("missing", "empty"):
            with self.in_new_world(state):
                # Given
                transcript = self.session_to_review()
                self.fetched_a_day_ago()
                reason, _ = self.break_github("fails")
                fetch_head = self.api / ".git" / "FETCH_HEAD"
                fetch_head.unlink()
                if state == "empty":
                    fetch_head.touch()

                # When
                result = self.review()

                # Then
                self.assertStale(result, REVIEW, transcript, reason, "an unknown time")

    def test_given_a_failed_fetch_when_the_run_reviews_a_second_session_then_it_is_not_tried_again(self):
        # Given
        sessions = [self.agent_writes(self.saved_session(self.api)) for _ in range(2)]
        self.commit(self.api, "By hand", self.ago(minutes=40))
        self.break_github("fails")

        # When
        result = self.review(**self.logged())

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(self.runs()), len(sessions))
        self.assertEqual(len(self.refreshes()), 1)
        self.assertEqual([data["stale_refs"] for data in self.inputs()], [["api"], ["api"]])

    def test_given_an_origin_that_is_not_on_github_when_reviewed_then_it_is_not_fetched(self):
        """What `origin` is configured as decides, so an alias that insteadOf turns into a GitHub URL isn't GitHub."""
        for origin in ("a local path", "another host", "an alias of GitHub"):
            for path in EVERY_PATH:
                with self.in_new_world(origin, path):
                    # Given
                    transcript = self.session_to_review()
                    time = self.fetched_a_day_ago()
                    self.git(self.api, "remote", "set-url", "origin", {
                        "a local path": str(fixtures.bare_path(self.sandbox, "api")),
                        "another host": "https://gitlab.example.com/acme/api.git",
                        "an alias of GitHub": f"gh:{fixtures.OWNER}/api.git"}[origin])
                    if origin == "an alias of GitHub":
                        self.git(self.api, "config", "url.https://github.com/.insteadOf", "gh:")
                        self.assertEqual(self.git(self.api, "remote", "get-url", "origin"), github_url("api"))

                    # When
                    result = self.run_path(path, transcript, **self.logged())

                    # Then the only fetch is the clone's, from the checkout.
                    self.assertStale(result, path, transcript, "no GitHub origin", time)
                    self.assertEqual([name for name, _ in self.network_calls()], ["fetch"])


class GlobalRewriteTests(ReviewGitTestCase):
    """A7, the command half."""

    def test_given_a_longer_global_rewrite_when_refreshed_then_the_checkouts_own_rule_decides(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given a decoy that the user's global configuration serves for a longer prefix of the same URL.
                transcript = self.session_to_review()
                newest = fixtures.push_upstream_commit(self.sandbox, "api", {"NEW.md": "new\n"})
                decoy = self.sandbox.root / "decoy" / "api.git"
                self.git(self.sandbox.root, "init", "-q", "--bare", "-b", "main", str(decoy))
                self.git(self.api, "push", "-q", str(decoy), "HEAD:refs/heads/main", "HEAD:refs/heads/decoy")
                self.git(self.api, "config", "--global", f"url.{decoy.parent.as_uri()}/.insteadOf",
                         f"https://github.com/{fixtures.OWNER}/")
                served = self.git(self.api, "ls-remote", github_url("api"), "refs/heads/decoy")
                self.assertTrue(served, "the global rule doesn't win where it applies")

                # When
                result = self.run_path(path, transcript)

                # Then
                self.assertReviewed(result, transcript)
                self.assertEqual(self.the_clone()["refs"], {f"{ORIGIN_REFS}main": newest})


class RewrittenOriginTests(ReviewGitTestCase):
    """R3-21: the checkout's origin is its configured URL, before any insteadOf rule rewrites it."""

    def test_given_a_github_origin_that_a_rule_rewrites_when_reviewed_then_it_is_refreshed_from_github(self):
        for scope, path in itertools.product(("--local", "--global"), EVERY_PATH):
            with self.in_new_world(scope, path):
                # Given a rule that sends the origin's own URL elsewhere, as for a mirror.
                transcript = self.session_to_review()
                newest = fixtures.push_upstream_commit(self.sandbox, "api", {"NEW.md": "new\n"})
                self.git(self.api, "config", scope, "url.https://mirror.example.com/.insteadOf", "git@github.com:")
                self.assertEqual(self.git(self.api, "remote", "get-url", "origin"),
                                 f"https://mirror.example.com/{fixtures.OWNER}/api.git")

                # When
                result = self.run_path(path, transcript, **self.logged())

                # Then
                self.assertReviewed(result, transcript)
                self.assertEqual(len(self.refreshes()), 1, self.worker_log())
                self.assertEqual(self.inputs()[0]["stale_refs"], [])
                self.assertEqual(self.the_clone()["refs"][f"{ORIGIN_REFS}main"], newest)


class FailedCloneTests(ReviewGitTestCase):
    """A8."""

    def test_given_a_checkout_without_origin_main_when_reviewed_then_only_the_others_are_cloned(self):
        for path in EVERY_PATH:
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
                if path != DRAIN:
                    self.assertEqual(self.notes_printed(result, transcript),
                                     [f"docs wasn't available to the review: {problem}"])


class PlantedFilterTests(ReviewGitTestCase):
    """A32."""

    def test_given_a_filter_from_the_user_or_a_template_when_cloned_then_it_does_not_run(self):
        for source in ("global", "template"):
            for path in EVERY_PATH:
                with self.in_new_world(source, path):
                    # Given
                    transcript = self.session_to_review()
                    fixtures.push_upstream_commit(self.sandbox, "api", {".gitattributes": "*.txt filter=planted\n",
                                                                        "data.txt": "plain\n"})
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


class UnusualCheckoutTests(ReviewGitTestCase):
    """A33: shallow and partial checkouts."""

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

    def record_lazy_fetches(self, checkout, contacts):
        """Have missing objects come from a remote of their own, which adds a line to `contacts` when git asks it."""
        for name in ("promisor", "partialclonefilter"):
            self.git(checkout, "config", "--unset", f"remote.origin.{name}")
        self.set_config(checkout, extensions__partialClone="objects", remote__objects__promisor="true",
                        remote__objects__partialclonefilter="blob:none",
                        remote__objects__url=str(fixtures.bare_path(self.sandbox, checkout.name)),
                        remote__objects__uploadpack=fixtures.recording_upload_pack(self.sandbox, contacts))

    def test_given_a_shallow_checkout_when_reviewed_then_it_is_cloned(self):
        for path in EVERY_PATH:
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
        for path in EVERY_PATH:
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
                if path != DRAIN:
                    (note,) = self.notes_printed(result, transcript)
                    self.assertRegex(note, r"^lacking wasn't available to the review: git fetch failed: \S")

                # And no clone step fetched the missing object.
                self.assertFalse(contacts.exists(), "an object was fetched from the promisor remote")
                self.assertIn("?", self.git(lacking, "rev-list", "--objects", "--all", "--missing=print"))

                # And the fixture would show it: a command that needs the object fetches it.
                self.assertEqual(self.git(lacking, "show", "HEAD~1:README.md"), "lacking")
                self.assertTrue(contacts.exists())


class RefreshedRefsTests(ReviewGitTestCase):
    """A33: which refs the refresh writes and deletes."""

    def checkout_with_a_stale_branch(self, name, **settings):
        """A checkout that still has origin/gone, whose branch GitHub deleted, and refs of every other kind."""
        repo = self.api if name == "api" else self.new_repo(name)
        self.git(repo, "push", "-q", "origin", "HEAD:refs/heads/gone")
        self.git(repo, "fetch", "-q", "origin")
        self.git(repo, "remote", "set-head", "origin", "main")
        for ref in ("refs/heads/local-only", "refs/tags/mine", "refs/improvement-loop/other/kept"):
            self.git(repo, "update-ref", ref, "HEAD")
        bare = fixtures.bare_path(self.sandbox, name)
        self.git(bare, "update-ref", "refs/tags/theirs", "refs/heads/main")
        self.git(bare, "update-ref", "-d", "refs/heads/gone")
        self.assertIsNotNone(self.ref(repo, f"{ORIGIN_REFS}gone"))
        self.set_config(repo, **settings)
        return repo

    def assertRefreshed(self, repo, before, gone_kept):
        """Only origin's branches changed: main moved, and gone stayed or went."""
        after = self.refs(repo, "refs/")
        main = fixtures.origin_ref(self.sandbox, repo.name, "refs/heads/main")
        expected = {**before, f"{ORIGIN_REFS}main": main, f"{ORIGIN_REFS}HEAD": main}
        if not gone_kept:
            del expected[f"{ORIGIN_REFS}gone"]
        self.assertEqual(after, expected)
        self.assertEqual(self.git(repo, "symbolic-ref", f"{ORIGIN_REFS}HEAD"), f"{ORIGIN_REFS}main")

    def review_with(self, repos, path=REVIEW):
        """Move main on GitHub, review a session of api with these repos configured, and return the refs before."""
        for repo in repos:
            fixtures.push_upstream_commit(self.sandbox, repo.name, {"NEW.md": "new\n"})
        self.configure(*repos)
        transcript = self.session_to_review()
        before = {repo: self.refs(repo, "refs/") for repo in repos}
        self.assertReviewed(self.run_path(path, transcript), transcript)
        return before

    def test_given_the_users_prune_settings_when_refreshed_then_a_deleted_branch_goes_only_if_their_fetch_prunes(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given
                kept = {
                    self.checkout_with_a_stale_branch("api"): True,
                    self.checkout_with_a_stale_branch("remote-prunes", remote__origin__prune="true"): False,
                    self.checkout_with_a_stale_branch("fetch-prunes", fetch__prune="true"): False,
                    self.checkout_with_a_stale_branch(
                        "remote-decides", fetch__prune="true", remote__origin__prune="false"): True,
                }

                # When
                before = self.review_with(list(kept), path)

                # Then
                for repo, gone_kept in kept.items():
                    with self.subTest(repo=repo.name):
                        self.assertRefreshed(repo, before[repo], gone_kept)

    def test_given_pruning_in_the_global_configuration_when_refreshed_then_it_counts_too(self):
        # Given
        kept = {self.checkout_with_a_stale_branch("api"): False,
                self.checkout_with_a_stale_branch("remote-decides", remote__origin__prune="false"): True}
        self.git(self.api, "config", "--global", "fetch.prune", "true")

        # When
        before = self.review_with(list(kept))

        # Then
        for repo, gone_kept in kept.items():
            with self.subTest(repo=repo.name):
                self.assertRefreshed(repo, before[repo], gone_kept)

    def test_given_settings_that_write_other_refs_when_refreshed_then_none_of_them_does(self):
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given tags the user's own fetch would prune, a bundle and a remote section for GitHub's URL.
                tags = self.checkout_with_a_stale_branch(
                    "api", fetch__prune="true", fetch__pruneTags="true", remote__origin__pruneTags="true")
                bundled = self.checkout_with_a_stale_branch("bundled")
                bundle = self.sandbox.root / "refs.bundle"
                self.git(bundled, "bundle", "create", "--quiet", str(bundle), "main")
                self.set_config(bundled, fetch__bundleURI=str(bundle))
                planted = self.checkout_with_a_stale_branch("planted")
                self.git(planted, "config", f"remote.{github_url('planted')}.fetch", "+refs/heads/*:refs/planted/*")

                # When
                before = self.review_with([tags, bundled, planted], path)

                # Then
                for repo, gone_kept in ((tags, False), (bundled, True), (planted, True)):
                    with self.subTest(repo=repo.name):
                        self.assertRefreshed(repo, before[repo], gone_kept)

                # And the fixture would show them: a plain fetch writes refs/bundles/* and refs/planted/*.
                for repo, prefix in ((bundled, "refs/bundles/"), (planted, "refs/planted/")):
                    fixtures.push_upstream_commit(self.sandbox, repo.name, {"MORE.md": "more\n"})
                    self.git(repo, "fetch", "-q", github_url(repo.name), "+refs/heads/*:refs/remotes/origin/*")
                    self.assertNotEqual(self.refs(repo, prefix), {}, prefix)


class InheritedVariableTests(ReviewGitTestCase):
    """A36."""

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
        for path in EVERY_PATH:
            with self.in_new_world(path):
                # Given
                transcript = self.session_with_work()
                branch = self.agent_makes_a_fix(transcript)
                newest = fixtures.push_upstream_commit(self.sandbox, "api", {"NEW.md": "new\n"})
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
                self.assertEqual((clone["head_sha"], clone["user_email"]), (newest, "tester@example.com"))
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

    def test_given_every_kind_of_git_variable_when_dropped_then_only_the_listed_ones_stay(self):
        # Given
        drop = loop_function(self, "loop.common", "drop_git_variables")
        self.assertEqual(set(loop_module(self, "loop.common").KEPT_GIT_VARIABLES), KEPT_VARIABLES)
        dropped = {*SCRATCH_VARIABLES, "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0", "GIT_TRACE",
                   "GIT_CONFIG_PARAMETERS", "GIT_SSL_NO_VERIFY", "GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE",
                   "GIT_SOMETHING_NEW"}
        others = {"GITHUB_TOKEN": "x", "MY_GIT_DIR": "x", "STUB_GIT_CALL_LOG": "x"}
        environment = dict(os.environ)
        self.addCleanup(os.environ.update, environment)
        self.addCleanup(os.environ.clear)
        os.environ.clear()
        os.environ.update({**{name: "x" for name in KEPT_VARIABLES | dropped}, **others})

        # When
        drop()

        # Then
        self.assertEqual(set(os.environ), KEPT_VARIABLES | set(others))


class ShipFlagsTests(ImproveTestCase):
    """A37."""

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
