from pathlib import Path

from ledger.export import export_entries


def nightly(store, outbox, day):
    """Export everything into the outbox. A separate job uploads whatever *.csv files appear there."""
    return export_entries(store, Path(outbox) / f"ledger-{day}.csv")
