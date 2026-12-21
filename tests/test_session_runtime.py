"""Identify a live Linux app-server ancestor in an isolated paired installation."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
COMMAND = ROOT / "skills/setup-engineering-roles/scripts/session_runtime.py"
UPSTREAM = "1" * 40
FORK = "2" * 40
OLDER_UPSTREAM = "3" * 40
OLDER_FORK = "4" * 40


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux process executable identity")
class SessionRuntimeTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name)
        self.paired = self.home / ".local/state/conocidex/paired"
        self.cwd = self.home / "project-named-conocidex"
        self.cwd.mkdir()
        # A harmless shell fixture keeps a process with argv [codex, app-server]
        # alive while the ordinary Python entry point observes its ancestors.
        (self.cwd / "app-server").write_text('"$PYTHON" -B "$COMMAND"\nexit $?\n', encoding="utf-8")
        self.shell = Path(shutil.which("sh")).read_bytes()
        self.env = {
            "HOME": str(self.home), "PATH": os.defpath, "PYTHON": sys.executable, "COMMAND": str(COMMAND),
        }

    def release(self, upstream=UPSTREAM, fork=FORK, same_binary=False):
        release = self.paired / "releases" / f"{upstream}-{fork}"
        packages = {}
        for kind, revision in (("upstream", upstream), ("conocidex", fork)):
            package = release / kind
            binary = package / "bin/codex"
            binary.parent.mkdir(parents=True)
            marker = b"shared" if same_binary else revision.encode("ascii")
            binary.write_bytes(self.shell + marker)
            binary.chmod(0o755)
            (package / "source-revision").write_text(revision + "\n", encoding="ascii")
            metadata = {"layoutVersion": 1, "version": "0.180.0-alpha.11", "entrypoint": "bin/codex"}
            (package / "codex-package.json").write_text(json.dumps(metadata), encoding="utf-8")
            hashes = {name: hashlib.sha256((package / name).read_bytes()).hexdigest()
                      for name in ("bin/codex", "source-revision", "codex-package.json")}
            packages[kind] = {"revision": revision, "sha256": hashes}
        (release / "pair.json").write_text(json.dumps({"packages": packages}), encoding="utf-8")
        return release

    def observe(self, executable, argument="app-server"):
        result = subprocess.run([executable, argument], cwd=self.cwd, env=self.env,
                                capture_output=True, text=True, timeout=15)
        self.assertTrue(result.stdout.strip(), result.stderr)
        return json.loads(result.stdout)

    def assert_identity(self, executable, kind, revision):
        observation = self.observe(executable)
        self.assertEqual(kind, observation["kind"], observation)
        self.assertEqual(revision, observation["revision"], observation)

    def test_same_versions_report_distinct_kinds_and_revisions(self):
        release = self.release()
        (self.paired / "current").symlink_to(release, target_is_directory=True)
        self.assert_identity(release / "upstream/bin/codex", "codex", UPSTREAM)
        self.assert_identity(release / "conocidex/bin/codex", "conocidex", FORK)

    def test_installed_copy_of_retained_fork_keeps_its_revision_after_pair_update(self):
        old = self.release(OLDER_UPSTREAM, OLDER_FORK)
        new = self.release()
        (self.paired / "current").symlink_to(new, target_is_directory=True)
        installed = self.home / "installed/bin/codex"
        installed.parent.mkdir(parents=True)
        shutil.copy2(old / "conocidex/bin/codex", installed)
        self.assert_identity(installed, "conocidex", OLDER_FORK)

    def test_installed_copy_matching_both_flavours_is_unknown(self):
        release = self.release(same_binary=True)
        (self.paired / "current").symlink_to(release, target_is_directory=True)
        installed = self.home / "installed/bin/codex"
        installed.parent.mkdir(parents=True)
        shutil.copy2(release / "upstream/bin/codex", installed)
        self.assert_identity(installed, "unknown", None)

    def test_unmatched_app_server_stays_unknown_despite_fork_name_and_working_directory(self):
        release = self.release()
        (self.paired / "current").symlink_to(release, target_is_directory=True)
        executable = self.home / "conocidex"
        executable.write_bytes(self.shell)
        executable.chmod(0o755)
        self.assert_identity(executable, "unknown", None)

    def test_sandbox_helper_alone_does_not_confirm_a_session_host(self):
        release = self.release()
        (self.paired / "current").symlink_to(release, target_is_directory=True)
        helper = "codex-linux-sandbox"
        shutil.copy2(self.cwd / "app-server", self.cwd / helper)
        result = self.observe(release / "conocidex/bin/codex", helper)
        self.assertEqual("unknown", result["kind"], result)
        self.assertIsNone(result["revision"], result)
