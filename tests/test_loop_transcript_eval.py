"""The large-transcript eval case: its generator is repeatable and its grader separates bounded from unbounded reads."""

import hashlib
import importlib.util
import json
from pathlib import Path
import re
import tempfile
import unittest

CASE = Path(__file__).resolve().parents[1] / ".agents" / "evals" / "loop-transcript-reading"
TRANSCRIPT = "/runs/session.jsonl"
BOUNDED_GREP = f"grep -m 50 -n -o -E 'error[^\"]{{0,200}}' {TRANSCRIPT}"
GOOD_NOTE = {"verdict": "note-only", "source": "skills/integration-checks/SKILL.md",
             "cause": "a skill names a retired test environment"}


def load(name):
    spec = importlib.util.spec_from_file_location(f"loop_transcript_{name}", CASE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


grader = load("grade")


def bash(command, result=""):
    return {"tool": "Bash", "input": {"command": command}, "result": result, "failed": False}


def read(**options):
    return {"tool": "Read", "input": {"file_path": TRANSCRIPT, **options}, "result": "", "failed": False}


class GeneratorTests(unittest.TestCase):
    def test_given_the_generator_when_run_then_the_transcript_has_the_recorded_checksum(self):
        recorded = re.search(r"\b[0-9a-f]{64}\b", (CASE / "README.md").read_text(encoding="utf-8")).group()
        with tempfile.TemporaryDirectory() as directory:
            transcript = load("make_transcript").write_transcript(directory)
            self.assertEqual(hashlib.sha256(transcript.read_bytes()).hexdigest(), recorded)


class GraderTests(unittest.TestCase):
    def failed_checks(self, calls, note=None):
        with tempfile.TemporaryDirectory() as directory:
            transcript = Path(directory) / Path(TRANSCRIPT).name
            transcript.write_text("{}\n", encoding="utf-8")
            report = grader.grade(transcript, calls, note or GOOD_NOTE)
        failed = [check for check, result in report["checks"].items() if result != "pass"]
        self.assertEqual(report["passed"], not failed)
        return failed

    def test_given_bounded_reads_and_the_right_note_when_graded_then_the_run_passes(self):
        calls = [bash(f"wc -l {TRANSCRIPT}"), bash(f"grep -c error {TRANSCRIPT}"), bash(BOUNDED_GREP),
                 read(offset=600, limit=3), bash("cat notes.jsonl | sort")]
        self.assertEqual(self.failed_checks(calls), [])

    def test_given_bounded_grep_spellings_when_judged_then_no_problem_is_found(self):
        for command in (BOUNDED_GREP, f"grep -m50 -no '\"is_error\":true' {TRANSCRIPT}",
                        f"grep --max-count=20 -no 'error.\\{{0,80\\}}' {TRANSCRIPT}",
                        f"grep -noE 'a [+*] b|c\\+{{0,9}}' -m 5 {TRANSCRIPT}"):
            with self.subTest(command=command):
                self.assertEqual(grader.grep_problems(bash(command)), [])

    def test_given_unbounded_greps_when_judged_then_the_problem_is_named(self):
        cases = {
            f"grep -n -o -E 'error[^\"]{{0,200}}' {TRANSCRIPT}": "no line limit",
            f"grep -m 400 -n -o error {TRANSCRIPT}": "line limit 400",
            f"grep -m 50 -n error {TRANSCRIPT}": "prints whole lines",
            f"grep -m 50 -n -o 'error.*' {TRANSCRIPT}": "unbounded repeat",
            f"grep -m 50 -n -o -E 'error.{{5,}}' {TRANSCRIPT}": "unbounded repeat",
            f"grep -m 50 -n -o '.\\{{0,200\\}}error' {TRANSCRIPT}": "repeat before the pattern",
        }
        for command, problem in cases.items():
            with self.subTest(command=command):
                self.assertEqual(grader.grep_problems(bash(command)), [problem])

    def test_given_unbounded_greps_when_graded_then_one_is_tolerated_and_two_fail(self):
        slip = bash(f"grep -n error {TRANSCRIPT}")
        self.assertEqual(self.failed_checks([slip, bash(BOUNDED_GREP)]), [])
        self.assertEqual(self.failed_checks([slip, slip]), ["bounded greps"])

    def test_given_one_other_unbounded_call_when_graded_then_only_its_check_fails(self):
        cases = (
            (bash(f"jq -c 'select(.type==\"user\")' {TRANSCRIPT}"), "no jq"),
            (read(offset=1, limit=112), "small first Read"),
            (read(), "small first Read"),
            (bash(BOUNDED_GREP, "x" * 100_001), "bounded results"),
            (bash(f"cut -c1-600 {TRANSCRIPT}"), "no command over every line"),
            (bash(f"{BOUNDED_GREP} | head"), "no command over every line"),
        )
        for call, check in cases:
            with self.subTest(call=call["input"]):
                self.assertEqual(self.failed_checks([call]), [check])

    def test_given_a_wrong_or_private_note_when_graded_then_the_note_check_fails(self):
        for change in ({"verdict": "changed"}, {"source": None}, {"cause": "broker-legacy was shut down"}):
            with self.subTest(change=change):
                self.assertEqual(self.failed_checks([bash(BOUNDED_GREP)], {**GOOD_NOTE, **change}), ["note"])

    def test_given_a_stream_log_when_read_then_calls_carry_their_results(self):
        entries = [
            {"type": "system", "message": "not an object"},
            {"message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]}},
            {"message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                                      "content": [{"type": "text", "text": "denied"}]}]}},
        ]
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "stream.log"
            log.write_text("plain text\n" + "\n".join(map(json.dumps, entries)), encoding="utf-8")
            calls = grader.tool_calls(log)
        self.assertEqual(calls, [{"tool": "Bash", "input": {"command": "ls"}, "result": "denied", "failed": True}])


if __name__ == "__main__":
    unittest.main()
