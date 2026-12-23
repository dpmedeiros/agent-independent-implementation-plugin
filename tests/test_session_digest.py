"""Tests for the `session_digest.py` command, run as a subprocess over synthetic transcripts."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


DIGEST = Path(__file__).resolve().parents[1] / "skills/implementation-post-mortem/scripts/session_digest.py"
START = datetime(2026, 12, 23, 2, 8, 0, tzinfo=timezone.utc)
SESSION_ID = "80c89c79-6fe4-592d"
DEFAULT_CAP = 60000
HEADINGS = ["## Measurements", "## Subagents", "## Timeline"]
ITEM = re.compile(
    r"^L(?P<line>\d+)(?: (?P<time>\d\d:\d\d:\d\d))? (?P<kind>user|harness|assistant|call|failed|compaction|gap)\b"
    r"(?: (?P<tool>[^:]+))?(?:: ?(?P<body>.*))?$",
    re.DOTALL,
)


def stamp(seconds):
    return (START + timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def user(content, at=0, **fields):
    return {"type": "user", "timestamp": stamp(at), "message": {"role": "user", "content": content}, **fields}


def queued(prompt, at=0, entry=None, **attachment):
    """A message stored while the agent was working. `entry` holds fields of the entry around the attachment."""
    fields = {"type": "queued_command", "prompt": prompt, "commandMode": "prompt", **attachment}
    return {"type": "attachment", "timestamp": stamp(at), "attachment": fields, **(entry or {})}


def assistant(*blocks, at=0, message_id="msg_1", usage=None):
    message = {"id": message_id, "model": "claude-opus-5-6", "role": "assistant", "content": list(blocks)}
    if usage is not None:
        message["usage"] = usage
    return {"type": "assistant", "timestamp": stamp(at), "message": message}


def usage(fresh, creation, read, output):
    return {
        "input_tokens": fresh,
        "cache_creation_input_tokens": creation,
        "cache_read_input_tokens": read,
        "output_tokens": output,
    }


def text(value):
    return {"type": "text", "text": value}


def call(call_id, name="Bash", **tool_input):
    return {"type": "tool_use", "id": call_id, "name": name, "input": tool_input}


def result(call_id, content, is_error=False):
    return {"type": "tool_result", "tool_use_id": call_id, "is_error": is_error, "content": content}


def compact_boundary(at=0):
    return {"type": "system", "subtype": "compact_boundary", "timestamp": stamp(at)}


def numbered_words(length):
    """Text of exactly `length` characters in which every position is recognizable."""
    return "".join(f"{number:05d} " for number in range(length // 6 + 1))[:length - 1] + "x"


def section(output, heading):
    lines = output.split("\n")
    start = lines.index(heading) + 1
    following = [index for index in range(start, len(lines)) if lines[index] in HEADINGS]
    return [line for line in lines[start:following[0] if following else None] if line.strip()]


def timeline(output):
    """The timeline items as regex matches, failing on any line that is neither an item nor the omission notice."""
    lines = [line for line in section(output, "## Timeline") if not line.startswith("omitted:")]
    items = [ITEM.match(line) for line in lines]
    unparsed = [line for line, item in zip(lines, items) if item is None]
    if unparsed:
        raise AssertionError(f"timeline lines without the item format: {unparsed}")
    return items


def keys(items):
    return [(int(item["line"]), item["kind"]) for item in items]


class DigestTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.config = self.root / "config"
        self.home = self.root / "home"
        self.work = self.root / "work"
        for path in (self.config, self.home, self.work):
            path.mkdir()
        self.transcript = self.work / f"{SESSION_ID}.jsonl"

    def write(self, *entries, path=None):
        """Write one line per entry. A string entry is written as is."""
        path = path or self.transcript
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [entry if isinstance(entry, str) else json.dumps(entry, ensure_ascii=False) for entry in entries]
        path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
        return path

    def run_digest(self, *arguments, config=True):
        environment = {key: value for key, value in os.environ.items() if key != "CLAUDE_CONFIG_DIR"}
        # A zone far from UTC exposes times converted to local time.
        environment.update(HOME=str(self.home), USERPROFILE=str(self.home), TZ="Asia/Tokyo")
        if config is not None:
            environment["CLAUDE_CONFIG_DIR"] = str(self.config) if config is True else config

        completed = subprocess.run(
            [sys.executable, "-B", str(DIGEST), *map(str, arguments)],
            capture_output=True,
            cwd=self.work,
            env=environment,
            timeout=10,
        )
        # Decode here: text mode would turn a carriage return inside an item into a line break.
        completed.stdout = completed.stdout.decode("utf-8", "replace").replace(os.linesep, "\n")
        completed.stderr = completed.stderr.decode("utf-8", "replace")
        return completed

    def digest(self, *arguments, config=True):
        completed = self.run_digest(*(arguments or (self.transcript,)), config=config)
        self.assertEqual(0, completed.returncode, completed.stderr)
        self.assertNotIn("Traceback", completed.stderr)
        return completed.stdout

    def measurements(self, output=None):
        output = self.digest() if output is None else output
        return dict(line.split(": ", 1) for line in section(output, "## Measurements"))

    def assert_measured(self, expected, output=None):
        measured = self.measurements(output)
        self.assertEqual(expected, {label: measured.get(label) for label in expected})

    def assert_refused(self, *arguments, config=True):
        completed = self.run_digest(*arguments, config=config)
        self.assertEqual(2, completed.returncode, completed.stderr)
        self.assertEqual("", completed.stdout)
        self.assertEqual(1, len(completed.stderr.strip().splitlines()), completed.stderr)
        # A missing script also exits 2 with one line, so it must not count as a refusal.
        self.assertNotIn("can't open file", completed.stderr)

    def only_item(self, output, kind):
        items = [item for item in timeline(output) if item["kind"] == kind]
        self.assertEqual(1, len(items), output)
        return items[0]


class LookupTest(DigestTestCase):
    def place(self, project, label, config=None):
        path = (config or self.config) / "projects" / project / f"{SESSION_ID}.jsonl"
        return self.write(user(label), path=path)

    def test_given_a_relative_path_when_digested_then_the_absolute_path_is_reported(self):
        self.write(user("hello"))

        output = self.digest(self.transcript.name)

        self.assert_measured({"transcript": str(self.transcript)}, output)

    def test_given_an_id_when_digested_then_its_transcript_is_found_in_the_configured_directory(self):
        path = self.place("project-a", "configured session")
        self.place("project-a", "home session", self.home / ".claude")

        output = self.digest(SESSION_ID)

        self.assert_measured({"transcript": str(path)}, output)

    def test_given_no_configured_directory_when_an_id_is_digested_then_the_home_directory_is_searched(self):
        path = self.place("project-a", "home session", self.home / ".claude")

        for config in (None, ""):
            with self.subTest(config=config):
                output = self.digest(SESSION_ID, config=config)

                self.assert_measured({"transcript": str(path)}, output)

    def test_given_a_configured_directory_when_only_home_has_the_id_then_it_is_refused(self):
        self.place("project-a", "home session", self.home / ".claude")

        self.assert_refused(SESSION_ID)

    def test_given_an_id_in_two_projects_when_digested_then_it_is_refused(self):
        self.place("project-a", "one")
        self.place("project-b", "two")

        self.assert_refused(SESSION_ID)

    def test_given_no_matching_transcript_when_digested_then_it_is_refused(self):
        self.place("project-a", "one")

        for session in ("another-session", self.work / "absent.jsonl"):
            with self.subTest(session=session):
                self.assert_refused(session)

    def test_given_an_invalid_id_that_would_reach_a_file_when_digested_then_it_is_refused(self):
        self.place("project-a", "one")
        projects = self.config / "projects"
        self.write(user("outside"), path=projects / "outside.jsonl")
        self.write(user("dotted"), path=projects / "project-a/dotted.name.jsonl")
        self.write(user("underscore"), path=projects / "project-a/_leading.jsonl")

        for session in ("../outside", "../project-a/" + SESSION_ID, "*", SESSION_ID[:-1] + "?", "dotted.name",
                        "_leading", ""):
            with self.subTest(session=session):
                self.assert_refused(session)


class RefusalTest(DigestTestCase):
    def test_given_no_conversation_entry_when_digested_then_it_is_refused(self):
        for name, entries in {
            "empty": (),
            "other types": (compact_boundary(), {"type": "attachment", "timestamp": stamp(0)}),
            "malformed only": ("{", "[]"),
        }.items():
            with self.subTest(name=name):
                self.write(*entries)

                self.assert_refused(self.transcript)

    def test_given_a_directory_named_like_a_transcript_when_digested_then_it_is_refused(self):
        self.transcript.mkdir()

        self.assert_refused(self.transcript)

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "file permissions do not bind this user")
    def test_given_a_file_without_read_permission_when_digested_then_it_is_refused(self):
        self.write(user("hello"))
        self.transcript.chmod(0)

        self.assert_refused(self.transcript)

    def test_given_an_invalid_cap_when_digested_then_it_is_a_usage_error(self):
        self.write(user("hello"))
        self.digest()

        for cap in ("0", "-5", "many"):
            with self.subTest(cap=cap):
                completed = self.run_digest(self.transcript, "--max-chars", cap)

                self.assertEqual((2, ""), (completed.returncode, completed.stdout))
                self.assertNotIn("Traceback", completed.stderr)

    def test_given_a_transcript_when_digested_then_no_file_is_created_or_changed(self):
        self.write(user("hello"))
        before = {path: path.stat().st_mtime_ns for path in self.root.rglob("*")}

        self.digest()

        self.assertEqual(before, {path: path.stat().st_mtime_ns for path in self.root.rglob("*")})


class MeasurementTest(DigestTestCase):
    def test_given_a_session_when_digested_then_the_three_sections_appear_in_order(self):
        self.write(user("hello"))

        lines = self.digest().split("\n")

        self.assertEqual(HEADINGS[0], lines[0])
        self.assertEqual(HEADINGS, [line for line in lines if line.startswith("## ")])

    def test_given_a_response_split_over_entries_when_digested_then_its_usage_counts_once(self):
        first, second, third = usage(3, 40, 500, 70), usage(5, 600, 9000, 11), usage(1, 20, 4000, 13)
        self.write(
            user("start"),
            assistant(text("a"), at=1, message_id="msg_1", usage=first),
            assistant(call("t1", command="ls"), at=2, message_id="msg_1", usage=first),
            assistant(call("t2", command="pwd"), at=3, message_id="msg_1", usage=first),
            user([result("t1", "ok"), result("t2", "ok")], at=4),
            assistant(text("b"), at=5, message_id="msg_2", usage=second),
            assistant(text("c"), at=6, message_id="msg_2", usage=second),
            # The last request has less context than the peak, as after a compaction.
            assistant(text("d"), at=7, message_id="msg_3", usage=third),
        )

        self.assert_measured({
            "requests": "3",
            "latest context tokens": "4021",
            "peak context tokens": "9605",
            "input tokens": str(543 + 9605 + 4021),
            "output tokens": "94",
        })

    def test_given_two_responses_with_equal_usage_when_digested_then_both_count(self):
        same = usage(1, 2, 3, 4)
        self.write(
            user("start"),
            assistant(text("a"), at=1, message_id="msg_1", usage=same),
            assistant(text("b"), at=2, message_id="msg_2", usage=same),
        )

        self.assert_measured({"requests": "2", "input tokens": "12", "output tokens": "8"})

    def test_given_no_usage_when_digested_then_every_token_measurement_is_unknown(self):
        self.write(user("start"), assistant(text("a"), at=1))

        self.assert_measured({
            "requests": "1",
            "latest context tokens": "unknown",
            "peak context tokens": "unknown",
            "input tokens": "unknown",
            "output tokens": "unknown",
        })

    def test_given_human_harness_and_tool_entries_when_digested_then_only_human_text_counts_as_user_turns(self):
        self.write(
            user("plain string"),
            user([text("text block")], at=1),
            user("human origin", at=2, origin={"kind": "human"}),
            user("flags are false", at=3, isMeta=False, isCompactSummary=False),
            user("meta", at=4, isMeta=True),
            user("summary", at=5, isCompactSummary=True),
            user("notification", at=6, origin={"kind": "task-notification"}),
            user([text("meta block")], at=7, isMeta=True, origin={"kind": "human"}),
            assistant(call("t1", command="ls"), at=8),
            user([result("t1", "tool output")], at=9),
            user([result("t9", [text("list-form output")])], at=10),
            user([result("t8", "output"), text("typed beside a result")], at=11),
        )

        output = self.digest()

        self.assert_measured({"user turns": "5"}, output)
        self.assertEqual(
            [(1, "user"), (2, "user"), (3, "user"), (4, "user"), (5, "harness"), (6, "harness"), (7, "harness"),
             (8, "harness"), (9, "call"), (12, "user")],
            keys(timeline(output)),
        )

    def test_given_an_origin_other_than_human_when_digested_then_the_text_is_harness(self):
        kinds = ("cron", "peer-session", "Human", "", 7)
        self.write(user("typed", origin={"kind": "human"}), *(user("sent", origin={"kind": kind}) for kind in kinds))

        output = self.digest()

        self.assert_measured({"user turns": "1"}, output)
        self.assertEqual(["user"] + ["harness"] * len(kinds), [item["kind"] for item in timeline(output)])

    def test_given_out_of_order_timestamps_when_digested_then_elapsed_and_gaps_use_the_latest_time_seen(self):
        self.write(
            user("one", at=600),
            # Earlier than the first entry, so elapsed time starts here.
            assistant(text("two"), at=0),
            user("three", at=1000),
            assistant(text("four"), at=700),
            user("five", at=1250),
            assistant(text("six"), at=900),
        )

        output = self.digest()

        self.assert_measured({"elapsed seconds": "1250", "gaps of 5 minutes or more": "1"}, output)
        gap = self.only_item(output, "gap")
        self.assertEqual(("3", "400 seconds"), (gap["line"], gap["body"]))

    def test_given_blank_lines_when_digested_then_they_are_not_skipped_entries_but_keep_their_line_numbers(self):
        self.write("", user("first"), "   ", "\t", "{malformed", user("second", at=1), "")

        output = self.digest()

        self.assert_measured({"skipped entries": "1"}, output)
        self.assertEqual([(2, "user"), (6, "user")], keys(timeline(output)))

    def test_given_other_entry_types_outside_the_conversation_when_digested_then_elapsed_ignores_them(self):
        self.write(
            {"type": "attachment", "timestamp": stamp(-500)},
            user("start"),
            assistant(text("end"), at=125),
            {"type": "cost-state", "timestamp": stamp(9000)},
        )

        self.assert_measured({"elapsed seconds": "125", "gaps of 5 minutes or more": "0"})

    def test_given_no_usable_timestamp_when_digested_then_elapsed_is_unknown_and_times_are_omitted(self):
        without = user("no timestamp")
        del without["timestamp"]
        self.write(without, {**user("bad timestamp"), "timestamp": "yesterday"})

        output = self.digest()

        self.assert_measured({"elapsed seconds": "unknown"}, output)
        self.assertEqual(["L1 user: no timestamp", "L2 user: bad timestamp"], section(output, "## Timeline"))

    def test_given_malformed_lines_and_unknown_types_when_digested_then_only_malformed_lines_are_skipped(self):
        self.write(
            '{"type": "user", "message": ',
            "[1, 2]",
            user("first"),
            "null",
            '"text"',
            {"type": "never-seen-before", "payload": [1]},
            {"no": "type"},
            "17",
            user("second", at=1),
        )

        output = self.digest()

        self.assert_measured({"skipped entries": "5", "user turns": "2"}, output)
        self.assertEqual([(3, "user"), (9, "user")], keys(timeline(output)))


class TimelineTest(DigestTestCase):
    def test_given_each_kind_of_entry_when_digested_then_items_carry_line_time_and_label(self):
        self.write(
            {"type": "mode", "mode": "normal"},
            user("Add the export"),
            assistant({"type": "thinking", "thinking": "private reasoning"}, at=1),
            assistant(text("I will look."), at=2),
            assistant(call("t1", "Grep", pattern="export", path="src"), at=3),
            user([result("t1", "successful output")], at=4),
            user("reminder", at=65, isMeta=True),
        )

        output = self.digest()

        lines = section(output, "## Timeline")
        self.assertEqual("L2 02:08:00 user: Add the export", lines[0])
        self.assertEqual("L4 02:08:02 assistant: I will look.", lines[1])
        self.assertTrue(lines[2].startswith("L5 02:08:03 call Grep: "), lines[2])
        self.assertEqual({"pattern": "export", "path": "src"}, json.loads(lines[2].split("Grep: ", 1)[1]))
        self.assertEqual("L7 02:09:05 harness: reminder", lines[3])
        self.assertEqual(4, len(lines), output)
        self.assertNotIn("private reasoning", output)
        self.assertNotIn("successful output", output)

    def test_given_timestamps_with_an_offset_when_digested_then_times_print_in_utc(self):
        self.write(
            {**user("east"), "timestamp": "2026-12-23T04:08:00.000+02:00"},
            {**user("west"), "timestamp": "2026-12-22T21:08:09-05:00"},
        )

        output = self.digest()

        self.assertEqual(["L1 02:08:00 user: east", "L2 02:08:09 user: west"], section(output, "## Timeline"))
        self.assert_measured({"elapsed seconds": "9"}, output)

    def test_given_control_characters_when_digested_then_each_becomes_a_space(self):
        # ESC, BEL, NUL, DEL and the single-character CSI.
        raw = "a\x1b[31mb\x07c\x00d\x7fe\x9bf"
        self.write(
            user(raw),
            user(raw, isMeta=True),
            assistant(text(raw)),
            assistant(call("t1", command=raw)),
            user([result("t1", raw, is_error=True)]),
        )

        output = self.digest()

        self.assertNotRegex(output, r"[\x00-\x09\x0b-\x1f\x7f-\x9f]")
        bodies = {item["kind"]: item["body"] for item in timeline(output)}
        for kind in ("user", "harness", "assistant", "failed"):
            self.assertEqual("a [31mb c d e f", bodies[kind], kind)

    def test_given_text_and_a_call_in_one_entry_when_digested_then_both_items_name_its_line(self):
        self.write(user("go"), assistant(text("Running it."), call("t1", command="ls"), at=1))

        self.assertEqual([(1, "user"), (2, "assistant"), (2, "call")], keys(timeline(self.digest())))

    def test_given_a_unicode_line_separator_when_digested_then_line_numbers_match_the_file(self):
        # The separator is legal unescaped in JSON and does not end a line of the file.
        self.write(user("one\u2028two\u0085three"), user("last", at=1))

        items = timeline(self.digest())

        self.assertEqual([(1, "user"), (2, "user")], keys(items))

    def test_given_newlines_in_every_kind_of_text_when_digested_then_each_item_stays_on_one_line(self):
        broken = "before\n## Timeline\nafter"
        self.write(
            user(broken),
            user(broken, at=1, isMeta=True),
            assistant(text(broken), at=2),
            assistant(call("t1", command=broken), at=3),
            user([result("t1", broken, is_error=True)], at=4),
        )

        items = timeline(self.digest())

        self.assertEqual(["user", "harness", "assistant", "call", "failed"], [item["kind"] for item in items])
        for item in items:
            if item["kind"] != "call":
                self.assertEqual("before ## Timeline after", item["body"])

    def test_given_text_at_and_beyond_each_limit_when_digested_then_only_the_longer_text_is_shortened(self):
        limits = {
            "user": (2000, lambda value: user(value)),
            "harness": (300, lambda value: user(value, isMeta=True)),
            "assistant": (800, lambda value: assistant(text(value))),
            "mid-turn user": (2000, lambda value: queued(value)),
            "mid-turn harness": (300, lambda value: queued(value, isMeta=True)),
        }
        for name, (limit, build) in limits.items():
            with self.subTest(text=name):
                exact, beyond = numbered_words(limit), numbered_words(limit * 2)
                # The first entry makes the transcript a conversation whichever entries follow.
                self.write(assistant(call("t1", command="ls")), build(exact), build(beyond))

                items = timeline(self.digest())

                self.assertEqual([1, 2, 3], [int(item["line"]) for item in items])
                kept, shortened = [item["body"] for item in items[1:]]

                self.assertEqual(exact, kept)
                self.assertIn("…", shortened)
                body = shortened.replace("…", "").rstrip()
                self.assertTrue(beyond.startswith(body), shortened[-40:])
                self.assertLessEqual(len(body), limit)
                self.assertGreaterEqual(len(body), limit - 10)

    def test_given_a_long_call_input_when_digested_then_it_is_shortened(self):
        self.write(user("go"), assistant(call("t1", "Write", content=numbered_words(5000)), at=1))

        body = self.only_item(self.digest(), "call")["body"]

        self.assertIn("…", body)
        self.assertIn("00000 00001", body)
        self.assertLessEqual(len(body.replace("…", "")), 200)
        self.assertGreaterEqual(len(body), 190)

    def test_given_a_long_failure_when_digested_then_the_end_of_its_text_is_kept(self):
        long_text = numbered_words(3000)
        for name, content in {"string": long_text, "list": [text(long_text)]}.items():
            with self.subTest(form=name):
                self.write(
                    user("go"),
                    assistant(call("t1", "Bash", command="test"), at=1),
                    user([result("t1", content, is_error=True)], at=2),
                )

                item = self.only_item(self.digest(), "failed")

                self.assertEqual("Bash", item["tool"])
                self.assertIn("…", item["body"])
                body = item["body"].replace("…", "").strip()
                self.assertTrue(long_text.endswith(body), item["body"][:40])
                self.assertLessEqual(len(body), 500)
                self.assertGreaterEqual(len(body), 490)

    def test_given_mixed_results_in_one_entry_when_digested_then_only_true_errors_fail_under_their_own_tool(self):
        self.write(
            user("go"),
            assistant(call("t1", "Bash", command="a"), at=1),
            assistant(call("t2", "Edit", file_path="b"), at=2),
            assistant(call("t3", "Read", file_path="c"), at=3),
            user([
                result("t3", "null is no failure", is_error=None),
                result("t2", [text("edit"), {"type": "image"}, text("broke")], is_error=True),
                {"type": "tool_result", "tool_use_id": "t1", "content": "no flag"},
                result("t-lost", "orphan broke", is_error=True),
            ], at=4),
        )

        output = self.digest()

        self.assert_measured({"failed tool calls": "2"}, output)
        failures = [item for item in timeline(output) if item["kind"] == "failed"]
        self.assertEqual([("5", "Edit"), ("5", "unknown")], [(item["line"], item["tool"]) for item in failures])
        self.assertRegex(failures[0]["body"], r"edit\s*broke")
        self.assertEqual("orphan broke", failures[1]["body"])

    def test_given_a_compaction_when_digested_then_it_is_counted_and_its_summary_is_harness_text(self):
        self.write(
            user("start"),
            {"type": "system", "subtype": "turn_duration", "timestamp": stamp(1)},
            compact_boundary(at=2),
            user("This session continues", at=3, isCompactSummary=True),
            user("carry on", at=4),
        )

        output = self.digest()

        self.assert_measured({"compactions": "1", "user turns": "2"}, output)
        self.assertEqual(
            [(1, "user"), (3, "compaction"), (4, "harness"), (5, "user")], keys(timeline(output)))

    def test_given_waits_around_five_minutes_when_digested_then_a_gap_starts_at_300_seconds(self):
        self.write(user("one"), user("two", at=299), user("three", at=599), assistant(text("four"), at=1859))

        output = self.digest()

        self.assert_measured({"gaps of 5 minutes or more": "2"}, output)
        self.assertEqual(
            [(1, "user"), (2, "user"), (3, "gap"), (3, "user"), (4, "gap"), (4, "assistant")],
            keys(timeline(output)),
        )
        self.assertEqual(
            ["300 seconds", "1260 seconds"],
            [item["body"] for item in timeline(output) if item["kind"] == "gap"],
        )

    def test_given_a_wait_that_ends_in_an_omitted_result_when_digested_then_the_gap_is_still_shown(self):
        self.write(
            user("go"),
            assistant(call("t1", command="slow"), at=1),
            # Another entry type halfway does not split the wait between two conversation entries.
            {"type": "progress", "timestamp": stamp(200)},
            user([result("t1", "ok")], at=401),
        )

        output = self.digest()

        self.assertEqual([(1, "user"), (2, "call"), (4, "gap")], keys(timeline(output)))
        self.assertEqual("400 seconds", self.only_item(output, "gap")["body"])


class LocalCommandTest(DigestTestCase):
    """Commands that the user ran in the session, whose text and output are both stored as user entries."""

    def assert_label(self, kind, content):
        self.write(user("start"), user(content, at=1))

        output = self.digest()

        self.assertEqual([(1, "user"), (2, kind)], keys(timeline(output)))
        self.assert_measured({"user turns": "2" if kind == "user" else "1"}, output)

    def test_given_command_output_when_digested_then_it_is_harness_text(self):
        for content in (
            "<local-command-stdout>Set model to Opus</local-command-stdout>",
            "<local-command-stdout></local-command-stdout>",
            "<local-command-stderr>Unknown command</local-command-stderr>",
            "<bash-stdout>one\ntwo</bash-stdout><bash-stderr></bash-stderr>",
            "<bash-stderr>not found</bash-stderr>",
            [text("<bash-stdout>block form</bash-stdout><bash-stderr></bash-stderr>")],
        ):
            with self.subTest(content=content):
                self.assert_label("harness", content)

    def test_given_a_message_that_mentions_an_output_tag_when_digested_then_it_is_a_user_turn(self):
        for tag in ("local-command-stdout", "local-command-stderr", "bash-stdout", "bash-stderr"):
            with self.subTest(tag=tag):
                self.assert_label("user", f"Why does <{tag}>text</{tag}> count as my turn?")

    def test_given_a_command_the_user_typed_when_digested_then_it_is_a_user_turn(self):
        for content in (
            "<command-name>/model</command-name>\n<command-message>model</command-message>\n"
            "<command-args>opus</command-args>",
            "<command-message>review</command-message>\n<command-name>/review</command-name>",
            "<bash-input>git status</bash-input>",
        ):
            with self.subTest(content=content):
                self.assert_label("user", content)


class MidTurnMessageTest(DigestTestCase):
    def assert_labels(self, expected, *messages):
        """Check one label per message. A message that prints nothing has the label None."""
        self.write(assistant(text("working")), *messages)

        output = self.digest()

        labels = {line: kind for line, kind in keys(timeline(output)) if line > 1}
        self.assertEqual(list(expected), [labels.get(line) for line in range(2, len(messages) + 2)], output)
        self.assert_measured({"user turns": str(list(expected).count("user"))}, output)
        return output

    def test_given_text_sent_while_the_agent_works_when_digested_then_it_is_a_user_turn(self):
        without_mode = queued("no mode", at=4)
        del without_mode["attachment"]["commandMode"]

        output = self.assert_labels(
            ["user"] * 5,
            queued("use the other file", at=2),
            queued([text("block form")], at=3),
            without_mode,
            queued("human attachment", at=5, origin={"kind": "human"}),
            queued("human entry", at=6, entry={"origin": {"kind": "human"}}, isMeta=False),
        )

        self.assertEqual(
            ["L2 02:08:02 user: use the other file", "L3 02:08:03 user: block form"],
            section(output, "## Timeline")[1:3],
        )

    def test_given_queued_text_not_typed_by_the_user_when_digested_then_it_is_harness_text(self):
        other = {"kind": "task-notification"}

        self.assert_labels(
            ["harness"] * 5,
            queued("a", commandMode="task-notification"),
            queued("b", isMeta=True),
            queued("c", entry={"isMeta": True}),
            queued("d", origin=other),
            queued("e", entry={"origin": other}),
        )

    def test_given_two_origins_when_digested_then_the_attachment_decides(self):
        human, other = {"kind": "human"}, {"kind": "peer-session"}

        self.assert_labels(
            ["user", "harness"],
            queued("a", origin=human, entry={"origin": other}),
            queued("b", origin=other, entry={"origin": human}),
        )

    def test_given_repeats_other_attachments_or_no_text_when_digested_then_they_are_ignored(self):
        output = self.assert_labels(
            [None, "user", None, None, None],
            {"type": "queue-operation", "operation": "enqueue", "timestamp": stamp(2), "content": "stop"},
            queued("stop", at=3),
            queued("stop", at=4, type="environment"),
            queued("", at=5),
            queued([{"type": "image"}], at=6),
        )

        self.assertEqual(1, output.count("stop"))
        self.assert_measured({"skipped entries": "0"}, output)

    def test_given_waits_around_mid_turn_messages_when_digested_then_they_count_as_conversation(self):
        self.write(
            user("start"),
            queued("from the user", at=400),
            queued("from the harness", at=800, isMeta=True),
            assistant(text("last reply"), at=1000),
            queued("the end", at=1100),
        )

        output = self.digest()

        # Without the messages there would be a single gap of 1000 seconds.
        self.assert_measured({"elapsed seconds": "1100", "gaps of 5 minutes or more": "2"}, output)
        self.assertEqual(
            [(1, "user"), (2, "gap"), (2, "user"), (3, "gap"), (3, "harness"), (4, "assistant"), (5, "user")],
            keys(timeline(output)),
        )


class UnexpectedShapeTest(DigestTestCase):
    def test_given_a_missing_or_wrongly_typed_field_when_digested_then_the_rest_is_still_reported(self):
        wrong = ({"nested": []}, ["x"], 7, None, "x", True)
        shapes = {
            "type is a list": [{**user("x"), "type": ["user"]}],
            "message missing": [{"type": "user"}, {"type": "assistant"}],
            "timestamp": [{**user("x"), "timestamp": value} for value in (*wrong, "2026-12-23T02:08:00", "")],
            "message": [{"type": kind, "message": value} for kind in ("user", "assistant") for value in wrong],
            "content": [build for value in wrong for build in (user(value), {
                "type": "assistant", "message": {"id": "msg_x", "content": value}})],
            "blocks": [user(list(wrong)), assistant(*wrong)],
            "text": [entry for value in wrong for entry in (
                user([{"type": "text", "text": value}]), assistant({"type": "text", "text": value}))],
            "block type": [entry for value in wrong for entry in (user([{"type": value}]), assistant({"type": value}))],
            "bare blocks": [user([{"type": "text"}, {"type": "tool_result", "is_error": True}]),
                            assistant({"type": "text"}, {"type": "tool_use"}, {})],
            "tool call": [assistant({"type": "tool_use", "id": value, "name": value, "input": value})
                          for value in wrong],
            "tool result": [user([{"type": "tool_result", "tool_use_id": value, "is_error": True, "content": value}])
                            for value in wrong],
            "result blocks": [user([result("t1", [*wrong, {"type": "text"}, {"type": "text", "text": 7}], True)])],
            "message id": [assistant(text("x"), message_id=value, usage=usage(1, 1, 1, 1)) for value in wrong],
            "usage": [assistant(text("x"), message_id=f"m{index}", usage=value) for index, value in enumerate(wrong)],
            "token counts": [assistant(text("x"), message_id=f"m{index}", usage=usage(value, value, value, value))
                             for index, value in enumerate((*wrong, 1.5))],
            "origin": [user("x", origin=value) for value in (*wrong, {}, {"kind": ["human"]})],
            "flags": [user("x", isMeta=value, isCompactSummary=value) for value in wrong],
            "attachment": [{"type": "attachment", "attachment": value} for value in wrong],
            "queued prompt": [queued(value) for value in (*wrong, [{"type": "text", "text": 7}])],
            "queued fields": [queued("x", commandMode=value, origin=value, isMeta=value, entry={"origin": value})
                              for value in wrong],
            "subtype": [{"type": "system", "subtype": value} for value in wrong],
            "half of a surrogate pair": ['{"type": "user", "message": {"content": "cut \\ud83d"}}'],
        }
        for name, entries in shapes.items():
            with self.subTest(shape=name):
                self.write(user("before"), *entries, user("after", at=1))

                output = self.digest()

                lines = section(output, "## Timeline")
                self.assertEqual("L1 02:08:00 user: before", lines[0])
                self.assertEqual(f"L{len(entries) + 2} 02:08:01 user: after", lines[-1])
                self.assert_measured({"skipped entries": "0"}, output)

    def test_given_missing_token_fields_when_digested_then_the_present_ones_are_summed(self):
        self.write(user("go"), assistant(text("a"), at=1, usage={"input_tokens": 12, "output_tokens": 3}))

        self.assert_measured({
            "latest context tokens": "12", "peak context tokens": "12", "input tokens": "12", "output tokens": "3",
        })

    def test_given_invalid_utf8_when_digested_then_the_bytes_are_replaced_and_the_entry_is_kept(self):
        self.write(user("before"))
        with self.transcript.open("ab") as stream:
            stream.write(b'{"type": "user", "message": {"content": "cut \xff here"}}\n')

        output = self.digest()

        self.assert_measured({"skipped entries": "0", "user turns": "2"}, output)
        self.assertEqual("L2 user: cut \ufffd here", section(output, "## Timeline")[1])


class SubagentTest(DigestTestCase):
    def setUp(self):
        super().setUp()
        self.write(user("go"), assistant(text("a"), at=1, message_id="main", usage=usage(1, 1, 1, 1)))

    def place_agent(self, name, *entries, meta=None, transcript=None):
        directory = (transcript or self.transcript).with_suffix("") / "subagents"
        path = self.write(*entries, path=directory / f"agent-{name}.jsonl")
        if meta is not None:
            content = meta if isinstance(meta, str) else json.dumps(meta)
            path.with_name(f"agent-{name}.meta.json").write_text(content, encoding="utf-8")
        return path

    def line_for(self, output, name):
        lines = [line for line in section(output, "## Subagents") if f"agent-{name}.jsonl" in line]
        self.assertEqual(1, len(lines), output)
        return lines[0]

    def assert_numbers(self, line, *numbers):
        for number in numbers:
            self.assertRegex(line, rf"(?<![\w-]){number}(?![\w-])")

    def working_entries(self):
        first, second = usage(1000, 200, 30, 611), usage(2000, 400, 60, 222)
        return (
            user("assigned task"),
            assistant(call("s1", command="a"), message_id="sub_1", usage=first, at=1),
            assistant(call("s2", command="b"), message_id="sub_1", usage=first, at=2),
            user([result("s1", "broke", True), result("s2", "broke", True), result("s0", "broke", True)], at=3),
            assistant(text("done"), message_id="sub_2", usage=second, at=4),
        )

    def test_given_no_subagents_when_digested_then_the_section_says_none(self):
        self.assertEqual(["none"], section(self.digest(), "## Subagents"))

    def test_given_a_subagent_with_metadata_when_digested_then_its_line_has_its_own_totals(self):
        self.place_agent("b1", *self.working_entries(), meta={
            "agentType": "plugin:implementer", "description": "Build the exporter", "model": "claude-sonnet-5-6"})

        output = self.digest()

        line = self.line_for(output, "b1")
        for expected in ("plugin:implementer", "Build the exporter", "claude-sonnet-5-6"):
            self.assertIn(expected, line)
        self.assert_numbers(line, 2, 3690, 833, 3)
        # The main session's figures stay its own.
        self.assert_measured({
            "requests": "1", "input tokens": "3", "output tokens": "1", "failed tool calls": "0", "user turns": "1",
        }, output)
        self.assertNotIn("assigned task", output)

    def test_given_missing_or_unusable_metadata_when_digested_then_it_reads_unknown(self):
        for name, meta in {
            "absent": None, "malformed": "{", "not an object": "[]", "empty": {},
        }.items():
            with self.subTest(meta=name):
                self.place_agent("a1", *self.working_entries(), meta=meta)

                line = self.line_for(self.digest(), "a1")

                self.assertGreaterEqual(line.count("unknown"), 3, line)
                self.assert_numbers(line, 3690, 833)

    def test_given_wrongly_typed_metadata_when_digested_then_the_line_still_has_its_totals(self):
        self.place_agent("a1", *self.working_entries(), meta={"agentType": 7, "description": ["x"], "model": {}})

        self.assert_numbers(self.line_for(self.digest(), "a1"), 3690, 833)

    def test_given_metadata_with_newlines_when_digested_then_the_subagent_keeps_one_line(self):
        self.place_agent("a1", *self.working_entries(), meta={"agentType": "Explore", "description": "one\ntwo"})

        self.assertEqual(1, len(section(self.digest(), "## Subagents")))

    def test_given_an_unreadable_subagent_when_digested_then_it_is_named_and_the_others_are_reported(self):
        self.place_agent("c3", *self.working_entries())
        self.place_agent("a1", *self.working_entries())
        subagents = self.transcript.with_suffix("") / "subagents"
        (subagents / "agent-b2.jsonl").mkdir()
        (subagents / "notes.jsonl").write_text("{}\n", encoding="utf-8")

        output = self.digest()

        lines = section(output, "## Subagents")
        self.assertEqual(3, len(lines), output)
        self.assertEqual(
            ["agent-a1.jsonl", "agent-b2.jsonl", "agent-c3.jsonl"],
            [re.search(r"agent-\w+\.jsonl", line).group() for line in lines],
        )
        statement = lines[1].replace(str(subagents), "").replace("agent-b2.jsonl", "")
        self.assertRegex(statement, r"(?i)read|open|error")
        self.assert_numbers(lines[2], 3690, 833)

    def test_given_a_session_id_when_digested_then_subagents_are_found_beside_its_transcript(self):
        path = self.config / "projects/project-a" / f"{SESSION_ID}.jsonl"
        self.write(user("go"), path=path)
        self.place_agent("a1", *self.working_entries(), transcript=path)

        self.assert_numbers(self.line_for(self.digest(SESSION_ID), "a1"), 3690, 833)

    def place_agents(self, count, description):
        """Place agents beside a session whose timeline alone exceeds the default cap. Return their file names."""
        self.write(*(user(f"turn {number} " + "z" * 1900, at=number) for number in range(45)))
        meta = {"agentType": "Explore", "description": description}
        return [self.place_agent(f"{number:03d}", user("task"), meta=meta).name for number in range(count)]

    def test_given_many_subagents_when_digested_then_the_timeline_remains_and_the_omitted_ones_are_counted(self):
        for length in (40, 300):
            with self.subTest(description_length=length):
                names = self.place_agents(400, "d" * length)

                output = self.digest()

                self.assertLessEqual(len(output), DEFAULT_CAP)
                self.assertTrue("\n## Timeline\n" in output, "the subagent list left no room for the timeline")
                self.assertTrue(timeline(output), "the timeline has no items")
                lines = section(output, "## Subagents")
                listed = [name for name in names if any(name in line for line in lines)]
                notices = [line for line in lines if not re.search(r"agent-\d+\.jsonl", line)]
                self.assertEqual(1, len(notices), notices)
                self.assertIn(str(len(names) - len(listed)), re.findall(r"\d+", notices[0]))

    def test_given_a_few_subagents_when_the_cap_binds_then_each_is_listed_without_an_omission_notice(self):
        names = self.place_agents(13, "d" * 40)

        output = self.digest()

        listed = [re.search(r"agent-\d+\.jsonl|$", line).group() for line in section(output, "## Subagents")]
        self.assertEqual(names, listed)
        self.assertTrue(timeline(output))


class CapTest(DigestTestCase):
    # The order in which the contract gives up the items of `write_every_class`.
    DROP_ORDER = [
        (3, "call"), (11, "call"),
        (2, "assistant"), (10, "assistant"),
        (5, "harness"), (9, "harness"),
        (1, "user"), (6, "failed"), (7, "user"), (8, "compaction"), (10, "gap"), (13, "user"),
    ]

    def write_every_class(self):
        filler = "word " * 24 + "end"
        self.write(
            user(filler),
            assistant(text(filler), at=1),
            assistant(call("t1", command=filler), at=2),
            user([result("t1", "ok")], at=3),
            user(filler, at=4, isMeta=True),
            user([result("t-lost", filler, is_error=True)], at=5),
            user(filler, at=6),
            compact_boundary(at=7),
            user(filler, at=8, isCompactSummary=True),
            assistant(text(filler), at=700),
            assistant(call("t2", command=filler), at=701),
            user([result("t2", "ok")], at=702),
            user(filler, at=703),
        )

    def omitted_count(self, output):
        lines = output.split("\n")
        notice = lines[lines.index("## Timeline") + 1]
        self.assertTrue(notice.startswith("omitted:"), notice)
        return int(re.search(r"\d+", notice).group())

    def test_given_a_cap_at_the_digest_length_when_digested_then_nothing_is_dropped_until_one_less(self):
        self.write_every_class()
        full = self.digest()
        self.assertCountEqual(self.DROP_ORDER, keys(timeline(full)))

        at_cap = self.digest(self.transcript, "--max-chars", len(full))
        below_cap = self.digest(self.transcript, "--max-chars", len(full) - 1)

        self.assertEqual(full, at_cap)
        self.assertLess(len(below_cap), len(full))
        self.assertGreaterEqual(self.omitted_count(below_cap), 1)

    def test_given_shrinking_caps_when_digested_then_items_go_in_the_stated_order_and_only_as_needed(self):
        self.write_every_class()
        full = self.digest()
        full_items = timeline(full)
        length_of = dict(zip(keys(full_items), (len(item.group()) + 1 for item in full_items)))
        before_timeline = full.index("## Timeline")
        dropped_counts = []

        for cap in range(before_timeline + 150, len(full), 85):
            with self.subTest(cap=cap):
                output = self.digest(self.transcript, "--max-chars", cap)

                kept = keys(timeline(output))
                dropped = len(self.DROP_ORDER) - len(kept)
                dropped_counts.append(dropped)
                self.assertLessEqual(len(output), cap)
                self.assertEqual(full[:before_timeline], output[:before_timeline])
                self.assertEqual([key for key in keys(full_items) if key in self.DROP_ORDER[dropped:]], kept)
                self.assertEqual(dropped, self.omitted_count(output))
                # The last item given up would not have fit. Allow for a change in the omission notice.
                if dropped > 1:
                    self.assertGreater(len(output) + length_of[self.DROP_ORDER[dropped - 1]] + 5, cap)

        self.assertLessEqual(min(dropped_counts), 3)
        self.assertGreaterEqual(max(dropped_counts), 9)

    def assert_survivors(self, expected, *entries):
        """Leave room for the expected items only and check that they are the ones kept.

        Every other item must be longer than the omission notice for the arithmetic to hold.
        """
        self.write(*entries)
        full = self.digest()
        surplus = [len(item.group()) + 1 for item in timeline(full) if keys([item])[0] not in expected]
        self.assertGreater(min(surplus), 100)

        output = self.digest(self.transcript, "--max-chars", len(full) - sum(surplus) + 90)

        self.assertEqual(expected, keys(timeline(output)))

    def test_given_a_call_that_failed_when_the_cap_binds_then_its_line_outlasts_the_droppable_classes(self):
        filler = "word " * 30 + "end"
        self.assert_survivors(
            [(1, "user"), (2, "call"), (3, "failed"), (8, "user")],
            user(filler),
            assistant(call("t1", command=filler), at=1),
            user([result("t1", filler, is_error=True)], at=2),
            assistant(call("t2", command=filler), at=3),
            user([result("t2", "ok")], at=4),
            assistant(text(filler), at=5),
            user(filler, at=6, isMeta=True),
            user(filler, at=7),
        )

    def test_given_mid_turn_messages_when_the_cap_binds_then_they_drop_like_other_user_and_harness_text(self):
        filler = "word " * 30 + "end"
        self.assert_survivors(
            [(1, "user"), (4, "user")],
            queued(filler),
            queued(filler, at=1, isMeta=True),
            assistant(text(filler), at=2),
            user(filler, at=3),
        )

    def test_given_a_cap_below_the_first_two_sections_when_digested_then_the_output_is_cut_at_the_cap(self):
        self.write_every_class()
        full = self.digest()

        for cap in (1, 40, full.index("## Timeline") - 1, full.index("## Timeline") + 5):
            with self.subTest(cap=cap):
                output = self.digest(self.transcript, "--max-chars", cap)

                self.assertLessEqual(len(output), cap)
                self.assertTrue(full.startswith(output.rstrip("…\n")), output)
                self.assertGreaterEqual(len(output), min(cap, full.index("## Timeline")) - 5)

    def test_given_a_digest_beyond_the_default_cap_when_digested_then_the_oldest_user_turns_go(self):
        turns = 45
        self.write(*(user(f"turn {number} " + "z" * 1900, at=number) for number in range(1, turns + 1)))

        output = self.digest()

        self.assertLessEqual(len(output), DEFAULT_CAP)
        self.assertGreater(len(output), DEFAULT_CAP - 2100)
        kept = keys(timeline(output))
        self.assertEqual([(number, "user") for number in range(turns - len(kept) + 1, turns + 1)], kept)
        self.assertEqual(turns - len(kept), self.omitted_count(output))
        self.assert_measured({"user turns": str(turns)}, output)


class EntryTest(DigestTestCase):
    def test_given_a_line_number_when_an_entry_is_requested_then_only_that_entry_is_printed_indented(self):
        wanted = user([result("t1", "naïve — full text\nsecond line " + "y" * 3000, is_error=True)], extra={"kept": 1})
        self.write("{malformed", user("one\u2028two"), wanted, {"type": "mode", "mode": "normal"})

        output = self.digest(self.transcript, "--entry", 3)

        self.assertEqual(wanted, json.loads(output))
        self.assertRegex(output, r'\n +"type": "user"')
        self.assertEqual({"type": "mode", "mode": "normal"}, json.loads(self.digest(self.transcript, "--entry", 4)))

    def test_given_an_entry_longer_than_the_cap_when_requested_then_stdout_stays_within_it(self):
        self.write(user("q" * 90000))

        for arguments, cap in (((), DEFAULT_CAP), (("--max-chars", 100), 100)):
            with self.subTest(cap=cap):
                output = self.digest(self.transcript, "--entry", 1, *arguments)

                self.assertLessEqual(len(output), cap)
                self.assertGreater(len(output), cap - 100)
                self.assertTrue(output.startswith("{"), output[:20])

    def test_given_a_line_without_an_entry_when_requested_then_it_is_refused(self):
        self.write(user("one"), "{malformed", "[1]", user("two"))

        for number in (2, 3, 5, 0, -1):
            with self.subTest(number=number):
                self.assert_refused(self.transcript, "--entry", number)

    def test_given_a_non_numeric_entry_when_requested_then_it_is_a_usage_error(self):
        self.write(user("one"))
        self.digest()

        completed = self.run_digest(self.transcript, "--entry", "first")

        self.assertEqual((2, ""), (completed.returncode, completed.stdout))
        self.assertNotIn("Traceback", completed.stderr)


if __name__ == "__main__":
    unittest.main()
