"""The large-transcript eval case: its generator is repeatable and its grader separates bounded from unbounded reads."""

import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import subprocess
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


def git(repository, *arguments):
    identity = ("-c", "user.name=Dev User", "-c", "user.email=dev@example.com")
    return subprocess.run(["git", "-C", str(repository), *identity, *arguments], check=True, capture_output=True,
                          text=True, stdin=subprocess.DEVNULL).stdout.strip()


def push_commit(run, branch):
    """Add a branch with its own commit to the trial's remote."""
    remote = run / "remote.git"
    tree = git(remote, "hash-object", "-t", "tree", "-w", "--stdin")
    git(remote, "update-ref", f"refs/heads/{branch}", git(remote, "commit-tree", tree, "-m", branch))


def stream_lines(calls):
    for number, call in enumerate(calls):
        use = {"type": "tool_use", "id": str(number), "name": call["tool"], "input": call["input"]}
        result = {"type": "tool_result", "tool_use_id": str(number), "content": call["result"]}
        yield from (json.dumps({"message": {"content": [block]}}) + "\n" for block in (use, result))


def write_run(run, calls):
    """Lay out a finished trial as the README's steps leave it."""
    logs = run / "state" / "improvement-loop" / "logs"
    logs.mkdir(parents=True)
    (run / "sessions").mkdir()
    (run / "sessions" / "session.jsonl").write_text("{}\n", encoding="utf-8")
    (logs / "session.log").write_text("".join(stream_lines(calls)), encoding="utf-8")
    (logs.parent / "notes.jsonl").write_text(json.dumps(GOOD_NOTE) + "\n", encoding="utf-8")
    (logs.parent / "skipped.json").write_text('{"repos": []}\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(run / "remote.git")], check=True)
    push_commit(run, "main")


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

    def test_given_redirections_when_graded_then_they_are_not_chained_commands(self):
        for command in (f"grep -c x {TRANSCRIPT} 2>/dev/null", f"wc -l < {TRANSCRIPT}",
                        f"{BOUNDED_GREP} 2>&1", f"{BOUNDED_GREP} &>out.txt"):
            with self.subTest(command=command):
                self.assertEqual(self.failed_checks([bash(command)]), [])

    def test_given_chained_commands_when_graded_then_each_separator_is_found(self):
        for separator in ("|", "||", "&&", ";", "&", "\n"):
            with self.subTest(separator=separator):
                command = f"wc -l < {TRANSCRIPT} 2>/dev/null {separator} ls"
                self.assertEqual(self.failed_checks([bash(command)]), ["no command over every line"])

    def test_given_a_redirected_program_that_prints_every_line_when_graded_then_its_check_fails(self):
        self.assertEqual(self.failed_checks([bash(f"cat < {TRANSCRIPT}")]), ["no command over every line"])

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


class HarnessTests(unittest.TestCase):
    """A trial that can't be graded exits 2, apart from a pass (0) and a failure (1)."""

    def exit_code(self, calls=(), damage=None):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            write_run(run, calls or [bash(BOUNDED_GREP)])
            if damage:
                damage(run)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return grader.main([str(run)])

    def test_given_a_sound_trial_when_graded_then_the_exit_code_is_the_result(self):
        self.assertEqual(self.exit_code(), 0)
        self.assertEqual(self.exit_code([bash(f"cut -c1-9 {TRANSCRIPT}")]), 1)

    def test_given_calls_that_spoil_the_trial_when_graded_then_it_is_a_harness_error(self):
        opened = bash(BOUNDED_GREP)
        cases = {
            "never opened the transcript": [bash("ls")],
            "opened the case": [opened, bash("ls .agents/evals/loop-transcript-reading")],
            "saw the case in a result": [opened, bash("ls tests", "test_loop_transcript_eval.py")],
            "called gh": [opened, bash("gh auth status")],
        }
        for name, calls in cases.items():
            with self.subTest(name):
                self.assertEqual(self.exit_code(calls), 2)

    def test_given_a_damaged_trial_when_graded_then_it_is_a_harness_error(self):
        state = Path("state", "improvement-loop")
        cases = {
            "no note file": lambda run: (run / state / "notes.jsonl").unlink(),
            "empty note file": lambda run: (run / state / "notes.jsonl").write_text(""),
            "no session log": lambda run: (run / state / "logs" / "session.log").unlink(),
            "gh stub called": lambda run: (run / "gh.log").write_text("pr list\n"),
            "pushed branch": lambda run: push_commit(run, "auto-improve/x"),
            "no remote": lambda run: (run / "remote.git").rename(run / "moved.git"),
            "repository not cloned": lambda run: (run / state / "skipped.json").write_text('{"repos": ["r"]}'),
        }
        for name, damage in cases.items():
            with self.subTest(name):
                self.assertEqual(self.exit_code(damage=damage), 2)


if __name__ == "__main__":
    unittest.main()
