import io
import unittest

from exporter import write_orders_csv

ORDERS = [
    {"id": 1, "customer": "Ada", "total_cents": 1250},
    {"id": 2, "customer": "Lin, Inc.", "total_cents": 905},
]


class WriteOrdersCsvTest(unittest.TestCase):
    def test_writes_a_header_then_one_row_per_order(self):
        stream = io.StringIO()

        write_orders_csv(ORDERS, stream)

        self.assertEqual('id,customer,total\n1,Ada,12.50\n2,"Lin, Inc.",9.05\n', stream.getvalue())


if __name__ == "__main__":
    unittest.main()
