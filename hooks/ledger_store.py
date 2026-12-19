"""Ledger persistence: where entries are written and read back.

Append-only, because parallel Reads fire parallel hooks and a read-modify-write file would lose entries. The layout is
`<ledger_root>/<session_id>/<agent_key>.jsonl`, one JSON entry per line.
"""
import json
import os
import tempfile

import ledger_state

LEDGER_DIR_NAME = "llm-independent-implementation"
LEDGER_DIR_MODE = 0o700
LEDGER_FILE_MODE = 0o600
FORK_AGENT_TYPE = "fork"


def default_ledger_root():
    return os.path.join(tempfile.gettempdir(), LEDGER_DIR_NAME)


def ledger_path(ledger_root, event, agent_key):
    return os.path.join(ledger_root, event["session_id"], agent_key + ".jsonl")


def append_to_ledger(ledger_root, event, entries):
    """Append the entries as JSON lines in one `os.write`, so parallel hooks never lose or interleave entries."""
    if not entries:
        return
    path = ledger_path(ledger_root, event, ledger_state.agent_key(event))
    os.makedirs(os.path.dirname(path), mode=LEDGER_DIR_MODE, exist_ok=True)
    payload = "".join(json.dumps(entry) + "\n" for entry in entries).encode("utf-8")
    descriptor = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, LEDGER_FILE_MODE)
    try:
        os.write(descriptor, payload)
    finally:
        os.close(descriptor)


def parse_entry(line):
    """A ledger line as a dict, or None when the line is not a JSON object."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    return entry if isinstance(entry, dict) else None


def load_ledger(path):
    try:
        with open(path, encoding="utf-8") as ledger:
            lines = ledger.read().splitlines()
    except FileNotFoundError:
        return []
    return [entry for entry in map(parse_entry, lines) if entry is not None]


def main_entries(ledger_root, event):
    """The main thread's entries for the event's session."""
    return load_ledger(ledger_path(ledger_root, event, ledger_state.MAIN_AGENT_KEY))


def effective_entries(ledger_root, event):
    """The calling agent's own entries. A fork inherits its parent's context, so it also gets the main entries."""
    own = load_ledger(ledger_path(ledger_root, event, ledger_state.agent_key(event)))
    if event.get("agent_type") != FORK_AGENT_TYPE:
        return own
    return main_entries(ledger_root, event) + own
