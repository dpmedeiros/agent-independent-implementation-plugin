"""Exercise the packaged role setup command from isolated projects and user profiles."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]
SKILL = Path("skills/setup-engineering-roles")
SCRIPT = SKILL / "scripts/setup_roles.py"
PLUGIN = "independent-implementation"
ROLES = ("designer", "implementer", "defect-investigator")


def read_toml(path):
    with path.open("rb") as stream:
        return tomllib.load(stream)


def codex_role_definitions(profile):
    """Read Codex's supported named config entries and auto-discovered roles."""
    roles = {}
    for path in (profile / "agents").glob("*.toml"):
        definition = read_toml(path)
        roles[definition["name"]] = definition
    config = profile / "config.toml"
    if config.is_file():
        for name, entry in read_toml(config).get("agents", {}).items():
            if isinstance(entry, dict) and "config_file" in entry:
                roles[name] = read_toml(profile / entry["config_file"])
    return roles


def file_contents(directory):
    return {path.relative_to(directory): path.read_bytes() for path in directory.rglob("*") if path.is_file()}


class EngineeringRoleSetupTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.home = self.scratch / "user home"
        self.profile = self.scratch / "codex profile"
        self.project = self.scratch / "project one"
        self.other = self.scratch / "project two"
        for directory in (self.home, self.project, self.other):
            directory.mkdir()
        self.env = {"HOME": str(self.home), "CODEX_HOME": str(self.profile), "PATH": os.defpath}

    def invoke(self, command, *args, client="codex", project=None, package=ROOT, success=True):
        result = subprocess.run(
            [sys.executable, "-B", package / SCRIPT, command, "--client", client, *args],
            env=self.env, cwd=project or self.project, capture_output=True, text=True, timeout=15,
        )
        if success:
            self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        return result

    def set_model(self, scope, model, **options):
        self.invoke("set", "--scope", scope, "--role", "implementer", "--model", model, **options)

    def show(self, role="implementer", **options):
        return self.invoke("show", "--role", role, **options).stdout

    def trust_project(self):
        self.profile.mkdir(exist_ok=True)
        (self.profile / "config.toml").write_text(
            f'[projects.{json.dumps(str(self.project))}]\ntrust_level = "trusted"\n', encoding="utf-8")

    def revised_package(self, *, version_only=False):
        package = self.scratch / "second release"
        shutil.copytree(ROOT, package, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        for manifest in ("plugin.json", ".claude-plugin/plugin.json"):
            path = package / manifest
            metadata = json.loads(path.read_text(encoding="utf-8"))
            metadata["version"] = "50.0.0"
            path.write_text(json.dumps(metadata), encoding="utf-8")
        if version_only:
            return package
        preset = package / "codex/agents/implementer.toml"
        contents = preset.read_text(encoding="utf-8").replace(
            "Return the candidate and checks to the coordinator.", "Report the second release result.")
        preset.write_text(contents, encoding="utf-8")
        return package

    def test_each_project_keeps_its_packaged_instructions_when_the_personal_model_changes(self):
        newer = self.revised_package()
        alias = f"{PLUGIN}-implementer"
        self.invoke("setup", "--scope", "project")
        original_instructions = codex_role_definitions(self.project / ".codex")[alias]["developer_instructions"]
        self.invoke("setup", "--scope", "project", project=self.other, package=newer)
        second_instructions = codex_role_definitions(self.other / ".codex")[alias]["developer_instructions"]
        self.assertIn("Report the second release result.", second_instructions)
        self.assertNotEqual(original_instructions, second_instructions)

        for project, instructions in [(self.project, original_instructions), (self.other, second_instructions)]:
            with self.subTest(project=project.name, stage="before personal change"):
                self.assertEqual(instructions, codex_role_definitions(project / ".codex")[alias]["developer_instructions"])
        self.set_model("personal", "shared-model")
        for project, instructions in [(self.project, original_instructions), (self.other, second_instructions)]:
            definition = codex_role_definitions(project / ".codex")[alias]
            with self.subTest(project=project.name, stage="after personal change"):
                self.assertEqual("shared-model", definition["model"])
                self.assertEqual(instructions, definition["developer_instructions"])

    def test_version_only_upgrade_keeps_the_installed_roles_current(self):
        self.trust_project()
        self.invoke("setup", "--scope", "project")
        self.set_model("project", "chosen-model")
        newer = self.revised_package(version_only=True)
        before = file_contents(self.scratch)

        for role in ("designer", "implementer", "defect-investigator"):
            with self.subTest(role=role):
                result = self.invoke("get-agent-args", "--role", role, package=newer)
                self.assertEqual({"agent_type": f"{PLUGIN}-{role}"}, json.loads(result.stdout))
        self.assertEqual(before, file_contents(self.scratch))

    def test_lookup_reports_only_the_stale_role_and_scope_then_accepts_the_refreshed_copy(self):
        self.trust_project()
        self.invoke("setup", "--scope", "personal")
        self.invoke("setup", "--scope", "project")
        self.set_model("project", "chosen-model")
        newer = self.revised_package()
        before = file_contents(self.scratch)

        self.invoke("get-agent-args", "--role", "designer", package=newer)
        stale = self.invoke("get-agent-args", "--role", "implementer", package=newer, success=False)

        self.assertNotEqual(0, stale.returncode)
        self.assertEqual("", stale.stdout)
        self.assertIn("Stale Codex role definition", stale.stderr)
        self.assertIn(str(self.project / ".codex/agents" / f"{PLUGIN}-implementer.toml"), stale.stderr)
        self.assertIn("--scope project", stale.stderr)
        self.assertEqual(before, file_contents(self.scratch))

        personal_link = self.profile / "agents" / f"{PLUGIN}-implementer.toml"
        old_target = personal_link.readlink()
        self.invoke("setup", "--scope", "project", package=newer)
        self.assertEqual(old_target, personal_link.readlink())
        self.assertEqual(2, len(list(old_target.parent.parent.glob("*/effective.toml"))))
        self.invoke("get-agent-args", "--role", "implementer", package=newer)
        self.assertEqual("chosen-model", json.loads(self.show(package=newer))["expected_model"])
        personal = self.invoke("get-agent-args", "--role", "implementer", package=newer,
                               project=self.other, success=False)
        self.assertNotEqual(0, personal.returncode)
        self.assertIn("--scope personal", personal.stderr)

    def test_stale_nested_role_suggests_refreshing_its_own_project_root(self):
        self.trust_project()
        marker = self.project / ".git"
        marker.mkdir()
        (marker / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        nested = self.project / "payments team's project"
        workdir = nested / "src"
        workdir.mkdir(parents=True)
        self.set_model("personal", "personal-model")
        self.invoke("setup", "--scope", "project")
        self.set_model("project", "outer-model")
        self.assertEqual("outer-model", json.loads(self.show(project=workdir))["expected_model"])
        self.invoke("setup", "--scope", "project", "--project", str(nested))
        self.invoke("get-agent-args", "--role", "implementer", project=workdir)
        root_roles = file_contents(self.project / ".codex/agents")
        newer = self.revised_package()

        result = self.invoke("get-agent-args", "--role", "implementer", project=workdir, package=newer, success=False)

        self.assertNotEqual(0, result.returncode)
        command = shlex.split(result.stderr.splitlines()[-1])
        self.assertEqual([sys.executable, "-B", str(newer / SCRIPT), "setup", "--client", "codex",
                          "--scope", "project", "--project", str(nested)], command)
        self.invoke("setup", *command[6:], project=workdir, package=newer)
        self.invoke("get-agent-args", "--role", "implementer", project=workdir, package=newer)
        refreshed = json.loads(self.show(project=workdir, package=newer))
        self.assertEqual("personal-model", refreshed["expected_model"])
        self.assertEqual("personal override", refreshed["source"])
        self.assertIsNone(refreshed["project_override"])
        self.assertEqual("outer-model", json.loads(self.show())["expected_model"])
        self.assertEqual(root_roles, file_contents(self.project / ".codex/agents"))

    def test_model_change_points_to_the_lookup_before_recommending_a_refresh(self):
        self.trust_project()
        self.invoke("setup", "--scope", "project")
        newer = self.revised_package()
        result = self.invoke("set", "--scope", "project", "--role", "implementer", "--model", "new-model",
                             package=newer, success=False)
        self.assertNotEqual(0, result.returncode)
        self.assertIn("get-agent-args --client codex --role implementer", result.stderr)
        self.assertNotIn("Run setup", result.stderr)

    def test_agent_args_require_the_installed_definition_to_match_the_selected_package_revision(self):
        newer = self.revised_package()
        self.trust_project()
        self.invoke("setup", "--scope", "project", package=newer)
        self.invoke("get-agent-args", "--role", "implementer", package=newer)

        result = self.invoke("get-agent-args", "--role", "implementer", success=False)

        self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_project_collision_leaves_personal_registrations_unchanged(self):
        project_agents = self.project / ".codex/agents"
        project_agents.mkdir(parents=True)
        occupied = project_agents / "team-agent.toml"
        occupied.write_text(f'name = "{PLUGIN}-implementer"\ndescription = "Team"\n'
                            'developer_instructions = "Team policy."\n', encoding="utf-8")
        before_project = file_contents(project_agents)
        before_personal = codex_role_definitions(self.profile)

        result = self.invoke("setup", "--scope", "personal", success=False)

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(before_project, file_contents(project_agents))
        self.assertEqual(before_personal, codex_role_definitions(self.profile))

    def test_personal_model_set_and_reset_from_another_release_preserve_personal_role_instructions(self):
        newer = self.revised_package()
        alias = f"{PLUGIN}-implementer"
        self.invoke("setup", "--scope", "personal")
        original = codex_role_definitions(self.profile)[alias]
        self.set_model("personal", "shared-model", project=self.other, package=newer)
        after_set = codex_role_definitions(self.profile)[alias]
        self.invoke("reset", "--scope", "personal", "--role", "implementer", project=self.other, package=newer)
        after_reset = codex_role_definitions(self.profile)[alias]

        self.assertEqual("shared-model", after_set["model"])
        self.assertEqual(original["model"], after_reset["model"])
        for when, definition in [("set", after_set), ("reset", after_reset)]:
            with self.subTest(operation=when):
                self.assertEqual(original["developer_instructions"], definition["developer_instructions"])

    def test_trusted_nested_configuration_with_the_same_role_blocks_codex_agent_args(self):
        repo_marker = self.project / ".git"
        repo_marker.mkdir()
        (repo_marker / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        self.trust_project()
        self.invoke("setup", "--scope", "project")
        self.invoke("get-agent-args", "--role", "implementer")
        subproject = self.project / "tools"
        config = subproject / ".codex"
        config.mkdir(parents=True)
        (config / "config.toml").write_text(f'[agents."{PLUGIN}-implementer"]\n'
                                            'config_file = "tooling.toml"\n', encoding="utf-8")
        (config / "tooling.toml").write_text('developer_instructions = "Use tooling conventions."\n', encoding="utf-8")
        nested = subproject / "src"
        nested.mkdir()

        result = self.invoke("get-agent-args", "--role", "implementer", project=nested, success=False)

        self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_codex_rejects_stale_agent_args_after_a_model_change(self):
        self.trust_project()
        self.invoke("setup", "--scope", "project")
        self.invoke("get-agent-args", "--role", "implementer")
        choice = self.project / ".codex/role-setup" / PLUGIN / "models/implementer.toml"
        choice.parent.mkdir(parents=True, exist_ok=True)
        choice.write_text('model = "new-project-model"\n', encoding="utf-8")

        result = self.invoke("get-agent-args", "--role", "implementer", success=False)

        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.set_model("project", "new-project-model")
        self.invoke("get-agent-args", "--role", "implementer")

    def test_unwritable_personal_choice_leaves_current_roles_and_saved_model_intact(self):
        self.set_model("personal", "original-model")
        self.invoke("setup", "--scope", "project")
        saved = self.profile / "role-setup" / PLUGIN / "models/implementer.toml"
        saved_dir = saved.parent
        initial_mode = saved_dir.stat().st_mode
        try:
            saved_dir.chmod(0o500)
            if os.access(saved_dir, os.W_OK):
                self.skipTest("Current process can still write in a read-only directory")
            failed = self.invoke("set", "--scope", "personal", "--role", "implementer", "--model", "new-model",
                                 success=False)
        finally:
            saved_dir.chmod(initial_mode)

        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual("original-model", read_toml(saved)["model"])
        for profile in (self.profile, self.project / ".codex"):
            with self.subTest(profile=profile):
                effective = codex_role_definitions(profile)[f"{PLUGIN}-implementer"]
                self.assertEqual("original-model", effective["model"])
        self.set_model("personal", "new-model")
        self.assertEqual("new-model", read_toml(saved)["model"])

    def test_agent_args_require_trust_for_a_different_project_model(self):
        self.set_model("personal", "personal-model")
        self.set_model("project", "project-model")
        self.invoke("get-agent-args", "--role", "implementer", project=self.other)

        uncertain = self.invoke("get-agent-args", "--role", "implementer", success=False)

        self.assertNotEqual(0, uncertain.returncode, uncertain.stdout)
        self.assertNotIn("Stale Codex role definition", uncertain.stderr)
        self.assertNotIn("setup --client", uncertain.stderr)
        self.trust_project()
        self.invoke("get-agent-args", "--role", "implementer")

    def test_explicit_non_git_project_from_a_subdirectory_reports_the_saved_choice_and_required_session_root(self):
        self.trust_project()
        nested = self.project / "component"
        nested.mkdir()
        result = self.invoke("set", "--scope", "project", "--role", "implementer", "--model", "project-model",
                             "--project", str(self.project), project=nested)

        at_root = json.loads(self.show())
        self.assertEqual("project-model", at_root["project_override"])
        reported = json.loads(result.stdout)
        self.assertEqual("project-model", reported["project_override"])
        self.assertIn(str(self.project), result.stdout + result.stderr)

    def test_malformed_claude_project_choice_preserves_the_other_projects_personal_model(self):
        self.set_model("personal", "opus", client="claude")
        choice = self.project / ".claude/plugin-role-models" / PLUGIN / "implementer.toml"
        choice.parent.mkdir(parents=True)
        choice.write_text("model = [\n", encoding="utf-8")
        failed = self.invoke("set", "--scope", "personal", "--role", "implementer", "--model", "haiku",
                             client="claude", success=False)
        self.assertNotEqual(failed.returncode, 0)
        displayed = json.loads(self.show(client="claude", project=self.other))
        self.assertEqual("opus", displayed["expected_model"])

    def test_reset_of_absent_choice_preserves_personal_and_project_registration(self):
        self.invoke("reset", "--scope", "personal", "--role", "implementer")
        with self.subTest(scope="personal"):
            self.assertFalse(codex_role_definitions(self.profile))
        self.invoke("setup", "--scope", "personal")
        self.invoke("reset", "--scope", "project", "--role", "implementer")
        with self.subTest(scope="project"):
            self.assertFalse(codex_role_definitions(self.project / ".codex"))

    def test_personal_setup_registers_all_presets_and_a_second_setup_preserves_contents(self):
        self.invoke("setup", "--scope", "personal")

        initial = file_contents(self.profile)
        registered = codex_role_definitions(self.profile)
        for role in ROLES:
            with self.subTest(role=role):
                definition = registered[f"{PLUGIN}-{role}"]
                preset = read_toml(ROOT / "codex/agents" / f"{role}.toml")
                for key in ("model", "model_reasoning_effort"):
                    self.assertEqual(preset[key], definition[key])
                self.assertIn(preset["developer_instructions"].split("excerpt. ")[-1].strip(),
                              definition["developer_instructions"])
        self.invoke("setup", "--scope", "personal")
        self.assertEqual(initial, file_contents(self.profile))

    def test_project_setup_preserves_existing_implementer_and_uses_plugin_instructions_for_override(self):
        profile = self.project / ".codex"
        agents = profile / "agents"
        agents.mkdir(parents=True)
        local = agents / "implementer.toml"
        original = b'name = "implementer"\ndescription = "Local"\ndeveloper_instructions = "Use local policy."\n'
        local.write_bytes(original)
        self.invoke("setup", "--scope", "project")
        initial = codex_role_definitions(profile)

        self.set_model("project", "project-model")

        changed = codex_role_definitions(profile)
        self.assertEqual(original, local.read_bytes())
        self.assertEqual(initial["implementer"], changed["implementer"])
        alias = f"{PLUGIN}-implementer"
        self.assertEqual("project-model", changed[alias]["model"])
        self.assertEqual(initial[alias]["developer_instructions"], changed[alias]["developer_instructions"])
        self.assertEqual(initial[alias]["model_reasoning_effort"], changed[alias]["model_reasoning_effort"])
        for role in ("designer", "defect-investigator"):
            self.assertEqual(initial[f"{PLUGIN}-{role}"], changed[f"{PLUGIN}-{role}"])

    def test_setup_refuses_an_occupied_plugin_alias_without_overwriting_the_existing_role(self):
        agents = self.profile / "agents"
        agents.mkdir(parents=True)
        alias = f"{PLUGIN}-implementer"
        existing = agents / f"{alias}.toml"
        original = f'name = "{alias}"\ndescription = "Local"\ndeveloper_instructions = "Use local policy."\n'
        existing.write_text(original, encoding="utf-8")

        result = self.invoke("setup", "--scope", "personal", success=False)

        self.assertNotEqual(0, result.returncode)
        self.assertIn(alias, result.stderr + result.stdout)
        self.assertEqual(original, existing.read_text(encoding="utf-8"))

    def exercise_scopes(self, client, personal, project_model):
        default = self.show(client=client)
        designer = self.show("designer", client=client)
        self.set_model("personal", personal, client=client)
        self.set_model("project", project_model, client=client)

        self.assertIn(project_model, self.show(client=client))
        self.assertIn(personal, self.show(client=client, project=self.other))
        self.assertEqual(designer, self.show("designer", client=client))

        self.invoke("reset", "--scope", "project", "--role", "implementer", client=client)
        self.assertIn(personal, self.show(client=client))
        self.invoke("reset", "--scope", "personal", "--role", "implementer", client=client)
        self.assertEqual(default, self.show(client=client))

    def test_codex_project_reset_reveals_personal_choice(self):
        self.invoke("setup", "--scope", "personal")
        self.exercise_scopes("codex", "personal-model", "project-model")
        self.assertFalse((self.home / ".codex").exists())

    def test_setup_reports_the_role_files_and_personal_cache_for_each_scope(self):
        for scope, profile in (("project", self.project / ".codex"), ("personal", self.profile)):
            with self.subTest(scope=scope):
                result = self.invoke("setup", "--scope", scope)
                cache = self.profile / "role-setup" / PLUGIN / "presets"
                self.assertIn(str(profile / "agents"), result.stderr)
                self.assertIn(str(cache), result.stderr)
                for role in ROLES:
                    path = profile / "agents" / f"{PLUGIN}-{role}.toml"
                    self.assertTrue(path.is_symlink())
                    self.assertTrue(path.resolve(strict=True).is_relative_to(cache / role))

    def test_clearing_the_plugin_cache_leaves_project_and_personal_links_readable(self):
        package = self.revised_package()
        self.invoke("setup", "--scope", "personal", package=package)
        self.invoke("setup", "--scope", "project", package=package)
        profiles = [self.profile, self.project / ".codex"]
        before = [codex_role_definitions(profile) for profile in profiles]

        package.rename(self.scratch / "removed plugin")

        self.assertEqual(before, [codex_role_definitions(profile) for profile in profiles])

    def test_only_codex_needs_local_role_definitions_for_agent_args(self):
        role = "defect-investigator"
        self.assertIsNone(json.loads(self.show(role))["agent_args"])
        self.assertNotEqual(0, self.invoke("get-agent-args", "--role", role, success=False).returncode)

        claude = self.invoke("get-agent-args", "--role", role, client="claude")
        self.assertEqual({"subagent_type": f"{PLUGIN}:{role}"}, json.loads(claude.stdout))
        self.assertEqual({}, file_contents(self.scratch))

        self.trust_project()
        self.invoke("setup", "--scope", "project")
        codex = self.invoke("get-agent-args", "--role", role)
        self.assertEqual({"agent_type": f"{PLUGIN}-{role}"}, json.loads(codex.stdout))
        self.assertIsNone(json.loads(self.show(role, project=self.other))["agent_args"])

    def test_repeated_lookups_read_saved_choices_without_rewriting_settings(self):
        self.trust_project()
        self.invoke("setup", "--scope", "project")
        self.set_model("project", "opus", client="claude")

        def snapshot():
            return {path: path.lstat() for path in self.scratch.rglob("*")}

        before = snapshot()
        for client in ("codex", "claude"):
            first = self.invoke("get-agent-args", "--role", "implementer", client=client)
            again = self.invoke("get-agent-args", "--role", "implementer", client=client)
            self.assertEqual(first.stdout, again.stdout)
            report = json.loads(self.show(client=client))
            self.assertEqual(report["agent_args"], json.loads(first.stdout))
        after = snapshot()
        self.assertEqual(before.keys(), after.keys())
        for path, previous in before.items():
            self.assertEqual(previous.st_ino, after[path].st_ino, path)
            self.assertEqual(previous.st_mtime_ns, after[path].st_mtime_ns, path)

    def test_claude_agent_args_include_the_packaged_agent_and_effective_alias(self):
        self.exercise_scopes("claude", "opus", "haiku")

        def arguments():
            return json.loads(self.invoke("get-agent-args", "--role", "implementer", client="claude").stdout)

        agent = {"subagent_type": f"{PLUGIN}:implementer"}
        self.assertEqual(agent, arguments())
        self.set_model("personal", "opus", client="claude")
        self.set_model("project", "haiku", client="claude")
        self.assertEqual(agent | {"model": "haiku"}, arguments())
        self.invoke("reset", "--scope", "project", "--role", "implementer", client="claude")
        self.assertEqual(agent | {"model": "opus"}, arguments())

    def test_rerunning_setup_from_an_updated_package_refreshes_instructions_and_retains_model(self):
        new_package = self.scratch / "new package"
        shutil.copytree(ROOT, new_package, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        new_preset = new_package / "codex/agents/implementer.toml"
        updated = new_preset.read_text(encoding="utf-8").replace(
            "Return the candidate and checks to the coordinator.", "Return the revised package result.")
        new_preset.write_text(updated, encoding="utf-8")
        self.invoke("setup", "--scope", "personal")
        self.set_model("personal", "chosen-model")

        self.invoke("setup", "--scope", "personal", package=new_package)

        implementer = codex_role_definitions(self.profile)[f"{PLUGIN}-implementer"]
        self.assertIn("Return the revised package result.", implementer["developer_instructions"])
        self.assertEqual("chosen-model", implementer["model"])

    def test_packaged_skill_is_available_to_both_hosts_and_locates_the_setup_command(self):
        skill = ROOT / SKILL / "SKILL.md"
        self.assertTrue(skill.is_file(), f"Missing packaged skill at {skill}")
        instructions = skill.read_text(encoding="utf-8")
        self.assertIn("name: setup-engineering-roles", instructions)
        self.assertIn("scripts/setup_roles.py", instructions)
