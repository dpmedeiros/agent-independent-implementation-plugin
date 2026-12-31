"""Acceptance tests for K10's ignore files that git takes from the index: in a folder that holds `.git`, a `.gitignore`
that the index marks skip-worktree, with no regular file at its path and an object that isn't there, leaves the folder's
ignore rules unknown, so the folder is unreadable, whatever the git version says about it.

They run loop/improve.py as a subprocess. The requirement extends rule K10 in
docs/design/improvement-loop-release-4.md.
"""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import folder_fixtures as folders  # noqa: E402
import git_fixtures as fixtures  # noqa: E402
import test_loop_apply_acceptance as apply_tests  # noqa: E402
from test_loop_apply_acceptance import APPLIED  # noqa: E402
import test_loop_folders_acceptance as folder_tests  # noqa: E402
from test_loop_folders_acceptance import READY, UNSAFE  # noqa: E402
from test_loop_items_acceptance import S1, S2, loop_branch  # noqa: E402

UNREADABLE = "the folder can't be read"
STARTS = {"notes.md": "Notes.\n"}
CHANGES = {"notes.md": "Better.\n"}
SKIP = ("--skip-worktree",)
BOTH_MARKS = ("--skip-worktree", "--assume-unchanged")


def loose_object(case, folder, path):
    """Where the repository keeps the object the index has for this path."""
    sha = case.git(folder, "rev-parse", f":{path}").strip()
    return folder / ".git" / "objects" / sha[:2] / sha[2:]


def take_off_disk(case, folder, path, marks=SKIP):
    """Mark a tracked file and remove it, with the directories that leaves empty."""
    for mark in marks:
        case.git(folder, "update-index", mark, path)
    (folder / path).unlink()
    for parent in Path(path).parents:
        if parent.parts and not any((folder / parent).iterdir()):
            (folder / parent).rmdir()


class MissingIgnoreApplyTests(apply_tests.ApplyTestCase):
    """`apply` and `--undo` in a folder that holds `.git`."""

    def repository(self, on_disk=(), off_disk=(), changes=CHANGES):
        """Make the folder a repository with a fix for it, whose base holds the files that are to stay on disk, and
        commit both those and the `off_disk` ignore files. Return the starts and the targets."""
        starts, targets = self.ready(changes, {**STARTS, **dict(on_disk)})
        folders.write_folder(self.repo, {path: "*.log\n" for path in off_disk})
        self.git(self.repo, "init", "-q", "-b", "main")
        fixtures.commit_all(self.sandbox, self.repo, "Start")
        return starts, targets

    def test_given_an_ignore_file_git_takes_from_the_index_with_no_object_when_applied_then_nothing_is_written(self):
        covered = {"docs/app.log": "IGNOREDMARKER\n"}
        cases = (
            # label, the ignore file, its marks, untracked files, is a directory at its path, and the mode and object the
            # index is given for it instead of the file's own, which is then removed
            ("top, nothing untracked", ".gitignore", SKIP, {}, False, None),
            ("in a directory that isn't on disk", "old docs/.gitignore", SKIP, {}, False, None),
            ("beside a file its rules cover", "docs/.gitignore", SKIP, covered, False, None),
            ("also assumed unchanged", ".gitignore", BOTH_MARKS, {}, False, None),
            ("a directory at its path", ".gitignore", SKIP, {}, True, None),
            ("a submodule entry with no object", ".gitignore", SKIP, {}, False, ("160000", "1" * 40)),
            ("its object a commit, as a submodule", ".gitignore", SKIP, {}, False, ("160000", "HEAD")),
            ("its object a tree, as a file", ".gitignore", SKIP, {}, False, ("100644", "HEAD^{tree}")),
        )
        for label, ignore, marks, untracked, directory, recorded in cases:
            with self.subTest(label):
                # Given
                self.setUp()
                changes = {**CHANGES, "docs/new.log": "Past the rules.\n"} if untracked is covered else CHANGES
                self.repository({"docs/a.md": "A\n"}, [ignore], changes)
                stored = loose_object(self, self.repo, ignore)
                if recorded:
                    mode, name = recorded
                    sha = self.git(self.repo, "rev-parse", name) if name.startswith("HEAD") else name
                    self.git(self.repo, "update-index", "--add", "--cacheinfo", f"{mode},{sha},{ignore}")
                take_off_disk(self, self.repo, ignore, marks)
                folders.write_folder(self.repo, untracked)
                if directory:
                    (self.repo / ignore).mkdir()
                if not recorded:
                    stored.unlink()
                before, snapshot = self.contents(), self.snapshot()

                # When
                result = self.apply()

                # Then
                self.assertUnwritten(result, 1, before, UNREADABLE, ignore)
                self.assertNotIn(f"{self.repo}/{ignore}", result.stdout + result.stderr)
                self.assertFalse(self.backup.exists())
                self.assertEqual(self.backup_refs(), {})
                self.assertEqual(self.snapshot(), snapshot)
                self.assertState(1, *READY)

    def test_given_the_object_goes_after_apply_when_undone_then_the_fix_and_its_backup_stay(self):
        # Given a fix applied while the object was there, in a folder with nothing untracked.
        starts, targets = self.repository(off_disk=[".gitignore"])
        stored = loose_object(self, self.repo, ".gitignore")
        content = stored.read_bytes()
        take_off_disk(self, self.repo, ".gitignore")
        self.assertExit(self.apply(), 0)
        self.assertEqual(self.contents(), targets)
        backup, refs = folders.entries_of(self.backup), self.backup_refs()
        stored.unlink()

        # When
        result = self.undo()

        # Then
        self.assertUnwritten(result, 1, targets, UNREADABLE, ".gitignore")
        self.assertEqual(folders.entries_of(self.backup), backup)
        self.assertEqual(self.backup_refs(), refs)
        self.assertState(1, *APPLIED)

        # And with the object back, the fix comes out.
        stored.write_bytes(content)
        self.assertExit(self.undo(), 0)
        self.assertEqual(self.contents(), starts)

    def test_given_an_object_git_does_not_need_for_its_rules_when_applied_and_undone_then_both_work(self):
        cases = (
            # label, the file, is it marked, is it on disk, is its object there
            ("marked, gone, its object in a pack", "old docs/.gitignore", True, False, True),
            ("on disk and not marked", ".gitignore", False, True, False),
            ("on disk and marked", ".gitignore", True, True, False),
            ("gone and not marked", ".gitignore", False, False, False),
            ("a marked file with another name", "docs/keep.gitignore", True, False, False),
        )
        for label, path, marked, on_disk, present in cases:
            with self.subTest(label):
                # Given
                self.setUp()
                stays = {path: "*.log\n"} if on_disk else {}
                starts, targets = self.repository(stays, [] if on_disk else [path])
                stored = loose_object(self, self.repo, path)
                if marked:
                    self.git(self.repo, "update-index", "--skip-worktree", path)
                if not on_disk:
                    (self.repo / path).unlink()
                if present:
                    self.git(self.repo, "repack", "-a", "-d", "-q")
                    self.assertFalse(stored.exists(), "the object is still loose")
                else:
                    stored.unlink()

                # When / Then
                self.assertExit(self.apply(), 0)
                self.assertEqual(self.contents(), targets)
                self.assertExit(self.undo(), 0)
                self.assertEqual(self.contents(), starts)


class MissingIgnoreReaderTests(folder_tests.FolderTestCase):
    """The review's snapshot and `repos add`, which read through K10 too."""

    def repository(self, name):
        """A repository with no origin whose ignore file is only in its index, and a file those rules cover. Return it
        and where the ignore file's object is."""
        folder = self.without_origin(name, {".gitignore": "*.log\n", "notes.md": f"Notes of {name}.\n"})
        stored = loose_object(self, folder, ".gitignore")
        take_off_disk(self, folder, ".gitignore")
        folders.write_folder(folder, {"app.log": "IGNOREDMARKER\n"})
        return folder, stored

    def stored_bytes(self, name):
        return folders.store_git(self.sandbox, self.store(name), "cat-file", "--batch-all-objects", "--batch")

    def test_given_the_object_goes_when_reviewed_then_no_ignored_file_is_stored_and_the_snapshot_stays(self):
        # Given a folder reviewed while the object was there, so its rules applied.
        folder, stored = self.repository("tools")
        other = self.new_folder("other-notes")
        self.configure(folder, other)
        self.clean_review(S1, cwd=folder)
        snapshot = self.snapshot("tools")
        self.assertIn(b"Notes of tools.", self.stored_bytes("tools"))
        self.assertNotIn(b"IGNOREDMARKER", self.stored_bytes("tools"))
        stored.unlink()
        log = len(self.worker_log())

        # When
        self.clean_review(S2, cwd=other)

        # Then
        self.assertEqual(self.input_of(S2)["user_repos"], [str(other)])
        self.assertEqual(self.snapshot("tools"), snapshot)
        self.assertNotIn(b"IGNOREDMARKER", self.stored_bytes("tools"))
        self.assertIn("tools", self.worker_log()[log:])

    def test_given_the_object_is_missing_when_added_then_the_folder_is_refused_as_unreadable(self):
        # Given
        self.configure()
        folder, stored = self.repository("tools")
        content = stored.read_bytes()
        stored.unlink()

        # When
        result = self.on_terminal("repos", "add", folder)

        # Then
        self.assertExit(result, 2)
        output = " ".join((result.stdout + result.stderr).split())
        self.assertIn(f"{folder} can't be read: ", output)
        self.assertIn(".gitignore", output)
        self.assertNotIn(str(folder), self.config()["repos"])

        # And with the object there it is added.
        stored.write_bytes(content)
        self.assertExit(self.on_terminal("repos", "add", folder), 0)
        self.assertIn(str(folder), self.config()["repos"])

    def sparse_partial_clone(self):
        """A sparse partial clone with no remote named `origin`, which never fetched `vendor/.gitignore`. Return it and
        that object's name."""
        source = self.without_origin("source", {"vendor/.gitignore": "*.log\n", "vendor/lib.md": "Lib.\n",
                                                "docs/a.md": "A\n", "notes.md": "Notes.\n"}, "upstream")
        self.git(source, "config", "uploadpack.allowFilter", "true")
        self.git(source, "config", "uploadpack.allowAnySHA1InWant", "true")
        folder = self.sandbox.root / "work" / "tools"
        self.git(source, "clone", "-q", "-o", "upstream", "--filter=blob:none", "--no-checkout", source.as_uri(),
                 str(folder))
        self.git(folder, "sparse-checkout", "init", "--cone")
        self.git(folder, "sparse-checkout", "set", "docs")
        self.git(folder, "checkout", "-q", "main")
        sha = self.git(folder, "rev-parse", ":vendor/.gitignore")
        self.assertEqual(self.git(folder, "remote"), "upstream")
        self.assertFalse((folder / "vendor").exists())
        self.assertIn(f"?{sha}", self.git(folder, "rev-list", "--objects", "--all", "--missing=print").split())
        return folder, sha

    def test_given_a_sparse_partial_clone_when_added_then_the_refusal_names_the_file_and_nothing_is_fetched(self):
        for label, untracked in (("nothing untracked", {}),
                                 ("an untracked file under it", {"vendor/app.log": "IGNOREDMARKER\n"})):
            with self.subTest(label):
                # Given
                self.setUp()
                self.configure()
                folder, sha = self.sparse_partial_clone()
                folders.write_folder(folder, untracked)
                before = folders.entries_of(folder, git=True)

                # When
                result = self.on_terminal("repos", "add", folder)

                # Then
                self.assertExit(result, 2)
                output = " ".join((result.stdout + result.stderr).split())
                self.assertIn(f"{folder} can't be read: ", output)
                self.assertEqual(folders.entries_of(folder, git=True), before)
                self.assertNotIn(str(folder), self.config()["repos"])
                self.assertIn("vendor/.gitignore", output)

                # And once the user has fetched the object, which the remote can still serve, the folder is added.
                self.git(folder, "cat-file", "blob", sha)
                self.assertExit(self.on_terminal("repos", "add", folder), 0)
                self.assertIn(str(folder), self.config()["repos"])


class MissingIgnoreSafePathTests(folder_tests.FolderTestCase):
    """The safe-path test (K33), at a fix run's import and at a due check, which read the ignore rules through K10."""

    STARTS = {"notes.md": "Notes.\n"}
    FIX = {"new.log": "Past the rules.\n", "notes.md": "Better.\n"}

    def stored_check(self):
        return self.item(1)["change"]["check"]

    def test_given_the_object_goes_before_a_fix_is_checked_then_no_result_is_stored_until_it_is_back(self):
        for label in ("at a fix run's import", "at a due check"):
            with self.subTest(label):
                # Given a folder whose rules, only in its index, ignore a path that the fix writes.
                self.setUp()
                folder = self.without_origin("tools", {".gitignore": "*.log\n", **self.STARTS})
                stored = loose_object(self, folder, ".gitignore")
                content = stored.read_bytes()
                take_off_disk(self, folder, ".gitignore")
                self.configure(folder)

                # When the object goes after the folder's snapshot was taken.
                if label == "at a due check":
                    self.prepare(self.FIX, 1, "tools", self.STARTS)
                    stored.unlink()
                    self.listed()
                else:
                    self.seed("tools")
                    running, release = self.start_gated_fix(1, loop_branch("tools"), self.FIX)
                    stored.unlink()
                    release()
                    self.finish_fix(1, running)

                # Then neither that check nor the next listing's stores a result.
                self.assertIsNone(self.stored_check())
                self.listed()
                self.assertIsNone(self.stored_check())

                # And with the object back, the retried check blocks the fix.
                stored.write_bytes(content)
                self.listed()
                self.assertEqual((self.item(1)["state"], self.item(1)["reason"]), UNSAFE)


if __name__ == "__main__":
    unittest.main()
