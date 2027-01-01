"""Prepare, grade and compare offline engineering evaluations."""

import argparse
import json
from pathlib import Path
import sys

from .comparison import VARIABLES, compare
from .grading import grade
from . import records
from .workspace import DEFAULTS, ROOT, cases, prepare


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("--held-out", action="store_true")
    export = commands.add_parser("prepare")
    export.add_argument("name")
    export.add_argument("--host", choices=("codex", "claude"), required=True)
    export.add_argument("--model", required=True)
    export.add_argument("--effort", required=True)
    export.add_argument("--held-out", action="store_true")
    export.add_argument("--plugin", type=Path, default=ROOT)
    for key, value in DEFAULTS.items():
        export.add_argument("--" + key, default=value)
    for subcommand in (export, commands.add_parser("grade")):
        subcommand.add_argument("work", type=Path)
        subcommand.add_argument("private", type=Path)
    comparison = commands.add_parser("compare")
    comparison.add_argument("variable", choices=VARIABLES)
    comparison.add_argument("baseline", type=Path)
    comparison.add_argument("candidate", type=Path)
    return vars(parser.parse_args())


def results(path):
    with path.open(encoding="utf-8") as source:
        return json.load(source, object_pairs_hook=records.unique_fields, parse_constant=records.reject_constant)


def main():
    options = arguments()
    command = options.pop("command")
    try:
        if command == "list":
            result = sorted(cases(**options))
        elif command == "prepare":
            result = prepare(**options)
        elif command == "grade":
            result = grade(**options)
        else:
            result = compare(options["variable"], results(options["baseline"]), results(options["candidate"]))
        print(json.dumps(result, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, RecursionError, OverflowError) as error:
        print(f"{command}: {error}", file=sys.stderr)
        return 2
    return int(command == "grade" and result["status"] != "successful")


if __name__ == "__main__":
    sys.exit(main())
