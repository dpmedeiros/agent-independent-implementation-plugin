"""Acceptance tests for reads that fail, are refused or pass a limit, in folders the loop tracks without git (part C of
Release 4.3): such a read never counts as "nothing there" or "nothing wrong".

They run loop/improve.py and loop/install.py as subprocesses. The requirements are the rules K10, K12, K14 to K16, K32,
K33, K35 and K36 in docs/design/improvement-loop-release-4.md, and R3-19 and R3-20 in
docs/design/improvement-loop-redesign.md: a git command the loop runs in a folder it doesn't own has no transport and no
lazy fetch, and every read of an agent's fix has a limit.
"""

import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import folder_fixtures as folders  # noqa: E402
import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import (  # noqa: E402
    REAL_GIT, fsmonitor_settings, install_stub_git, patched_command, read_json_lines, run, write_executable,
)
from test_loop_acceptance import IMPROVE, INSTALL, MEASURED_COMMAND, loop_branch, private_terms  # noqa: E402
import test_loop_apply_acceptance as apply_tests  # noqa: E402
from test_loop_apply_acceptance import APPLIED, NO_BACKUP, SMALL  # noqa: E402
import test_loop_folders_acceptance as folder_tests  # noqa: E402
from test_loop_folders_acceptance import BASE_FILES, NOTES, NOTES_FIX, READY, UNSAFE  # noqa: E402
from test_loop_items_acceptance import S1, S2, commit  # noqa: E402

BOUNDED = {"GIT_ALLOW_PROTOCOL": "/" * 4096, "GIT_NO_LAZY_FETCH": "1"}
OLD = {"last_seen": "2026-01-01", "updated": "2026-01-01T00:00:00+00:00"}
AS_ROOT = os.geteuid() == 0


class HostileRepositoryTests(folder_tests.FolderTestCase):
    """O38, R3-19: the `.git` of a folder without an origin may be anyone's, and no command there runs its programs."""

    def hostile_repository(self, name):
        """A repository whose ignore rules are a missing object, which git asks a remote of its own for. The program
        that serves the remote leaves a line in `contacts`."""
        folder = self.without_origin(name, {".gitignore": "*.log\n", "notes.md": "Notes.\n"})
        rules = self.git(folder, "rev-parse", "HEAD:.gitignore").strip()
        self.git(folder, "update-index", "--skip-worktree", ".gitignore")
        (folder / ".gitignore").unlink()
        (folder / ".git" / "objects" / rules[:2] / rules[2:]).unlink()
        self.promise_missing_objects(folder)
        return folder

    def promise_missing_objects(self, folder):
        """Make the repository a partial clone whose remote is served by a program that leaves a line in `contacts`."""
        program = self.sandbox.root / "serve"
        write_executable(program, f"#!/bin/sh\necho contacted >> {shlex.quote(str(self.contacts))}\nexit 1\n")
        for key, value in (("core.repositoryFormatVersion", "1"), ("extensions.partialClone", "objects"),
                           ("remote.objects.promisor", "true"), ("remote.objects.partialclonefilter", "blob:none"),
                           ("remote.objects.url", str(folder)), ("remote.objects.uploadpack", str(program)),
                           ("core.sshCommand", str(program))):
            self.git(folder, "config", key, value)

    def test_given_a_repository_with_a_program_for_missing_objects_when_the_loop_uses_it_then_it_never_runs(self):
        # Given two such repositories, whose ignore rules can't be had without their programs (K10).
        self.contacts = self.sandbox.root / "contacts"
        folder, added = self.hostile_repository("tools"), self.hostile_repository("other-tools")
        sha = self.git(folder, "rev-parse", ":.gitignore").strip()
        stored = folder / ".git" / "objects" / sha[:2] / sha[2:]
        run([REAL_GIT, "-C", str(folder), "cat-file", "blob", sha], self.sandbox.env())
        self.assertTrue(self.contacts.exists(), "the fixture is dead: git asked the remote for nothing")
        other = self.new_folder("other-notes")
        self.configure(folder, other)
        self.seed("tools")
        self.prepare({"notes.md": "Better.\n"}, 1, "tools", {"notes.md": "Notes.\n"})

        def refused(code, *command):
            result = self.on_terminal(*command)
            self.assertExit(result, code)
            self.assertIn("can't be read", result.stdout + result.stderr)

        def with_the_object():
            stored.parent.mkdir(exist_ok=True)
            here = self.without_origin("same-rules", {".gitignore": "*.log\n"}, "elsewhere")
            stored.write_bytes((here / ".git" / "objects" / sha[:2] / sha[2:]).read_bytes())

        def applied():
            with_the_object()
            self.assertExit(self.on_terminal("apply", "1"), 0)

        def not_undone():
            stored.unlink()
            refused(1, "apply", "1", "--undo")
            self.assertEqual((folder / "notes.md").read_text(encoding="utf-8"), "Better.\n")

        # When / Then
        for label, use in (
                ("add", lambda: refused(2, "repos", "add", added)),
                ("install", lambda: self.assertExit(self.install(folder, added), 1)),
                ("list the repos", lambda: self.improve("repos")),
                ("review", lambda: self.clean_review(S1, cwd=other)),
                ("list", self.status), ("show", self.shown),
                ("apply without the object", lambda: refused(1, "apply", "1")),
                ("apply", applied),
                ("undo without the object", not_undone),
                ("remove", lambda: self.assertExit(self.on_terminal("repos", "remove", folder), 0))):
            with self.subTest(label):
                self.contacts.unlink(missing_ok=True)
                use()
                self.assertFalse(self.contacts.exists(), "a program of the repository's ran")

    def test_given_any_use_of_a_repository_when_git_runs_in_it_then_no_transport_or_lazy_fetch_is_allowed(self):
        # Given
        files = {".gitignore": "*.log\n", "notes.md": "Notes.\n"}
        folder, added = self.without_origin("tools", files), self.without_origin("other-tools", files)
        for each in (folder, added):  # Their rules come from the index, so the loop must ask if they are there.
            self.git(each, "update-index", "--skip-worktree", ".gitignore")
            (each / ".gitignore").unlink()
        self.configure(folder)
        self.seed("tools")
        log = install_stub_git(self.sandbox.bin, self.sandbox.root)
        branch = loop_branch("tools")

        # When
        self.assertExit(self.on_terminal("repos", "add", added), 0)
        self.clean_review(S1, cwd=folder)
        self.prepare_fix(1, branch, commits=[commit(branch, {"new.md": "New.\n"})])
        self.assertExit(self.on_terminal("apply", "1"), 0)
        self.assertExit(self.on_terminal("apply", "1", "--undo"), 0)

        # Then
        loose, seen = set(), set()
        for call in read_json_lines(log):
            argv = call["argv"]
            place = argv[argv.index("-C") + 1] if "-C" in argv else call["cwd"]
            if Path(place) in (folder, added):
                seen.add((Path(place), *(word for word in ("ls-files", "check-ignore") if word in argv)))
                self.assertIn("core.hooksPath=/dev/null", argv)
                self.assertEqual(fsmonitor_settings(argv), [""])
                if {name: call["env"].get(name) for name in BOUNDED} != BOUNDED:
                    words = argv[argv.index("-C") + 2:] if "-C" in argv else argv
                    loose.add(" ".join(word for word in words if "=" not in word and word != "-c"))
        self.assertLessEqual({(folder, "ls-files"), (folder, "check-ignore"), (added, "ls-files")}, seen,
                             "the log has no git call in the folder")
        self.assertEqual(loose, set())

    def test_given_a_partial_checkout_with_unpeeled_packed_refs_when_reviewed_then_deleting_staging_runs_nothing(self):
        # Given a leftover staging ref, packed beside a tag of a missing object in a file that says nothing about peeled
        # tags: deleting the ref rewrites the file, and git then reads the tag's object to peel it.
        folder = self.without_origin("tools", {"notes.md": "Notes.\n"})
        self.configure(repos=(folder,))
        self.contacts = self.sandbox.root / "contacts"
        self.promise_missing_objects(folder)
        staging = "refs/improvement-loop/incoming/old/tools/fix"
        packed = f"{self.git(folder, 'rev-parse', 'HEAD')} {staging}\n{'1' * 40} refs/tags/gone\n"
        (folder / ".git" / "packed-refs").write_text(packed, encoding="utf-8")
        control = self.sandbox.root / "control"
        shutil.copytree(folder, control)
        run([REAL_GIT, "-C", str(control), "update-ref", "-d", staging], self.sandbox.env())
        if not self.contacts.exists():
            self.skipTest("this git fetches nothing while it peels, so it can't show the fault")
        self.contacts.unlink()

        # When
        self.assertExit(self.improve("review"), 0)

        # Then
        self.assertFalse(self.contacts.exists(), "a program of the repository's ran")
        self.assertEqual(self.git(folder, "for-each-ref", "refs/improvement-loop/incoming/"), "")

    def test_given_a_configured_checkout_when_any_command_but_ship_uses_it_then_every_git_call_there_is_bounded(self):
        """`improve ship` fetches by design and is not run here. Two other kinds of call are not bounded this way, and
        each is named below: the clone's fetch and the import of a fix."""
        # Given
        files = {".gitignore": "*.log\n", "notes.md": "Notes.\n"}
        folder, added = self.without_origin("tools", files), self.without_origin("other-tools", files)
        for each in (folder, added):
            self.git(each, "remote", "add", "origin", f"https://github.com/loop-tester/{each.name}.git")
            self.git(each, "update-ref", "refs/remotes/origin/main", "HEAD")
            self.git(each, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        self.configure(repos=(folder,))
        self.seed("tools")
        head = self.git(folder, "rev-parse", "HEAD")
        held = self.git(folder, "commit-tree", "HEAD^{tree}", "-p", head, "-m", "Held")
        log = install_stub_git(self.sandbox.bin, self.sandbox.root)
        # The clone's fetch runs in the clone and names the checkout. Its upload-pack command bounds the checkout's side.
        upload_pack = "--upload-pack=" + " ".join(f"{name}={value}" for name, value in BOUNDED.items())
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
                words = [word for word in words if word != "--git-dir=."]
                bounded = {name: env.get(name) for name in BOUNDED} == BOUNDED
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

        def leave_staging():
            self.git(folder, "update-ref", "refs/improvement-loop/incoming/old/tools/fix", head)

        def succeeded(*command):
            self.assertExit(self.on_terminal(*command), 0)

        def ran(*command):
            """Run a command whose answer doesn't matter here, such as one that refuses a git repo's item."""
            result = self.on_terminal(*command)
            self.assertNotIn("Traceback", result.stdout + result.stderr)

        def reviewed():
            leave_staging()
            self.clean_review(S1, cwd=folder)

        def fixed():
            leave_staging()
            branch = loop_branch("tools")
            self.prepare_fix(1, branch, commits=[commit(branch, {"new.md": "New.\n"})])

        def cleared():
            self.git(folder, "update-ref", fixtures.quarantine_ref("tools", loop_branch("tools", 2)), held)
            (number,) = [item["id"] for item in self.status()["items"] if item["id"] != 1]
            succeeded("clear", number)

        def cleaned_up():
            branch = loop_branch("tools", 3)
            self.git(folder, "update-ref", fixtures.quarantine_ref("tools", branch), held)
            self.add_fix_item(9, branch, held, "tools", state="done", reason="shipped", **OLD)
            self.assertExit(self.improve("review"), 0)

        def removed():
            self.git(folder, "update-ref", fixtures.quarantine_ref("tools", loop_branch("tools", 4)), held)
            leave_staging()
            succeeded("repos", "remove", folder)

        # When
        for step, command in (
                ("repos add", lambda: succeeded("repos", "add", added)),
                ("repos", lambda: self.assertExit(self.improve("repos"), 0)),
                ("review --dry-run", lambda: self.assertExit(self.improve("review", "--dry-run"), 0)),
                ("review", reviewed), ("fix", fixed), ("list", self.status),
                ("show", lambda: self.shown(1)), ("show --detail", lambda: self.shown(1, "--detail")),
                ("show --patch", lambda: ran("show", 1, "--patch")), ("apply", lambda: ran("apply", 1)),
                ("report", lambda: ran("report")), ("review --auto", lambda: ran("review", "--auto")),
                ("dismiss", lambda: self.dismiss(1)), ("clear", cleared), ("cleanup", cleaned_up),
                ("install", lambda: self.assertExit(self.install(folder), 0)), ("repos remove", removed)):
            with self.subTest(step):
                use(step, command)

        # Then
        writers = {"review", "fix", "dismiss", "clear", "cleanup", "repos remove"}
        self.assertLessEqual({(step, "update-ref") for step in writers}, seen, "a step deleted or wrote no ref")
        self.assertEqual(self.git(folder, "for-each-ref", "refs/improvement-loop/"), "")
        self.assertIn("fetch", [word for word, *_ in imports], "no fix was imported")
        self.assertEqual({tuple(settings) for _, *settings in imports}, {(True, "1", "/dev/null")})
        self.assertEqual(sorted(loose), [])


class LargeFixTests(folder_tests.FolderTestCase):
    """R3-20, K12, K33: a fix is measured before it is read."""

    def fix_of_tree(self, entries, number=1):
        """Leave a fix whose top tree has these entries besides the base's."""
        store = self.store()
        tree = folders.raw_tree(self.sandbox, store, sorted(
            [*folders.tree_entries(self.sandbox, store, self.snapshot()), *entries],
            key=lambda entry: entry[1] + ("/" if entry[0] == "40000" else "")))
        branch = loop_branch(NOTES, number)
        head = folders.commit_tree(self.sandbox, store, fixtures.quarantine_ref(NOTES, branch), tree, self.snapshot())
        self.add_fix_item(number, branch, head)

    def zeros(self, size):
        path = self.sandbox.root / "zeros"
        with open(path, "wb") as file:
            file.truncate(size)
        return folders.store_git(self.sandbox, self.store(), "hash-object", "-w", str(path)).decode().strip()

    def assertLoadStaysSmall(self, limit):
        """List the items, and check the most memory that improve or any git it started took."""
        measured = self.sandbox.root / "peak-memory"
        result = run([sys.executable, "-c", MEASURED_COMMAND, str(measured), *self.improve_command()],
                     env=self.sandbox.env(), cwd=self.sandbox.root, timeout=50)
        self.assertExit(result, 0)
        self.assertLess(int(measured.read_text(encoding="utf-8")) // folders.MIB, limit, "the peak memory in MiB")

    def test_given_a_small_fix_when_listed_then_the_measure_leaves_room(self):
        self.prepare(NOTES_FIX)
        self.assertLoadStaysSmall(75)
        self.assertState(1, *READY)

    def test_given_300_mib_of_zeros_that_pack_small_when_listed_then_the_fix_is_blocked_unread_each_time(self):
        # Given
        self.take_snapshot()
        self.fix_of_tree([("100644", f"zeros-{number}", self.zeros(50 * folders.MIB + number)) for number in range(6)])

        # When / Then the second load finds the item blocked.
        for load in ("first", "second"):
            with self.subTest(load=load):
                self.assertLoadStaysSmall(150)
                self.assertState(1, *UNSAFE)

    def test_given_a_file_of_300_mib_that_a_fix_only_deletes_or_replaces_when_listed_then_it_is_not_read(self):
        # Given a base no reader would have made, so that the old side of a change is the large one.
        self.take_snapshot()
        store = self.store()
        entries = [*folders.tree_entries(self.sandbox, store, self.snapshot()),
                   ("100644", "zeros", self.zeros(300 * folders.MIB))]
        tree = folders.raw_tree(self.sandbox, store, sorted(entries, key=lambda entry: entry[1]))
        base = folders.store_git(self.sandbox, store, "commit-tree", "-m", "Base.", tree).decode().strip()
        folders.store_git(self.sandbox, store, "update-ref", folders.SNAPSHOT, base)
        self.prepare({"zeros": None})

        # When / Then
        for load in ("first", "second"):
            with self.subTest(load=load):
                self.assertLoadStaysSmall(150)
                self.assertEqual(self.item(1)["state"], "blocked")

    def test_given_a_few_trees_that_name_a_million_files_when_listed_then_the_fix_is_blocked(self):
        # Given one tree of 1,000 files, named 1,000 times.
        self.take_snapshot()
        blob = folders.blob(self.sandbox, self.store(), "x\n")
        inner = folders.raw_tree(self.sandbox, self.store(), [("100644", f"{number:03}-{'n' * 96}", blob)
                                                              for number in range(1000)])
        outer = folders.raw_tree(self.sandbox, self.store(), [("40000", f"{number:03}-{'n' * 96}", inner)
                                                              for number in range(1000)])
        self.fix_of_tree([("40000", "many", outer)])

        # When / Then
        for load in ("first", "second"):
            with self.subTest(load=load):
                self.assertLoadStaysSmall(300)
                self.assertIn((self.item(1)["state"], self.item(1)["reason"]), (UNSAFE, ("blocked", "too-large")))


class LimitedFixByHandTests(folder_tests.FolderTestCase):
    """K16: a blocked fix made by hand closes, whichever limit blocked it, when what it changes can be read."""

    def assertClosesByHand(self, changes, *reasons):
        """The item is blocked for one of the reasons, also by the next load, until the folder has the changes."""
        for _ in range(2):
            self.status()
            self.assertIn((self.item(1)["state"], self.item(1)["reason"]), [("blocked", reason) for reason in reasons])
        folders.write_folder(self.repo, changes)
        self.status()
        self.assertState(1, *APPLIED)

    def test_given_a_fix_past_a_limit_of_the_whole_folder_when_made_by_hand_then_it_closes(self):
        size = sum(len(data) for _, data in folders.as_entries(BASE_FILES).values())
        cases = {"1,000 files": {f"many/{number}.txt": "" for number in range(1000 - len(BASE_FILES))},
                 "16 MiB": {**{f"large/{number}.txt": b"z" * folders.MIB for number in range(15)},
                            "large/rest.txt": b"z" * (folders.MIB - size)}}
        for label, more in cases.items():
            with self.subTest(at=label):
                # Given a folder at the limit, and a fix that adds one small file.
                self.setUp()
                folders.write_folder(self.repo, more)
                self.take_snapshot({**BASE_FILES, **more})
                self.prepare({"one-more.md": "New.\n"})

                # When / Then
                self.assertClosesByHand({"one-more.md": "New.\n"}, UNSAFE[1])

    def test_given_a_fix_whose_check_ran_out_of_time_when_made_by_hand_then_it_closes(self):
        # Given
        self.prepare(NOTES_FIX)
        install_stub_git(self.sandbox.bin, self.sandbox.root, {"words": ["log"], "sleep": 5})
        checked = run(patched_command({"loop.checks.COMMAND_SECONDS": 2}, IMPROVE), self.sandbox.env(),
                      cwd=self.sandbox.root)
        self.assertExit(checked, 0)
        self.sandbox.install_tools(("git",))

        # When / Then
        self.assertClosesByHand(NOTES_FIX, "too-large")


class UncheckedFixTests(apply_tests.ApplyTestCase):
    """K14, K33: `apply` writes only a fix whose current check says it may."""

    # What the checks and the reads of a fix run in the store or the folder.
    COMMANDS = ("cat-file", "diff-tree", "ls-tree", "read-tree", "rev-list", "rev-parse", "log", "diff", "show",
                "check-ignore", "for-each-ref")

    def assertRefusedUnwritten(self, result, before):
        self.assertIn(result.returncode, (1, 2), result.stdout + result.stderr)
        self.assertEqual(folders.entries_of(self.repo, git=True), before)
        self.assertEqual(self.in_backups(), {})

    def bad_fixes(self):
        """Fixes that no check may let through."""
        return {"an unsafe one": {".gitignore": "*.txt\n", "notes.md": "Better.\n"},
                "a private one": {"notes.md": private_terms()["jira key"] + "\n"}}

    def test_given_a_git_command_that_fails_when_applied_then_no_fix_is_written_without_its_check(self):
        for label, changes in self.bad_fixes().items():
            for word in self.COMMANDS:
                with self.subTest(fix=label, fails=word):
                    # Given
                    self.setUp()
                    self.refill(BASE_FILES)
                    self.git(self.repo, "init", "-q")
                    self.ready_in_place(changes)
                    before = folders.entries_of(self.repo, git=True)
                    install_stub_git(self.sandbox.bin, self.sandbox.root, {"words": [word], "fail": "fatal: broken"})

                    # When / Then
                    self.assertRefusedUnwritten(self.apply(), before)

                    # And the failure left no check that lets a later run write it.
                    self.sandbox.install_tools(("git",))
                    self.assertRefusedUnwritten(self.apply(), before)
                    self.assertEqual(self.item(1)["state"], "blocked")

    def ready_in_place(self, changes):
        self.head = self.prepare(changes, files=BASE_FILES)

    def test_given_a_git_command_that_hangs_when_applied_then_no_fix_is_written_without_its_check(self):
        limits = {"loop.folders.GIT_SECONDS": 2, "loop.checks.COMMAND_SECONDS": 2}
        for word in ("cat-file", "check-ignore", "log"):
            with self.subTest(hangs=word):
                # Given
                self.setUp()
                self.refill(BASE_FILES)
                self.git(self.repo, "init", "-q")
                self.ready_in_place(self.bad_fixes()["a private one"])
                before = folders.entries_of(self.repo, git=True)
                install_stub_git(self.sandbox.bin, self.sandbox.root, {"words": [word], "sleep": 5})

                # When
                result = self.on_terminal(command=patched_command(limits, IMPROVE, "apply", "1"),
                                          IMPROVEMENT_LOOP_SCAN_TIMEOUT="2")

                # Then
                self.assertRefusedUnwritten(result, before)
                self.sandbox.install_tools(("git",))
                self.assertRefusedUnwritten(self.apply(), before)

    def test_given_a_safe_fix_whose_check_cannot_run_when_applied_then_it_waits_for_the_check(self):
        # Given
        self.ready(SMALL, BASE_FILES)
        before = folders.entries_of(self.repo, git=True)
        install_stub_git(self.sandbox.bin, self.sandbox.root, {"words": ["log"], "fail": "fatal: broken"})

        # When
        result = self.apply()

        # Then
        self.assertRefusedUnwritten(result, before)
        self.assertNotAsked(result)
        self.assertNotEqual(self.item(1)["state"], "done")

        # And once it can, the fix applies.
        self.sandbox.install_tools(("git",))
        self.assertExit(self.apply(), 0)
        self.assertState(1, *APPLIED)

    def test_given_an_unsafe_fix_made_and_taken_back_by_hand_when_applied_then_it_is_refused(self):
        for checked in (True, False):
            with self.subTest(checked_before_it_was_made=checked):
                # Given
                self.setUp()
                self.ready({".gitignore": "*.txt\n"}, BASE_FILES)
                if checked:
                    self.status()
                    self.assertState(1, *UNSAFE)
                folders.write_folder(self.repo, {".gitignore": "*.txt\n"})
                self.status()
                self.assertState(1, *APPLIED)
                folders.write_folder(self.repo, {".gitignore": None})
                before = folders.entries_of(self.repo)

                # When
                result = self.apply()

                # Then
                self.assertRefusedUnwritten(result, before)
                self.assertNotAsked(result)
                self.assertUnwritten(self.undo(), 1, before, NO_BACKUP)

    def test_given_a_check_that_goes_or_turns_unsafe_while_it_asks_when_answered_yes_then_nothing_is_written(self):
        def checks_of(item):
            check = item["change"]["check"]
            return {"none": None, "unsafe": {**check, "status": UNSAFE[1], "detail": "it changes .gitignore"},
                    "older rules": {**check, "rules": check["rules"] - 1}}

        for name in ("none", "unsafe", "older rules"):
            with self.subTest(check=name):
                # Given
                self.setUp()
                self.ready(SMALL, BASE_FILES)
                self.status()
                item = self.item(1)
                before = folders.entries_of(self.repo, git=True)
                waiting = self.start_and_wait("apply", "1")

                # When
                self.edit_item(1, change={**item["change"], "check": checks_of(item)[name]})
                result = waiting.answer("y\n")

                # Then
                self.assertRefusedUnwritten(result, before)

    def test_given_an_applied_fix_whose_check_is_gone_or_unsafe_when_undone_then_the_folder_is_restored(self):
        for name in ("none", "unsafe"):
            with self.subTest(check=name):
                # Given
                self.setUp()
                starts, _ = self.ready(SMALL, BASE_FILES)
                self.assertExit(self.apply(), 0)
                change = self.item(1)["change"]
                check = None if name == "none" else {**change["check"], "status": UNSAFE[1]}
                self.edit_item(1, change={**change, "check": check})

                # When / Then
                self.assertExit(self.undo(), 0)
                self.assertEqual(self.contents(), starts)

    # Paths with a part that K10 skips

    def fix_below(self, parts, content, **fields):
        """Leave a fix that adds a file at this path, whatever its parts, and nothing else."""
        self.take_snapshot()
        store = self.store()
        sha, mode = folders.blob(self.sandbox, store, content), "100644"
        for part in reversed(parts[1:]):
            sha, mode = folders.raw_tree(self.sandbox, store, [(mode, part, sha)]), "40000"
        tree = folders.raw_tree(self.sandbox, store, sorted(
            [*folders.tree_entries(self.sandbox, store, self.snapshot()), (mode, parts[0], sha)],
            key=lambda entry: entry[1]))
        branch = loop_branch(NOTES, 1)
        self.head = folders.commit_tree(self.sandbox, store, fixtures.quarantine_ref(NOTES, branch), tree,
                                        self.snapshot())
        self.add_fix_item(1, branch, self.head, **fields)

    SKIPPED = ((".git", "description"), ("sub", ".GIT", "hooks", "x"), (folders.TEMPORARY, "x"),
               ("sub", folders.TEMPORARY, "deep", "x"))

    def test_given_a_fix_below_a_skipped_name_when_its_item_says_applied_then_apply_writes_nothing(self):
        for parts in self.SKIPPED:
            with self.subTest(path="/".join(parts)):
                # Given an item that an earlier load closed.
                self.setUp()
                self.fix_below(parts, "Theirs.\n", state="done", reason="applied")
                before = folders.entries_of(self.repo, git=True)

                # When
                result = self.apply()

                # Then
                self.assertRefusedUnwritten(result, before)
                self.assertNotAsked(result)

    def test_given_the_same_text_below_a_skipped_name_when_loaded_then_it_is_no_fix_applied_by_hand(self):
        for parts in self.SKIPPED:
            with self.subTest(path="/".join(parts)):
                # Given
                self.setUp()
                self.fix_below(parts, "The same.\n")
                folders.write_folder(self.repo, {"/".join(parts): "The same.\n"})

                # When
                self.status()

                # Then
                self.assertState(1, *UNSAFE)


class GitReposInReservedPlacesTests(folder_tests.FolderTestCase):
    """K2, K35: where a folder is refused, a git checkout with an origin is added as before."""

    def checkouts(self):
        home, claude = self.sandbox.home, self.sandbox.home / ".claude"
        moved = fixtures.create_checkout(self.sandbox, "dotfiles", {"a.txt": "A\n"})
        shutil.move(moved / ".git", home / ".git")
        plugin = fixtures.create_checkout(self.sandbox, "app", {"a.txt": "A\n"},
                                          str((claude / "plugins" / "marketplaces").relative_to(self.sandbox.root)))
        return {"the home directory": home, "in the Claude directory's plugins": plugin}

    def test_given_a_checkout_with_an_origin_when_added_or_installed_then_it_is_a_git_repo(self):
        for label, path in self.checkouts().items():
            for command, add in (("repos add", lambda: self.on_terminal("repos", "add", path)),
                                 ("install.py", lambda: self.run_command(INSTALL, ["--repos", str(path), "--yes"]))):
                with self.subTest(label, command=command):
                    # Given
                    self.configure()

                    # When
                    result = add()

                    # Then
                    self.assertExit(result, 0)
                    self.assertIn(str(path), self.config()["repos"])
                    self.assertNotIn("folder", self.table_of(path))
                    listed = self.improve("repos")
                    self.assertIn(f"{path.name}  ordinary  {path}\n", listed.stdout)


class FailedReadTests(apply_tests.ApplyTestCase):
    """K10, K15, K18, K36: a folder, a store or the backups that can't be read aren't empty."""

    def closed(self, path, mode=0):
        """Take these permissions from a path until the test's end or `chmod`."""
        path.chmod(mode)
        self.addCleanup(lambda: path.exists() and path.chmod(0o755))

    @unittest.skipUnless(apply_tests.modes_bind(), apply_tests.NEEDS_MODES)
    def test_given_a_directory_that_cannot_be_read_in_a_repository_when_used_then_the_folder_is_unreadable(self):
        files = {"docs/a.md": "A\n", "new/b.md": "B\n", "notes.md": "Notes.\n"}
        for name in ("docs", "new"):
            with self.subTest(directory=name, tracked=name == "docs"):
                # Given a repository in which only `docs` and notes.md are tracked, reviewed once and with a fix.
                self.setUp()
                folder = self.without_origin("tools", {path: files[path] for path in ("docs/a.md", "notes.md")})
                folders.write_folder(folder, files)
                other = self.new_folder("other-notes")
                self.configure(folder, other)
                self.prepare({"notes.md": "Better.\n"}, 1, "tools", files)
                self.status()
                snapshot, log = self.snapshot("tools"), len(self.worker_log())
                self.closed(folder / name)

                # When
                self.clean_review(S1, cwd=other)
                applied = self.on_terminal("apply", "1")

                # Then its files don't count as deleted.
                self.assertEqual(self.input_of(S1)["user_repos"], [str(other)])
                self.assertEqual(self.snapshot("tools"), snapshot)
                self.assertIn("tools", self.worker_log()[log:])
                self.assertExit(applied, 1)
                self.assertIn("can't be read", applied.stdout + applied.stderr)
                self.assertEqual((folder / "notes.md").read_text(encoding="utf-8"), "Notes.\n")

                # And the next run reads it again.
                (folder / name).chmod(0o755)
                self.clean_review(S2, cwd=other)
                self.assertEqual(self.input_of(S2)["user_repos"], [str(folder), str(other)])

    @unittest.skipIf(AS_ROOT, "root can read every folder")
    def test_given_backups_that_cannot_be_listed_when_cleaned_up_then_their_refs_stay_and_undo_works(self):
        for mode in (0o300, 0):
            with self.subTest(mode=oct(mode)):
                # Given an applied fix whose dismissal left the backup's ref as the only one that holds it.
                self.setUp()
                starts, _ = self.ready(SMALL, BASE_FILES)
                self.assertExit(self.apply(), 0)
                self.dismiss(1)
                refs = self.backup_refs()
                self.assertEqual(refs, {f"{folders.BACKUP_REFS}/{self.backup.name}": self.head})
                log = len(self.worker_log())
                self.closed(self.backups, mode)

                # When
                self.clean_review(S1)

                # Then
                self.assertEqual(self.backup_refs(), refs)
                self.assertRegex(self.worker_log()[log:], r"(?m)^.*backups.*$")
                self.backups.chmod(0o700)
                self.assertExit(self.undo(), 0)
                self.assertEqual(self.contents(), starts)

    @unittest.skipIf(AS_ROOT, "root can read every folder")
    def test_given_backups_that_cannot_be_searched_when_an_item_would_go_then_it_may_have_one_and_stays(self):
        def clear():
            self.assertExit(self.on_terminal("clear", "1"), 2)

        for label, use in {"cleared": clear, "cleaned up": lambda: self.clean_review(S1)}.items():
            with self.subTest(label):
                # Given an old dismissed item with a backup.
                self.setUp()
                self.ready(SMALL, BASE_FILES)
                self.assertExit(self.apply(), 0)
                self.dismiss(1)
                self.edit_item(1, **OLD)
                self.closed(self.backups)

                # When
                use()

                # Then
                self.assertIn("1", self.items())

    def test_given_a_store_that_git_cannot_read_when_listed_then_the_folder_is_named_as_unreadable(self):
        # Given
        self.ready(SMALL, BASE_FILES)
        self.status()
        before = self.item(1)
        config = self.store() / "config"
        kept = config.read_bytes()
        config.write_text("[core\n", encoding="utf-8")

        # When / Then
        self.assertEqual(self.status()["warnings"]["messages"], ["repo-unreadable"])
        self.assertEqual(self.item(1), before)
        config.write_bytes(kept)
        self.assertEqual(self.status()["warnings"]["messages"], [])

    def test_given_git_that_cannot_compare_snapshots_when_reviewed_then_no_run_gets_the_old_files(self):
        # Given a changed folder, and a git that can't say which tree a commit has.
        self.take_snapshot()
        folders.write_folder(self.repo, {"notes.md": "Changed since.\n"})
        write_executable(self.sandbox.bin / "git", "#!/bin/sh\ncase \"$*\" in *'^{tree}'*) exit 128;; esac\n"
                                                   f'exec {shlex.quote(REAL_GIT)} "$@"\n')
        other = self.new_folder("other-notes")
        self.configure(self.repo, other)

        # When
        self.clean_review(S1, cwd=other)

        # Then the folder is left out, or its clone has the new files.
        if str(self.repo) in self.input_of(S1)["user_repos"]:
            self.assertEqual(self.clone_files()["files"].get("notes.md"), "Changed since.\n")


if __name__ == "__main__":
    unittest.main()
