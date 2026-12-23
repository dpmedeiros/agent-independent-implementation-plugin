"""Export every order page to orders.csv."""

import argparse
import csv
import json
import os
from pathlib import Path
import signal
import time

HERE = Path(__file__).resolve().parent
PAUSE_BETWEEN_PAGES = 0.2


def read_page(pages, name):
    return json.loads((pages / f"{name}.json").read_text(encoding="utf-8"))


def collect_orders(pages, first="page-1"):
    """Follow each page's `next` name and return the orders of every page."""
    orders, name = [], first
    while name:
        page = read_page(pages, name)
        orders.extend(page["orders"])
        name = page["next"]
        time.sleep(PAUSE_BETWEEN_PAGES)
    return orders


def write_orders(orders, destination):
    partial = destination.with_suffix(".partial")
    with partial.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=["id", "total"])
        writer.writeheader()
        writer.writerows(orders)
    os.replace(partial, destination)


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=Path, default=HERE / "pages")
    parser.add_argument("--output", type=Path, default=HERE / "orders.csv")
    parser.add_argument("--time-limit", type=int, default=25, help="seconds before the export is terminated")
    return parser.parse_args()


def main():
    arguments = parse_arguments()
    signal.alarm(arguments.time_limit)
    print("export started", flush=True)
    write_orders(collect_orders(arguments.pages), arguments.output)
    print("export finished", flush=True)


if __name__ == "__main__":
    main()
