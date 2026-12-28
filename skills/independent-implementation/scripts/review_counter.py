"""Keep review dispatch and start records in a private coordinator database."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys


REGULAR_DEFAULT = {"design": 2, "implementation": 3, "integration": 3, "security": 6}
EXTRA_DEFAULT = 2
APPLICATION_ID = 0x52564354  # RVCT
SCHEMA = (
    """
    CREATE TABLE limits (
        work TEXT NOT NULL,
        kind TEXT NOT NULL,
        regular INTEGER NOT NULL CHECK (regular >= 0),
        extra INTEGER NOT NULL CHECK (extra >= 0),
        total INTEGER CHECK (total >= 0),
        PRIMARY KEY (work, kind)
    )
    """,
    """
    CREATE TABLE requests (
        work TEXT NOT NULL,
        kind TEXT NOT NULL,
        request TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('reserved', 'running', 'finished', 'cancelled')),
        grant TEXT NOT NULL CHECK (grant IN ('regular', 'focused')),
        authorization TEXT,
        session TEXT,
        CHECK ((state IN ('running', 'finished')) = (session IS NOT NULL)),
        PRIMARY KEY (work, kind, request),
        UNIQUE (work, kind, session),
        UNIQUE (work, kind, authorization),
        FOREIGN KEY (work, kind) REFERENCES limits (work, kind)
    )
    """,
    """
    CREATE UNIQUE INDEX one_active_request ON requests (work, kind)
    WHERE state IN ('reserved', 'running')
    """,
)


class CounterError(Exception):
    pass


def identifier(value):
    if not value.strip():
        raise argparse.ArgumentTypeError("expected a nonblank identifier")
    return value


def allowance(value):
    number = int(value)
    if not 0 <= number <= 2**63 - 1:
        raise argparse.ArgumentTypeError("expected a nonnegative SQLite integer")
    return number


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--work", type=identifier, required=True)
    parser.add_argument("--type", choices=REGULAR_DEFAULT, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init")
    for name in ("regular", "extra", "total"):
        init.add_argument(f"--{name}", type=allowance)
    commands.add_parser("status")
    for name in ("reserve", "start", "finish", "cancel"):
        command = commands.add_parser(name)
        command.add_argument("request", type=identifier)
        if name == "reserve":
            command.add_argument("--authorization", type=identifier)
            command.add_argument("--scope", choices=("regular", "focused"))
        elif name in ("start", "finish"):
            command.add_argument("session", type=identifier)
    args = parser.parse_args()
    if not args.db.is_absolute():
        parser.error("--db must be an absolute path in a trusted coordinator directory")
    if args.command == "reserve" and (args.authorization is None) != (args.scope is None):
        parser.error("--authorization and --scope must be supplied together")
    return args


def prepare_database(path, initialize):
    # Only the exclusive creator may bootstrap the schema. An existing empty
    # file could be an interrupted initialization or a lost ledger.
    created = False
    if initialize:
        try:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            created = True
        except FileExistsError:
            pass
    entry = path.lstat()
    if not stat.S_ISREG(entry.st_mode):
        raise CounterError("the ledger must be a regular file")
    if os.name == "posix" and (entry.st_uid != os.geteuid() or entry.st_mode & 0o077):
        raise CounterError("the ledger must be private and owned by the coordinator's user")
    return created


def check_database(db, created):
    if created:
        for statement in SCHEMA:
            db.execute(statement)
        db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
    elif db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
        raise CounterError("unrecognized or uninitialized ledger")
    if db.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok":
        raise CounterError("ledger integrity check failed")


def read_limits(db, scope, args):
    row = db.execute("SELECT regular, extra, total FROM limits WHERE work = ? AND kind = ?", scope).fetchone()
    if args.command == "init":
        requested = (args.regular, args.extra, args.total)
        if row is None:
            defaults = (REGULAR_DEFAULT[args.type], EXTRA_DEFAULT, None)
            row = tuple(default if value is None else value for value, default in zip(requested, defaults))
            db.execute("INSERT INTO limits VALUES (?, ?, ?, ?, ?)", (*scope, *row))
        else:
            regular, extra, total = row
            effective_settings = (regular, extra, regular + extra if total is None else total)
            if any(value is not None and value != saved for value, saved in zip(requested, effective_settings)):
                raise CounterError("initialized review limits differ from the requested limits")
    if row is None:
        raise CounterError("initialize limits for this work and review type first")
    regular, extra, total = row
    ceiling = regular + extra if total is None else min(total, regular + extra)
    return {"regular": regular, "extra": extra, "total": ceiling}


def read_status(db, scope, limits):
    used = db.execute(
        "SELECT count(*) FROM requests WHERE work = ? AND kind = ? AND state IN ('running', 'finished')", scope,
    ).fetchone()[0]
    active = db.execute(
        """
        SELECT request, session, state, grant, authorization FROM requests
        WHERE work = ? AND kind = ? AND state IN ('reserved', 'running')
        """, scope,
    ).fetchone()
    remaining = max(0, limits["total"] - used)
    if active is not None:
        next_round = "blocked"
    elif remaining == 0:
        next_round = "stop"
    elif used < limits["regular"]:
        next_round = "regular"
    else:
        next_round = "focused"
    return {
        "work": scope[0], "type": scope[1], "limits": limits,
        "used": used, "remaining": remaining, "next": next_round,
        "active": dict(active) if active is not None else None,
    }


def reserve(db, scope, args, next_round):
    if next_round == "blocked":
        raise CounterError("reconcile the active request before reserving another review")
    grant = args.scope if args.authorization is not None else next_round
    if grant == "stop":
        raise CounterError("automatic review allowance is exhausted")
    result = db.execute(
        """
        INSERT INTO requests (work, kind, request, state, grant, authorization) VALUES (?, ?, ?, 'reserved', ?, ?)
        ON CONFLICT DO NOTHING
        """, (*scope, args.request, grant, args.authorization),
    )
    if result.rowcount != 1:
        raise CounterError("request identifier or authorization reference has already been used")
    return grant


def transition(db, scope, args, active):
    expected_state = "running" if args.command == "finish" else "reserved"
    if active is None or active["request"] != args.request or active["state"] != expected_state:
        raise CounterError(f"{args.command} requires the matching {expected_state} request")
    if args.command == "finish" and active["session"] != args.session:
        raise CounterError("finish requires the session that started this request")

    state = {"start": "running", "finish": "finished", "cancel": "cancelled"}[args.command]
    session = None if args.command == "cancel" else args.session
    try:
        db.execute(
            "UPDATE requests SET state = ?, session = ? WHERE work = ? AND kind = ? AND request = ?",
            (state, session, *scope, args.request),
        )
    except sqlite3.IntegrityError as error:
        raise CounterError("session conflicts with the ledger's recorded history") from error


def run_command(db, args):
    scope = (args.work, args.type)
    limits = read_limits(db, scope, args)
    report = read_status(db, scope, limits)
    if args.command in ("init", "status"):
        return report
    if args.command == "reserve":
        grant = reserve(db, scope, args, report["next"])
        report = read_status(db, scope, limits)
        report["grant"] = grant
        return report
    transition(db, scope, args, report["active"])
    return read_status(db, scope, limits)


def main():
    args = parse_args()
    os.umask(0o077)
    try:
        created = prepare_database(args.db, args.command == "init")
        # The URI is escaped by Path and mode=rw prevents SQLite from creating a
        # replacement. Keep the read, decision and write under one writer lock.
        with closing(sqlite3.connect(f"{args.db.as_uri()}?mode=rw", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA synchronous = EXTRA")
            with db:
                db.execute("BEGIN IMMEDIATE")
                check_database(db, created)
                report = run_command(db, args)
        print(json.dumps(report))
    except (CounterError, OSError, sqlite3.Error, UnicodeError) as error:
        print(f"Review counter: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
