"""Acceptance tests: repository config planted in the event's cwd must not run code while the commit hook inspects git.

The vector cases pipe a PreToolUse Bash event for `git commit -m x` into `python3 -I hooks/shell_guard.py`, with `cwd`
set to a throwaway repository whose config names a payload script. The payload only creates a marker file in the
test's temporary directory. The hook must leave the marker absent and still return its normal decision for that
repository. Each of vectors 1-4 has a control that runs the hook's pre-hardening git command, hardcoded here, in the
same fixture and sees the marker appear, so a passing vector test cannot come from a dead fixture.

The second-barrier test does not run the hook script. It captures the git argv and environment that the hook's name
search builds, then runs that exact command in the vector 5 fixture without `GIT_NO_LAZY_FETCH`, as a git that ignores
the variable would, and expects no marker. Its control runs the same captured command without `GIT_ALLOW_PROTOCOL`
as well, and sees the marker appear.

The unreadable-index cases pipe a commit event into the Claude guard, and in the blobless clone also into the Conocidex
guard, `hooks/conocidex/commit_guard.py`. In a blobless clone where rename detection needs an absent blob, both guards
must decide as for a readable index, without fetching the blob. Outside a repository the Claude guard stays silent,
and with a corrupt index it asks.
"""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

COMMIT_COMMAND = "git commit -m x"
SHELL_SCRIPT = "deploy.sh"  # A script by its extension, so the hook searches the index for a test naming it.
EXECUTABLE = "build-tool"  # An extensionless executable, so the hook reads its staged first line.
INCLUDED_CONFIG = "settings.anything"
# The blobless-clone fixture: a file inside the sparse checkout, a file outside it whose deletion is staged, and a new
# executable script.
KEPT_FILE = "keep/a.txt"
DELETED_FILE = "other/old.txt"
DELETED_TEXT = "".join("line " + str(number) + ": the quick brown fox jumps over the lazy dog\n"
                       for number in range(40))
NEW_SCRIPT = "run.sh"
NEW_TEXT_FILE = "notes.txt"
UNCOVERED_SCRIPT_REASON = "No test file matches or names the following new scripts. Confirm the missing tests: "
INDEX_READ_FAILURE_REASON = (
    "Could not read the staged Git index, so new scripts could not be checked for tests. Confirm the commit."
)
# Variables that would point git at another repository or change its config or fetch behavior for the whole test.
INHERITED_GIT_VARIABLES = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_COMMON_DIR", "GIT_CEILING_DIRECTORIES",
    "GIT_NO_LAZY_FETCH", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CONFIG_SYSTEM",
    "GIT_OPTIONAL_LOCKS", "GIT_TERMINAL_PROMPT", "GIT_SSH", "GIT_SSH_COMMAND", "GIT_ALLOW_PROTOCOL",
    "GIT_PROTOCOL_FROM_USER",
)
# The hook's git commands as they are today, without the hardening options.
UNHARDENED_STAGED_FILES = ["git", "diff", "--cached", "--no-relative", "--raw", "--diff-filter=AM", "-z"]
UNHARDENED_NAME_SEARCH = ["git", "grep", "--cached", "--no-color", "--full-name", "-I", "-l", "-F", "-z", "-e",
                          SHELL_SCRIPT, "--", ":/"]


class IsolatedRepositoryTestCase(support.GateTestCase):
    """A throwaway repository, a payload and a marker, with git isolated from the system and global config."""

    def setUp(self):
        super().setUp()
        root = Path(self.workdir)
        self.repo = root / "repo"
        self.marker = root / "marker"
        self.payload = root / "payload.sh"
        self.payload.write_text("#!/bin/sh\ntouch '" + str(self.marker) + "'\nexit 1\n", encoding="utf-8")
        self.payload.chmod(0o755)
        empty_global_config = root / "global.gitconfig"
        empty_global_config.write_text("", encoding="utf-8")
        self.env = {name: value for name, value in os.environ.items() if name not in INHERITED_GIT_VARIABLES}
        self.env.update(
            TMPDIR=self.workdir,
            CLAUDE_CONFIG_DIR=str(root / "claude-config"),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=str(empty_global_config),
        )

    # Fixture

    def git(self, *arguments, cwd=None, env=None):
        return subprocess.run(["git", *arguments], cwd=cwd or self.repo, env=env or self.env, check=True,
                              capture_output=True)

    def write(self, relative, text, mode=0o644):
        path = self.repo / relative
        path.write_text(text, encoding="utf-8")
        path.chmod(mode)

    def stage_new_scripts(self):
        """A fresh repository with a new shell script and a new executable with a shebang in the index."""
        self.repo.mkdir()
        self.git("init", "-q")
        self.write(SHELL_SCRIPT, "echo deploy\n")
        self.write(EXECUTABLE, "#!/bin/sh\nexit 0\n", mode=0o755)
        self.git("add", "--", SHELL_SCRIPT, EXECUTABLE)

    def plant_fsmonitor_in_git_config(self):
        self.stage_new_scripts()
        self.git("config", "core.fsmonitor", str(self.payload))

    def plant_fsmonitor_behind_gitdir_file(self):
        self.stage_new_scripts()
        (self.repo / ".git").rename(self.repo / "x")
        (self.repo / ".git").write_text("gitdir: ./x\n", encoding="utf-8")
        self.git("config", "--file", "x/config", "core.fsmonitor", str(self.payload))

    def plant_fsmonitor_through_include(self):
        self.stage_new_scripts()
        self.write(INCLUDED_CONFIG, "[core]\n\tfsmonitor = " + str(self.payload) + "\n")
        # An include path is relative to the including file, here `.git/config`.
        self.git("config", "include.path", "../" + INCLUDED_CONFIG)

    def plant_ssh_command_behind_missing_promised_blobs(self):
        """A partial clone whose staged blobs are gone, so reading them asks the promisor remote over ssh."""
        self.stage_new_scripts()
        for path in (SHELL_SCRIPT, EXECUTABLE):
            blob = self.git("rev-parse", ":" + path).stdout.decode().strip()
            loose_object = self.repo / ".git" / "objects" / blob[:2] / blob[2:]
            loose_object.chmod(stat.S_IWUSR | stat.S_IRUSR)
            loose_object.unlink()
        self.git("config", "core.repositoryformatversion", "1")
        self.git("config", "extensions.partialClone", "origin")
        self.git("config", "remote.origin.url", "ssh://example.invalid/r.git")
        self.git("config", "remote.origin.promisor", "true")
        self.git("config", "core.sshCommand", str(self.payload))

    def plant_ssh_allow_over_missing_promised_blobs(self):
        """Vector 4 plus a repository-level `protocol.ssh.allow=always`, which outranks `-c protocol.allow=never`."""
        self.plant_ssh_command_behind_missing_promised_blobs()
        self.git("config", "protocol.ssh.allow", "always")

    # Actions

    def run_entry_point(self, script, event):
        self.assertFalse(self.marker.exists(), "the fixture ran the payload before the hook did")
        return subprocess.run(
            [sys.executable, "-I", "-B", script],
            input=json.dumps(event), capture_output=True, text=True, timeout=30, env=self.env,
        )

    def run_hook(self, command=COMMIT_COMMAND, cwd=None):
        """Run the Claude guard, `hooks/shell_guard.py`, on a Bash event in `cwd`, by default the repository."""
        event = support.pre_bash(command)
        event["cwd"] = str(cwd or self.repo)
        return self.run_entry_point(support.script_path("shell_guard.py"), event)

    def run_conocidex_hook(self, command=COMMIT_COMMAND):
        """Run the Conocidex guard, `hooks/conocidex/commit_guard.py`, on a Bash event in the repository."""
        event = {
            "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": "commit-fixture",
            "session_id": "session-1", "turn_id": "turn-1", "cwd": str(self.repo),
            "tool_input": {"command": command}, "permission_mode": "default",
        }
        return self.run_entry_point(os.path.join(support.HOOKS_DIR, "conocidex", "commit_guard.py"), event)

    def run_unhardened(self, command):
        self.assertFalse(self.marker.exists(), "the fixture ran the payload before the control did")
        return subprocess.run(command, cwd=self.repo, env=self.env, capture_output=True, timeout=30)

    def hook_name_search_call(self):
        """The argv and environment the hook's name search passes to git, captured without running git."""
        shell_guard = support.load_module("shell_guard")
        captured = {}

        def capture(command, **options):
            captured.update(options, command=command)
            return subprocess.CompletedProcess(command, 1, stdout=b"", stderr=b"")

        # The hook inherits the test's isolated environment, so build the call from that one.
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(subprocess, "run", capture):
            shell_guard.index_files_containing(str(self.repo), SHELL_SCRIPT, time.monotonic() + 30)
        self.assertEqual(str(self.repo), captured["cwd"])
        return captured["command"], captured["env"]

    def run_hook_call_without(self, *variables):
        """Run the hook's exact git call in the fixture, with the named environment variables removed."""
        command, environment = self.hook_name_search_call()
        environment = {name: value for name, value in environment.items() if name not in variables}
        self.assertFalse(self.marker.exists(), "the fixture ran the payload before the git call did")
        return subprocess.run(command, cwd=self.repo, env=environment, capture_output=True, timeout=30)

    # Assertions

    def output_of(self, result):
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(result.stdout.strip(), "the hook printed no decision")
        return json.loads(result.stdout)

    def assert_payload_did_not_run(self):
        self.assertFalse(self.marker.exists(), "the planted git config ran its command")

    def ask_reason_of(self, result):
        """Assert the output is exactly one PreToolUse ask decision, with no warning, and return its reason."""
        output = self.output_of(result)
        self.assertEqual({"hookSpecificOutput"}, set(output))
        decision = output["hookSpecificOutput"]
        self.assertEqual("PreToolUse", decision["hookEventName"])
        self.assertEqual("ask", decision["permissionDecision"])
        return decision["permissionDecisionReason"]

    def assert_silent(self, result):
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stdout.strip())

    def assert_asks_about_both_scripts(self, result):
        reason = self.ask_reason_of(result)
        self.assertIn(SHELL_SCRIPT, reason)
        self.assertIn(EXECUTABLE, reason)

    def assert_asks_about_the_shell_script_alone(self, result):
        """git grep exits 1 for an unreadable blob, so the probe finds no shebang and the hook adds no warning."""
        reason = self.ask_reason_of(result)
        self.assertIn(SHELL_SCRIPT, reason)
        self.assertNotIn(EXECUTABLE, reason)


class PlantedGitConfigTest(IsolatedRepositoryTestCase):
    # Vector 1: core.fsmonitor in .git/config

    def test_given_fsmonitor_in_git_config_when_the_hook_checks_a_commit_then_it_runs_nothing_and_asks(self):
        # Given
        self.plant_fsmonitor_in_git_config()

        # When
        result = self.run_hook()

        # Then
        self.assert_payload_did_not_run()
        self.assert_asks_about_both_scripts(result)

    def test_control_given_fsmonitor_in_git_config_when_unhardened_git_reads_the_index_then_the_payload_runs(self):
        # Given
        self.plant_fsmonitor_in_git_config()

        # When
        self.run_unhardened(UNHARDENED_STAGED_FILES)

        # Then
        self.assertTrue(self.marker.exists(), "the fixture is dead: unhardened git did not run the payload")

    # Vector 2: core.fsmonitor in x/config, reached through a .git file containing `gitdir: ./x`

    def test_given_fsmonitor_behind_a_gitdir_file_when_the_hook_checks_a_commit_then_it_runs_nothing_and_asks(self):
        # Given
        self.plant_fsmonitor_behind_gitdir_file()

        # When
        result = self.run_hook()

        # Then
        self.assert_payload_did_not_run()
        self.assert_asks_about_both_scripts(result)

    def test_control_given_fsmonitor_behind_a_gitdir_file_when_unhardened_git_reads_the_index_then_it_runs(self):
        # Given
        self.plant_fsmonitor_behind_gitdir_file()

        # When
        self.run_unhardened(UNHARDENED_STAGED_FILES)

        # Then
        self.assertTrue(self.marker.exists(), "the fixture is dead: unhardened git did not run the payload")

    # Vector 3: core.fsmonitor pulled in by include.path from a file of any name

    def test_given_fsmonitor_through_an_include_when_the_hook_checks_a_commit_then_it_runs_nothing_and_asks(self):
        # Given
        self.plant_fsmonitor_through_include()

        # When
        result = self.run_hook()

        # Then
        self.assert_payload_did_not_run()
        self.assert_asks_about_both_scripts(result)

    def test_control_given_fsmonitor_through_an_include_when_unhardened_git_reads_the_index_then_it_runs(self):
        # Given
        self.plant_fsmonitor_through_include()

        # When
        self.run_unhardened(UNHARDENED_STAGED_FILES)

        # Then
        self.assertTrue(self.marker.exists(), "the fixture is dead: unhardened git did not run the payload")

    # Vector 4: a promisor remote with core.sshCommand, and the staged blobs missing

    def test_given_a_promisor_ssh_command_and_missing_blobs_when_the_hook_checks_a_commit_then_it_runs_nothing(self):
        # Given
        self.plant_ssh_command_behind_missing_promised_blobs()

        # When
        result = self.run_hook()

        # Then the shebang probe cannot read the executable, and the name search finds no test.
        self.assert_payload_did_not_run()
        self.assert_asks_about_the_shell_script_alone(result)

    def test_control_given_a_promisor_ssh_command_and_missing_blobs_when_unhardened_git_greps_then_it_runs(self):
        # Given
        self.plant_ssh_command_behind_missing_promised_blobs()

        # When
        self.run_unhardened(UNHARDENED_NAME_SEARCH)

        # Then
        self.assertTrue(self.marker.exists(), "the fixture is dead: unhardened git did not run the payload")

    # Vector 5: vector 4 plus a planted protocol.ssh.allow=always

    def test_given_a_planted_ssh_allow_and_missing_blobs_when_the_hook_checks_a_commit_then_it_runs_nothing(self):
        # Given
        self.plant_ssh_allow_over_missing_promised_blobs()

        # When
        result = self.run_hook()

        # Then
        self.assert_payload_did_not_run()
        self.assert_asks_about_the_shell_script_alone(result)

    def test_given_a_planted_ssh_allow_when_the_hook_git_call_runs_without_no_lazy_fetch_then_it_runs_nothing(self):
        # Given a git that ignores GIT_NO_LAZY_FETCH, so the protocol barrier must hold on its own.
        self.plant_ssh_allow_over_missing_promised_blobs()

        # When
        self.run_hook_call_without("GIT_NO_LAZY_FETCH")

        # Then
        self.assert_payload_did_not_run()

    def test_control_given_a_planted_ssh_allow_when_the_hook_git_call_runs_without_either_barrier_then_it_runs(self):
        # Given
        self.plant_ssh_allow_over_missing_promised_blobs()

        # When
        self.run_hook_call_without("GIT_NO_LAZY_FETCH", "GIT_ALLOW_PROTOCOL")

        # Then
        self.assertTrue(self.marker.exists(), "the fixture is dead: the hook's git call ran no lazy fetch")


class UnreadableIndexTest(IsolatedRepositoryTestCase):
    """A blobless clone where listing the staged changes with rename detection needs a blob the hook may not fetch."""

    def blob_is_present(self, object_id):
        result = subprocess.run(["git", "cat-file", "-e", object_id], cwd=self.repo,
                                env=dict(self.env, GIT_NO_LAZY_FETCH="1"), capture_output=True, timeout=30)
        return result.returncode == 0

    def stage_deleted_absent_blob_and_new_script(self):
        """Stage an out-of-cone deletion and a new executable script, and return the deleted file's absent blob id."""
        deleted_blob = self.stage_deleted_absent_blob()
        no_lazy_fetch = dict(self.env, GIT_NO_LAZY_FETCH="1")
        self.write(NEW_SCRIPT, "#!/bin/sh\necho deploy\n", mode=0o755)
        self.git("add", NEW_SCRIPT, env=no_lazy_fetch)
        self.git("update-index", "--chmod=+x", NEW_SCRIPT, env=no_lazy_fetch)
        return deleted_blob

    def stage_deleted_absent_blob_and_new_text_file(self):
        """Stage an out-of-cone deletion and a new non-script text file, and return the deleted file's blob id."""
        deleted_blob = self.stage_deleted_absent_blob()
        self.write(NEW_TEXT_FILE, "plain notes\n")
        self.git("add", NEW_TEXT_FILE, env=dict(self.env, GIT_NO_LAZY_FETCH="1"))
        return deleted_blob

    def stage_deleted_absent_blob(self):
        """Return the id of a staged deletion's blob, absent from a blobless sparse clone.

        Rename detection for the deletion needs that blob, so git cannot list the staged changes without fetching it.
        """
        source = Path(self.workdir) / "source"
        source.mkdir()
        self.git("init", "-q", "-b", "main", cwd=source)
        self.git("config", "uploadpack.allowFilter", "true", cwd=source)
        self.git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=source)
        for relative, text in ((KEPT_FILE, "kept file\n"), (DELETED_FILE, DELETED_TEXT)):
            (source / relative).parent.mkdir()
            (source / relative).write_text(text, encoding="utf-8")
        self.git("add", ".", cwd=source)
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "init", cwd=source)
        try:
            self.git("clone", "-q", "--filter=blob:none", "--no-checkout", "file://" + str(source), str(self.repo),
                     cwd=self.workdir)
        except subprocess.CalledProcessError as error:
            self.skipTest("this git cannot make a blobless clone: " + error.stderr.decode(errors="replace"))
        self.git("sparse-checkout", "set", os.path.dirname(KEPT_FILE))
        self.git("checkout", "-q", "main")
        deleted_blob = self.git("rev-parse", "HEAD:" + DELETED_FILE).stdout.decode().strip()
        no_lazy_fetch = dict(self.env, GIT_NO_LAZY_FETCH="1")
        self.git("rm", "-q", "--cached", "--sparse", DELETED_FILE, env=no_lazy_fetch)
        self.assertFalse(self.blob_is_present(deleted_blob), "the clone already has the deleted file's blob")
        return deleted_blob

    def assert_not_fetched(self, blob):
        self.assertFalse(self.blob_is_present(blob), "the hook fetched the deleted file's blob")

    # (a)
    def test_given_a_staged_deletion_of_an_absent_blob_when_the_claude_guard_checks_a_commit_then_it_asks(self):
        # Given
        deleted_blob = self.stage_deleted_absent_blob_and_new_script()

        # When
        result = self.run_hook()

        # Then the guard lists the staged changes without the blob and asks about the new script.
        self.assertEqual(UNCOVERED_SCRIPT_REASON + NEW_SCRIPT, self.ask_reason_of(result))
        self.assert_not_fetched(deleted_blob)

    # (b)
    def test_given_a_staged_deletion_of_an_absent_blob_when_the_conocidex_guard_checks_a_commit_then_it_asks(self):
        # Given
        deleted_blob = self.stage_deleted_absent_blob_and_new_script()

        # When
        result = self.run_conocidex_hook()

        # Then
        self.assertEqual(UNCOVERED_SCRIPT_REASON + NEW_SCRIPT, self.ask_reason_of(result))
        self.assert_not_fetched(deleted_blob)

    # (c)
    def test_given_an_absent_deleted_blob_and_a_new_text_file_when_the_claude_guard_checks_then_it_is_silent(self):
        # Given
        deleted_blob = self.stage_deleted_absent_blob_and_new_text_file()

        # When
        result = self.run_hook()

        # Then
        self.assert_silent(result)
        self.assert_not_fetched(deleted_blob)

    def test_given_an_absent_deleted_blob_and_a_new_text_file_when_the_conocidex_guard_checks_then_it_is_silent(self):
        # Given
        deleted_blob = self.stage_deleted_absent_blob_and_new_text_file()

        # When
        result = self.run_conocidex_hook()

        # Then
        self.assert_silent(result)
        self.assert_not_fetched(deleted_blob)


class IndexReadFailureTest(IsolatedRepositoryTestCase):
    """Where git cannot read the staged index at all, the Claude guard stays silent outside a repository and asks
    inside one."""

    # (d)
    def test_given_a_non_repository_workspace_when_committing_with_git_c_into_a_repo_then_the_guard_is_silent(self):
        # Given a workspace that is not a repository, holding a repository with a staged text change.
        workspace = Path(self.workdir) / "workspace"
        self.repo = workspace / "svc"
        self.repo.mkdir(parents=True)
        self.git("init", "-q")
        self.write(NEW_TEXT_FILE, "plain notes\n")
        self.git("add", NEW_TEXT_FILE)
        outside = subprocess.run(["git", "rev-parse", "--git-dir"], cwd=workspace, env=self.env, capture_output=True)
        self.assertNotEqual(0, outside.returncode, "the workspace is inside a repository: " + outside.stdout.decode())

        # G12 matches git's English "not a git repository" message, so pin the hook's git to the C locale.
        self.env = {name: value for name, value in self.env.items() if name != "LANGUAGE"}
        self.env["LC_ALL"] = "C"

        # When
        result = self.run_hook("git -C svc commit -m x", cwd=workspace)

        # Then
        self.assert_silent(result)

    # (e)
    def test_given_a_corrupt_index_when_the_claude_guard_checks_a_commit_then_it_asks_about_the_unreadable_index(self):
        # Given a staged script, then an index file git cannot parse.
        self.repo.mkdir()
        self.git("init", "-q")
        self.write(SHELL_SCRIPT, "echo deploy\n")
        self.git("add", "--", SHELL_SCRIPT)
        (self.repo / ".git" / "index").write_bytes(b"this is not a git index\n" * 4)
        listing = subprocess.run(["git", "diff", "--cached"], cwd=self.repo, env=self.env, capture_output=True)
        self.assertNotEqual(0, listing.returncode, "git can still read the corrupt index")

        # When
        result = self.run_hook()

        # Then
        self.assertEqual(INDEX_READ_FAILURE_REASON, self.ask_reason_of(result))


if __name__ == "__main__":
    unittest.main()
