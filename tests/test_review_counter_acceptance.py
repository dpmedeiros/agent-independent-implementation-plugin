"""Exercise review handoffs through the public CLI, with a fresh process for every step."""

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


COUNTER = Path(__file__).resolve().parents[1] / "skills/independent-implementation/scripts/review_counter.py"


class ReviewCounterAcceptance(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.database = self.root / "reviews.db"

    def invoke(self, *command, work="pr95", kind="implementation"):
        return subprocess.run(
            [sys.executable, "-B", COUNTER, "--db", self.database, "--work", work, "--type", kind, *command],
            capture_output=True, text=True, timeout=15, cwd=self.root,
        )

    def succeed(self, *command, **scope):
        result = self.invoke(*command, **scope)
        self.assertEqual(result.returncode, 0, result)
        return json.loads(result.stdout)

    def refuse(self, *command, **scope):
        result = self.invoke(*command, **scope)
        self.assertGreater(result.returncode, 0, result)

    def check_status(self, used, remaining, next_round, request=None, session=None, **scope):
        status = self.succeed("status", **scope)
        self.assertEqual((status["used"], status["remaining"], status["next"]), (used, remaining, next_round))
        active = status["active"]
        if request is None:
            self.assertIsNone(active)
        else:
            self.assertEqual(active["request"], request)
            self.assertEqual(active["session"], session)
            self.assertEqual(active["state"], "reserved" if session is None else "running")

    def race(self, *commands):
        barrier = threading.Barrier(len(commands), timeout=10)

        def compete(command):
            barrier.wait()
            return self.invoke(*command)

        with ThreadPoolExecutor(max_workers=len(commands)) as pool:
            results = list(pool.map(compete, commands))
        winners = [cmd for cmd, result in zip(commands, results) if result.returncode == 0]
        self.assertEqual(len(winners), 1, results)
        self.assertTrue(all(result.returncode >= 0 for result in results), results)
        return winners[0]

    def test_only_one_coordinator_can_dispatch_even_with_matching_request_ids(self):
        self.succeed("init")
        _, winner = self.race(("reserve", "a"), ("reserve", "b"), ("reserve", "a"), ("reserve", "b"))
        self.check_status(0, 5, "blocked", winner)
        self.refuse("reserve", winner)
        _, _, session = self.race(("start", winner, "one"), ("start", winner, "two"))
        self.check_status(1, 4, "blocked", winner, session)

    def test_interruption_before_start_confirmation_holds_until_reconciled(self):
        self.succeed("init")
        self.succeed("reserve", "unknown")
        # The previous coordinator disappeared without recording the dispatch outcome.
        self.invoke("init")
        self.refuse("reserve", "replacement")
        self.refuse("cancel", "replacement")
        self.refuse("start", "replacement", "late")
        self.check_status(0, 5, "blocked", "unknown")
        # External evidence now establishes that the request never started.
        self.succeed("cancel", "unknown")
        self.check_status(0, 5, "regular")
        self.succeed("reserve", "replacement")
        self.refuse("start", "unknown", "late")
        self.check_status(0, 5, "blocked", "replacement")

    def test_recovery_from_late_receipts_preserves_active_review_and_limit(self):
        self.succeed("init", "--regular", "1", "--extra", "1")
        self.succeed("reserve", "first")
        self.succeed("start", "first", "one")
        # A retry may acknowledge the same start or refuse it. Neither can charge twice.
        self.invoke("start", "first", "one")
        self.refuse("finish", "first", "wrong")
        self.refuse("cancel", "first")
        self.refuse("reserve", "second")
        self.check_status(1, 1, "blocked", "first", "one")
        self.succeed("finish", "first", "one")
        self.invoke("init", "--regular", "3", "--extra", "2")
        self.check_status(1, 1, "focused")
        self.refuse("reserve", "first")
        self.succeed("reserve", "second")
        self.refuse("start", "second", "one")
        self.check_status(1, 1, "blocked", "second")
        self.succeed("start", "second", "two")
        self.invoke("finish", "first", "one")
        self.check_status(2, 0, "blocked", "second", "two")
        self.succeed("finish", "second", "two")
        self.refuse("reserve", "third")
        self.check_status(2, 0, "stop")

    def test_missing_handoff_database_cannot_grant_or_recreate_history(self):
        self.succeed("init")
        self.succeed("reserve", "pending")
        saved = self.database.rename(self.root / "saved.db")
        self.refuse("status")
        self.refuse("reserve", "replacement")
        self.assertFalse(self.database.exists())
        saved.rename(self.database)
        self.check_status(0, 5, "blocked", "pending")

    def test_work_and_review_type_have_independent_allowances_and_ownership(self):
        self.succeed("init")
        self.succeed("reserve", "first")
        self.succeed("init", kind="security")
        self.succeed("reserve", "security", kind="security")
        self.succeed("init", work="pr96")
        self.succeed("reserve", "other", work="pr96")
        self.succeed("start", "other", "one", work="pr96")
        self.check_status(0, 5, "blocked", "first")
        self.check_status(0, 8, "blocked", "security", kind="security")
        self.check_status(1, 4, "blocked", "other", "one", work="pr96")

    def test_ids_cannot_select_a_storage_path(self):
        outside = self.root / "outside"
        outside.mkdir()
        sentinel = outside / "preserve"
        sentinel.write_bytes(b"unchanged")
        identity = sentinel.stat()
        self.succeed("init")
        self.invoke("init", work=str(sentinel))
        request = str(outside / "request")
        if self.invoke("reserve", request).returncode != 0:
            request = "ordinary"
            self.succeed("reserve", request)
        self.invoke("start", request, str(sentinel))
        self.assertEqual(list(outside.iterdir()), [sentinel])
        self.assertEqual(sentinel.stat().st_ino, identity.st_ino)
        self.assertEqual(sentinel.read_bytes(), b"unchanged")
