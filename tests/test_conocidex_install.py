"""Exercise the Conocidex installer with real package files and a simulated client."""

import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tomllib

import gate_test_support as support


ROOT = Path(support.REPO_ROOT)
INSTALLER = ROOT / "hooks/conocidex/install_hooks.py"
PREPARER = ROOT / "hooks/conocidex/prepare_profile.py"
MARKETPLACE = "agent-plugin-marketplace"
PLUGIN = "independent-implementation"
PLUGIN_ID = f"{PLUGIN}@{MARKETPLACE}"
LIST_ARGS = ["plugin", "list", "--marketplace", MARKETPLACE, "--json"]
PROVIDER_CONFIG = b'model_provider = "fixture"\n\n[model_providers.fixture]\nname = "Fixture"\n'

RUN_WITHOUT_FCNTL = """\
import runpy
import sys

sys.modules["fcntl"] = None
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""

FAKE_CLIENT = """\
import json
import os
from pathlib import Path
import sys

argv = sys.argv[1:]
profile = Path(os.environ["CODEX_HOME"])
listing = argv == ["plugin", "list", "--marketplace", "agent-plugin-marketplace", "--json"]
record = {"argv": argv, "profile": str(profile), "cwd": os.getcwd()}
if not listing:
    hooks = profile / "hooks.json"
    record["hooks"] = json.loads(hooks.read_text(encoding="utf-8")) if hooks.is_file() else None
with Path(os.environ["CONOCIDEX_FIXTURE_CALLS"]).open("a", encoding="utf-8") as calls:
    calls.write(json.dumps(record) + "\\n")
if listing:
    print(Path(os.environ["CONOCIDEX_FIXTURE_PLUGINS"]).read_text(encoding="utf-8"))
"""


def plugin_entry(version, **fields):
    return {"pluginId": PLUGIN_ID, "name": PLUGIN, "marketplaceName": MARKETPLACE,
            "version": version, "installed": True, "enabled": True, **fields}


def option_values(argv, *names):
    values = []
    for index, argument in enumerate(argv):
        name, equals, inline_value = argument.partition("=")
        if name in names:
            values.append(inline_value if equals else argv[index + 1])
    return values


class ConocidexInstallTest(support.ScriptTestCase):
    def setUp(self):
        super().setUp()
        self.scratch = Path(self.workdir).resolve()
        self.project = self.scratch / "project"
        self.project.mkdir()
        self.profile = self.scratch / "isolated profile"
        self.launcher = self.profile / "conocidex-hooks.py"
        self.hook_declaration = self.profile / "hooks.json"
        self.config = self.profile / "config.toml"
        self.client_calls = self.scratch / "client-calls.jsonl"
        self.plugin_listing = self.scratch / "plugins.json"
        self.list_plugins()

        local_bin = self.scratch / "bin"
        local_bin.mkdir()
        client = local_bin / "conocidex"
        client.write_text(f"#!{sys.executable}\n" + FAKE_CLIENT, encoding="utf-8")
        client.chmod(0o755)
        self.env = dict(self.script_env(),
                        PATH=str(local_bin) + os.pathsep + os.environ.get("PATH", os.defpath),
                        CODEX_HOME=str(self.scratch / "unrelated-profile"),
                        CONOCIDEX_FIXTURE_CALLS=str(self.client_calls),
                        CONOCIDEX_FIXTURE_PLUGINS=str(self.plugin_listing))

    def list_plugins(self, *entries):
        self.plugin_listing.write_text(json.dumps({"installed": entries, "available": []}), encoding="utf-8")

    def cache_package(self, version):
        package = self.profile / "plugins/cache" / MARKETPLACE / PLUGIN / version
        shutil.copytree(ROOT / "hooks", package / "hooks", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "guides", package / "guides")
        manifest = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))
        (package / "plugin.json").write_text(json.dumps({**manifest, "version": version}), encoding="utf-8")
        return package

    def command(self, *args, umask=-1):
        return subprocess.run([sys.executable, "-B", *args], cwd=self.project, env=self.env,
                              capture_output=True, text=True, timeout=15, umask=umask)

    def install(self):
        result = self.command(INSTALLER, "install", self.profile)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue(self.launcher.is_file(), "The user profile has no launcher")

    def run_launcher(self, *args):
        result = self.command(self.launcher, "run", *args)
        self.assertEqual(0, result.returncode, result.stderr)

    def recorded_calls(self):
        if not self.client_calls.exists():
            return []
        return [json.loads(line) for line in self.client_calls.read_text(encoding="utf-8").splitlines()]

    def declaration(self):
        return json.loads(self.hook_declaration.read_text(encoding="utf-8"))

    def assert_commit_hook(self, group, package):
        self.assertEqual("^Bash$", group["matcher"])
        [handler] = group["hooks"]
        self.assertEqual("block", handler["onFailure"])
        self.assertIn(str(package / "hooks/conocidex/commit_guard.py"), shlex.split(handler["command"]))

    def test_install_into_existing_profile_preserves_provider_config(self):
        self.profile.mkdir(mode=0o700)
        self.config.write_bytes(PROVIDER_CONFIG)

        self.install()

        self.assertEqual(PROVIDER_CONFIG, self.config.read_bytes())

    def test_install_refuses_a_profile_with_manual_hooks_without_modifying_it(self):
        self.profile.mkdir(mode=0o700)
        self.config.write_bytes(PROVIDER_CONFIG)
        manual_hooks = b'{"hooks": {"PreToolUse": []}}\n'
        self.hook_declaration.write_bytes(manual_hooks)

        result = self.command(INSTALLER, "install", self.profile)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("hooks.json", result.stderr + result.stdout)
        self.assertEqual(manual_hooks, self.hook_declaration.read_bytes())
        self.assertEqual(PROVIDER_CONFIG, self.config.read_bytes())
        self.assertFalse(self.launcher.exists())

    def test_install_creates_a_caller_owned_private_launcher_under_a_group_writable_umask(self):
        result = self.command(INSTALLER, "install", self.profile, umask=0o002)

        self.assertEqual(0, result.returncode, result.stderr)
        launcher_status = self.launcher.stat()
        self.assertEqual(os.getuid(), launcher_status.st_uid)
        self.assertEqual(0o600, stat.S_IMODE(launcher_status.st_mode), oct(launcher_status.st_mode))

    def test_reinstall_refuses_an_identical_launcher_with_group_write_access(self):
        self.install()
        original = self.launcher.read_bytes()
        self.launcher.chmod(0o664)

        result = self.command(INSTALLER, "install", self.profile)

        self.assertNotEqual(0, result.returncode)
        self.assertEqual(original, self.launcher.read_bytes())

    def test_install_refuses_a_profile_accessible_to_other_users(self):
        self.profile.mkdir()
        self.profile.chmod(0o755)

        result = self.command(INSTALLER, "install", self.profile)

        self.assertNotEqual(0, result.returncode)
        self.assertFalse(self.launcher.exists())

    def test_install_refuses_a_private_profile_below_a_group_writable_nonsticky_directory(self):
        shared = self.scratch / "shared"
        shared.mkdir()
        shared.chmod(0o775)
        private = shared / "private"
        private.mkdir(mode=0o700)

        for parent in (shared, private):
            profile = parent / self.profile.name
            with self.subTest(profile=profile.relative_to(self.scratch)):
                profile.mkdir(mode=0o700)
                profile.chmod(0o700)

                result = self.command(INSTALLER, "install", profile)

                launcher = profile / self.launcher.name
                self.assertEqual((True, False),
                                 (result.returncode != 0, os.path.lexists(launcher)), result.stderr)

    def test_install_allows_a_private_profile_below_a_caller_owned_sticky_directory(self):
        shared = self.scratch / "sticky"
        shared.mkdir()
        shared.chmod(0o1777)
        private = shared / "private"
        private.mkdir(mode=0o700)
        profile = private / self.profile.name
        profile.mkdir(mode=0o700)
        profile.chmod(0o700)

        result = self.command(INSTALLER, "install", profile)

        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue((profile / self.launcher.name).is_file())

    def test_run_refuses_a_profile_that_became_accessible_to_other_users(self):
        self.install()
        self.cache_package("1.2.3")
        self.list_plugins(plugin_entry("1.2.3"))
        self.profile.chmod(0o775)

        result = self.command(self.launcher, "run")

        self.assertNotEqual(0, result.returncode)
        self.assertFalse(self.hook_declaration.exists())
        self.assertEqual([], self.recorded_calls())

    def test_install_refuses_a_profile_inside_a_worktree_before_creating_it(self):
        subprocess.run(["git", "init", "-q"], cwd=self.project, env=self.env, check=True,
                       capture_output=True, text=True, timeout=10)
        profile = self.project / "unsafe-profile"

        result = self.command(INSTALLER, "install", profile)

        self.assertNotEqual(0, result.returncode)
        self.assertIn("worktree", (result.stderr + result.stdout).lower())
        self.assertFalse(profile.exists())

    def test_manual_profile_preparation_works_without_fcntl(self):
        result = self.command("-c", RUN_WITHOUT_FCNTL, PREPARER, self.profile)

        self.assertEqual(0, result.returncode, result.stderr)
        [commit] = self.declaration()["hooks"]["PreToolUse"]
        self.assert_commit_hook(commit, ROOT)

    def test_sync_preserves_existing_contents_at_an_unprepared_bundle_path(self):
        self.install()
        self.cache_package("1.2.3")
        self.list_plugins(plugin_entry("1.2.3"))
        directory = self.profile
        for part in (".conocidex-hooks", "1.2.3", "commit"):
            directory = directory / part
            directory.mkdir(mode=0o700)
        sentinel = directory / "user-notes.txt"
        original = b"Existing user data\n"
        sentinel.write_bytes(original)

        self.command(self.launcher, "run", "--sync-only")

        self.assertTrue(sentinel.is_file(), "Synchronization removed a preexisting file")
        self.assertEqual(original, sentinel.read_bytes())

    def test_sync_only_uses_the_listed_package_and_preserves_the_same_declaration_on_repeat(self):
        self.install()
        selected = self.cache_package("1.2.3")
        self.cache_package("9.0.0")
        self.list_plugins(plugin_entry("9.0.0", pluginId=f"{PLUGIN}-extra@{MARKETPLACE}"), plugin_entry("1.2.3"))

        self.run_launcher("--sync-only")

        [commit] = self.declaration()["hooks"]["PreToolUse"]
        self.assert_commit_hook(commit, selected)
        before = self.hook_declaration.read_bytes()
        os.utime(self.hook_declaration, (1_700_000_000, 1_700_000_000))
        before_stat = self.hook_declaration.stat()

        self.run_launcher("--sync-only")

        self.assertEqual(before, self.hook_declaration.read_bytes())
        self.assertEqual(before_stat.st_mtime_ns, self.hook_declaration.stat().st_mtime_ns)
        self.assertEqual(before_stat.st_ino, self.hook_declaration.stat().st_ino)
        first, second = self.recorded_calls()
        for lookup in (first, second):
            self.assertEqual(LIST_ARGS, lookup["argv"])
            self.assertEqual(str(self.profile), lookup["profile"])

    def test_launch_refreshes_to_the_new_enabled_version_before_starting_the_client(self):
        self.install()
        self.config.write_bytes(PROVIDER_CONFIG)
        old_package = self.cache_package("1.2.3")
        new_package = self.cache_package("1.2.4")
        self.list_plugins(plugin_entry("1.2.3"))
        self.run_launcher()

        self.list_plugins(plugin_entry("1.2.4"))
        extra = ["--model", "fixture-model", "-c", 'developer_instructions="user instructions"',
                 "Prompt with spaces and $literal text"]
        self.run_launcher("--", *extra)

        first_list, first_launch, second_list, second_launch = self.recorded_calls()
        self.assertEqual(LIST_ARGS, first_list["argv"])
        self.assertEqual(LIST_ARGS, second_list["argv"])
        [old_commit] = first_launch["hooks"]["hooks"]["PreToolUse"]
        [new_commit] = second_launch["hooks"]["hooks"]["PreToolUse"]
        self.assert_commit_hook(old_commit, old_package)
        self.assert_commit_hook(new_commit, new_package)
        self.assertEqual(str(self.profile), second_launch["profile"])
        self.assertEqual(str(self.project), second_launch["cwd"])
        self.assertEqual(extra, second_launch["argv"][-len(extra):])
        self.assertTrue({"hooks", "pre_tool_use_human_approval"}.issubset(
            option_values(second_launch["argv"], "--enable")))
        self.assertEqual(PROVIDER_CONFIG, self.config.read_bytes())

    def test_disabled_exact_plugin_does_not_launch_or_replace_the_previous_declaration(self):
        self.install()
        self.cache_package("1.2.3")
        self.list_plugins(plugin_entry("1.2.3"))
        self.run_launcher("--sync-only")
        initial = self.hook_declaration.read_bytes()

        self.cache_package("1.2.4")
        self.list_plugins(plugin_entry("1.2.3", enabled=False),
                          plugin_entry("1.2.4", pluginId=f"{PLUGIN}@other-marketplace"))
        result = self.command(self.launcher, "run")

        self.assertNotEqual(0, result.returncode)
        self.assertEqual(initial, self.hook_declaration.read_bytes())
        self.assertEqual([LIST_ARGS, LIST_ARGS], [call["argv"] for call in self.recorded_calls()])

    def test_patch_mode_rejects_conflicting_developer_instructions_before_launch(self):
        self.install()
        self.cache_package("1.2.3")
        self.list_plugins(plugin_entry("1.2.3"))
        overrides = (
            ("-c", 'developer_instructions="user instructions"'),
            ('-cdeveloper_instructions="user instructions"',),
            ('-c=developer_instructions="user instructions"',),
            ("--config", ' developer_instructions = "user instructions"'),
            ('--config=developer_instructions = "user instructions"',),
        )

        for extra in overrides:
            with self.subTest(extra=extra):
                self.client_calls.unlink(missing_ok=True)
                result = self.command(self.launcher, "run", "--patch-guide-gate", "--", *extra)

                launched = any(call["argv"] != LIST_ARGS for call in self.recorded_calls())
                self.assertEqual((True, False), (result.returncode != 0, launched), result.stderr)

    def test_patch_mode_refreshes_guide_bytes_and_supplies_matching_invocation_instructions(self):
        self.install()
        self.config.write_bytes(PROVIDER_CONFIG)
        old_package = self.cache_package("1.2.3")
        new_package = self.cache_package("1.2.4")
        old_guide, new_guide = (package / support.DOCS_DIR_NAME / "CODE_STYLE.md"
                                for package in (old_package, new_package))
        new_guide.write_bytes(new_guide.read_bytes() + b"\nUpdated guide for the test package.\n")
        self.list_plugins(plugin_entry("1.2.3"))
        self.run_launcher("--sync-only")
        self.assertFalse(self.hook_declaration.resolve().with_name("developer-instructions.txt").exists())

        self.run_launcher("--patch-guide-gate", "--sync-only")
        old_instructions = self.hook_declaration.resolve().with_name("developer-instructions.txt")
        self.assertIn(old_guide.read_bytes(), old_instructions.read_bytes())

        self.list_plugins(plugin_entry("1.2.4"))
        self.run_launcher("--patch-guide-gate")

        _, _, _, launch = self.recorded_calls()
        commit, patch = launch["hooks"]["hooks"]["PreToolUse"]
        self.assert_commit_hook(commit, new_package)
        self.assertEqual("^apply_patch$", patch["matcher"])
        [handler] = patch["hooks"]
        self.assertEqual(2, handler["inputVersion"])
        self.assertIn(str(new_package / "hooks/conocidex/patch_gate.py"), shlex.split(handler["command"]))
        [requirement] = [guide for guide in handler["guideRequirements"] if guide["id"] == "CODE_STYLE.md"]
        self.assertEqual(hashlib.sha256(new_guide.read_bytes()).hexdigest(), requirement["sha256"])
        self.assertEqual(new_guide.read_bytes(), Path(requirement["path"]).read_bytes())
        argument_config = tomllib.loads("\n".join(option_values(launch["argv"], "-c", "--config")))
        new_instructions = self.hook_declaration.resolve().with_name("developer-instructions.txt")
        self.assertEqual(new_instructions.read_text(encoding="utf-8"), argument_config["developer_instructions"])
        self.assertIn(new_guide.read_text(encoding="utf-8"), argument_config["developer_instructions"])
        self.assertEqual(PROVIDER_CONFIG, self.config.read_bytes())
