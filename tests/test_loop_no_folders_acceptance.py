"""Acceptance tests for the end of folders without git: section 3 of docs/design/improvement-loop-reduction.md.

The loop reviews and fixes git checkouts that have an `origin` and a default branch it can tell. They run
loop/improve.py, loop/install.py and hooks/hook_start.py as subprocesses. A `config.toml` entry for a folder is written
as the versions before the cut wrote it: its `[repo."<path>"]` table holds `folder = true`.
"""

from datetime import date, datetime, timezone
import json
from pathlib import Path
import shutil
import sys
import tomllib
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import install_stub_git, read_json_lines  # noqa: E402
from test_loop_acceptance import HOOK_START, INSTALL, item_document, loop_branch, write_state  # noqa: E402
from test_loop_any_repo_acceptance import APP, PLUGIN, AnyRepoTestCase  # noqa: E402
import test_loop_items_acceptance as items_tests  # noqa: E402
from test_loop_items_acceptance import S1, brief, commit, finding  # noqa: E402
import test_loop_sessions_acceptance as sessions_tests  # noqa: E402

REFUSAL = ("{path} needs git and an origin; run what is missing of these there, then add it again: git init, git add "
           "<the files to push>, git commit, git remote add origin <address>, git push origin HEAD, git remote set-head "
           "origin <the branch you pushed>")
NO_DEFAULT = "can't tell the default branch; run git remote set-head origin --auto"
UNREADABLE = "needs git and an origin"
UNKNOWN = "improve: unknown argument: {argument}; run `improve --help` for usage\n"
SKILL = "~/skills/report/SKILL.md"


def folder_table(path):
    """The table of a folder entry as the versions before the cut wrote it (loop/config.py, with_install)."""
    return f'\n[repo.{json.dumps(str(path))}]\nkey = {json.dumps(path.name)}\nship = "prepare"\nfolder = true\n'


class AddTests(AnyRepoTestCase):
    def plain_folder(self):
        folder = self.sandbox.root / "work" / "notes"
        folder.mkdir(parents=True)
        (folder / "notes.md").write_text("Notes.\n", encoding="utf-8")
        return folder

    def without_origin(self):
        checkout = self.create_repo("no-origin")
        fixtures.git(self.sandbox, checkout, "remote", "remove", "origin")
        return checkout

    def without_default_branch(self):
        """An origin, no origin/HEAD and no origin/main, so common.base_ref can't tell the default branch."""
        checkout = self.create_repo("no-default")
        fixtures.git(self.sandbox, checkout, "update-ref", "-d", "refs/remotes/origin/main")
        return checkout

    def assertRefused(self, path, line):
        before = self.config_file().read_bytes()
        result = self.on_terminal("repos", "add", str(path))
        self.assertExit(result, 2)
        self.assertEqual(result.stderr, f"{line}\n")
        self.assertNotIn("[y/N]", result.stdout)
        self.assertEqual(self.config_file().read_bytes(), before)

    def test_given_a_folder_without_git_or_a_checkout_without_an_origin_when_added_then_the_steps_are_named(self):
        for make in (self.plain_folder, self.without_origin):
            with self.subTest(make.__name__):
                path = make()
                self.assertRefused(path, f"improve: {REFUSAL.format(path=path)}")
                self.assertFalse((self.sandbox.state / "folders").exists())

    def test_given_an_origin_and_no_default_branch_when_added_then_the_line_says_how_to_set_it(self):
        path = self.without_default_branch()
        self.assertRefused(path, f"{path} can't be read: {NO_DEFAULT}")

    def test_given_a_listed_path_that_lacks_git_when_added_again_then_it_is_already_configured(self):
        folder = self.plain_folder()
        self.sandbox.write_config([self.repo, folder], self.marketplace)
        self.assertRefused(folder, f"{folder} is already configured as {folder}")

    def test_given_an_origin_that_is_a_path_on_this_machine_when_added_then_it_is_configured(self):
        # Given
        app = self.create_repo()
        fixtures.git(self.sandbox, app, "remote", "set-url", "origin", str(fixtures.bare_path(self.sandbox, APP)))

        # When
        result = self.on_terminal("repos", "add", str(app))

        # Then
        self.assertExit(result, 0)
        self.assertIn(str(app), self.config()["repos"])
        self.assertIn(f"{APP}  ordinary  {app}\n", self.improve("repos").stdout)

    def install(self, *paths):
        return self.run_command(INSTALL, ["--repos", *map(str, paths), "--yes"])

    def assertInstallRefused(self, path):
        before = self.config_file().read_bytes()
        result = self.install(path)
        self.assertExit(result, 1)
        self.assertIn(f"error: {REFUSAL.format(path=path)}", result.stderr.splitlines())
        self.assertEqual(self.config_file().read_bytes(), before)

    def test_given_a_folder_without_git_or_a_checkout_without_an_origin_when_installed_then_nothing_is_written(self):
        for make in (self.plain_folder, self.without_origin):
            with self.subTest(make.__name__):
                self.assertInstallRefused(make())

    def test_given_a_listed_path_that_lacks_git_when_named_to_the_installer_then_it_is_refused(self):
        folder = self.plain_folder()
        text = self.config_file().read_text(encoding="utf-8")
        listed = f"repos = [{json.dumps(str(self.repo))}]"
        self.assertIn(listed, text)
        self.config_file().write_text(
            text.replace(listed, f"repos = {json.dumps([str(self.repo), str(folder)])}") + folder_table(folder),
            encoding="utf-8")
        self.assertInstallRefused(folder)

    def test_given_an_origin_and_no_default_branch_when_installed_then_it_is_added_and_the_listing_says_so(self):
        path = self.without_default_branch()

        result = self.install(path)

        self.assertExit(result, 0)
        self.assertIn(str(path), self.config()["repos"])
        self.assertIn(f"{path.name}  unknown  {path}; can't be read: {NO_DEFAULT}", self.improve("repos").stdout)


class FolderEntryTests(AnyRepoTestCase):
    """A config.toml that already holds a folder."""

    def setUp(self):
        super().setUp()
        self.folder = self.sandbox.root / "work" / "notes"
        self.folder.mkdir(parents=True)
        (self.folder / "notes.md").write_text("Notes.\n", encoding="utf-8")
        text = self.config_file().read_text(encoding="utf-8")
        self.assertIn(f"repos = [{json.dumps(str(self.repo))}]", text)
        text = text.replace(f"repos = [{json.dumps(str(self.repo))}]",
                            f"repos = {json.dumps([str(self.repo), str(self.folder)])}")
        self.config_file().write_text(text + folder_table(self.folder), encoding="utf-8")
        self.store = self.sandbox.state / "folders" / "notes.git"

    def make_store(self):
        self.store.parent.mkdir(mode=0o700)
        fixtures.git(self.sandbox, self.sandbox.root, "init", "-q", "--bare", str(self.store))

    def test_given_a_folder_entry_when_the_repos_are_listed_then_it_cannot_be_read_for_need_of_an_origin(self):
        # Given
        self.make_store()

        # When
        result = self.improve("repos")

        # Then
        self.assertSucceeded(result)
        self.assertIn(f"notes  unknown  {self.folder}; can't be read: {UNREADABLE}", result.stdout.splitlines())
        self.assertIn(f"  plugin  {self.repo}\n", result.stdout)

    def test_given_a_folder_entry_with_and_without_a_store_when_removed_then_it_and_the_store_go(self):
        for stored in (True, False):
            with self.subTest(stored=stored):
                # Given
                self.setUp()
                if stored:
                    self.make_store()

                # When
                result = self.on_terminal("repos", "remove", str(self.folder))

                # Then
                self.assertExit(result, 0)
                self.assertEqual(tomllib.loads(self.config_file().read_text(encoding="utf-8"))["repos"],
                                 [str(self.repo)])
                self.assertFalse(self.store.exists())
                self.assertEqual((self.folder / "notes.md").read_text(encoding="utf-8"), "Notes.\n")

    def test_given_a_folder_entry_when_other_commands_and_the_hook_run_then_none_fails(self):
        for label, run in (
                ("improve", lambda: self.improve()),
                ("review --dry-run", lambda: self.improve("review", "--dry-run")),
                ("SessionStart", lambda: self.run_command(
                    HOOK_START, env=self.hook_env(), stdin=json.dumps({"hook_event_name": "SessionStart"})))):
            with self.subTest(label):
                result = run()
                self.assertExit(result, 0)
                self.assertNotIn("Traceback", result.stdout + result.stderr)


    def gain_an_origin(self):
        origin = fixtures.create_origin(self.sandbox, "notes")
        for arguments in (("init", "-q", "-b", "main"), ("add", "-A"), ("commit", "-q", "-m", "Start"),
                          ("remote", "add", "origin", str(origin)), ("push", "-q", "-u", "origin", "main")):
            fixtures.git(self.sandbox, self.folder, *arguments)

    def stored(self, number, state, reason, **fields):
        """An item of the folder with a fix, as an earlier version stored it."""
        change = {"branch": loop_branch("notes", number), "head": f"{number}" * 40, "head_date": None, "check": None,
                  "shown": None, "tests": None, "gate": None}
        return item_document(number, state, reason=reason, repo="notes", source="notes.md", change=change,
                             detail="An old detail", **fields)

    def listed_items(self):
        self.assertSucceeded(self.improve("--json"))
        return self.items()

    def test_given_a_folder_entry_whose_path_has_gained_an_origin_when_listed_then_it_is_a_git_repo(self):
        self.gain_an_origin()

        result = self.improve("repos")

        self.assertSucceeded(result)
        self.assertIn(f"notes  ordinary  {self.folder}", result.stdout.splitlines())

    def test_given_a_folder_entry_when_items_are_listed_then_the_line_names_it_as_unread(self):
        write_state(self.sandbox, self.stored(1, "done", "applied"))

        result = self.improve()

        self.assertSucceeded(result)
        self.assertIn("can't read notes; their items are shown as last seen", result.stdout.splitlines())

    def test_given_a_folder_entry_when_reviewed_then_the_review_says_it_was_not_available(self):
        self.add_session(S1, self.repo)

        result = self.review(S1, {"verdict": "clean"})

        self.assertIn("notes wasn't available to the review: needs git and an origin", result.stdout + result.stderr)

    def test_given_an_item_of_a_folder_entry_when_a_fix_is_confirmed_then_no_model_run_starts(self):
        self.seed("notes")

        result = self.on_terminal("fix", "1")

        self.assertExit(result, 1)
        self.assertIn("no fix run: notes couldn't be copied: needs git and an origin", result.stdout + result.stderr)
        self.assertEqual(self.sandbox.claude_runs(), [])

    def test_given_a_folder_entry_when_shipped_then_it_is_named_and_the_other_repo_ships(self):
        self.prepared_branch()
        self.status()

        result = self.on_terminal("ship")

        self.assertExit(result, 1)
        self.assertIn("notes: needs git and an origin", result.stdout + result.stderr)
        self.assertItem(self.item(1), state="done", reason="pushed")

    def test_given_folder_items_ready_to_apply_or_unsafe_when_listed_then_each_is_an_open_finding_again(self):
        brief_kept = {"place": "The steps", "change": "Say it once."}
        write_state(self.sandbox,
                    self.stored(1, "waiting", "ready-to-apply", brief=brief_kept, approval={"at": "2026-12-20"}),
                    self.stored(2, "blocked", "unsafe-file", brief=brief_kept))
        before = date.today()

        items = self.listed_items()

        days = {day.isoformat() for day in (before, date.today(), datetime.now(timezone.utc).date())}
        for number in ("1", "2"):
            with self.subTest(number=number):
                self.assertItem(items[number], state="open", reason=None, detail=None, change=None, approval=None,
                                brief=brief_kept)
                self.assertIn(items[number]["last_seen"], days)

    def test_given_applied_blocked_and_dismissed_folder_items_when_listed_then_they_stay(self):
        stored = [self.stored(1, "done", "applied"), self.stored(2, "blocked", "privacy"),
                  self.stored(3, "dismissed", None)]
        write_state(self.sandbox, *stored)

        items = self.listed_items()

        for item in stored:
            with self.subTest(state=item["state"]):
                self.assertItem(items[str(item["id"])], state=item["state"], reason=item["reason"],
                                change=item["change"])

    def test_given_a_blocked_folder_item_when_the_path_has_gained_an_origin_then_it_was_removed_outside(self):
        write_state(self.sandbox, self.stored(1, "blocked", "privacy"))
        self.gain_an_origin()

        self.assertItem(self.listed_items()["1"], state="done", reason="gone")

    def test_given_an_item_with_a_change_and_an_unreadable_entry_when_cleared_then_it_stays(self):
        write_state(self.sandbox, self.stored(1, "done", "applied"))

        self.on_terminal("clear", "1")

        self.assertIn("1", self.items())

    def test_given_a_backup_when_its_item_is_cleared_then_the_item_goes_and_the_backup_stays(self):
        self.gain_an_origin()
        item = self.stored(1, "done", "applied")
        write_state(self.sandbox, item)
        backup = self.sandbox.state / "backups" / f"1-{item['change']['head'][:12]}"
        backup.mkdir(parents=True, mode=0o700)

        result = self.on_terminal("clear", "1")

        self.assertExit(result, 0)
        self.assertNotIn("1", self.items())
        self.assertTrue(backup.is_dir())

    def test_given_a_store_when_the_entry_is_removed_then_the_question_names_it_and_no_branch_is_counted(self):
        self.make_store()
        write_state(self.sandbox, self.stored(1, "done", "applied"))
        backups = self.sandbox.state / "backups" / "1-111111111111"
        backups.mkdir(parents=True, mode=0o700)

        result = self.on_terminal("repos", "remove", str(self.folder))

        self.assertExit(result, 0)
        shown = result.stdout
        self.assertIn(f"{self.store} is deleted too.", shown.partition("[y/N]")[0].splitlines())
        self.assertIn("delete the loop's 1 item and 0 branches for it?", shown)
        self.assertIn("removed notes; deleted 1 item and 0 branches", shown.splitlines())
        for gone in ("--patch", "--undo", "couldn't delete its branches"):
            self.assertNotIn(gone, shown)
        self.assertFalse(self.store.exists())
        self.assertTrue(backups.is_dir())


class DamagedCheckoutTests(AnyRepoTestCase):
    """A configured checkout with an origin whose `.git` is empty or damaged has no default branch to tell; it does not
    lack git or an origin."""

    def empty_git(self, checkout):
        shutil.rmtree(checkout / ".git")
        (checkout / ".git").mkdir()

    def lose_head(self, checkout):
        (checkout / ".git" / "HEAD").unlink()

    def test_given_an_empty_or_damaged_git_directory_when_used_then_no_command_says_it_needs_an_origin(self):
        for damage in (self.empty_git, self.lose_head):
            with self.subTest(damage.__name__):
                # Given an item with a fix in the checkout.
                self.setUp()
                self.prepared_branch()
                self.status()
                damage(self.repo)

                # When
                repos = self.improve("repos")
                shown = "\n".join(self.shown())
                shipped = self.on_terminal("ship")

                # Then
                self.assertSucceeded(repos)
                self.assertIn("; can't be read: fatal: not a git repository", repos.stdout)
                self.assertIn(f"the change can't be read: {NO_DEFAULT}", shown)
                self.assertExit(shipped, 1)
                self.assertIn(f"{PLUGIN}: {NO_DEFAULT}", shipped.stdout + shipped.stderr)
                for output in (repos.stdout, shown, shipped.stdout + shipped.stderr):
                    self.assertNotIn("needs git and an origin", output)


class EnclosingRepositoryTests(AnyRepoTestCase):
    """A listed folder inside a repository is never taken for that repository."""

    def enclosed_entry(self):
        """A listed folder inside a repository that holds two refs of the loop's under the folder's name."""
        outer = self.create_repo("outer")
        folder = outer / "notes"
        folder.mkdir()
        self.sandbox.write_config([self.repo, folder], self.marketplace)
        self.config_file().write_text(self.config_file().read_text(encoding="utf-8") + folder_table(folder),
                                      encoding="utf-8")
        head = fixtures.git(self.sandbox, outer, "rev-parse", "HEAD")
        branch = loop_branch("notes")
        refs = ["refs/improvement-loop/incoming/old/notes/fix", fixtures.quarantine_ref("notes", branch)]
        for ref in refs:
            fixtures.git(self.sandbox, outer, "update-ref", ref, head)
        change = {"branch": branch, "head": head, "head_date": None, "check": None, "shown": None, "tests": None,
                  "gate": None}
        write_state(self.sandbox, item_document(1, "dismissed", repo="notes", change=change))
        return outer, folder, refs

    def assertLeftAlone(self, outer, folder, refs, log, commands):
        listed = fixtures.git(self.sandbox, outer, "for-each-ref", "--format=%(refname)", "refs/improvement-loop/")
        self.assertEqual(sorted(listed.split()), sorted(refs))
        inside = [call["argv"] for call in read_json_lines(log)
                  if any(word in (str(outer), str(folder)) for word in call["argv"])
                  and commands & set(call["argv"])]
        self.assertEqual(inside, [])
        self.assertNotRegex(self.worker_log(), r"could not list the refs|refused to delete")

    def test_given_a_folder_entry_inside_a_repository_when_reviewed_then_none_of_its_refs_is_listed_or_deleted(self):
        outer, folder, refs = self.enclosed_entry()
        log = install_stub_git(self.sandbox.bin, self.sandbox.root)

        self.assertExit(self.improve("review"), 0)

        self.assertLeftAlone(outer, folder, refs, log, {"for-each-ref", "update-ref", "show-ref"})

    def test_given_a_folder_entry_inside_a_repository_when_a_good_repo_gets_a_fix_then_its_refs_are_not_listed(self):
        outer, folder, refs = self.enclosed_entry()
        number, branch = self.seed(), loop_branch(PLUGIN)
        log = install_stub_git(self.sandbox.bin, self.sandbox.root)

        self.prepare_fix(number, branch, commits=[commit(branch, {"docs/fix.md": "Fixed.\n"})])

        # A fetch from the folder would list the enclosing repository's refs as much as for-each-ref there does.
        self.assertLeftAlone(outer, folder, refs, log, {"for-each-ref", "update-ref", "show-ref", "fetch", "ls-remote"})


class RemovedCommandTests(AnyRepoTestCase):
    def test_given_apply_undo_or_patch_when_run_then_each_is_an_unknown_argument(self):
        cases = {("apply", "1"): "apply", ("apply", "1", "--undo"): "apply", ("apply",): "apply",
                 ("show", "1", "--patch"): "--patch"}
        for session in ({}, {"CLAUDECODE": "1"}):
            for arguments, argument in cases.items():
                with self.subTest(arguments=arguments, **session):
                    result = self.on_terminal(*arguments, **session)
                    self.assertExit(result, 2)
                    self.assertEqual(result.stderr, UNKNOWN.format(argument=argument))

    def test_given_the_help_when_read_then_it_mentions_no_apply_undo_patch_or_folder_without_git(self):
        result = self.improve("--help")

        self.assertSucceeded(result)
        self.assertNotRegex(" ".join(result.stdout.split()),
                            r"improve apply|--undo|--patch|folder without git|fix for a folder")


class FolderSessionTests(sessions_tests.SessionsTestCase):
    """A session that worked only in a place the loop no longer reviews."""

    def add_folder_entry(self, folder):
        text = self.config.read_text(encoding="utf-8")
        listed = f"repos = {json.dumps([str(self.api)])}"
        self.assertIn(listed, text)
        text = text.replace(listed, f"repos = {json.dumps([str(self.api), str(folder)])}")
        self.config.write_text(text + folder_table(folder), encoding="utf-8")

    def test_given_changed_files_in_a_folder_without_git_when_listed_then_no_repo_is_found(self):
        # Given a file of the folder that changed while the session ran.
        folder = self.sandbox.root / "notes"
        folder.mkdir()
        (folder / "notes.md").write_text("Notes.\n", encoding="utf-8")
        sessions_tests.set_mtime(folder / "notes.md", self.ago(hours=4))
        self.add_folder_entry(folder)
        self.commit(self.api, "By hand", self.end)
        only, control = self.saved_session(folder), self.saved_session(self.api)

        # When / Then
        self.assertVerdicts(self.dry_run(), {"folder": (only, sessions_tests.NO_REPO),
                                             "control": (control, sessions_tests.WOULD_REVIEW)})

    def test_given_a_listed_checkout_without_a_known_default_branch_when_listed_then_it_is_not_configured_work(self):
        for reason, lose in (("needs git and an origin", ("remote", "remove", "origin")),
                             (NO_DEFAULT, ("update-ref", "-d", "refs/remotes/origin/main"))):
            with self.subTest(reason):
                # Given commits in a listed checkout that lacks this.
                self.setUp()
                tools = self.new_repo("tools")
                self.git(tools, *lose)
                self.add_folder_entry(tools)
                self.commit(tools, "By hand", self.end)
                only = self.saved_session(tools)

                # When
                listing = self.dry_run()

                # Then
                self.assertVerdicts(listing, {"tools": (only, sessions_tests.NOT_CONFIGURED)})
                note = (f"note: the configured repo tools can't be read: {reason}, so a repo of this session that isn't "
                        "known to be added to the loop may be it")
                self.assertIn(note, self.details(listing, only))

    def test_given_a_listed_checkout_with_an_empty_git_directory_when_listed_then_the_note_names_the_branch(self):
        tools = self.new_repo("tools")
        shutil.rmtree(tools / ".git")
        (tools / ".git").mkdir()
        self.configure(self.api, tools)
        docs = self.new_repo("docs")
        self.commit(docs, "By hand", self.end)
        session = self.saved_session(docs)

        listing = self.dry_run()

        self.assertVerdicts(listing, {"elsewhere": (session, sessions_tests.NOT_CONFIGURED)})
        self.assertIn(f"note: the configured repo tools can't be read: {NO_DEFAULT}, so a repo of this session that "
                      "isn't known to be added to the loop may be it", self.details(listing, session))

    def test_given_a_listed_plugin_without_an_origin_when_listed_then_it_makes_no_other_session_worth_a_review(self):
        plugin = self.new_repo("tools", {"plugin.json": "{}\n"})
        self.git(plugin, "remote", "remove", "origin")
        self.add_folder_entry(plugin)
        docs = self.new_repo("docs")
        self.commit(docs, "By hand", self.end)
        session = self.saved_session(docs)

        self.assertVerdicts(self.dry_run(), {"elsewhere": (session, sessions_tests.NOT_CONFIGURED)})


class OutsideSuggestionTests(items_tests.ReviewTestCase):
    def test_given_a_file_outside_the_configured_repos_when_reviewed_then_its_suggestion_is_recorded_and_shown(self):
        # Given / When
        self.review(S1, self.noted(finding(
            "The skill repeats a step.", target=str(self.repo), source="README.md", brief=brief(),
            suggestions=[{"source": SKILL, "change": "Drop the second step there.", "needed": "yes"}])))

        # Then
        self.assertEqual([entry["source"] for entry in self.item(1)["suggestions"]], [SKILL])
        shown = [line.strip() for line in self.shown()]
        self.assertIn("1.1 strongly suggested by a review (untrusted), outside the repos you added, so the loop won't "
                      f"make it: {SKILL}", shown)
        self.assertIn("Drop the second step there.", shown)


if __name__ == "__main__":
    unittest.main()
