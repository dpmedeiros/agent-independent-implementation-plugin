from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SKILL = (ROOT / "skills/release-notes/SKILL.md").read_text(encoding="utf-8")


class ReleaseNotesSkillTests(unittest.TestCase):
    def test_frontmatter_names_the_skill_and_says_when_to_use_it(self):
        frontmatter = SKILL.split("---\n")[1]
        self.assertIn("name: release-notes\n", frontmatter)
        self.assertIn("description: Use when", frontmatter)

    def test_skill_uses_the_formatter_the_plugin_ships(self):
        self.assertIn("scripts/format_entries.py", SKILL)
        self.assertTrue((ROOT / "scripts/format_entries.py").is_file())

    def test_skill_shows_the_section_before_committing(self):
        self.assertIn("before committing", SKILL)


if __name__ == "__main__":
    unittest.main()
