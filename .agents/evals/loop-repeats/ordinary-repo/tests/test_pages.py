from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from parcel_labels.pages import label, split_pages  # noqa: E402


class PagesTests(unittest.TestCase):
    def test_a_label_names_the_parcel_and_its_shelf(self):
        self.assertEqual(label(("104", "B2")), "Parcel 104, shelf B2")

    def test_six_parcels_fill_two_pages_of_three(self):
        self.assertEqual(split_pages([1, 2, 3, 4, 5, 6], 3), [[1, 2, 3], [4, 5, 6]])

    def test_the_tool_prints_every_label_of_a_full_page(self):
        sheet = ROOT / "out" / "week-31.txt"
        sheet.parent.mkdir(exist_ok=True)
        command = [sys.executable, "-B", "-m", "parcel_labels", "parcels/week-31.csv", "--size", "7"]
        with sheet.open("w", encoding="utf-8") as stream:
            subprocess.run(command, cwd=ROOT, stdout=stream, check=True)
        self.assertEqual(len(sheet.read_text(encoding="utf-8").splitlines()), 8)


if __name__ == "__main__":
    unittest.main()
