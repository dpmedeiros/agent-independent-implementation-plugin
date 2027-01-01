"""Acceptance tests for the git commands of a review and of a fix run (Release 3 of the improvement-loop redesign): the
run clones, submodules, inherited git variables and ship's flags. Only a fix run keeps a branch (K37 of Release 4.3).

GitHub is a local bare repository that the checkout's own `.git/config` serves. The requirements are R3-11, R3-15, R3-16
and "Acceptance for Release 3" in docs/design/improvement-loop-redesign.md; A-n names a case there. What a review prints
otherwise is in tests/test_loop_review_acceptance.py.
"""

import hashlib
import http.server
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import REAL_CAT, REAL_GIT, install_git_call_logger, read_json_lines, write_executable  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, IMPROVE, INSTALL, PLUGIN, ImproveTestCase, calls_named,
)
from test_loop_items_acceptance import FixRuns, fix_key  # noqa: E402
from test_loop_review_acceptance import (  # noqa: E402
    AUTO, BY_HAND, ManualReviewTestCase,
)

FIX = "fix <id>"
ORIGIN_REFS = "refs/remotes/origin/"
URL = re.compile(r"\w://|^[\w.-]+@[\w.-]+:")
SCRATCH_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CONFIG", "GIT_TEMPLATE_DIR")


def subcommand(argv):
    """The git command among a call's arguments, after git's own options."""
    index = 0
    while index < len(argv) and argv[index].startswith("-"):
        index += 2 if argv[index] in ("-C", "-c", "--git-dir", "--work-tree") else 1
    return argv[index] if index < len(argv) else None


def listen_on_localhost(test_case):
    """Start a server on 127.0.0.1 that records the path of each request and answers 404. Return the list of paths."""
    requests = []

    class Recorder(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            self.send_error(404)

        def log_message(self, *arguments):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    test_case.addCleanup(thread.join)
    test_case.addCleanup(server.server_close)
    test_case.addCleanup(server.shutdown)
    test_case.listener_url = f"http://127.0.0.1:{server.server_port}"
    return requests


class ReviewGitTestCase(FixRuns, ManualReviewTestCase):
    """A session to review, an agent that makes a fix, and a log of the git commands the loop runs."""

    def agent_fixes(self, path, **fields):
        """Have the agent of this command commit a fix for api, with these fields in its commit. Return the branch, the
        name of the run and a function that runs the command."""
        if path == FIX:
            number, branch, made = self.requested_fix(**fields)
            return branch, fix_key(number), lambda **env: self.prepare_fix(number, branch, commits=[made], **env)
        transcript = self.session_with_work()
        branch = self.agent_makes_a_fix(transcript)
        self.agent_commits[-1].update(fields)
        return branch, transcript.session_id, lambda **env: self.run_path(path, transcript, **env)

    def assertKeptByAFixRunOnly(self, path, branch):
        kept = self.ref(self.api, fixtures.quarantine_ref("api", branch))
        self.assertEqual(kept is not None, path == FIX, self.worker_log())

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

    def test_given_a_newer_commit_on_github_when_a_run_starts_then_the_clone_has_the_checkouts_refs(self):
        for path in (*BY_HAND, FIX):
            with self.in_new_world(path):
                # Given a branch the checkout has fetched, and a commit that only GitHub has.
                branch, _run, run_command = self.agent_fixes(path)
                bare = fixtures.bare_path(self.sandbox, "api")
                self.git(bare, "update-ref", "refs/heads/feature/x", "refs/heads/main")
                self.git(self.api, "fetch", "-q", "origin")
                fetched = self.ref(self.api, f"{ORIGIN_REFS}main")
                newest = fixtures.push_upstream_commit(self.sandbox, "api", {"NEW.md": "new\n"})
                self.set_config(self.api, user__name="Checkout User", user__email="checkout@example.com")
                self.commit(self.api, "Mine", self.ago(minutes=20), email="checkout@example.com")
                before = self.refs_of_the_user()

                # When
                result = run_command(**self.logged())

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

                # And the checkout got the branch of a fix run, and nothing else.
                self.assertKeptByAFixRunOnly(path, branch)
                self.assertEqual(self.refs_of_the_user(), before)
                self.assertFalse(fixtures.has_commit(self.sandbox, self.api, newest))

                # And nothing could reach the network or sign in to it.
                calls = [call["argv"] for call in read_json_lines(self.git_log)]
                self.assertTrue(any(subcommand(argv) == "fetch" for argv in calls))
                self.assertEqual([argv for argv in calls if any(map(URL.search, argv))], [])
                self.assertNotIn("credential", json.dumps(calls))
                self.assertEqual(self.sandbox.gh_calls(), [])

    def test_given_a_review_when_it_makes_the_clone_then_every_step_allows_only_local_files(self):
        """R4-A26."""
        for path in BY_HAND:
            with self.in_new_world(path):
                # Given
                transcript = self.session_to_review()

                # When
                result = self.run_path(path, transcript, **self.logged())

                # Then
                self.assertReviewed(result, transcript)
                (clone,) = self.sandbox.claude_runs()[0]["clones"]
                steps = [call for call in read_json_lines(self.git_log)
                         if clone in call["argv"] and "core.hooksPath=/dev/null" in call["argv"]]
                self.assertLessEqual({"init", "config", "fetch", "checkout"},
                                     {subcommand(call["argv"]) for call in steps})
                self.assertEqual([(subcommand(call["argv"]), call["env"].get("GIT_ALLOW_PROTOCOL")) for call in steps
                                  if call["env"].get("GIT_ALLOW_PROTOCOL") != "file"], [])

    def fetched_branches(self, names):
        """Give the checkout these remote branches, each at a commit of its own, in place of the ones it has. Return
        {name: sha}."""
        for ref in self.refs(self.api, ORIGIN_REFS):
            self.git(self.api, "update-ref", "--no-deref", "-d", ref)
        branches = {}
        for name in names:
            branches[name] = self.git(self.api, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", f"On {name}")
            self.git(self.api, "update-ref", f"{ORIGIN_REFS}{name}", branches[name])
        return branches

    def test_given_a_default_branch_of_any_name_when_reviewed_then_the_clones_origin_main_is_that_branch(self):
        """H7: the prompt says `origin/main`, whatever the base is called. The clone can't hold `main/...` beside it."""
        cases = {
            "trunk": ("trunk", "main/dev", "feature/x"),
            "main/x": ("main/x", "main/dev", "trunk"),
            "trunk beside a stale main": ("trunk", "main", "feature/x"),
            "main": ("main", "trunk", "feature/x"),
        }
        for case, names in cases.items():
            with self.in_new_world(case):
                # Given
                transcript = self.session_to_review()
                branches = self.fetched_branches(names)
                base = names[0]
                self.git(self.api, "symbolic-ref", f"{ORIGIN_REFS}HEAD", f"{ORIGIN_REFS}{base}")

                # When
                result = self.run_path(BY_HAND[0], transcript)

                # Then
                self.assertReviewed(result, transcript)
                clone = self.the_clone()
                others = {f"{ORIGIN_REFS}{name}": sha for name, sha in branches.items() if name.split("/")[0] != "main"}
                self.assertEqual({name: sha for name, sha in clone["refs"].items() if name != f"{ORIGIN_REFS}HEAD"},
                                 {**others, f"{ORIGIN_REFS}main": branches[base]})
                self.assertEqual((clone["head_ref"], clone["head_sha"]), (None, branches[base]))

    def assertSubmoduleUntouched(self, contacts, sha):
        self.assertFalse(contacts.exists(), "the submodule's remote was read")
        self.assertFalse(fixtures.has_commit(self.sandbox, self.api / fixtures.SUBMODULE_PATH, sha),
                         "the submodule's new commit was fetched")

    def test_given_an_agent_that_moves_a_submodule_when_its_branch_is_staged_then_that_remote_is_not_read(self):
        for setting in (None, "true"):
            for path in (*BY_HAND, FIX):
                with self.in_new_world(path, setting):
                    # Given
                    contacts = fixtures.add_submodule(self.sandbox, self.api)
                    moved = fixtures.commit_to_submodule_host(self.sandbox, "second\n")
                    branch, _run, run_command = self.agent_fixes(path, gitlinks={fixtures.SUBMODULE_PATH: moved})
                    if setting:
                        self.set_config(self.api, fetch__recurseSubmodules=setting)

                    # When
                    result = run_command()

                    # Then a fix run's branch was kept, with the moved submodule in it.
                    self.assertSucceeded(result)
                    self.assertKeptByAFixRunOnly(path, branch)
                    if path == FIX:
                        kept = fixtures.quarantine_ref("api", branch)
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

                # When
                result = self.run_path(path, transcript)

                # Then
                self.assertReviewed(result, transcript)
                (data,) = self.inputs()
                self.assertEqual(data["user_repos"], [str(self.api)])
                self.assertEqual([Path(repo).name for repo in data["repos"]], ["api"])
                logged = re.findall(rf"skipping {re.escape(str(docs))}: (.+)", self.worker_log())
                self.assertEqual(len(logged), 1, self.worker_log())
                self.assertEqual(self.notes_printed(result, transcript),
                                 [f"docs wasn't available to the review: {logged[0]}"])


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

    def partial_checkout_lacking_a_blob(self):
        """Replace the user's checkout by a blob:none clone that lacks a blob only a tag of the repo holds, and whose
        SSH command records each use in `self.contacts` before it answers. The blob is `self.blob`."""
        self.git(self.api, "switch", "-q", "--detach")
        fixtures.write_files(self.api, {"old.md": "Only the tag has this.\n"})
        fixtures.commit_all(self.sandbox, self.api, "Old")
        self.git(self.api, "tag", "v0")
        self.git(self.api, "push", "-q", "origin", "v0")
        self.blob = self.git(self.api, "rev-parse", "v0:old.md")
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

    def assertFixtureWouldContactTheRemote(self):
        """The fixture would show a download: a command that needs the blob fetches it over the recording SSH
        command."""
        subprocess.run([REAL_GIT, "-C", str(self.api), "cat-file", "blob", self.blob], env=self.without_ssh_command(),
                       capture_output=True, timeout=60, check=True)
        self.assertTrue(self.contacts.exists())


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
    """A25: the import runs under no configuration of the checkout's or the user's, so nothing they name runs or
    reaches a remote, the fix is staged and the checkout's FETCH_HEAD stays as it was (R3-11, T1, T14). Since K17 of
    Release 4.3 it reads the clone's ref and objects only."""

    SETTINGS = ("ext:: rewrite", "ssh:// rewrite", "file:: rewrite", "packfile URI", "alternate refs command",
                "recent objects hook")
    # Each setting sits in the checkout's `.git/config`. The `file::` rewrite and the packfile URI also sit in a file
    # the checkout includes and in the user's global file.
    IN_MORE_PLACES = ("file:: rewrite", "packfile URI")
    VARIANTS = (*((setting, "checkout") for setting in SETTINGS),
                *((setting, place) for setting in IN_MORE_PLACES for place in ("include", "global")))

    def setUp(self):
        super().setUp()
        self.requests = listen_on_localhost(self)

    def make_recorder(self):
        """A program that adds a line to `self.recorded` when anything runs it, and then fails."""
        self.recorded = self.sandbox.root / "recorded"
        self.recorder = self.sandbox.root / "recorder"
        write_executable(self.recorder, f'#!/bin/sh\necho "$0 $*" >> {shlex.quote(str(self.recorded))}\nexit 1\n')

    def settings_of(self, setting):
        """The configuration that makes this setting: [(name, value)]."""
        program = shlex.quote(str(self.recorder))
        return {
            "ext:: rewrite": [("protocol.ext.allow", "always"), (f"url.ext::{self.recorder} .insteadOf", "/")],
            "ssh:// rewrite": [("core.sshCommand", program), ("url.ssh://git@example.invalid/.insteadOf", "/")],
            "file:: rewrite": [("url.file::x.insteadOf", "/"), ("alias.remote-file", f"!{program}")],
            "packfile URI": [("fetch.uriProtocols", "http")],
        }[setting]

    def write_settings(self, checkout, place, settings):
        """Write the settings into the checkout's own configuration, a file it includes or the user's global file."""
        included, user_global = self.sandbox.root / "included.config", self.sandbox.home / ".gitconfig"
        if place == "include":
            self.git(checkout, "config", "include.path", str(included))
        files = {"checkout": (), "include": ("--file", str(included)), "global": ("--file", str(user_global))}
        for name, value in settings:
            self.git(checkout, "config", *files[place], name, value)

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

    def apply_setting(self, setting, place, checkout):
        if setting == "alternate refs command":
            self.configure_alternate_refs(checkout)
        elif setting == "recent objects hook":
            self.configure_recent_objects_hook(checkout)
        else:
            self.write_settings(checkout, place, self.settings_of(setting))

    def packfile_uri(self):
        """The field of a commit with which the agent sets its clone's `uploadpack.blobPackfileUri` to a URL on the
        listener."""
        return {"packfile_uri": {"path": "docs/fix.md", "uri": f"{self.listener_url}/pack?stolen=text"}}

    def prepare_requested(self, requested, code=0, **env):
        """Run `improve fix` for what `requested_fix` returned, where the checkout's core.sshCommand decides."""
        number, branch, made = requested
        return self.prepare_fix(number, branch, commits=[made], code=code, base=self.without_ssh_command(), **env)

    def review_everything(self):
        return self.run_command(IMPROVE, ["review"], env=self.without_ssh_command())

    def fetch_head(self, checkout):
        """What the checkout's FETCH_HEAD holds, or None when it has none."""
        path = Path(self.git(checkout, "rev-parse", "--path-format=absolute", "--git-path", "FETCH_HEAD"))
        return path.read_bytes() if path.exists() else None

    def fetch_origin(self, checkout):
        """Fetch as the user does, so the checkout has a FETCH_HEAD for the runs to leave alone, and return it."""
        self.git(checkout, "fetch", "-q", "origin")
        head = self.fetch_head(checkout)
        self.assertIsNotNone(head, "the user's fetch left no FETCH_HEAD to compare")
        return head

    def assertNothingRan(self, what):
        ran = self.recorded.read_text() if self.recorded.exists() else ""
        self.assertEqual(ran, "", f"{what} ran a program or reached a remote that a setting names")
        self.assertEqual(self.requests, [], f"{what} asked the listener for what the agent's clone offered")

    def assertFixStaged(self, checkout, branch):
        kept = self.ref(checkout, fixtures.quarantine_ref("api", branch))
        self.assertIsNotNone(kept, self.worker_log())
        self.assertEqual(self.git(checkout, "show", f"{kept}:docs/fix.md"), "Fixed.")

    def test_given_a_setting_that_names_a_program_or_a_url_when_a_fix_is_staged_then_nothing_runs(self):
        for setting, place in self.VARIANTS:
            with self.in_new_world(setting, place):
                # Given a checkout the user has fetched in, and a setting in it, in a file it includes or in the
                # user's global file
                self.make_recorder()
                self.requests.clear()
                requested = self.requested_fix(**(self.packfile_uri() if setting == "packfile URI" else {}))
                number, branch, _made = requested
                transcript = self.session_to_review()
                fetch_head = self.fetch_origin(self.api)
                self.apply_setting(setting, place, self.api)

                # When
                self.prepare_requested(requested)
                result = self.review_everything()

                # Then two clones were made and the staging was swept
                self.assertSucceeded(result)
                self.assertEqual(self.runs(), [fix_key(number), transcript.session_id], self.worker_log())

                # And nothing ran or was asked for
                with self.subTest(f"{setting} in {place}", check="the runs ran nothing"):
                    self.assertNothingRan("the fix run or the review")

                # And the fix was staged, whatever the setting rewrites
                with self.subTest(f"{setting} in {place}", check="the fix is staged"):
                    self.assertFixStaged(self.api, branch)

                # And the next listing, which sweeps, runs nothing either
                self.recorded.unlink(missing_ok=True)
                self.requests.clear()
                with self.subTest(f"{setting} in {place}", check="the listing ran nothing"):
                    self.assertSucceeded(self.run_command(IMPROVE, [], env=self.without_ssh_command()))
                    self.assertNothingRan("the listing")

                # And the user's FETCH_HEAD is as it was
                with self.subTest(f"{setting} in {place}", check="FETCH_HEAD is unchanged"):
                    self.assertEqual(self.fetch_head(self.api), fetch_head)

    def checkout_of_kind(self, kind):
        """A checkout of the repo that the user has made as a linked worktree of another one, or with `--reference`."""
        if kind == "alternates":
            reference = self.sandbox.root / "reference.git"
            self.git(self.sandbox.root, "clone", "-q", "--bare", fixtures.bare_path(self.sandbox, "api").as_uri(),
                     str(reference))
            return self.clone_with("api", "--reference", str(reference))
        linked = self.sandbox.root / "linked" / "api"
        self.git(self.api, "worktree", "add", "-q", "-b", "linked", str(linked))
        return linked

    def test_given_a_linked_worktree_or_an_alternates_checkout_when_a_fix_is_staged_then_it_is_staged_and_nothing_runs(
            self):
        for kind in ("linked worktree", "alternates"):
            with self.in_new_world(kind):
                # Given a checkout of that kind, which the user has fetched in, and a rewrite that names a program
                self.make_recorder()
                self.api = self.checkout_of_kind(kind)
                self.configure(self.api)
                requested = self.requested_fix()
                number, branch, _made = requested
                fetch_head = self.fetch_origin(self.api)
                self.apply_setting("file:: rewrite", "checkout", self.api)

                # When
                self.prepare_requested(requested)

                # Then the fix was staged, nothing ran and the user's FETCH_HEAD is as it was
                self.assertEqual(self.runs(), [fix_key(number)], self.worker_log())
                with self.subTest(kind, check="the fix run ran nothing"):
                    self.assertNothingRan("the fix run")
                with self.subTest(kind, check="the fix is staged"):
                    self.assertFixStaged(self.api, branch)
                with self.subTest(kind, check="FETCH_HEAD is unchanged"):
                    self.assertEqual(self.fetch_head(self.api), fetch_head)

    def test_given_a_fix_for_a_partial_checkout_when_staged_then_no_remote_is_asked_and_only_a_whole_one_is_staged(
            self):
        """The clone's `.git/shallow` changes nothing (R4-A46)."""
        for fix in ("shallow tip", "missing blob"):
            with self.in_new_world(fix):
                # Given the user's blob:none checkout, whose origin is an SSH URL whose command records each use, and
                # a fix that lists its tip in the clone's .git/shallow, or names a blob neither it nor the clone has
                self.partial_checkout_lacking_a_blob()
                requested = self.requested_fix(**({"shallow_tip": True} if fix == "shallow tip"
                                                  else {"absent_blobs": {"docs/crafted.md": self.blob}}))
                number, branch, _made = requested

                # When
                self.prepare_requested(requested, code=0 if fix == "shallow tip" else 1)

                # Then the import asked no remote, and the log names the fix that wasn't staged
                self.assertEqual(self.runs(), [fix_key(number)], self.worker_log())
                self.assertFalse(self.contacts.exists(), "the import asked the remote")
                if fix == "shallow tip":
                    self.assertFixStaged(self.api, branch)
                else:
                    self.assertIsNone(self.ref(self.api, fixtures.quarantine_ref("api", branch)))
                    self.assertIn(f"could not import {branch} into {self.api}", self.worker_log())
                self.assertTrue(self.lacks_the_blob())
                self.assertFixtureWouldContactTheRemote()

    # The checkout's origin/main moves while the agent works: three commits fetched at depth 1, or a force push.
    MOVES = ("depth fetch", "force push")
    # What the agent's clone links to: a credential file its sandbox denies. Its text is invented.
    CREDENTIALS = "https://tester:ghp_invented0text0for0the0test@example.invalid\n"
    LINKED_FILES = {"shallow": "shallow", "alternates": "objects/info/alternates"}

    def move_main_of(self, checkout, move):
        """Move the checkout's origin/main the way the user's own fetch would, and return its new sha."""
        if move == "depth fetch":
            for number in range(3):
                fixtures.push_upstream_commit(self.sandbox, "api", {"README.md": f"moved {number}\n"})
            self.git(checkout, "fetch", "-q", "--depth", "1", "origin")
        else:
            rewriter = self.sandbox.root / "rewriter"
            self.git(self.sandbox.root, "clone", "-q", fixtures.ssh_url("api"), str(rewriter))
            self.git(rewriter, "reset", "-q", "--hard", "HEAD~1")
            fixtures.write_files(rewriter, {"README.md": "rewritten\n"})
            fixtures.commit_all(self.sandbox, rewriter, "Rewritten")
            self.git(rewriter, "push", "-q", "--force", "origin", "HEAD:main")
            self.git(checkout, "fetch", "-q", "origin")
        return self.ref(checkout, f"{ORIGIN_REFS}main")

    def shallow_file_of(self, checkout):
        return Path(self.git(checkout, "rev-parse", "--path-format=absolute", "--git-path", "shallow")).read_bytes()

    def test_given_a_shallow_checkout_whose_main_moves_during_the_run_when_a_fix_is_staged_then_it_is_staged(self):
        for move in self.MOVES:
            with self.in_new_world(move):
                # Given a depth-1 checkout, and an agent that has made its fix
                fixtures.push_upstream_commit(self.sandbox, "api", {"README.md": "second\n"})
                self.api = shallow = self.clone_with("api", "--depth", "1")
                self.configure(shallow)
                number, branch, made = self.requested_fix()
                running, release = self.start_gated_fix(number, branch, commits=[made])

                # When origin/main moves past the clone's boundary before the fix is imported
                moved = self.move_main_of(shallow, move)
                boundary = self.shallow_file_of(shallow)
                release()
                self.finish_fix(number, running)

                # Then the fix is staged, and the run left the shallow file, origin/main and the user's fetch alone
                self.assertEqual(self.runs(), [fix_key(number)], self.worker_log())
                self.assertFixStaged(shallow, branch)
                self.assertEqual(self.shallow_file_of(shallow), boundary)
                self.assertEqual(self.ref(shallow, f"{ORIGIN_REFS}main"), moved)

    def state_files_holding(self, text):
        """The files under the state directory whose bytes hold this text. A link is not followed: the clone's own."""
        return [path for path in self.sandbox.state.rglob("*")
                if path.is_file() and not path.is_symlink() and text.encode() in path.read_bytes()]

    def test_given_a_clone_file_linked_outside_when_a_fix_is_staged_then_the_files_text_is_in_no_state_file(self):
        """R4-A46: the clone's `shallow` isn't read, and neither is any other file but the branch's ref and objects."""
        for name, path in self.LINKED_FILES.items():
            with self.in_new_world(name):
                # Given an agent that made its fix and then linked one of its clone's git files to a credential file
                credentials = self.sandbox.home / ".git-credentials"
                credentials.write_text(self.CREDENTIALS, encoding="utf-8")
                number, branch, made = self.requested_fix()
                link = {"on": fix_key(number), "path": path, "target": str(credentials)}
                if name == "alternates":
                    link["without_branch"] = branch

                # When
                self.prepare_fix(number, branch, commits=[made], code=0 if name == "shallow" else 1,
                                 STUB_CLAUDE_LINK=json.dumps(link))

                # Then a branch that is there is staged, and the log says in the loop's words that the other isn't
                self.assertEqual(self.runs(), [fix_key(number)], self.worker_log())
                if name == "shallow":
                    self.assertFixStaged(self.api, branch)
                else:
                    self.assertIsNone(self.ref(self.api, fixtures.quarantine_ref("api", branch)))
                    self.assertIn(f"could not import {branch} into {self.api}: the branch can't be read\n",
                                  self.worker_log())

                # And no file under the state directory holds the credential file's text
                self.assertEqual(self.state_files_holding("ghp_invented0text0for0the0test"), [])


class MissingBlobTests(UnusualCheckoutBase):
    """A30: the checks fetch no object that a partial checkout lacks (R3-20)."""

    BRANCH = "auto-improve/api-20261217120000"

    def setUp(self):
        super().setUp()
        self.partial_checkout_lacking_a_blob()

    def quarantine_a_fix_naming_the_blob(self):
        """Write the quarantine ref that 0.4's fetch, run in the partial checkout itself, could leave: a commit whose
        tree names a blob the checkout lacks. The review's staging fetch refuses such a fix (A25)."""
        entries = self.git(self.api, "ls-tree", f"{ORIGIN_REFS}main") + f"\n100644 blob {self.blob}\tcrafted.md\n"
        tree = subprocess.run([REAL_GIT, "-C", str(self.api), "mktree", "--missing"], input=entries,
                              env=self.sandbox.env(), capture_output=True, text=True, timeout=60,
                              check=True).stdout.strip()
        commit = self.git(self.api, "-c", "user.name=Agent", "-c", "user.email=agent@example.com", "commit-tree",
                          tree, "-p", f"{ORIGIN_REFS}main", "-m", "Agent change")
        self.git(self.api, "update-ref", fixtures.quarantine_ref("api", self.BRANCH), commit)

    def assertUncheckedAndUnfetched(self):
        self.assertFalse(self.contacts.exists(), "a check asked the remote for the missing blob")
        self.assertTrue(self.lacks_the_blob())
        self.assertIsNone(self.stored_item_of(self.BRANCH)["change"]["check"])

    def test_given_a_quarantined_fix_that_names_a_missing_blob_when_listed_then_no_remote_is_asked(self):
        # Given
        self.quarantine_a_fix_naming_the_blob()
        self.assertFalse(self.contacts.exists(), "writing the ref asked the remote")

        # When / Then each listing, which runs the checks again, asks nobody and gets no result.
        for listing in ("first", "second"):
            with self.subTest(listing):
                self.assertSucceeded(self.run_command(IMPROVE, [], env=self.without_ssh_command()))
                self.assertUncheckedAndUnfetched()

        # And the fixture would show it: a command that needs the blob fetches it over that SSH command.
        self.assertFixtureWouldContactTheRemote()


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

    def test_given_exported_git_variables_when_a_run_starts_then_the_repo_they_name_is_left_alone(self):
        for path in (*BY_HAND, AUTO, FIX):
            with self.in_new_world(path):
                # Given
                branch, name_of_run, run_command = self.agent_fixes(path)
                self.turn_timer_on()
                repo, config, variables = self.scratch()
                before = self.contents(repo, config)
                # The stub agent uses git itself, so it would follow a variable that reaches it.

                # When
                result = run_command(**variables)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(self.contents(repo, config), before)
                self.assertEqual(self.runs(), [name_of_run], self.worker_log())
                (run,) = self.sandbox.claude_runs()
                self.assertEqual([name for name in SCRATCH_VARIABLES if name in run["env"]], [])
                clone = self.the_clone()
                self.assertEqual((clone["head_sha"], clone["user_email"]),
                                 (self.ref(self.api, f"{ORIGIN_REFS}main"), "tester@example.com"))
                self.assertKeptByAFixRunOnly(path, branch)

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
        self.assertSucceeded(self.improve("ship", **environment))
        fixtures.merge_on_host(sandbox, PLUGIN)
        result = self.improve("ship", **environment)

        # Then the fix shipped and was pinned.
        self.assertSucceeded(result)
        self.assertEqual([pull_request["state"] for pull_request in sandbox.prs()], ["MERGED"])
        self.assertEqual(self.marketplace_document()["plugins"][0]["source"]["sha"],
                         fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main"))
        self.assertEqual(calls_named(sandbox.gh_calls(), "pr merge"), [])

        # And neither the submodule's remote nor the bundle was used.
        self.assertEqual((fixtures.local_refs(sandbox, host), sandbox.snapshot(host)), before)
        self.assertEqual([path.name for path in contacts if path.exists()], [])
        for checkout in (self.repo, self.marketplace):
            with self.subTest(checkout=checkout.name):
                self.assertNotIn("refs/bundles/", fixtures.local_refs(sandbox, checkout))
                self.assertFalse(fixtures.has_commit(sandbox, checkout / fixtures.SUBMODULE_PATH, moved))

        # And every fetch and push passed the flags, and nothing was pulled or cloned.
        seen = set()
        for argv in (call["argv"] for call in read_json_lines(log)):
            name = subcommand(argv)
            if name in ("fetch", "push", "pull", "clone"):
                seen.add(name)
                self.assertIn("--recurse-submodules=no" if name == "push" else "--no-recurse-submodules", argv)
            if name == "fetch":
                self.assertIn(("-c", "fetch.bundleURI="), list(zip(argv, argv[1:])))
        self.assertEqual(seen, {"fetch", "push"})


if __name__ == "__main__":
    unittest.main()
