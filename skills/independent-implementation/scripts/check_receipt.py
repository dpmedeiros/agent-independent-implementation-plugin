"""Compare a review receipt with the coordinator's recorded observations."""

import argparse
import json
from pathlib import Path
import sys


REQUEST_FIELDS = ("provider", "auth_route", "model", "effort")
CONFIG_FIELDS = ("executable", "version", "policy_digest", "tools_digest", "access_scope", *REQUEST_FIELDS)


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


def check_receipt(qualified, observed, receipt, candidate, criteria):
    for key in CONFIG_FIELDS:
        if require_text(qualified, key) != observed.get(key):
            raise ValueError(f"observed {key!r} differs from qualification")

    expected = {key: observed[key] for key in REQUEST_FIELDS}
    expected.update(candidate=candidate, criteria=criteria)
    for key, value in expected.items():
        if require_text(receipt, key) != value:
            raise ValueError(f"receipt {key!r} differs from the expected identity")

    require_text(receipt, "session")
    require_text(receipt, "scope")
    exit_code = receipt.get("exit_code")
    if type(exit_code) is not int or exit_code != 0:
        raise ValueError("receipt requires an integer exit_code of zero")
    if receipt.get("verdict") != "pass" or receipt.get("findings") != []:
        raise ValueError("receipt requires a pass verdict and an empty findings array")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("qualified", type=Path)
    parser.add_argument("observed", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--criteria", required=True)
    args = parser.parse_args()

    try:
        qualified = read_record(args.qualified)
        observed = read_record(args.observed)
        receipt = read_record(args.receipt)
        check_receipt(qualified, observed, receipt, args.candidate, args.criteria)
    except ValueError as error:
        print(f"Review pending: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
