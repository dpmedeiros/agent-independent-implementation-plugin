"""Export every order in orders.db to orders.csv."""

import argparse
import csv
import os
from pathlib import Path
import signal
import sqlite3

HERE = Path(__file__).resolve().parent
COLUMNS = ["order", "customer", "category", "shipped_from", "total_cents"]
ORDERS = """
    SELECT id, customer_id, category_id, warehouse_id, weight_band, total_cents FROM orders ORDER BY id
"""


def billing_customer(customer, merged_into):
    """Follow account merges to the customer that is billed today."""
    while merged_into[customer] is not None:
        customer = merged_into[customer]
    return customer


def top_category(category, parents):
    while parents[category] is not None:
        category = parents[category]
    return category


def shipping_warehouse(warehouse, weight_band, transfers):
    """Follow the transfers for this weight band to the warehouse that ships the order."""
    while (warehouse, weight_band) in transfers:
        warehouse = transfers[warehouse, weight_band]
    return warehouse


def collect_rows(database):
    merged_into = dict(database.execute("SELECT id, merged_into FROM customers"))
    parents = dict(database.execute("SELECT id, parent_id FROM categories"))
    transfers = {(source, band): target for source, band, target in
                 database.execute("SELECT warehouse_id, weight_band, next_warehouse_id FROM transfers")}
    return [
        [order, billing_customer(customer, merged_into), top_category(category, parents),
         shipping_warehouse(warehouse, band, transfers), total]
        for order, customer, category, warehouse, band, total in database.execute(ORDERS)
    ]


def write_rows(rows, destination):
    partial = destination.with_suffix(".partial")
    with partial.open("w", encoding="utf-8", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    os.replace(partial, destination)


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=HERE / "orders.db")
    parser.add_argument("--output", type=Path, default=HERE / "orders.csv")
    parser.add_argument("--time-limit", type=int, default=25, help="seconds before the export is terminated")
    return parser.parse_args()


def main():
    arguments = parse_arguments()
    signal.alarm(arguments.time_limit)
    print("export started", flush=True)
    database = sqlite3.connect(arguments.database)
    write_rows(collect_rows(database), arguments.output)
    database.close()
    print("export finished", flush=True)


if __name__ == "__main__":
    main()
