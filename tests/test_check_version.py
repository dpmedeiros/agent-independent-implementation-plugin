"""The version check passes only when both manifests agree on a version higher than the base ref's."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHECKER = Path(__file__).resolve().parents[1] / "tools/check_version.py"
ROOT_MANIFEST = "plugin.json"
CLAUDE_MANIFEST = ".claude-plugin/plugin.json"
BASE_VERSION = "0.2.72"


def isolated_environment(home):
    """Drop inherited Git settings so the user's configuration and repository cannot affect a run."""
    environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    environment.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    return environment


def snapshot(folder):
    return {
        str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None
        for path in folder.rglob("*")
    }


class CheckVersionTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.folder = Path(temporary.name)
        self.repo = self.folder / "repo"
        (self.repo / ".claude-plugin").mkdir(parents=True)
        self.environment = isolated_environment(self.folder)

        self.git("init", "--quiet", "--initial-branch=main")
        self.commit(BASE_VERSION, BASE_VERSION)

    def git(self, *arguments):
        identity = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
        subprocess.run(
            ["git", *identity, *arguments], cwd=self.repo, env=self.environment,
            check=True, capture_output=True, timeout=10,
        )

    def write_versions(self, root_version, claude_version):
        for name, version in ((ROOT_MANIFEST, root_version), (CLAUDE_MANIFEST, claude_version)):
            manifest = {
                "$schema": "https://example.invalid/plugin.schema.json",
                "name": "sample",
                "version": version,
                "author": {"name": "Test"},
                "extensions": {"com.example": {"version": "99.0.0"}},
            }
            (self.repo / name).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    def commit(self, root_version, claude_version):
        self.write_versions(root_version, claude_version)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", "--message=versions")

    def check(self, base_ref="HEAD"):
        return subprocess.run(
            [sys.executable, "-B", CHECKER, base_ref], cwd=self.repo, env=self.environment,
            capture_output=True, text=True, timeout=10,
        )

    def assert_accepted(self, result):
        self.assertEqual(0, result.returncode, result.stderr)

    def assert_rejected(self, result, *expected_in_reason):
        self.assertNotEqual(0, result.returncode, result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(1, len(result.stderr.strip().splitlines()), result.stderr)
        for expected in expected_in_reason:
            self.assertIn(expected, result.stderr)

    def test_given_both_manifests_raised_when_checked_then_it_passes(self):
        for version in ("0.2.73", "0.3.0", "1.0.0"):
            with self.subTest(version=version):
                # Given
                self.write_versions(version, version)

                # When
                result = self.check()

                # Then
                self.assert_accepted(result)

    def test_given_an_unchanged_version_when_checked_then_it_is_rejected(self):
        self.assert_rejected(self.check(), BASE_VERSION)

    def test_given_a_lowered_version_when_checked_then_it_is_rejected(self):
        for version in ("0.2.71", "0.1.99"):
            with self.subTest(version=version):
                # Given
                self.write_versions(version, version)

                # When
                result = self.check()

                # Then
                self.assert_rejected(result, version)

    def test_given_two_raised_but_different_versions_when_checked_then_the_reason_shows_both(self):
        for root_version, claude_version in (("0.2.74", "0.2.73"), ("0.2.73", "0.2.74")):
            with self.subTest(root=root_version, claude=claude_version):
                # Given
                self.write_versions(root_version, claude_version)

                # When
                result = self.check()

                # Then
                self.assert_rejected(result, root_version, claude_version)

    def test_given_a_two_digit_patch_when_compared_with_a_one_digit_patch_then_the_order_is_numeric(self):
        # Given
        self.commit("0.2.9", "0.2.9")
        self.write_versions("0.2.10", "0.2.10")

        # When
        raised = self.check()
        self.commit("0.2.10", "0.2.10")
        self.write_versions("0.2.9", "0.2.9")
        lowered = self.check()

        # Then
        self.assert_accepted(raised)
        self.assert_rejected(lowered, "0.2.9")

    def test_given_disagreeing_base_manifests_when_the_version_only_beats_the_lower_one_then_it_is_rejected(self):
        for root_base, claude_base in (("0.2.72", "0.2.80"), ("0.2.80", "0.2.72")):
            with self.subTest(root=root_base, claude=claude_base):
                # Given
                self.commit(root_base, claude_base)
                self.write_versions("0.2.75", "0.2.75")

                # When
                result = self.check()

                # Then
                self.assert_rejected(result, "0.2.75")

    def test_given_the_raised_version_is_committed_when_checked_against_an_earlier_ref_then_that_ref_is_used(self):
        # Given
        self.git("tag", "base")
        self.commit("0.2.73", "0.2.73")

        # When
        against_earlier_ref = self.check("base")
        against_head = self.check("HEAD")

        # Then
        self.assert_accepted(against_earlier_ref)
        self.assert_rejected(against_head, "0.2.73")

    def test_given_an_unknown_base_ref_when_checked_then_the_reason_names_it(self):
        # Given
        self.write_versions("0.2.73", "0.2.73")

        # When
        result = self.check("no-such-ref")

        # Then
        self.assert_rejected(result, "no-such-ref")

    def test_given_a_version_that_is_not_three_integers_when_checked_then_the_reason_shows_it(self):
        for version in ("0.3", "0.3.0.1", "0.3.x", "0.3.0-rc1", "v0.3.0"):
            with self.subTest(version=version):
                # Given
                self.write_versions(version, version)

                # When
                result = self.check()

                # Then
                self.assert_rejected(result, version)

    def test_given_a_remote_when_checks_pass_and_fail_then_files_index_and_refs_are_unchanged(self):
        # Given
        self.git("clone", "--quiet", "--bare", ".", str(self.folder / "origin.git"))
        self.git("remote", "add", "origin", str(self.folder / "origin.git"))
        self.write_versions("0.2.73", "0.2.73")
        before = snapshot(self.repo)

        # When
        passing = self.check("HEAD")
        failing = self.check("origin/main")

        # Then
        self.assert_accepted(passing)
        self.assert_rejected(failing, "origin/main")
        self.assertEqual(before, snapshot(self.repo))


if __name__ == "__main__":
    unittest.main()
