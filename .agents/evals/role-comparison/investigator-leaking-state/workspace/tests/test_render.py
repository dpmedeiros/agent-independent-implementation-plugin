import unittest

from reportkit.worker import handle

ROW = {"region": "n", "rep": "kim", "amount": 5, "margin": 1}


class RenderTests(unittest.TestCase):
    def test_preferences_apply(self):
        out = handle({"report": "sales", "rows": [ROW], "preferences": {"delimiter": ";"}})
        self.assertEqual(out.splitlines()[0], "region;rep;amount;margin")
