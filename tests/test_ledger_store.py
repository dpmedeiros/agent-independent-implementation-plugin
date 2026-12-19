"""Tests for `ledger_store`: where entries are written, which ones an agent gets back and appends that overlap.

The store functions are internal, so entries go in through `handle_record` and come back through the handlers that
load them. The on-disk layout is `<ledger_root>/<session_id>/<agent_key>.jsonl`.
"""
import os
import sys
import tempfile
import threading
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

NOTES_FILE = "/work/project/docs/notes.md"
JAVA_FILE = "/work/project/src/Service.java"
CODE_GUIDES = ("CODE_STYLE.md",)
PARALLEL_READS = 40


def record_when_ready(barrier, record, event, errors):
    """Wait for every worker, then record the event, so the appends really overlap."""
    try:
        barrier.wait(timeout=30)
        record(event)
    except Exception as error:  # the test thread asserts that no worker failed
        errors.append(repr(error))


def run_all(workers):
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=60)


class DefaultLedgerRootTest(unittest.TestCase):
    def test_given_no_configuration_when_the_default_ledger_root_is_resolved_then_it_is_inside_the_temp_directory(self):
        # Given
        ledger_store = support.load_module("ledger_store")

        # When
        ledger_root = ledger_store.default_ledger_root()

        # Then
        self.assertEqual(os.path.join(tempfile.gettempdir(), "llm-independent-implementation"), ledger_root)


class AppendTest(support.GateTestCase):
    def test_given_a_subagent_read_when_recorded_then_the_entry_goes_to_the_agent_ledger_only(self):
        # Given
        event = support.post_read(NOTES_FILE, actor=support.SUBAGENT)

        # When
        self.record(event)

        # Then
        self.assertEqual([{"kind": "read", "path": NOTES_FILE}], self.ledger_entries_on_disk("agent-1"))
        self.assertFalse(os.path.exists(self.ledger_file("main")))

    def test_given_a_read_with_an_empty_agent_id_when_recorded_then_the_entry_goes_to_the_main_ledger(self):
        # Given
        event = support.post_read(NOTES_FILE, actor=support.EMPTY_AGENT_ID)

        # When
        self.record(event)

        # Then
        self.assertEqual([{"kind": "read", "path": NOTES_FILE}], self.ledger_entries_on_disk("main"))

    def test_given_two_reads_when_recorded_then_each_entry_is_its_own_line_in_order(self):
        # Given
        events = [support.post_read("/work/project/a.md"), support.post_read("/work/project/b.md")]

        # When
        self.record(*events)

        # Then
        self.assertEqual(
            [{"kind": "read", "path": "/work/project/a.md"}, {"kind": "read", "path": "/work/project/b.md"}],
            self.ledger_entries_on_disk("main"),
        )

    def test_given_reads_in_two_sessions_when_recorded_then_each_session_has_its_own_ledger(self):
        # Given
        first = support.post_read("/work/project/a.md", session_id=support.SESSION_ID)
        second = support.post_read("/work/project/b.md", session_id=support.OTHER_SESSION_ID)

        # When
        self.record(first, second)

        # Then
        self.assertEqual([{"kind": "read", "path": "/work/project/a.md"}], self.ledger_entries_on_disk("main"))
        self.assertEqual(
            [{"kind": "read", "path": "/work/project/b.md"}],
            self.ledger_entries_on_disk("main", support.OTHER_SESSION_ID),
        )

    def test_given_many_parallel_reads_when_recorded_together_then_every_entry_lands_as_a_whole_line(self):
        # Given: import before starting threads, so a missing module fails here and not inside a worker
        support.load_module("record")
        paths = ["/work/project/file_%d.md" % number for number in range(PARALLEL_READS)]
        barrier = threading.Barrier(PARALLEL_READS)
        errors = []
        workers = [
            threading.Thread(target=record_when_ready, args=(barrier, self.record, support.post_read(path), errors))
            for path in paths
        ]

        # When
        run_all(workers)

        # Then
        self.assertEqual([], errors)
        entries = self.ledger_entries_on_disk("main")
        self.assertEqual(sorted(paths), sorted(entry["path"] for entry in entries))


class EffectiveEntriesTest(support.GateTestCase):
    def test_given_the_main_thread_read_the_guides_when_a_subagent_edits_then_it_does_not_inherit_them(self):
        # Given
        self.record(*self.docs_reads(*CODE_GUIDES))
        event = support.pre_edit(JAVA_FILE, actor=support.SUBAGENT)

        # When
        output = self.handle_read(event)

        # Then
        self.assert_pre_tool_use_output(output, "deny")

    def test_given_a_subagent_read_the_guides_when_it_edits_then_the_edit_is_allowed(self):
        # Given
        self.record(*self.docs_reads(*CODE_GUIDES, actor=support.SUBAGENT))
        event = support.pre_edit(JAVA_FILE, actor=support.SUBAGENT)

        # When
        output = self.handle_read(event)

        # Then
        self.assertIsNone(output)

    def test_given_one_subagent_read_the_guides_when_another_subagent_edits_then_it_is_denied(self):
        # Given
        self.record(*self.docs_reads(*CODE_GUIDES, actor=support.SUBAGENT))
        event = support.pre_edit(JAVA_FILE, actor=support.OTHER_SUBAGENT)

        # When
        output = self.handle_read(event)

        # Then
        self.assert_pre_tool_use_output(output, "deny")

    def test_given_the_main_thread_read_the_guides_when_a_fork_edits_then_it_inherits_them(self):
        # Given
        self.record(*self.docs_reads(*CODE_GUIDES))
        event = support.pre_edit(JAVA_FILE, actor=support.FORK)

        # When
        output = self.handle_read(event)

        # Then
        self.assertIsNone(output)

    def test_given_guides_read_by_the_main_thread_and_the_fork_when_the_fork_edits_then_both_count(self):
        # Given
        self.add_docs_file("code-style/java.md")
        self.record(*self.docs_reads("CODE_STYLE.md"))
        self.record(*self.docs_reads("code-style/java.md", actor=support.FORK))
        event = support.pre_edit(JAVA_FILE, actor=support.FORK)

        # When
        output = self.handle_read(event)

        # Then
        self.assertIsNone(output)

    def test_given_a_fork_read_the_guides_when_the_main_thread_edits_then_the_fork_reads_do_not_count(self):
        # Given
        self.record(*self.docs_reads(*CODE_GUIDES, actor=support.FORK))
        event = support.pre_edit(JAVA_FILE)

        # When
        output = self.handle_read(event)

        # Then
        self.assert_pre_tool_use_output(output, "deny")

    def test_given_guides_read_in_another_session_when_a_subagent_edits_then_it_is_denied(self):
        # Given
        other_session_reads = [
            support.post_read(path, actor=support.SUBAGENT, session_id=support.OTHER_SESSION_ID)
            for path in self.docs_paths(*CODE_GUIDES)
        ]
        self.record(*other_session_reads)
        event = support.pre_edit(JAVA_FILE, actor=support.SUBAGENT)

        # When
        output = self.handle_read(event)

        # Then
        self.assert_pre_tool_use_output(output, "deny")


if __name__ == "__main__":
    unittest.main()
