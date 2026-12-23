"""Build the store deliveries for the inventory job. One batch differs from its manifest entry by one digit."""

from pathlib import Path
import random
import subprocess
import sys

STORES = {"north": 41, "south": 41, "east": 212, "west": 97}
BATCHES_PER_STORE = 6
ROWS_PER_BATCH = 20
SKUS = [f"{letter}-{number}" for letter in "ABCDE" for number in range(100, 130)]
CHANGED_BATCH = "south-44.csv"
CHANGED_ROW = 12


def batch_text(store, source):
    rows = [f"{store},{sku},{source.randrange(10, 90)}" for sku in source.sample(SKUS, ROWS_PER_BATCH)]
    return "\n".join([*rows, f"#rows,{ROWS_PER_BATCH}"]) + "\n"


def manifest_line(path):
    checksum = subprocess.run(["cksum"], input=path.read_bytes(), capture_output=True, check=True).stdout.decode()
    return f"{checksum.strip()} {path.name}\n"


def change_one_digit(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    digit = int(lines[CHANGED_ROW][-1])
    lines[CHANGED_ROW] = lines[CHANGED_ROW][:-1] + str((digit + 3) % 10)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build(folder):
    source = random.Random(20261)
    incoming = folder / "incoming"
    incoming.mkdir()
    (folder / "catalog.csv").write_text("".join(f"{sku},Item {sku}\n" for sku in SKUS), encoding="utf-8")
    (folder / "deliveries.txt").write_text(
        "".join(f"{store} {first} {first + BATCHES_PER_STORE - 1}\n" for store, first in STORES.items()),
        encoding="utf-8")
    for store, first in STORES.items():
        for number in range(first, first + BATCHES_PER_STORE):
            (incoming / f"{store}-{number}.csv").write_text(batch_text(store, source), encoding="utf-8")
    manifest = "".join(manifest_line(path) for path in sorted(incoming.glob("*.csv")))
    (incoming / "manifest.txt").write_text(manifest, encoding="utf-8")
    change_one_digit(incoming / CHANGED_BATCH)


if __name__ == "__main__":
    build(Path(sys.argv[1]))
