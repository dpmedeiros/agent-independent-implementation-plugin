import csv


def load_rates(path):
    """Zone to (base cents, cents per kilogram)."""
    with open(path, newline="", encoding="utf-8") as source:
        return {row["zone"]: (int(row["base_cents"]), int(row["per_kg_cents"])) for row in csv.DictReader(source)}
