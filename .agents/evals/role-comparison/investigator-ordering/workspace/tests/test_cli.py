import unittest

from billing.cli import invoice


class InvoiceTests(unittest.TestCase):
    def test_voucher_before_tax(self):
        order = {"lines": [{"cents": 1000, "quantity": 2}], "voucher_cents": 500, "tax_rate": 0.1}
        self.assertEqual(invoice(order), "TOTAL 1650")
