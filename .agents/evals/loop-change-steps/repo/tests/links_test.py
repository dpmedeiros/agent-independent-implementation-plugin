from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LinkTests(unittest.TestCase):
    def test_relative_links_lead_to_files(self):
        for page in (ROOT / "README.md", *(ROOT / "docs").glob("*.md")):
            for target in re.findall(r"\]\(([^)#:]+)\)", page.read_text(encoding="utf-8")):
                with self.subTest(page=page.name, target=target):
                    self.assertTrue((page.parent / target).is_file())


if __name__ == "__main__":
    unittest.main()
