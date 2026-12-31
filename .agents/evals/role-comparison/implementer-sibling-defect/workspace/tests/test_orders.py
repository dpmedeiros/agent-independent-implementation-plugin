import unittest
from datetime import date

from shop.orders import orders_between


class OrderReportTests(unittest.TestCase):
    def test_last_day_of_range_is_included(self):
        orders = [{"id": 1, "placed_on": date(2026, 3, 31), "cents": 500}]
        found = orders_between(orders, date(2026, 3, 1), date(2026, 3, 31))
        self.assertEqual([o["id"] for o in found], [1])
