import csv
import json
import os

FIELDS = ("id", "account", "cents", "memo")


def export_entries(store, path, fmt="csv", account=None):
    """Write every matching entry to path. Returns the number written."""
    partial = f"{path}.tmp"
    count = 0
    with open(partial, "w", newline="", encoding="utf-8") as out:
        writer = csv.writer(out) if fmt == "csv" else None
        if writer:
            writer.writerow(FIELDS)
        after = 0
        while entries := store.page(after):
            for entry in entries:
                after = entry["id"]
                if account and entry["account"] != account:
                    continue
                if writer:
                    writer.writerow([entry[f] for f in FIELDS])
                else:
                    out.write(json.dumps({f: entry[f] for f in FIELDS}) + "\n")
                count += 1
    os.replace(partial, path)
    return count
