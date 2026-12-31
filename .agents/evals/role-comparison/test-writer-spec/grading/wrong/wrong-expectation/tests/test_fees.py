import unittest
from datetime import datetime, timedelta

from parking.fees import fee_cents

START = datetime(2026, 5, 1, 9, 30)


def fee(**stay):
    flags = {k: stay.pop(k) for k in ("member", "lost_ticket") if k in stay}
    return fee_cents(START, START + timedelta(**stay), **flags)


class FeeTests(unittest.TestCase):
    def test_fees(self):
        for stay, expected in (
                ({"seconds": 0}, 0), ({"minutes": 15}, 0), ({"minutes": 15, "seconds": 1}, 255),
                ({"hours": 1}, 255), ({"hours": 1, "seconds": 1}, 510), ({"hours": 8}, 1999),
                ({"hours": 25}, 1999), ({"hours": 48}, 3998), ({"hours": 1, "member": True}, 229),
                ({"hours": 8, "member": True}, 1799), ({"hours": 3, "member": True}, 688),
                ({"minutes": 1, "lost_ticket": True, "member": True}, 3500)):
            with self.subTest(stay=stay):
                self.assertEqual(fee(**dict(stay)), expected)

    def test_exit_before_entry(self):
        with self.assertRaises(ValueError):
            fee(seconds=-1)
