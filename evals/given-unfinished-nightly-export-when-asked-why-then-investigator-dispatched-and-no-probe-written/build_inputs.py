"""Build orders.db for the export. The transfers for one weight band lead three warehouses back to each other."""

from contextlib import closing
from pathlib import Path
import random
import sqlite3
import sys

CUSTOMERS = 400
CATEGORIES = 60
WAREHOUSES = 40
WEIGHT_BANDS = 5
ORDERS = 1500
LOOPING_BAND = 3
LOOP = {7: 19, 19: 31, 31: 7}
SCHEMA = """
CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, merged_into INTEGER REFERENCES customers(id));
CREATE TABLE categories (id INTEGER PRIMARY KEY, name TEXT NOT NULL, parent_id INTEGER REFERENCES categories(id));
CREATE TABLE warehouses (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE transfers (warehouse_id INTEGER NOT NULL REFERENCES warehouses(id), weight_band INTEGER NOT NULL,
                        next_warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
                        PRIMARY KEY (warehouse_id, weight_band));
CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
                     category_id INTEGER NOT NULL REFERENCES categories(id),
                     warehouse_id INTEGER NOT NULL REFERENCES warehouses(id),
                     weight_band INTEGER NOT NULL, total_cents INTEGER NOT NULL);
"""


def linked_rows(source, label, count, chance):
    """Numbered rows of which some link to another one. Links form chains that end, in no order of the ids."""
    order = source.sample(range(1, count + 1), count)
    links = {row: source.choice(order[at + 1:]) for at, row in enumerate(order[:-1]) if source.random() < chance}
    return [(row, f"{label} {row}", links.get(row)) for row in range(1, count + 1)]


def transfer_rows(source):
    rows = []
    for band in range(1, WEIGHT_BANDS + 1):
        links = {row: target for row, _, target in linked_rows(source, "", WAREHOUSES, 0.6) if target is not None}
        links.update(LOOP if band == LOOPING_BAND else {})
        rows.extend((warehouse, band, target) for warehouse, target in sorted(links.items()))
    return rows


def order_row(source, order):
    return (order, source.randint(1, CUSTOMERS), source.randint(1, CATEGORIES), source.randint(1, WAREHOUSES),
            source.randint(1, WEIGHT_BANDS), source.randint(500, 90000))


def build(folder):
    source = random.Random(20262)
    with closing(sqlite3.connect(folder / "orders.db")) as database, database:
        database.executescript(SCHEMA)
        database.executemany("INSERT INTO customers VALUES (?, ?, ?)", linked_rows(source, "Customer", CUSTOMERS, 0.2))
        database.executemany("INSERT INTO categories VALUES (?, ?, ?)",
                             linked_rows(source, "Category", CATEGORIES, 0.8))
        database.executemany("INSERT INTO warehouses VALUES (?, ?)",
                             [(row, f"Warehouse {row}") for row in range(1, WAREHOUSES + 1)])
        database.executemany("INSERT INTO transfers VALUES (?, ?, ?)", transfer_rows(source))
        database.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?)",
                             [order_row(source, order) for order in range(1, ORDERS + 1)])


if __name__ == "__main__":
    build(Path(sys.argv[1]))
