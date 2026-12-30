import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ManifestTests(unittest.TestCase):
    def test_both_manifests_have_the_same_version(self):
        manifests = [json.loads((ROOT / name).read_text()) for name in ("plugin.json", ".claude-plugin/plugin.json")]
        self.assertEqual(manifests[0]["version"], manifests[1]["version"])


if __name__ == "__main__":
    unittest.main()
