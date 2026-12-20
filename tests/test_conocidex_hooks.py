"""Exercise Conocidex's optional user hooks through their command entry points."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

TESTS_DIR = str(Path(__file__).resolve().parent)
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

GUIDES = Path(support.REPO_ROOT) / support.DOCS_DIR_NAME
CODE = "CODE_STYLE.md"
JAVASCRIPT = "code-style/javascript.md"
AUTHORING = "SKILL_AUTHORING.md"


def confirmed_guide(relative_path):
    return {
        "id": relative_path.replace("/", "."),
        "revision": hashlib.sha256((GUIDES / relative_path).read_bytes()).hexdigest(),
        "delivery": "confirmed",
    }


class ConocidexHookTestCase(support.ScriptTestCase):
    def setUp(self):
        super().setUp()
        self.script = Path(support.HOOKS_DIR) / "conocidex" / self.entry_point
        self.assertTrue(self.script.is_file(), f"Missing Conocidex entry script: {self.script.name}")

    def run_hook(self, event, env=None):
        return subprocess.run(
            [sys.executable, "-B", self.script],
            input=json.dumps(event), capture_output=True, text=True,
            cwd=self.workdir, env=self.script_env() if env is None else env, timeout=10,
        )

    def assert_hook_decision(self, result, expected_decision):
        output = self.output_of(result)
        self.assert_pre_tool_use_output(output, expected_decision)
        return output["hookSpecificOutput"]["permissionDecisionReason"]


class ConocidexGitTestCase(ConocidexHookTestCase):
    def setUp(self):
        super().setUp()
        self.repository = Path(self.workdir) / "effective-cwd"
        self.repository.mkdir()
        self.git("init", "-q")

    def script_env(self):
        env = super().script_env()
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
            env.pop(name, None)
        return dict(env, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.repository, env=self.script_env(),
            check=True, capture_output=True, text=True, timeout=10,
        ).stdout

    def commit_fixture(self, message):
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "commit", "--allow-empty", "-m", message)


class ConocidexCommitGuardTest(ConocidexGitTestCase):
    entry_point = "commit_guard.py"

    def stage(self, path, contents="fixture\n"):
        file = self.repository / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(contents, encoding="utf-8")
        self.git("add", "--", path)

    def bash_event(self, command, **fields):
        return {
            "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": "commit-fixture",
            "session_id": "session-1", "turn_id": "turn-1", "cwd": str(self.repository),
            "tool_input": {"command": command}, "permission_mode": "default", **fields,
        }

    def test_direct_commit_in_effective_cwd_asks_only_about_uncovered_staged_scripts(self):
        self.stage("scripts/uncovered.sh")
        self.stage("scripts/covered.sh")
        self.stage("tests/test_covered.sh")
        self.stage("other/tests/test_uncovered.sh")
        (self.repository / "scripts/unstaged.sh").write_text("fixture\n", encoding="utf-8")
        before = self.git("diff", "--cached", "--raw")

        result = self.run_hook(self.bash_event('git commit -m "test fixture"'))

        reason = self.assert_hook_decision(result, "ask")
        self.assertIn("scripts/uncovered.sh", reason)
        self.assertNotIn("scripts/covered.sh", reason)
        self.assertNotIn("scripts/unstaged.sh", reason)
        self.assertEqual(before, self.git("diff", "--cached", "--raw"))

    def test_commit_from_nested_directory_checks_the_whole_index_with_relative_diffs_enabled(self):
        script = "scripts/uncovered.sh"
        self.stage(script)
        nested = self.repository / "nested"
        nested.mkdir()
        event = self.bash_event("git commit -m fixture", cwd=str(nested))
        self.git("config", "diff.relative", "false")
        self.assertIn(script, self.assert_hook_decision(self.run_hook(event), "ask"))

        self.git("config", "diff.relative", "true")
        self.assertEqual("", self.git("-C", str(nested), "diff", "--cached", "--name-only"))
        result = self.run_hook(event)

        self.assertTrue(result.stdout, "The hook returned no approval decision")
        self.assertIn(script, self.assert_hook_decision(result, "ask"))

    def test_test_file_naming_the_script_in_the_index_covers_an_added_script(self):
        self.stage("scripts/covered.sh")
        self.stage("tests/test_suite.sh", "# exercises covered.sh\n")
        (self.repository / "tests/test_suite.sh").write_text("# edited after staging\n", encoding="utf-8")

        self.assert_silent(self.run_hook(self.bash_event("git commit")))

    def test_failed_initial_git_read_blocks_a_direct_commit(self):
        self.stage("scripts/uncovered.sh")
        event = self.bash_event("git commit -m fixture")
        self.assertIn("scripts/uncovered.sh", self.assert_hook_decision(self.run_hook(event), "ask"))

        failing_git = Path(self.workdir) / "git"
        failing_git.write_text(
            '#!/bin/sh\n: > "$GIT_INDEX_QUERY"\nprintf \'Fixture Git read failed\\n\' >&2\nexit 128\n',
            encoding="utf-8",
        )
        failing_git.chmod(0o755)
        query = Path(self.workdir) / "git-query"
        env = self.script_env()
        env.update(PATH=self.workdir + os.pathsep + env.get("PATH", os.defpath), GIT_INDEX_QUERY=str(query))

        result = self.run_hook(event, env=env)

        self.assertTrue(query.is_file(), "The hook did not attempt a Git read")
        if result.returncode == 0:
            self.assertTrue(result.stdout.strip(), "The hook silently allowed the call after Git failed")
            self.assert_hook_decision(result, "deny")

    def test_supported_literal_commit_forms_ask_about_the_staged_script(self):
        self.stage("scripts/uncovered.sh")
        commands = (
            "git commit -m 'Subject\n\nBody'", 'git commit -m "Subject\n\nBody"',
            "git commit -m fix#123", "git commit --no-verbose -m msg", "git commit --no-quiet -m msg",
            "git commit --no-amend -m msg", "git commit --no-allow-empty -m msg",
            "git commit --no-allow-empty-message -m msg", "git commit --no-reset-author -m msg",
            "git commit --post-rewrite -m msg",
        )

        for command in commands:
            with self.subTest(command=command):
                result = self.run_hook(self.bash_event(command))
                self.assertTrue(result.stdout, "The hook returned no approval decision")
                self.assertIn("scripts/uncovered.sh", self.assert_hook_decision(result, "ask"))

    def test_amend_without_post_rewrite_asks_about_the_staged_script(self):
        self.commit_fixture("Baseline")
        self.stage("scripts/uncovered.sh")

        result = self.run_hook(self.bash_event("git commit --amend --no-post-rewrite -m 'Message'"))

        self.assertTrue(result.stdout, "The hook returned no approval decision")
        self.assertIn("scripts/uncovered.sh", self.assert_hook_decision(result, "ask"))

    def test_fixup_of_an_ancestor_asks_about_the_staged_script(self):
        for message in ("Baseline", "Second commit", "Third commit"):
            self.commit_fixture(message)
        self.stage("scripts/uncovered.sh")

        for command in ("git commit --fixup=HEAD~2", "git commit --fixup HEAD~2"):
            with self.subTest(command=command):
                result = self.run_hook(self.bash_event(command))
                self.assertTrue(result.stdout, "The hook returned no approval decision")
                self.assertIn("scripts/uncovered.sh", self.assert_hook_decision(result, "ask"))

    def test_other_commands_and_unsupported_commit_forms_do_not_ask(self):
        self.stage("scripts/uncovered.sh")
        commands = (
            "git status", "javap -c Fixture", "git -C . commit", "git -c core.pager=cat commit",
            "true && git commit", "git commit\ntrue", "git commit > log", "bash -c 'git commit'",
            'git commit -m "$(printf message)"', "git commit | cat", "env git commit", "git commit -m fix #123",
            "git commit -m ~", "git commit -m label=~",
        )

        for command in commands:
            with self.subTest(command=command):
                self.assert_silent(self.run_hook(self.bash_event(command)))

    def test_remote_indirect_and_recorded_review_commits_do_not_ask(self):
        self.stage("scripts/uncovered.sh")
        for origin in ({"tool_target_is_remote": True}, {"parent_tool_use_id": "parent"}, {"review_only": True}):
            with self.subTest(origin=origin):
                self.assert_silent(self.run_hook(self.bash_event("git commit", **origin)))


class ConocidexPatchGateTest(ConocidexHookTestCase):
    entry_point = "patch_gate.py"

    def patch_event(self, changes, *guides):
        return {
            "hook_event_name": "PreToolUse", "tool_name": "apply_patch", "tool_use_id": "patch-fixture",
            "session_id": "session-1", "turn_id": "turn-1", "cwd": self.workdir,
            "tool_target_is_remote": False, "tool_input": None, "transcript_path": None,
            "caller": {"agent_id": "receiving-thread", "kind": "root"},
            "input_ref": {"request_id": "request-1", "attempt": 1, "send_id": "send-1"},
            "paths": [{"op": op, "path": path} for op, path in changes], "guides": list(guides),
        }

    def test_ordinary_markdown_without_guide_delivery_has_no_decision(self):
        event = self.patch_event([("update", "docs/notes.md")])
        del event["caller"], event["input_ref"], event["guides"]

        self.assert_silent(self.run_hook(event))

    def test_metadata_requiring_each_guide_allows_only_the_complete_set(self):
        changes = [
            ("add", "src/main.py"), ("update", "docs/notes.md"),
            ("move_from", "src/example.js"), ("move_to", str(Path(self.workdir) / "hooks/example.md")),
        ]
        code, javascript, authoring = (confirmed_guide(path) for path in (CODE, JAVASCRIPT, AUTHORING))

        self.assert_silent(self.run_hook(self.patch_event(changes, code, javascript, authoring)))
        for missing, remaining in ((code, (javascript, authoring)), (javascript, (code, authoring)),
                                   (authoring, (code, javascript))):
            with self.subTest(missing=missing["id"]):
                self.assert_hook_decision(self.run_hook(self.patch_event(changes, *remaining)), "deny")

    def test_delete_and_move_check_governed_source_and_destination_paths(self):
        cases = (
            ([("delete", "old.rs")], CODE),
            ([("move_from", "AGENTS.md"), ("move_to", "docs/archive.md")], AUTHORING),
            ([("move_from", "docs/notes.md"), ("move_to", "skills/example/notes.md")], AUTHORING),
        )
        for changes, required in cases:
            with self.subTest(changes=changes):
                self.assert_hook_decision(self.run_hook(self.patch_event(changes)), "deny")
                self.assert_silent(self.run_hook(self.patch_event(changes, confirmed_guide(required))))

    def test_absent_unknown_or_stale_delivery_does_not_credit_a_required_guide(self):
        changes = [("update", "src/main.py")]
        confirmed = confirmed_guide(CODE)
        stale = hashlib.sha256(b"previous guide bytes").hexdigest()
        for evidence in ({"delivery": "absent"}, {"delivery": "unknown"}, {"revision": stale}):
            with self.subTest(evidence=evidence):
                event = self.patch_event(changes, {**confirmed, **evidence})
                self.assert_hook_decision(self.run_hook(event), "deny")

    def test_missing_input_attribution_or_nonlocal_origin_cannot_credit_current_evidence(self):
        changes = [("update", "src/main.py")]
        cases = (
            {"caller": None}, {"input_ref": None}, {"tool_target_is_remote": True},
            {"parent_tool_use_id": "parent"}, {"review_only": True},
        )
        for fields in cases:
            with self.subTest(fields=fields):
                event = self.patch_event(changes, confirmed_guide(CODE))
                self.assert_hook_decision(self.run_hook({**event, **fields}), "deny")

    def test_missing_or_invalid_paths_deny_even_when_other_paths_are_ordinary_markdown(self):
        event = self.patch_event([("update", "docs/notes.md")])
        normal_paths = event.pop("paths")
        self.assert_hook_decision(self.run_hook(event), "deny")

        invalid_paths = (
            None, [], {"op": "update", "path": "notes.md"}, normal_paths + [{"op": "add"}],
            normal_paths + [{"op": "copy", "path": "copy.md"}], [{"op": "update", "path": " "}],
        )
        for paths in invalid_paths:
            with self.subTest(paths=paths):
                self.assert_hook_decision(self.run_hook({**event, "paths": paths}), "deny")


class ConocidexProfileTest(ConocidexGitTestCase):
    entry_point = "prepare_profile.py"

    def prepare_profile(self, profile):
        return subprocess.run(
            [sys.executable, "-B", self.script, profile],
            cwd=self.workdir, env=self.script_env(), capture_output=True, text=True, timeout=10,
        )

    def test_profile_inside_a_normal_or_linked_worktree_is_refused_before_creation(self):
        self.commit_fixture("Baseline")
        linked = Path(self.workdir) / "linked-worktree"
        self.git("worktree", "add", "--detach", str(linked))

        for worktree in (self.repository, linked):
            with self.subTest(worktree=worktree.name):
                parent = worktree / "nested"
                parent.mkdir()
                profile = parent / "profile"

                result = self.prepare_profile(profile)

                self.assertFalse(profile.exists(), "The profile directory was created inside a Git worktree")
                self.assertNotEqual(0, result.returncode)

    def test_profile_outside_worktrees_registers_a_blocking_failure_policy(self):
        profile = Path(self.workdir) / "outside-profile"

        result = self.prepare_profile(profile)

        self.assertEqual(0, result.returncode, result.stderr)
        config = json.loads((profile / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual("block", config["hooks"]["PreToolUse"][0]["hooks"][0]["onFailure"])
