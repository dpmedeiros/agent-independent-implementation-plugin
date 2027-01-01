"""Black-box acceptance tests for `improve ship` that opens a draft pull request and merges nothing.

The contract is section 1 of docs/design/improvement-loop-reduction.md: "What `improve ship` does", "A pull request
that is open", "The loop merges nothing" and "What goes".
"""

import json
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import (  # noqa: E402
    REAL_GIT, install_git_call_logger, install_stub_git, read_json_lines, write_executable,
)
from test_loop_acceptance import (  # noqa: E402
    BRANCH, IMPROVE, PLUGIN, PLUGIN_ROOT, calls_named, jira_style_key, manifests_with, without_repo_flag,
)
from test_loop_items_acceptance import SKILL_CHANGE  # noqa: E402
from test_loop_recovery_acceptance import RecoveryTestCase  # noqa: E402
from terminal import run_on_terminal  # noqa: E402

MARKETPLACE = fixtures.MARKETPLACE_NAME
PREFIX = f"{PLUGIN} {BRANCH}: "
URL = "https://github.com/example/pull/1"
MESSAGE = "Improvement loop: fix for item 1"
ONE_TEST = "; ship ran 1 test"
NOT_KNOWN = "; test count not known"
COMMITTED = "2026-12-20T10:00:00+05:30"
BUMPED = {**SKILL_CHANGE, **manifests_with("1.2.4")}
PINNED = "marketplace committed and pushed: Ship widget-plugin 1.2.4"
CLOSED_LINE = f"closed without merge; deleted its quarantine ref; the origin branch is kept{NOT_KNOWN}"
NO_GH = "failed: gh isn't installed; install it and run gh auth login, then improve ship"
NOT_SIGNED_IN = "failed: gh isn't signed in; run gh auth login, then improve ship"


def value_of(argv, name):
    if name in argv:
        return argv[argv.index(name) + 1]
    return next(word.removeprefix(f"{name}=") for word in argv if word.startswith(f"{name}="))


def changed_lines(diff):
    return [line for line in diff.splitlines() if line[:1] in "+-" and line[:3] not in ("+++", "---")]


class DraftShipTestCase(RecoveryTestCase):
    """One fix in the quarantine refs, shipped by the real command. No ship here may call `gh pr merge`."""

    def ship(self, **env):
        result = self.improve("ship", **env)
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [], result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def prepare(self, files=None, **options):
        """Put a fix in the quarantine refs. Return its commit and the name ship gives its branch for item 1."""
        sha = self.prepared_branch(files=BUMPED if files is None else files, **options)
        return sha, f"auto-improve/1-{sha[:12]}"

    def assertLine(self, result, line, code=0):
        self.assertIn(PREFIX + line, result.stdout.splitlines(), result.stdout + result.stderr)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)

    def assertLineStarts(self, result, start, code=1, end=""):
        # git's and gh's text can run over several lines, so the line's end may follow its start.
        message = f"(?ms)^{re.escape(PREFIX + start)}.*?{re.escape(end)}$"
        self.assertRegex(result.stdout, message, result.stderr)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)

    def clear(self):
        """Run `improve clear 1` as a person at a terminal who says yes."""
        command = [sys.executable, str(PLUGIN_ROOT / IMPROVE), "clear", "1"]
        return run_on_terminal(command, self.sandbox.env(), self.sandbox.root, "y\n")

    def gh(self, since=0):
        """The `gh pr` calls after the first `since` of them, without the repo flag."""
        calls = [without_repo_flag(call["argv"]) for call in self.sandbox.gh_calls() if call["argv"][0] == "pr"]
        return calls[since:]

    def commands(self, since=0):
        return [" ".join(argv[:2]) for argv in self.gh(since)]

    def origin(self, ref):
        return fixtures.origin_ref(self.sandbox, PLUGIN, ref if ref.startswith("refs/") else f"refs/heads/{ref}")

    def in_origin(self, *arguments):
        return fixtures.git(self.sandbox, fixtures.bare_path(self.sandbox, PLUGIN), *arguments)

    def branches(self):
        return sorted(self.in_origin("for-each-ref", "--format=%(refname:short)", "refs/heads").split())

    def quarantine(self):
        return fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH)

    def stored(self):
        return self.stored_items()[1]

    def standing(self):
        """What ship may change of item 1."""
        item = self.stored()
        return (item["state"], item["reason"], (item.get("pr") or {}).get("state"), item.get("delivery"))

    def assertPullRequestOpen(self, url=URL):
        item = self.stored()
        self.assertEqual((item["state"], item["reason"], item["pr"]["url"], item["pr"]["state"]),
                         ("waiting", "pull-request-open", url, "OPEN"))

    def opened(self, files=None, **options):
        """Ship one fix to an open draft pull request. Return its commit and the branch's name."""
        sha, name = self.prepare(files, **options)
        result = self.ship()
        self.assertLine(result, f"draft pull request opened: {URL}{ONE_TEST}")
        return sha, name

    def merge_on_host(self):
        return fixtures.merge_on_host(self.sandbox, PLUGIN)

    def pinned_sha(self):
        return self.marketplace_document()["plugins"][0]["source"]["sha"]


class PreparedCommitTests(DraftShipTestCase):
    """Steps 2 to 7: what reaches the origin and the pull request."""

    def test_given_a_ready_fix_when_shipped_then_gh_lists_before_one_plain_push_and_a_draft_is_opened(self):
        # Given
        sha, name = self.prepare()
        main = self.origin("main")
        pushes = self.sandbox.root / "pushes.log"
        fixtures.record_pushes(self.sandbox, PLUGIN, pushes)
        logger, log = install_git_call_logger(self.sandbox)

        # When
        result = self.ship(**logger)

        # Then
        self.assertLine(result, f"draft pull request opened: {URL}{ONE_TEST}")
        pushed = self.origin(name)
        self.assertEqual(self.branches(), sorted(["main", name]))
        self.assertEqual(pushes.read_text(encoding="utf-8").split(), [PLUGIN, f"refs/heads/{name}", pushed])
        pushes_made = [call["argv"][call["argv"].index("push"):] for call in read_json_lines(log)
                       if "push" in call["argv"]]
        self.assertEqual([argv[-2:] for argv in pushes_made], [["origin", f"{pushed}:refs/heads/{name}"]])
        self.assertFalse([word for word in pushes_made[0] if word.startswith(("-f", "--force", "+"))])

        self.assertEqual(self.commands(), ["pr list", "pr create"])
        listed, created = self.gh()
        self.assertEqual(value_of(listed, "--head"), name)
        calls = {" ".join(call["argv"][:2]): call for call in self.sandbox.gh_calls()}
        self.assertEqual((calls["pr list"]["head_on_origin"], calls["pr create"]["head_on_origin"]), (False, True))
        self.assertIn("--draft", created)
        self.assertEqual((value_of(created, "--head"), value_of(created, "--base"), value_of(created, "--title")),
                         (name, "main", MESSAGE))
        self.assertEqual([line for line in value_of(created, "--body").split("\n") if line],
                         ["```", "Improve the guidance", "```",
                          "Tests: ship ran 1 in the improvement loop's sandbox, and none failed."])

        self.assertEqual(self.in_origin("log", "-1", "--format=%P%n%B", pushed).split("\n"), [main, MESSAGE])
        self.assertEqual(self.origin("main"), main)
        self.assertPullRequestOpen()
        self.assertEqual(self.quarantine(), sha)
        self.assertFalse((self.sandbox.state / "published.json").exists())

    def test_given_a_moved_default_branch_and_a_hostile_message_when_shipped_then_only_the_body_quotes_it(self):
        # Given a fix whose message holds what would act on the host, and a default branch that moved since.
        message = ("Fix `x` for @someone [skip ci]\n\ncloses #3\n\n````\nfenced\n````")
        self.prepare(message=message, extra_env={"GIT_COMMITTER_DATE": COMMITTED})
        moved = fixtures.push_upstream_commit(self.sandbox, PLUGIN, {"UPSTREAM.md": "upstream\n"})

        # When
        result = self.ship()

        # Then the commit sits on the new main with the fixed message and the fix's last committer time.
        self.assertLine(result, f"draft pull request opened: {URL}{ONE_TEST}")
        pushed = self.sandbox.prs()[0]["headRefOid"]
        self.assertEqual(self.in_origin("log", "-1", "--format=%P%n%aI%n%cI%n%an <%ae>%n%cn <%ce>%n%B", pushed),
                         "\n".join([moved, COMMITTED, COMMITTED] + ["Loop Tester <tester@example.com>"] * 2
                                   + [MESSAGE]))
        created = self.gh()[-1]
        self.assertEqual(value_of(created, "--title"), MESSAGE)
        lines = value_of(created, "--body").split("\n")
        self.assertEqual(lines[0], "`````")
        closing = lines.index("`````", 1)
        self.assertEqual("\n".join(lines[1:closing]).rstrip(), message)
        self.assertEqual([line for line in lines[closing + 1:] if line],
                         ["Tests: ship ran 1 in the improvement loop's sandbox, and none failed."])

    def assertOneCommitOfTheNetChange(self, paths):
        """`improve show` prints the net change, and ship pushes it as one commit on main."""
        shown = self.improve("show", "1").stdout.split("\ndiff:\n", 1)[1]
        result = self.ship()
        self.assertLine(result, f"draft pull request opened: {URL}{ONE_TEST}")
        pushed = self.sandbox.prs()[0]["headRefOid"]
        self.assertEqual(self.in_origin("rev-list", "--parents", f"main..{pushed}").split(),
                         [pushed, self.origin("main")])
        self.assertEqual(self.in_origin("diff", "--name-only", "main", pushed).split(), sorted(paths))
        diff = self.in_origin("diff", "--no-color", "--text", "main", pushed)
        self.assertEqual(changed_lines(diff), changed_lines(shown))

    def test_given_a_fix_of_several_commits_when_shipped_then_one_commit_holds_the_net_change(self):
        self.prepare()
        fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"docs/notes.md": "# About notes\nDraft.\n"})
        fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"docs/notes.md": "# About notes\nFinal.\n"})
        self.assertOneCommitOfTheNetChange([*BUMPED, "docs/notes.md"])

    def test_given_a_fix_with_a_merge_commit_that_adds_content_when_shipped_then_it_is_one_shown_commit(self):
        # Given a merge commit that holds a line of its own.
        self.prepare()
        git = lambda *arguments: fixtures.git(self.sandbox, self.clone, *arguments)  # noqa: E731
        git("switch", "-q", "-c", "side", "origin/main")
        fixtures.write_files(self.clone, {"docs/other.md": "# About other\nFrom the side.\n"})
        fixtures.commit_all(self.sandbox, self.clone, "Side")
        git("switch", "-q", BRANCH)
        git("merge", "-q", "--no-ff", "--no-commit", "side")
        fixtures.write_files(self.clone, {"docs/second.md": "# About second\nAdded by the merge.\n"})
        fixtures.commit_all(self.sandbox, self.clone, "Merge side")
        git("switch", "-q", "main")
        fixtures.import_if_agent_clone(self.sandbox, self.clone, BRANCH)
        self.assertOneCommitOfTheNetChange([*BUMPED, "docs/other.md", "docs/second.md"])

    def test_given_a_fix_that_repeats_and_reverts_a_commit_on_the_base_when_shipped_then_the_base_keeps_it(self):
        # Given main gained a line, and the fix adds the same line and takes it back beside its own change.
        added = {"docs/notes.md": "# About notes\nUpstream.\n"}
        self.prepare()
        fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, added, "Upstream change")
        fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"docs/notes.md": "# About notes\n"}, "Revert")
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, added)
        fixtures.git(self.sandbox, self.repo, "fetch", "-q", "origin")
        self.assertOneCommitOfTheNetChange(BUMPED)

    def test_given_a_change_to_a_protected_path_when_shipped_then_the_body_says_so_without_the_path(self):
        # Given a fix that today waits for a manual merge, and lists as ready like any other.
        self.prepare({**manifests_with("1.2.4"), "hooks/guard.py": "print('x')\n"})
        self.assertItem(self.only_listed_item(), state="waiting", reason="ready-to-ship")

        # When
        result = self.ship()

        # Then
        self.assertLine(result, f"draft pull request opened: {URL}{ONE_TEST}")
        body = value_of(self.gh()[-1], "--body")
        self.assertEqual([line for line in body.split("```\n")[-1].split("\n") if line],
                         ["Tests: ship ran 1 in the improvement loop's sandbox, and none failed.",
                          "Changes a protected path."])
        self.assertNotIn("guard.py", body)

    def test_given_a_body_read_past_the_output_limit_when_shipped_then_nothing_is_published(self):
        # Given a git whose read of the commit message prints more than a command may, 64 MiB.
        sha, _ = self.prepare()
        log = install_stub_git(self.sandbox.bin, self.sandbox.root,
                               {"words": ["--format=%B%x00"], "stderr_bytes": 64 * 1024 * 1024 + 1})

        # When
        result = self.ship()

        # Then
        self.assertLineStarts(result, "failed: ")
        self.assertEqual([call["argv"] for call in read_json_lines(log) if "push" in call["argv"]], [])
        self.assertEqual(self.branches(), ["main"])
        self.assertNotIn("pr create", self.commands())
        self.assertEqual(self.quarantine(), sha)

    def test_given_a_long_message_of_backticks_when_shipped_then_the_body_fits_and_its_fence_holds(self):
        # Given
        self.prepare(message="`" * 60_000)

        # When
        result = self.ship()

        # Then the body is under GitHub's limit, and no run of backticks inside the block can end it.
        self.assertLine(result, f"draft pull request opened: {URL}{ONE_TEST}")
        body = value_of(self.gh()[-1], "--body")
        self.assertLess(len(body), 65_536)
        lines = body.split("\n")
        fence = lines[0]
        self.assertRegex(fence, r"\A`{3,}\Z")
        inside = "\n".join(lines[1:lines.index(fence, 1)])
        self.assertTrue(inside, "the block holds none of the message")
        self.assertGreater(len(fence), max(map(len, re.findall("`+", inside)), default=0))

    def test_given_commit_signing_when_shipped_then_the_pushed_commit_is_signed_or_nothing_is_pushed(self):
        _, name = self.prepare()
        program = self.sandbox.root / "signing-program"
        for setting, value in (("gpg.program", str(program)), ("commit.gpgSign", "true")):
            fixtures.git(self.sandbox, self.repo, "config", setting, value)

        # When signing fails
        write_executable(program, "#!/bin/sh\necho 'no secret key' >&2\nexit 1\n")
        result = self.ship()

        # Then
        self.assertLineStarts(result, "failed: could not make the commit to push: ")
        self.assertEqual(self.branches(), ["main"])
        self.assertNotIn("pr create", self.commands())

        # And when it works
        write_executable(program, "#!/bin/sh\ncat > /dev/null\n"
                         "printf '%s\\n' '[GNUPG:] SIG_CREATED ' >&2\n"
                         "printf '%s\\n' '-----BEGIN PGP SIGNATURE-----' '' stub '-----END PGP SIGNATURE-----'\n")
        self.assertLine(self.ship(), f"draft pull request opened: {URL}{ONE_TEST}")
        self.assertIn("gpgsig ", self.in_origin("cat-file", "commit", self.origin(name)))

    def test_given_private_text_in_a_later_commits_message_when_shipped_then_nothing_leaves_the_machine(self):
        self.prepare()
        fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"docs/notes.md": "# About notes\nMore.\n"},
                                   f"See {jira_style_key()}")

        result = self.ship()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual((self.branches(), self.commands()), (["main"], []))


class PushAndCreateTests(DraftShipTestCase):
    """Steps 3, 6 and 7: what fails, and what the next ship does."""

    def assertStillReady(self, sha):
        self.assertEqual(self.standing(), ("waiting", "ready-to-ship", None, None))
        self.assertEqual(self.quarantine(), sha)

    def test_given_gh_cannot_list_when_shipped_then_nothing_is_pushed(self):
        sha, _ = self.prepare()

        result = self.ship(STUB_GH_LOGIN="expired")

        self.assertLineStarts(result, "failed: gh pr list failed: HTTP 401: Bad credentials")
        self.assertEqual((self.branches(), self.commands()), (["main"], ["pr list"]))
        self.assertStillReady(sha)

    def test_given_create_failed_after_the_push_when_shipped_again_then_it_opens_without_a_new_push(self):
        # Given
        sha, name = self.prepare({**SKILL_CHANGE})
        pushes = self.sandbox.root / "pushes.log"
        fixtures.record_pushes(self.sandbox, PLUGIN, pushes)
        result = self.ship(STUB_GH_FAIL_ON="pr create")
        self.assertLine(result, f"failed: pushed to origin as {name}, but gh pr create failed: "
                        f"pr create failed for the test{ONE_TEST}", code=1)
        self.assertEqual(self.commands(), ["pr list", "pr create"])
        self.assertStillReady(sha)
        pushed = self.origin(name)
        time.sleep(1.1)  # A commit that took the clock's time would now differ.

        # When
        result = self.ship()

        # Then
        self.assertLine(result, f"draft pull request opened: {URL}{ONE_TEST}")
        self.assertEqual(pushes.read_text(encoding="utf-8").split(), [PLUGIN, f"refs/heads/{name}", pushed])
        self.assertPullRequestOpen()

    def test_given_the_default_branch_moved_after_a_failed_create_then_the_branch_must_be_deleted_first(self):
        # Given
        sha, name = self.prepare()
        self.ship(STUB_GH_FAIL_ON="pr create")
        pushed = self.origin(name)
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, {"UPSTREAM.md": "upstream\n"})

        # When
        result = self.ship()

        # Then
        self.assertLineStarts(result, f"failed: origin already has {name}; delete that branch there, then run "
                              "improve ship; git push failed: ")
        self.assertEqual(self.origin(name), pushed)
        self.assertStillReady(sha)

        # And when
        self.in_origin("update-ref", "-d", f"refs/heads/{name}")
        self.assertLine(self.ship(), f"draft pull request opened: {URL}{ONE_TEST}")

    def test_given_another_commit_under_the_name_when_shipped_then_it_stays_and_no_pull_request_opens(self):
        sha, name = self.prepare()
        tree = self.in_origin("rev-parse", "main^{tree}")
        other = self.in_origin("commit-tree", tree, "-m", "Someone else's")
        self.in_origin("update-ref", f"refs/heads/{name}", other)

        result = self.ship()

        self.assertLineStarts(result, f"failed: origin already has {name}; delete that branch there, then run "
                              "improve ship; git push failed: ")
        self.assertEqual((self.origin(name), self.commands()), (other, ["pr list"]))
        self.assertStillReady(sha)

    def test_given_an_origin_that_refuses_the_push_when_shipped_then_the_push_failure_is_said(self):
        sha, _ = self.prepare()
        flag = self.sandbox.root / "refuse"
        flag.touch()
        fixtures.reject_pushes_while(self.sandbox, PLUGIN, flag)

        result = self.ship()

        self.assertLineStarts(result, "failed: git push failed: ")
        self.assertEqual(self.commands(), ["pr list"])
        self.assertStillReady(sha)

    def test_given_a_host_that_refuses_drafts_when_shipped_then_it_opens_a_ready_pull_request(self):
        self.prepare()

        result = self.ship(STUB_GH_NO_DRAFT="1")

        self.assertLine(result, f"pull request opened: {URL}; GitHub refused a draft{ONE_TEST}")
        _, first, second = self.gh()
        self.assertEqual([word for word in first if word != "--draft"], second)
        self.assertPullRequestOpen()

    def test_given_an_unrecorded_pull_request_of_the_branch_when_shipped_then_it_is_recorded_and_not_prepared(self):
        # Given an earlier ship that stopped before it recorded the newer of two pull requests.
        _, name = self.prepare()
        self.ship(STUB_GH_FAIL_ON="pr create")
        pushed = self.origin(name)
        self.sandbox.seed_pr(name, "CLOSED", head_oid=pushed)
        self.sandbox.seed_pr(name, "OPEN", head_oid=pushed)
        url = "https://github.com/example/pull/2"
        before = len(self.gh())
        logger, log = install_git_call_logger(self.sandbox)

        # When
        result = self.ship(**logger)

        # Then
        self.assertLineStarts(result, f"pull request open: {url}", code=0)
        self.assertNotIn("pr create", self.commands(before))
        self.assertFalse([call["argv"] for call in read_json_lines(log) if {"push", "worktree"} & set(call["argv"])])
        self.assertEqual(self.origin(name), pushed)
        self.assertPullRequestOpen(url)


class DismissalTests(DraftShipTestCase):
    """Steps 1 and 5."""

    def test_given_a_dismissed_item_when_shipped_then_nothing_is_asked_or_pushed(self):
        self.prepare()
        self.only_listed_item()
        self.dismiss(1)

        result = self.ship()

        self.assertEqual((result.returncode, result.stdout.strip()), (0, "no improvements ready"))
        self.assertEqual((self.branches(), self.commands()), (["main"], []))

    def test_given_a_dismissal_during_the_tests_when_shipped_then_nothing_is_published(self):
        # Given a fix whose own test dismisses its item, as the user could while the tests run.
        dismiss = self.improve_command("dismiss", "1")
        self.prepare({**BUMPED, "tests/test_acts.py": (
            "import subprocess\nimport unittest\n\n\nclass Acts(unittest.TestCase):\n    def test_acts(self):\n"
            f"        subprocess.run({dismiss!r}, env={self.sandbox.env()!r}, check=True)\n")})

        result = self.ship()

        self.assertLine(result, "skipped: dismissed while it shipped; nothing was published; ship ran 2 tests")
        self.assertEqual((self.branches(), self.commands()), (["main"], ["pr list"]))

    def test_given_a_dismissal_after_the_push_when_shipped_then_the_pull_request_still_opens(self):
        self.prepare()
        self.run_after_push(self.improve_command("dismiss", "1"))

        result = self.ship()

        self.assertLine(result, f"draft pull request opened: {URL}{ONE_TEST}")
        item = self.stored()
        self.assertEqual((item["state"], item["pr"]["url"], item["pr"]["state"]), ("dismissed", URL, "OPEN"))


class PushPathTests(DraftShipTestCase):
    """Step 7 on the push path."""

    def assertPushedAndDone(self, result, name, line):
        self.assertLine(result, line + ONE_TEST)
        self.assertIsNotNone(self.origin(name))
        self.assertEqual(self.commands(), [])
        self.assertEqual(self.standing()[:2], ("done", "pushed"))
        self.assertIsNone(self.quarantine())
        self.assertFalse((self.sandbox.state / "published.json").exists())

    def test_given_a_ref_that_moved_during_the_push_when_shipped_then_it_is_kept_and_the_line_says_failed(self):
        # Given a fix whose ref gets another commit just after the push arrives.
        sha, name = self.prepare()
        later = fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"docs/notes.md": "# About notes\nMore.\n"})
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, BRANCH, sha)
        self.assertEqual(self.only_listed_item()["reason"], "ready-to-ship")
        self.run_after_push([REAL_GIT, "-C", str(self.repo), "update-ref", self.ref(BRANCH), later])

        # When
        result = self.ship(STUB_GH_LOGIN="none")

        # Then
        self.assertLineStarts(result, "failed")
        self.assertIsNotNone(self.origin(name))
        self.assertEqual(self.quarantine(), later)

    def test_given_no_gh_login_when_shipped_then_the_line_names_the_branch(self):
        _, name = self.prepare()

        result = self.ship(STUB_GH_LOGIN="none")

        self.assertPushedAndDone(result, name, f"pushed to origin as {name}; no gh login, so open the pull request "
                                 "there")

    def test_given_no_gh_when_shipped_then_the_line_names_the_branch(self):
        _, name = self.prepare()

        result = self.ship(PATH=str(self.tools_without_gh()))

        self.assertPushedAndDone(result, name, f"pushed to origin as {name}; no gh login, so open the pull request "
                                 "there")

    def tools_without_gh(self):
        return self.sandbox.install_tools(("git", "python3", "jq", "claude"), self.sandbox.root / "bin-without-gh")

    def test_given_an_origin_off_github_when_shipped_then_the_user_merges_there(self):
        _, name = self.prepare()
        fixtures.git(self.sandbox, self.repo, "remote", "set-url", "origin",
                     str(fixtures.bare_path(self.sandbox, PLUGIN)))

        result = self.ship()

        self.assertPushedAndDone(result, name, f"pushed to origin as {name}; merge it there")


class OpenPullRequestTests(DraftShipTestCase):
    """"A pull request that is open": one `gh pr view` for each unsettled item."""

    def assertViewedOnly(self, since, url=URL):
        calls = self.gh(since)
        self.assertEqual(calls, [["pr", "view", url, "--json", "state,mergeCommit,headRefName"]])

    def assertDeliveredAndDone(self, name, commit):
        self.assertEqual(self.standing()[:3], ("done", "shipped", "MERGED"))
        self.assertEqual((self.stored()["delivery"]["pinned"], self.pinned_sha()), (True, commit))
        self.assertIsNone(self.origin(name))
        self.assertIsNone(self.quarantine())

    def test_given_an_open_pull_request_when_shipped_again_then_it_is_only_read_and_the_item_is_kept(self):
        # Given a fix whose ref then moved.
        _, name = self.opened()
        fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"docs/notes.md": "# About notes\nMore.\n"})
        tip, pushed, before = self.quarantine(), self.origin(name), len(self.gh())

        # When
        result = self.ship()

        # Then
        self.assertLine(result, f"pull request open: {URL}{NOT_KNOWN}")
        self.assertViewedOnly(before)
        self.assertEqual((self.origin(name), self.quarantine()), (pushed, tip))
        self.assertPullRequestOpen()

        # And `improve clear` keeps it.
        kept = self.clear()
        self.assertIn("it has an open pull request", kept.stdout + kept.stderr)
        self.assertPullRequestOpen()

    def test_given_a_merged_pull_request_when_shipped_then_it_is_pinned_and_both_branches_go(self):
        _, name = self.opened()
        commit = self.merge_on_host()
        before = len(self.gh())

        result = self.ship()

        self.assertLine(result, f"merged {URL}; {PINNED}{NOT_KNOWN}")
        self.assertViewedOnly(before)
        self.assertDeliveredAndDone(name, commit)

    def test_given_no_marketplace_and_a_branch_the_host_deleted_when_merged_then_the_item_is_done(self):
        _, name = self.opened()
        commit = self.merge_on_host()
        self.in_origin("update-ref", "-d", f"refs/heads/{name}")
        self.sandbox.write_config([self.repo], None)

        result = self.ship()

        left = (f"; if a marketplace lists it, its owner has to point the entry at {commit[:12]}; if Claude Code "
                f"loads it from {self.repo}, run git -C {self.repo} pull --ff-only")
        self.assertLineStarts(result, f"merged {URL}; no marketplace configured{left}; could not delete the origin "
                              "branch: ", code=0, end=NOT_KNOWN)
        self.assertEqual(self.standing()[:2], ("done", "shipped"))
        self.assertIsNone(self.quarantine())

    def test_given_a_pin_that_fails_when_shipped_again_then_the_next_ship_pins(self):
        # Given
        _, name = self.opened()
        commit = self.merge_on_host()
        flag = self.sandbox.root / "refuse"
        flag.touch()
        fixtures.reject_pushes_while(self.sandbox, MARKETPLACE, flag)

        # When
        result = self.ship()

        # Then
        self.assertLineStarts(result, f"failed: merged; marketplace bump failed (sha {commit}): ", end=NOT_KNOWN)
        self.assertEqual((self.standing()[:2], self.stored()["delivery"]["pinned"]),
                         (("merged", "marketplace-not-updated"), False))
        self.assertIsNotNone(self.quarantine())
        kept = self.clear()
        self.assertIn("the marketplace isn't updated for its merge yet", kept.stdout + kept.stderr)

        # And when
        flag.unlink()
        self.assertLine(self.ship(), f"merged {URL}; {PINNED}{NOT_KNOWN}")
        self.assertDeliveredAndDone(name, commit)

    def test_given_a_closed_pull_request_when_shipped_then_the_item_is_open_and_the_origin_branch_stays(self):
        # Given a quarantine ref that git refuses to delete at first.
        _, name = self.opened()
        self.sandbox.settle_pr(URL, "CLOSED")
        lock = self.lock_ref(BRANCH)

        # When
        result = self.ship()

        # Then
        self.assertLineStarts(result, "failed: ")
        self.assertPullRequestOpen()

        # And when
        lock.unlink()
        before = len(self.gh())
        self.assertLine(self.ship(), CLOSED_LINE)
        self.assertViewedOnly(before)
        item = self.stored()
        self.assertEqual((item["state"], item.get("change"), item["pr"]["state"]), ("open", None, "CLOSED"))
        self.assertIsNone(self.quarantine())
        self.assertIsNotNone(self.origin(name))

    def test_given_a_dismissed_item_with_an_open_pull_request_when_it_merges_then_it_is_pinned_and_stays(self):
        _, name = self.opened()
        self.dismiss(1)
        self.assertLine(self.ship(), f"pull request open: {URL}{NOT_KNOWN}")
        commit = self.merge_on_host()

        result = self.ship()

        self.assertLine(result, f"merged {URL}; {PINNED}{NOT_KNOWN}")
        self.assertEqual((self.stored()["state"], self.stored()["pr"]["state"], self.stored()["delivery"]["pinned"]),
                         ("dismissed", "MERGED", True))
        self.assertEqual(self.pinned_sha(), commit)
        self.assertIsNone(self.origin(name))

    def test_given_a_dismissed_item_whose_pull_request_closed_when_shipped_then_it_stays_and_can_be_cleared(self):
        self.opened()
        self.dismiss(1)
        self.sandbox.settle_pr(URL, "CLOSED")

        result = self.ship()

        self.assertLine(result, CLOSED_LINE)
        self.assertEqual((self.stored()["state"], self.stored()["pr"]["state"]), ("dismissed", "CLOSED"))
        self.assertSucceeded(self.clear())
        self.assertEqual(self.stored_items(), {})

    def test_given_an_answer_or_a_gh_that_cannot_be_used_when_shipped_then_the_line_says_so_and_nothing_changes(self):
        # Given
        _, name = self.opened()
        before, tip, pushed = self.standing(), self.quarantine(), self.origin(name)
        without_gh = self.sandbox.install_tools(("git", "python3", "jq", "claude"), self.sandbox.root / "no-gh")
        cases = (
            ("another state", {}, {"state": "LOCKED"}, f"failed: pull request {URL} is in an unexpected state: LOCKED"),
            ("no merge commit", {}, {"state": "MERGED"},
             "failed: merged, but gh reported no merge commit; run improve ship again"),
            ("not JSON", {"STUB_GH_VIEW_OUTPUT": "<html>"}, {}, "failed: gh pr view printed unreadable JSON: "),
            ("read fails", {"STUB_GH_LOGIN": "expired"}, {}, "failed: gh pr view failed: HTTP 401: Bad credentials"),
            ("no login", {"STUB_GH_LOGIN": "none"}, {}, NOT_SIGNED_IN),
            ("no gh", {"PATH": str(without_gh)}, {}, NO_GH),
        )
        for case, env, answer, line in cases:
            with self.subTest(case):
                self.sandbox.settle_pr(URL, answer.get("state", "OPEN"))
                # When
                result = self.ship(**env)
                # Then
                self.assertLineStarts(result, line, end=NOT_KNOWN)
                self.assertEqual((self.standing(), self.quarantine(), self.origin(name)), (before, tip, pushed))

    def test_given_a_broken_marketplace_when_shipped_then_opening_works_and_settling_stops(self):
        self.prepare()
        self.sandbox.write_config([self.repo], self.sandbox.root / "missing")
        self.assertLine(self.ship(), f"draft pull request opened: {URL}{ONE_TEST}")

        result = self.ship()

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("cannot ship: ", result.stderr)


class ExistingInstallTests(DraftShipTestCase):
    def publish(self, text):
        self.sandbox.state.mkdir(parents=True, exist_ok=True)
        path = self.sandbox.state / "published.json"
        path.write_text(text, encoding="utf-8")
        return path

    def assertRefused(self, text, message):
        self.prepare()
        path = self.publish(text)

        result = self.ship()

        self.assertEqual((result.returncode, result.stderr.strip()), (1, message))
        self.assertEqual((self.branches(), self.commands()), (["main"], []))
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_given_published_entries_when_shipped_then_ship_refuses(self):
        self.assertRefused(json.dumps({f"{PLUGIN}/{BRANCH}": {"branch": BRANCH}}),
                           "cannot ship: published.json holds branches an earlier version pushed; finish them on the "
                           "host, then delete the file")

    def test_given_published_json_that_does_not_parse_when_shipped_then_ship_refuses(self):
        self.assertRefused("{", f"cannot ship: {self.sandbox.state / 'published.json'} does not parse; fix or move it "
                           "away")

    def test_given_published_json_that_is_not_an_object_when_shipped_then_ship_refuses(self):
        self.assertRefused("[]", f"cannot ship: {self.sandbox.state / 'published.json'} does not parse; fix or move "
                           "it away")

    def test_given_published_json_without_entries_when_shipped_then_it_ships_and_the_file_stays(self):
        self.prepare()
        path = self.publish("{}")

        result = self.ship()

        self.assertLine(result, f"draft pull request opened: {URL}{ONE_TEST}")
        self.assertEqual(path.read_text(encoding="utf-8"), "{}")

    def test_given_a_moved_quarantine_ref_when_loaded_then_the_item_is_ready_at_the_new_commit(self):
        self.prepare()
        self.only_listed_item()
        tip = fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"docs/notes.md": "# About notes\nMore.\n"})

        self.assertItem(self.only_listed_item(), state="waiting", reason="ready-to-ship", head=tip)

    def test_given_items_stored_with_a_manual_merge_reason_when_loaded_then_they_are_ready_to_ship(self):
        self.prepare()
        self.only_listed_item()
        path = self.sandbox.state / "state.json"
        for reason in ("protected-path", "outside-allowlist"):
            with self.subTest(reason):
                document = json.loads(path.read_text(encoding="utf-8"))
                item = document["items"]["1"]
                item["reason"] = reason
                item["change"]["check"]["rules"] = 5  # CHECK_RULES of 0.17.5.
                path.write_text(json.dumps(document), encoding="utf-8")

                self.assertItem(self.only_listed_item(), state="waiting", reason="ready-to-ship")
