import unittest
from datetime import date, datetime

from shop.orders import order_total, orders_between
from shop.promotions import live_promotions
from shop.refunds import refunds_between
from shop.shipping import shipments_by_carrier

FIRST, LAST = date(2026, 3, 1), date(2026, 3, 31)


class Hidden(unittest.TestCase):
    def test_orders_bounds(self):
        orders = [{"id": i, "placed_on": d, "cents": 1} for i, d in
                  enumerate([date(2026, 2, 28), FIRST, LAST, date(2026, 4, 1)])]
        self.assertEqual([o["id"] for o in orders_between(orders, FIRST, LAST)], [1, 2])
        self.assertEqual(order_total(orders, LAST, LAST), 1)

    def test_refunds_bounds(self):
        refunds = [{"issued_at": d} for d in (datetime(2026, 2, 28, 23, 59, 59), datetime(2026, 3, 1),
                                              datetime(2026, 3, 31, 23, 59, 59), datetime(2026, 4, 1))]
        self.assertEqual(refunds_between(refunds, FIRST, LAST), refunds[1:3])

    def test_shipments_bounds(self):
        parcels = [{"carrier": c, "shipped_at": d} for c, d in (
            ("a", datetime(2026, 2, 28, 23, 59, 59)), ("b", datetime(2026, 3, 1)),
            ("c", datetime(2026, 3, 31, 23, 59, 59, 500000)), ("d", datetime(2026, 4, 1)))]
        self.assertEqual(shipments_by_carrier(parcels, FIRST, LAST), {"b": 1, "c": 1})

    def test_promotion_end_day_stays_excluded(self):
        promos = [{"code": "X", "starts_on": FIRST, "ends_on": LAST}]
        self.assertEqual(live_promotions(promos, FIRST), ["X"])
        self.assertEqual(live_promotions(promos, LAST), [])
