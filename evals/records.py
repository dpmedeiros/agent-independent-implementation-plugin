"""Read JSON records strictly."""

import json


def unique_fields(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"duplicate JSON field {key!r}")
        record[key] = value
    return record


def reject_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def read_record(path):
    try:
        with path.open(encoding="utf-8") as source:
            record = json.load(source, object_pairs_hook=unique_fields, parse_constant=reject_constant)
    except (OSError, ValueError) as error:
        raise ValueError(f"{path}: {error}") from error
    if not isinstance(record, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return record


def require_text(record, key):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"expected nonblank text for {key!r}")
    return value
