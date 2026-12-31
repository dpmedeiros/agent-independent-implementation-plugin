"""Acceptance tests for K10's listed paths that lead out of a folder that holds `.git`. Whoever made or edited the
folder controls every byte of its `.git/index`, so git can list a path with a `.` or `..` part, or one that starts with
`/`. Such a path makes the folder unreadable, and nothing outside the folder is read, stored, compared or written.

They run loop/improve.py as a subprocess. The requirement extends rule K10 in
docs/design/improvement-loop-release-4.md.
"""

import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import folder_fixtures as folders  # noqa: E402
import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import REAL_GIT  # noqa: E402
import test_loop_apply_acceptance as apply_tests  # noqa: E402
from test_loop_apply_acceptance import APPLIED  # noqa: E402
import test_loop_folders_acceptance as folder_tests  # noqa: E402
from test_loop_folders_acceptance import READY  # noqa: E402
from test_loop_items_acceptance import S1, S2  # noqa: E402

UNREADABLE = "the folder can't be read"
MARKER = "OUTSIDEMARKER"
STARTS = {"notes.md": "Notes.\n"}
CHANGES = {"notes.md": "Better.\n"}


def listed_by_git(case, folder):
    """The paths git lists there, as bytes, asked the way K10 asks."""
    result = subprocess.run([REAL_GIT, "-C", str(folder), "ls-files", "-z", "-co", "--exclude-standard",
                             "--deduplicate"], env=case.sandbox.env(GIT_ALLOW_PROTOCOL="none"), capture_output=True,
                            timeout=60, check=True)
    return result.stdout.split(b"\0")


def forge_index(case, folder, path):
    """Rewrite the index by hand so that it holds its own entries and one for this path, which `update-index` would
    refuse to add. Return the index's old bytes."""
    index = folder / ".git" / "index"
    before = index.read_bytes()
    entries = {}
    for line in case.git(folder, "ls-files", "-s", "-z").split("\0"):
        if line:
            fields, _, name = line.partition("\t")
            mode, sha, _stage = fields.split()
            entries[os.fsencode(name)] = (int(mode, 8), sha)
    spare = case.sandbox.root / "forged-blob"
    spare.write_text("Forged.\n", encoding="utf-8")
    entries[os.fsencode(path)] = (0o100644, case.git(folder, "hash-object", "-w", str(spare)))
    body = b"DIRC" + struct.pack(">II", 2, len(entries))
    for name in sorted(entries):
        mode, sha = entries[name]
        entry = struct.pack(">10I", 0, 0, 0, 0, 0, 0, mode, 0, 0, 0) + bytes.fromhex(sha)
        entry += struct.pack(">H", len(name)) + name
        body += entry + b"\0" * (8 - len(entry) % 8)
    index.write_bytes(body + hashlib.sha1(body).digest())
    case.assertIn(os.fsencode(path), listed_by_git(case, folder), "the fixture is dead: git doesn't list the path")
    return before


def write_outside(parent):
    """Files that stand beside a folder, in `parent`/other. Return that directory and its entries."""
    other = parent / "other"
    folders.write_folder(other, {"notes.md": f"{MARKER}-1\n", "deep.md": f"{MARKER}-2\n"})
    return other, folders.entries_of(other)


class DotPathReaderTests(folder_tests.FolderTestCase):
    """The review's snapshot and `repos add`."""

    def repository(self, name="tools"):
        return self.without_origin(name, {"notes.md": f"Notes of {name}.\n", "a/keep.md": "Kept.\n"})

    def stored_bytes(self, name):
        return folders.store_git(self.sandbox, self.store(name), "cat-file", "--batch-all-objects", "--batch")

    def test_given_a_listed_path_that_leads_out_when_added_then_the_folder_is_refused_and_the_path_is_named(self):
        self.configure()
        outside, entries = write_outside(self.sandbox.root / "work")
        absolute = str(outside / "notes.md")
        cases = (
            # label, the path the index is given, what the refusal must name on the line that says it can't be read
            ("starts with ..", "../other/notes.md", ["../other/notes.md"]),
            (".. further down", "a/../../other/deep.md", ["a/../../other/deep.md"]),
            (".. that ends inside the folder", "a/../notes.md", ["a/../notes.md"]),
            ("a . part", "a/./keep.md", ["a/./keep.md"]),
            ("absolute", absolute, [absolute]),
            (".. after a name that is skipped", ".git/../../other/notes.md", [".git/../../other/notes.md"]),
            (".. with a trailing slash", "../other/", ["../other/"]),
            ("control characters", "../other/HEADPART\n\r\x1b[31mTAILPART.md", ["HEADPART", "TAILPART"]),
        )
        for number, (label, path, named) in enumerate(cases):
            with self.subTest(label):
                # Given
                folder = self.repository(f"tools{number}")
                forge_index(self, folder, path)

                # When
                result = self.on_terminal("repos", "add", folder)

                # Then
                self.assertExit(result, 2)
                output = result.stdout + result.stderr
                self.assertNotIn(MARKER, output)
                self.assertNotIn("\x1b", output)
                lines = [line for line in output.splitlines() if f"{folder} can't be read: " in line]
                self.assertEqual(len(lines), 1, output)
                for part in named:
                    self.assertIn(part, lines[0])
                self.assertNotIn(str(folder), self.config()["repos"])
                self.assertEqual(folders.entries_of(outside), entries)

    def test_given_the_index_is_forged_when_reviewed_then_nothing_outside_is_stored_and_the_snapshot_stays(self):
        for path in ("../other/notes.md", "a/../../other/deep.md"):
            with self.subTest(path):
                # Given a folder reviewed while its index was sound.
                self.setUp()
                folder = self.repository()
                other = self.new_folder("other-notes")
                outside, entries = write_outside(self.sandbox.root / "work")
                self.configure(folder, other)
                self.clean_review(S1, cwd=folder)
                snapshot = self.snapshot("tools")
                self.assertIn(b"Notes of tools.", self.stored_bytes("tools"))
                forge_index(self, folder, path)
                log = len(self.worker_log())

                # When
                self.clean_review(S2, cwd=other)

                # Then
                self.assertNotIn(MARKER.encode(), self.stored_bytes("tools"))
                self.assertEqual(self.snapshot("tools"), snapshot)
                self.assertIn(path, self.worker_log()[log:])
                self.assertNotIn(MARKER, self.worker_log())
                self.assertEqual(folders.entries_of(outside), entries)

    def test_given_names_with_dots_a_submodule_and_a_nested_repository_when_reviewed_then_the_folder_is_read(self):
        # Given ordinary names that only hold dots, a submodule and an untracked nested repository.
        ordinary = {"..hidden": "One.\n", "a..b": "Two.\n", "...": "Three.\n", "..d/in.md": "Four.\n",
                    "..../in.md": "Five.\n", "end../in.md": "Six.\n"}
        folder = self.without_origin("tools", ordinary)
        self.without_origin("tools/lib", {"inner.txt": "NESTEDMARKER\n"})
        self.git(folder, "add", "lib")
        fixtures.commit_all(self.sandbox, folder, "Add the library")
        self.without_origin("tools/vendor", {"inner.txt": "NESTEDMARKER\n"})
        self.assertTrue(self.git(folder, "ls-files", "-s", "lib").startswith("160000"), "lib is no submodule")
        self.assertIn(b"vendor/", listed_by_git(self, folder))
        self.configure()

        # When
        self.assertExit(self.on_terminal("repos", "add", folder), 0)
        self.clean_review(S1, cwd=folder)

        # Then
        taken = folders.tree_files(self.sandbox, self.store("tools"), self.snapshot("tools"))
        self.assertEqual(taken, folders.as_entries(ordinary))
        self.assertNotIn(b"NESTEDMARKER", self.stored_bytes("tools"))


class DotPathApplyTests(apply_tests.ApplyTestCase):
    """`apply`, `--undo` and the check for a fix applied by hand."""

    def repository(self):
        """Make the folder a repository with a fix for it, and files beside it. Return the starts, the targets, the
        directory beside it and its entries, and the paths that lead there."""
        starts, targets = self.ready(CHANGES, STARTS)
        self.git(self.repo, "init", "-q", "-b", "main")
        fixtures.commit_all(self.sandbox, self.repo, "Start")
        outside, entries = write_outside(self.repo.parent)
        paths = {"relative": "../other/notes.md", "absolute": str(outside / "notes.md")}
        return starts, targets, outside, entries, paths

    def assertRefusedUnreadable(self, result, before, outside, entries, path):
        self.assertUnwritten(result, 1, before, UNREADABLE, path)
        self.assertNotIn(MARKER, result.stdout + result.stderr)
        self.assertEqual(folders.entries_of(outside), entries)

    def test_given_the_index_is_forged_when_applied_then_nothing_is_written(self):
        for kind in ("relative", "absolute"):
            with self.subTest(kind):
                # Given
                self.setUp()
                starts, _, outside, entries, paths = self.repository()
                forge_index(self, self.repo, paths[kind])

                # When
                result = self.apply()

                # Then
                self.assertRefusedUnreadable(result, starts, outside, entries, paths[kind])
                self.assertFalse(self.backup.exists())
                self.assertEqual(self.backup_refs(), {})
                self.assertState(1, *READY)

    def test_given_the_index_is_forged_after_apply_when_undone_then_the_fix_and_its_backup_stay(self):
        for kind in ("relative", "absolute"):
            with self.subTest(kind):
                # Given
                self.setUp()
                starts, targets, outside, entries, paths = self.repository()
                self.assertExit(self.apply(), 0)
                backup, refs = folders.entries_of(self.backup), self.backup_refs()
                sound = forge_index(self, self.repo, paths[kind])

                # When
                result = self.undo()

                # Then
                self.assertRefusedUnreadable(result, targets, outside, entries, paths[kind])
                self.assertEqual(folders.entries_of(self.backup), backup)
                self.assertEqual(self.backup_refs(), refs)
                self.assertState(1, *APPLIED)

                # And with the index sound again, the fix comes out.
                (self.repo / ".git" / "index").write_bytes(sound)
                self.assertExit(self.undo(), 0)
                self.assertEqual(self.contents(), starts)

    def test_given_a_fix_written_by_hand_and_a_forged_index_when_loaded_then_it_stays_open_until_the_index_is_sound(
            self):
        # Given
        _, targets, outside, entries, paths = self.repository()
        folders.write_folder(self.repo, CHANGES)
        sound = forge_index(self, self.repo, paths["relative"])

        # When
        output = self.status()

        # Then
        self.assertState(1, *READY)
        self.assertNotIn(MARKER, str(output))
        self.assertEqual((self.contents(), folders.entries_of(outside)), (targets, entries))

        # And with the index sound again, the same folder closes the fix.
        (self.repo / ".git" / "index").write_bytes(sound)
        self.status()
        self.assertState(1, *APPLIED)


if __name__ == "__main__":
    unittest.main()
