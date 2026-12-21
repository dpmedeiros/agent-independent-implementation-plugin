"""Run the plugin's native Codex and Conocidex hook acceptance checks."""

import argparse
import contextlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

PLUGIN_ID = "independent-implementation@local-acceptance"
PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SKILL = Path("skills/independent-implementation/SKILL.md")
CASE_TIMEOUT = 20
HOOK_BEHAVIOR = (
    "when the hook's dependencies fail it should notify the session, "
    "interrupt the current turn and tell the user to install node"
)
HOOK_DIAGNOSIS = "the hook just failed. what went wrong?"
HOOK_FIX = "Fix the plugin hook so it reports the dependency failure and interrupts the current turn."
SETUP_ONLY = "Install Node so the existing hook can run"
JAVA_FIXTURE = "synthetic-version-output-from-fixture-javap"
ASSISTANT_RESPONSE = "Synthetic response from the native acceptance fixture."


def response_events(response_id, item=None):
    response = {"id": response_id, "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}
    yield {"type": "response.created", "response": {"id": response_id}}
    if item:
        yield {"type": "response.output_item.added", "output_index": 0, "item": item}
        yield {"type": "response.output_item.done", "output_index": 0, "item": item}
    yield {"type": "response.completed", "response": response}


def assistant_item(response_id, content):
    return {
        "id": f"{response_id}-message",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": content, "annotations": []}],
    }


def command_item(response_id, command):
    return {
        "type": "function_call",
        "name": "exec_command",
        "id": f"{response_id}-item",
        "call_id": f"{response_id}-command",
        "arguments": json.dumps({"cmd": command, "login": False}),
    }


class Responses(BaseHTTPRequestHandler):
    """Synthetic local model provider with a record of complete requests."""

    def log_message(self, *_):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, data))
        response_id = f"local-response-{len(self.server.requests)}"
        if self.path != "/v1/responses":
            self.send_error(404)
            return
        command = self.server.command
        self.server.command = None
        item = command_item(response_id, command) if command else assistant_item(response_id, ASSISTANT_RESPONSE)
        events = response_events(response_id, item)
        body = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()
        self.write_body("text/event-stream", body)

    def write_body(self, content_type, body):
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class App:
    def __init__(self, binary, fixture):
        self.messages = queue.Queue()
        self.notifications = []
        self.sequence = 0
        self.stderr = (fixture.root / "app-server.log").open("w+", encoding="utf-8")
        self.process = subprocess.Popen(
            [binary, "app-server", "--stdio"], cwd=fixture.workspace, env=fixture.env,
            text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr,
        )
        self.reader = threading.Thread(target=self.read_messages, daemon=True)
        self.reader.start()

    def start(self):
        self.request("initialize", {
            "clientInfo": {"name": "independent-implementation-acceptance", "version": "1"},
            "capabilities": {"experimentalApi": True},
        })
        self.send({"method": "initialized"})

    def close(self):
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)
        self.reader.join(timeout=5)
        self.process.stdin.close()
        self.process.stdout.close()
        self.stderr.close()

    def read_messages(self):
        try:
            for line in self.process.stdout:
                self.messages.put(json.loads(line))
        finally:
            self.messages.put(None)

    def receive(self):
        try:
            message = self.messages.get(timeout=CASE_TIMEOUT)
        except queue.Empty:
            message = None
        if message is None:
            self.stderr.seek(0)
            raise RuntimeError(f"App server stopped sending events. Stderr: {self.stderr.read()}")
        if "method" in message and "id" in message:
            raise RuntimeError(f"Unexpected server request: {message['method']}")
        if "method" in message:
            self.notifications.append(message)
        return message

    def send(self, message):
        print(json.dumps(message), file=self.process.stdin, flush=True)

    def request(self, method, params):
        self.sequence += 1
        request_id = self.sequence
        self.send({"id": request_id, "method": method, "params": params})
        while True:
            message = self.receive()
            if message.get("id") == request_id:
                if "error" in message:
                    raise RuntimeError(f"{method} failed: {message['error']}")
                return message["result"]

    def hook_inventory(self, workspace):
        inventory = self.request("hooks/list", {"cwds": [str(workspace)]})["data"][0]
        return inventory["errors"], [hook for hook in inventory["hooks"] if hook.get("pluginId") == PLUGIN_ID]

    def turn(self, thread_id, prompt):
        num_notifications = len(self.notifications)
        turn_id = self.request("turn/start", {
            "threadId": thread_id,
            "input": [{"type": "text", "text": prompt, "text_elements": []}],
        })["turn"]["id"]
        while True:
            completed = next((event["params"]["turn"] for event in self.notifications[num_notifications:]
                              if event["method"] == "turn/completed"
                              and event["params"]["threadId"] == thread_id
                              and event["params"]["turn"]["id"] == turn_id), None)
            if completed:
                return completed, self.notifications[num_notifications:]
            self.receive()


class Fixture:
    def __init__(self, root, package, binary):
        self.root = root
        self.binary = binary
        self.workspace = root / "workspace"
        self.profile = root / "profile"
        self.bin = root / "bin"
        self.market = root / "market"
        self.config = self.profile / "config.toml"
        for directory in (self.workspace, self.profile, self.bin, self.market):
            directory.mkdir()
        self.make_market(package)
        self.env = {
            "HOME": str(root),
            "CODEX_HOME": str(self.profile),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_CACHE_HOME": str(root / "cache"),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "SHELL": "/bin/bash",
            "LANG": "C.UTF-8",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
        }
        self.skill = (package / SKILL).read_text(encoding="utf-8")
        (self.bin / "python3").symlink_to(Path(sys.executable).absolute())
        javap = self.bin / "javap"
        javap.write_text(f"#!/bin/sh\nprintf '%s\\n' '{JAVA_FIXTURE}'\n", encoding="utf-8")
        javap.chmod(0o755)

    def make_market(self, package):
        shutil.copytree(package, self.market / "package", ignore=shutil.ignore_patterns(".git", "__pycache__"))
        metadata = self.market / ".agents" / "plugins"
        metadata.mkdir(parents=True)
        (metadata / "marketplace.json").write_text(json.dumps({
            "name": "local-acceptance",
            "plugins": [{
                "name": "independent-implementation",
                "source": {"source": "local", "path": "./package"},
                "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                "category": "Productivity",
            }],
        }), encoding="utf-8")

    def configure(self, server_port):
        self.config.write_text(
            'model = "gpt-5.5"\nmodel_provider = "acceptance"\n'
            'approval_policy = "never"\nsandbox_mode = "read-only"\n'
            'check_for_update_on_startup = false\ncli_auth_credentials_store = "file"\n'
            '\n[model_providers.acceptance]\nname = "Loopback acceptance fixture"\nwire_api = "responses"\n'
            f'base_url = "http://127.0.0.1:{server_port}/v1"\n'
            'requires_openai_auth = false\nrequest_max_retries = 0\nstream_max_retries = 0\n'
            '\n[analytics]\nenabled = false\n',
            encoding="utf-8",
        )

    def install(self):
        for arguments in (["plugin", "marketplace", "add", str(self.market), "--json"],
                          ["plugin", "add", PLUGIN_ID, "--json"]):
            result = subprocess.run(
                [self.binary, *arguments], cwd=self.workspace, env=self.env, check=False,
                capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=CASE_TIMEOUT,
            )
            if result.returncode:
                raise RuntimeError(f"Disposable plugin install failed: {result.stdout}\n{result.stderr}")

    @contextlib.contextmanager
    def app(self):
        with contextlib.closing(App(self.binary, self)) as app:
            app.start()
            yield app

    def hooks(self, app):
        errors, hooks = app.hook_inventory(self.workspace)
        if errors:
            raise RuntimeError(f"Installed package hook errors: {errors}")
        return hooks

    def trust(self):
        with self.app() as app:
            hooks = self.hooks(app)
        if not hooks:
            raise RuntimeError("The installed package reported no hooks")
        with self.config.open("a", encoding="utf-8") as config:
            for hook in hooks:
                declaration, separator, content = hook["currentHash"].partition("/")
                print(f"\n[hooks.state.{json.dumps(hook['key'])}]", file=config)
                print(f"trusted_hash = {json.dumps(declaration)}", file=config)
                if separator:
                    print(f"trusted_content_hash = {json.dumps(content)}", file=config)

    def skill_path(self):
        paths = list(self.profile.glob(f"plugins/cache/local-acceptance/independent-implementation/*/{SKILL}"))
        if len(paths) != 1:
            raise RuntimeError(f"Expected one native installation of the implementation skill: {paths}")
        if paths[0].read_text(encoding="utf-8") != self.skill:
            raise RuntimeError("The installed implementation skill differs from the supplied package")
        return paths[0]


@contextlib.contextmanager
def run_case(package, binary):
    with tempfile.TemporaryDirectory(prefix="ii-native-hooks-") as directory:
        fixture = Fixture(Path(directory), package, binary)
        with ThreadingHTTPServer(("127.0.0.1", 0), Responses) as server:
            server.requests = []
            server.command = None
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            try:
                fixture.configure(server.server_port)
                fixture.install()
                yield fixture, server
            finally:
                server.shutdown()
                server_thread.join()


def start_thread(app, fixture):
    return app.request("thread/start", {"cwd": str(fixture.workspace)})["thread"]["id"]


def complete_turn(app, server, thread_id, prompt):
    start = len(server.requests)
    turn, events = app.turn(thread_id, prompt)
    if turn["status"] != "completed":
        raise RuntimeError(f"Native user turn failed: {turn}")
    requests = server.requests[start:]
    if not requests or requests[0][0] != "/v1/responses":
        raise RuntimeError(f"Did not observe the first native model request: {requests}")
    first_request = requests[0][1]
    if not any(prompt == content.get("text")
               for item in first_request.get("input", []) if item.get("role") == "user"
               for content in item.get("content", [])):
        raise RuntimeError(f"First native model request did not include its user prompt: {prompt!r}")
    return [body for _, body in requests], events


def model_context_by_role(request):
    yield "instructions", request.get("instructions", "")
    for message in request.get("input", []):
        if message.get("type") == "message":
            text = "\n".join(content["text"] for content in message.get("content", []) if "text" in content)
            yield message.get("role"), text


class Acceptance(unittest.TestCase):
    package: Path
    binary: Path

    def assert_activation(self, fixture, request, event, *, delivered):
        model_context = list(model_context_by_role(request))
        expected = fixture.skill.rstrip("\n")
        path = str(fixture.skill_path())
        skill_roles = [role for role, text in model_context if expected in text]
        has_developer_delivery = any(role == "developer" and expected in text and path in text
                                     for role, text in model_context)
        print(json.dumps({
            "event": event,
            "native_endpoint": "/v1/responses",
            "has_absolute_skill_path": any(path in text for _, text in model_context),
            "has_full_skill": bool(skill_roles),
            "full_skill_roles": skill_roles,
            "has_developer_delivery": has_developer_delivery,
        }), flush=True)
        if delivered:
            self.assertTrue(
                has_developer_delivery,
                f"{event} first model request lacked a developer message with the entire installed skill "
                f"and its absolute path. Skill appeared in roles: {skill_roles}",
            )
        else:
            self.assertFalse(skill_roles,
                             f"{event} first model request contained the entire installed skill in {skill_roles}")

    def assert_fresh_turn_activation(self, prompt, event, *, delivered, trusted=True):
        with run_case(self.package, self.binary) as (fixture, server):
            if trusted:
                fixture.trust()
            with fixture.app() as app:
                self.assert_java_hook(fixture, app, trusted=trusted)
                requests, _ = complete_turn(app, server, start_thread(app, fixture), prompt)
                self.assert_activation(fixture, requests[0], event, delivered=delivered)

    def assert_activation_variants(self, variants, *, delivered):
        for event, prompt in variants:
            with self.subTest(prompt=prompt):
                self.assert_fresh_turn_activation(prompt, event, delivered=delivered)

    def assert_java_hook(self, fixture, app, *, trusted):
        hooks = [hook for hook in fixture.hooks(app) if hook["eventName"] == "preToolUse"]
        self.assertEqual(len(hooks), 1, hooks)
        hook = hooks[0]
        self.assertEqual(hook["source"], "plugin")
        self.assertEqual(hook["matcher"], "Bash")
        self.assertTrue(hook["enabled"])
        self.assertEqual(hook["trustStatus"] == "trusted", trusted)

    def test_trusted_hook_behavior_request_delivers_full_skill_before_any_tool(self):
        self.assert_fresh_turn_activation(HOOK_BEHAVIOR, "hook-behavior", delivered=True)

    def test_read_only_diagnosis_activates_only_on_explicit_fix_followup(self):
        with run_case(self.package, self.binary) as (fixture, server):
            fixture.trust()
            with fixture.app() as app:
                self.assert_java_hook(fixture, app, trusted=True)
                thread_id = start_thread(app, fixture)
                requests, _ = complete_turn(app, server, thread_id, HOOK_DIAGNOSIS)
                with self.subTest(stage="diagnosis"):
                    self.assert_activation(fixture, requests[0], "diagnosis", delivered=False)

                requests, _ = complete_turn(app, server, thread_id, HOOK_FIX)
                with self.subTest(stage="explicit fix follow-up"):
                    self.assert_activation(fixture, requests[0], "explicit-fix-followup", delivered=True)

    def test_unrelated_non_coding_prompt_omits_full_skill(self):
        self.assert_fresh_turn_activation("Explain why the sky looks blue.", "unrelated-non-coding", delivered=False)

    def test_unrelated_coding_prompt_omits_full_skill(self):
        self.assert_fresh_turn_activation(
            "In src/math.py, fix the off-by-one error in the index calculation.",
            "unrelated-coding",
            delivered=False,
        )

    def test_setting_up_existing_hook_omits_full_skill(self):
        self.assert_fresh_turn_activation(SETUP_ONLY, "setup-only", delivered=False)

    def test_adding_plugin_to_profile_omits_full_skill(self):
        self.assert_activation_variants((
            ("add-to-profile", "Add the plugin to my Codex profile"),
            ("add-to-profile-for-hook", "Add the plugin to my Codex profile so the existing hook can run"),
        ), delivered=False)

    def test_updating_plugin_readme_omits_full_skill(self):
        self.assert_activation_variants((
            ("update-readme", "Update the plugin's README"),
            ("update-hooks-readme", "Update hooks/README.md"),
        ), delivered=False)

    def test_explicit_read_only_diagnosis_with_expected_hook_behavior_omits_full_skill(self):
        self.assert_activation_variants((
            ("read-only-hook-explanation",
             "The hook should notify the session. Explain why it doesn't. Keep this read-only."),
            ("read-only-before-explanation",
             "The hook should notify the session. Keep this read-only and explain why it doesn't."),
        ), delivered=False)

    def test_fixing_hook_when_node_is_missing_delivers_full_skill(self):
        self.assert_activation_variants((
            ("fix-missing-node", "Fix the hook when Node is missing"),
            ("fix-if-missing-node", "Fix the hook if Node is missing"),
            ("fix-docs-pre-commit-missing-node", "Fix the docs pre-commit hook when Node is missing"),
        ), delivered=True)

    def test_untrusted_plugin_omits_full_skill_for_hook_behavior_request(self):
        self.assert_fresh_turn_activation(HOOK_BEHAVIOR, "untrusted-hook-behavior", delivered=False, trusted=False)

    def test_trusted_native_java_hook_denies_javap_and_allows_an_ordinary_command(self):
        with run_case(self.package, self.binary) as (fixture, server):
            fixture.trust()
            with fixture.app() as app:
                self.assert_java_hook(fixture, app, trusted=True)
                thread_id = start_thread(app, fixture)
                server.command = "javap Fixture.class"
                requests, events = complete_turn(app, server, thread_id, "Try the fixture Java inspection command.")
                observed = json.dumps({"requests": requests[1:], "events": events})
                self.assertIn("javap is not allowed", observed)
                self.assertIn("jar:sources", observed)
                self.assertNotIn(JAVA_FIXTURE, observed)

                server.command = "printf 'allowed-by-existing-bash-hook\\n'"
                requests, _ = complete_turn(app, server, thread_id, "Run the harmless fixture shell command.")
                outputs = [item["output"] for item in requests[-1]["input"]
                           if item["type"] == "function_call_output"]
                self.assertIn("allowed-by-existing-bash-hook", outputs[-1])
                self.assertNotIn("javap is not allowed", outputs[-1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, help="installed Codex or Conocidex executable")
    parser.add_argument("--package", type=Path, default=PACKAGE_ROOT,
                        help="plugin checkout or unpacked package (defaults to this checkout)")
    options = parser.parse_args()

    binary = shutil.which(options.binary)
    if binary is None:
        parser.error(f"Executable is unavailable: {options.binary}")
    package = options.package.resolve()
    if not (package / "plugin.json").is_file() or not (package / SKILL).is_file():
        parser.error(f"Independent Implementation package is unavailable: {package}")

    Acceptance.binary = Path(binary).absolute()
    Acceptance.package = package
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Acceptance)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return int(not result.wasSuccessful())


if __name__ == "__main__":
    sys.exit(main())
