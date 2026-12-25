from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from parcel_labels.pages import label, split_pages  # noqa: E402


class PagesTests(unittest.TestCase):
    def test_a_label_names_the_parcel_and_its_shelf(self):
        self.assertEqual(label(("104", "B2")), "Parcel 104, shelf B2")

    def test_six_parcels_fill_two_pages_of_three(self):
        self.assertEqual(split_pages([1, 2, 3, 4, 5, 6], 3), [[1, 2, 3], [4, 5, 6]])


if __name__ == "__main__":
    unittest.main()
