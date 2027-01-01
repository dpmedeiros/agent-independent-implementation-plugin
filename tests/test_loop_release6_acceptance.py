"""Black-box acceptance tests for Release 6: the plugin upgrade after a merge, the merge no marketplace entry delivers,
marketplace changes, and cloning at install.

The contract is docs/design/improvement-loop-release-6.md; A1 to A9 and B1 to B5 are the rows of its "Tests" table.
Each "decision for the maintainer" is taken as recommended.
"""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shlex
import sys
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import (  # noqa: E402
    PLUGIN_ROOT, REAL_GIT, install_git_call_logger, read_json_lines, run, write_executable,
)
import timer_fixtures as timers  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, IMPROVE, INSTALL, PLUGIN, InstallTestCase, ImproveTestCase, assistant_line, jira_style_key, loop_branch,
    manifests_with, record_install_time, session_id, transcript_path, user_line, wait_until,
)
from test_loop_items_acceptance import OTHER_PLUGIN  # noqa: E402
from test_loop_setting_instruction_acceptance import FixAndShipTestCase  # noqa: E402
from test_loop_ship_draft_acceptance import (  # noqa: E402
    BUMPED, CLOSED_LINE, MARKETPLACE, NOT_KNOWN, ONE_TEST, PINNED, PREFIX, URL, DraftShipTestCase,
)

ID = f"{PLUGIN}@{MARKETPLACE}"
CATALOG = ".claude-plugin/marketplace.json"
PLUGIN_MANIFEST = ".claude-plugin/plugin.json"
REFRESH = ["plugin", "marketplace", "update", "--json", "--", MARKETPLACE]
RESTART = "restart Claude Code sessions to use it"
NOT_INSTALLED = f"{ID}: isn't installed in Claude Code here, so nothing was updated"
TWIN = 'the marketplace has widget-plugin from github.com/new/widget-plugin, not from this repo'


def update_of(plugin_id):
    return ["plugin", "update", "--json", "--", plugin_id]


def updated(new="1.2.4", old="1.2.3", scope="user", plugin_id=ID, count="1 fix"):
    return f"{plugin_id}: updated from {old} to {new} at {scope} scope ({count}); {RESTART}"


def answer(new="1.2.4", old="1.2.3", outcome="updated", scope="user"):
    return {"answer": {"command": "update", "outcome": "ok", "plugin": ID, "pluginId": ID, "scope": scope,
                       "updateOutcome": outcome, "oldVersion": old, "newVersion": new}}


def failed(code=None, command="update", exit_code=1):
    body = {"command": command, "outcome": "failed", **({"failureCode": code} if code else {})}
    return {"answer": body, "exit": exit_code}


def manifest(**fields):
    return json.dumps({"name": PLUGIN, "description": "Example plugin", **fields}, indent=2) + "\n"


def process_ended(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] == "Z"
    except FileNotFoundError:
        if Path("/proc").is_dir():
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


class UpgradeTestCase(DraftShipTestCase):
    """The ship tests' world, with a fake `claude` that answers the two plugin commands."""

    def claude(self, replies=None, **env):
        return {"IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(),
                "STUB_CLAUDE_PLUGIN": json.dumps(replies or {}), **env}

    def plugin_calls(self):
        return read_json_lines(Path(f"{self.sandbox.claude_record}.plugin"))

    def commands_run(self):
        return [call["argv"] for call in self.plugin_calls()]

    def catalog(self, change):
        """Change the catalog on the marketplace's origin."""
        document = self.marketplace_document()
        change(document["plugins"])
        fixtures.push_upstream_commit(self.sandbox, MARKETPLACE, {CATALOG: json.dumps(document, indent=2) + "\n"})

    def source(self, **source):
        """Replace the source of the widget's entry."""
        self.catalog(lambda plugins: plugins[0].update(source=source))

    def entry_url(self):
        return f"https://github.com/{fixtures.OWNER}/{PLUGIN}"

    def merged(self, later=None):
        """Open the pull request and merge it. With `later`, main gets those files on top, and that is the commit the
        pull request counts as merged at. Return the merge commit."""
        self.opened()
        commit = self.merge_on_host()
        if later is not None:
            commit = fixtures.push_upstream_commit(self.sandbox, PLUGIN, later)
            self.sandbox.settle_pr(URL, "MERGED", commit)
        return commit

    def claude_clone(self):
        return self.sandbox.home / ".claude" / "plugins" / "marketplaces" / MARKETPLACE

    def link_claude_clone_to(self, target):
        self.claude_clone().parent.mkdir(parents=True)
        self.claude_clone().symlink_to(target, target_is_directory=True)

    def assertUpgrade(self, result, *lines):
        """The run ended well, and after the line of the last fix came exactly these lines."""
        printed = result.stdout.splitlines()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(printed[-len(lines):], list(lines), result.stdout + result.stderr)
        self.assertTrue([line for line in printed[:-len(lines)] if line.startswith(f"{PLUGIN} ")], result.stdout)

    def stored_upgrades(self):
        return json.loads((self.sandbox.state / "state.json").read_text(encoding="utf-8")).get("upgrades", {})

    def status_upgrades(self):
        return json.loads((self.sandbox.state / "status.json").read_text(encoding="utf-8"))["upgrades"]

    def assertDone(self):
        self.assertEqual(self.standing()[:2], ("done", "shipped"))

    def assertRecentUtc(self, text, since):
        at = datetime.fromisoformat(text)
        self.assertEqual(at.utcoffset(), timedelta(0), text)
        self.assertTrue(since - timedelta(seconds=2) <= at <= datetime.now(timezone.utc) + timedelta(seconds=2), text)


class UpgradeTests(UpgradeTestCase):
    """A1: section 1's first row, what runs, and what is stored."""

    def test_given_a_merged_fix_with_an_entry_when_shipped_then_both_commands_run_and_the_upgrade_is_stored(self):
        commit = self.merged()
        since = datetime.now(timezone.utc)

        result = self.ship(**self.claude(CLAUDE_CONFIG_DIR=str(self.sandbox.root / "elsewhere")))

        self.assertUpgrade(result, updated())
        self.assertIn(f"{PREFIX}merged {URL}; {PINNED}{NOT_KNOWN}", result.stdout.splitlines())
        self.assertEqual(self.commands_run(), [REFRESH, update_of(ID)])
        for call in self.plugin_calls():
            self.assertEqual(Path(call["cwd"]).resolve(), self.sandbox.state.resolve())
            self.assertEqual((call["stdin"], call["stdin_is_null"], call["own_group"]), ("", True, True))
            self.assertNotIn("CLAUDE_CONFIG_DIR", call["env"])  # The recorded directory is ~/.claude.
        self.assertEqual(self.pinned_sha(), commit)
        self.assertDone()
        stored = self.stored_upgrades()
        self.assertEqual(list(stored), [ID])
        self.assertEqual((stored[ID]["version"], stored[ID]["improvements"]), ("1.2.4", 1))
        self.assertRecentUtc(stored[ID]["at"], since)
        listed = [{"plugin": ID, **stored[ID]}]
        self.assertEqual(self.status_upgrades(), listed)
        self.assertEqual(self.status()["upgrades"], listed)

    def test_given_a_recorded_claude_directory_when_shipped_then_the_commands_get_it(self):
        self.merged()
        directory = self.sandbox.root / "claude-home"
        directory.mkdir()
        (self.sandbox.state / "claude_dir").write_text(f"{directory}\n", encoding="utf-8")

        self.ship(**self.claude())

        self.assertEqual([call["env"].get("CLAUDE_CONFIG_DIR") for call in self.plugin_calls()], [str(directory)] * 2)

    def test_given_answers_after_other_output_when_shipped_then_the_last_line_is_read(self):
        self.merged()

        result = self.ship(**self.claude({
            "marketplace-update": {"noise": "Refreshing...\n"},
            "update": {**answer(scope="project"), "noise": "Updating {\"outcome\": \"failed\"}\n"}}))

        self.assertUpgrade(result, updated(scope="project"))

    def test_given_a_later_update_of_the_same_plugin_when_shipped_then_its_record_replaces_the_earlier(self):
        self.merged()
        self.ship(**self.claude())
        later = loop_branch(PLUGIN, 2)
        fixtures.git(self.sandbox, self.clone, "fetch", "-q", "origin")
        self.prepared_branch(later, {"docs/notes.md": "# About notes\nLater.\n", **manifests_with("1.2.5")})
        self.assertIn("draft pull request opened", self.ship(**self.claude()).stdout)
        fixtures.merge_on_host(self.sandbox, PLUGIN, "https://github.com/example/pull/2")

        self.ship(**self.claude({"update": answer("1.2.5", "1.2.4")}))

        stored = self.stored_upgrades()
        self.assertEqual({key: (value["version"], value["improvements"]) for key, value in stored.items()},
                         {ID: ("1.2.5", 1)})

    def test_given_ship_help_when_read_then_it_says_ship_updates_the_installed_plugin(self):
        result = self.improve("ship", "--help")

        self.assertIn("At the end it updates the plugin installed in Claude Code from that marketplace, and says to "
                      "restart sessions.", " ".join(result.stdout.split()))


class CountTests(UpgradeTestCase):
    """A2: once per plugin, however many fixes merged."""

    def two_fixes(self):
        self.prepare()
        self.prepared_branch(loop_branch(PLUGIN, 2), {**BUMPED, "docs/notes.md": "# About notes\nSecond.\n"})
        self.assertEqual(self.ship().returncode, 0)
        urls = [pr["url"] for pr in self.sandbox.prs()]
        self.assertEqual(len(urls), 2)
        return urls

    def test_given_two_merged_fixes_of_one_plugin_when_shipped_then_one_pair_of_commands_counts_both(self):
        for order in ("oldest first", "newest first"):
            with self.subTest(order):
                self.setUp()
                urls = self.two_fixes()
                for url in urls if order == "oldest first" else reversed(urls):
                    fixtures.merge_on_host(self.sandbox, PLUGIN, url)

                result = self.ship(**self.claude())

                self.assertUpgrade(result, updated(count="2 fixes"))
                self.assertEqual(self.commands_run(), [REFRESH, update_of(ID)])
                self.assertEqual(self.stored_upgrades()[ID]["improvements"], 2)

                again = self.ship(**self.claude())

                self.assertEqual((again.returncode, len(self.commands_run())), (0, 2), again.stdout)

    def assertPairEach(self, ids):
        calls = self.commands_run()
        self.assertEqual([call for call in calls if call[1] == "marketplace"], [REFRESH] * 2)
        self.assertEqual(sorted(call[-1] for call in calls if call[1] == "update"), sorted(ids))
        self.assertEqual([item["plugin"] for item in self.status_upgrades()], sorted(ids))

    def test_given_two_entries_of_one_repo_when_shipped_then_each_id_is_updated(self):
        self.merged()
        mirror = "a-mirror"
        self.catalog(lambda plugins: plugins.append({**plugins[0], "name": mirror}))

        result = self.ship(**self.claude())

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertPairEach([ID, f"{mirror}@{MARKETPLACE}"])

    def test_given_merged_fixes_of_two_plugins_when_shipped_then_each_gets_a_pair_and_the_list_is_sorted(self):
        other = self.add_other_plugin()
        base = fixtures.origin_ref(self.sandbox, OTHER_PLUGIN, "refs/heads/main")
        url = f"https://github.com/{fixtures.OWNER}/{OTHER_PLUGIN}"
        self.catalog(lambda plugins: plugins.append(fixtures.marketplace_entry(OTHER_PLUGIN, url, base)))
        self.prepare()
        self.prepare_other_branch()
        self.assertEqual(self.ship().returncode, 0, other)
        for pr in self.sandbox.prs():
            name = next(name for name in (PLUGIN, OTHER_PLUGIN)
                        if fixtures.origin_ref(self.sandbox, name, f"refs/heads/{pr['head']}"))
            fixtures.merge_on_host(self.sandbox, name, pr["url"])

        result = self.ship(**self.claude())

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertPairEach([ID, f"{OTHER_PLUGIN}@{MARKETPLACE}"])


class OutcomeTests(UpgradeTestCase):
    """A3: the other rows of section 1's table. None changes the exit code, and the item is done."""

    def couldnt(self, why):
        return (f"{ID}: couldn't be updated ({why}); run claude plugin marketplace update {MARKETPLACE}, then claude "
                f"plugin update {ID}")

    def elsewhere(self, new, wanted="1.2.4"):
        folder = shlex.quote(str(self.marketplace))
        return (f"{ID}: is at {new}, not {wanted}, so it may lack the fix; if Claude Code reads the marketplace from "
                f"{folder}, run git -C {folder} pull --ff-only, then claude plugin update {ID}")

    def assertOutcome(self, result, line, commands=None):
        self.assertUpgrade(result, line)
        self.assertEqual(self.commands_run(), [REFRESH, update_of(ID)] if commands is None else commands)
        self.assertEqual((self.stored_upgrades(), self.status_upgrades()), ({}, []))
        self.assertDone()

    def check(self, cases, later=None, entry=None):
        for name, replies, line, *commands in cases:
            with self.subTest(name):
                self.setUp()
                self.merged(later)
                if entry:
                    self.catalog(lambda plugins: entry(plugins[0]))
                result = self.ship(**self.claude(replies))
                self.assertOutcome(result, line() if callable(line) else line, *commands)

    def test_given_an_update_that_leaves_another_version_or_the_old_one_when_shipped_then_the_line_says_so(self):
        already = (f"{ID}: was at 1.2.4 already, the version of the merged fix; if an earlier commit had that version "
                   "too, this install may lack the fix until the plugin's version is raised")
        self.check([
            ("up to date at V", {"update": answer("1.2.4", "1.2.4", "up_to_date")}, already),
            ("updated to a lower version", {"update": answer("1.2.3", "1.0.0")}, lambda: self.elsewhere("1.2.3")),
            ("up to date at another", {"update": answer("1.0.0", "1.0.0", "up_to_date")},
             lambda: self.elsewhere("1.0.0")),
            ("free text", {"update": answer("9.9.9 \x1b[31mred")}, lambda: self.elsewhere("9.9.9 [31mred")),
        ])

    def test_given_a_plugin_claude_code_has_not_installed_when_shipped_then_the_line_says_so(self):
        self.check([
            ("marketplace not configured", {"marketplace-update": failed("not_configured", "marketplace-update")},
             NOT_INSTALLED, [REFRESH]),
            ("not installed", {"update": failed("not_installed")}, NOT_INSTALLED),
            ("not found", {"update": failed("not_found")}, NOT_INSTALLED),
        ])

    def test_given_a_command_that_fails_when_shipped_then_the_line_gives_the_two_commands(self):
        self.check([
            ("refresh code", {"marketplace-update": failed("network", "marketplace-update")}, self.couldnt("network"),
             [REFRESH]),
            ("update code", {"update": failed("blocked")}, self.couldnt("blocked")),
            ("no code", {"update": failed(exit_code=3)}, self.couldnt("exit 3")),
            ("refresh with no code", {"marketplace-update": failed(command="marketplace-update", exit_code=4)},
             self.couldnt("exit 4"), [REFRESH]),
            ("not JSON", {"update": {"output": "Done."}}, self.couldnt("unreadable answer")),
            ("no output", {"update": {"output": ""}}, self.couldnt("unreadable answer")),
        ])

    def test_given_no_claude_on_path_when_shipped_then_the_line_says_so(self):
        self.merged()
        tools = self.sandbox.install_tools(("git", "python3", "jq", "gh"), self.sandbox.root / "no-claude")

        result = self.ship(PATH=str(tools))

        self.assertUpgrade(result, self.couldnt("claude isn't on PATH"))
        self.assertEqual(self.stored_upgrades(), {})
        self.assertDone()

    def test_given_a_command_past_300_seconds_when_shipped_then_its_group_is_killed_and_the_line_says_timed_out(self):
        # Given a wrapper that shortens any wait of about 300 seconds, and records that it did.
        self.merged()
        shortened, child = self.sandbox.root / "shortened", self.sandbox.root / "child-pid"
        wrapper = (
            "import runpy, subprocess, sys\n"
            "def short(real):\n"
            "    def wait(self, *args, **kwargs):\n"
            "        names = [k for k in ('timeout',) if kwargs.get(k) and 250 < kwargs[k] <= 300]\n"
            "        if names:\n"
            f"            open({str(shortened)!r}, 'a').write('x')\n"
            "            kwargs['timeout'] = 3\n"
            "        return real(self, *args, **kwargs)\n"
            "    return wait\n"
            "subprocess.Popen.communicate = short(subprocess.Popen.communicate)\n"
            "subprocess.Popen.wait = short(subprocess.Popen.wait)\n"
            "sys.argv = sys.argv[1:]\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')\n")
        replies = {"update": {"sleep": 40, "child_pid_file": str(child)}}

        result = run([sys.executable, "-c", wrapper, str(PLUGIN_ROOT / IMPROVE), "ship"],
                     env=self.sandbox.env(**self.claude(replies)), cwd=self.sandbox.root, timeout=180)

        self.assertUpgrade(result, self.couldnt("timed out"))
        self.assertTrue(shortened.exists(), "no wait of 300 seconds")
        pid = int(child.read_text())
        self.assertTrue(wait_until(lambda: process_ended(pid), 10), "the command's child is still running")
        self.assertDone()

    def test_given_a_manifest_without_a_version_when_shipped_then_v_is_the_commits_first_twelve_digits(self):
        commit = self.merged({PLUGIN_MANIFEST: manifest()})

        result = self.ship(**self.claude({"update": answer(commit[:12])}))

        self.assertUpgrade(result, updated(commit[:12]))
        self.assertEqual(self.stored_upgrades()[ID]["version"], commit[:12])

    def test_given_a_version_that_cannot_be_told_when_shipped_then_the_line_says_so(self):
        unknown = f"{ID}: is at 2.0.0; the loop can't tell whether that has the fix"
        replies = {"update": answer("2.0.0")}
        with self.subTest("no .claude-plugin manifest"):
            self.check([("absent", replies, unknown)], later={PLUGIN_MANIFEST: None})
        with self.subTest("the entry has a version and the manifest none"):
            self.check([("entry version", replies, unknown)], later={PLUGIN_MANIFEST: manifest()},
                       entry=lambda widget: widget.update(version="2.0.0"))
        with self.subTest("the entry has a path and the manifest there no version"):
            self.check([("entry path", replies, unknown)], later={f"sub/{PLUGIN_MANIFEST}": manifest()},
                       entry=lambda widget: widget["source"].update(path="sub"))

    def test_given_an_entry_with_a_path_when_shipped_then_v_is_the_version_of_the_manifest_there(self):
        self.merged({f"sub/{PLUGIN_MANIFEST}": manifest(version="3.1.0")})
        self.catalog(lambda plugins: plugins[0]["source"].update(path="sub"))

        result = self.ship(**self.claude({"update": answer("3.1.0")}))

        self.assertUpgrade(result, updated("3.1.0"))

    def test_given_a_version_or_a_name_that_is_not_plain_when_shipped_then_it_is_printed_and_not_stored(self):
        with self.subTest("version"):
            version = "1.2.4 \x1b[31mbeta"
            self.merged({PLUGIN_MANIFEST: manifest(version=version)})

            result = self.ship(**self.claude({"update": answer(version)}))

            self.assertUpgrade(result, updated("1.2.4 [31mbeta"))
            self.assertEqual((self.stored_upgrades(), self.status_upgrades()), ({}, []))
        with self.subTest("entry name"):
            self.setUp()
            self.merged()
            self.catalog(lambda plugins: plugins[0].update(name="widget plugin"))

            result = self.ship(**self.claude())

            self.assertUpgrade(result, updated(plugin_id=f"widget plugin@{MARKETPLACE}"))
            self.assertEqual(self.commands_run()[-1], update_of(f"widget plugin@{MARKETPLACE}"))
            self.assertEqual((self.stored_upgrades(), self.status_upgrades()), ({}, []))


class ClaudeCodesCloneTests(UpgradeTestCase):
    """A4: Claude Code's own clone is the configured marketplace or a configured repo, so it isn't refreshed."""

    def test_given_the_clone_is_a_configured_folder_when_shipped_then_no_marketplace_update_runs(self):
        for name in ("the marketplace", "a configured repo"):
            with self.subTest(name):
                self.setUp()
                self.merged()
                self.link_claude_clone_to(self.marketplace if name == "the marketplace" else self.repo)

                result = self.ship(**self.claude())

                self.assertUpgrade(result, updated())
                self.assertEqual(self.commands_run(), [update_of(ID)])

    def test_given_a_skipped_refresh_when_the_update_fails_or_lags_then_the_line_names_the_clone(self):
        for name, reply in (("fails", failed("blocked")), ("lags", answer("1.2.3"))):
            with self.subTest(name):
                self.setUp()
                self.merged()
                self.link_claude_clone_to(self.marketplace)

                result = self.ship(**self.claude({"update": reply}))

                lines = []
                for folder in (shlex.quote(str(self.claude_clone())), shlex.quote(str(self.marketplace))):
                    lines.append(
                        f"{ID}: couldn't be updated (blocked); run git -C {folder} pull --ff-only, then claude plugin "
                        f"update {ID}" if name == "fails" else
                        f"{ID}: is at 1.2.3, not 1.2.4, so it may lack the fix; if Claude Code reads the marketplace "
                        f"from {folder}, run git -C {folder} pull --ff-only, then claude plugin update {ID}")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(result.stdout.splitlines()[-1], lines, result.stdout)


class EntryTests(UpgradeTestCase):
    """A5: what an entry names."""

    def assertUpgraded(self, result, summary, version="1.2.4"):
        self.assertIn(f"{PREFIX}merged {URL}; {summary}{NOT_KNOWN}", result.stdout.splitlines(),
                      result.stdout + result.stderr)
        self.assertUpgrade(result, updated(version))
        self.assertDone()
        self.assertTrue(self.stored()["delivery"]["pinned"])

    def test_given_an_entry_without_sha_and_ref_when_shipped_then_nothing_is_pushed_and_v_is_the_default_branch(self):
        # Given a default branch that moved on past the merge.
        self.merged()
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, manifests_with("1.3.0"))
        self.source(source="url", url=self.entry_url())
        pushes = self.sandbox.root / "pushes.log"
        fixtures.record_pushes(self.sandbox, MARKETPLACE, pushes)

        result = self.ship(**self.claude({"update": answer("1.3.0")}))

        self.assertUpgraded(result, f"marketplace entry {PLUGIN} names no commit, so there is nothing to move",
                            "1.3.0")
        self.assertFalse(pushes.exists())

    def test_given_an_entry_with_a_ref_or_an_unrelated_sha_when_shipped_then_it_is_refused_and_nothing_runs(self):
        for name in ("ref", "unrelated sha"):
            with self.subTest(name):
                self.setUp()
                commit = self.merged()
                if name == "ref":
                    self.source(source="url", url=self.entry_url(), ref="stable")
                else:
                    self.source(source="url", url=self.entry_url(), sha="1" * 40)

                result = self.ship(**self.claude())

                self.assertLineStarts(result, f"failed: merged; marketplace bump failed (sha {commit}): ",
                                      end=NOT_KNOWN)
                self.assertEqual(self.commands_run(), [])
                self.assertFalse(self.stored()["delivery"]["pinned"])

    def test_given_an_entry_in_the_repo_form_when_shipped_then_it_is_pinned_and_updated(self):
        commit = self.merged()
        base = self.pinned_sha()
        self.source(source="github", repo=f"{fixtures.OWNER}/{PLUGIN}", sha=base)

        result = self.ship(**self.claude())

        self.assertUpgraded(result, PINNED)
        self.assertEqual(self.pinned_sha(), commit)

    def test_given_an_entry_past_the_merge_when_shipped_then_its_commit_is_updated_to(self):
        commit = self.merged()
        newer = fixtures.push_upstream_commit(self.sandbox, PLUGIN, manifests_with("1.3.0"))
        self.source(source="url", url=self.entry_url(), sha=newer)

        result = self.ship(**self.claude({"update": answer("1.3.0")}))

        self.assertUpgraded(result, f"marketplace already includes {commit[:12]} ({PLUGIN})", "1.3.0")


class LoopsOwnRepoTests(UpgradeTestCase):
    """A6."""

    def loop_commit(self, with_loop):
        files = fixtures.manifests("independent-implementation", "1.2.4")
        return self.merged({**files, **({"loop/improve.py": "print()\n"} if with_loop else {})})

    def test_given_this_plugins_repo_with_the_loop_when_shipped_then_it_is_updated(self):
        self.loop_commit(True)

        result = self.ship(**self.claude())

        self.assertUpgrade(result, updated())
        self.assertEqual(self.commands_run(), [REFRESH, update_of(ID)])

    def test_given_this_plugins_repo_without_the_loop_when_shipped_then_no_command_runs(self):
        commit = self.loop_commit(False)

        result = self.ship(**self.claude())

        self.assertUpgrade(result, f"{ID}: not updated, because {commit[:12]} has no improvement loop and the update "
                           "would remove it")
        self.assertEqual((self.commands_run(), self.stored_upgrades()), ([], {}))
        self.assertDone()


class NothingRunsTests(UpgradeTestCase):
    """A7: no `claude plugin` command without a merge this run settled, and none unattended."""

    def assertNoCommand(self, result, code=0):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertEqual(self.commands_run(), [])

    def test_given_an_open_then_a_closed_pull_request_when_shipped_then_no_command_runs(self):
        self.opened()
        self.assertNoCommand(self.ship(**self.claude()))
        self.sandbox.settle_pr(URL, "CLOSED")

        result = self.ship(**self.claude())

        self.assertLine(result, CLOSED_LINE)
        self.assertNoCommand(result)

    def test_given_a_push_path_fix_when_shipped_then_no_command_runs(self):
        self.prepare()

        self.assertNoCommand(self.ship(**self.claude(STUB_GH_LOGIN="none")))

    def test_given_a_failed_pin_when_shipped_then_no_command_runs(self):
        self.merged()
        flag = self.sandbox.root / "refuse"
        flag.touch()
        fixtures.reject_pushes_while(self.sandbox, MARKETPLACE, flag)

        self.assertNoCommand(self.ship(**self.claude()), 1)

    def test_given_a_ref_that_cannot_be_deleted_then_the_update_runs_at_the_ship_that_settles_it(self):
        self.merged()
        lock = self.lock_ref(BRANCH)
        self.assertNoCommand(self.ship(**self.claude()), 1)
        lock.unlink()

        result = self.ship(**self.claude())

        self.assertUpgrade(result, updated())
        self.assertEqual(self.commands_run(), [REFRESH, update_of(ID)])

    def test_given_a_merged_pull_request_when_the_timer_reviews_or_the_list_is_read_then_no_command_runs(self):
        self.merged()
        timers.turn_timer_on(self.sandbox)
        config = self.sandbox.state / "config.toml"  # Installed before the session began.
        text = re.sub(r"(?m)^installed_at = .*\n", "", config.read_text(encoding="utf-8"))
        config.write_text(text, encoding="utf-8")
        record_install_time(self.sandbox)
        session, then = session_id("idle"), datetime.now(timezone.utc) - timedelta(hours=3)
        transcript = transcript_path(self.sandbox, session)
        transcript.parent.mkdir(parents=True, exist_ok=True)
        stamp = {"timestamp": then.isoformat(timespec="milliseconds").replace("+00:00", "Z"), "cwd": str(self.repo),
                 "sessionId": session}
        transcript.write_text("".join(json.dumps({**line, **stamp}) + "\n"
                                      for line in (user_line("Fix the bug"), assistant_line())), encoding="utf-8")
        os.utime(transcript, (then.timestamp(), then.timestamp()))
        # A session qualifies once the user commits in its repo after it started.
        fixtures.write_files(self.repo, {"docs/by-hand.md": "# About by-hand\nMine.\n"})
        at = (then + timedelta(hours=1)).isoformat()
        fixtures.commit_all(self.sandbox, self.repo, "By hand", {"GIT_AUTHOR_DATE": at, "GIT_COMMITTER_DATE": at})
        note = {session: [{"session": session, "verdict": "clean"}]}

        for arguments in (["review", "--auto"], [], ["--json"], ["repos"]):
            result = self.improve(*arguments, **self.claude(STUB_CLAUDE_NOTE=json.dumps(note)))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        self.assertEqual([each["session"] for each in self.sandbox.claude_runs()], [session])
        self.assertEqual(self.commands_run(), [])


class FixWithShipSettingTests(FixAndShipTestCase):
    """A7: `improve fix` in a repo with `ship = pr` opens the pull request and runs no `claude plugin` command."""

    def test_given_ship_pr_when_fixed_then_no_plugin_command_runs(self):
        self.seed_brief()
        self.sandbox.write_config([self.repo], self.marketplace)
        with open(self.sandbox.state / "config.toml", "a", encoding="utf-8") as config:
            config.write(f"\n[repo.{json.dumps(str(self.repo))}]\nkey = {json.dumps(PLUGIN)}\nship = \"pr\"\n")

        result = self.fix()

        self.assertIn("draft pull request opened", result.stdout, result.stderr)
        self.assertEqual(read_json_lines(Path(f"{self.sandbox.claude_record}.plugin")), [])


class UndeliveredMergeTests(UpgradeTestCase):
    """A8: section 2's words, by the repo's kind."""

    def merge_repo(self, name, files):
        """A merged fix of a new repo of these files, the only configured one. Return it and the merge commit."""
        repo = fixtures.create_checkout(self.sandbox, name, files)
        fixtures.create_clone(self.sandbox, name)
        self.sandbox.write_config([repo], None)
        fixtures.create_branch(self.sandbox, fixtures.clone_path(self.sandbox, name), loop_branch(name),
                               {"docs/notes.md": "# About notes\nFixed.\n"})
        self.assertIn("pull request opened", self.ship().stdout)
        return repo, fixtures.merge_on_host(self.sandbox, name)

    def words(self, kind, checkout, commit):
        folder = shlex.quote(str(checkout))
        pull = f"if Claude Code loads it from {folder}, run git -C {folder} pull --ff-only"
        if kind == "plugin":
            return f"; if a marketplace lists it, its owner has to point the entry at {commit[:12]}; {pull}"
        return f"; {pull}" if kind == "skill" else ""

    def test_given_no_marketplace_when_a_plugins_merge_is_settled_then_the_line_says_what_is_left(self):
        commit = self.merged()
        self.sandbox.write_config([self.repo], None)

        result = self.ship(**self.claude())

        self.assertLine(result, f"merged {URL}; no marketplace configured"
                        f"{self.words('plugin', self.repo, commit)}{NOT_KNOWN}")
        self.assertEqual(self.commands_run(), [])

    def test_given_no_matching_entry_when_a_plugins_merge_is_settled_then_the_line_says_what_is_left(self):
        commit = self.merged()
        self.catalog(lambda plugins: plugins.pop(0))

        result = self.ship(**self.claude())

        self.assertLine(result, f"merged {URL}; no marketplace entry matches {fixtures.OWNER}/{PLUGIN}; marketplace "
                        f"not bumped{self.words('plugin', self.repo, commit)}{NOT_KNOWN}")
        self.assertEqual(self.commands_run(), [])

    def test_given_a_skill_or_an_ordinary_repo_without_a_marketplace_then_only_the_skill_gets_words(self):
        for kind, files in (("skill", {"SKILL.md": fixtures.SKILL_FRONTMATTER + "Do it.\n"}),
                            ("ordinary", {"README.md": "# Notes\n"})):
            with self.subTest(kind):
                self.setUp()
                repo, commit = self.merge_repo(f"{kind}-repo", files)

                result = self.ship(**self.claude())

                self.assertIn(f"{kind}-repo {loop_branch(f'{kind}-repo')}: merged {URL}; no marketplace configured"
                              f"{self.words(kind, repo, commit)}{NOT_KNOWN}", result.stdout.splitlines(),
                              result.stdout + result.stderr)
                self.assertEqual(result.returncode, 0)


class OldStateTests(UpgradeTestCase):
    """A9 and "What goes"."""

    def test_given_a_state_of_0_18_0_when_listed_and_shipped_then_it_works(self):
        self.merged()
        path = self.sandbox.state / "state.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["catalog"] = {"name": MARKETPLACE, "seen": {}, "declined": []}
        document["items"]["1"]["delivery"] = {"merge_commit": None, "pinned": False, "upgraded": None}
        path.write_text(json.dumps(document), encoding="utf-8")
        self.assertEqual([item["id"] for item in self.status()["items"]], [1])

        result = self.ship(**self.claude())

        self.assertUpgrade(result, updated())

    def test_given_a_new_state_when_a_merge_is_settled_then_it_has_no_catalog_and_no_upgraded(self):
        self.merged()

        self.ship(**self.claude())

        document = json.loads((self.sandbox.state / "state.json").read_text(encoding="utf-8"))
        self.assertNotIn("catalog", document)
        self.assertNotIn("upgraded", document["items"]["1"]["delivery"])


class ReposListingTests(ImproveTestCase):
    """B1: what `improve repos` shows of the marketplace."""

    def plugin(self, name, files=None):
        return fixtures.create_checkout(self.sandbox, name, fixtures.manifests(name, "1.0.0") if files is None
                                        else files)

    def use(self, repos, entries):
        """A new catalog on the marketplace's origin, fetched into the checkout's origin/main."""
        text = json.dumps(fixtures.marketplace_document(entries), indent=2) + "\n"
        self.commit_catalog({CATALOG: text})
        self.sandbox.write_config(repos, self.marketplace)

    def commit_catalog(self, files):
        fixtures.push_upstream_commit(self.sandbox, MARKETPLACE, files)
        fixtures.git(self.sandbox, self.marketplace, "fetch", "-q", "origin")

    def entry(self, name, path):
        return fixtures.marketplace_entry(name, f"https://github.com/{path}")

    def listing(self, repos):
        return [f"{repo.name}  plugin  {repo}" for repo in repos]

    def assertListed(self, lines, **env):
        result = self.improve("repos", **env)
        self.assertEqual((result.returncode, result.stdout.splitlines()), (0, lines), result.stdout + result.stderr)

    FOOTER = "To let the loop change one: git clone <address> <folder>, then improve repos add <folder>"
    HEADING = "In the marketplace as last fetched, but not added to the loop:"

    def test_given_the_designs_example_when_listed_then_it_is_printed_without_a_fetch_or_a_change(self):
        repos = [self.plugin(name) for name in ("foo", "bar", "baz")]
        self.use(repos, [self.entry("foo", "acme/foo.git"), self.entry("baz", "new/baz"),
                         self.entry("qux", "acme/qux.git")])
        # Neither the checkout's files nor what origin has gained since the fetch count.
        (self.marketplace / CATALOG).write_text("{}", encoding="utf-8")
        fixtures.push_upstream_commit(self.sandbox, MARKETPLACE, {CATALOG: "[]\n"})
        logger, log = install_git_call_logger(self.sandbox)
        before = (self.sandbox.snapshot(self.sandbox.state), self.sandbox.snapshot(self.marketplace))

        self.assertListed([
            f"foo  plugin  {repos[0]}",
            f"bar  plugin  {repos[1]}; no marketplace entry has its name or address",
            f"baz  plugin  {repos[2]}; the marketplace has baz from github.com/new/baz, not from this repo",
            self.HEADING,
            "  qux  https://github.com/acme/qux.git",
            self.FOOTER,
        ], **logger)

        self.assertEqual([call["argv"] for call in read_json_lines(log) if "fetch" in call["argv"]], [])
        self.assertEqual((self.sandbox.snapshot(self.sandbox.state), self.sandbox.snapshot(self.marketplace)), before)

    def test_given_repos_that_cannot_be_compared_when_listed_then_only_the_added_entry_is_said(self):
        # Given a repo the entry names in the `repo` form, one on another host, one whose name only a relative entry
        # has, one whose manifest's name an entry has under another folder name, and a skill repo without an entry.
        by_repo, gitlab, relative = (self.plugin(name) for name in ("by-repo", "on-gitlab", "relative"))
        fixtures.git(self.sandbox, gitlab, "remote", "set-url", "origin", "git@gitlab.com:acme/on-gitlab.git")
        renamed = self.plugin("renamed", fixtures.manifests("real-name", "1.0.0"))
        skill = self.plugin("a-skill", {"SKILL.md": fixtures.SKILL_FRONTMATTER + "Do it.\n"})
        self.use([by_repo, gitlab, relative, renamed, skill], [
            {"name": "by-repo", "source": {"source": "github", "repo": "acme/by-repo"}},
            {"name": "relative", "source": "./plugins/relative"},
            {"name": "real-name", "source": "./plugins/real-name"},
            {"name": "added", "source": {"source": "github", "repo": "acme/added"}},
        ])

        self.assertListed([*self.listing([by_repo, gitlab, relative, renamed]), f"a-skill  skill  {skill}",
                           self.HEADING, "  added  https://github.com/acme/added", self.FOOTER])

    def test_given_every_entry_configured_when_listed_then_the_last_lines_are_left_out(self):
        bar = self.plugin("bar")
        self.use([bar], [self.entry("something-else", "acme/bar")])
        self.assertListed(self.listing([bar]))
        # The control that the catalog is read at all.
        self.use([bar], [self.entry("something-else", "acme/other")])

        self.assertListed([f"bar  plugin  {bar}; no marketplace entry has its name or address", self.HEADING,
                           "  something-else  https://github.com/acme/other", self.FOOTER])

    def test_given_entry_names_that_are_not_text_when_listed_then_none_is_printed_and_nothing_breaks(self):
        bar = self.plugin("bar")
        self.use([bar], [self.entry("bar", "acme/bar"), self.entry(["listed-name"], "new/bar"),
                         self.entry({"object-name": 1}, "acme/odd"), self.entry("qux", "acme/qux")])

        result = self.improve("repos")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], self.listing([bar])[0])
        self.assertIn("  qux  https://github.com/acme/qux", result.stdout.splitlines())
        for word in ("listed-name", "object-name"):
            self.assertNotIn(word, result.stdout)

    def test_given_a_repo_that_cannot_be_read_when_listed_then_its_entry_is_not_called_unconfigured(self):
        for name in ("the folder is gone", "git fails there"):
            with self.subTest(name):
                self.setUp()
                bar = self.plugin("bar")
                self.use([bar], [self.entry("bar", "acme/bar"), self.entry("qux", "acme/qux")])
                if name == "the folder is gone":
                    bar.rename(self.sandbox.root / "moved-away")
                else:
                    (bar / ".git" / "config").write_text("[remote\n", encoding="utf-8")

                result = self.improve("repos")

                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                line, *rest = result.stdout.splitlines()
                self.assertRegex(line, r"^bar  unknown  .*; can't be read: \S")
                self.assertEqual(rest, [self.HEADING, "  qux  https://github.com/acme/qux", self.FOOTER])

    def test_given_no_marketplace_when_listed_then_the_output_is_as_before(self):
        bar = self.plugin("bar")
        self.sandbox.write_config([bar], None)

        self.assertListed(self.listing([bar]))

    def test_given_a_catalog_that_cannot_be_read_when_listed_then_the_repos_print_and_one_line_says_why(self):
        bar = self.plugin("bar")
        self.sandbox.write_config([bar], self.marketplace)
        prefix = f"can't read the marketplace {self.marketplace}: "
        for why, files in (("no .claude-plugin/marketplace.json on origin/main", {CATALOG: None}),
                           ("it isn't valid JSON", {CATALOG: "{"})):
            with self.subTest(why):
                self.commit_catalog(files)

                self.assertListed([*self.listing([bar]), prefix + why])


class MovedPluginShipTests(UpgradeTestCase):
    """B2: ship adds the same words, and the fix still ships."""

    def move(self):
        self.catalog(lambda plugins: plugins[0]["source"].update(url=f"https://github.com/new/{PLUGIN}"))
        fixtures.git(self.sandbox, self.marketplace, "fetch", "-q", "origin")

    def line_of(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        (line,) = [each for each in result.stdout.splitlines() if each.startswith(PREFIX)]
        return line.removeprefix(PREFIX)

    def test_given_a_moved_plugin_when_listed_shipped_and_merged_then_each_line_says_so(self):
        self.prepare()
        self.move()
        listed = self.improve("repos").stdout.splitlines()
        self.assertIn(f"{PLUGIN}  plugin  {self.repo}; {TWIN}", listed)

        opened = self.line_of(self.ship(**self.claude()))

        self.assertTrue(opened.startswith(f"draft pull request opened: {URL}"), opened)
        self.assertIn(f"; {TWIN}", opened)
        self.assertPullRequestOpen()

        commit = self.merge_on_host()
        merged = self.line_of(self.ship(**self.claude()))

        self.assertTrue(merged.startswith(f"merged {URL}; no marketplace entry matches {fixtures.OWNER}/{PLUGIN}; "
                                          "marketplace not bumped"), merged)
        self.assertIn(f"; {TWIN}", merged)
        self.assertIn(f"point the entry at {commit[:12]}", merged)
        self.assertEqual(self.commands_run(), [])
        self.assertDone()

    def test_given_a_moved_plugin_on_the_push_path_when_shipped_then_the_line_says_so_after_the_push(self):
        _, name = self.prepare()
        self.move()

        line = self.line_of(self.ship(STUB_GH_LOGIN="none"))

        self.assertTrue(line.startswith(f"pushed to origin as {name}; "), line)
        self.assertIn(f"; {TWIN}", line)
        self.assertIsNotNone(self.origin(name))

    def test_given_a_catalog_that_cannot_be_read_when_a_pull_request_opens_then_ship_adds_no_words(self):
        self.prepare()
        fixtures.push_upstream_commit(self.sandbox, MARKETPLACE, {CATALOG: "{"})
        fixtures.git(self.sandbox, self.marketplace, "fetch", "-q", "origin")

        self.assertLine(self.ship(), f"draft pull request opened: {URL}{ONE_TEST}")


class CloneTestCase(InstallTestCase):
    """Two plugin repos known only by address, one given as a path, and a marketplace."""

    HTTPS = f"https://github.com/{fixtures.OWNER}/alpha.git"
    SCP = f"git@github.com:{fixtures.OWNER}/beta.git"

    def setUp(self):
        super().setUp()
        for name in ("alpha", "beta"):
            fixtures.create_plugin_repo(self.sandbox, name)
        self.plain = fixtures.create_plugin_repo(self.sandbox, PLUGIN)
        _, self.marketplace = self.create_installable_checkouts(parent="marketplace-only")
        self.into = self.sandbox.root / "clones" / "plugins"

    def clone_install(self, *repos, into=True, extra=("--yes",), stdin=None, marketplace=True):
        arguments = ["--repos", *map(str, repos)]
        arguments += ["--marketplace", str(self.marketplace)] if marketplace else []
        arguments += ["--clone-to", str(self.into)] if into else []
        return self.run_command(INSTALL, [*arguments, *extra], stdin=stdin)

    def configured(self):
        text = (self.sandbox.state / "config.toml").read_text(encoding="utf-8")
        return tomllib.loads(text)["repos"]

    def assertShown(self, output, name, address):
        """The screen names the target, with its address as given or with its password-safe cut."""
        target = self.into / name
        cut = address.partition("://")[2].rpartition("@")[2] if "://" in address else address
        self.assertTrue(any(f"  {target} (cloned from {shown})" in output.splitlines() for shown in (address, cut)),
                        output)
        self.assertTrue(any(f"cloning {shown} into {target}" in output.splitlines() for shown in (address, cut)),
                        output)

    def assertFailed(self, result, code=1):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNothingInstalled()


class CloneTests(CloneTestCase):
    """B3."""

    def test_given_two_addresses_and_a_path_when_installed_then_the_addresses_are_cloned_and_configured(self):
        result = self.clone_install(self.HTTPS, self.SCP, self.plain)

        self.assertSucceeded(result)
        self.assertShown(result.stdout, "alpha", self.HTTPS)
        self.assertShown(result.stdout, "beta", self.SCP)
        self.assertEqual(self.configured(), [str(self.into / "alpha"), str(self.into / "beta"), str(self.plain)])
        for name, address in (("alpha", self.HTTPS), ("beta", self.SCP)):
            clone = self.into / name
            self.assertEqual(fixtures.git(self.sandbox, clone, "config", "remote.origin.url"), address)
            self.assertEqual(fixtures.git(self.sandbox, clone, "symbolic-ref", "refs/remotes/origin/HEAD"),
                             "refs/remotes/origin/main")

    def test_given_the_answer_no_when_asked_then_nothing_is_cloned(self):
        result = self.clone_install(self.HTTPS, extra=(), stdin="n\n")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Repos the loop may change:", result.stdout, result.stderr)
        self.assertIn(f"{self.into / 'alpha'} (cloned from ", result.stdout)
        self.assertFalse(self.into.exists())
        self.assertNothingInstalled()


class CloneFailureTests(CloneTestCase):
    """B4: each row of section 4's table."""

    def test_given_an_address_without_clone_to_when_installed_then_it_is_refused(self):
        for address in (self.HTTPS, self.SCP):
            with self.subTest(address):
                result = self.clone_install(address, into=False)

                self.assertFailed(result)
                cut = address.partition("://")[2] or address
                self.assertIn(result.stderr.strip(), [
                    f"error: {shown} is an address; name the folder to clone it into with --clone-to"
                    for shown in (address, cut)])

    def test_given_an_address_with_a_slash_in_its_query_when_the_clone_fails_then_nothing_holds_the_token(self):
        secret = "SECRET"
        address = f"https://host/x?token=a/{secret}"
        # Git names the address it couldn't reach, query and all.
        message = shlex.quote(f"fatal: unable to access '{address}/': refused for the test")
        write_executable(self.sandbox.bin / "git", f"""#!/bin/sh
case " $* " in
    *" clone "*) printf '%s\\n' {message} >&2; exit 128 ;;
esac
exec {shlex.quote(REAL_GIT)} "$@"
""")

        result = self.clone_install(address)

        self.assertFailed(result)
        self.assertNotIn(secret, result.stdout + result.stderr)
        self.assertIn(str(self.into / "x"), result.stdout)
        self.assertFalse((self.into / secret).exists())

    def test_given_a_password_with_a_url_delimiter_when_installed_then_no_part_of_it_is_shown_or_names_the_folder(self):
        for delimiter in "#?/":
            with self.subTest(delimiter):
                address = f"https://me:qzx{delimiter}wvk@host/org/repo.git"

                result = self.clone_install(address, extra=(), stdin="n\n")

                self.assertIn(f"  {self.into / 'repo'} (cloned from ", result.stdout, result.stderr)
                for part in ("qzx", "wvk"):
                    self.assertNotIn(part, result.stdout + result.stderr)

    def test_given_clone_to_without_an_address_when_installed_then_the_arguments_are_refused(self):
        result = self.clone_install(self.plain)

        self.assertFailed(result, 2)
        self.assertIn("install.py: error: --clone-to needs an address in --repos", result.stderr.splitlines())

    def test_given_a_bad_target_name_or_path_when_installed_then_nothing_is_cloned(self):
        bad_name = f"https://github.com/{fixtures.OWNER}/thing.lock.git"
        cases = {
            "bad target name": ((self.HTTPS, bad_name), f"{self.into / 'thing.lock'}: the folder name can't be used in "
                                "git refs; rename the folder"),
            "bad plain path": ((self.HTTPS, self.sandbox.root / "absent"), f"{self.sandbox.root / 'absent'} isn't a "
                               "folder"),
        }
        for name, (repos, message) in cases.items():
            with self.subTest(name):
                result = self.clone_install(*repos)

                self.assertFailed(result)
                self.assertIn(message, result.stderr)
                self.assertFalse(self.into.exists())

    def test_given_a_clone_that_fails_when_installed_then_the_earlier_clone_stays_and_nothing_is_installed(self):
        absent = f"git@github.com:{fixtures.OWNER}/absent.git"
        for name in ("no such repository", "a target that holds files"):
            with self.subTest(name):
                self.setUp()
                address = absent
                if name != "no such repository":
                    address = self.SCP
                    (self.into / "beta").mkdir(parents=True)
                    (self.into / "beta" / "mine").write_text("mine", encoding="utf-8")

                result = self.clone_install(self.HTTPS, address)

                self.assertFailed(result)
                self.assertIn(f"error: couldn't clone {address}: ", result.stderr)
                self.assertIn("; a clone already made stays, so name its folder in --repos next time", result.stderr)
                self.assertTrue((self.into / "alpha" / "README.md").is_file())

    def test_given_a_clone_that_validation_refuses_when_installed_then_the_clone_stays(self):
        config = self.sandbox.home / ".gitconfig"
        text = config.read_text(encoding="utf-8").replace("Loop Tester", jira_style_key())
        config.write_text(text, encoding="utf-8")

        result = self.clone_install(self.HTTPS, marketplace=False)

        self.assertFailed(result)
        self.assertIn(f"error: git identity would publish private text; change it first: {self.into / 'alpha'} "
                      "user.name", result.stderr.splitlines())
        self.assertTrue((self.into / "alpha" / ".git").is_dir())

    def test_given_a_secret_in_an_address_when_it_is_refused_then_no_output_holds_it(self):
        cases = {"token in the query": ("https://host/foo.git?private_token=tokenQ7x", "tokenQ7x"),
                 "password and no path": ("https://user:secretZ9w@host", "secretZ9w")}
        for name, (address, secret) in cases.items():
            with self.subTest(name):
                result = self.clone_install(address)

                self.assertFailed(result)
                self.assertTrue(result.stderr.startswith("error: "), result.stderr)
                self.assertNotIn(secret, result.stdout + result.stderr)

    def test_given_two_addresses_with_one_last_part_when_installed_then_refused_before_the_question(self):
        result = self.clone_install(self.HTTPS, "https://github.com/new/alpha.git", extra=(), stdin="y\n")

        self.assertFailed(result)
        self.assertTrue(result.stderr.startswith("error: "), result.stderr)
        self.assertIn("alpha", result.stderr)
        self.assertNotIn("Proceed?", result.stdout)
        self.assertFalse(self.into.exists())

    def test_given_an_address_with_a_password_when_installed_or_refused_then_no_output_holds_it(self):
        password = "s3cretpassword"
        served = f"https://user:{password}@github.com/"
        with open(self.sandbox.home / ".gitconfig", "a", encoding="utf-8") as config:
            config.write(f'[url "{self.sandbox.remotes.as_uri()}/"]\n\tinsteadOf = {served}\n')
        good, absent = f"{served}{fixtures.OWNER}/alpha.git", f"{served}{fixtures.OWNER}/absent.git"
        cases = (("without --clone-to", (good,), False, 1), ("failed clone", (absent,), True, 1),
                 ("installed", (good,), True, 0))
        for name, repos, into, code in cases:
            with self.subTest(name):
                result = self.clone_install(*repos, into=into)

                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assertNotIn(password, result.stdout + result.stderr)
                self.assertIn("github.com/acme/", result.stdout + result.stderr)


class DiscoverMissingTests(InstallTestCase):
    """B5."""

    def test_given_entries_without_a_checkout_when_discovering_then_missing_holds_only_those(self):
        configured = fixtures.create_plugin_repo(self.sandbox, "beta")
        url = f"https://github.com/{fixtures.OWNER}"
        marketplace = fixtures.create_marketplace(self.sandbox, [
            fixtures.marketplace_entry(PLUGIN, f"{url}/{PLUGIN}"),
            fixtures.marketplace_entry("beta", f"{url}/beta.git"),
            fixtures.marketplace_entry("qux", f"{url}/qux.git"),
            {"name": "quux", "source": {"source": "github", "repo": f"{fixtures.OWNER}/quux"}},
            fixtures.marketplace_entry("elsewhere", "https://gitlab.com/acme/elsewhere.git"),
            {"name": "relative", "source": "./plugins/relative"},
        ], parent="search")
        fixtures.create_checkout(self.sandbox, PLUGIN, fixtures.manifests(PLUGIN, "1.0.0"), parent="search")
        self.sandbox.write_config([configured], marketplace)

        result = self.run_command(INSTALL, ["--discover", "--search", str(self.sandbox.root / "search")])

        self.assertSucceeded(result)
        self.assertCountEqual(json.loads(result.stdout).get("missing"), [
            {"name": "qux", "address": f"{url}/qux.git"}, {"name": "quux", "address": f"{url}/quux"}])

    def discover(self, configured, entries):
        marketplace = fixtures.create_marketplace(self.sandbox, entries, parent="search")
        self.sandbox.write_config(configured, marketplace)
        result = self.run_command(INSTALL, ["--discover", "--search", str(self.sandbox.root / "search")])
        self.assertSucceeded(result)
        self.assertNotIn("Traceback", result.stderr)
        return json.loads(result.stdout)["missing"]

    def entry(self, name, path=None):
        return fixtures.marketplace_entry(name, f"https://github.com/{path or f'{fixtures.OWNER}/{name}'}")

    def test_given_entry_names_that_are_not_text_when_discovering_then_none_is_passed_on(self):
        missing = self.discover([], [self.entry(["listed-name"], "acme/odd"), self.entry({"object-name": 1}, "acme/two"),
                                     self.entry("qux")])

        self.assertIn({"name": "qux", "address": f"https://github.com/{fixtures.OWNER}/qux"}, missing)
        self.assertTrue(all(isinstance(each["name"], str) for each in missing), missing)
        for word in ("listed-name", "object-name"):
            self.assertNotIn(word, json.dumps(missing))

    def test_given_a_configured_repo_that_cannot_be_read_when_discovering_then_its_entry_is_not_missing(self):
        for name in ("the folder is gone", "git fails there"):
            with self.subTest(name):
                self.setUp()
                beta = fixtures.create_plugin_repo(self.sandbox, "beta")
                if name == "the folder is gone":
                    beta.rename(self.sandbox.root / "moved-away")
                else:
                    (beta / ".git" / "config").write_text("[remote\n", encoding="utf-8")

                missing = self.discover([beta], [self.entry("beta"), self.entry("qux")])

                self.assertEqual([each["name"] for each in missing], ["qux"])

    def test_given_a_fork_in_the_search_folder_when_discovering_then_the_marketplaces_repo_is_missing(self):
        fork = fixtures.create_checkout(self.sandbox, "foo", fixtures.manifests("foo", "1.0.0"), parent="search")
        fixtures.git(self.sandbox, fork, "remote", "set-url", "origin", "git@github.com:me/foo.git")

        missing = self.discover([], [self.entry("foo")])

        self.assertEqual(missing, [{"name": "foo", "address": f"https://github.com/{fixtures.OWNER}/foo"}])

