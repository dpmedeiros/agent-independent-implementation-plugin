import argparse

from ledger.export import export_entries


def main(store, argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("path")
    parser.add_argument("--format", choices=("csv", "jsonl"), default="csv")
    parser.add_argument("--account")
    options = parser.parse_args(argv)
    count = export_entries(store, options.path, options.format, options.account)
    print(f"{count} entries written to {options.path}")
