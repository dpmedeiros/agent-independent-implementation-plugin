"""Exercise the review counter across coordinator restarts through its public command."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest


COUNTER = Path(__file__).resolve().parents[1] / "skills/independent-implementation/scripts/review_counter.py"


class ReviewCounterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "reviews.db"

    def invoke(self, *args, work="change", kind="implementation", db=None):
        return subprocess.run(
            [sys.executable, "-B", COUNTER, "--db", self.db if db is None else db,
             "--work", work, "--type", kind, *args],
            cwd=self.db.parent, capture_output=True, text=True, timeout=10,
        )

    def command(self, *args, **scope):
        result = self.invoke(*args, **scope)
        self.assertEqual(result.returncode, 0, (result.args, result.stderr, result.stdout))
        return json.loads(result.stdout)

    def refuse(self, *args, **scope):
        result = self.invoke(*args, **scope)
        self.assertGreater(result.returncode, 0, (result.args, result.stdout))
        self.assertNotIn("Traceback", result.stderr)

    def assert_state(self, report, used, remaining, next_round, active=None):
        self.assertEqual(report["used"], used, report)
        self.assertEqual(report["remaining"], remaining, report)
        self.assertEqual(report["next"], next_round, report)
        if active is None:
            self.assertIsNone(report["active"], report)
        else:
            current = report["active"]
            self.assertEqual((current["request"], current["session"], current["state"]), active, report)

    def reserve_and_check_grant(self, request, expected, authorization=None, **scope):
        options = () if authorization is None else ("--authorization", authorization, "--scope", expected)
        reservation = self.command("reserve", request, *options, **scope)
        self.assertEqual(reservation["grant"], expected)
        status = self.command("status", **scope)
        self.assertNotIn("grant", status)
        for report in (reservation, status):
            self.assertEqual(report["active"]["request"], request)
            self.assertEqual(report["active"]["grant"], expected)
            self.assertEqual(report["active"]["authorization"], authorization)

    def check_allowances(self, scope, options, expected):
        report = self.command("init", *options, **scope)
        for used, mode in enumerate(expected):
            self.assert_state(report, used, len(expected) - used, mode)
            request, session = f"request-{used}", f"session-{used}"
            self.reserve_and_check_grant(request, mode, **scope)
            self.command("start", request, session, **scope)
            report = self.command("finish", request, session, **scope)

        self.assert_state(report, len(expected), 0, "stop")
        self.refuse("reserve", "overflow", **scope)
        self.assert_state(self.command("status", **scope), len(expected), 0, "stop")

    def test_each_type_switches_to_focused_then_stops_at_its_default_limit(self):
        for kind in ("design", "implementation", "integration", "security"):
            with self.subTest(kind=kind):
                self.check_allowances({"kind": kind}, (), ["regular", "focused"])

    def test_overrides_keep_unspecified_allowances_and_respect_each_ceiling(self):
        cases = [
            (("--regular", "0"), ["focused"]),
            (("--extra", "0"), ["regular"]),
            (("--regular", "3"), ["regular"] * 3 + ["focused"]),
            (("--extra", "2"), ["regular", "focused", "focused"]),
            (("--total", "0"), []),
            (("--total", "1"), ["regular"]),
            (("--regular", "3", "--total", "2"), ["regular", "regular"]),
            (("--regular", "3", "--extra", "2", "--total", "4"), ["regular"] * 3 + ["focused"]),
            (("--regular", "1", "--extra", "1", "--total", "9"), ["regular", "focused"]),
        ]
        for index, (options, expected) in enumerate(cases):
            with self.subTest(options=options):
                self.check_allowances({"work": f"change-{index}"}, options, expected)

    def test_unconfirmed_dispatch_blocks_handoff_until_cancelled_and_cannot_be_replayed(self):
        self.command("init", "--total", "1")
        reserved = ("first", None, "reserved")
        self.assert_state(self.command("reserve", "first"), 0, 1, "blocked", reserved)
        self.assert_state(self.command("status"), 0, 1, "blocked", reserved)
        self.refuse("reserve", "first")
        self.refuse("reserve", "replacement")
        self.refuse("cancel", "other")
        self.refuse("start", "other", "session")
        self.refuse("finish", "first", "session")
        self.assert_state(self.command("status"), 0, 1, "blocked", reserved)

        self.assert_state(self.command("cancel", "first"), 0, 1, "regular")
        self.refuse("reserve", "first")
        self.refuse("start", "first", "session")
        self.command("reserve", "replacement")
        self.assert_state(self.command("status"), 0, 1, "blocked", ("replacement", None, "reserved"))

    def test_interrupted_reviewer_stays_counted_and_only_its_matching_finish_unblocks_dispatch(self):
        self.command("init", "--extra", "2")
        self.refuse("start", "first", "session")
        self.command("reserve", "first")
        running = ("first", "session", "running")
        self.assert_state(self.command("start", "first", "session"), 1, 2, "blocked", running)
        self.assert_state(self.command("status"), 1, 2, "blocked", running)
        self.refuse("reserve", "second")
        self.refuse("cancel", "first")
        self.refuse("start", "first", "another")
        self.refuse("finish", "first", "another")
        self.refuse("finish", "second", "session")
        # Duplicate receipts may be refused or acknowledged without changing the count.
        self.invoke("start", "first", "session")
        self.assert_state(self.command("status"), 1, 2, "blocked", running)
        self.assert_state(self.command("finish", "first", "session"), 1, 2, "focused")
        self.refuse("reserve", "first")
        self.command("reserve", "second")
        self.refuse("start", "second", "session")
        self.command("start", "second", "another")
        self.invoke("finish", "first", "session")
        self.assert_state(self.command("status"), 2, 1, "blocked", ("second", "another", "running"))

    def test_reinitialization_cannot_reset_usage_or_replace_limits(self):
        self.command("init", "--total", "1")
        self.command("reserve", "first")
        self.command("start", "first", "session")
        self.command("finish", "first", "session")
        self.invoke("init", "--total", "1")
        self.refuse("init", "--total", "2")
        self.assert_state(self.command("status"), 1, 0, "stop")
        self.refuse("reserve", "another")

    def test_competing_first_initializations_grant_exactly_one_dispatch(self):
        def coordinate(request, total):
            barrier.wait()
            initialized = self.invoke("init", "--total", total)
            if initialized.returncode:
                # A coordinator whose initialization was held must stop here.
                self.assertEqual(initialized.returncode, 1, initialized)
                self.assertNotIn("Traceback", initialized.stderr)
                return None
            return self.invoke("reserve", request)

        for totals in (("1", "1"), ("1", "2")):
            with self.subTest(totals=totals):
                self.db = self.db.with_name(f"first-{totals[1]}.db")
                barrier = threading.Barrier(2, timeout=10)
                with ThreadPoolExecutor(max_workers=2) as pool:
                    attempts = list(pool.map(coordinate, ("one", "two"), totals))
                if totals[0] != totals[1]:
                    self.assertEqual(attempts.count(None), 1, attempts)
                winners = [i for i, result in enumerate(attempts) if result is not None and result.returncode == 0]
                self.assertEqual(len(winners), 1, attempts)
                winner = winners[0]
                self.assertEqual(json.loads(attempts[winner].stdout)["grant"], "regular")
                active = (("one", "two")[winner], None, "reserved")
                self.assert_state(self.command("status"), 0, int(totals[winner]), "blocked", active)

    def test_active_dispatch_blocks_only_the_same_work_and_type(self):
        self.command("init")
        self.command("reserve", "first")
        for scope in ({"work": "change-2"}, {"kind": "security"}):
            with self.subTest(scope=scope):
                self.command("init", "--total", "1", **scope)
                self.command("reserve", "other", **scope)
                self.assert_state(self.command("status", **scope), 0, 1, "blocked", ("other", None, "reserved"))
        self.assert_state(self.command("status"), 0, 2, "blocked", ("first", None, "reserved"))

    def test_invalid_inputs_cannot_initialize_or_advance_a_counter(self):
        self.refuse("init", db="relative.db")
        self.refuse("init", work=" ")
        self.refuse("init", kind="unknown")
        for option in ("--regular", "--extra", "--total"):
            self.refuse("init", option, "-1")
            self.refuse("init", option, "1.5")
        self.refuse("reserve", "first")
        self.assert_state(self.command("init"), 0, 2, "regular")
        self.refuse("reserve", "")
        self.command("reserve", "first")
        self.refuse("start", "first", "")
        self.assert_state(self.command("status"), 0, 2, "blocked", ("first", None, "reserved"))

    def test_authorization_after_exhaustion_grants_one_round_and_never_restores_automatic_dispatch(self):
        self.command("init", "--total", "1")
        self.command("reserve", "automatic")
        self.command("start", "automatic", "one")
        self.assert_state(self.command("finish", "automatic", "one"), 1, 0, "stop")
        self.refuse("reserve", "missing-scope", "--authorization", "decision-1")
        self.refuse("reserve", "missing-reference", "--scope", "focused")
        self.refuse("reserve", "empty-reference", "--authorization", "", "--scope", "focused")
        self.refuse("reserve", "invalid-scope", "--authorization", "decision-1", "--scope", "all")
        self.assert_state(self.command("status"), 1, 0, "stop")

        self.reserve_and_check_grant("extra", "focused", "decision-1")
        self.refuse("reserve", "other", "--authorization", "decision-2", "--scope", "regular")
        self.assert_state(self.command("status"), 1, 0, "blocked", ("extra", None, "reserved"))
        self.command("start", "extra", "two")
        self.refuse("reserve", "other", "--authorization", "decision-2", "--scope", "regular")
        self.assert_state(self.command("status"), 2, 0, "blocked", ("extra", "two", "running"))
        self.assert_state(self.command("finish", "extra", "two"), 2, 0, "stop")

        self.refuse("reserve", "automatic-again")
        self.refuse("reserve", "replay", "--authorization", "decision-1", "--scope", "focused")
        self.refuse("reserve", "rescope", "--authorization", "decision-1", "--scope", "regular")
        self.reserve_and_check_grant("other", "regular", "decision-2")
        self.command("start", "other", "three")
        self.assert_state(self.command("finish", "other", "three"), 3, 0, "stop")

    def test_authorized_regular_review_uses_one_round_without_changing_subsequent_focused_scope(self):
        self.assert_state(self.command("init", "--regular", "0", "--extra", "2"), 0, 2, "focused")
        self.refuse("reserve", "unapproved", "--scope", "regular")
        self.reserve_and_check_grant("approved", "regular", "decision")
        self.command("start", "approved", "one")
        self.assert_state(self.command("finish", "approved", "one"), 1, 1, "focused")
        self.refuse("reserve", "replay", "--authorization", "decision", "--scope", "regular")
        self.reserve_and_check_grant("automatic", "focused")
        self.command("start", "automatic", "two")
        self.assert_state(self.command("finish", "automatic", "two"), 2, 0, "stop")

    def test_cancellation_releases_the_slot_but_consumes_the_authorization(self):
        self.command("init", "--total", "0")
        self.reserve_and_check_grant("first", "regular", "decision-1")
        self.assert_state(self.command("cancel", "first"), 0, 0, "stop")
        self.refuse("reserve", "second", "--authorization", "decision-1", "--scope", "regular")
        self.assert_state(self.command("status"), 0, 0, "stop")
        self.reserve_and_check_grant("second", "regular", "decision-2")
