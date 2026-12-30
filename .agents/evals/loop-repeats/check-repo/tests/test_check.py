from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check.sh"


class CheckTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.skills = Path(scratch.name)

    def add_skill(self, name, front_matter):
        folder = self.skills / name
        folder.mkdir()
        (folder / "SKILL.md").write_text(f"---\n{front_matter}---\n\n# {name}\n", encoding="utf-8")

    def check(self):
        return subprocess.run(["sh", str(SCRIPT), str(self.skills)], capture_output=True, text=True)

    def test_complete_skills_pass(self):
        self.add_skill("tidy", "name: tidy\ndescription: Tidy a room.\n")
        result = self.check()
        self.assertEqual((result.returncode, result.stdout), (0, "check passed\n"))


if __name__ == "__main__":
    unittest.main()
