"""The repository's own setup: its version numbers, offline CI workflow and ignore file."""
import json
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "offline.yml"


class RepositorySetupTests(unittest.TestCase):
    def test_given_each_manifest_when_read_then_its_version_is_three_integers(self):
        for relative in ("plugin.json", ".claude-plugin/plugin.json"):
            with self.subTest(manifest=relative):
                version = json.loads((ROOT / relative).read_text(encoding="utf-8"))["version"]
                self.assertRegex(version, r"\A[0-9]+\.[0-9]+\.[0-9]+\Z")

    def test_given_the_offline_workflow_when_read_then_it_runs_on_ubuntu_and_macos(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        for expected in ("matrix", "ubuntu-24.04", "macos-latest"):
            self.assertIn(expected, workflow)

    def test_given_the_offline_workflow_when_read_then_it_sets_up_python_3_12_from_a_pinned_action(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertRegex(workflow, r"uses:\s*actions/setup-python@[0-9a-f]{40}\b")
        self.assertRegex(workflow, r"(?m)python-version:\s*['\"]?3\.12['\"]?\s*$")

    def test_given_the_ignore_file_when_read_then_python_caches_are_ignored(self):
        lines = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("__pycache__/", lines)
        self.assertIn("*.pyc", lines)


if __name__ == "__main__":
    unittest.main()
