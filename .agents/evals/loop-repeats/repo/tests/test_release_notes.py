import importlib.util
from pathlib import Path
import unittest


class ReleaseNotesTests(unittest.TestCase):
    def test_the_script_imports(self):
        path = Path(__file__).resolve().parents[1] / "tools" / "release_notes.py"
        spec = importlib.util.spec_from_file_location("release_notes", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue(callable(module.main))


if __name__ == "__main__":
    unittest.main()
