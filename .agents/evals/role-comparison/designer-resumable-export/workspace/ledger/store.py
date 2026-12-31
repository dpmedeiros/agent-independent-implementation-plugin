class EntryStore:
    """Read access to ledger entries. The production store pages over an HTTP API."""

    def __init__(self, entries=()):
        self._entries = {e["id"]: e for e in entries}

    def add(self, entry):
        self._entries[entry["id"]] = entry

    def void(self, entry_id):
        """Voided entries disappear from later pages."""
        self._entries.pop(entry_id, None)

    def page(self, after_id=0, limit=500):
        """Up to limit entries with id greater than after_id, ordered by id. Ids only grow."""
        ids = sorted(i for i in self._entries if i > after_id)
        return [self._entries[i] for i in ids[:limit]]
