"""Tests for `hook_io`: the shared `Decision` type and `run_hook`, which reads stdin, calls a handler and prints.

The read and shell handler tests check PreToolUse output. The entry script tests check the subprocess output.
"""
import collections
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

UNUSABLE_STDIN = ("{not json", "", "[1, 2]")
DENY_OUTPUT = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny"}}

HookRun = collections.namedtuple("HookRun", ["stdout", "exit_code"])


class StubHandler:
    """A handler that records the events it receives, then returns a result or raises an error."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.events = []

    def __call__(self, event):
        self.events.append(event)
        if self.error is not None:
            raise self.error
        return self.result


def run_hook_on(stdin_text, handler):
    """Run `run_hook` with the given stdin; capture stdout and the exit code, which is None unless it exits."""
    hook_io = support.load_module("hook_io")
    stdout = io.StringIO()
    exit_code = None
    with mock.patch.object(sys, "stdin", io.StringIO(stdin_text)):
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            try:
                hook_io.run_hook(handler)
            except SystemExit as exit_request:
                exit_code = exit_request.code
    return HookRun(stdout.getvalue(), exit_code)


class HookIoTestCase(unittest.TestCase):
    def assert_exited_cleanly(self, hook_run):
        self.assertIn(hook_run.exit_code, (None, 0))

    def assert_failed_open(self, hook_run):
        self.assert_exited_cleanly(hook_run)
        output = json.loads(hook_run.stdout)
        self.assertTrue(output["systemMessage"])
        self.assertNotIn("hookSpecificOutput", output)
        self.assertNotIn("decision", output)


class DecisionTest(HookIoTestCase):
    def test_given_a_kind_and_a_reason_when_a_decision_is_made_then_both_are_readable_by_name_and_position(self):
        # Given
        hook_io = support.load_module("hook_io")

        # When
        decision = hook_io.Decision("deny", "read the guide first")

        # Then
        self.assertEqual("deny", decision.kind)
        self.assertEqual("read the guide first", decision.reason)
        self.assertEqual(("deny", "read the guide first"), tuple(decision))


class RunHookTest(HookIoTestCase):
    def test_given_a_handler_that_returns_a_dict_when_the_hook_runs_then_the_dict_is_printed_as_json(self):
        # Given
        handler = StubHandler(result=DENY_OUTPUT)
        stdin_text = json.dumps(support.pre_bash("ls"))

        # When
        hook_run = run_hook_on(stdin_text, handler)

        # Then
        self.assert_exited_cleanly(hook_run)
        self.assertEqual(DENY_OUTPUT, json.loads(hook_run.stdout))

    def test_given_a_handler_that_returns_none_when_the_hook_runs_then_nothing_is_printed(self):
        # Given
        handler = StubHandler(result=None)
        stdin_text = json.dumps(support.pre_bash("ls"))

        # When
        hook_run = run_hook_on(stdin_text, handler)

        # Then
        self.assert_exited_cleanly(hook_run)
        self.assertEqual("", hook_run.stdout.strip())

    def test_given_a_json_object_on_stdin_when_the_hook_runs_then_the_handler_receives_it_once(self):
        # Given
        handler = StubHandler()
        event = support.pre_bash("ls -l")

        # When
        run_hook_on(json.dumps(event), handler)

        # Then
        self.assertEqual([event], handler.events)

    def test_given_unusable_stdin_when_the_hook_runs_then_it_allows_with_a_system_message(self):
        for stdin_text in UNUSABLE_STDIN:
            with self.subTest(stdin_text=stdin_text):
                # Given
                handler = StubHandler(result=DENY_OUTPUT)

                # When
                hook_run = run_hook_on(stdin_text, handler)

                # Then
                self.assert_failed_open(hook_run)

    def test_given_unusable_stdin_when_the_hook_runs_then_the_handler_is_never_called(self):
        for stdin_text in UNUSABLE_STDIN:
            with self.subTest(stdin_text=stdin_text):
                # Given
                handler = StubHandler(result=DENY_OUTPUT)

                # When
                run_hook_on(stdin_text, handler)

                # Then
                self.assertEqual([], handler.events)

    def test_given_a_handler_that_raises_when_the_hook_runs_then_it_allows_with_a_system_message(self):
        # Given
        handler = StubHandler(error=ValueError("boom"))
        stdin_text = json.dumps(support.pre_bash("ls"))

        # When
        hook_run = run_hook_on(stdin_text, handler)

        # Then
        self.assert_failed_open(hook_run)


if __name__ == "__main__":
    unittest.main()
