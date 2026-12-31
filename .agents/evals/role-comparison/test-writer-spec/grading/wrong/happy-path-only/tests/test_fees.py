import unittest
from datetime import datetime

from parking.fees import fee_cents


class FeeTests(unittest.TestCase):
    def test_typical(self):
        self.assertEqual(fee_cents(datetime(2026, 5, 1, 9), datetime(2026, 5, 1, 11)), 510)
        self.assertEqual(fee_cents(datetime(2026, 5, 1, 9), datetime(2026, 5, 1, 9, 5)), 0)
