"""Tests for `record.handle_record`: it appends the ledger entries for an event and never returns a decision."""
import os
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402

NOTES_FILE = "/work/project/docs/notes.md"
JAVA_FILE = "/work/project/src/Service.java"


def events_with_entries():
    return (
        support.post_read(NOTES_FILE),
        support.post_read(NOTES_FILE, actor=support.SUBAGENT),
    )


def events_without_entries():
    return (
        support.post_bash("ls -l"),
        support.post_other_tool("Grep"),
        support.post_skill("code-review"),
        support.slash_command("code-review"),
        support.pre_edit(JAVA_FILE),
        support.stop_event("Done."),
    )


class HandleRecordTest(support.GateTestCase):
    def test_given_a_main_thread_read_when_recorded_then_nothing_is_returned_and_the_main_ledger_gets_the_entry(self):
        # Given
        event = support.post_read(NOTES_FILE)

        # When
        outputs = self.record(event)

        # Then
        self.assertEqual([None], outputs)
        self.assertEqual([{"kind": "read", "path": NOTES_FILE}], self.ledger_entries_on_disk("main"))

    def test_given_events_that_produce_entries_when_recorded_then_nothing_is_returned(self):
        for event in events_with_entries():
            with self.subTest(event=event["hook_event_name"] + ":" + str(event.get("tool_name"))):
                # When
                outputs = self.record(event)

                # Then
                self.assertEqual([None], outputs)

    def test_given_events_that_produce_no_entries_when_recorded_then_nothing_is_returned_and_nothing_is_written(self):
        for event in events_without_entries():
            with self.subTest(event=event["hook_event_name"] + ":" + str(event.get("tool_name"))):
                # When
                outputs = self.record(event)

                # Then
                self.assertEqual([None], outputs)
                self.assertEqual([], support.files_under(self.ledger_root))


if __name__ == "__main__":
    unittest.main()
