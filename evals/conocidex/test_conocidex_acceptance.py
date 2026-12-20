"""Exercise the opt-in plugin hooks through an installed Conocidex and loopback provider."""

from contextlib import closing, contextmanager
from functools import partial
import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

from runtime_fixture import App, Responses, call, text_input, trust_fixture


PACKAGE: Path
BINARY: Path
CODE_GUIDE: Path
CODE = b"fn acceptance_example() {}\n"
NOTE = b"# Acceptance note\n"
SCRIPT_PATH = "scripts/sample.py"
TEST_PATH = "tests/test_sample.py"
REASON = "No test file matches or names the following new scripts. Confirm the missing tests: " + SCRIPT_PATH
COMMAND = {"cmd": "git commit -m acceptance-check", "login": False}


def configure(package, binary):
    global PACKAGE, BINARY, CODE_GUIDE
    PACKAGE = package
    BINARY = binary
    CODE_GUIDE = package / "guides" / "independent-implementation" / "CODE_STYLE.md"


class ApprovalClient(App):
    def __init__(self, binary, workspace, config_dir):
        super().__init__(binary, workspace, config_dir)
        self.approvals = []

    def receive(self):
        while True:
            message = self.messages.get(timeout=25)
            if message is None:
                raise AssertionError("app-server shut down before replying")
            if "method" in message and "id" in message:
                self.decline_commit_approval(message)
                continue
            if "method" in message:
                self.notifications.append(message)
            return message

    def decline_commit_approval(self, message):
        if message["method"] != "item/commandExecution/requestApproval" or self.approvals:
            raise AssertionError(f"Unexpected approval request: {message}")
        self.approvals.append(message["params"])
        self.send({"id": message["id"], "result": {"decision": "decline"}})


def send_one_tool_call(action, request, _index):
    if any(item.get("call_id") == action["item"]["call_id"] for item in request["input"]):
        return []
    return [action]


def prepare(profile, home, *, patch_gate=False):
    command = [sys.executable, "-B", str(PACKAGE / "hooks" / "conocidex" / "prepare_profile.py"), str(profile)]
    if patch_gate:
        command.append("--patch-guide-gate")
    subprocess.run(
        command,
        check=True,
        cwd=home,
        env={"PATH": os.environ["PATH"], "HOME": str(home), "CODEX_HOME": str(home / "unused")},
    )


def config_text(port, approval_feature):
    # Conocidex workspace-write protects .git. Exercise the precheck in a disposable Git repository
    # without a second sandbox approval competing with the hook approval. Only fixed fixture calls run.
    return (
        'model = "gpt-5.5"\nmodel_provider = "fixture"\napproval_policy = "on-request"\n'
        'sandbox_mode = "danger-full-access"\n'
        '\n[model_providers.fixture]\nname = "Local fixture"\nwire_api = "responses"\n'
        f'base_url = "http://127.0.0.1:{port}/v1"\n'
        'request_max_retries = 0\nstream_max_retries = 0\n'
        '\n[analytics]\nenabled = false\n'
        f'\n[features]\npre_tool_use_human_approval = {str(approval_feature).lower()}\n'
    )


@contextmanager
def running_profile(action, *, patch_gate=False, approval_feature=True):
    with tempfile.TemporaryDirectory(prefix="ii-conocidex-acceptance-") as directory:
        home = Path(directory)
        workspace = home / "project"
        workspace.mkdir()
        profile = home / "profile"
        prepare(profile, home, patch_gate=patch_gate)
        config = profile / "config.toml"

        with ThreadingHTTPServer(("127.0.0.1", 0), Responses) as server:
            server.requests = []
            server.respond = partial(send_one_tool_call, action)
            server.lock = threading.Lock()
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                config.write_text(config_text(server.server_port, approval_feature), encoding="utf-8")
                trust_fixture(BINARY, workspace, profile, config, expected_count=2 if patch_gate else 1)
                with closing(ApprovalClient(BINARY, workspace, profile)) as app:
                    app.start()
                    yield app, workspace, profile, server.requests
            finally:
                server.shutdown()
                thread.join()


def git(cwd, *args):
    env = {"PATH": os.environ["PATH"], "HOME": str(cwd.parent), "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True).stdout


def stage_script(workspace, covered):
    git(workspace, "init", "--quiet")
    git(workspace, "config", "user.name", "Acceptance Fixture")
    git(workspace, "config", "user.email", "fixture@example.invalid")
    git(workspace, "config", "commit.gpgsign", "false")
    git(workspace, "config", "core.hooksPath", ".git/empty-hooks")
    git(workspace, "commit", "--quiet", "--allow-empty", "-m", "baseline")
    (workspace / "scripts").mkdir()
    (workspace / SCRIPT_PATH).write_bytes(b"print(1)\n")
    git(workspace, "add", SCRIPT_PATH)
    if covered:
        (workspace / "tests").mkdir()
        (workspace / TEST_PATH).write_bytes(b"import unittest\n")
        git(workspace, "add", TEST_PATH)


def run_action(app, workspace, developer=""):
    params = {"cwd": str(workspace)}
    if developer:
        params["developerInstructions"] = developer
    thread_id = app.request("thread/start", params)["thread"]["id"]
    app.run_turn(thread_id, [text_input("Run the fixed synthetic acceptance action.")])


def patch_for(code):
    return (
        "*** Begin Patch\n"
        + ("*** Add File: src/sample.rs\n+" + CODE.decode() if code else "")
        + "*** Add File: docs/sample.md\n+" + NOTE.decode()
        + "*** End Patch"
    )


def developer_has_guide(request, guide):
    messages = (
        message for message in request["input"]
        if message.get("type") == "message" and message.get("role") == "developer"
    )
    return any(guide in item.get("text", "") for message in messages for item in message["content"])


class ConocidexAcceptance(unittest.TestCase):
    def test_profile_copies_declared_guide_bytes_and_leaves_config_to_user(self):
        with tempfile.TemporaryDirectory(prefix="ii-conocidex-profile-") as directory:
            home = Path(directory)
            profile = home / "profile"
            prepare(profile, home, patch_gate=True)
            self.assertFalse((profile / "config.toml").exists())
            self.assertFalse((home / "unused").exists())
            hooks = json.loads((profile / "hooks.json").read_bytes())
            requirements = {
                guide["id"]: guide
                for group in hooks["hooks"]["PreToolUse"]
                for hook in group["hooks"]
                for guide in hook.get("guideRequirements", [])
            }
            names = {
                "CODE_STYLE.md": "CODE_STYLE.md",
                "SKILL_AUTHORING.md": "SKILL_AUTHORING.md",
                "code-style.javascript.md": "code-style/javascript.md",
            }
            instructions = (profile / "developer-instructions.txt").read_bytes()
            for guide_id, relative in names.items():
                with self.subTest(guide=guide_id):
                    guide = requirements[guide_id]
                    source = CODE_GUIDE.parent / relative
                    copy = Path(guide["path"])
                    self.assertTrue(copy.resolve().is_relative_to((profile / "guides").resolve()))
                    self.assertEqual(copy.read_bytes(), source.read_bytes())
                    self.assertEqual(guide["sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
                    self.assertIn(source.read_bytes(), instructions)

    def test_declining_untested_script_commit_preserves_head_and_staged_bytes(self):
        with running_profile(call("commit", "exec_command", COMMAND)) as (app, workspace, _, requests):
            stage_script(workspace, covered=False)
            head = git(workspace, "rev-parse", "HEAD")
            index = git(workspace, "ls-files", "--stage")
            staged = git(workspace, "show", f":{SCRIPT_PATH}")
            run_action(app, workspace)
            self.assertGreaterEqual(len(requests), 2)
            self.assertEqual(len(app.approvals), 1)
            self.assertEqual(app.approvals[0]["itemId"], "commit")
            self.assertIn(REASON, app.approvals[0]["reason"])
            self.assertEqual(git(workspace, "rev-parse", "HEAD"), head)
            self.assertEqual(git(workspace, "ls-files", "--stage"), index)
            self.assertEqual(git(workspace, "show", f":{SCRIPT_PATH}"), staged)
            self.assertEqual((workspace / SCRIPT_PATH).read_bytes(), staged)
            self.assertEqual(git(workspace, "diff", "--cached", "--name-only"), SCRIPT_PATH.encode() + b"\n")

    def test_commit_with_matching_staged_test_succeeds_without_extra_approval(self):
        with running_profile(call("commit", "exec_command", COMMAND)) as (app, workspace, _, requests):
            stage_script(workspace, covered=True)
            head = git(workspace, "rev-parse", "HEAD")
            staged = {path: git(workspace, "show", f":{path}") for path in (SCRIPT_PATH, TEST_PATH)}
            run_action(app, workspace)
            self.assertGreaterEqual(len(requests), 2)
            self.assertEqual(app.approvals, [])
            self.assertNotEqual(git(workspace, "rev-parse", "HEAD"), head)
            self.assertEqual(git(workspace, "status", "--porcelain"), b"")
            for path, contents in staged.items():
                self.assertEqual(git(workspace, "show", f"HEAD:{path}"), contents)

    def test_missing_approval_feature_does_not_commit_untested_script(self):
        with running_profile(
            call("commit", "exec_command", COMMAND), approval_feature=False
        ) as (app, workspace, _, requests):
            stage_script(workspace, covered=False)
            head = git(workspace, "rev-parse", "HEAD")
            index = git(workspace, "ls-files", "--stage")
            run_action(app, workspace)
            self.assertGreaterEqual(len(requests), 2)
            self.assertEqual(app.approvals, [])
            self.assertEqual(git(workspace, "rev-parse", "HEAD"), head)
            self.assertEqual(git(workspace, "ls-files", "--stage"), index)

    def test_mixed_patch_without_code_guide_leaves_neither_file(self):
        with running_profile(
            call("mixed", "apply_patch", patch_for(code=True)), patch_gate=True
        ) as (app, workspace, _, requests):
            run_action(app, workspace)
            self.assertGreaterEqual(len(requests), 2)
            self.assertFalse(developer_has_guide(requests[0], CODE_GUIDE.read_text(encoding="utf-8")))
            self.assertEqual(app.approvals, [])
            self.assertIn("CODE_STYLE.md", json.dumps(requests[1]["input"]))
            self.assertFalse((workspace / "src").exists())
            self.assertFalse((workspace / "docs").exists())

    def test_mixed_patch_with_complete_code_guide_writes_both_files(self):
        with running_profile(
            call("mixed", "apply_patch", patch_for(code=True)), patch_gate=True
        ) as (app, workspace, profile, requests):
            developer = (profile / "developer-instructions.txt").read_text(encoding="utf-8")
            run_action(app, workspace, developer)
            self.assertGreaterEqual(len(requests), 2)
            self.assertTrue(developer_has_guide(requests[0], CODE_GUIDE.read_text(encoding="utf-8")))
            self.assertEqual(app.approvals, [])
            self.assertEqual((workspace / "src" / "sample.rs").read_bytes(), CODE)
            self.assertEqual((workspace / "docs" / "sample.md").read_bytes(), NOTE)

    def test_ordinary_markdown_patch_succeeds_without_developer_preload(self):
        with running_profile(
            call("markdown", "apply_patch", patch_for(code=False)), patch_gate=True
        ) as (app, workspace, _, requests):
            run_action(app, workspace)
            self.assertGreaterEqual(len(requests), 2)
            self.assertEqual(app.approvals, [])
            self.assertFalse(developer_has_guide(requests[0], CODE_GUIDE.read_text(encoding="utf-8")))
            self.assertEqual((workspace / "docs" / "sample.md").read_bytes(), NOTE)
