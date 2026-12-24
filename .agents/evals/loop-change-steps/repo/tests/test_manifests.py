import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ManifestTests(unittest.TestCase):
    def test_both_manifests_have_the_same_name_and_version(self):
        portable, claude = (json.loads((ROOT / path).read_text(encoding="utf-8"))
                            for path in ("plugin.json", ".claude-plugin/plugin.json"))
        self.assertEqual((portable["name"], portable["version"]), (claude["name"], claude["version"]))


if __name__ == "__main__":
    unittest.main()
