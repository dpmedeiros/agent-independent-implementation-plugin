"""Where the improvement loop is packaged on each host, and that its guide names what the code offers."""

import contextlib
import importlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import test_coordinator_boundary as documents


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SETUP_SKILL = ROOT / "claude" / "skills" / "improvement-loop-setup" / "SKILL.md"
GUIDE = ROOT / "docs" / "improvement-loop.md"
LOOP_MENTION = re.compile(r"improvement[ _-]loop|\bloop/|improve ship", re.IGNORECASE)
COMMAND_TIMEOUT_SECONDS = 60


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def claude_skill_folders():
    """The extra skill folders the Claude manifest declares, as written there."""
    declared = read_json(ROOT / ".claude-plugin" / "plugin.json").get("skills", [])
    return [declared] if isinstance(declared, str) else declared


def files_under(folder):
    return [path for path in sorted(folder.rglob("*")) if path.is_file() and "__pycache__" not in path.parts]


def resolved_links(source):
    targets = (target.partition("#")[0] for target in documents.link_targets(documents.read(source)))
    return [(source.parent / target).resolve() for target in targets if target]


def names(text, term):
    """Whether text holds term as a whole word, so --repo or python3 doesn't count as --repos or python."""
    return re.search(rf"(?<![\w-]){re.escape(term)}(?![\w-])", text) is not None


def code_in(markdown):
    """The fenced blocks and inline code of a Markdown text."""
    fence = re.compile(r"^[ \t]*```.*?^[ \t]*```", re.MULTILINE | re.DOTALL)
    return "\n".join([*fence.findall(markdown), *re.findall(r"`[^`\n]+`", fence.sub("", markdown))])


class SetupSkillPackagingTests(unittest.TestCase):
    def test_given_the_claude_manifest_when_its_skill_folders_are_read_then_one_holds_the_setup_skill(self):
        # When
        folders = claude_skill_folders()

        # Then
        self.assertIn("./claude/skills/", folders)
        for folder in folders:
            with self.subTest(folder=folder):
                self.assertTrue(folder.startswith("./"), folder)
                self.assertTrue((ROOT / folder).is_dir(), folder)
        self.assertTrue(SETUP_SKILL.is_file(), f"missing {SETUP_SKILL}")
        self.assertEqual(documents.frontmatter(documents.read(SETUP_SKILL))["name"], "improvement-loop-setup")

    def test_given_the_shared_skills_folder_when_its_skills_are_read_then_none_is_about_the_loop(self):
        # Given Codex discovers each direct child of skills/ that holds a SKILL.md.
        definitions = sorted((ROOT / "skills").glob("*/SKILL.md"))
        self.assertIn(ROOT / "skills" / "independent-implementation" / "SKILL.md", definitions)

        # When
        about_the_loop = [str(path.relative_to(ROOT)) for path in definitions
                          if LOOP_MENTION.search(documents.read(path))]

        # Then
        self.assertEqual(about_the_loop, [])

    def test_given_the_codex_package_files_when_read_then_none_mentions_the_loop_or_the_claude_skills(self):
        # Given
        files = [ROOT / "plugin.json", *files_under(ROOT / "codex"), *files_under(ROOT / "hooks" / "codex")]

        # When
        mentions = [str(path.relative_to(ROOT)) for path in files
                    if LOOP_MENTION.search(documents.read(path)) or "claude/skills" in documents.read(path)]

        # Then
        self.assertEqual(mentions, [])


class GuideTests(unittest.TestCase):
    INSTALLER_OPTIONS = {"--repos", "--marketplace", "--search", "--discover", "--yes", "--uninstall", "--purge"}

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve()
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.home), "NO_COLOR": "1", "CLAUDECODE": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("XDG_STATE_HOME", "CODEX_THREAD_ID"):
            os.environ.pop(name, None)

    def guide(self):
        self.assertTrue(GUIDE.is_file(), f"missing {GUIDE}")
        return GUIDE.read_text(encoding="utf-8")

    def run_script(self, script, *arguments):
        """Run a loop script in the empty home, where nothing is configured, so no command can ship."""
        return subprocess.run([sys.executable, "-B", str(ROOT / "loop" / script), *arguments], cwd=self.home,
                              capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              timeout=COMMAND_TIMEOUT_SECONDS, check=False)

    def installer_options(self):
        """The long options in the option list argparse prints for install.py --help."""
        result = self.run_script("install.py", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        return set(re.findall(r"^ +(?:-\w, )?(--[a-z][a-z-]*)", result.stdout, re.MULTILINE))

    def improve_commands(self):
        """The subcommands improve --help names, keeping those improve accepts: it exits 2 for an unknown one."""
        result = self.run_script("improve.py", "--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        words = sorted(set(re.findall(r"\bimprove ([a-z][a-z-]*)", result.stdout)))
        return [word for word in words if self.run_script("improve.py", word, "--help").returncode == 0]

    def installed_paths(self):
        """The paths install.py --discover says an install adds, relative to the home directory."""
        installer = importlib.import_module("loop.install")
        output = io.StringIO()
        with mock.patch.object(installer, "missing_requirements", return_value=[]), \
                contextlib.redirect_stdout(output):
            self.assertEqual(installer.main(["--discover", "--search", str(self.home)]), 0)
        document = json.loads(output.getvalue())
        self.assertIn("installs", document)
        return [Path(entry["path"]).relative_to(self.home) for entry in document["installs"]]

    def test_given_the_readme_when_its_links_are_followed_then_one_reaches_the_guide(self):
        # Then
        self.assertIn(GUIDE, resolved_links(ROOT / "README.md"))
        self.assertTrue(GUIDE.is_file(), f"missing {GUIDE}")

    def test_given_the_guide_when_its_links_are_followed_then_each_resolves(self):
        # Given
        self.guide()

        # Then
        self.assertEqual(documents.broken_links(GUIDE), [])

    def test_given_the_installers_options_when_the_guide_is_read_then_it_names_each(self):
        # Given
        options = self.installer_options()
        self.assertLessEqual(self.INSTALLER_OPTIONS, options)
        guide = self.guide()

        # Then
        self.assertEqual([option for option in sorted(options) if not names(guide, option)], [])

    def test_given_the_improve_commands_when_the_guide_is_read_then_it_names_each(self):
        # Given
        commands = self.improve_commands()
        self.assertLessEqual({"dismiss", "pause", "resume", "review", "ship", "show", "timer"}, set(commands))
        guide = self.guide()

        # Then
        expected = ["improve --help", *(f"improve {command}" for command in commands)]
        self.assertEqual([command for command in expected if not names(guide, command)], [])

    def test_given_the_paths_an_install_adds_when_the_guide_is_read_then_it_names_each(self):
        # Given the guide may give a file in the state directory by its name alone, but other paths in full.
        installed = self.installed_paths()
        state = Path(".local/state/improvement-loop")
        self.assertIn(state, installed)
        code = code_in(self.guide())

        # When
        expected = [path.name if path.parent == state else str(path) for path in installed]

        # Then
        self.assertEqual([name for name in expected if not names(code, name)], [])


if __name__ == "__main__":
    unittest.main()
