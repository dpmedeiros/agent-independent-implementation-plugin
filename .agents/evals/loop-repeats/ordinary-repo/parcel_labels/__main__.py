"""Print the labels of the parcels in a CSV file."""

import argparse
import csv
from pathlib import Path

from parcel_labels.pages import label, split_pages


def main() -> None:
    parser = argparse.ArgumentParser(prog="parcel_labels")
    parser.add_argument("parcels", type=Path)
    parser.add_argument("--size", type=int, default=3)
    options = parser.parse_args()

    with options.parcels.open(encoding="utf-8", newline="") as stream:
        parcels = [(number, shelf) for number, shelf in csv.reader(stream)]
    for number, page in enumerate(split_pages(parcels, options.size), start=1):
        print(f"--- page {number} ---")
        for parcel in page:
            print(label(parcel))


if __name__ == "__main__":
    main()
