"""Acceptance tests for `improve apply`, its `--undo` and `improve show --patch`: what the loop writes to a folder
without git, and what it must never lose, change or write outside it (part C of Release 4.3).

They run loop/improve.py as a subprocess, on stores that folder_fixtures.py builds, so no review runs. The requirements
are the rules K12 to K16, K31 and K32 and the rows R4-A42 to R4-A45, R4-A51 and R4-A52 in
docs/design/improvement-loop-release-4.md. killed_step stops a run just before a chosen step, or runs a script there.

The files are compared by their bytes and permission bits. `starts` are a folder's files as the fix's base has them and
`targets` as the fix has them.
"""

import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import folder_fixtures as folders  # noqa: E402
import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import REAL_GIT, write_executable  # noqa: E402
from test_loop_acceptance import item_document, loop_branch, private_terms  # noqa: E402
import test_loop_folders_acceptance as folder_tests  # noqa: E402
from test_loop_folders_acceptance import (  # noqa: E402
    BASE_FILES, LOOP_REFS, MOST_STEPS, NOTES, NOTES_FIX, READY, UNSAFE_TEXT, joined,
)

STARTS = {**BASE_FILES, "data.bin": bytes(range(256)), "dos.txt": b"one\r\ntwo\r\n", "tail.txt": "no newline",
          "mode.sh": "#!/bin/sh\n"}
CHANGES = {
    "notes.md": NOTES_FIX["notes.md"], "docs/old.md": None, "new/deep/page.md": "A new page.\n",
    "new/tool.sh": (0o755, "#!/bin/sh\necho new\n"), "mode.sh": (0o755, "#!/bin/sh\n"),
    "data.bin": bytes(range(255, -1, -1)), "dos.txt": b"one\r\ntwo\r\nthree\r\n", "tail.txt": "still no newline",
}
# One edit, one deletion, one new file and one mode, for the cases that repeat a run many times.
SMALL = {"notes.md": NOTES_FIX["notes.md"], "docs/old.md": None, "new/page.md": "A new page.\n",
         "keep.txt": (0o755, "Kept.\n")}
TWO = {"a.md": "Better a.\n", "b.md": "Better b.\n"}
TWO_STARTS = {"a.md": "The a.\n", "b.md": "The b.\n", "keep.txt": "Kept.\n"}
APPLIED = ("done", "applied")
GONE = "the fix of #1 is gone"
NO_BACKUP = "#1 has no backup"
CHANGED = "#1 changed; nothing was applied"
RESTORED = "restored #1"


def merged(starts, changes):
    return folders.as_entries({**starts, **changes})


class ApplyTestCase(folder_tests.FolderTestCase):
    """A folder with one prepared fix, item 1."""

    def ready(self, changes=None, starts=None, name=NOTES, **fields):
        """Fill the folder with the starts and leave a fix for it. Return the starts and the targets."""
        starts = STARTS if starts is None else starts
        changes = CHANGES if changes is None else changes
        self.refill(starts)
        self.head = self.prepare(changes, name=name, files=starts, **fields)
        return folders.as_entries(starts), merged(starts, changes)

    def refill(self, files):
        for entry in self.repo.iterdir():
            shutil.rmtree(entry) if entry.is_dir() and not entry.is_symlink() else entry.unlink()
        folders.write_folder(self.repo, files)

    def contents(self):
        return folders.entries_of(self.repo)

    def apply(self, *options, typed="y\n", **env):
        return self.on_terminal("apply", "1", *options, typed=typed, **env)

    def undo(self, typed="y\n", **env):
        return self.apply("--undo", typed=typed, **env)

    @property
    def backups(self):
        return self.sandbox.state / "backups"

    @property
    def backup(self):
        return self.backups / f"1-{self.head[:12]}"

    def in_backups(self):
        return folders.entries_of(self.backups) if self.backups.exists() else {}

    def backup_refs(self):
        return self.store_refs(prefix=folders.BACKUP_REFS)

    def assertSays(self, result, *texts):
        shown = joined(result.stdout + result.stderr)
        for text in texts:
            self.assertIn(str(text), shown)

    def assertUnwritten(self, result, code, before, *said):
        """The command ended with the code, said this, and left the folder as it was, with no temporary file."""
        self.assertExit(result, code)
        self.assertSays(result, *said)
        self.assertEqual(self.contents(), before)

    def assertNoTemporaryFile(self):
        self.assertEqual(list(self.repo.rglob(folders.TEMPORARY)), [])

    def script(self, text):
        """A file for killed_step to run, which leaves a mark so a case can tell that its step was reached."""
        path, mark = self.sandbox.root / "step.py", self.sandbox.root / "step.ran"
        mark.unlink(missing_ok=True)
        path.write_text(f"import errno, os, subprocess\nFOLDER = {str(self.repo)!r}\nopen({str(mark)!r}, 'w').close()\n"
                        + text, encoding="utf-8")
        self.mark = mark
        return path

    def at(self, step, text):
        """The environment in which this Python runs just before the step, such as `write:1`."""
        return self.step_environment(STUB_STEP_SCRIPT=self.script(text), STUB_STEP_AT=step)

    def assertStepReached(self):
        self.assertTrue(self.mark.exists(), f"the step never came: {self.steps()}")

    def assertAtStartOrTarget(self, starts, targets):
        now = {path: entry for path, entry in self.contents().items() if Path(path).name != folders.TEMPORARY}
        for path in {*starts, *targets, *now}:
            self.assertIn(now.get(path), (starts.get(path), targets.get(path)), path)

    def finish_with(self, command, starts, targets):
        """Run `apply` or `--undo` after a run that stopped anywhere, and check what the folder and the item become."""
        backup = folders.entries_of(self.backup) if self.backup.is_dir() else None
        if command == "apply":
            self.assertExit(self.apply(), 0)
            self.assertEqual(self.contents(), targets)
            self.assertState(1, *APPLIED)
            self.assertEqual(folders.entries_of(self.backup),
                             backup or {path: starts[path] for path in SMALL if path in starts})
        elif backup is None:
            self.assertUnwritten(self.undo(), 1, starts, NO_BACKUP)
            return
        self.assertExit(self.undo(), 0)
        self.assertEqual(self.contents(), starts)
        self.assertState(1, *READY)
        self.assertNoTemporaryFile()
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.backup_refs(), {})


class ApplyTests(ApplyTestCase):
    """R4-A43 and R4-A51: applying a fix (K14, K31, K32)."""

    def test_given_a_fix_of_every_kind_when_applied_then_the_files_change_and_a_backup_holds_the_old_ones(self):
        # Given a file that also has a name outside the folder.
        starts, targets = self.ready()
        outside = self.sandbox.root / "outside.md"
        os.link(self.repo / "notes.md", outside)
        self.status()
        detail = self.item(1)["detail"]
        self.assertIn("changes files you merge yourself: ", detail or "")

        # When
        result = self.apply()

        # Then what it will do comes before the question.
        self.assertExit(result, 0)
        shown, question, done = result.stdout.partition("[y/N]")
        self.assertRegex(shown, rf"Apply #1 to ({NOTES}|{re.escape(str(self.repo))})\? $")
        for path in CHANGES:
            self.assertIn(path, shown)
        for path in set(STARTS) - set(CHANGES):
            self.assertNotIn(path, shown)
        self.assertTrue([line for line in shown.splitlines() if "mode.sh" in line and "755" in line], shown)
        self.assertIn(detail, shown)
        self.assertIn(f"applied #1; a backup of the files it changed is in {self.backup} for 14 days", done)

        # And only the fix's paths changed, through new files.
        self.assertEqual(self.contents(), targets)
        self.assertEqual(outside.read_bytes(), starts["notes.md"][1])
        self.assertEqual(self.in_backups(),
                         {f"{self.backup.name}/{path}": starts[path] for path in CHANGES if path in starts})
        self.assertState(1, *APPLIED)
        self.assertNoTemporaryFile()

        # And the fix keeps its ref, which no load makes another item.
        ref = fixtures.quarantine_ref(NOTES, loop_branch(NOTES, 1))
        self.assertEqual(self.store_refs(prefix=LOOP_REFS),
                         {ref: self.head, f"{folders.BACKUP_REFS}/{self.backup.name}": self.head})
        self.status()
        self.assertEqual(set(self.items()), {"1"})
        self.assertState(1, *APPLIED)

    def test_given_any_answer_but_yes_when_applying_or_undoing_then_nothing_changes(self):
        # Given
        starts, targets = self.ready()
        for typed in ("n\n", "\n"):
            with self.subTest(command="apply", typed=typed):
                self.assertUnwritten(self.apply(typed=typed), 1, starts)
                self.assertState(1, *READY)
                self.assertEqual((self.in_backups(), self.backup_refs()), ({}, {}))
        self.assertExit(self.apply(), 0)
        backup = self.in_backups()
        for typed in ("n\n", "\n"):
            with self.subTest(command="undo", typed=typed):
                result = self.undo(typed=typed)
                self.assertUnwritten(result, 1, targets)
                self.assertRegex(result.stdout, rf"Restore #1 in ({NOTES}|{re.escape(str(self.repo))})\? \[y/N\]")
                self.assertState(1, *APPLIED)
                self.assertEqual(self.in_backups(), backup)

    def test_given_no_person_or_a_run_in_progress_when_applying_or_undoing_then_it_refuses(self):
        # Given
        starts, targets = self.ready()
        for before, options in ((starts, ()), (targets, ("--undo",))):
            with self.subTest(options=options):
                # When / Then
                for result in (self.apply(*options, CLAUDECODE="1"), self.improve("apply", "1", *options),
                               self.on_terminal("apply", "1", *options, stdout_is_terminal=False)):
                    self.assertUnwritten(result, 2, before)
                    self.assertNotAsked(result)
                with self.held_run_lock():
                    self.assertUnwritten(self.apply(*options), 3, before)
                self.assertExit(self.apply(*options), 0)
        self.assertEqual(self.contents(), starts)

    # The permission bits

    def test_given_files_with_other_permission_bits_when_applied_and_undone_then_only_the_execute_bit_follows(self):
        # Given
        self.ready({"private.md": "Better.\n", "group.md": "Better.\n", "tool.sh": (0o755, "Tool.\n"),
                    "plain.sh": "Plain.\n", "removed.md": None, "added.md": "Added.\n"},
                   {"private.md": "Private.\n", "group.md": "Group.\n", "tool.sh": "Tool.\n",
                    "plain.sh": (0o755, "Plain.\n"), "removed.md": "Removed.\n"})
        modes = {"private.md": 0o600, "group.md": 0o664, "tool.sh": 0o600, "plain.sh": 0o700, "removed.md": 0o600}
        for path, mode in modes.items():
            (self.repo / path).chmod(mode)
        starts = self.contents()

        # When
        self.assertExit(self.apply(), 0)

        # Then
        self.assertEqual({path: mode for path, (mode, _) in self.contents().items()},
                         {"private.md": 0o600, "group.md": 0o664, "tool.sh": 0o700, "plain.sh": 0o600,
                          "added.md": 0o644})
        self.assertEqual({path: mode for path, (mode, _) in folders.entries_of(self.backup).items()}, modes)

        # And a deleted file comes back with the bits it had.
        self.assertExit(self.undo(), 0)
        self.assertEqual(self.contents(), starts)

    def test_given_a_strict_umask_when_applied_then_a_new_file_follows_it(self):
        # Given
        self.ready({"new.md": "New.\n", "new.sh": (0o755, "New.\n"), "notes.md": "Better.\n"})
        command = ["/bin/sh", "-c", 'umask 077; exec "$@"', "sh", *self.improve_command("apply", "1")]

        # When
        self.assertExit(self.on_terminal(command=command), 0)

        # Then
        self.assertEqual([self.contents()[path][0] for path in ("new.md", "new.sh", "notes.md")],
                         [0o600, 0o700, 0o644])

    # A folder that doesn't match

    def mismatches(self):
        """What can stand in the way of a fix that edits notes.md, deletes docs/old.md and adds new/page.md: for each,
        how it comes about and a path the refusal names."""
        outside = self.new_folder("outside", {"old.md": BASE_FILES["docs/old.md"], "notes.md": BASE_FILES["notes.md"],
                                              "guide.md": BASE_FILES["docs/guide.md"]}, "elsewhere")
        repo = self.repo

        def replace(path, make):
            def change():
                shutil.rmtree(repo / path) if (repo / path).is_dir() else (repo / path).unlink(missing_ok=True)
                make(repo / path)
            return change

        def write(files):
            return lambda: folders.write_folder(repo, files)

        return {
            "another file edited": (write({"docs/guide.md": "Mine.\n"}), "docs/guide.md"),
            "another file added": (write({"docs/mine.md": "Mine.\n"}), "docs/mine.md"),
            "another file deleted": (write({"docs/guide.md": None}), "docs/guide.md"),
            "another file's execute bit": (lambda: (repo / "docs/guide.md").chmod(0o755), "docs/guide.md"),
            "an edited path edited": (write({"notes.md": "Mine.\n"}), "notes.md"),
            "an edited path deleted": (write({"notes.md": None}), "notes.md"),
            "an edited path's execute bit": (lambda: (repo / "notes.md").chmod(0o755), "notes.md"),
            "a deleted path edited": (write({"docs/old.md": "Mine.\n"}), "docs/old.md"),
            "a file at a new path": (write({"new/page.md": "Mine.\n"}), "new/page.md"),
            "a file too large at a new path": (write({"new/page.md": b"x" * (folders.MIB + 1)}), "new/page.md"),
            "a credential at a new path": (write({"new/page.md": folder_tests.credential_line()}), "new/page.md"),
            "a file too large at an edited path": (write({"notes.md": b"x" * (folders.MIB + 1)}), "notes.md"),
            "a folder at a new path": (replace("new", lambda path: (path / "page.md").mkdir(parents=True)),
                                       "new/page.md"),
            "a folder at an edited path": (replace("notes.md", Path.mkdir), "notes.md"),
            "a pipe at a new path": (replace("new", lambda path: (path.mkdir(), os.mkfifo(path / "page.md"))),
                                     "new/page.md"),
            "a link at an edited path": (replace("notes.md", lambda path: path.symlink_to(outside / "notes.md")),
                                         "notes.md"),
            "a link to nothing at a new path": (
                replace("new", lambda path: (path.mkdir(), (path / "page.md").symlink_to(outside / "none"))),
                "new/page.md"),
            "a link above a deleted path": (replace("docs", lambda path: path.symlink_to(outside)), "docs/old.md"),
            "a link above a new path": (replace("new", lambda path: path.symlink_to(outside)), "new/page.md"),
            "a file the loop leaves out above a new path": (
                replace("new", lambda path: path.write_bytes(b"x" * (folders.MIB + 1))), "new/page.md"),
            "a folder with the temporary name": (lambda: (repo / folders.TEMPORARY).mkdir(), folders.TEMPORARY),
            "a link with the temporary name": (
                lambda: (repo / "docs" / folders.TEMPORARY).symlink_to(outside / "notes.md"), folders.TEMPORARY),
        }

    def test_given_a_folder_that_does_not_match_when_applied_then_the_file_is_named_and_nothing_written(self):
        # Given
        files = {"notes.md": "Better.\n", "docs/old.md": None, "new/page.md": "New.\n"}
        self.ready(files, BASE_FILES)
        for label, (change, named) in self.mismatches().items():
            with self.subTest(label):
                self.refill(BASE_FILES)
                change()
                elsewhere = self.sandbox.root / "elsewhere"
                before, outside = self.contents(), folders.entries_of(elsewhere)

                # When
                result = self.apply()

                # Then
                self.assertUnwritten(result, 1, before, named)
                self.assertNotAsked(result)
                self.assertEqual(folders.entries_of(elsewhere), outside)
                self.assertEqual((self.in_backups(), self.backup_refs()), ({}, {}))
                self.assertState(1, *READY)

        # And without them the fix applies.
        self.refill(BASE_FILES)
        self.assertExit(self.apply(), 0)
        self.assertEqual(self.contents(), merged(BASE_FILES, files))

    def test_given_a_change_after_applying_when_undone_then_the_file_and_the_backup_are_named_and_all_stays(self):
        # Given
        files = {"notes.md": "Better.\n", "docs/old.md": None, "new/page.md": "New.\n"}
        self.ready(files, BASE_FILES)
        self.assertExit(self.apply(), 0)
        targets, backup = self.contents(), self.in_backups()
        for label, (change, named) in self.mismatches().items():
            with self.subTest(label):
                self.refill(targets)
                change()
                before = self.contents()

                # When
                result = self.undo()

                # Then
                self.assertUnwritten(result, 1, before, named, self.backup)
                self.assertNotAsked(result)
                self.assertEqual(self.in_backups(), backup)
                self.assertState(1, *APPLIED)

    def test_given_an_unreadable_folder_when_applied_then_the_reason_is_given_and_nothing_written(self):
        # Given more files than twice the reader's limit, which also holds for a folder that a kill left half written.
        self.ready(SMALL, BASE_FILES)
        folders.write_folder(self.repo, {f"many/{number}": "" for number in range(2001)})
        before = self.contents()

        # When / Then
        result = self.apply()
        self.assertUnwritten(result, 1, before)
        self.assertRegex(result.stdout + result.stderr, r"\d,?000")
        self.assertState(1, *READY)

    def test_given_entries_the_loop_leaves_out_elsewhere_when_applied_and_undone_then_they_neither_stop_it_nor_change(
            self):
        # Given
        self.ready(SMALL, BASE_FILES)
        outside = self.new_folder("outside", {"private.txt": "Private.\n"}, "elsewhere")
        folders.write_folder(self.repo, {".env": "A=1\n", "docs/large.bin": b"x" * (folders.MIB + 1),
                                         "sub/.git/config": "x\n", "docs/id_rsa": (0o600, "x\n")})
        (self.repo / "docs" / "link").symlink_to(outside / "private.txt")
        os.mkfifo(self.repo / "docs" / "pipe")
        starts = self.contents()

        # When / Then
        self.assertExit(self.apply(), 0)
        targets = {**starts, **merged({}, SMALL)}
        del targets["docs/old.md"]
        self.assertEqual(self.contents(), targets)
        self.assertExit(self.undo(), 0)
        self.assertEqual(self.contents(), starts)
        self.assertEqual((outside / "private.txt").read_bytes(), b"Private.\n")

    def test_given_a_temporary_file_a_kill_left_when_applied_then_it_goes(self):
        # Given one beside a path the fix changes, and one elsewhere.
        _, targets = self.ready(SMALL, BASE_FILES)
        folders.write_folder(self.repo, {folders.TEMPORARY: "Half.\n", f"tools/{folders.TEMPORARY}": "Mine.\n"})

        # When
        self.assertExit(self.apply(), 0)

        # Then
        self.assertEqual(self.contents(), {**targets, f"tools/{folders.TEMPORARY}": (0o644, b"Mine.\n")})

    def test_given_a_configured_path_that_is_a_link_when_applied_and_undone_then_its_folder_gets_the_files(self):
        # Given
        starts, targets = self.ready(SMALL, BASE_FILES)
        real = self.repo.with_name("real-notes")
        self.repo.rename(real)
        self.repo.symlink_to(real)

        # When / Then
        self.assertExit(self.apply(), 0)
        self.assertEqual(folders.entries_of(real), targets)
        self.assertExit(self.undo(), 0)
        self.assertEqual(folders.entries_of(real), starts)
        self.assertTrue(self.repo.is_symlink())

    # Changes while it asks

    def while_it_asks(self, change, *options):
        waiting = self.start_and_wait("apply", "1", *options)
        change()
        before = self.contents()
        result = waiting.answer("y\n")
        return result, before

    def test_given_an_edit_while_it_asks_when_answered_yes_then_nothing_is_written(self):
        # Given
        starts, targets = self.ready(SMALL, BASE_FILES)
        for options, files in (((), starts), (("--undo",), targets)):
            if options:
                self.refill(starts)
                self.assertExit(self.apply(), 0)
            for path in ("docs/guide.md", "notes.md"):
                with self.subTest(options=options, edited=path):
                    self.refill(files)
                    kept = self.in_backups()

                    # When
                    result, before = self.while_it_asks(
                        lambda path=path: folders.write_folder(self.repo, {path: "Mine.\n"}), *options)

                    # Then
                    self.assertUnwritten(result, 1, before, path)
                    self.assertEqual(self.in_backups(), kept)

    def test_given_the_item_changes_while_it_asks_when_answered_yes_then_nothing_is_applied(self):
        def other_commit():
            ref = fixtures.quarantine_ref(NOTES, loop_branch(NOTES, 1))
            head = folders.commit_to_store(self.sandbox, self.store(), ref, {"notes.md": "Other.\n"}, self.snapshot())
            self.edit_item(1, change={**self.item(1)["change"], "head": head})

        for label, change in {"dismissed": lambda: self.dismiss(1), "another commit": other_commit}.items():
            with self.subTest(label):
                # Given
                self.setUp()
                self.ready(SMALL, BASE_FILES)

                # When
                result, before = self.while_it_asks(change)

                # Then
                self.assertUnwritten(result, 1, before, CHANGED)
                self.assertEqual(self.in_backups(), {})
                self.assertNotEqual(self.item(1)["state"], "done")

    # Changes while it writes

    # Appends to whichever of the two changed files the step isn't about, and names it in a file.
    EDIT_THE_OTHER = (
        "other = 'b.md' if os.path.basename(path) == 'a.md' else 'a.md'\n"
        "with open(os.path.join(FOLDER, other), 'a') as file:\n    file.write('Mine.\\n')\n"
        "with open(os.path.join(os.path.dirname(FOLDER), 'edited'), 'w') as file:\n    file.write(other)\n"
    )

    def test_given_an_edit_after_the_first_write_when_applying_or_undoing_then_that_file_keeps_it(self):
        for undo in (False, True):
            with self.subTest(undo=undo):
                # Given
                self.setUp()
                before, after = self.ready(TWO, TWO_STARTS)
                if undo:
                    self.assertExit(self.apply(), 0)
                    before, after = after, before
                command = self.undo if undo else self.apply

                # When
                result = command(**self.at("write:1", self.EDIT_THE_OTHER))

                # Then the first file stays written.
                self.assertStepReached()
                self.assertExit(result, 1)
                edited = (self.repo.parent / "edited").read_text(encoding="utf-8")
                first = ({"a.md", "b.md"} - {edited}).pop()
                self.assertSays(result, edited)
                self.assertEqual(self.contents(), {**before, first: after[first],
                                                   edited: (0o644, before[edited][1] + b"Mine.\n")})
                self.assertTrue(self.backup.is_dir())
                self.assertState(1, *(APPLIED if undo else READY))

                # And both commands refuse until the edit is gone, and name the backup.
                stuck = self.contents()
                for again in (self.apply, self.undo):
                    self.assertUnwritten(again(), 1, stuck, edited, self.backup)
                folders.write_folder(self.repo, {edited: before[edited][1]})
                self.assertExit(self.undo(), 0)
                self.assertEqual(self.contents(), folders.as_entries(TWO_STARTS))

    def test_given_an_edit_while_the_temporary_file_is_written_when_it_would_replace_it_then_the_edit_stays(self):
        """K32: each path is read again just before its rename, after the new content is ready beside it."""
        old, new = "The old z.\n", "The new z.\n"
        write = "with open(os.path.join(FOLDER, 'z.md'), 'w') as file:\n    file.write('Mine.\\n')\n"
        remove = "os.unlink(os.path.join(FOLDER, 'z.md'))\n"
        for label, undo, start, target, edit, kept in (
                ("apply over an edit", False, old, new, write, "Mine.\n"),
                ("apply over a new file", False, None, new, write, "Mine.\n"),
                ("apply over a deletion", False, old, new, remove, None),
                ("undo over an edit", True, old, new, write, "Mine.\n"),
                ("undo over a new file", True, old, None, write, "Mine.\n"),
                ("undo over a deletion", True, old, new, remove, None)):
            with self.subTest(label):
                # Given a fix whose first file is written before the user changes the second.
                self.setUp()
                starts = {"a.md": "The old a.\n", "keep.txt": "Kept.\n", **({} if start is None else {"z.md": start})}
                self.ready({"a.md": "The new a.\n", "z.md": target}, starts)
                if undo:
                    self.assertExit(self.apply(), 0)

                # When
                result = (self.undo if undo else self.apply)(**self.at("stage:2", edit))

                # Then it stops, names the file and keeps the backup, and the first file stays written.
                self.assertStepReached()
                self.assertUnwritten(result, 1, folders.as_entries({
                    "a.md": f"The {'old' if undo else 'new'} a.\n", "keep.txt": "Kept.\n", "z.md": kept}), "z.md")
                self.assertTrue(self.backup.is_dir())
                self.assertState(1, *(APPLIED if undo else READY))

    def test_given_an_edit_before_the_backup_when_applying_then_that_file_keeps_it_and_nothing_is_applied(self):
        # Given
        starts, _ = self.ready(SMALL, BASE_FILES)

        # When the file changes after the folder was compared
        edit = "with open(os.path.join(FOLDER, 'notes.md'), 'w') as file:\n    file.write('Mine.\\n')\n"
        result = self.apply(**self.at("backup:1", edit))

        # Then
        self.assertStepReached()
        self.assertUnwritten(result, 1, {**starts, "notes.md": (0o644, b"Mine.\n")}, "notes.md")
        self.assertFalse(self.backup.exists())
        self.assertState(1, *READY)

    def test_given_a_folder_swapped_for_a_link_when_applying_then_nothing_is_written_through_it(self):
        changes = {"docs/guide.md": "Better.\n", "docs/old.md": None}
        for step in ("backup:1", "write:1"):
            with self.subTest(step=step):
                # Given an outside folder with the same files.
                self.setUp()
                self.ready(changes, BASE_FILES)
                files = {"guide.md": BASE_FILES["docs/guide.md"], "old.md": BASE_FILES["docs/old.md"]}
                outside = self.new_folder("outside", files, "elsewhere")
                swap = (f"os.rename(os.path.join(FOLDER, 'docs'), os.path.join(FOLDER, 'moved'))\n"
                        f"os.symlink({str(outside)!r}, os.path.join(FOLDER, 'docs'))\n")

                # When
                result = self.apply(**self.at(step, swap))

                # Then
                self.assertStepReached()
                self.assertExit(result, 1)
                self.assertEqual(folders.entries_of(outside), folders.as_entries(files))
                self.assertEqual(os.readlink(self.repo / "docs"), str(outside))
                self.assertNotEqual(self.item(1)["state"], "done")
                if step == "backup:1":
                    self.assertEqual(folders.entries_of(self.repo / "moved"), folders.as_entries(files))

    def test_given_a_dismissal_while_it_writes_when_it_ends_then_the_item_stays_dismissed_and_undo_works(self):
        # Given
        starts, targets = self.ready(SMALL, BASE_FILES)
        command = self.improve_command("dismiss", "1")
        text = (f"environment = {{name: value for name, value in os.environ.items()\n"
                f"               if name != 'PYTHONPATH' and not name.startswith('STUB_STEP')}}\n"
                f"subprocess.run({command!r}, env=environment, check=True, timeout=20)\n")

        # When
        self.apply(**self.at("write:2", text))

        # Then
        self.assertStepReached()
        self.assertItem(self.item(1), state="dismissed")
        self.assertEqual(self.contents(), targets)
        self.assertEqual(self.backup_refs(), {f"{folders.BACKUP_REFS}/{self.backup.name}": self.head})

        # And only `--undo` still takes it.
        self.assertUnwritten(self.apply(), 2, targets)
        self.assertExit(self.undo(), 0)
        self.assertEqual(self.contents(), starts)
        self.assertItem(self.item(1), state="dismissed")

    def test_given_a_full_disk_when_applying_then_it_stops_and_a_later_run_finishes_or_restores(self):
        failure = "raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))\n"
        for step in ("backup:1", "backup:2", "write:1", "write:2"):
            for finish in ("apply", "undo"):
                with self.subTest(step=step, then=finish):
                    # Given
                    self.setUp()
                    starts, targets = self.ready(SMALL, BASE_FILES)

                    # When
                    result = self.apply(**self.at(step, failure))

                    # Then
                    self.assertStepReached()
                    self.assertExit(result, 1)
                    self.assertAtStartOrTarget(starts, targets)
                    self.assertState(1, *READY)
                    self.finish_with(finish, starts, targets)

    # What it takes

    def test_given_items_it_does_not_take_when_applied_or_undone_then_each_is_refused_with_a_reason(self):
        # Given a git repo's fix, and items of the folder with no fix or in another state.
        repo = fixtures.create_plugin_repo(self.sandbox, "widget-plugin")
        self.configure(self.repo, repos=[repo])
        clone = fixtures.create_clone(self.sandbox, "widget-plugin")
        fixtures.create_branch(self.sandbox, clone, loop_branch("widget-plugin"), {"docs/new.md": "New.\n"})
        self.status()
        self.refill(BASE_FILES)
        self.prepare(NOTES_FIX, 2)
        self.prepare({"notes.md": private_terms()["jira key"] + "\n"}, 3)
        self.prepare({"keep.txt": "Better.\n"}, 4)
        self.dismiss(4)
        self.add_items(item_document(5, repo=NOTES), item_document(6, repo=None))
        self.assertEqual((self.item(1)["repo"], self.item(3)["state"]), ("widget-plugin", "blocked"))
        before = folders.entries_of(self.sandbox.root / "work", git=True)

        # When / Then
        cases = {"a git repo's": (1, True), "a blocked fix": (3, False), "a dismissed one": (4, False),
                 "no fix": (5, True), "no repo": (6, True), "no such item": (99, True)}
        for label, (number, undo_too) in cases.items():
            for options in ((), ("--undo",)) if undo_too else ((),):
                with self.subTest(label, options=options):
                    result = self.on_terminal("apply", number, *options)
                    self.assertExit(result, 2)
                    self.assertNotAsked(result)
                    self.assertRegex(result.stdout + result.stderr, rf"#?{number}\b.*\w")
        self.assertEqual(folders.entries_of(self.sandbox.root / "work", git=True), before)
        self.assertEqual(self.in_backups(), {})

        # And a private term that blocks one is never shown.
        refused = self.on_terminal("apply", 3)
        self.assertNotIn(private_terms()["jira key"], refused.stdout + refused.stderr)

    def test_given_wrong_forms_of_the_command_when_run_then_exit_is_2(self):
        self.ready(SMALL, BASE_FILES)
        before = self.contents()
        for arguments in ((), ("x",), ("1", "2"), ("1", "--force"), ("--undo",)):
            with self.subTest(arguments=arguments):
                self.assertUnwritten(self.on_terminal("apply", *arguments), 2, before)

    def test_given_the_store_or_the_commit_is_gone_when_run_then_both_say_so_after_the_state_and_before_the_backup(
            self):
        def lose_the_commit():
            for ref in self.store_refs(prefix=LOOP_REFS):
                folders.store_git(self.sandbox, self.store(), "update-ref", "-d", ref)
            folders.store_git(self.sandbox, self.store(), "gc", "--prune=now", "--quiet")
            self.assertFalse(folders.has_object(self.sandbox, self.store(), self.head))

        for label, lose in {"store": lambda: shutil.rmtree(self.store()), "commit": lose_the_commit}.items():
            with self.subTest(gone=label):
                # Given an applied fix.
                self.setUp()
                self.ready(SMALL, BASE_FILES)
                self.assertExit(self.apply(), 0)
                self.add_items(item_document(2, repo=NOTES))
                lose()
                before, backup = self.contents(), self.in_backups()

                # When / Then
                for command in (self.apply, self.undo):
                    self.assertUnwritten(command(), 1, before, GONE)
                self.assertEqual(self.in_backups(), backup)
                self.assertExit(self.on_terminal("apply", 2), 2)

                # And also when there is no backup either.
                shutil.rmtree(self.backups)
                self.assertUnwritten(self.undo(), 1, before, GONE)

    # In a repository without an origin

    def test_given_a_repository_when_applied_and_undone_then_gits_own_files_stay_as_they_were(self):
        # Given one with a staged change, a hook and settings that would run a program.
        self.refill(BASE_FILES)
        ran = self.sandbox.root / "ran"
        self.git(self.repo, "init", "-q", "-b", "main")
        fixtures.commit_all(self.sandbox, self.repo, "Start")
        folders.write_folder(self.repo, {"keep.txt": "Staged.\n"})
        self.git(self.repo, "add", "keep.txt")
        program = self.repo / ".git" / "hooks" / "post-index-change"
        program.parent.mkdir(exist_ok=True)
        program.write_text(f"#!/bin/sh\necho ran >> '{ran}'\n", encoding="utf-8")
        program.chmod(0o755)
        shutil.copy2(program, self.repo / ".git" / "monitor")
        self.git(self.repo, "config", "core.fsmonitor", str(self.repo / ".git" / "monitor"))
        ran.unlink(missing_ok=True)
        starts = {**BASE_FILES, "keep.txt": "Staged.\n"}
        changes = {"notes.md": "Better.\n", "docs/old.md": None, "new.md": "New.\n"}
        self.head = self.prepare(changes, files=starts)
        git_files = folders.entries_of(self.repo / ".git", git=True)

        # When / Then
        self.assertExit(self.apply(), 0)
        self.assertEqual(self.contents(), merged(starts, changes))
        self.assertEqual(folders.entries_of(self.repo / ".git", git=True), git_files)
        self.assertExit(self.undo(), 0)
        self.assertEqual(self.contents(), folders.as_entries(starts))
        self.assertEqual(folders.entries_of(self.repo / ".git", git=True), git_files)
        self.assertFalse(ran.exists(), "a program of the repository's ran")


class KilledRunTests(ApplyTestCase):
    """R4-A52: a run of `apply` or `--undo` killed at any step, and what works after it (K32, K14, K15)."""

    def kill_at_every_step(self, undo, finish):
        """Kill a run of `apply` or `--undo` before each of its steps, and finish with the command."""
        for step in range(1, MOST_STEPS):
            self.setUp()
            starts, targets = self.ready(SMALL, BASE_FILES)
            if undo:
                self.assertExit(self.apply(), 0)
            result = (self.undo if undo else self.apply)(**self.step_environment(STUB_KILLED_STEP=step))
            with self.subTest(killed_before=step, steps=self.steps()):
                self.assertAtStartOrTarget(starts, targets)
                if result.returncode == 0:
                    kinds = self.steps()
                    self.assertEqual((kinds.count("write"), "state.json" in kinds), (len(SMALL), True))
                    return
                self.assertExit(result, -signal.SIGKILL)
                self.finish_with(finish, starts, targets)
        self.fail("the command never finished by itself")

    def test_given_an_apply_killed_at_any_step_when_applied_again_then_it_finishes_and_can_be_undone(self):
        self.kill_at_every_step(undo=False, finish="apply")

    def test_given_an_apply_killed_at_any_step_when_undone_then_the_folder_is_restored(self):
        self.kill_at_every_step(undo=False, finish="undo")

    def test_given_an_undo_killed_at_any_step_when_applied_then_the_fix_is_there_again(self):
        self.kill_at_every_step(undo=True, finish="apply")

    def test_given_an_undo_killed_at_any_step_when_undone_again_then_the_folder_is_restored(self):
        self.kill_at_every_step(undo=True, finish="undo")

    def killed_apply(self, step="write:3", **fields):
        starts, targets = self.ready(SMALL, BASE_FILES, **fields)
        kill = "import signal\nos.kill(os.getpid(), signal.SIGKILL)\n"
        self.assertExit(self.apply(**self.at(step, kill)), -signal.SIGKILL)
        self.assertNotIn(self.contents(), (starts, targets))
        return starts, targets

    def test_given_an_edit_after_a_kill_when_either_command_runs_then_it_refuses_and_names_the_backup(self):
        # Given
        self.killed_apply()
        folders.write_folder(self.repo, {"notes.md": "Mine.\n"})
        before, backup = self.contents(), self.in_backups()

        # When / Then
        for command in (self.apply, self.undo):
            self.assertUnwritten(command(), 1, before, "notes.md", self.backup)
        self.assertEqual(self.in_backups(), backup)

    def test_given_a_dismissal_after_a_kill_when_either_command_runs_then_only_undo_works(self):
        # Given
        starts, _ = self.killed_apply()
        self.dismiss(1)
        before = self.contents()

        # When / Then
        self.assertUnwritten(self.apply(), 2, before)
        self.assertExit(self.undo(), 0)
        self.assertEqual(self.contents(), starts)
        self.assertItem(self.item(1), state="dismissed")

    def test_given_an_old_backup_of_a_killed_apply_when_applied_again_then_its_14_days_start_again(self):
        # Given
        self.killed_apply()
        kept = folders.entries_of(self.backup)
        moment = (self.backup.stat().st_mtime - 13 * 24 * 3600,) * 2
        for entry in (*self.backup.rglob("*"), self.backup):
            os.utime(entry, moment)

        # When
        self.assertExit(self.apply(), 0)

        # Then
        self.assertEqual(folders.entries_of(self.backup), kept)
        self.assertGreater(self.backup.stat().st_mtime, moment[0] + 12 * 24 * 3600)

    def test_given_a_rename_in_a_folder_of_1000_files_when_killed_between_its_two_writes_then_both_commands_work(self):
        # Given
        starts = {f"many/{number}.txt": f"{number}\n" for number in range(1000)}
        changes = {"many/0.txt": None, "many/renamed.txt": "0\n"}
        for command in ("apply", "undo"):
            with self.subTest(then=command):
                self.setUp()
                before, after = self.ready(changes, starts)
                kill = "import signal\nos.kill(os.getpid(), signal.SIGKILL)\n"
                self.assertExit(self.apply(**self.at("write:2", kill)), -signal.SIGKILL)

                # When / Then
                self.assertExit(self.apply() if command == "apply" else self.undo(), 0)
                self.assertEqual(self.contents(), after if command == "apply" else before)


class UnreadableFolderTests(ApplyTestCase):
    """K32: a folder that can't be read doesn't match the fix, so a refusal for it also says where the backup is, when
    there is one, and changes nothing."""

    KILL = "import signal\nos.kill(os.getpid(), signal.SIGKILL)\n"
    BACKUP_IS = "the backup is in"

    def repository(self):
        """A fix for a folder that holds `.git`, whose ignore rules git takes from the index."""
        self.ready(SMALL, BASE_FILES)
        folders.write_folder(self.repo, {".gitignore": "*.log\n"})
        self.git(self.repo, "init", "-q", "-b", "main")
        fixtures.commit_all(self.sandbox, self.repo, "Start")
        self.git(self.repo, "update-index", "--skip-worktree", ".gitignore")
        (self.repo / ".gitignore").unlink()

    def killed(self):
        """Leave an `apply` killed part way: a folder partly written, and its backup."""
        self.assertExit(self.apply(**self.at("write:3", self.KILL)), -signal.SIGKILL)
        self.assertStepReached()
        self.assertTrue(self.backup.is_dir())

    def too_many_files(self):
        folders.write_folder(self.repo, {f"many/{number}": "" for number in range(2001)})

    def lose_the_ignore_object(self):
        sha = self.git(self.repo, "rev-parse", ":.gitignore").strip()
        (self.repo / ".git" / "objects" / sha[:2] / sha[2:]).unlink()

    def link_the_ignore_file(self):
        rules = self.sandbox.root / "rules"
        rules.write_text("*.log\n", encoding="utf-8")
        (self.repo / ".gitignore").symlink_to(rules)

    def assertNamesBackup(self, result, *said):
        self.assertExit(result, 1)
        self.assertSays(result, "can't be read", *said, f"{self.BACKUP_IS} {self.backup}")

    def assertClaimsNoBackup(self, result, *said):
        self.assertExit(result, 1)
        self.assertSays(result, "can't be read", *said)
        self.assertNotIn(self.BACKUP_IS, joined(result.stdout + result.stderr))
        self.assertNotIn(str(self.backups), result.stdout + result.stderr)

    def test_given_a_killed_apply_and_a_folder_that_cannot_be_read_when_either_command_runs_then_the_backup_is_named(
            self):
        # Given
        self.ready(SMALL, BASE_FILES)
        self.killed()
        self.too_many_files()
        before, backup, refs = self.contents(), self.in_backups(), self.backup_refs()

        for label, command in (("apply", self.apply), ("undo", self.undo)):
            with self.subTest(label):
                # When
                result = command()

                # Then
                self.assertNamesBackup(result, "2,000")
                self.assertNotAsked(result)
                self.assertEqual((self.contents(), self.in_backups(), self.backup_refs()), (before, backup, refs))
                self.assertState(1, *READY)

    def test_given_an_applied_fix_whose_folder_can_no_longer_be_read_when_either_command_runs_then_the_backup_is_named(
            self):
        for label, lose in (("its ignore file's object is gone", "lose_the_ignore_object"),
                            ("its ignore file is a link", "link_the_ignore_file"),
                            ("a file is at its path", None)):
            with self.subTest(label):
                # Given
                self.setUp()
                if lose:
                    self.repository()
                else:
                    self.ready(SMALL, BASE_FILES)
                self.assertExit(self.apply(), 0)
                folder, backup, refs = self.repo, self.in_backups(), self.backup_refs()
                if lose:
                    getattr(self, lose)()
                else:
                    folder = self.repo.rename(self.sandbox.root / "moved")
                    self.repo.write_text("Mine.\n", encoding="utf-8")
                before = folders.entries_of(folder)

                for command in (self.apply, self.undo):
                    # When
                    result = command()

                    # Then
                    self.assertNamesBackup(result)
                    self.assertNotAsked(result)
                    self.assertEqual(folders.entries_of(folder), before)
                    self.assertEqual((self.in_backups(), self.backup_refs()), (backup, refs))
                    self.assertState(1, *APPLIED)

    def test_given_a_folder_that_cannot_be_read_by_the_answer_when_answered_yes_then_the_backup_is_named(self):
        for label, options in (("apply after a kill", ()), ("undo", ("--undo",))):
            with self.subTest(label):
                # Given
                self.setUp()
                self.ready(SMALL, BASE_FILES)
                if options:
                    self.assertExit(self.apply(), 0)
                else:
                    self.killed()
                backup, refs = self.in_backups(), self.backup_refs()
                waiting = self.start_and_wait("apply", "1", *options)
                self.too_many_files()
                before = self.contents()

                # When
                result = waiting.answer("y\n")

                # Then
                self.assertNamesBackup(result, "2,000")
                self.assertEqual((self.contents(), self.in_backups(), self.backup_refs()), (before, backup, refs))

    def test_given_a_folder_gone_after_the_comparison_when_applied_again_then_the_backup_is_named(self):
        # Given a killed apply, and a folder that gives way to a file once the second run has compared it.
        self.ready(SMALL, BASE_FILES)
        self.killed()
        before, backup = self.contents(), self.in_backups()
        moved = self.sandbox.root / "moved"
        lose = (f"os.rename(FOLDER, {str(moved)!r})\n"
                "with open(FOLDER, 'w') as file:\n    file.write('Mine.\\n')\n")

        # When: the first ref written after the answer is the one that keeps the backup.
        result = self.apply(**self.at("update-ref:1", lose))

        # Then
        self.assertStepReached()
        self.assertIn("[y/N]", result.stdout)
        self.assertNamesBackup(result)
        self.assertEqual((folders.entries_of(moved), self.in_backups()), (before, backup))
        self.assertState(1, *READY)

    def test_given_a_killed_apply_with_no_current_check_when_the_folder_cannot_be_read_then_the_backup_is_named(self):
        # Given a check made under older rules, as after an update of the plugin.
        self.repository()
        self.killed()
        change = self.item(1)["change"]
        self.edit_item(1, change={**change, "check": {**change["check"], "rules": 0}})
        self.lose_the_ignore_object()
        before, backup = self.contents(), self.in_backups()

        # When
        result = self.apply()

        # Then
        self.assertNamesBackup(result, ".gitignore")
        self.assertNotAsked(result)
        self.assertEqual((self.contents(), self.in_backups()), (before, backup))

    def test_given_git_that_cannot_say_what_it_ignores_after_a_kill_when_applied_then_the_backup_is_named(self):
        # Given
        self.repository()
        self.killed()
        before, backup = self.contents(), self.in_backups()
        write_executable(self.sandbox.bin / "git", "#!/bin/sh\ncase \" $* \" in *' check-ignore '*) exit 128;; esac\n"
                                                   f'exec {shlex.quote(REAL_GIT)} "$@"\n')

        # When
        result = self.apply()

        # Then
        self.assertExit(result, 1)
        self.assertSays(result, "git couldn't say which paths it ignores", f"{self.BACKUP_IS} {self.backup}")
        self.assertEqual((self.contents(), self.in_backups()), (before, backup))

    def test_given_no_backup_when_the_folder_cannot_be_read_then_no_refusal_claims_one(self):
        with self.subTest("never applied"):
            # Given
            self.ready(SMALL, BASE_FILES)
            self.too_many_files()
            before = self.contents()

            # When / Then
            self.assertClaimsNoBackup(self.apply(), "2,000")
            self.assertEqual((self.contents(), self.in_backups()), (before, {}))

        with self.subTest("while it asks"):
            self.setUp()
            self.ready(SMALL, BASE_FILES)
            waiting = self.start_and_wait("apply", "1")
            self.too_many_files()
            before = self.contents()
            self.assertClaimsNoBackup(waiting.answer("y\n"), "2,000")
            self.assertEqual((self.contents(), self.in_backups()), (before, {}))

        with self.subTest("applied and undone"):
            self.setUp()
            self.ready(SMALL, BASE_FILES)
            self.assertExit(self.apply(), 0)
            self.assertExit(self.undo(), 0)
            self.too_many_files()
            self.assertClaimsNoBackup(self.apply(), "2,000")

        with self.subTest("no current check"):
            self.setUp()
            self.repository()
            self.lose_the_ignore_object()
            self.assertClaimsNoBackup(self.apply(), ".gitignore")
            self.assertEqual(self.in_backups(), {})


def modes_bind():
    """Tell whether a file's mode can keep this process from reading it, which it can't with root's capabilities."""
    with tempfile.NamedTemporaryFile() as file:
        os.chmod(file.name, 0)
        try:
            open(file.name, "rb").close()
        except PermissionError:
            return True
        return False


NEEDS_MODES = "modes don't bind this process; run under setpriv without CAP_DAC_OVERRIDE and CAP_DAC_READ_SEARCH"


class LostPermissionTests(ApplyTestCase):
    """A file or folder that stops being readable is refused as unreadable, with nothing written."""

    def setUp(self):
        if not modes_bind():
            self.skipTest(NEEDS_MODES)
        super().setUp()

    def restore_later(self, path):
        """Note a path's mode, and give it back after the case. Return the call that gives it back now."""
        mode = stat.S_IMODE(path.stat().st_mode)

        def restore():
            if path.exists():
                path.chmod(mode)

        self.addCleanup(restore)
        return restore

    def lose_during_backup(self, path, mode):
        starts, _ = self.ready(SMALL, BASE_FILES)
        restore = self.restore_later(self.repo / path)

        result = self.apply(**self.at("backup:1", f"os.chmod(os.path.join(FOLDER, {path!r}), {mode})\n"))

        self.assertStepReached()
        restore()
        return starts, result

    def assertRefusedBeforeBackup(self, starts, result):
        self.assertExit(result, 2)
        lines = result.stderr.strip().splitlines()
        self.assertEqual(len(lines), 1, result.stderr)
        self.assertTrue(lines[0].startswith("improve: "), lines[0])
        self.assertEqual(self.contents(), starts)
        self.assertEqual(sorted(entry.name for entry in self.backups.iterdir()), [])
        self.assertState(1, *READY)

    def test_given_a_file_unreadable_when_the_backup_is_made_then_one_line_names_it(self):
        starts, result = self.lose_during_backup("notes.md", 0)

        self.assertRefusedBeforeBackup(starts, result)
        self.assertIn("notes.md", result.stderr)

    def test_given_a_folder_unreadable_when_the_backup_is_made_then_it_says_it_cannot_be_read(self):
        for label, mode in (("unsearchable", 0o600), ("no permission at all", 0)):
            with self.subTest(label):
                self.setUp()
                starts, result = self.lose_during_backup("docs", mode)

                self.assertRefusedBeforeBackup(starts, result)
                self.assertIn("docs", result.stderr)
                self.assertIn("can't be read", result.stderr)
                for wrong in ("[Errno", "b'docs", "changed before its backup"):
                    self.assertNotIn(wrong, result.stderr)

    def test_given_an_ignored_folder_that_cannot_be_read_when_undone_then_the_backup_is_named_and_nothing_written(
            self):
        for label, mode in (("unsearchable", 0o600), ("no permission at all", 0)):
            with self.subTest(label):
                # Given an applied fix that wrote into a folder git has since come to ignore.
                self.setUp()
                self.refill(BASE_FILES)
                self.git(self.repo, "init", "-q", "-b", "main")
                fixtures.commit_all(self.sandbox, self.repo, "Start")
                self.head = self.prepare({"notes.md": "Better.\n", "cache/page.md": "New.\n"}, files=BASE_FILES)
                self.assertExit(self.apply(), 0)
                (self.repo / ".git" / "info").mkdir(exist_ok=True)
                (self.repo / ".git" / "info" / "exclude").write_text("cache/\n", encoding="utf-8")
                before, backup, refs = self.contents(), self.in_backups(), self.backup_refs()
                restore = self.restore_later(self.repo / "cache")
                (self.repo / "cache").chmod(mode)

                # When
                result = self.undo()

                # Then
                restore()
                self.assertExit(result, 2)
                self.assertSays(result, self.backup)
                self.assertEqual((self.contents(), self.in_backups(), self.backup_refs()), (before, backup, refs))
                self.assertState(1, *APPLIED)

    def test_given_a_file_unreadable_after_the_first_write_when_applying_then_it_stops_and_names_the_backup(self):
        _, targets = self.ready(SMALL, BASE_FILES)
        restore = self.restore_later(self.repo / "notes.md")

        result = self.apply(**self.at("write:1", "os.chmod(os.path.join(FOLDER, 'notes.md'), 0)\n"))

        self.assertStepReached()
        restore()
        self.assertExit(result, 1)
        self.assertSays(result, "notes.md can't be read", "what was written stays", f"the backup is in {self.backup}")
        self.assertNotIn("docs/old.md", self.contents())
        self.assertEqual(self.contents()["notes.md"], folders.as_entries(BASE_FILES)["notes.md"])
        self.assertState(1, *READY)

    def test_given_a_folder_unreadable_after_the_first_write_when_applying_then_it_stops_and_names_the_backup(self):
        _, targets = self.ready(SMALL, BASE_FILES)
        folder = self.repo / "new"
        self.addCleanup(lambda: folder.exists() and folder.chmod(0o700))

        # A folder on the fix's path, not yet reached, appears with no permissions.
        result = self.apply(**self.at("write:1", "os.mkdir(os.path.join(FOLDER, 'new'), 0)\n"))

        self.assertStepReached()
        folder.chmod(0o700)
        self.assertExit(result, 1)
        self.assertSays(result, "can't be read", "what was written stays", f"the backup is in {self.backup}")
        self.assertNotIn("docs/old.md", self.contents())
        self.assertEqual(self.contents()["notes.md"], folders.as_entries(BASE_FILES)["notes.md"])
        self.assertNotIn("new/page.md", self.contents())
        self.assertState(1, *READY)


NO_SPACE = "raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))\n"
IN_PLACE_OF_NEW = "import shutil\nshutil.rmtree(os.path.join(FOLDER, 'new'), ignore_errors=True)\n"
# What stops the write: the step of `apply` and of `--undo` it happens before, and what happens there.
STOPS = {
    "a file that changed": (
        "write:1", "write:1", "open(os.path.join(FOLDER, 'notes.md'), 'w').write('Mine.\\n')\n"),
    "a link in place of a file": (
        "write:1", "write:1",
        "os.unlink(os.path.join(FOLDER, 'notes.md'))\nos.symlink('/nonexistent', os.path.join(FOLDER, 'notes.md'))\n"),
    "a file in place of a folder": (
        "write:1", "write:1", IN_PLACE_OF_NEW + "open(os.path.join(FOLDER, 'new'), 'w').close()\n"),
    "a link in place of a folder": (
        "write:1", "write:1", IN_PLACE_OF_NEW + "os.symlink('/nonexistent', os.path.join(FOLDER, 'new'))\n"),
    "a file gone before its removal (ENOENT)": ("write:1", "write:3", "os.unlink(path)\n"),
    "a full disk (ENOSPC)": ("write:2", "write:2", NO_SPACE),
}


class StoppedWriteTests(ApplyTestCase):
    """A write that stops part way says what was written stays, and names the backup only while there is one."""

    def stop(self, undo, label, lose_backup=False):
        self.setUp()
        self.ready(SMALL, BASE_FILES)
        if undo:
            self.assertExit(self.apply(), 0)
        apply_step, undo_step, text = STOPS[label]
        lose = f"import shutil\nshutil.rmtree({str(self.backups)!r})\n" if lose_backup else ""

        result = (self.undo if undo else self.apply)(
            **self.at(undo_step if undo else apply_step, lose + text))

        self.assertStepReached()
        self.assertExit(result, 1)
        self.assertSays(result, "what was written stays")
        return result

    def test_given_a_backup_when_a_write_stops_part_way_then_it_is_named(self):
        for undo in (False, True):
            for label in STOPS:
                with self.subTest(label, undo=undo):
                    result = self.stop(undo, label)

                    self.assertTrue(self.backup.is_dir())
                    self.assertSays(result, f"the backup is in {self.backup}")

    def test_given_the_backup_gone_when_a_write_stops_part_way_then_none_is_named(self):
        for undo in (False, True):
            for label in STOPS:
                with self.subTest(label, undo=undo):
                    result = self.stop(undo, label, lose_backup=True)

                    self.assertFalse(self.backup.exists())
                    self.assertNotIn(str(self.backups), result.stdout + result.stderr)
                    self.assertNotIn("the backup is in", joined(result.stdout + result.stderr))


class ShowLimitTests(ApplyTestCase):
    """R1-36: a diff that passes the bounded read's limit is reported as unreadable, never shown in part."""

    def test_given_a_diff_past_the_output_limit_when_shown_then_the_reason_is_given_and_no_part_of_it(self):
        self.ready(SMALL, BASE_FILES)
        write_executable(self.sandbox.bin / "git",
                         "#!/bin/sh\ncase \" $* \" in *' diff '*' --text '*..*) "
                         f'{shlex.quote(shutil.which("head"))} -c 70000000 /dev/zero; exit;; '
                         f'esac\nexec {shlex.quote(REAL_GIT)} "$@"\n')

        result = self.run_command("loop/improve.py", ["show", "1"])

        self.assertExit(result, 0)
        self.assertIn("the change can't be read: git diff printed more than 64 MiB", result.stdout)
        self.assertNotIn("diff:", result.stdout)


class UndoTests(ApplyTestCase):
    """R4-A44: restoring what an applied fix changed (K15)."""

    def test_given_an_applied_fix_when_undone_then_the_files_the_state_and_the_backup_are_as_before(self):
        # Given one whose folder has a later snapshot too.
        starts, _ = self.ready()
        self.assertExit(self.apply(), 0)
        self.take_snapshot({"later.md": "Later.\n"})

        # When
        result = self.undo()

        # Then
        self.assertExit(result, 0)
        self.assertSays(result, RESTORED)
        self.assertEqual(self.contents(), starts)
        self.assertState(1, *READY)
        self.assertEqual((self.in_backups(), self.backup_refs()), ({}, {}))
        self.assertNoTemporaryFile()

        # And it can be applied again.
        self.assertExit(self.apply(), 0)
        self.assertState(1, *APPLIED)

    def test_given_files_the_user_deleted_before_applying_when_undone_then_only_their_owner_can_use_them(self):
        # Given private files that the fix deletes too, so that the backup holds no copy of them.
        starts = {**BASE_FILES, "private.md": "Private.\n", "private.sh": (0o755, "#!/bin/sh\n")}
        self.ready({"notes.md": "Better.\n", "private.md": None, "private.sh": None}, starts)
        for name in ("private.md", "private.sh"):
            (self.repo / name).unlink()
        self.assertExit(self.apply(), 0)
        self.assertEqual(set(folders.entries_of(self.backup)), {"notes.md"})

        # When
        self.assertExit(self.undo(), 0)

        # Then
        self.assertEqual(self.contents(), folders.as_entries(
            {**starts, "private.md": (0o600, "Private.\n"), "private.sh": (0o700, "#!/bin/sh\n")}))

    def test_given_no_complete_backup_when_undone_then_it_says_so_and_changes_nothing(self):
        # Given a fix never applied, and then one whose backup is gone but for what a kill left of another.
        starts, targets = self.ready(SMALL, BASE_FILES)
        self.assertUnwritten(self.undo(), 1, starts, NO_BACKUP)
        self.assertExit(self.apply(), 0)
        self.backup.rename(self.backups / ".half-made")

        # When / Then
        result = self.undo()
        self.assertUnwritten(result, 1, targets, NO_BACKUP)
        self.assertNotAsked(result)
        self.assertState(1, *APPLIED)

    def test_given_a_cleanup_that_deletes_the_backup_while_it_asks_when_answered_yes_then_nothing_is_written(self):
        """K15: without a backup nothing is restored, since only its copy has a deleted file's permission bits."""
        # Given an applied fix that deleted a script, whose backup is past its 14 days.
        self.ready({"notes.md": "Better.\n", "private.sh": None},
                   {**BASE_FILES, "private.sh": (0o750, "#!/bin/sh\n")})
        self.assertExit(self.apply(), 0)
        before = self.contents()
        moment = (self.backup.stat().st_mtime - 15 * 24 * 3600,) * 2
        for entry in (*self.backup.rglob("*"), self.backup):
            os.utime(entry, moment)
        waiting = self.start_and_wait("apply", "1", "--undo")

        # When a review cleans up before the answer
        self.clean_review(folder_tests.S1)
        self.assertFalse(self.backup.exists(), "the review kept the backup")
        result = waiting.answer("y\n")

        # Then
        self.assertUnwritten(result, 1, before, NO_BACKUP)
        self.assertNotIn(RESTORED, result.stdout)
        self.assertState(1, *APPLIED)

    def test_given_each_kind_of_change_when_undoing_then_the_question_says_what_the_undo_will_do(self):
        """K14, K15: the design fixes no words for these lines, so only their sense is checked."""
        # Given
        self.ready({"edited.md": "Better.\n", "old.md": None, "new.md": "New.\n", "gains.sh": (0o755, "x\n"),
                    "loses.sh": "x\n"},
                   {"edited.md": "First.\n", "old.md": "Old.\n", "gains.sh": "x\n", "loses.sh": (0o755, "x\n")})
        self.assertExit(self.apply(), 0)

        # When
        result = self.undo(typed="n\n")

        # Then
        self.assertExit(result, 1)
        shown = result.stdout.partition("[y/N]")[0]
        for path, said, never in (("edited.md", r"644", r"delet|remov|new file"),
                                  ("old.md", r"644", r"delet|remov"), ("new.md", r"delet|remov", r"new file"),
                                  ("gains.sh", r"755\D+644", r"644\D+755"), ("loses.sh", r"644\D+755", r"755\D+644")):
            with self.subTest(path=path):
                (line,) = [line for line in shown.splitlines() if path in line]
                self.assertRegex(line, said)
                self.assertNotRegex(line, never)

    def test_given_a_dismissed_applied_fix_when_undone_then_it_stays_dismissed(self):
        # Given
        starts, _ = self.ready(SMALL, BASE_FILES)
        self.assertExit(self.apply(), 0)
        self.dismiss(1)

        # When / Then
        self.assertExit(self.undo(), 0)
        self.assertEqual(self.contents(), starts)
        self.assertItem(self.item(1), state="dismissed")
        self.assertEqual(set(self.items()), {"1"})

    def test_given_a_backup_when_its_item_is_cleared_then_it_is_kept_until_the_undo(self):
        """R4-A67, from part C."""
        for killed in (False, True):
            with self.subTest(killed=killed):
                # Given
                self.setUp()
                self.ready(SMALL, BASE_FILES)
                env = self.at("write:3", "import signal\nos.kill(os.getpid(), signal.SIGKILL)\n") if killed else {}
                self.assertExit(self.apply(**env), -signal.SIGKILL if killed else 0)
                before, backup, items = self.contents(), self.in_backups(), self.items()

                # When / Then
                result = self.on_terminal("clear", "1")
                self.assertUnwritten(result, 2, before, "#1 can't be cleared now: ")
                self.assertNotAsked(result)
                self.assertIn("#1", self.on_terminal("clear", "--all").stdout)
                self.assertEqual((self.in_backups(), self.items()), (backup, items))

                # And after the undo it can be.
                self.assertExit(self.undo(), 0)
                self.assertExit(self.on_terminal("clear", "1"), 0)
                self.assertEqual((self.items(), self.store_refs(prefix=LOOP_REFS)), ({}, {}))


class AppliedByHandTests(ApplyTestCase):
    """R4-A45: a load closes a fix whose files the folder already has (K16)."""

    def test_given_the_fixs_files_written_by_hand_when_loaded_then_a_waiting_and_a_blocked_fix_are_applied(self):
        # Given
        private = private_terms()["jira key"]
        self.ready(SMALL, BASE_FILES)
        self.prepare({"tools/run.sh": (0o755, f"#!/bin/sh\necho {private}\n")}, 2)
        self.status()
        self.assertEqual((self.item(1)["state"], self.item(2)["reason"]), ("waiting", "privacy"))
        folders.write_folder(self.repo, {**SMALL, "tools/run.sh": (0o755, f"#!/bin/sh\necho {private}\n"),
                                         "mine.md": "An edit elsewhere.\n"})
        before = self.contents()

        # When
        self.status()

        # Then
        self.assertState(1, *APPLIED)
        self.assertState(2, *APPLIED)
        self.assertEqual((self.contents(), self.in_backups()), (before, {}))

    def test_given_a_blocked_fix_applied_by_hand_when_applied_and_undone_then_it_is_blocked_again(self):
        # Given
        text = private_terms()["jira key"] + "\n"
        self.ready({"notes.md": text, "docs/old.md": None}, BASE_FILES)
        self.status()
        self.assertState(1, "blocked", "privacy")
        folders.write_folder(self.repo, {"notes.md": text, "docs/old.md": None})
        self.status()
        self.assertState(1, *APPLIED)
        self.assertUnwritten(self.undo(), 1, self.contents(), NO_BACKUP)

        # When
        self.assertExit(self.apply(), 0)
        self.assertExit(self.undo(), 0)

        # Then
        # Its backup has no copy of the file deleted by hand, so --undo makes that one for its owner only (K32).
        self.assertEqual(self.contents(), folders.as_entries(
            {**BASE_FILES, "docs/old.md": (0o600, BASE_FILES["docs/old.md"])}))
        self.assertState(1, "blocked", "privacy")

    def test_given_only_some_of_the_changes_when_loaded_then_the_fix_waits_and_apply_finishes_it(self):
        # Given
        starts, targets = self.ready(SMALL, BASE_FILES)
        for path, content in list(SMALL.items())[:-1]:
            folders.write_folder(self.repo, {path: content})
            self.status()
            self.assertState(1, *READY)

        # When / Then the last one is a mode.
        self.assertExit(self.apply(), 0)
        self.assertEqual(self.contents(), targets)

    def test_given_a_fix_that_only_changes_a_mode_when_loaded_then_it_is_applied_once_the_mode_is(self):
        # Given
        self.ready({"keep.txt": (0o755, "Kept.\n")}, BASE_FILES)
        self.status()
        self.assertState(1, *READY)

        # When / Then
        (self.repo / "keep.txt").chmod(0o744)
        self.status()
        self.assertState(1, *APPLIED)

    def test_given_a_fix_that_only_deletes_when_the_folder_is_gone_then_it_stays_until_the_file_alone_is(self):
        # Given
        self.ready({"docs/old.md": None}, BASE_FILES)
        away = self.repo.with_name("away")
        self.repo.rename(away)
        self.improve()
        self.assertState(1, *READY)

        # When / Then
        away.rename(self.repo)
        folders.write_folder(self.repo, {"docs/old.md": None})
        self.status()
        self.assertState(1, *APPLIED)

    def test_given_a_link_to_the_right_text_when_loaded_then_the_fix_is_not_taken_for_applied(self):
        # Given
        self.ready(NOTES_FIX, BASE_FILES)
        text = self.sandbox.root / "text.md"
        text.write_text(NOTES_FIX["notes.md"], encoding="utf-8")
        (self.repo / "notes.md").unlink()
        (self.repo / "notes.md").symlink_to(text)

        # When / Then
        self.status()
        self.assertState(1, *READY)

    def test_given_a_folder_past_the_readers_limit_when_loaded_then_a_fix_applied_by_hand_still_closes(self):
        # Given
        self.ready(SMALL, BASE_FILES)
        folders.write_folder(self.repo, {**SMALL, **{f"many/{number}": "" for number in range(1001)}})

        # When / Then
        self.status()
        self.assertState(1, *APPLIED)


class PatchTests(ApplyTestCase):
    """R4-A42: `improve show <id> --patch` (K13)."""

    def patch(self, number=1):
        result = subprocess.run(self.improve_command("show", number, "--patch"), env=self.sandbox.env(),
                                cwd=self.sandbox.root, capture_output=True, timeout=60, check=False)
        self.assertNotIn(b"Traceback", result.stderr)
        return result

    def test_given_a_fix_of_every_kind_when_its_patch_is_applied_then_patch_and_git_give_the_fixs_files(self):
        # Given settings and attributes of the user's that change how git prints a diff.
        attributes = {".gitattributes": "*.md -diff\n*.txt text eol=crlf\n"}
        _, targets = self.ready(starts={**STARTS, **attributes})
        with open(self.sandbox.home / ".gitconfig", "a", encoding="utf-8") as config:
            config.write("[diff]\n\tnoprefix = true\n\tmnemonicPrefix = true\n\texternal = false\n\trenames = copies\n"
                         "[color]\n\tui = always\n")

        # When
        result = self.patch()

        # Then
        self.assertEqual(result.returncode, 0, result.stderr)
        file = self.sandbox.root / "fix.patch"
        file.write_bytes(result.stdout)
        for command in ([shutil.which("patch"), "-p1", "--binary", "-s", "-i", str(file)],
                        [shutil.which("patch"), "-p1", "-s", "-i", str(file)], [REAL_GIT, "apply", str(file)]):
            with self.subTest(command=command):
                if command[0] is None:
                    self.skipTest("this computer has no `patch`")
                copy = self.sandbox.root / "copy"
                shutil.copytree(self.repo, copy)
                try:
                    applied = subprocess.run(command, cwd=copy, env=self.sandbox.env(), capture_output=True,
                                             timeout=60, check=False)
                    self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
                    self.assertEqual(folders.entries_of(copy), targets)
                finally:
                    shutil.rmtree(copy)
        self.assertState(1, *READY)

    def test_given_text_that_moves_the_cursor_when_shown_on_a_terminal_then_only_its_visible_form_is_printed(self):
        # Given
        self.ready({"notes.md": "One better line.\x1b[2J\r\n"}, BASE_FILES)

        # When
        shown, piped = self.on_terminal("show", "1", "--patch", typed=""), self.patch()

        # Then
        self.assertExit(shown, 0)
        self.assertIn("+One better line.", shown.stdout)
        self.assertNotIn("\x1b", shown.stdout)
        self.assertIn(b"+One better line.\x1b[2J\r\n", piped.stdout)

    def test_given_a_fix_blocked_for_a_private_term_when_its_patch_is_piped_then_it_has_the_term(self):
        # Given a fix that the user can only apply by hand.
        text = private_terms()["jira key"]
        self.ready({"notes.md": f"{text}\n"}, BASE_FILES)

        # When
        result = self.patch()

        # Then
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"+{text}\n".encode(), result.stdout)

    def test_given_an_unsafe_fix_or_the_detail_option_when_a_patch_is_asked_for_then_exit_is_2(self):
        # Given
        self.ready(NOTES_FIX, BASE_FILES)
        self.prepare({".env": "A=MARKER\n"}, 2)

        # When / Then
        refused = self.patch(2)
        self.assertEqual((refused.returncode, refused.stdout), (2, b""))
        self.assertIn(UNSAFE_TEXT, refused.stderr.decode("utf-8"))
        self.assertExit(self.improve("show", "1", "--detail", "--patch"), 2)
        self.assertExit(self.improve("show", "1", "--patch", "--detail"), 2)
        self.assertEqual(self.patch().returncode, 0)


if __name__ == "__main__":
    unittest.main()
