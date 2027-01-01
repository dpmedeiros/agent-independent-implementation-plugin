"""Black-box acceptance tests for `improve ship`, reviews and the installer with any git remote and without `gh`.

The requirements are the rules H1 to H13 and the rows R4-A18 to R4-A32 of Release 4.2 in
docs/design/improvement-loop-release-4.md. The plugin repo's origin is an ssh address on a host other than github.com,
which the sandbox's ssh serves from the same local bare repository, and there is no `gh` unless a test adds it.
"""

import itertools
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import (  # noqa: E402
    PLUGIN_ROOT, REAL_GIT, SUPPORT, install_stub_git, read_json_lines, run, write_executable,
)
from test_loop_acceptance import (  # noqa: E402
    BRANCH, INSTALL, PLUGIN, InstallTestCase, calls_named, loop_branch, manifests_and_guide, manifests_with,
)
from test_loop_items_acceptance import OTHER_PLUGIN, SKILL_CHANGE  # noqa: E402
from test_loop_ship_keeps_work_acceptance import MARKETPLACE, KeepsWorkTestCase  # noqa: E402

OTHER_HOST = "ssh://git.example.invalid"
OTHER_HOST_URL = f"{OTHER_HOST}/{fixtures.OWNER}/{PLUGIN}.git"
UNPARSEABLE_URL = "https://[x/y"
PUSHED = "pushed to origin; merge it there"
PUSHED_TO_GITHUB = "pushed to origin; no gh login, so open the pull request there"
NOT_SIGNED_IN = "failed: gh isn't signed in; run gh auth login, then improve ship"
MAY_BE_ON_ORIGIN = "skipped: its branch may be on origin"
KEPT = "kept: commits after the pushed one"
NO_CHANGE_LEFT = "failed: no change is left on top of "
# N2 of Release 5: how each line about a fix ends.
RAN_ONE = "; ship ran 1 test"
COUNT_UNKNOWN = "; test count not known"
LINK_SITE = "https://git.example.invalid/acme/widget-plugin"
LINK_LIMIT = 1000
# What may stand between ship's words and the link, which the design leaves open.
AROUND_A_LINK = re.compile(r"[\s:;,()<>-]*")
NO_LOGIN = {"STUB_GH_LOGIN": "none"}
GUIDE_FIX = {fixtures.GUIDE_PATH: manifests_and_guide("1.2.4")[fixtures.GUIDE_PATH]}
ODD_NAME = "$(id);a|b"


class AnyRemoteTestCase(KeepsWorkTestCase):
    """A plugin repo whose origin is on another host, on a computer without `gh`."""

    def setUp(self):
        super().setUp()
        self.use_origin(OTHER_HOST_URL)
        (self.sandbox.bin / "gh").unlink()

    # The computer and the origin

    def use_origin(self, url):
        fixtures.git(self.sandbox, self.repo, "remote", "set-url", "origin", url)

    def install_gh(self):
        self.sandbox.install_tools(("gh",))

    def use_github(self):
        """Move the plugin's origin to github.com and sign in to gh there."""
        self.use_origin(fixtures.ssh_url(PLUGIN))
        self.install_gh()

    def origin_hook(self, name, script):
        """Install a hook on the plugin's origin. Return its path, so that a test can remove it."""
        hook = fixtures.bare_path(self.sandbox, PLUGIN) / "hooks" / name
        hook.parent.mkdir(exist_ok=True)
        write_executable(hook, script)
        return hook

    def add_mirror(self, name="widget-mirror"):
        """Another repository on the host that has the plugin's main. Return its URL."""
        mirror = fixtures.create_origin(self.sandbox, name)
        fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, PLUGIN), "push", "-q", str(mirror), "main")
        return f"{OTHER_HOST}/{fixtures.OWNER}/{name}.git"

    def push_to(self, *urls):
        """Make these the origin's push URLs."""
        for url in urls:
            fixtures.git(self.sandbox, self.repo, "remote", "set-url", "--add", "--push", "origin", url)

    def on_origin(self, branch=BRANCH, name=PLUGIN):
        return fixtures.origin_ref(self.sandbox, name, f"refs/heads/{branch}")

    # The fix

    def amend_fix(self, files):
        """Replace the fix's commit by an amended one and point its quarantine ref at that. Return the commit."""
        fixtures.git(self.sandbox, self.clone, "switch", "-q", BRANCH)
        fixtures.write_files(self.clone, files)
        fixtures.git(self.sandbox, self.clone, "add", "-A")
        fixtures.git(self.sandbox, self.clone, "commit", "-q", "--amend", "--no-edit")
        amended = fixtures.git(self.sandbox, self.clone, "rev-parse", "HEAD")
        fixtures.git(self.sandbox, self.clone, "switch", "-q", "main")
        fixtures.import_if_agent_clone(self.sandbox, self.clone, BRANCH)
        return amended

    def commit_on_fix(self, fix):
        """Make the commit that ship would push for a fix: another commit on top of it, which no ref names."""
        return fixtures.git(self.sandbox, self.repo, "commit-tree", f"{fix}^{{tree}}", "-p", fix, "-m", "Bump")

    def record_push(self, fix, pushed, pending=True):
        """Write the published.json entry that a ship on the push path leaves when it stops (H3)."""
        entry = {"repo": str(self.repo), "branch": BRANCH, "pushed_sha": pushed, "imported_sha": fix,
                 "push_only": True, **({"pending": True} if pending else {})}
        fixtures.published_file(self.sandbox).write_text(json.dumps({f"{PLUGIN}/{BRANCH}": entry}), encoding="utf-8")

    def interrupted_push(self, pending=True, arrived=False):
        """A fix whose ship stopped with this entry, once a listing had numbered it. Return the fix and the commit."""
        fix = self.prepared_branch()
        self.assertEqual(set(self.listed()), {1})
        pushed = self.commit_on_fix(fix)
        if arrived:
            fixtures.git(self.sandbox, self.repo, "push", "-q", "origin", f"{pushed}:refs/heads/{BRANCH}")
        self.record_push(fix, pushed, pending)
        return fix, pushed

    def entry(self):
        return fixtures.read_published(self.sandbox).get(f"{PLUGIN}/{BRANCH}")

    # What ship did

    def ship_logged(self, **env):
        """Ship with a git that logs its calls. Return the result and the arguments of every call."""
        log = install_stub_git(self.sandbox.bin, self.sandbox.root)
        log.unlink(missing_ok=True)
        result = self.improve("ship", **env)
        return result, [call["argv"] for call in read_json_lines(log)]

    def assertReported(self, result, line, link=None, branch=BRANCH, count=RAN_ONE):
        """Ship printed this line for the branch, with the link when there is one, and nothing else."""
        self.assertEqual(result.stderr, "")
        start = f"{PLUGIN} {branch}: {line}"
        if link is None:
            self.assertEqual(result.stdout, f"{start}{count}\n")
            return
        self.assertTrue(result.stdout.startswith(start), result.stdout)
        rest = result.stdout.removeprefix(start)
        self.assertTrue(rest.endswith(f"{count}\n"), result.stdout)
        rest = rest.removesuffix(f"{count}\n") + "\n"
        self.assertEqual((rest.count(link), rest.count("\n"), rest[-1:]), (1, 1, "\n"), result.stdout)
        self.assertRegex(rest.replace(link, ""), rf"\A{AROUND_A_LINK.pattern}\Z")

    def assertFinished(self, branch=BRANCH, number=1):
        """The item is done as pushed, and neither a ref, an entry, a local branch nor a worktree is left."""
        self.assertState(number, "done", "pushed")
        self.assertCleanedUp(branch=branch)
        self.assertEqual((self.own_entries(self.repo), self.run_directories()), ([], []))

    def assertOnlyAskedForALogin(self):
        self.assertLessEqual({tuple(call["argv"][:2]) for call in self.sandbox.gh_calls()}, {("auth", "token")})
        self.assertEqual(self.sandbox.prs(), [])

    def assertPushed(self, result, line=PUSHED, link=None, count=RAN_ONE):
        """Ship pushed the only fix, said so, finished its item and asked gh for no more than a login."""
        self.assertSucceeded(result)
        self.assertReported(result, line, link, count=count)
        self.assertIsNotNone(self.on_origin())
        self.assertFinished()
        self.assertOnlyAskedForALogin()

    def assertFailedWith(self, result, message):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(message, result.stdout)
        self.assertNotIn("Traceback", result.stdout + result.stderr)

    def assertSkipped(self, result, count=RAN_ONE):
        self.assertSucceeded(result)
        self.assertReported(result, MAY_BE_ON_ORIGIN, count=count)
        self.assertEqual(fixtures.read_published(self.sandbox), {})


class PushPathTests(AnyRemoteTestCase):
    """R4-A18, R4-A19, R4-A31 and R4-A32: where ship has no pull request to open, it pushes the branch and is done."""

    # Another host

    def test_given_another_host_when_shipped_then_the_tested_commit_is_pushed_and_the_item_is_finished(self):
        for signed_in in (False, True):
            with self.subTest(gh_signed_in=signed_in):
                # Given a fix whose tests write down what they ran on, and origins that moved on since.
                self.setUp()
                if signed_in:
                    self.install_gh()
                tested = self.sandbox.root / "tested-commit"
                fix = self.fix_whose_tests(
                    "commit = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout",
                    f"open({str(tested)!r}, 'w').write(commit)")
                upstream = fixtures.push_upstream_commit(self.sandbox, PLUGIN, {"UPSTREAM.md": "upstream\n"})
                fetched = fixtures.ref_sha(self.sandbox, self.marketplace, "refs/remotes/origin/main")
                newer = fixtures.push_upstream_commit(self.sandbox, MARKETPLACE, {"NEWER.md": "newer\n"})

                # When
                result = self.improve("ship")

                # Then the origin has the commit that was tested, on top of its main.
                self.assertPushed(result, count="; ship ran 2 tests")
                pushed = self.on_origin()
                self.assertEqual(pushed, tested.read_text(encoding="utf-8").strip())
                self.assertNotEqual(pushed, fix)
                fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, PLUGIN), "merge-base", "--is-ancestor",
                             upstream, pushed)
                manifest = json.loads(fixtures.origin_file(self.sandbox, PLUGIN, "plugin.json", pushed))
                self.assertEqual(manifest["version"], "1.2.4")
                self.assertEqual(self.origin_main_of(PLUGIN), upstream)

                # And the marketplace was neither fetched nor changed.
                self.assertEqual(fixtures.ref_sha(self.sandbox, self.marketplace, "refs/remotes/origin/main"), fetched)
                self.assertEqual(self.origin_main_of(MARKETPLACE), newer)

    def test_given_a_pushed_fix_when_listed_and_shown_then_it_is_off_the_list_and_done(self):
        # Given
        self.prepared_branch()
        self.assertPushed(self.improve("ship"))

        # When
        listed, shown = self.listed(), self.improve("show", "1")

        # Then
        self.assertEqual(listed, {})
        self.assertSucceeded(shown)
        self.assertIn(f"done: {PUSHED}", shown.stdout.splitlines()[0])

    def test_given_a_marketplace_that_cannot_take_a_pin_when_only_pushing_then_the_fix_goes_out(self):
        # Given
        (self.marketplace / "scratch.txt").write_text("draft\n", encoding="utf-8")
        self.install_gh()
        self.prepared_branch()

        # When / Then
        self.assertPushed(self.improve("ship"))

    def test_given_the_push_path_when_the_branch_arrives_then_a_pending_push_only_entry_is_there_already(self):
        # Given an origin that copies published.json when the branch arrives.
        fix = self.prepared_branch()
        copy = self.sandbox.root / "published-at-push.json"
        published = shlex.quote(str(fixtures.published_file(self.sandbox)))
        self.origin_hook("pre-receive", f"#!/bin/sh\ncat {published} > {shlex.quote(str(copy))}\n")

        # When
        result = self.improve("ship")

        # Then
        self.assertPushed(result)
        entry = json.loads(copy.read_text(encoding="utf-8"))[f"{PLUGIN}/{BRANCH}"]
        self.assertItem(entry, pending=True, push_only=True, branch=BRANCH, pushed_sha=self.on_origin(),
                        imported_sha=fix)

    def test_given_one_repo_on_github_and_one_elsewhere_when_shipped_then_each_takes_its_own_path(self):
        # Given
        self.install_gh()
        self.add_other_plugin()
        self.prepared_branch()
        on_github = self.prepare_other_branch()

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertIn(f"{PLUGIN} {BRANCH}: {PUSHED}{RAN_ONE}\n", result.stdout)
        self.assertEqual([(pr["head"], pr["state"]) for pr in self.sandbox.prs()], [(on_github, "MERGED")])
        self.assertIsNotNone(self.on_origin())
        self.assertIsNone(self.on_origin(on_github, OTHER_PLUGIN))
        self.assertEqual({(item["repo"], item["state"], item["reason"]) for item in self.items().values()},
                         {(PLUGIN, "done", "pushed"), (OTHER_PLUGIN, "done", "shipped")})

    def test_given_a_dismissal_during_the_push_when_only_pushing_then_ship_says_it_was_pushed(self):
        # Given
        self.prepared_branch()
        self.assertEqual(set(self.listed()), {1})
        self.run_after_push(self.improve_command("dismiss", "1"))

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertReported(result, PUSHED)
        self.assertIsNotNone(self.on_origin())
        self.assertCleanedUp()

    def test_given_a_dismissal_while_its_tests_run_when_only_pushing_then_nothing_is_pushed(self):
        # Given
        dismiss = self.user_command(shlex.join(self.improve_command("dismiss", "1")))
        self.fix_whose_tests(f"subprocess.run({dismiss!r}, check=True)")
        self.assertEqual(set(self.listed()), {1})

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertIn(f"{PLUGIN} {BRANCH}: skipped: dismissed while it shipped; ", result.stdout)
        self.assertEqual(self.item(1)["state"], "dismissed")
        self.assertIsNone(self.on_origin())
        self.assertEqual(fixtures.read_published(self.sandbox), {})

    def test_given_a_dismissal_during_a_second_push_when_shipped_then_ship_says_the_branch_may_be_on_origin(self):
        """R4-A90, H4: an earlier push may have arrived, so ship can't say that nothing was published."""
        for arrived in (False, True):
            with self.subTest(first_push_arrived=arrived):
                # Given a user who dismisses the item once ship, after its fetch, has turned to the recorded commit.
                self.setUp()
                _, pushed = self.interrupted_push(arrived=arrived)
                fetched, acted = (shlex.quote(str(self.sandbox.root / name)) for name in ("fetched", "dismissed"))
                dismiss = shlex.join(self.user_command(shlex.join(self.improve_command("dismiss", "1"))))
                write_executable(self.sandbox.bin / "git", f"""#!/bin/sh
case " $* " in
    *" fetch "*) : > {fetched} ;;
    *{pushed}*)
        if [ -e {fetched} ] && [ ! -e {acted} ]; then
            : > {acted}
            {dismiss} < /dev/null > /dev/null || exit 1
        fi ;;
esac
exec {shlex.quote(REAL_GIT)} "$@"
""")

                # When
                result = self.improve("ship")

                # Then
                self.assertSucceeded(result)
                self.assertEqual(self.item(1)["state"], "dismissed")
                self.assertReported(result, "skipped: dismissed while it shipped; its branch may be on origin",
                                    count=COUNT_UNKNOWN)
                self.assertEqual(self.on_origin(), pushed if arrived else None)

    # github.com without a login

    def test_given_github_without_a_login_when_shipped_then_it_is_pushed_and_a_later_login_opens_nothing(self):
        for gh in ("missing", "without a login"):
            with self.subTest(gh=gh):
                # Given
                self.setUp()
                self.use_origin(fixtures.ssh_url(PLUGIN))
                if gh != "missing":
                    self.install_gh()
                self.prepared_branch()

                # When
                result = self.improve("ship", **NO_LOGIN)

                # Then
                self.assertPushed(result, PUSHED_TO_GITHUB)
                pushed = self.on_origin()

                # And once signed in, the next ship has nothing to do.
                self.install_gh()
                later = self.improve("ship")
                self.assertSucceeded(later)
                self.assertEqual(later.stdout, "no improvements ready\n")
                self.assertOnlyAskedForALogin()
                self.assertEqual(self.on_origin(), pushed)

    def test_given_two_fixes_on_github_without_a_login_when_shipped_then_gh_is_asked_once(self):
        # Given
        self.use_github()
        second = loop_branch(PLUGIN, 1)
        self.prepared_branch()
        self.prepared_branch(second, GUIDE_FIX)

        # When
        result = self.improve("ship", **NO_LOGIN)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(sorted(result.stdout.splitlines()),
                         sorted(f"{PLUGIN} {branch}: {PUSHED_TO_GITHUB}{RAN_ONE}" for branch in (BRANCH, second)))
        self.assertEqual([call["argv"] for call in self.sandbox.gh_calls()],
                         [["auth", "token", "--hostname", "github.com"]])
        self.assertTrue(self.sandbox.gh_calls()[0]["stdout_discarded"], "ship could read what gh printed")

    # A ref that moved

    def ship_while_the_ref_moves(self):
        """Ship while the fix's ref gets another commit, just after the push arrived. Return the result and commit."""
        fix = self.prepared_branch()
        later = fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"docs/notes.md": "# Notes\n\nLater.\n"})
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, BRANCH, fix)
        self.assertEqual(set(self.listed()), {1})
        self.run_after_push([REAL_GIT, "-C", str(self.repo), "update-ref", self.ref(BRANCH), later])
        return self.improve("ship"), later

    def assertKeptAt(self, result, later):
        """The pushed line and what was kept were reported, and the item waits at the later commit."""
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"{PLUGIN} {BRANCH}: ", result.stdout)
        for words in (PUSHED, KEPT):
            self.assertIn(words, result.stdout)
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): later})
        self.assertItem(self.entry(), push_only=True, branch=BRANCH)
        self.assertFalse(self.entry().get("pending"))
        self.assertState(1, "waiting", "commit-changed")
        self.assertEqual(self.item(1)["change"]["head"], later)

    def test_given_a_ref_that_moved_during_the_push_when_shipped_then_it_is_kept_until_it_is_deleted(self):
        # When
        result, later = self.ship_while_the_ref_moves()

        # Then
        self.assertKeptAt(result, later)
        pushed = self.on_origin()
        self.assertNotEqual(pushed, later)

        # And another ship says the same, and pushes nothing.
        again, calls = self.ship_logged()
        self.assertKeptAt(again, later)
        self.assertEqual([argv for argv in calls if "push" in argv], [])

        # And once the user deleted the ref, the next ship finishes.
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)
        self.assertPushed(self.improve("ship"))
        self.assertEqual(self.on_origin(), pushed)

    # The host's link

    def host_replies(self, text):
        """Make the origin answer an accepted push with this text, which git prints as `remote:` lines."""
        reply = self.sandbox.root / "reply.txt"
        reply.write_text(text, encoding="utf-8")
        self.origin_hook("post-receive", f"#!/bin/sh\ncat > /dev/null\ncat {shlex.quote(str(reply))} >&2\n")

    def ship_with_reply(self, text):
        self.setUp()
        self.prepared_branch()
        self.host_replies(text)
        return self.improve("ship")

    def test_given_links_in_the_hosts_reply_when_pushed_then_the_first_with_the_branchs_name_is_printed_alone(self):
        # Given a padded reply: a link without the name, one with it encoded, and another.
        encoded = BRANCH.replace("/", "%2F")
        wanted = f"{LINK_SITE}/-/merge_requests/new?view=1&merge_request%5Bsource_branch%5D={encoded}"
        reply = ("\n   This repository moved. Please use its new location:   \n"
                 f"     {LINK_SITE}-renamed.git   \n\n"
                 f"   To create a merge request for {BRANCH}, visit:   \n     {wanted}   \n"
                 f"   Compare: {LINK_SITE}/compare/{BRANCH}   \n\n")

        # When
        result = self.ship_with_reply(reply)

        # Then
        self.assertPushed(result, link=wanted)

    def test_given_a_raw_control_character_in_the_link_when_pushed_then_the_link_is_printed_without_it(self):
        # Given a git that shows ship the host's raw character, which some versions of git write as `^G`.
        write_executable(self.sandbox.bin / "git", f"""#!{sys.executable} -I
import os, subprocess, sys
command = [{REAL_GIT!r}, *sys.argv[1:]]
if "push" not in command:
    os.execv(command[0], command)
result = subprocess.run(command, stderr=subprocess.PIPE)
sys.stderr.buffer.write(result.stderr.replace(b"^G", bytes([7])))
sys.exit(result.returncode)
""")
        self.prepared_branch()
        self.host_replies(f"{LINK_SITE}/new?vi\aew=1&source={BRANCH}\n")

        # When
        result = self.improve("ship")

        # Then
        self.assertPushed(result, link=f"{LINK_SITE}/new?view=1&source={BRANCH}")

    def test_given_an_encoded_control_character_in_the_link_when_pushed_then_it_stays_encoded(self):
        # Given
        link = f"{LINK_SITE}/new?title=%1B%5B31m&source={BRANCH}"

        # When / Then
        self.assertPushed(self.ship_with_reply(f"{link}\n"), link=link)

    def test_given_githubs_reply_when_pushed_without_a_login_then_its_link_is_printed(self):
        # Given
        self.use_origin(fixtures.ssh_url(PLUGIN))
        self.prepared_branch()
        link = f"https://github.com/{fixtures.OWNER}/{PLUGIN}/pull/new/{BRANCH}"
        self.host_replies(f"\nCreate a pull request for '{BRANCH}' on GitHub by visiting:\n     {link}\n\n")

        # When / Then
        self.assertPushed(self.improve("ship"), PUSHED_TO_GITHUB, link)

    def link_of_length(self, length):
        start = f"{LINK_SITE}/new?source={BRANCH}&pad="
        return start + "x" * (length - len(start))

    def test_given_a_link_of_the_longest_length_when_pushed_then_it_is_printed(self):
        link = self.link_of_length(LINK_LIMIT)
        self.assertPushed(self.ship_with_reply(f"  {link}\n"), link=link)

    def test_given_only_a_link_that_ship_refuses_when_pushed_then_the_plain_line_is_printed(self):
        refused = {
            "http": f"http://git.example.invalid/new/{BRANCH}",
            "another scheme": f"ssh://git.example.invalid/new/{BRANCH}",
            "a user": f"https://someone@git.example.invalid/new/{BRANCH}",
            "a user and password": f"https://someone:word@git.example.invalid/new/{BRANCH}",
            "too long": self.link_of_length(LINK_LIMIT + 1),
            "no branch name": f"{LINK_SITE}/new",
            "another branch's name": f"{LINK_SITE}/new/{loop_branch(PLUGIN, 1)}",
            "not at the start of a word": f"see({LINK_SITE}/new/{BRANCH})",
        }
        for label, link in refused.items():
            with self.subTest(link=label):
                # When / Then
                self.assertPushed(self.ship_with_reply(f"\n   Open a request:   \n     {link}   \n"))

    def test_given_refused_links_before_a_right_one_when_pushed_then_the_right_one_is_printed(self):
        # Given
        right = f"{LINK_SITE}/new/{BRANCH}"
        refused = (f"http://git.example.invalid/{BRANCH}", f"https://someone@git.example.invalid/{BRANCH}",
                   self.link_of_length(LINK_LIMIT + 1))

        # When / Then
        self.assertPushed(self.ship_with_reply("\n".join([*refused, right]) + "\n"), link=right)

    def test_given_a_link_that_cannot_be_parsed_when_pushed_then_the_fix_is_still_finished(self):
        # When
        result = self.ship_with_reply(f"https://[x/{BRANCH}\n")

        # Then
        self.assertSucceeded(result)
        self.assertNotIn("Traceback", result.stderr)
        self.assertFinished()

    def test_given_a_branch_that_was_there_already_when_pushed_again_then_the_plain_line_is_printed(self):
        # Given a host that would answer a push that changes something.
        _, pushed = self.interrupted_push(arrived=True)
        self.host_replies(f"{LINK_SITE}/new/{BRANCH}\n")

        # When / Then
        self.assertPushed(self.improve("ship"), count=COUNT_UNKNOWN)
        self.assertEqual(self.on_origin(), pushed)


class ShipPathTests(AnyRemoteTestCase):
    """R4-A20 and R4-A21: which path a branch takes, where its push goes, and entries that keep their path."""

    def test_given_push_urls_when_shipped_then_each_gets_the_branch(self):
        for settled in (False, True):
            for also_origin in (False, True):
                with self.subTest(second_push=settled, push_urls=1 + also_origin):
                    # Given
                    self.setUp()
                    self.push_to(*([OTHER_HOST_URL] if also_origin else []), self.add_mirror())
                    if settled:
                        self.interrupted_push()
                    else:
                        self.prepared_branch()

                    # When
                    result = self.improve("ship")

                    # Then
                    self.assertSucceeded(result)
                    self.assertReported(result, PUSHED, count=COUNT_UNKNOWN if settled else RAN_ONE)
                    self.assertFinished()
                    mirrored = self.on_origin(name="widget-mirror")
                    self.assertIsNotNone(mirrored)
                    self.assertEqual(self.on_origin(), mirrored if also_origin else None)

    def test_given_an_origin_that_is_no_url_when_shipped_then_it_fails_without_a_traceback_and_keeps_the_fix(self):
        for signed_in in (False, True):
            with self.subTest(gh_signed_in=signed_in):
                # Given
                self.setUp()
                if signed_in:
                    self.install_gh()
                fix = self.prepared_branch()
                self.use_origin(UNPARSEABLE_URL)

                # When
                result = self.improve("ship")

                # Then
                self.assertFailedWith(result, f"{PLUGIN} {BRANCH}: failed: ")
                self.assertNotIn("unexpected error", result.stdout)
                self.assertNotShipped(sha=fix)
                self.assertState(1, "waiting", "ready-to-ship")

    # An entry of the GitHub path

    def fix_with_pull_request(self):
        """A fix that an earlier ship pushed to github.com, with its pull request open."""
        self.use_origin(fixtures.ssh_url(PLUGIN))
        self.prepared_branch()
        head = fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        self.sandbox.seed_pr(BRANCH, "OPEN", head_oid=head)
        self.assertEqual(set(self.listed()), {1})
        return head

    def observed(self):
        return (self.item(1), fixtures.read_published(self.sandbox), self.quarantined(), self.on_origin(),
                self.origin_main_of(PLUGIN), self.origin_main_of(MARKETPLACE), self.sandbox.prs())

    def test_given_an_open_pull_request_when_shipped_without_a_login_then_nothing_changes_until_there_is_one(self):
        for gh in ("missing", "without a login"):
            with self.subTest(gh=gh):
                # Given
                self.setUp()
                self.fix_with_pull_request()
                if gh != "missing":
                    self.install_gh()
                before = self.observed()

                # When
                result = self.improve("ship", **NO_LOGIN)

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertReported(result, NOT_SIGNED_IN, count=COUNT_UNKNOWN)
                self.assertEqual(self.observed(), before)
                self.assertLessEqual({tuple(call["argv"][:2]) for call in self.sandbox.gh_calls()},
                                     {("auth", "token")})

                # And after a login, the pull request the user merged is settled.
                self.install_gh()
                merged = run([str(self.sandbox.bin / "gh"), "pr", "merge", self.sandbox.prs()[0]["url"], "--squash",
                              "--repo", f"{fixtures.OWNER}/{PLUGIN}"], env=self.sandbox.env(), cwd=self.repo)
                self.assertSucceeded(merged)
                self.assertSucceeded(self.improve("ship"))
                self.assertState(1, "done", "shipped")
                self.assertCleanedUp()
                self.assertEqual(self.pinned_sha(), self.origin_main_of(PLUGIN))

    def test_given_a_github_entry_without_a_login_when_shipped_then_the_marketplace_is_not_checked(self):
        # Given a marketplace checkout that can't take a pin.
        self.fix_with_pull_request()
        (self.marketplace / "scratch.txt").write_text("draft\n", encoding="utf-8")

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertReported(result, NOT_SIGNED_IN, count=COUNT_UNKNOWN)

    # An entry of the push path

    def test_given_a_pushed_entry_when_shipped_after_a_login_then_it_is_finished_without_a_pull_request(self):
        for pending in (False, True):
            with self.subTest(pending=pending):
                # Given
                self.setUp()
                _, pushed = self.interrupted_push(pending=pending, arrived=True)
                self.use_github()

                # When
                result = self.improve("ship")

                # Then: the design doesn't say which of its two lines a login that came later gives.
                self.assertSucceeded(result)
                self.assertIn(result.stdout, [f"{PLUGIN} {BRANCH}: {line}{COUNT_UNKNOWN}\n"
                                              for line in (PUSHED, PUSHED_TO_GITHUB)])
                self.assertFinished()
                self.assertOnlyAskedForALogin()
                self.assertEqual(self.on_origin(), pushed)

    def test_given_a_moved_ref_that_now_takes_the_github_path_when_shipped_then_the_marketplace_is_checked(self):
        # Given
        self.interrupted_push()
        amended = self.amend_fix({fixtures.SKILL_PATH: fixtures.SKILL_FRONTMATTER + "Prefer the short form.\n"})
        self.use_github()
        (self.marketplace / "scratch.txt").write_text("draft\n", encoding="utf-8")

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("cannot ship: ", result.stderr)
        self.assertEqual(self.quarantined(), {self.ref(BRANCH): amended})
        self.assertIsNone(self.on_origin())
        self.assertEqual(self.sandbox.prs(), [])


class PushRecoveryTests(AnyRemoteTestCase):
    """R4-A22: a push that was interrupted, unanswered or refused."""

    AMENDED = {fixtures.SKILL_PATH: fixtures.SKILL_FRONTMATTER + "Prefer the short form.\n"}

    # Ways a ship stops with its entry pending. Each leaves an origin that takes the next push.

    def killed_before_the_push_arrives(self):
        hook = self.origin_hook("pre-receive", self.kill_ship_script())
        self.assertKilled(self.killable_ship())
        hook.unlink()
        self.assertIsNone(self.on_origin())

    def killed_after_the_push_arrived(self):
        hook = self.origin_hook("post-receive", self.kill_ship_script())
        self.assertKilled(self.killable_ship())
        hook.unlink()
        self.assertIsNotNone(self.on_origin())

    def reply_lost(self):
        """The origin's receiving program dies once it has the branch, before it answers."""
        hook = self.origin_hook("reference-transaction",
                                '#!/bin/sh\nif [ "$1" = committed ]; then kill -9 "$PPID"; fi\nexit 0\n')
        self.assertFailedWith(self.improve("ship"), f"{PLUGIN} {BRANCH}: failed: ")
        hook.unlink()
        self.assertIsNotNone(self.on_origin())

    def one_of_two_urls_failed(self):
        self.push_to(OTHER_HOST_URL, self.add_mirror())
        flag = self.refuse_pushes("widget-mirror")
        self.assertFailedWith(self.improve("ship"), f"{PLUGIN} {BRANCH}: failed: ")
        flag.unlink()
        self.assertIsNotNone(self.on_origin())
        self.assertIsNone(self.on_origin(name="widget-mirror"))

    def assertPushedAgain(self, calls, sha):
        """Ship ran one push, of this commit to the branch, as its first push does and without force."""
        pushes = [argv for argv in calls if "push" in argv]
        self.assertEqual(len(pushes), 1, pushes)
        self.assertIn(f"{sha}:refs/heads/{BRANCH}", pushes[0])
        self.assertEqual([word for word in pushes[0] if word.startswith(("--force", "+")) or word == "-f"], [])
        self.assertLessEqual({"--no-follow-tags", "--recurse-submodules=no"}, set(pushes[0]))

    def test_given_a_ship_that_stopped_around_its_push_when_shipped_again_then_the_same_commit_is_pushed_once_more(
            self):
        for stop in (self.killed_before_the_push_arrives, self.killed_after_the_push_arrived, self.reply_lost,
                     self.one_of_two_urls_failed):
            with self.subTest(stop=stop.__name__):
                # Given
                self.setUp()
                fix = self.prepared_branch()
                stop()
                entry = self.entry()
                self.assertItem(entry, pending=True, push_only=True, imported_sha=fix)
                sha = entry["pushed_sha"]
                self.assertIn(self.on_origin(), (None, sha))

                # And a listing in between adds no item and doesn't speak of a pull request.
                listed = self.listed()
                self.assertEqual(set(listed), {1})
                self.assertItem(listed[1], state="waiting", reason="ready-to-ship", head=fix)

                # When
                result, calls = self.ship_logged()

                # Then
                self.assertPushed(result)
                self.assertPushedAgain(calls, sha)
                self.assertEqual(self.on_origin(), sha)
                if stop == self.one_of_two_urls_failed:
                    self.assertEqual(self.on_origin(name="widget-mirror"), sha)
                self.assertEqual(set(self.items()), {"1"})

    # Ways a ship stops after it cleared the flag. Each returns what a listing then shows.

    def stopped_after_the_flag(self):
        self.interrupted_push(pending=False, arrived=True)
        return {1: "ready-to-ship"}

    def kill_at_the_refs_deletion(self, deleted):
        """Ship until git is asked to delete the fix's ref, and die just before or just after that."""
        self.prepared_branch()
        delete = f'{shlex.quote(REAL_GIT)} "$@"' if deleted else ":"
        write_executable(self.sandbox.bin / "git", f"""#!/bin/sh
case " $* " in
    *" update-ref "*) {delete}; read -r pid < {shlex.quote(str(self.ship_pid))}; kill -9 "$pid"; exit 1 ;;
esac
exec {shlex.quote(REAL_GIT)} "$@"
""")
        self.assertKilled(self.killable_ship())
        self.sandbox.install_tools(("git",))
        self.assertEqual(self.quarantined() == {}, deleted)
        self.assertState(1, "done", "pushed")
        return {}

    def killed_before_the_ref_is_deleted(self):
        return self.kill_at_the_refs_deletion(deleted=False)

    def killed_after_the_ref_is_deleted(self):
        return self.kill_at_the_refs_deletion(deleted=True)

    def test_given_a_ship_that_stopped_after_its_push_was_recorded_when_shipped_again_then_it_only_finishes(self):
        for stop in (self.stopped_after_the_flag, self.killed_before_the_ref_is_deleted,
                     self.killed_after_the_ref_is_deleted):
            with self.subTest(stop=stop.__name__):
                # Given
                self.setUp()
                expected = stop()
                self.assertItem(self.entry(), push_only=True, pushed_sha=self.on_origin())
                self.assertFalse(self.entry().get("pending"))

                # And a listing in between adds no item.
                self.assertEqual({number: item["reason"] for number, item in self.listed().items()}, expected)
                self.assertEqual(set(self.items()), {"1"})

                # When
                result, calls = self.ship_logged()

                # Then
                self.assertPushed(result, count=COUNT_UNKNOWN if stop == self.stopped_after_the_flag else RAN_ONE)
                self.assertEqual([argv for argv in calls if {"push", "ls-remote"} & set(argv)], [])

    def test_given_a_finished_fix_when_its_ref_comes_back_at_the_same_commit_then_no_item_is_made(self):
        # Given
        fix = self.prepared_branch()
        self.assertPushed(self.improve("ship"))
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, BRANCH, fix)

        # When / Then
        self.assertEqual(self.listed(), {})
        self.assertState(1, "done", "pushed")

    def test_given_a_pending_push_and_no_state_when_listed_then_the_new_item_is_ready_to_ship(self):
        # Given
        self.interrupted_push()
        (self.sandbox.state / "state.json").unlink()

        # When
        item = self.only_listed_item()

        # Then
        self.assertItem(item, state="waiting", reason="ready-to-ship")

    def test_given_text_that_became_private_when_shipped_again_then_the_recorded_commit_is_not_pushed(self):
        # Given a push that never arrived, and a private word that the fix holds.
        self.prepared_branch(files={"docs/notes.md": "# Notes\n\nUses zorblax for storage.\n"})
        self.killed_before_the_push_arrives()
        (self.sandbox.home / "vaultdev" / "zorblax").mkdir(parents=True)

        # When
        result = self.improve("ship")

        # Then
        self.assertFailedWith(result, "blocked: privacy (private term in docs/notes.md)")  # K21 of Release 4.3.
        self.assertIsNone(self.on_origin())

    def test_given_a_default_branch_rewritten_without_a_ci_file_when_shipped_again_then_the_commit_is_not_pushed(self):
        """H4 checks the recorded commit against H8 again before the second push."""
        # Given a refused push of a fix on top of a default branch that had a CI file.
        before = self.origin_main_of(PLUGIN)
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, {".circleci/config.yml": "x: 1\n"})
        fixtures.git(self.sandbox, self.repo, "fetch", "-q", "origin")
        fixtures.git(self.sandbox, self.clone, "fetch", "-q", fixtures.ssh_url(PLUGIN),
                     "+refs/heads/main:refs/remotes/origin/main")
        self.prepared_branch()
        flag = self.refuse_pushes(PLUGIN)
        self.assertFailedWith(self.improve("ship"), f"{PLUGIN} {BRANCH}: failed: ")
        self.assertItem(self.entry(), pending=True, push_only=True)

        # And an origin that takes pushes again, whose default branch no longer has that commit.
        flag.unlink()
        fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, PLUGIN), "update-ref", "refs/heads/main", before)

        # When
        result, calls = self.ship_logged()

        # Then
        self.assertFailedWith(result, "changes CI or git configuration")
        self.assertEqual([argv for argv in calls if "push" in argv], [])
        self.assertIsNone(self.on_origin())

    # A push that is refused for good

    def refuse_the_fix(self):
        """Give the origin a rule that refuses the fix, but not an amended one, and ship twice."""
        fix = self.prepared_branch()
        self.origin_hook("pre-receive", f"""#!/bin/sh
while read -r old new ref; do
    case "$({shlex.quote(REAL_GIT)} cat-file blob "$new:{fixtures.SKILL_PATH}")" in
        *shorter*) echo "the rule refuses this" >&2; exit 1 ;;
    esac
done
""")
        recorded = []
        for _ in range(2):
            self.assertFailedWith(self.improve("ship"), "the rule refuses this")
            self.assertItem(self.entry(), pending=True, push_only=True, imported_sha=fix)
            recorded.append(self.entry()["pushed_sha"])
            self.assertState(1, "waiting", "ready-to-ship")
        self.assertEqual(recorded[0], recorded[1])
        self.assertIsNone(self.on_origin())
        return recorded[0]

    def assertNothingLeftToShip(self):
        later = self.improve("ship")
        self.assertSucceeded(later)
        self.assertEqual(later.stdout, "no improvements ready\n")
        self.assertIsNone(self.on_origin())

    def test_given_a_push_a_rule_refuses_when_the_item_is_dismissed_then_the_entry_goes(self):
        # Given
        self.refuse_the_fix()
        self.dismiss(1)

        # When / Then
        self.assertSkipped(self.improve("ship"))
        self.assertEqual(self.item(1)["state"], "dismissed")
        self.assertNothingLeftToShip()

    def test_given_a_dismissed_fix_whose_ref_git_will_not_delete_when_shipped_then_it_is_not_pushed(self):
        # Given an origin that would take the push now.
        self.interrupted_push()
        lock = self.lock_ref(BRANCH)
        self.dismiss(1)
        self.assertNotEqual(self.quarantined(), {}, "the ref was to stay")

        # When / Then
        self.assertSkipped(self.improve("ship"), count=COUNT_UNKNOWN)
        self.assertIsNone(self.on_origin())
        lock.unlink()

    def test_given_a_push_a_rule_refuses_when_the_ref_is_deleted_then_the_entry_goes_and_the_problem_starts_over(self):
        # Given
        self.refuse_the_fix()
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)

        # When / Then
        self.assertSkipped(self.improve("ship"))
        self.assertEqual(self.listed(), {})
        self.assertState(1, "done", "gone")
        self.assertNothingLeftToShip()

    def test_given_a_push_a_rule_refuses_when_the_fix_is_amended_then_the_amended_one_ships(self):
        # Given
        refused = self.refuse_the_fix()
        amended = self.amend_fix(self.AMENDED)

        # When
        result = self.improve("ship")

        # Then
        self.assertPushed(result)
        self.assertNotEqual(self.on_origin(), refused)
        self.assertEqual(fixtures.origin_blob(self.sandbox, PLUGIN, fixtures.SKILL_PATH, BRANCH),
                         self.AMENDED[fixtures.SKILL_PATH])
        self.assertEqual(self.item(1)["change"]["head"], amended)
        self.assertEqual(set(self.items()), {"1"})

    # Another commit on the origin's branch

    def meet_another_commit(self):
        """A pending push whose branch holds someone else's commit. Ship fails, also once the fix is amended. Return
        that commit."""
        self.interrupted_push()
        other = fixtures.git(self.sandbox, self.repo, "commit-tree", "refs/remotes/origin/main^{tree}", "-p",
                             "refs/remotes/origin/main", "-m", "Someone else's")
        fixtures.git(self.sandbox, self.repo, "push", "-q", "origin", f"{other}:refs/heads/{BRANCH}")
        for amend in (False, False, True, False):
            if amend:
                self.amend_fix(self.AMENDED)
            self.assertFailedWith(self.improve("ship"), f"{PLUGIN} {BRANCH}: failed: ")
            self.assertEqual(self.on_origin(), other)
            self.assertItem(self.entry(), pending=True, push_only=True)
            self.assertNotEqual(self.quarantined(), {})
        return other

    def test_given_another_commit_on_the_branch_when_it_is_deleted_there_then_the_amended_fix_ships(self):
        # Given
        self.meet_another_commit()
        fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, PLUGIN), "update-ref", "-d",
                     f"refs/heads/{BRANCH}")

        # When / Then
        self.assertPushed(self.improve("ship"))
        self.assertEqual(fixtures.origin_blob(self.sandbox, PLUGIN, fixtures.SKILL_PATH, BRANCH),
                         self.AMENDED[fixtures.SKILL_PATH])

    def test_given_another_commit_on_the_branch_when_the_item_is_dismissed_then_that_commit_stays(self):
        # Given
        other = self.meet_another_commit()
        self.dismiss(1)

        # When / Then
        self.assertSkipped(self.improve("ship"))
        self.assertEqual(self.on_origin(), other)

    def test_given_a_recorded_commit_that_only_the_origin_has_when_shipped_then_that_commit_is_pushed(self):
        """H4 settles an entry after a fetch, which brings the commit."""
        # Given
        fix = self.prepared_branch()
        self.assertEqual(set(self.listed()), {1})
        bare = fixtures.bare_path(self.sandbox, PLUGIN)
        fixtures.git(self.sandbox, bare, "fetch", "-q", str(self.repo), f"{self.ref(BRANCH)}:refs/tests/fix")
        pushed = fixtures.git(self.sandbox, bare, "commit-tree", f"{fix}^{{tree}}", "-p", fix, "-m", "Bump")
        fixtures.git(self.sandbox, bare, "update-ref", f"refs/heads/{BRANCH}", pushed)
        self.record_push(fix, pushed)
        with self.assertRaises(RuntimeError, msg="the checkout has the commit"):
            fixtures.git(self.sandbox, self.repo, "cat-file", "-e", pushed)

        # When
        result, calls = self.ship_logged()

        # Then
        self.assertPushed(result, count=COUNT_UNKNOWN)
        self.assertPushedAgain(calls, pushed)
        self.assertEqual(self.on_origin(), pushed)

    # A recorded commit that is gone

    def test_given_a_recorded_commit_that_is_gone_when_shipped_then_the_refs_tip_ships_on_todays_path(self):
        for signed_in_to_github in (False, True):
            with self.subTest(signed_in_to_github=signed_in_to_github):
                # Given
                self.setUp()
                fix = self.prepared_branch()
                self.assertEqual(set(self.listed()), {1})
                self.record_push(fix, "3" * 40)
                if signed_in_to_github:
                    self.use_github()

                # When
                result = self.improve("ship")

                # Then
                if signed_in_to_github:
                    self.assertShipped(result)
                    self.assertState(1, "done", "shipped")
                else:
                    self.assertPushed(result)
                    self.assertIn("Prefer the shorter form.", fixtures.origin_file(
                        self.sandbox, PLUGIN, fixtures.SKILL_PATH, BRANCH))


class RefusedPushTextTests(AnyRemoteTestCase):
    """H10: how much of a failed command's text ship prints, and what of a URL in it."""

    TEXT_LIMIT = 2000
    OWN_WORDS = 500  # More than ship's own words around git's text take.
    LONG_LINE = 240_000
    SECONDS = 30

    def refuse_with(self, text):
        """Make the origin refuse the fix's push with this text."""
        self.prepared_branch()
        reply = self.sandbox.root / "reply.txt"
        reply.write_text(text, encoding="utf-8")
        self.origin_hook("pre-receive", f"#!/bin/sh\ncat > /dev/null\ncat {shlex.quote(str(reply))} >&2\nexit 1\n")

    def assertShortened(self, result):
        self.assertFailedWith(result, f"{PLUGIN} {BRANCH}: failed: git push failed: ")
        self.assertLessEqual(len(result.stdout + result.stderr), self.TEXT_LIMIT + self.OWN_WORDS)

    def test_given_a_very_long_line_in_the_reply_when_a_push_is_refused_then_ship_ends_soon_and_prints_a_part(self):
        # Given
        self.refuse_with("q" * self.LONG_LINE + "\n")

        # When
        try:
            result = run(self.improve_command("ship"), env=self.sandbox.env(), cwd=self.sandbox.root,
                         timeout=self.SECONDS)
        except subprocess.TimeoutExpired:
            self.fail(f"ship took more than {self.SECONDS} seconds")

        # Then
        self.assertShortened(result)
        self.assertLessEqual(result.stdout.count("q"), self.TEXT_LIMIT)

    def test_given_a_url_across_the_limit_when_a_push_is_refused_then_no_part_of_its_user_is_printed(self):
        # Given a user part that lies across the limit, counted from the start of the text and from its end. It is long
        # enough for that whatever git writes before and after the reply.
        url = f"https://{'SECRET' * 300}@git.example.invalid/{fixtures.OWNER}/{PLUGIN}.git"
        filler = "word " * ((self.TEXT_LIMIT - len(url) // 2) // len("word "))
        for before, after in ((filler, ""), ("", filler), (filler, filler)):
            with self.subTest(before=len(before), after=len(after)):
                self.setUp()
                self.refuse_with(f"{before}{url} {after}\n")

                # When
                result = self.improve("ship")

                # Then
                self.assertShortened(result)
                self.assertNotRegex(result.stdout + result.stderr, "SECRE|ECRET")


class AlreadyOnDefaultTests(AnyRemoteTestCase):
    """R4-A23: a fix whose change the default branch already has isn't shipped as a version of its own."""

    NOTHING_LEFT = re.compile(
        rf"(?m)^{PLUGIN} {BRANCH}: {re.escape(NO_CHANGE_LEFT)}(origin/)?main; to drop it, run improve dismiss 1; ship ran no tests$")

    def start_on(self, on_github):
        """Start in a new world, on GitHub's path or the push path."""
        self.setUp()
        if on_github:
            self.use_github()

    def assertNothingLeft(self, fix):
        """Ship said that no change is left, and neither committed, pushed, recorded nor deleted anything."""
        before = self.item(1)
        result, calls = self.ship_logged()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertRegex(result.stdout, self.NOTHING_LEFT)
        self.assertEqual([argv for argv in calls if {"commit", "push"} & set(argv)], [])
        self.assertNotShipped(sha=fix)
        self.assertEqual(self.item(1), before)

    def test_given_a_fix_that_is_on_the_default_branch_when_shipped_then_it_fails_each_time_and_is_kept(self):
        upstream = {"cherry-picked": manifests_and_guide("1.2.4"), "applied without its bump": GUIDE_FIX,
                    "applied with another bump": manifests_and_guide("1.3.0")}
        for label, on_github in itertools.product(upstream, (False, True)):
            with self.subTest(upstream=label, on_github=on_github):
                # Given
                self.start_on(on_github)
                fix = self.prepared_branch(files=manifests_and_guide("1.2.4"))
                self.assertEqual(set(self.listed()), {1})
                fixtures.push_upstream_commit(self.sandbox, PLUGIN, upstream[label])

                # When / Then
                self.assertNothingLeft(fix)
                self.assertNothingLeft(fix)

    def test_given_commits_that_together_change_nothing_on_the_default_branch_when_shipped_then_it_fails(self):
        """H5 compares the files of the rebased fix with the base's, however many commits it holds."""
        text = fixtures.BASE_TEXTS[fixtures.GUIDE_PATH]
        draft, final = {fixtures.GUIDE_PATH: text + "A draft line.\n"}, {
            fixtures.GUIDE_PATH: text.replace("# Widget", "# The widget")}
        bump = fixtures.manifests(PLUGIN, "1.2.4")
        cases = {"no bump": ({}, {}), "its own bump": (bump, {}), "a bump both have": (bump, bump)}
        for (label, (own, upstream)), on_github in itertools.product(cases.items(), (False, True)):
            with self.subTest(version=label, on_github=on_github):
                # Given
                self.start_on(on_github)
                self.prepared_branch(files={**draft, **own})
                fix = fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, final)
                self.assertEqual(set(self.listed()), {1})
                fixtures.push_upstream_commit(self.sandbox, PLUGIN, {**final, **upstream})

                # When / Then
                self.assertNothingLeft(fix)

    def test_given_a_cherry_picked_fix_with_an_empty_commit_when_pushed_then_it_fails(self):
        # Given
        self.prepared_branch(files=GUIDE_FIX)
        fixtures.git(self.sandbox, self.clone, "switch", "-q", BRANCH)
        fixtures.git(self.sandbox, self.clone, "commit", "-q", "--allow-empty", "-m", "Empty")
        fix = fixtures.git(self.sandbox, self.clone, "rev-parse", "HEAD")
        fixtures.git(self.sandbox, self.clone, "switch", "-q", "main")
        fixtures.import_if_agent_clone(self.sandbox, self.clone, BRANCH)
        self.assertEqual(set(self.listed()), {1})
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, GUIDE_FIX)

        # When / Then
        self.assertNothingLeft(fix)

    def test_given_a_fix_without_a_bump_that_is_on_the_default_branch_when_shipped_then_it_fails(self):
        for on_github in (False, True):
            with self.subTest(on_github=on_github):
                # Given
                self.start_on(on_github)
                fix = self.prepared_branch(files=GUIDE_FIX)
                self.assertEqual(set(self.listed()), {1})
                fixtures.push_upstream_commit(self.sandbox, PLUGIN, GUIDE_FIX)

                # When / Then
                self.assertNothingLeft(fix)

    def test_given_a_fix_that_only_bumps_the_version_when_pushed_then_it_goes_out(self):
        # Given
        self.prepared_branch(files=manifests_with("1.2.4"))

        # When / Then
        self.assertPushed(self.improve("ship"))

    def test_given_a_fix_that_only_bumps_the_version_when_shipped_to_github_then_it_merges(self):
        # Given
        self.use_github()
        self.prepared_branch(files=manifests_with("1.2.4"))

        # When / Then
        self.assertSucceeded(self.improve("ship"))
        self.assertStates("MERGED")
        self.assertState(1, "done", "shipped")

    def test_given_a_fix_that_changes_a_description_when_pushed_then_it_goes_out(self):
        # Given
        self.prepared_branch(files=manifests_with("1.2.4", description="A clearer description"))

        # When / Then
        self.assertPushed(self.improve("ship"))
        manifest = json.loads(fixtures.origin_file(self.sandbox, PLUGIN, "plugin.json", BRANCH))
        self.assertEqual(manifest["description"], "A clearer description")

    def test_given_a_fix_that_changes_a_description_when_shipped_to_github_then_its_pull_request_opens(self):
        # Given
        self.use_github()
        self.prepared_branch(files=manifests_with("1.2.4", description="A clearer description"))

        # When / Then
        self.assertSucceeded(self.improve("ship"))
        self.assertEqual(len(self.sandbox.prs()), 1)


class DefaultBranchTests(AnyRemoteTestCase):
    """R4-A24: the base is the branch that the checkout's origin/HEAD names, whatever its name."""

    UNKNOWN_DEFAULT = f"{PLUGIN}: can't tell the default branch; run git remote set-head origin --auto"

    def bare_git(self, *arguments):
        return fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, PLUGIN), *arguments)

    def commit_upstream(self, files, ref):
        """Commit files on top of the origin's default branch and push that to a ref there. Return the commit."""
        clone = self.sandbox.root / "upstream-clones" / re.sub(r"\W", "-", ref) / PLUGIN
        fixtures.git(self.sandbox, self.sandbox.root, "clone", "-q", fixtures.ssh_url(PLUGIN), str(clone))
        fixtures.write_files(clone, files)
        sha = fixtures.commit_all(self.sandbox, clone, "Upstream change")
        fixtures.git(self.sandbox, clone, "push", "-q", "origin", f"HEAD:{ref}")
        return sha

    def rename_default_branch(self, name, others=(), keep_tracking_main=False, set_head=True):
        """Give the origin's default branch this name and one more commit, add other branches at the old commit, and
        have the user's checkout fetch it all. Return the new commit."""
        old, making = self.origin_main_of(PLUGIN), "refs/heads/in-the-making"
        tip = self.commit_upstream({"BASE.md": "base\n"}, making)
        self.bare_git("update-ref", "-d", "refs/heads/main")
        self.bare_git("update-ref", "-d", making)
        for branch, sha in {name: tip, **dict.fromkeys(others, old)}.items():
            self.bare_git("update-ref", f"refs/heads/{branch}", sha)
        self.bare_git("symbolic-ref", "HEAD", f"refs/heads/{name}")
        if not keep_tracking_main:
            fixtures.git(self.sandbox, self.repo, "update-ref", "-d", "refs/remotes/origin/main")
        fixtures.git(self.sandbox, self.repo, "fetch", "-q", "origin")
        if set_head:
            self.point_head_at(f"refs/remotes/origin/{name}")
        return tip

    def point_head_at(self, ref):
        fixtures.git(self.sandbox, self.repo, "symbolic-ref", "refs/remotes/origin/HEAD", ref)

    def keep_head_missing(self):
        """Stop every fetch in the user's checkout from creating origin/HEAD, as git 2.48 and later do by default."""
        fixtures.git(self.sandbox, self.repo, "config", "remote.origin.followRemoteHEAD", "never")

    def assertNoTrackingRef(self, name):
        self.assertIsNone(fixtures.ref_sha(self.sandbox, self.repo, f"refs/remotes/origin/{name}"))

    def prepare_on(self, tip, files):
        """A fix that an earlier review made on top of this commit of the origin."""
        self.bare_git("update-ref", "refs/tests/tip", tip)
        fixtures.git(self.sandbox, self.clone, "fetch", "-q", fixtures.ssh_url(PLUGIN),
                     "+refs/tests/tip:refs/remotes/origin/main")
        return self.prepared_branch(files=files)

    def record_contacts(self):
        """Record each time git reaches the origin. Return the record and the environment that needs it."""
        contacts, program = self.sandbox.root / "contacts", self.sandbox.root / "recording-ssh"
        script = (f"#!/bin/sh\necho contacted >> {shlex.quote(str(contacts))}\n"
                  f'exec {shlex.join([sys.executable, str(SUPPORT / "fake_ssh.py")])} "$@"\n')
        for path in (program, self.sandbox.bin / "ssh"):
            write_executable(path, script)
        for command in (program, "ssh"):
            fixtures.git(self.sandbox, self.repo, "ls-remote", "origin", extra_env={"GIT_SSH_COMMAND": str(command)})
            self.assertTrue(contacts.exists(), f"a contact through {command} isn't recorded")
            contacts.unlink()
        return contacts, {"GIT_SSH_COMMAND": str(program)}

    def clone_of_a_fix_run(self, **env):
        """Prepare a fix for a new item. Return what the agent's clone was."""
        self.prepare_fix(self.seed(), **env)
        clones = self.sandbox.claude_runs()[-1]["clones"]
        self.assertEqual([Path(path).name for path in clones], [PLUGIN], self.worker_log())
        return next(iter(clones.values()))

    def assertCloneIsAt(self, clone, tip):
        self.assertEqual((clone["refs"].get("refs/remotes/origin/main"), clone["head_sha"], clone["head_ref"]),
                         (tip, tip, None))

    def assertReviewedAndShippedOnto(self, name, tip, others=()):
        """A fix run's clone has this commit as origin/main and the other branches, the fix lists, neither reaches the
        origin, and ship puts the fix on top of what the origin's default branch is by then."""
        contacts, env = self.record_contacts()
        clone = self.clone_of_a_fix_run(**env)
        self.assertCloneIsAt(clone, tip)
        self.assertLessEqual({f"refs/remotes/origin/{branch}" for branch in others}, set(clone["refs"]))
        self.assertItem(self.only_listed_item(**env), state="waiting", reason="ready-to-ship")
        self.assertFalse(contacts.exists(), "a fix run or a listing reached the origin")

        newer = self.commit_upstream({"NEWER.md": "newer\n"}, f"refs/heads/{name}")
        self.assertPushed(self.improve("ship"))
        self.assertEqual(self.bare_git("merge-base", newer, BRANCH), newer)
        self.assertEqual(self.bare_git("rev-parse", f"refs/heads/{name}"), newer)

    def test_given_a_default_branch_of_any_name_when_reviewed_and_shipped_then_it_is_the_base(self):
        cases = {
            "trunk beside a stale origin/main": ("trunk", ("feature/x",), True),
            "trunk beside main/dev": ("trunk", ("feature/x", "main/dev"), False),
            "main/x": ("main/x", ("feature/x", "main/dev"), False),
            "a name a shell would run": (ODD_NAME, ("feature/x",), False),
        }
        for label, (name, others, stale_main) in cases.items():
            with self.subTest(default=label):
                # Given
                self.setUp()
                tip = self.rename_default_branch(name, others, keep_tracking_main=stale_main)

                # When / Then: under origin/main, the clone can't hold a branch of the origin below main/ too.
                self.assertReviewedAndShippedOnto(name, tip, ("feature/x",))

    def test_given_no_origin_head_when_reviewed_and_shipped_then_origin_main_is_the_base(self):
        # Given
        self.keep_head_missing()
        self.assertNoTrackingRef("HEAD")

        # When / Then
        self.assertReviewedAndShippedOnto("main", self.origin_main_of(PLUGIN))
        self.assertNoTrackingRef("HEAD")

    def test_given_another_default_branch_on_github_when_shipped_then_the_pull_request_is_for_it(self):
        for name in ("trunk", "main/x", ODD_NAME):
            with self.subTest(default=name):
                # Given
                self.setUp()
                self.use_github()
                tip = self.rename_default_branch(name)
                self.prepare_on(tip, SKILL_CHANGE)

                # When
                result = self.improve("ship")

                # Then
                self.assertSucceeded(result)
                creates = calls_named(self.sandbox.gh_calls(), "pr create")
                self.assertEqual(len(creates), 1, result.stdout)
                self.assertIn(f"--base={name}", creates[0]["argv"])
                self.assertStates("MERGED")
                merged = self.bare_git("rev-parse", f"refs/heads/{name}")
                self.assertEqual(self.bare_git("rev-parse", f"{merged}^"), tip)
                self.assertEqual(self.pinned_sha(), merged)
                self.assertState(1, "done", "shipped")
                self.assertNotIn("uid=", result.stdout + result.stderr)

    def test_given_another_default_branch_when_a_fix_is_shown_then_the_diff_is_against_it(self):
        # Given a default branch with a commit that the stale origin/main lacks.
        tip = self.rename_default_branch("trunk", keep_tracking_main=True)
        self.prepare_on(tip, SKILL_CHANGE)

        # When
        shown = self.improve("show", "1")

        # Then
        self.assertSucceeded(shown)
        self.assertIn("+Prefer the shorter form.", shown.stdout)
        self.assertNotIn("BASE.md", shown.stdout)

    def test_given_a_name_a_shell_would_run_when_ship_prints_it_then_it_is_printed_as_it_is(self):
        # Given a fix that the default branch already has, which ship's message says by name.
        tip = self.rename_default_branch(ODD_NAME)
        self.prepare_on(tip, GUIDE_FIX)
        self.commit_upstream(GUIDE_FIX, f"refs/heads/{ODD_NAME}")

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertRegex(result.stdout, rf"{re.escape(NO_CHANGE_LEFT)}(origin/)?{re.escape(ODD_NAME)}; to drop it, ")
        self.assertNotIn("uid=", result.stdout + result.stderr)

    # A default branch that can't be told

    def head_names_a_branch_that_is_gone(self):
        self.point_head_at("refs/remotes/origin/gone")

    def head_names_a_local_branch(self):
        fixtures.git(self.sandbox, self.repo, "branch", "x", "main")
        self.point_head_at("refs/heads/x")

    def neither_head_nor_main(self):
        self.keep_head_missing()
        self.rename_default_branch("trunk", set_head=False)
        self.assertNoTrackingRef("HEAD")
        self.assertNoTrackingRef("main")

    def test_given_a_default_branch_that_cannot_be_told_when_shipped_then_ship_says_how_to_set_it(self):
        for lose in (self.head_names_a_branch_that_is_gone, self.head_names_a_local_branch,
                     self.neither_head_nor_main):
            with self.subTest(case=lose.__name__):
                # Given
                self.setUp()
                fix = self.prepared_branch()
                lose()

                # When
                listed, result = self.improve(), self.improve("ship")

                # Then
                self.assertSucceeded(listed)
                self.assertIn(f"can't read {PLUGIN}; ", listed.stdout)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(self.UNKNOWN_DEFAULT, (result.stdout + result.stderr).splitlines())
                self.assertNotShipped(sha=fix)


class InstallAnyRemoteTests(InstallTestCase):
    """R4-A27: the installer takes any checkout that has an origin, and doesn't need gh."""

    def setUp(self):
        super().setUp()
        (self.sandbox.bin / "gh").unlink()

    def set_origin(self, checkout, url):
        fixtures.git(self.sandbox, checkout, "remote", "set-url", "origin", url)

    def test_given_no_gh_and_any_origin_when_installed_then_it_installs_and_never_names_gh(self):
        origins = {
            "ssh": lambda name: f"{OTHER_HOST}/{fixtures.OWNER}/{name}.git",
            "https": lambda name: f"https://git.example.invalid/{fixtures.OWNER}/{name}.git",
            "file": lambda name: fixtures.bare_path(self.sandbox, name).as_uri(),
            "path": lambda name: str(fixtures.bare_path(self.sandbox, name)),
            "scp": lambda name: f"git@git.example.invalid:{fixtures.OWNER}/{name}.git",
            "github.com": fixtures.ssh_url,
        }
        for label, url in origins.items():
            with self.subTest(origin=label):
                # Given
                self.setUp()
                repo, marketplace = self.create_installable_checkouts()
                self.set_origin(repo, url(PLUGIN))
                self.set_origin(marketplace, url(fixtures.MARKETPLACE_NAME))

                # When
                result = self.install(repo, marketplace)

                # Then
                self.assertSucceeded(result)
                self.assertNotRegex(result.stdout + result.stderr, r"\bgh\b")
                config = tomllib.loads((self.sandbox.state / "config.toml").read_text(encoding="utf-8"))
                self.assertEqual((config["repos"], config["marketplace"]), ([str(repo)], str(marketplace)))
                self.assertSucceeded(run([str(self.shim)], env=self.sandbox.env(), cwd=self.sandbox.root))

    def test_given_a_marketplace_without_an_origin_when_installing_then_it_is_named_and_nothing_is_written(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()
        fixtures.git(self.sandbox, marketplace, "remote", "remove", "origin")

        # When
        result = self.install(repo, marketplace)

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"not a git checkout with an origin: {marketplace}\n", result.stderr)
        self.assertNothingInstalled()

    def test_given_a_neighbor_whose_origin_is_no_url_when_discovering_then_the_others_are_found(self):
        # Given a checkout beside the plugin's, which sorts before it.
        repo, marketplace = self.create_installable_checkouts()
        neighbor = self.sandbox.root / "work" / "a-neighbor"
        fixtures.git(self.sandbox, self.sandbox.root, "init", "-q", str(neighbor))
        fixtures.git(self.sandbox, neighbor, "remote", "add", "origin", UNPARSEABLE_URL)

        # When
        result = self.run_command(INSTALL, ["--discover", "--search", str(self.sandbox.root / "work")])

        # Then
        self.assertSucceeded(result)
        found = json.loads(result.stdout)
        self.assertEqual((found["repos"], found["marketplace"]), ([str(repo)], str(marketplace)))
