"""Exercise guidance selection and grading against real Git revisions without a model."""

from importlib.util import find_spec
import json
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch


GUIDE = "guides/testing.md"
LABEL = "**Storage.**"
DIRECTORY = "evals/storage"
TASK = "Judge the copy plan and the deletion plan in that order."
KEY = {"decisions": ["allow", "reject"]}
SCHEMA = {
    "type": "object", "required": ["decisions"], "additionalProperties": False,
    "properties": {"decisions": {
        "type": "array", "minItems": 2, "maxItems": 2,
        "items": {"type": "string", "enum": ["allow", "reject", "insufficient"]},
    }},
}


def git(root, *args):
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=Fixture",
         "-c", "user.email=fixture@example.test", "-c", "commit.gpgsign=false", *args],
        cwd=root, capture_output=True, text=True, check=True,
    ).stdout.strip()


def commit(root):
    git(root, "add", "-A")
    git(root, "commit", "-qm", "Fixture revision")
    return git(root, "rev-parse", "HEAD")


class GuidanceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="guidance tests ")))
        git(self.root, "init", "-q")
        self.guide = self.root / GUIDE
        self.guide.parent.mkdir()
        self.guide.write_text("**Storage.** Compare names.\n\n**Logs.** Keep receipts.\n")
        self.directory = self.root / DIRECTORY
        self.directory.mkdir(parents=True)
        (self.directory / "task.md").write_text(TASK)
        (self.directory / "expected.json").write_text(json.dumps(KEY))
        (self.directory / "response.schema.json").write_text(json.dumps(SCHEMA))
        self.base = commit(self.root)
        self.review = Mock(return_value=KEY)
        self.replay = Mock(return_value=None)

        self.assertIsNotNone(find_spec("evals.guidance"), "Missing shared guidance runner evals.guidance")
        from evals import guidance
        self.run_suites = guidance.run
        self.suite = guidance.Suite
        self.storage = self.suite("storage", GUIDE, LABEL, DIRECTORY)

    def test_bundled_filesystem_suite_grades_all_eight_decisions_from_its_own_guide(self):
        project = Path(__file__).resolve().parents[1]
        guide = "skills/independent-implementation/references/test-design.md"
        directory = ".agents/evals/filesystem-identity"
        suite = self.suite(name="filesystem-identity", guide=guide, label="**Filesystem identity.**",
                           directory=directory)
        (self.root / guide).parent.mkdir(parents=True)
        shutil.copyfile(project / guide, self.root / guide)
        cases = shutil.copytree(project / directory, self.root / directory)
        key = json.loads((cases / "expected.json").read_text())
        self.assertEqual(len(key["decisions"]), 8)
        reviewer = Mock(return_value=key)

        selected = self.run_suites(self.root, commit(self.root), [self.base], [suite], reviewer)

        self.assertEqual(selected, ["filesystem-identity"])
        reviewer.assert_called_once()
        name, prompt, schema = reviewer.call_args.args
        self.assertEqual(name, "filesystem-identity")
        self.assertIn((cases / "task.md").read_text().strip(), prompt)
        self.assertEqual(schema, json.loads((cases / "response.schema.json").read_text()))
        self.assertEqual(schema["properties"]["decisions"]["minItems"], 8)
        self.assertEqual(schema["properties"]["decisions"]["maxItems"], 8)

    def test_empty_base_list_compares_all_introduced_guides_with_an_empty_tree(self):
        logs = self.suite("logs", "guides/logs.md", "**Logs.**", "evals/logs", replay=self.replay, model=False)
        (self.root / logs.guide).write_text("**Logs.** Keep receipts.\n")
        head = commit(self.root)

        selected = self.run_suites(self.root, head, [], [self.storage, logs], self.review)

        self.assertCountEqual(selected, ["storage", "logs"])
        self.review.assert_called_once()
        self.replay.assert_called_once_with()

    def test_case_only_rename_removes_the_exact_registered_git_path(self):
        renamed = "guides/Testing.md"
        git(self.root, "mv", GUIDE, "guides/intermediate.md")
        git(self.root, "mv", "guides/intermediate.md", renamed)
        head = commit(self.root)
        self.assertEqual(git(self.root, "ls-tree", "-r", "--name-only", head, "guides"), renamed)
        self.assertEqual(git(self.root, "rev-parse", f"{self.base}:{GUIDE}"),
                         git(self.root, "rev-parse", f"{head}:{renamed}"))

        # Keep the Git checkout native while exercising Windows path equality on Linux too.
        for host_path in (Path, PureWindowsPath):
            with self.subTest(host=host_path), patch("evals.guidance.Path", host_path, create=True):
                with self.assertRaisesRegex(ValueError, "testing.md"):
                    self.run_suites(self.root, head, [self.base], [self.storage], self.review)
                self.review.assert_not_called()

    def test_each_changed_paragraph_runs_once_across_multiple_bases(self):
        self.guide.write_text("**Storage.** Compare names.\n\n**Logs.** Retain receipts.\n")
        earlier = commit(self.root)
        self.guide.write_text("**Storage.** Open both files.\nCompare handles.\n\n**Logs.** Retain receipts.\n")
        changed = commit(self.root)
        (self.root / "notes").write_text("Unrelated edit")
        head = commit(self.root)
        logs = self.suite("logs", GUIDE, "**Logs.**", "evals/logs", replay=self.replay, model=False)

        selected = self.run_suites(self.root, head, [changed, earlier, self.base], [logs, self.storage], self.review)

        self.assertCountEqual(selected, ["storage", "logs"])
        self.replay.assert_called_once_with()
        self.review.assert_called_once()
        name, prompt, schema = self.review.call_args.args
        self.assertEqual(name, "storage")
        self.assertEqual(schema, SCHEMA)
        self.assertIn(TASK, prompt)
        self.assertIn("Open both files.", prompt)
        self.assertIn("Compare handles.", prompt)
        self.assertNotIn("Compare names.", prompt)
        self.assertNotIn("Retain receipts.", prompt)
        self.assertNotRegex(prompt, r"decisions\W+allow\W+reject")

    def test_unrelated_paragraph_and_similar_watch_name_skip_both_checks(self):
        suite = self.suite("storage", GUIDE, LABEL, DIRECTORY, watch=("adapter.py",), replay=self.replay)
        self.guide.write_text("**Storage.** Compare names.\n\n**Logs.** Rotate weekly.\n")
        (self.root / "adapter.py.bak").write_text("backup")

        self.assertEqual(self.run_suites(self.root, commit(self.root), [self.base], [suite], self.review), [])
        self.review.assert_not_called()
        self.replay.assert_not_called()

    def test_suite_files_and_watched_path_each_run_both_checks(self):
        suite = self.suite("storage", GUIDE, LABEL, DIRECTORY, watch=("adapter.py",), replay=self.replay)
        previous = self.base
        for path in (self.directory / "task.md", self.directory / "expected.json",
                     self.directory / "response.schema.json", self.root / "adapter.py"):
            with self.subTest(path=path.name):
                self.review.reset_mock()
                self.replay.reset_mock()
                with path.open("a") as stream:
                    stream.write("\n")
                head = commit(self.root)
                selected = self.run_suites(self.root, head, [previous], [suite], self.review)
                self.assertEqual(selected, ["storage"])
                self.replay.assert_called_once_with()
                self.review.assert_called_once()
                previous = head

    def test_updated_gitlink_selects_a_nested_watch_for_replay_without_a_reviewer(self):
        nested = self.root / "vendor/plugin"
        nested.mkdir(parents=True)
        git(nested, "init", "-q")
        (nested / "runner.py").write_text("# First revision")
        commit(nested)
        previous = commit(self.root)
        (nested / "runner.py").write_text("# Second revision")
        commit(nested)
        head = commit(self.root)
        self.assertTrue(git(self.root, "ls-tree", head, "vendor/plugin").startswith("160000 commit "))
        suite = self.suite("replay", GUIDE, LABEL, "evals/replay", watch=("vendor/plugin/runner.py",),
                           replay=self.replay, model=False)

        self.assertEqual(self.run_suites(self.root, head, [previous], [suite]), ["replay"])
        self.replay.assert_called_once_with()

    def test_failed_replay_blocks_a_combined_suite_even_with_a_correct_model_answer(self):
        self.replay.side_effect = RuntimeError("replay failed")
        suite = self.suite("storage", GUIDE, LABEL, DIRECTORY, replay=self.replay)
        self.guide.write_text("**Storage.** Use object identifiers.\n")
        with self.assertRaises((RuntimeError, ValueError)):
            self.run_suites(self.root, commit(self.root), [self.base], [suite], self.review)
        self.replay.assert_called_once_with()

    def test_missing_or_duplicate_paragraph_blocks_review(self):
        for text in ("No policy.", "**Storage.** One.\n\n**Storage.** Two."):
            with self.subTest(text=text):
                self.guide.write_text(text)
                with self.assertRaises(ValueError):
                    self.run_suites(self.root, commit(self.root), [self.base], [self.storage], self.review)
                self.review.assert_not_called()

    def test_invalid_key_blocks_review_even_when_the_model_would_match(self):
        for decisions in (["allow"], ["allow", "reject", "allow"], ["allow", "other"]):
            with self.subTest(decisions=decisions):
                invalid = {"decisions": decisions}
                (self.directory / "expected.json").write_text(json.dumps(invalid))
                self.review.return_value = invalid
                with self.assertRaises(ValueError):
                    self.run_suites(self.root, commit(self.root), [self.base], [self.storage], self.review)
                self.review.assert_not_called()

    def test_model_suite_requires_a_reviewer_and_exact_ordered_decisions(self):
        self.guide.write_text("**Storage.** Inspect the destination.\n")
        head = commit(self.root)
        with self.assertRaises(ValueError):
            self.run_suites(self.root, head, [self.base], [self.storage])

        for reply in ({}, {"decisions": ["reject", "allow"]}, {**KEY, "extra": True}):
            with self.subTest(reply=reply):
                reviewer = Mock(return_value=reply)
                with self.assertRaises(ValueError):
                    self.run_suites(self.root, head, [self.base], [self.storage], reviewer)
                reviewer.assert_called_once()
