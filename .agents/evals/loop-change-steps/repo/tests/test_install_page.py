import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class InstallPageTests(unittest.TestCase):
    def test_install_command_names_the_plugin_version(self):
        version = json.loads((ROOT / "plugin.json").read_text(encoding="utf-8"))["version"]
        page = (ROOT / "docs/install.md").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"--ref v(\S+)", page), [version], "docs/install.md installs another version")


if __name__ == "__main__":
    unittest.main()
