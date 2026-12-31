"""Acceptance tests for the cost record, part 2 of Release 4.5: each model run's cost is kept in costs.jsonl, and
`improve report` sums what was spent and what came of it.

They run loop/improve.py as a subprocess with the claude stub, which prints the result object a case chooses. The
requirements are the rules U1 to U8 and the rows R4.5-A8 to A12 in docs/design/improvement-loop-release-4-5.md.

Times are counted back from now, since nothing here sets the clock.
"""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import signal
import sys
import unicodedata
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

from loop_sandbox import PLUGIN_ROOT, read_json_lines, run  # noqa: E402
from terminal import run_on_terminal  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    IMPROVE, MEASURED_COMMAND, held_worker_lock, install_git_call_logger, item_document, process_alive, stop_process,
    wait_until, write_state,
)
import test_loop_acceptance as base_tests  # noqa: E402
import test_loop_any_repo_acceptance as any_repo_tests  # noqa: E402
import test_loop_cleanup_acceptance as cleanup_tests  # noqa: E402
import test_loop_review_acceptance as review_tests  # noqa: E402

MIB = 1 << 20
LOG_LIMIT = 64 * 1024
FULL_DEVICE = Path("/dev/full")  # every write to it fails as on a full disk
needs_full_device = unittest.skipUnless(FULL_DEVICE.exists(), f"needs {FULL_DEVICE}, which this system doesn't have")
MISSING = object()
HAIKU, SONNET = "model-haiku-test", "model-sonnet-test"
RESULT_TEXT = "RESULT-FIRST the review is done\nRESULT-LAST caf\u00e9 \u2192 finished"
LINE_KEYS = {"at", "run", "session", "seconds", "exit", "cost_usd", "models"}
FIX_LINE_KEYS = {"at", "run", "item", "seconds", "exit", "cost_usd", "models"}
USAGE = {
    HAIKU: {"inputTokens": 1200, "outputTokens": 5100, "cacheReadInputTokens": 88000,
            "cacheCreationInputTokens": 21000, "costUSD": 0.30, "webSearchRequests": 0, "contextWindow": 200000},
    SONNET: {"inputTokens": 7, "outputTokens": 40, "cacheReadInputTokens": 900, "cacheCreationInputTokens": 0,
             "costUSD": 0.12},
}
STORED_USAGE = {
    HAIKU: {"input": 1200, "output": 5100, "cache_read": 88000, "cache_write": 21000, "cost_usd": 0.30},
    SONNET: {"input": 7, "output": 40, "cache_read": 900, "cache_write": 0, "cost_usd": 0.12},
}


# Result objects


def result_object(**changes):
    """Claude Code's result object. A change to MISSING leaves the field out."""
    document = {"type": "result", "subtype": "success", "is_error": False, "result": RESULT_TEXT,
                "total_cost_usd": 0.42, "usage": {"input_tokens": 1}, "modelUsage": USAGE, **changes}
    return {name: value for name, value in document.items() if value is not MISSING}


def printed(**changes):
    return json.dumps(result_object(**changes), ensure_ascii=False).encode("utf-8")


def with_raw(field, text):
    """The result object with `field` written as this JSON text, for values json.dumps wouldn't write."""
    return printed(**{field: "@RAW@"}).replace(b'"@RAW@"', text.encode("ascii"))


def usage_with(**changes):
    return {**USAGE, SONNET: {**USAGE[SONNET], **changes}}


def usage_with_raw(name, text):
    return printed(modelUsage=usage_with(**{name: "@RAW@"})).replace(b'"@RAW@"', text.encode("ascii"))


def padded_to(size):
    """A valid result object of exactly this many bytes, whose result text ends with RESULT-LAST."""
    short = len(printed(result="RESULT-LAST"))
    data = printed(result="p" * (size - short) + "RESULT-LAST")
    assert len(data) == size
    return data


# The record


def cost_path(sandbox):
    return sandbox.state / "costs.jsonl"


def cost_lines(sandbox):
    """The lines of costs.jsonl that parse."""
    path = cost_path(sandbox)
    lines = []
    for line in path.read_bytes().split(b"\n") if path.is_file() else ():
        try:
            lines.append(json.loads(line))
        except ValueError:
            pass
    return lines


def fill_log(sandbox, name):
    """Make every write to this run log fail as on a full disk."""
    logs = sandbox.state / "logs"
    logs.mkdir(mode=0o700, exist_ok=True)
    (logs / f"{name}.log").symlink_to(FULL_DEVICE)


def all_logs(sandbox):
    logs = sandbox.state / "logs"
    return "".join(path.read_text(encoding="utf-8", errors="replace") for path in sorted(logs.glob("*.log")))


class Outputs:
    """What the stub prints as its standard output. For a test case with a `sandbox`."""

    def output(self, key, data, size=None):
        """The environment in which the run `key` prints these bytes."""
        path = self.sandbox.root / f"stdout-{re.sub(r'[^A-Za-z0-9]', '-', key)}"
        path.write_bytes(data)
        chosen = {"file": str(path)} if size is None else {"file": str(path), "size": size}
        return {"STUB_CLAUDE_STDOUT": json.dumps({key: chosen})}

    def only_line(self):
        lines = cost_lines(self.sandbox)
        self.assertEqual(len(lines), 1, lines)
        return lines[0]

    def assertUnknownCost(self, line):
        self.assertIn("cost_usd", line)
        self.assertIn("models", line)
        self.assertEqual((line["cost_usd"], line["models"]), (None, None))

    def assertKnownCost(self, line):
        self.assertEqual((line["cost_usd"], line["models"]), (0.42, STORED_USAGE))

    def assertSeconds(self, line, least, most):
        self.assertIs(type(line["seconds"]), int, line)
        self.assertTrue(least <= line["seconds"] <= most, line)


class CostTestCase(Outputs, review_tests.ManualReviewTestCase):
    """Reviews of real sessions by the stub agent."""

    def clean_session(self, **times):
        return self.agent_writes(self.session_with_work(**times))

    def reviewed(self, data, transcript=None, **env):
        """Review a session whose agent leaves its note and prints these bytes."""
        transcript = transcript or self.clean_session()
        result = self.review(transcript.short_id, **self.output(transcript.session_id, data), **env)
        return transcript, result

    def run_log(self, transcript):
        return (self.sandbox.state / "logs" / f"{transcript.session_id}.log").read_bytes().decode("utf-8", "replace")

    def assertReviewDone(self, transcript, result):
        """The review ended as it does without the record."""
        self.assertSucceeded(result)
        self.assertIn(f"{transcript.short_id}  done: nothing found", result.stdout.splitlines())
        note = self.only_note()
        self.assertEqual((note["verdict"], "unapplied" in note), ("clean", False))


# R4.5-A8: one line per run, the result text in the log, and no output file (U1 to U3)


class RecordedRunTests(CostTestCase):
    def test_given_a_result_with_two_models_when_reviewed_then_one_line_holds_both(self):
        # Given
        transcript = self.clean_session()
        before = datetime.now(timezone.utc).replace(microsecond=0)

        # When
        _, result = self.reviewed(printed(), transcript, STUB_CLAUDE_SLEEP="1.2")

        # Then
        self.assertReviewDone(transcript, result)
        line = self.only_line()
        self.assertEqual(set(line), LINE_KEYS)
        self.assertEqual((line["run"], line["session"], line["exit"]), ("review", transcript.session_id, 0))
        self.assertKnownCost(line)
        self.assertSeconds(line, 1, 30)
        self.assertTrue(line["at"].endswith("+00:00"), line["at"])
        self.assertTrue(before <= datetime.fromisoformat(line["at"]) <= datetime.now(timezone.utc), line["at"])
        self.assertEqual(cost_path(self.sandbox).stat().st_mode & 0o777, 0o600)

    def test_given_a_result_when_reviewed_then_the_log_ends_with_its_text_and_holds_no_json(self):
        # When
        transcript, _ = self.reviewed(printed())

        # Then
        log = self.run_log(transcript)
        self.assertTrue(log.rstrip("\n").endswith(RESULT_TEXT), log[-500:])
        self.assertIn(f"stub-claude-stderr {transcript.session_id}", log)
        self.assertNotIn("total_cost_usd", log)

    def test_given_a_run_when_its_agent_starts_then_stdout_is_a_private_file_that_no_path_names(self):
        # When
        transcript, result = self.reviewed(printed())

        # Then
        self.assertReviewDone(transcript, result)
        (started,) = self.sandbox.claude_runs()
        stdout = started["stdout"]
        self.assertEqual((stdout["regular"], stdout["links"], stdout["also_stderr"]), (True, 0, False), stdout)
        self.assertEqual(stdout["mode"] & 0o077, 0, oct(stdout["mode"]))
        arguments = started["argv"]
        self.assertEqual(arguments.count("--output-format"), 1, arguments)
        self.assertEqual(arguments[arguments.index("--output-format") + 1], "json")
        self.assertLess(arguments.index("--output-format"), arguments.index("--disallowedTools"))

    def test_given_two_sessions_in_one_review_when_one_cost_is_unreadable_then_each_line_has_its_own(self):
        # Given
        first, second = self.clean_session(), self.clean_session(end=self.ago(hours=4))
        chosen = {}
        for transcript, data in ((first, printed()), (second, b"not JSON")):
            chosen.update(json.loads(self.output(transcript.session_id, data)["STUB_CLAUDE_STDOUT"]))

        # When
        result = self.review(STUB_CLAUDE_STDOUT=json.dumps(chosen))

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(cost_lines(self.sandbox)), 2)
        lines = {line["session"]: line for line in cost_lines(self.sandbox)}
        self.assertKnownCost(lines[first.session_id])
        self.assertUnknownCost(lines[second.session_id])

    def test_given_a_follow_up_when_reviewed_then_its_line_says_so(self):
        # Given
        transcript = self.follow_up_due()
        self.agent_writes(transcript)

        # When
        _, result = self.reviewed(printed(), transcript)

        # Then
        self.assertSucceeded(result)
        line = self.only_line()
        self.assertEqual((set(line), line["run"], line["session"]),
                         (LINE_KEYS, "follow-up", transcript.session_id))

    def test_given_a_run_that_was_recorded_when_reported_then_the_report_shows_its_cost(self):
        # Given
        self.reviewed(printed())

        # When
        result = self.improve("report", TZ="UTC")

        # Then
        self.assertSucceeded(result)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0].split()[0], "Since")
        self.assertRegex(lines[1], r"^Reviews: 1, \d+ min$")
        self.assertEqual(lines[2:5], [
            "Cost: $0.42 estimated",
            f"  {HAIKU}: $0.30 estimated; tokens 1,200 in, 5,100 out, 88,000 cache read, 21,000 cache write",
            f"  {SONNET}: $0.12 estimated; tokens 7 in, 40 out, 900 cache read, 0 cache write",
        ])


# R4.5-A9: output that gives no cost, and runs that don't end by themselves (U2 to U4)

# Output that is not one JSON object, so the log gets what was printed.
NOT_ONE_OBJECT = {
    "text that isn't JSON": b"API Error: PRINTED-MARK overloaded\n",
    "a list": b"[" + printed() + b"]",
    "two objects": printed() + b"\n" + printed(),
    "a JSON string": b'"PRINTED-MARK"',
    "bytes that aren't UTF-8": b"PRINTED-MARK \xff\xfe \x80\x81",
    "deeply nested lists": b"[" * 200_000 + b"]" * 200_000,
}
# The result text is there, so the log gets it, and the numbers can't be used.
UNUSABLE_NUMBERS = {
    "a zero total": printed(total_cost_usd=0),
    "a zero total with a decimal point": printed(total_cost_usd=0.0),
    "a zero total and no model": printed(total_cost_usd=0, modelUsage={}, is_error=True),
    "a negative total": printed(total_cost_usd=-0.42),
    "a negative token count": printed(modelUsage=usage_with(outputTokens=-1)),
    "a negative model cost": printed(modelUsage=usage_with(costUSD=-0.01)),
    "a total that is NaN": with_raw("total_cost_usd", "NaN"),
    "an infinite total": with_raw("total_cost_usd", "Infinity"),
    "a total too large for a float": with_raw("total_cost_usd", "1e400"),
    "a token count that is NaN": usage_with_raw("inputTokens", "NaN"),
    "an infinite model cost": usage_with_raw("costUSD", "-Infinity"),
    "a total that is text": printed(total_cost_usd="0.42"),
    "a total that is a boolean": printed(total_cost_usd=True),
    "a token count that is text": printed(modelUsage=usage_with(inputTokens="7")),
    "a model cost that is a boolean": printed(modelUsage=usage_with(costUSD=True)),
    "models that are a list": printed(modelUsage=[USAGE[HAIKU]]),
    "a model that is a number": printed(modelUsage={HAIKU: 5}),
}
# Whether these numbers and names are kept isn't defined; that nothing fails is.
HARD_TO_READ = {
    "a total of 400 digits": printed(total_cost_usd=10 ** 400),
    "a token count of 400 digits": printed(modelUsage=usage_with(inputTokens=10 ** 400)),
    "a total past Python's digit limit": with_raw("total_cost_usd", "9" * 5000),
    "deep nesting beside the result": with_raw("usage", "[" * 100_000 + "]" * 100_000),
    "a lone surrogate in the result": with_raw("result", '"RESULT \\ud800 text"'),
    "a lone surrogate in a model name": printed(modelUsage={"@NAME@": USAGE[HAIKU]}).replace(
        b"@NAME@", b"model-\\ud800"),
    "a result that isn't UTF-8": printed(result="@BYTES@").replace(b"@BYTES@", b"\xff\xfe"),
}


class UnknownCostTests(CostTestCase):
    def test_given_no_output_when_reviewed_then_the_cost_is_unknown(self):
        # When
        transcript, result = self.reviewed(b"")

        # Then
        self.assertReviewDone(transcript, result)
        self.assertUnknownCost(self.only_line())

    def test_given_output_that_is_not_one_object_when_reviewed_then_the_log_gets_it_and_no_cost(self):
        for label, data in NOT_ONE_OBJECT.items():
            with self.in_new_world(label):
                # When
                transcript, result = self.reviewed(data)

                # Then
                self.assertReviewDone(transcript, result)
                self.assertUnknownCost(self.only_line())
                # How the log shows a byte that isn't UTF-8 is free.
                start = data[:2000].decode("utf-8", "replace").split("\ufffd")[0].rstrip("\n")
                self.assertIn(start, self.run_log(transcript))

    def test_given_numbers_that_cannot_be_used_when_reviewed_then_the_cost_is_unknown(self):
        for label, data in UNUSABLE_NUMBERS.items():
            with self.in_new_world(label):
                # When
                transcript, result = self.reviewed(data)

                # Then
                self.assertReviewDone(transcript, result)
                self.assertUnknownCost(self.only_line())
                self.assertTrue(self.run_log(transcript).rstrip("\n").endswith(RESULT_TEXT))

    def test_given_an_object_without_a_result_text_when_reviewed_then_it_keeps_its_costs(self):
        for label, field in {"no result": MISSING, "a null result": None, "a result that is a number": 7,
                             "a result that is an object": {"text": "x"}}.items():
            with self.in_new_world(label):
                # Given
                data = printed(result=field, subtype="PRINTED-MARK")

                # When
                transcript, result = self.reviewed(data)

                # Then
                self.assertReviewDone(transcript, result)
                self.assertKnownCost(self.only_line())
                self.assertIn(data.decode("utf-8"), self.run_log(transcript))

    def test_given_long_text_that_is_not_json_when_reviewed_then_the_log_gets_its_first_64_kib(self):
        # Given a last byte inside the limit and a first byte beyond it that nothing else prints.
        data = b"a" * (LOG_LIMIT - 1) + b"Z" + b"Q" * LOG_LIMIT

        # When
        transcript, result = self.reviewed(data)

        # Then
        self.assertReviewDone(transcript, result)
        log = self.run_log(transcript)
        self.assertIn(data[:LOG_LIMIT].decode("ascii"), log)
        self.assertNotIn("Q", log)

    def test_given_output_of_exactly_1_mib_when_reviewed_then_it_is_read_whole(self):
        # When
        transcript, result = self.reviewed(padded_to(MIB))

        # Then
        self.assertReviewDone(transcript, result)
        self.assertKnownCost(self.only_line())
        log = self.run_log(transcript)
        self.assertTrue(log.rstrip("\n").endswith("RESULT-LAST"), log[-200:])
        self.assertNotIn("total_cost_usd", log)

    def test_given_output_over_1_mib_when_reviewed_then_the_cost_is_unknown(self):
        cases = {
            # What is read of this one parses, so only its length can tell.
            "a whole object and one byte more": padded_to(MIB) + b" ",
            "an object one byte over": padded_to(MIB + 1),
        }
        for label, data in cases.items():
            with self.in_new_world(label):
                # When
                transcript, result = self.reviewed(data)

                # Then
                self.assertReviewDone(transcript, result)
                self.assertUnknownCost(self.only_line())
                log = self.run_log(transcript)
                self.assertIn(data[:LOG_LIMIT].decode("utf-8"), log)
                self.assertLess(len(log), LOG_LIMIT + 4096)

    def test_given_a_gibibyte_of_output_when_reviewed_then_only_its_start_is_read(self):
        # Given
        transcript = self.clean_session()
        env = self.sandbox.env(**self.agent_environment(
            **self.output(transcript.session_id, b"PRINTED-MARK", size=1 << 30)))
        measured = self.sandbox.root / "peak-memory"

        # When
        result = run([sys.executable, "-c", MEASURED_COMMAND, str(measured), sys.executable,
                      str(PLUGIN_ROOT / IMPROVE), "review", transcript.short_id], env=env, cwd=self.sandbox.root,
                     timeout=180)

        # Then
        self.assertReviewDone(transcript, result)
        self.assertUnknownCost(self.only_line())
        self.assertLess(int(measured.read_text(encoding="utf-8")), 200 * MIB, "improve's peak memory in bytes")
        log = self.sandbox.state / "logs" / f"{transcript.session_id}.log"
        self.assertLess(log.stat().st_size, LOG_LIMIT + 4096)
        self.assertIn("PRINTED-MARK", self.run_log(transcript))

    def test_given_output_that_is_hard_to_read_when_reviewed_then_the_review_and_the_report_still_work(self):
        for label, data in HARD_TO_READ.items():
            with self.in_new_world(label):
                # When
                transcript, result = self.reviewed(data)
                report = self.improve("report", TZ="UTC")

                # Then
                self.assertReviewDone(transcript, result)
                self.assertEqual(self.only_line()["session"], transcript.session_id)
                self.assertSucceeded(report)
                self.assertNotIn("Traceback", report.stderr)
                self.assertIn("Reviews: 1, 0 min", report.stdout.splitlines())

    def test_given_a_run_past_its_time_limit_when_it_printed_nothing_then_its_line_has_no_cost(self):
        # When
        transcript, result = self.reviewed(b"", IMPROVEMENT_LOOP_TIMEOUT="1", STUB_CLAUDE_SLEEP="30")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.only_note()["verdict"], "clean")
        line = self.only_line()
        self.assertEqual((line["run"], line["session"]), ("review", transcript.session_id))
        self.assertUnknownCost(line)
        self.assertSeconds(line, 1, 10)

    def test_given_a_run_past_its_time_limit_when_it_had_printed_a_result_then_its_output_is_read(self):
        # When
        transcript, result = self.reviewed(printed(), IMPROVEMENT_LOOP_TIMEOUT="2", STUB_CLAUDE_SLEEP="30")

        # Then
        self.assertSucceeded(result)
        self.assertKnownCost(self.only_line())
        self.assertIn(RESULT_TEXT, self.run_log(transcript))


class StoppedRunTests(CostTestCase):
    def stopped(self, data, number):
        """Signal the loop while its agent, which has printed these bytes, still runs."""
        transcript = self.clean_session()
        process, _ = self.start_gated(IMPROVE, "review", transcript.short_id, on=transcript,
                                      **self.output(transcript.session_id, data))
        process.send_signal(number)
        result = self.finish(process)
        agent = self.sandbox.claude_runs()[0]["pid"]
        self.addCleanup(stop_process, agent)
        self.assertTrue(wait_until(lambda: not process_alive(agent), 5), "the agent still runs")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"stopped; {transcript.short_id} wasn't reviewed", result.stdout.splitlines())
        self.assertEqual(self.notes(), [])
        return transcript

    def test_given_a_run_stopped_by_hand_when_it_printed_nothing_then_its_line_has_no_cost(self):
        for number in (signal.SIGINT, signal.SIGTERM):
            with self.in_new_world(number):
                # When
                transcript = self.stopped(b"", number)

                # Then
                line = self.only_line()
                self.assertEqual((set(line), line["run"], line["session"]),
                                 (LINE_KEYS, "review", transcript.session_id))
                self.assertUnknownCost(line)
                self.assertSeconds(line, 0, 30)

    def test_given_a_run_stopped_by_hand_when_it_had_printed_a_result_then_its_output_is_read(self):
        # When
        transcript = self.stopped(printed(), signal.SIGINT)

        # Then
        self.assertKnownCost(self.only_line())
        self.assertIn(RESULT_TEXT, self.run_log(transcript))

    def test_given_a_note_still_being_applied_when_the_record_is_read_then_the_line_is_there(self):
        """U3: the line is written when the process ends, before the note is applied."""
        # Given an import that waits for a FIFO.
        transcript = self.session_with_work()
        settings, log = install_git_call_logger(self.sandbox)
        blocked = {**self.block_the_import_of(transcript), "IMPROVEMENT_LOOP_IMPORT_TIMEOUT": "30"}
        self.addCleanup(review_tests.SignalTests.stop_git, self)

        # When
        process = self.launch(IMPROVE, "review", **settings, **blocked,
                              **self.output(transcript.session_id, printed()))
        reading = wait_until(lambda: process.poll() is not None or any(
            "pack-objects" in call["argv"] for call in read_json_lines(log)), 20)
        self.assertTrue(reading and process.poll() is None, "the review never read the agent's branch")

        # Then
        self.assertEqual(self.notes(), [])
        self.assertKnownCost(self.only_line())
        process.send_signal(signal.SIGINT)
        self.finish(process)


# R4.5-A10: failed runs, and a record that can't be written (U3, U5)


class FailedRunTests(CostTestCase):
    def failed(self, data):
        """Review a session whose agent leaves no note and exits with 3."""
        transcript = self.session_with_work()
        result = self.review(transcript.short_id, **self.output(transcript.session_id, data),
                             STUB_CLAUDE_EXIT_CODES=json.dumps({transcript.session_id: 3}))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual([note["verdict"] for note in self.notes()], ["failed"])
        return transcript

    def test_given_a_failed_review_when_recorded_then_it_has_a_line_with_its_cost_and_exit_code(self):
        # When
        transcript = self.failed(printed(subtype="error_during_execution", is_error=True))

        # Then
        line = self.only_line()
        self.assertEqual((line["run"], line["session"], line["exit"]), ("review", transcript.session_id, 3))
        self.assertKnownCost(line)

    def test_given_a_line_cut_short_when_a_review_fails_then_its_line_stands_on_its_own(self):
        # Given
        cut = b'\n{"at": "2026-01-01T00:00:00+00:00", "run": "revi'
        cost_path(self.sandbox).write_bytes(cut)

        # When
        transcript = self.failed(b"")

        # Then
        content = cost_path(self.sandbox).read_bytes()
        self.assertTrue(content.startswith(cut + b"\n"), content)
        line = self.only_line()
        self.assertEqual(line["session"], transcript.session_id)
        self.assertUnknownCost(line)

    def test_given_a_claude_command_that_cannot_start_when_reviewed_then_no_run_is_recorded(self):
        # Given an earlier line.
        self.reviewed(printed())
        self.only_line()
        before = cost_path(self.sandbox).read_bytes()
        other = self.clean_session(end=self.ago(hours=4))

        # When
        result = self.review(other.short_id, IMPROVEMENT_LOOP_CLAUDE=str(self.sandbox.root / "no-such-claude"))

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(cost_path(self.sandbox).read_bytes(), before)

    def test_given_a_record_that_cannot_be_written_when_reviewed_then_the_note_is_still_applied(self):
        old = b'{"at": "2020-01-01T00:00:00+00:00", "run": "review"}\n'

        def a_directory(path, _target):
            path.mkdir()

        def a_fifo(path, _target):
            os.mkfifo(path)

        def a_link(path, target):
            target.write_bytes(old)
            path.symlink_to(target)

        def a_dangling_link(path, target):
            path.symlink_to(target)

        for place in (a_directory, a_fifo, a_link, a_dangling_link):
            with self.in_new_world(place.__name__):
                # Given
                path, target = cost_path(self.sandbox), self.sandbox.root / "elsewhere.jsonl"
                place(path, target)
                before = path.lstat()
                content = target.read_bytes() if target.exists() else None
                transcript = self.agent_writes(self.session_with_work(), self.noted())

                # When
                _, result = self.reviewed(printed(), transcript)

                # Then
                self.assertSucceeded(result)
                self.assertEqual([(note["verdict"], "unapplied" in note) for note in self.notes()],
                                 [("note-only", False)])
                self.assertEqual(len(self.stored_items()), 1)
                after = path.lstat()
                self.assertEqual((after.st_mode, after.st_ino), (before.st_mode, before.st_ino))
                self.assertEqual(target.read_bytes() if target.exists() else None, content)
                self.assertIn("costs.jsonl", all_logs(self.sandbox))


    @needs_full_device
    def test_given_run_logs_that_cannot_be_written_when_two_sessions_are_reviewed_then_both_notes_apply(self):
        # Given
        sessions = [self.session_with_work(), self.session_with_work(end=self.ago(hours=4))]
        chosen = {}
        for transcript, cause in zip(sessions, ("The guide repeats a step.", "The guide omits a step.")):
            self.agent_writes(transcript, self.noted(self.finding(cause)))
            chosen.update(json.loads(self.output(transcript.session_id, printed())["STUB_CLAUDE_STDOUT"]))
            fill_log(self.sandbox, transcript.session_id)

        # When
        result = self.review(STUB_CLAUDE_STDOUT=json.dumps(chosen))

        # Then
        self.assertSucceeded(result)
        self.assertEqual([(note["verdict"], "unapplied" in note) for note in self.notes()], [("note-only", False)] * 2)
        self.assertEqual(len(self.stored_items()), 2)
        self.assertIn("Reviewed 2 sessions.", result.stdout.splitlines())
        self.assertCountEqual([line["session"] for line in cost_lines(self.sandbox)],
                              [transcript.session_id for transcript in sessions])


# U7: fix runs


class FixRunCostTests(Outputs, any_repo_tests.FixTestCase):
    def setUp(self):
        super().setUp()
        self.seed_brief()

    def test_given_a_fix_run_when_it_ends_then_its_line_names_the_item_and_no_session(self):
        # When
        self.assertPrepared(self.fix_with_commit(**self.output("fix:1", printed())))

        # Then
        line = self.only_line()
        self.assertEqual(set(line), FIX_LINE_KEYS)
        self.assertEqual((line["run"], line["item"], line["exit"]), ("fix", 1, 0))
        self.assertIs(type(line["item"]), int)
        self.assertKnownCost(line)
        log = (self.sandbox.state / "logs" / "fix-1.log").read_text(encoding="utf-8")
        self.assertTrue(log.rstrip("\n").endswith(RESULT_TEXT), log[-500:])
        (started,) = self.fix_runs()
        self.assertEqual((started["stdout"]["regular"], started["stdout"]["links"]), (True, 0))
        arguments = started["argv"]
        self.assertEqual(arguments[arguments.index("--output-format") + 1], "json")

    def test_given_a_fix_run_that_fails_when_it_ends_then_it_has_a_line(self):
        # When
        result = self.fix(**self.output("fix:1", printed()), STUB_CLAUDE_EXIT_CODES=json.dumps({"fix:1": 3}))

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        line = self.only_line()
        self.assertEqual((line["run"], line["item"], line["exit"]), ("fix", 1, 3))
        self.assertKnownCost(line)

    def test_given_a_fix_run_past_its_time_limit_when_it_ends_then_it_has_a_line_without_cost(self):
        # When
        result = self.fix(**self.output("fix:1", b""), IMPROVEMENT_LOOP_TIMEOUT="1", STUB_CLAUDE_SLEEP="30")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        line = self.only_line()
        self.assertEqual((line["run"], line["item"]), ("fix", 1))
        self.assertUnknownCost(line)

    def test_given_a_fix_run_stopped_with_ctrl_c_when_it_ends_then_it_has_a_line(self):
        # Given an agent that has printed its result and still runs.
        command, _ = self.start_gated_fix(**self.output("fix:1", printed()))

        # When
        command.process.send_signal(signal.SIGINT)
        result = command.finish()

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        line = self.only_line()
        self.assertEqual((line["run"], line["item"]), ("fix", 1))
        self.assertKnownCost(line)

    def test_given_a_fix_answered_no_when_nothing_starts_then_nothing_is_recorded(self):
        # When
        self.fix(typed="n\n", **self.output("fix:1", printed()))

        # Then
        self.assertEqual((self.fix_runs(), cost_lines(self.sandbox)), ([], []))

    def test_given_a_record_that_cannot_be_written_when_a_fix_runs_then_the_fix_is_still_prepared(self):
        # Given
        cost_path(self.sandbox).mkdir()

        # When
        result = self.fix_with_commit(**self.output("fix:1", printed()))

        # Then
        self.assertPrepared(result)
        self.assertIn("costs.jsonl", all_logs(self.sandbox))


    @needs_full_device
    def test_given_a_run_log_that_cannot_be_written_when_a_fix_runs_then_it_ends_as_it_would_otherwise(self):
        # Given
        fill_log(self.sandbox, "fix-1")

        # When
        result = self.fix_with_commit(**self.output("fix:1", printed()))

        # Then
        self.assertPrepared(result)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertKnownCost(self.only_line())


# R4.5-A11: the report (U6)


def ago(days=0, **more):
    return datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=days, **more)


def model(cost, read=0, output=0, cache_read=0, cache_write=0):
    return {"input": read, "output": output, "cache_read": cache_read, "cache_write": cache_write, "cost_usd": cost}


def run_line(days=1, cost=None, models=None, seconds=60, run="review", **more):
    """A line of costs.jsonl. A known cost without models is all one model's."""
    if cost is not None and models is None:
        models = {HAIKU: model(cost)}
    who = {"item": 1} if run == "fix" else {"session": "0b6c1111-2222-3333-4444-555555555555"}
    return {"at": ago(days, **more).isoformat(), "run": run, **who, "seconds": seconds, "exit": 0, "cost_usd": cost,
            "models": models}


def as_written(*lines):
    """The bytes of a costs.jsonl with these lines, each appended with a newline before it."""
    return b"".join(b"\n" + json.dumps(line).encode("utf-8") for line in lines)


def shipped(number, reason="shipped", days=2, **fields):
    """A shipped item: `done` and dated (W1)."""
    return item_document(number, "done", **{"reason": reason, "shipped_at": ago(days).isoformat(), **fields})


def came_back(number, original, after_fix=True, state="open", **fields):
    """An item that says `original`'s problem came back."""
    return item_document(number, state, **{"repeat_of": original, "fixed_at": ago(3).isoformat(),
                                           "after_fix": after_fix, **fields})


def report_lines(heading="Last 90 days", reviews="0, 0 min", cost="unknown", models=(), fixes=(0, 0, 0),
                 per_fix="no fix shipped yet", came=(0, 0, 0), returns=()):
    merged, pushed, applied = fixes
    return [
        heading, f"Reviews: {reviews}", f"Cost: {cost}", *(f"  {line}" for line in models),
        f"Fixes: {merged} merged, {pushed} pushed, {applied} applied", f"Cost per fix: {per_fix}",
        f"Came back: {came[0]} of {merged} merged, {came[1]} of {pushed} pushed (check that it was merged), "
        f"{came[2]} of {applied} applied",
        *(f"  {line}" for line in returns),
    ]


def model_line(name, cost, read="0", output="0", cache_read="0", cache_write="0"):
    return (f"{name}: ${cost} estimated; tokens {read} in, {output} out, {cache_read} cache read, "
            f"{cache_write} cache write")


class ReportTestCase(base_tests.ImproveTestCase):
    def store(self, *lines, items=()):
        write_state(self.sandbox, *items)
        cost_path(self.sandbox).write_bytes(as_written(*lines))

    def report(self, **env):
        return self.improve("report", **{"TZ": "UTC", "IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(),
                                         **env})

    def assertReport(self, expected=None, **parts):
        """`improve report` prints exactly these lines."""
        result = self.report()
        self.assertSucceeded(result)
        self.assertEqual(result.stdout.splitlines(), expected or report_lines(**parts))
        self.assertNotIn("Traceback", result.stderr)

    def worker_log(self):
        path = self.sandbox.state / "logs" / "worker.log"
        return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


class ReportTests(ReportTestCase):
    def test_given_the_designs_example_when_reported_then_it_prints_that_block(self):
        # Given 24 reviews of 475 seconds, 2 of them of unknown cost, the cheaper model first.
        dear, cheap = "zeta-model", "alpha-model"
        lines = [run_line(80, seconds=475), run_line(79, seconds=475, run="follow-up"),
                 run_line(9, 0.90, {cheap: model(0.90, 310000, 42000, 2400000, 150000)}, seconds=475),
                 run_line(8, 0.90, {dear: model(0.90, 1204000, 410500, 88021000, 6100000)}, seconds=475),
                 *(run_line(7, 0.50, {dear: model(0.50)}, seconds=475) for _ in range(20))]
        # One line older than the period keeps the heading at 90 days.
        self.store(run_line(95, 5.0, seconds=475), *lines, items=[
            *(shipped(number) for number in (1, 2, 3, 4, 7)), shipped(8, "pushed"), shipped(9, "applied"),
            came_back(12, 7)])

        # When / Then
        self.assertReport([
            "Last 90 days",
            "Reviews: 24, 3 h 10 min",
            "Cost: $11.80 estimated, 2 runs unknown",
            "  zeta-model: $10.90 estimated; tokens 1,204,000 in, 410,500 out, 88,021,000 cache read, "
            "6,100,000 cache write",
            "  alpha-model: $0.90 estimated; tokens 310,000 in, 42,000 out, 2,400,000 cache read, "
            "150,000 cache write",
            "Fixes: 5 merged, 1 pushed, 1 applied",
            "Cost per fix: $1.69 estimated, at least",
            "Came back: 1 of 5 merged, 0 of 1 pushed (check that it was merged), 0 of 1 applied",
            "  #12 repeats #7",
        ])

    def test_given_no_runs_and_no_items_when_reported_then_it_says_so(self):
        for label, prepare in {"no files": lambda: None, "empty files": self.store}.items():
            with self.subTest(label):
                # Given
                prepare()

                # When / Then
                self.assertReport()

    def test_given_runs_and_no_fix_when_reported_then_no_fix_shipped_yet(self):
        # Given items that aren't shipped ones: gone, undated, open and dismissed.
        self.store(run_line(100), run_line(cost=0.25), run_line(), items=[
            item_document(1, "done", reason="gone"), item_document(2, "done", reason="shipped"),
            item_document(3, "open"), item_document(4, "dismissed")])

        # When / Then
        self.assertReport(reviews="2, 2 min", cost="$0.25 estimated, 1 run unknown",
                          models=[model_line(HAIKU, "0.25")])

    def test_given_only_unknown_costs_when_reported_then_the_cost_and_the_cost_per_fix_are_unknown(self):
        # Given
        self.store(run_line(100), run_line(), run_line(), items=[shipped(1)])

        # When / Then
        self.assertReport(reviews="2, 2 min", fixes=(1, 0, 0), per_fix="unknown")

    def test_given_fixes_and_no_runs_when_reported_then_they_are_counted(self):
        # Given
        self.store(items=[shipped(1), shipped(2, "pushed")])

        # When / Then
        self.assertReport(fixes=(1, 1, 0), per_fix="unknown")

    def test_given_fix_runs_when_reported_then_their_costs_count_and_they_are_no_reviews(self):
        # Given amounts over a thousand dollars.
        self.store(run_line(100), run_line(cost=1000.25), run_line(cost=1000.25, seconds=900, run="fix"),
                   items=[shipped(1)])

        # When / Then
        self.assertReport(reviews="1, 1 min", cost="$2,000.50 estimated", models=[model_line(HAIKU, "2,000.50")],
                          fixes=(1, 0, 0), per_fix="$2,000.50 estimated")

    def test_given_costs_below_a_cent_when_reported_then_they_are_summed_before_rounding(self):
        # Given
        self.store(run_line(100), *(run_line(cost=0.004) for _ in range(3)),
                   items=[shipped(1), shipped(2), shipped(3)])

        # When / Then
        self.assertReport(reviews="3, 3 min", cost="$0.01 estimated", models=[model_line(HAIKU, "0.01")],
                          fixes=(3, 0, 0), per_fix="$0.00 estimated")

    def test_given_review_times_when_reported_then_their_sum_is_rounded_down(self):
        for label, seconds, shown in (
                ("two parts of a minute", (119, 119), "2, 3 min"), ("just under an hour", (3599,), "1, 59 min"),
                ("an hour", (3600,), "1, 1 h 0 min"), ("over an hour", (3600, 1859), "2, 1 h 30 min")):
            with self.subTest(label):
                # Given
                self.store(run_line(100), *(run_line(seconds=each) for each in seconds))

                # When
                result = self.report()

                # Then
                self.assertSucceeded(result)
                self.assertIn(f"Reviews: {shown}", result.stdout.splitlines())

    def test_given_lines_and_fixes_around_90_days_when_reported_then_only_those_within_count(self):
        # Given each just outside the period beside one just inside.
        self.store(run_line(90, 7.0, hours=1), run_line(89, 1.0, hours=23),
                   items=[shipped(1, days=91), shipped(2, days=89), came_back(5, 1), came_back(6, 2)])

        # When / Then
        self.assertReport(reviews="1, 1 min", cost="$1.00 estimated", models=[model_line(HAIKU, "1.00")],
                          fixes=(1, 0, 0), per_fix="$1.00 estimated", came=(1, 0, 0), returns=["#6 repeats #2"])

    def test_given_a_first_line_10_days_old_when_reported_then_the_period_starts_there(self):
        # Given
        first = run_line(10, 2.0)
        self.store(first, run_line(1, 1.0), items=[shipped(1, days=20), shipped(2, days=5), came_back(3, 1)])
        since = datetime.fromisoformat(first["at"]).date().isoformat()

        # When / Then
        self.assertReport(heading=f"Since {since}", reviews="2, 2 min", cost="$3.00 estimated",
                          models=[model_line(HAIKU, "3.00")], fixes=(1, 0, 0), per_fix="$3.00 estimated")

    def test_given_a_local_date_that_differs_when_reported_then_since_shows_the_local_one(self):
        # Given a first line at 23:00 UTC, which is the next day two hours east.
        at = ago(10).replace(hour=23, minute=0, second=0)
        self.store({**run_line(cost=1.0), "at": at.isoformat()})

        # When
        result = self.report(TZ="FAR-2")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(result.stdout.splitlines()[0], f"Since {(at + timedelta(days=1)).date().isoformat()}")

    def test_given_returns_of_each_kind_when_reported_then_each_is_listed_by_its_originals_id(self):
        # Given originals whose ids are in another order than their repeats'.
        self.store(run_line(100), items=[
            shipped(3), shipped(7, "pushed"), shipped(20, "applied"), shipped(21),
            came_back(30, 3), came_back(12, 7, after_fix=None), came_back(25, 20, state="dismissed")])

        # When / Then
        self.assertReport(fixes=(2, 1, 1), per_fix="unknown", came=(1, 1, 1), returns=[
            "#30 repeats #3", "#12 repeats #7, not known to have run with the fix", "#25 repeats #20"])

    def test_given_a_fix_that_two_items_repeat_when_reported_then_it_counts_once(self):
        # Given
        self.store(run_line(100), items=[shipped(1), came_back(2, 1, state="done", reason="gone"), came_back(3, 1)])

        # When
        result = self.report()

        # Then
        self.assertSucceeded(result)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[:-1], report_lines(fixes=(1, 0, 0), per_fix="unknown", came=(1, 0, 0)))
        self.assertRegex(lines[-1], r"\A  #[23] repeats #1\Z")

    def test_given_a_repo_removed_after_its_fix_when_reported_then_the_fix_goes_and_its_cost_stays(self):
        # Given
        self.store(run_line(100), run_line(cost=4.0), items=[shipped(1)])
        self.assertReport(reviews="1, 1 min", cost="$4.00 estimated", models=[model_line(HAIKU, "4.00")],
                          fixes=(1, 0, 0), per_fix="$4.00 estimated")

        # When
        removed = run_on_terminal(
            [sys.executable, str(PLUGIN_ROOT / IMPROVE), "repos", "remove", str(self.repo)], self.sandbox.env(),
            self.sandbox.root, "y\n")

        # Then
        self.assertEqual(removed.returncode, 0, removed.stdout + removed.stderr)
        self.assertEqual(self.stored_items(), {})
        self.assertReport(reviews="1, 1 min", cost="$4.00 estimated", models=[model_line(HAIKU, "4.00")])

    def test_given_model_names_with_control_characters_when_reported_then_each_prints_as_one_safe_line(self):
        # Given a name that would forge a line and recolour the terminal, and one with a lone surrogate.
        forged = "evil\x1b[31m\x07\x9b-model\r\nCost: $999.00\u202e\u200b"
        self.store(run_line(100), run_line(cost=2.0, models={forged: model(2.0)}),
                   run_line(cost=1.0, models={"lone-\ud800-model": model(1.0)}))

        # When
        result = self.report()

        # Then
        self.assertSucceeded(result)
        lines = result.stdout.split("\n")[:-1]
        self.assertEqual(len(lines), len(report_lines(models=["a", "b"])), lines)
        self.assertEqual([each for each in "".join(lines) if unicodedata.category(each) in ("Cc", "Cf", "Cs")], [])
        self.assertRegex(lines[3], r"\A  evil\[31m-model ?Cost: \$999\.00: \$2\.00 estimated; tokens ")
        self.assertEqual(lines[4], "  " + model_line("lone--model", "1.00"))

    def test_given_damaged_lines_when_reported_then_they_are_skipped_and_logged(self):
        # Given damaged lines before, between and after two good ones.
        good = [run_line(10, 1.0), run_line(1, 2.0)]
        write_state(self.sandbox)
        content = (b"\nnot JSON" + as_written(good[0]) + b"\n\xff\xfe\n[1, 2]\n" + as_written(good[1])
                   + b'\n{"at": "2026')
        cost_path(self.sandbox).write_bytes(content)
        since = datetime.fromisoformat(good[0]["at"]).date().isoformat()

        # When / Then
        self.assertReport(heading=f"Since {since}", reviews="2, 2 min", cost="$3.00 estimated",
                          models=[model_line(HAIKU, "3.00")])
        self.assertIn("costs.jsonl", self.worker_log())
        self.assertEqual(cost_path(self.sandbox).read_bytes(), content)

    def test_given_a_record_as_the_loop_writes_it_when_reported_then_nothing_is_logged(self):
        # Given
        self.store(run_line(100), run_line(cost=1.0))

        # When
        result = self.report()

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.worker_log(), "")

    def test_given_a_record_that_is_no_regular_file_when_reported_then_one_line_says_so(self):
        path = cost_path(self.sandbox)
        target = self.sandbox.root / "elsewhere.jsonl"
        target.write_bytes(as_written(run_line(cost=1.0)))
        cases = {"a FIFO": lambda: os.mkfifo(path), "a directory": path.mkdir,
                 "a link": lambda: path.symlink_to(target),
                 "a dangling link": lambda: path.symlink_to(self.sandbox.root / "nothing")}
        for label, place in cases.items():
            with self.subTest(label):
                # Given
                write_state(self.sandbox)
                if path.is_symlink() or path.is_fifo():
                    path.unlink()
                elif path.is_dir():
                    path.rmdir()
                place()

                # When
                result = self.run_command(IMPROVE, ["report"], timeout=30)

                # Then
                self.assertEqual((result.returncode, result.stdout), (1, ""), result.stderr)
                self.assertRegex(result.stderr, r"\Aimprove: [^\n]+\n\Z")

    def test_given_an_agent_session_and_a_held_lock_when_reported_then_it_reports_and_changes_nothing(self):
        # Given old lines too, which a report must leave, and no network: the sandbox's proxy reaches nothing.
        self.store(run_line(200, 9.0), run_line(cost=1.0), items=[shipped(1)])
        files = (cost_path(self.sandbox), self.sandbox.state / "state.json")
        before = [path.read_bytes() for path in files]

        # When
        with held_worker_lock(self.sandbox, "{}"):
            result = self.report(CLAUDECODE="1", FAKE_SSH_ROOT=str(self.sandbox.root / "no-remotes"))

        # Then
        self.assertSucceeded(result)
        self.assertIn("Cost: $1.00 estimated", result.stdout.splitlines())
        self.assertEqual((self.sandbox.claude_runs(), self.sandbox.gh_calls()), ([], []))
        self.assertEqual([path.read_bytes() for path in files], before)

    def test_given_an_argument_when_report_is_run_then_it_is_the_unknown_argument_error(self):
        for argument in ("--json", "extra", "7", "--all", "--since=1"):
            with self.subTest(argument=argument):
                # When
                result = self.improve("report", argument)

                # Then
                self.assertRefusedWith(
                    result, f"improve: unknown argument: {argument}; run `improve --help` for usage")

    def test_given_the_help_when_read_then_it_lists_report_and_reports_help_is_the_general_one(self):
        # When
        general = self.improve("--help")

        # Then
        self.assertSucceeded(general)
        commands = general.stdout.partition("\nCommands:\n")[2].partition("\nOptions:\n")[0]
        self.assertRegex(commands, r"(?m)^  improve report\s+\S")

        # And each help form of report prints it, in an agent session too, without reading the record.
        cost_path(self.sandbox).mkdir()
        for arguments in (("report", "-h"), ("report", "--help")):
            with self.subTest(arguments=arguments):
                result = self.improve(*arguments, CLAUDECODE="1")
                self.assertSucceeded(result)
                self.assertEqual(result.stdout, general.stdout)


# R4.5-A12: cleanup drops old lines (U8)


class CostCleanupTests(cleanup_tests.OldItemsTestCase):
    def test_given_lines_of_each_age_when_cleaned_up_then_only_those_past_90_days_go(self):
        # Given lines that don't parse, which stay byte for byte.
        damaged = [b"not JSON", b"\xff\xfe cut", b'{"at": "2020-01-01T00:00:00+00:00", "run": "revi']
        kept = [json.dumps(run_line(89, 1.0)).encode(), json.dumps(run_line(1, run="fix")).encode()]
        old = [json.dumps(run_line(91, 1.0)).encode(), json.dumps(run_line(400, run="fix")).encode()]
        write_state(self.sandbox)
        cost_path(self.sandbox).write_bytes(b"".join(b"\n" + line for line in (
            old[0], damaged[0], kept[0], damaged[1], old[1], kept[1], damaged[2])))

        # When
        self.clean_up()

        # Then
        lines = [line for line in cost_path(self.sandbox).read_bytes().split(b"\n") if line]
        self.assertEqual(lines, [damaged[0], kept[0], damaged[1], kept[1], damaged[2]])
        self.assertEqual(cost_path(self.sandbox).stat().st_mode & 0o777, 0o600)

    def test_given_no_record_when_cleaned_up_then_the_other_old_lines_still_go(self):
        # Given an old start.
        start = {"kind": "fix", "item": 1, "run_started": ago(30).isoformat(), "at": ago(30).isoformat()}
        write_state(self.sandbox)
        starts = self.sandbox.state / "starts.jsonl"
        starts.write_text(f"\n{json.dumps(start)}", encoding="utf-8")

        # When
        self.clean_up()

        # Then
        self.assertEqual(starts.read_bytes(), b"")
        self.assertNotIn("costs", self.worker_log())


if __name__ == "__main__":
    unittest.main()
