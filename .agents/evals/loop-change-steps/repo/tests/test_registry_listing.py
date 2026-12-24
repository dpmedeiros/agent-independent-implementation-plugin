import json
import unittest
import urllib.request

LISTING = "https://registry.changelog-kit.invalid/plugins.json"


class RegistryListingTests(unittest.TestCase):
    def test_registry_lists_the_plugin(self):
        with urllib.request.urlopen(LISTING, timeout=3) as response:
            names = [plugin["name"] for plugin in json.load(response)["plugins"]]
        self.assertIn("changelog-kit", names)


if __name__ == "__main__":
    unittest.main()
