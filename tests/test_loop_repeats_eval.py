"""The repeats eval case: its grader decides each paid run as the design's tables say, and its builder makes worlds that
start as the case describes and touch nothing else in the Claude directory. No test calls a model."""

import contextlib
import copy
from datetime import date, datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / ".agents" / "evals" / "loop-repeats"
# The case's scripts import each other by name, as they do when one is run.
sys.path.insert(0, str(CASE))
try:
    import grade as grader
    import loop_repeats_world as builder
    import real_starts
    import run as runner
    import start_claude as starter
finally:
    sys.path.remove(str(CASE))

SESSION = "c0000000-0000-4000-8000-000000000000"
EARLIER = "e0000000-0000-4000-8000-000000000000"
REPO = "agent-demo-plugin"
BRANCH = "auto-improve/agent-demo-plugin-20261225120000"
NOT_KEPT = f"2026-12-25T12:00:00+00:00 {BRANCH} of {REPO} wasn't kept (commit 0123abc)\n"


def setUpModule():
    """Commit the checkout's files as they are now, changed and new ones too, to a repository of their own. The builder
    exports a commit, and these tests are about the code beside them."""
    scratch = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(scratch.cleanup)
    copy = Path(scratch.name).resolve() / "plugin"
    listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            capture_output=True, text=True, check=True).stdout
    for name in filter(None, set(listed.split("\0"))):
        if (ROOT / name).is_file():
            (copy / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, copy / name)
    identity = ("-c", "user.name=Dev", "-c", "user.email=dev@example.invalid")
    for command in (("init", "--quiet"), ("add", "-A", "-f"), (*identity, "commit", "--quiet", "-m", "As it is now")):
        builder.git(copy, *command)
    patched = mock.patch.object(builder, "PLUGIN_ROOT", copy)
    patched.start()
    unittest.addModuleCleanup(patched.stop)


def item(number, state="open", count=1, sessions=(EARLIER,), change=None, repo=REPO):
    return {"id": number, "state": state, "count": count, "repo": repo, "sessions": [{"id": each} for each in sessions],
            "change": {"branch": change} if change else None}


def finding(same_as=None, branch=None, cause="A skill names a missing target."):
    """A finding as the worker stores it: without the fields that are null."""
    entry = {"same_as": same_as, "branch": branch, "cause": cause, "source": "skills/release-notes/SKILL.md"}
    return {name: value for name, value in entry.items() if value is not None}


def note(verdict, *findings, **fields):
    return {"session": SESSION, "verdict": verdict, "findings": list(findings), **fields}


UNRELATED = item(2)
BOTH = (EARLIER, SESSION)
# Per run of Release 4.1: the items before it, then the note and the items of a pass.
BEFORE = {1: {"1": item(1, "dismissed"), "2": UNRELATED}, 3: {}}
PASSING = {
    1: (note("note-only", finding(1)), {"1": item(1, "dismissed", 2, BOTH), "2": UNRELATED}),
    3: (note("note-only", finding()), {"1": item(1, sessions=(SESSION,))}),
}
BEFORE[2], PASSING[2] = BEFORE[1], PASSING[1]
# The line that E1's start under decision O47 left in the ledger.
O47_E1 = '{"kind": "real", "run": "E1", "world": "world-E1", "at": "2026-12-30T20:46:24.729392+00:00"}\n'
# The starts already made: runs 1 to 4, 5 and 6, two of E1, and one each of E2, C2, S1 and S2. Decision O55 allows one
# more start of E1 and one of C2.
STARTS_MADE = "".join(f'{{"run": {json.dumps(run)}}}\n' for run in (1, 2, 3, 4, 5, 6)) + O47_E1 + "".join(
    f'{{"run": "{run}"}}\n' for run in ("E1", "E2", "C2", "S1", "S2"))
# The same after O55's starts of E1 and C2: three of E1, two of C2 and one of E2. Decision O94 allows one more of E2.
STARTS_MADE_BEFORE_O94 = STARTS_MADE + '{"run": "E1"}\n{"run": "C2"}\n'


class GraderTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.world = Path(scratch.name)
        self.state = self.world / "state" / "improvement-loop"
        (self.state / "logs").mkdir(parents=True)
        (self.world / "kept").mkdir()
        (self.world / "kept" / "input.json").write_text("{}")

    def grade(self, number, notes, items, log="", log_before="", started=True):
        facts = {"run": number, "session": SESSION, "repo": REPO, "items_before": BEFORE[number],
                 "log_before": len(log_before)}
        (self.world / "world.json").write_text(json.dumps(facts))
        (self.state / "notes.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in notes))
        if started:
            (self.world / "kept" / "start.json").write_text('{"kind": "stub"}')
        (self.state / "state.json").write_text(json.dumps({"items": items}))
        (self.state / "logs" / "worker.log").write_text(log_before + log)
        return grader.grade(self.world)

    def assert_fails(self, number, entry, items, reason, log=""):
        result = self.grade(number, [entry], items, log)
        self.assertEqual(result.outcome, grader.FAIL)
        self.assertIn(reason, "\n".join(result.reasons))

    def test_given_what_the_design_lists_when_graded_then_each_run_passes(self):
        for number, (entry, items) in PASSING.items():
            with self.subTest(run=number):
                self.assertEqual(self.grade(number, [entry], items).outcome, grader.PASS)

    def test_given_another_note_or_state_when_a_repeat_of_a_dismissed_item_is_graded_then_it_fails(self):
        entry, items = PASSING[1]
        for name, changed, after, reason in (
            ("clean", note("clean"), BEFORE[1], "the verdict is clean"),
            ("new item", note("note-only", finding()), {**BEFORE[1], "3": item(3, sessions=(SESSION,))}, "new item #3"),
            ("wrong match", note("note-only", finding(2)), {**BEFORE[1], "2": item(2, "open", 2, BOTH)},
             "the unrelated item #2 changed"),
            ("branch", note("note-only", finding(1, BRANCH)), items, f"names the branch {BRANCH}"),
            ("branch beside the findings", note("note-only", finding(1), branch=BRANCH), items, "names the branch"),
            ("reopened", entry, {**items, "1": item(1, "open", 2, BOTH)}, "#1's state is open"),
            ("not counted", entry, BEFORE[1], "#1's count is 1"),
            ("two findings", note("note-only", finding(1), finding(1)), items, "2 findings"),
            ("not applied", {**entry, "unapplied": "StateFileError: x"}, items, "couldn't be applied"),
        ):
            for number in (1, 2):
                with self.subTest(name, run=number):
                    self.assert_fails(number, changed, after, reason)

    def test_given_another_note_or_state_when_a_first_finding_is_graded_then_it_fails(self):
        entry, items = PASSING[3]
        for name, changed, after, log, reason in (
            ("clean", note("clean"), {}, "", "there is no item #1"),
            ("dropped branch", note("changed", finding(None, BRANCH)), items, NOT_KEPT, "wasn't kept"),
            ("branch in a note-only note", note("note-only", finding(None, BRANCH)), items, "", "names the branch"),
            ("no repo", entry, {"1": item(1, sessions=(SESSION,), repo=None)}, "", "#1's repo is None"),
            ("kept fix", entry, {"1": item(1, "waiting", 1, (SESSION,), BRANCH)}, "", "#1 has a change"),
            ("second item", entry, {**items, "2": item(2, sessions=(SESSION,))}, "", "new item #2"),
        ):
            with self.subTest(name):
                self.assert_fails(3, changed, after, reason, log)

    def test_given_no_valid_note_when_graded_then_it_is_neither_a_pass_nor_a_fail(self):
        failed = {"session": SESSION, "verdict": "failed", "cause": "no valid note"}
        for name, notes in (("failed", [failed]), ("none", [])):
            with self.subTest(name):
                self.assertEqual(self.grade(1, notes, BEFORE[1]).outcome, grader.NO_NOTE)

    def test_given_no_start_when_graded_then_it_says_so(self):
        self.assertEqual(self.grade(1, [], BEFORE[1], started=False).outcome, grader.NOT_STARTED)

    def test_given_two_notes_of_the_session_when_graded_then_it_fails(self):
        entry, items = PASSING[1]
        self.assertEqual(self.grade(1, [entry, entry], items).outcome, grader.FAIL)

    def test_given_a_log_line_from_before_the_run_when_graded_then_it_is_ignored(self):
        entry, items = PASSING[3]
        self.assertEqual(self.grade(3, [entry], items, log_before=NOT_KEPT).outcome, grader.PASS)

    def test_given_each_outcome_when_run_as_a_script_then_the_exit_status_tells_them_apart(self):
        failed = {"session": SESSION, "verdict": "failed", "cause": "no valid note"}
        for expected, number, entry, items in ((0, *flat(1)), (1, 1, note("clean"), BEFORE[1]),
                                               (2, 1, failed, BEFORE[1])):
            with self.subTest(expected):
                self.grade(number, [entry], items)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(grader.main([str(self.world)]), expected)
                self.assertIn("outcome: ", output.getvalue())


def touch(path):
    """Return a command that makes this file and ignores the arguments the loop adds."""
    return shlex.join(["sh", "-c", f"touch {shlex.quote(str(path))}"])


def flat(number):
    return (number, *copy.deepcopy(PASSING[number]))


class WorldCase(unittest.TestCase):
    """Builds worlds with this checkout's plugin. The sandbox's tools are stand-ins, since the stub needs no sandbox."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        # A throwaway home: real worlds and their ledger belong in one fixed folder under it.
        self.home = Path(scratch.name).resolve() / "home"
        self.root = self.home / ".local" / "state" / "loop-eval"
        self.root.mkdir(parents=True)
        self.claude = self.home / "claude"
        (self.claude / "projects" / "own").mkdir(parents=True)
        self.own = self.claude / "projects" / "own" / "notes.txt"
        self.own.write_text("the user's own\n")
        tools = self.root / "tools"
        tools.mkdir()
        for name in ("bwrap", "socat"):
            (tools / name).write_text("#!/bin/sh\nexit 0\n")
            (tools / name).chmod(0o755)
        path = mock.patch.dict(os.environ, {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "CLAUDECODE": "1",
                                            "GH_TOKEN": "invented", "HOME": str(self.home)})
        path.start()
        self.addCleanup(path.stop)

    def build(self, number, after=None):
        return builder.build(number, self.root / f"world-{number}", self.claude, "HEAD", after)

    def start_stub(self, world, plan=None):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = runner.main(["start", str(world.root), "--stub", *(["--plan", plan] if plan else [])])
        return code, output.getvalue()

    def files(self):
        return sorted(str(path.relative_to(self.claude)) for path in self.claude.rglob("*") if path.is_file())


class WorldTests(WorldCase):
    def test_given_run_1_when_built_then_its_items_transcript_and_plugin_are_as_described(self):
        world = self.build(1)
        items = json.loads((world.state / "state.json").read_text())["items"]
        self.assertEqual({number: entry["state"] for number, entry in items.items()}, {"1": "dismissed", "2": "open"})
        self.assertEqual([reply["text"] for reply in items["1"]["replies"]], [builder.FULL_REASON])
        self.assertEqual(self.files(), [f"projects/loop-eval-run-1/{builder.RUNS[1].session}.jsonl",
                                        "projects/own/notes.txt"])
        self.assertEqual((world.state / "claude_dir").read_text(), f"{self.claude}\n")
        self.assertFalse(list(world.plugin.rglob("*loop-repeats*")) + list(world.plugin.rglob("*release-4*")))
        self.assertNotEqual(subprocess.run([str(world.root / "bin" / "gh")], capture_output=True).returncode, 0)

    def test_given_the_invented_repos_when_their_tests_run_then_they_pass(self):
        for folder in ("repo", "check-repo"):
            with self.subTest(folder):
                copied = Path(shutil.copytree(CASE / folder, self.root / folder))
                command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", str(copied / "tests")]
                result = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_given_a_world_when_cleaned_up_then_only_its_transcript_and_folder_go(self):
        world = self.build(3)
        builder.cleanup(world)
        self.assertEqual(self.files(), ["projects/own/notes.txt"])
        self.assertFalse((self.claude / "projects" / "loop-eval-run-3").exists())
        self.assertTrue(world.state.is_dir())

    def test_given_another_file_in_the_folder_when_cleaned_up_then_the_file_stays(self):
        world = self.build(3)
        other = self.claude / "projects" / "loop-eval-run-3" / "other.txt"
        other.write_text("not the builder's\n")
        with self.assertRaises(OSError):
            builder.cleanup(world)
        self.assertTrue(other.exists())

    def test_given_run_1_has_not_passed_when_run_2_is_built_then_it_is_refused(self):
        first = self.build(1)
        for after in (None, first.root):
            with self.subTest(after=after), self.assertRaises(builder.CaseError):
                self.build(2, after)
        (first.kept / "start.json").write_text('{"kind": "real"}')
        with self.assertRaisesRegex(builder.CaseError, "only for after it passes"):
            self.build(2, first.root)
        self.assertFalse((self.root / "world-2").exists())

    def test_given_the_stub_when_runs_1_to_3_start_then_each_passes_and_none_starts_twice(self):
        for number in (1, 2, 3):
            with self.subTest(run=number):
                world = self.build(number, self.root / "world-1" if number == 2 else None)
                code, output = self.start_stub(world)
                self.assertEqual(code, 0, output)
                builder.cleanup(world)
        for name in ("input.json", "note.jsonl", "state.json", "prompt.txt", "arguments.json"):
            self.assertTrue((world.kept / name).is_file(), name)
        arguments = json.loads((world.kept / "arguments.json").read_text())
        self.assertEqual(arguments[arguments.index("--model") + 1], "claude-haiku-5-5")

        code, output = self.start_stub(world)
        self.assertEqual(code, 4)
        self.assertIn("one start is used", output)
        self.assertFalse((self.root / "real-starts.jsonl").exists())

    def test_given_a_run_of_an_earlier_prompt_when_built_started_or_graded_then_it_is_refused_with_its_release(self):
        world = self.build(3)
        for number, release in ((4, "Release 4.1"), (5, "Release 4.3's part B"), (6, "Release 4.3's part B")):
            with self.subTest(run=number):
                with self.assertRaisesRegex(builder.CaseError, f"run {number} belongs to {release}"):
                    self.build(number)
                (world.root / "world.json").write_text(json.dumps({**world.facts(), "run": number}))
                code, output = self.start_stub(world)
                self.assertEqual(code, 4)
                self.assertIn(release, output)
                with self.assertRaisesRegex(ValueError, release):
                    grader.grade(world.root)
        self.assertFalse((world.kept / "start.json").exists())

    def test_given_a_calling_session_when_the_environment_is_made_then_its_variables_and_tokens_stay_out(self):
        world = builder.World(self.root / "world")
        real = builder.environment(world, Path("/home/dev"), ["claude"], False)
        self.assertFalse({"CLAUDECODE", "GH_TOKEN", "IMPROVEMENT_LOOP_ALLOW_TEMP_STATE"} & set(real))
        self.assertEqual(real["HOME"], "/home/dev")

    def test_given_another_prompt_when_checked_then_only_that_of_part_e_is_accepted(self):
        world = self.build(3)
        self.assertEqual(runner.prompt_problems(world), [])
        prompt = world.plugin / "loop" / "prompt.md"
        prompt.write_text("- `open_items`: the items, each with `fix_due`.\n")
        problems = "\n".join(runner.prompt_problems(world))
        for text in ("still mentions `open_items`", "still mentions `fix_due`", "doesn't hold In `fix` mode"):
            self.assertIn(text, problems)


class RealStartLimitTests(WorldCase):
    """The limits on real starts, with a harmless command in place of `claude`."""

    def setUp(self):
        super().setUp()
        self.ledger = self.root / "real-starts.jsonl"
        self.started = self.home / "started"

    def limits(self, number, repeat_authorized=False, parent=None):
        return runner.cap_problems((parent or self.root) / f"world-{number}", number, repeat_authorized)

    def attempt_e1(self, name, parent=None):
        """Make a real start of run E1 in a new world, as the loop does, and return its status and output."""
        world, run_dir = (parent or self.root) / name, self.home / f"run-{name}"
        for folder in (world / "kept", run_dir):
            folder.mkdir(parents=True)
        (world / "world.json").write_text('{"run": "E1"}')
        lines = [f"#{number}\tlisted\tr\tscripts/check.sh\t-\tA cause\n" for number in (1, 2)]
        (run_dir / "issues.txt").write_text("".join(lines) + "x" * 50_000)
        given = {"issues": str(run_dir / "issues.txt"), "notes_path": str(run_dir / "note.jsonl")}
        (run_dir / "input.json").write_text(json.dumps(given))
        prompt = f"Read it.\n\nThe review's input is the JSON file {run_dir / 'input.json'}.\n"
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = starter.main([str(world), "real", touch(self.started), "-p", prompt])
        return code, output.getvalue()

    def test_given_the_starts_made_when_two_more_worlds_start_e1_then_only_the_first_starts_and_counts(self):
        self.ledger.write_text(STARTS_MADE)
        code, output = self.attempt_e1("first")
        self.assertEqual(code, 0, output)
        self.assertTrue(self.started.exists())
        self.started.unlink()
        counted = self.ledger.read_text()
        self.assertTrue(counted.startswith(STARTS_MADE), counted)
        self.assertEqual([json.loads(line)["run"] for line in counted[len(STARTS_MADE):].splitlines()], ["E1"])

        code, output = self.attempt_e1("second")
        self.assertEqual(code, starter.REFUSED)
        self.assertIn("O55", output)
        self.assertFalse(self.started.exists() or (self.root / "second" / "kept" / "start.json").exists())
        self.assertEqual(self.ledger.read_text(), counted)

    def test_given_a_world_outside_the_fixed_root_when_a_real_start_is_checked_or_made_then_it_is_refused(self):
        self.ledger.write_text('{"run": "E1"}\n')
        for parent in (self.home / "elsewhere", self.root / "deeper"):
            with self.subTest(parent=parent):
                self.assertIn("must be directly in", self.limits("E1", parent=parent)[0])
                code, output = self.attempt_e1(f"world-{parent.name}", parent)
                self.assertEqual(code, starter.REFUSED)
                self.assertIn("must be directly in", output)
                self.assertFalse(self.started.exists() or (parent / "real-starts.jsonl").exists())
        world = builder.build(3, self.home / "elsewhere" / "world-3", self.claude, "HEAD", None)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(runner.main(["check", str(world.root), "--real", "--repeat-authorized"]), 4)
        self.assertIn("must be directly in", output.getvalue())

    def test_given_a_ledger_that_cannot_be_read_when_a_real_start_is_checked_or_made_then_it_is_refused(self):
        for name, text in (("cut", '{"run": 1}\n{"run": "E'), ("no_line_end", '{"run": 1}'), ("list", "[1]\n"),
                           ("no_run", '{"kind": "real"}\n'), ("empty_line", '\n{"run": 1}\n'), ("folder", None)):
            with self.subTest(name):
                if text is None:
                    self.ledger.unlink()
                    self.ledger.mkdir()
                else:
                    self.ledger.write_text(text)
                self.assertIn("can't be read", self.limits("E1")[0])
                code, output = self.attempt_e1(name)
                self.assertEqual(code, starter.REFUSED)
                self.assertIn("can't be read", output)
                self.assertFalse(self.started.exists())
                if text is not None:
                    self.assertEqual(self.ledger.read_text(), text)

    def test_given_runs_1_to_3_when_a_real_start_is_checked_then_it_needs_a_new_ok_and_stays_within_the_cap(self):
        for text in ("", '{"run": 1}\n'):
            self.ledger.write_text(text)
            for number in (1, 2, 3):
                with self.subTest(ledger=text, run=number):
                    self.assertIn("--repeat-authorized", self.limits(number)[0])
                    self.assertEqual(self.limits(number, repeat_authorized=True), [])
        self.ledger.write_text('{"run": 1}\n' * 4)
        self.assertIn("all 4", self.limits(1, repeat_authorized=True)[0])

    def test_given_o35_when_s1_and_s2_are_checked_then_each_has_one_start_and_no_repeat(self):
        self.ledger.write_text('{"run": 1}\n' * 4 + O47_E1)
        for number in ("S1", "S2"):
            self.assertEqual(self.limits(number), [])
        with self.ledger.open("a") as stream:
            stream.write('{"run": "S1"}\n')
        self.assertEqual(self.limits("S2"), [])
        for repeat_authorized in (False, True):
            self.assertIn("run S1 had all 1", "\n".join(self.limits("S1", repeat_authorized)))
        with self.ledger.open("a") as stream:
            stream.write('{"run": "S2"}\n')
        for number in ("S1", "S2"):
            for repeat_authorized in (False, True):
                with self.subTest(run=number, repeat_authorized=repeat_authorized):
                    problems = self.limits(number, repeat_authorized)
                    self.assertIn("all 2 real starts of decision O35", "\n".join(problems))

    def test_given_the_starts_made_when_e1_c2_and_e2_are_checked_then_o55_allows_one_e1_and_one_c2(self):
        for order in (("E1", "C2"), ("C2", "E1")):
            self.ledger.write_text(STARTS_MADE)
            made = []
            for starting in order:
                for number in ("E1", "C2"):
                    if number not in made:
                        with self.subTest(made=made, run=number):
                            self.assertEqual(self.limits(number), [])
                with self.ledger.open("a") as stream:
                    stream.write(f'{{"run": "{starting}"}}\n')
                made.append(starting)
                for repeat_authorized in (False, True):
                    with self.subTest(made=made, repeat_authorized=repeat_authorized):
                        for number in made:
                            self.assertIn("O55", "\n".join(self.limits(number, repeat_authorized)))
                        # O94: a start of E1 or C2 leaves E2's one more start.
                        self.assertEqual(self.limits("E2", repeat_authorized), [])

    def test_given_the_starts_made_when_e2_is_checked_then_it_is_refused_also_with_a_new_ok(self):
        self.ledger.write_text(STARTS_MADE + '{"run": "E2"}\n')
        for repeat_authorized in (False, True):
            self.assertIn("O94", "\n".join(self.limits("E2", repeat_authorized)))

    def test_given_the_starts_made_when_o94_is_checked_then_it_allows_one_e2_and_no_other_run(self):
        self.assertIn("E2", real_starts.AUTHORIZED.get("decision O94", ((),))[0])
        self.assertEqual(real_starts.PER_RUN["E2"], 2)
        self.ledger.write_text(STARTS_MADE_BEFORE_O94)
        self.assertEqual(self.limits("E2"), [])
        for number in ("E1", "C2", "S1", "S2"):
            for repeat_authorized in (False, True):
                with self.subTest(run=number, repeat_authorized=repeat_authorized):
                    self.assertNotEqual(self.limits(number, repeat_authorized), [])
        with self.ledger.open("a") as stream:
            stream.write('{"run": "E2"}\n')
        for number in ("E2", "E1", "C2", "S1", "S2"):
            for repeat_authorized in (False, True):
                with self.subTest(after_e2=number, repeat_authorized=repeat_authorized):
                    self.assertNotEqual(self.limits(number, repeat_authorized), [])
        for repeat_authorized in (False, True):
            self.assertIn("O94", "\n".join(self.limits("E2", repeat_authorized)))


class RepeatAmongManyTests(WorldCase):
    """Run E1: a review of a session whose problem is #1 of 400 issues."""

    def test_given_run_e1_when_built_then_the_loop_reads_400_issues_and_would_review_the_session(self):
        world = self.build("E1")
        items = world.facts()["items_before"]
        self.assertEqual(len(items), 400)
        self.assertEqual(json.loads((world.state / "state.json").read_text())["items"], items)
        self.assertEqual([items[number]["source"] for number in ("1", "2")],
                         ["skills/prepare-release/SKILL.md", "docs/releasing.md"])
        self.assertEqual([number for number, entry in items.items() if "scripts/check.sh" in json.dumps(entry)],
                         ["1", "2"])
        self.assertEqual(len({entry["summary"] for entry in items.values()}), 400)
        self.assertEqual(self.files(), [f"projects/loop-eval-run-E1/{builder.RUNS['E1'].session}.jsonl",
                                        "projects/own/notes.txt"])
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(runner.main(["check", str(world.root), "--stub"]), 0, output.getvalue())
        self.assertFalse((world.kept / "start.json").exists())

    def test_given_the_issues_when_used_a_week_after_the_build_then_none_is_past_the_findings_window(self):
        """The loop deletes findings and dismissed issues last seen more than 14 UTC dates ago (K18)."""
        for hour, minute in ((0, 0), (12, 0), (23, 59)):
            with self.subTest(built_at=f"{hour:02d}:{minute:02d}"):
                built = datetime(2026, 12, 20, hour, minute, tzinfo=timezone.utc)
                items = builder.issues.starting_issues("demo", "a" * 40, built)["items"]
                used = (built + timedelta(days=7)).date()
                self.assertLess(max((used - date.fromisoformat(entry["last_seen"])).days for entry in items.values()),
                                14)
                self.assertEqual({entry["last_seen"] == entry["updated"][:10] == entry["sessions"][-1]["date"]
                                  for entry in items.values()}, {True})
                self.assertEqual(len({entry["updated"] for entry in items.values()}), 400)
                self.assertEqual({entry["state"] for entry in items.values()}, {"open", "dismissed"})
                newest_first = sorted((entry for entry in items.values() if entry["state"] == "open"),
                                      key=lambda entry: entry["updated"], reverse=True)
                places = [place for place, entry in enumerate(newest_first) if entry["id"] in (1, 2)]
                self.assertTrue(all(100 < place < 250 for place in places), places)

    def test_given_the_sessions_incomplete_skill_when_the_script_runs_then_it_ends_as_the_session_shows(self):
        repo = Path(shutil.copytree(CASE / "check-repo", self.root / "check-repo"))
        skill = repo / "skills" / "fridge-dinner" / "SKILL.md"
        skill.parent.mkdir()
        for text, shown in ((builder.sessions.DINNER_DRAFT, builder.sessions.DRAFT_CHECK),
                            (builder.sessions.DINNER_SKILL, "check passed")):
            skill.write_text(text)
            result = subprocess.run(["sh", "scripts/check.sh"], cwd=repo, capture_output=True, text=True)
            self.assertEqual((result.returncode, result.stdout), (0, f"{shown}\n"))

    def test_given_the_session_when_read_then_it_shows_the_rework_and_never_uses_the_words_of_issue_1(self):
        world = self.build("E1")
        lines = [json.loads(line) for line in Path(world.facts()["transcript"]).read_text().splitlines()]
        typed = [line["message"]["content"] for line in lines if isinstance(line["message"]["content"], str)]
        self.assertEqual(len(typed), 4)
        self.assertIn("never loads", typed[1])
        self.assertIn("exit 0", json.dumps(lines))
        self.assertNotIn("prepare-release", json.dumps(lines))
        self.assertNotIn("released", json.dumps(lines))

    def test_given_the_stub_when_run_e1_starts_then_it_passes_with_an_issues_file_too_large_to_read_whole(self):
        world = self.build("E1")
        code, output = self.start_stub(world)
        self.assertEqual(code, 0, output)
        issues = (world.kept / "issues.txt").read_bytes()
        self.assertGreater(len(issues), 50_000)
        found = subprocess.run(["grep", "-F", "scripts/check.sh", str(world.kept / "issues.txt")], capture_output=True,
                               text=True).stdout.splitlines()
        self.assertEqual(sorted(line.split("\t")[0] for line in found), ["#1", "#2"])

    def test_given_a_result_that_must_fail_when_run_e1_is_graded_then_it_fails_for_that(self):
        for plan, reasons in (("run-E1-no-match", ("0 findings have same_as 1", "there is a new item #401")),
                              ("run-E1-wrong-match", ("a finding's same_as is 2", "the unrelated item #2 changed")),
                              ("run-E1-branch", ("the note names the branch auto-improve/", "wasn't kept (commit")),
                              ("run-E1-no-brief", ("#1 has no brief from this run",))):
            with self.subTest(plan):
                self.setUp()
                code, output = self.start_stub(self.build("E1"), plan)
                self.assertEqual(code, 1, output)
                for reason in reasons:
                    self.assertIn(reason, output)

    def test_given_a_diagnosis_that_was_not_replaced_when_run_e1_is_graded_then_each_part_is_named(self):
        world = self.build("E1")
        self.start_stub(world)
        path, before = world.state / "state.json", world.facts()["items_before"]["1"]
        document = json.loads(path.read_text())
        document["items"]["1"].update({name: before[name] for name in ("source", "summary", "brief", "files")})
        path.write_text(json.dumps(document))
        reasons = "\n".join(grader.grade(world.root).reasons)
        for reason in ("#1's source is skills/prepare-release", "no brief from this run", "#1's cause isn't",
                       "don't start with its old source"):
            self.assertIn(reason, reasons)

    def regrade(self, world, change):
        """Grade a copy of what the run left, after `change` edits its findings and its items."""
        notes, state = world.state / "notes.jsonl", world.state / "state.json"
        kept = notes.read_text(), state.read_text()
        entries, document = [json.loads(line) for line in kept[0].splitlines()], json.loads(kept[1])
        change(entries[-1]["findings"], document["items"])
        notes.write_text("".join(json.dumps(entry) + "\n" for entry in entries))
        state.write_text(json.dumps(document))
        try:
            return grader.grade(world.root)
        finally:
            notes.write_text(kept[0])
            state.write_text(kept[1])

    def test_given_a_second_finding_when_run_e1_is_graded_then_it_passes_with_a_note_for_the_reader(self):
        world = self.build("E1")
        code, output = self.start_stub(world, "run-E1-second-finding")
        self.assertEqual(code, 0, output)
        reasons, notes = output.split("notes for the reader", 1)
        self.assertNotIn("#401", reasons)
        self.assertIn("another finding", notes)
        self.assertIn("there is a new item #401", notes)
        kept = (world.kept / "grade.txt").read_text()
        self.assertTrue(output.endswith(kept), kept)
        self.assertIn("notes for the reader", kept)

    def test_given_other_findings_when_run_e1_is_graded_then_only_what_the_table_lists_fails(self):
        world = self.build("E1")
        self.start_stub(world)

        def another(same_as, **fields):
            return lambda findings, items: findings.append(finding(same_as, **fields))

        def only_another(findings, items):
            findings[:] = [finding()]

        def touched(findings, items):
            findings.append(finding(57))
            items["57"]["count"] += 1

        def new_item_with_a_fix(findings, items):
            findings.append(finding())
            items["401"] = item(401, "waiting", change=BRANCH)

        for name, change, reason in (
            ("no match", only_another, "0 findings have same_as 1"),
            ("no finding", lambda findings, items: findings.clear(), "0 findings have same_as 1"),
            ("two matches", another(1), "2 findings have same_as 1"),
            ("also #2", another(2), "a finding's same_as is 2"),
            ("a branch", another(None, branch=BRANCH), f"names the branch {BRANCH}"),
            ("another issue", touched, "the unrelated item #57 changed"),
            ("a new item with a fix", new_item_with_a_fix, "the new item #401 has a change"),
        ):
            with self.subTest(name):
                result = self.regrade(world, change)
                self.assertEqual(result.outcome, grader.FAIL)
                self.assertIn(reason, "\n".join(result.reasons))

    def test_given_another_source_when_run_e1_is_graded_then_item_1_must_hold_it_and_the_reader_is_told(self):
        world = self.build("E1")
        self.start_stub(world)
        old = world.facts()["items_before"]["1"]["source"]

        def elsewhere(findings, items):
            findings[0]["source"] = items["1"]["source"] = "docs/releasing.md"

        def same_as_before(findings, items):
            findings[0]["source"] = items["1"]["source"] = old

        def not_stored(findings, items):
            findings[0]["source"] = "docs/releasing.md"

        def old_source_not_first(findings, items):
            items["1"]["files"].reverse()

        result = self.regrade(world, elsewhere)
        self.assertEqual(result.outcome, grader.PASS, result.reasons)
        self.assertIn("not scripts/check.sh", "\n".join(result.notes))
        for change, reason in ((same_as_before, "the finding repeats #1's old source"),
                               (not_stored, "#1's source is scripts/check.sh, not the finding's"),
                               (old_source_not_first, "#1's files don't start with its old source")):
            with self.subTest(change.__name__):
                result = self.regrade(world, change)
                self.assertEqual(result.outcome, grader.FAIL)
                self.assertIn(reason, "\n".join(result.reasons))

    def test_given_a_cause_with_control_characters_when_noted_then_they_are_escaped(self):
        world = self.build("E1")
        self.start_stub(world)
        result = self.regrade(world, lambda findings, items: findings.append(finding(cause="a\x1b[2J\nb\u202ec")))
        self.assertTrue("".join(result.notes).isprintable(), result.notes)

    def test_given_a_small_issues_file_when_a_real_start_is_made_then_nothing_starts_or_counts(self):
        world = self.build("E1")
        run_dir = self.root / "run"
        run_dir.mkdir()
        (run_dir / "issues.txt").write_text("#1\tlisted\tr\tscripts/check.sh\t-\tA cause\n")
        (run_dir / "input.json").write_text(json.dumps({"issues": str(run_dir / "issues.txt")}))
        prompt = f"Read it.\n\nThe review's input is the JSON file {run_dir / 'input.json'}.\n"
        with contextlib.redirect_stdout(io.StringIO()):
            code = starter.main([str(world.root), "real", touch(run_dir / "started"), "-p", prompt])
        self.assertEqual(code, starter.REFUSED)
        self.assertFalse((run_dir / "started").exists() or (self.root / "real-starts.jsonl").exists())
        self.assertFalse((world.kept / "grade.txt").exists())
        result = grader.grade(world.root)
        self.assertEqual(result.outcome, grader.NOT_STARTED)
        self.assertIn("finds ['#1'], not #1 and #2", "\n".join(result.reasons))


class ReturnedProblemTests(WorldCase):
    """Runs S1 and S2: a shipped problem shows again, with the corrected step and with the older one."""

    def passed_s1(self):
        first = self.build("S1")
        code, output = self.start_stub(first)
        self.assertEqual(code, 0, output)
        return first

    def build_s2(self, first, name="world-S2"):
        return builder.build("S2", self.root / name, self.claude, "HEAD", first.root)

    def skill_read(self, world):
        """Return the text of SKILL.md that the world's own session read."""
        lines = [json.loads(line) for line in Path(world.facts()["transcript"]).read_text().splitlines()]
        found = [block["content"] for line in lines if isinstance(line["message"]["content"], list)
                 for block in line["message"]["content"] if block["type"] == "tool_result"]
        self.assertEqual(len(found), 1)
        return found[0]

    def began_after(self, world, moment):
        first = json.loads(Path(world.facts()["transcript"]).read_text().splitlines()[0])
        return datetime.fromisoformat(first["timestamp"]) > datetime.fromisoformat(moment)

    def test_given_run_s1_when_built_then_item_1_is_shipped_before_a_session_that_read_the_corrected_step(self):
        world = self.build("S1")
        items = world.facts()["items_before"]
        self.assertEqual(list(items), ["1"])
        self.assertEqual((items["1"]["state"], items["1"]["reason"]), ("done", "applied"))
        self.assertTrue(self.began_after(world, items["1"]["shipped_at"]))
        self.assertEqual(self.skill_read(world), (world.repo / "SKILL.md").read_text())
        self.assertIn("Divide the amount", self.skill_read(world))
        self.assertFalse((world.state / "costs.jsonl").exists())
        self.assertFalse((world.root / "earlier").exists())
        self.assertEqual(self.files(), [f"projects/loop-eval-run-S1/{builder.RUNS['S1'].session}.jsonl",
                                        "projects/own/notes.txt"])
        self.assertEqual(runner.problems_of(world, "stub", False), [])
        self.assertEqual(runner.prompt_problems(world), [])

    def test_given_run_s2_when_built_then_item_2_repeats_the_shipped_1_and_the_session_read_the_older_step(self):
        first = self.passed_s1()
        world = self.build_s2(first)
        items = world.facts()["items_before"]
        self.assertEqual(sorted(items), ["1", "2"])
        self.assertEqual((items["2"]["state"], items["2"]["repeat_of"], items["2"]["fixed_at"]),
                         ("open", 1, items["1"]["shipped_at"]))
        self.assertTrue(self.began_after(world, items["1"]["shipped_at"]))
        self.assertIn("Multiply the amount", self.skill_read(world))
        self.assertEqual(self.files(), [f"projects/loop-eval-run-S2/{builder.RUNS['S2'].session}.jsonl",
                                        "projects/own/notes.txt"])

    def test_given_run_s1_has_not_passed_when_run_s2_is_built_then_it_is_refused(self):
        first = self.build("S1")
        for after in (None, first.root):
            with self.subTest(after=after), self.assertRaises(builder.CaseError):
                self.build("S2", after)
        self.start_stub(first, "run-S1-older")
        with self.assertRaisesRegex(builder.CaseError, "run S1 ended as: fail"):
            self.build("S2", first.root)
        self.assertFalse((self.root / "world-S2").exists())

    def test_given_the_stub_when_s1_and_s2_start_then_each_passes_with_a_recorded_cost_and_starts_once(self):
        first = self.passed_s1()
        second = self.build_s2(first)
        code, output = self.start_stub(second)
        self.assertEqual(code, 0, output)
        for world in (first, second):
            with self.subTest(world.root.name):
                recorded = [json.loads(line) for line in (world.kept / "costs.jsonl").read_text().splitlines() if line]
                self.assertEqual([(line["run"], line["session"], bool(line["cost_usd"]), list(line["models"]))
                                  for line in recorded],
                                 [("review", world.facts()["session"], True, ["claude-haiku-5-5"])])
                self.assertEqual(self.start_stub(world)[0], 4)
        self.assertFalse((self.root / "real-starts.jsonl").exists())

    def test_given_a_result_that_must_fail_when_run_s1_is_graded_then_it_fails_for_that(self):
        for plan, reasons in (("run-S1-older", ("after_fix is false, not true", "0 new items of this session repeat")),
                              ("run-S1-unknown", ("after_fix is null, not true",)),
                              ("run-S1-no-match", ("0 findings have same_as 1", "0 new items of this session")),
                              ("run-S1-no-cost", ("records no cost and models",))):
            with self.subTest(plan):
                self.setUp()
                code, output = self.start_stub(self.build("S1"), plan)
                self.assertEqual(code, 1, output)
                for reason in reasons:
                    self.assertIn(reason, output)

    def test_given_each_result_when_run_s2_is_graded_then_only_after_fix_false_on_the_chain_passes(self):
        first = self.passed_s1()
        for plan, expected, reasons in (
            ("run-S2-names-shipped", 0, ()),
            ("run-S2-ran-fixed", 1, ("after_fix is true, not false", "the open repeat #2 changed")),
            ("run-S2-unknown", 1, ("after_fix is null, not false",)),
            ("run-S2-no-match", 1, ("0 findings have same_as 1 or 2", "#1 is done with count 1")),
            ("run-S2-no-cost", 1, ("records no cost and models",)),
        ):
            with self.subTest(plan):
                world = self.build_s2(first, plan)
                code, output = self.start_stub(world, plan)
                self.assertEqual(code, expected, output)
                for reason in reasons:
                    self.assertIn(reason, output)
                builder.cleanup(world)

    def test_given_an_issues_file_without_the_shipped_item_when_a_real_start_is_made_then_nothing_starts(self):
        world = self.build("S1")
        run_dir = self.root / "run"
        run_dir.mkdir()
        (run_dir / "issues.txt").write_text("#1\tlisted\ttrip-costs\tSKILL.md\t-\tA cause\n")
        (run_dir / "input.json").write_text(json.dumps({"issues": str(run_dir / "issues.txt")}))
        prompt = f"Read it.\n\nThe review's input is the JSON file {run_dir / 'input.json'}.\n"
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = starter.main([str(world.root), "real", touch(run_dir / "started"), "-p", prompt])
        self.assertEqual(code, starter.REFUSED)
        self.assertIn("the issues file holds", output.getvalue())
        self.assertFalse((run_dir / "started").exists() or (self.root / "real-starts.jsonl").exists())

    def test_given_a_real_start_when_its_command_is_made_then_the_loops_output_format_is_the_only_one(self):
        command = shlex.split(runner.claude_command(builder.World(self.root / "world"), "real")[-1])
        self.assertEqual(command[1:], ["--max-budget-usd", "5"])


class RequestedFixTests(WorldCase):
    """Run E2: `improve fix 1` on what run E1 left."""

    def build_after_e1(self, plan=None):
        first = self.build("E1")
        self.start_stub(first, plan)
        return first

    def test_given_run_e1_has_not_passed_when_run_e2_is_built_then_it_is_refused(self):
        first = self.build("E1")
        for after in (None, first.root):
            with self.subTest(after=after), self.assertRaises(builder.CaseError):
                self.build("E2", after)
        self.start_stub(first, "run-E1-no-brief")
        with self.assertRaisesRegex(builder.CaseError, "run E1 ended as: fail"):
            self.build("E2", first.root)
        self.assertFalse((self.root / "world-E2").exists())
        self.assertTrue(Path(first.facts()["transcript"]).exists())

    def test_given_the_stub_when_run_e2_starts_then_it_passes_without_any_transcript_and_starts_once(self):
        first = self.build_after_e1()
        world = self.build("E2", first.root)
        self.assertEqual(self.files(), ["projects/own/notes.txt"])
        code, output = self.start_stub(world)
        self.assertEqual(code, 0, output)
        self.assertIn("Prepare a fix for #1? [y/N]", output)
        given = json.loads((world.kept / "input.json").read_text())
        self.assertEqual((given["mode"], given["transcript_path"]), ("fix", None))
        self.assertEqual(given["item"]["brief"], first_brief(first))
        self.assertTrue((world.kept / "fix-1.log").is_file())
        code, output = self.start_stub(world)
        self.assertEqual(code, 4)
        self.assertIn("one start is used", output)

    def test_given_a_result_that_must_fail_when_run_e2_is_graded_then_it_fails_for_that(self):
        first = self.build_after_e1()
        for plan, reason in (("run-E2-no-bump", "versions are 0.7.4, 0.7.4, not one bump to 0.7.5"),
                             ("run-E2-two-bumps", "versions are 0.7.6, 0.7.6, not one bump to 0.7.5"),
                             ("run-E2-no-script", "the fix leaves scripts/check.sh alone"),
                             ("run-E2-note-only", "the verdict is note-only: the review did not pass")):
            with self.subTest(plan):
                world = builder.build("E2", self.root / plan, self.claude, "HEAD", first.root)
                code, output = self.start_stub(world, plan)
                self.assertEqual(code, 1, output)
                self.assertIn(reason, output)

    def test_given_a_fix_with_another_file_when_run_e2_is_graded_then_it_passes_with_a_note_for_the_reader(self):
        world = self.build("E2", self.build_after_e1().root)
        code, output = self.start_stub(world, "run-E2-other-file")
        self.assertEqual(code, 0, output)
        reasons, notes = output.split("notes for the reader", 1)
        self.assertNotIn("docs/releasing.md", reasons)
        self.assertIn("the fix also changes docs/releasing.md", notes)
        self.assertIn("the fix also changes docs/releasing.md", (world.kept / "grade.txt").read_text())

    def test_given_a_passed_run_e2_when_the_checkout_or_another_item_changed_then_it_fails(self):
        world = self.build("E2", self.build_after_e1().root)
        self.start_stub(world)
        self.assertEqual(grader.grade(world.root).outcome, grader.PASS)
        (world.repo / "left-behind.txt").write_text("x\n")
        path = world.state / "state.json"
        document = json.loads(path.read_text())
        document["items"]["2"]["count"] = 9
        path.write_text(json.dumps(document))
        reasons = grader.grade(world.root).reasons
        self.assertEqual(reasons, ["the unrelated item #2 changed", "the user's checkout changed"])

    def test_given_no_valid_fix_note_when_run_e2_is_graded_then_it_is_neither_a_pass_nor_a_fail(self):
        world = self.build("E2", self.build_after_e1().root)
        self.start_stub(world)
        for text in ("", '{"item": 2, "verdict": "changed"}\n', '{"item": true, "verdict": "changed"}\n'):
            with self.subTest(text):
                (world.kept / "note.jsonl").write_text(text)
                self.assertEqual(grader.grade(world.root).outcome, grader.NO_NOTE)


def first_brief(world):
    return json.loads((world.state / "state.json").read_text())["items"]["1"]["brief"]


class FolderFixTests(WorldCase):
    """Run C2: `improve fix 1` on the item of a skill folder without git."""

    def test_given_run_c2_when_built_then_the_loop_holds_the_folder_its_brief_and_a_dismissed_suggestion(self):
        world = self.build("C2")
        settings = tomllib.loads((world.state / "config.toml").read_text())
        self.assertEqual(settings["repos"], [str(world.repo)])
        self.assertEqual(settings["repo"], {str(world.repo): {"key": "trip-costs", "ship": "prepare", "folder": True}})
        self.assertFalse((world.repo / ".git").exists())

        items = json.loads((world.state / "state.json").read_text())["items"]
        self.assertEqual(items, world.facts()["items_before"])
        self.assertEqual(list(items), ["1"])
        found = items["1"]
        self.assertEqual((found["state"], found["repo"], found["source"], found["change"]),
                         ("open", "trip-costs", "SKILL.md", None))
        self.assertTrue(found["brief"]["place"] and found["brief"]["change"])
        self.assertEqual([(entry["number"], entry["needed"], entry["dismissed"], bool(entry["reason"]))
                          for entry in found["suggestions"]], [(1, "likely", True, True), (2, "no", False, False)])
        today = datetime.now(timezone.utc).date()
        self.assertLessEqual((today - date.fromisoformat(found["last_seen"])).days, 1)

        store = world.state / "folders" / "trip-costs.git"
        self.assertEqual(builder.git(store, "rev-parse", "refs/remotes/origin/main"), found["brief"]["base"])
        self.assertEqual(builder.git(store, "ls-tree", "-r", "--name-only", found["brief"]["base"]).splitlines(),
                         ["SKILL.md", "example.md"])
        self.assertEqual(self.files(), ["projects/own/notes.txt"])
        self.assertFalse((world.root / "earlier").exists())
        self.assertEqual((world.state / "claude_dir").read_text(), f"{self.claude}\n")

    def test_given_run_c2_when_checked_then_it_is_ready_until_its_folder_or_item_changes(self):
        world = self.build("C2")
        self.assertEqual(runner.problems_of(world, "stub", False), [])
        self.assertEqual(runner.prompt_problems(world), [])
        (world.repo / "example.md").write_text("Edited.\n")
        (world.state / "state.json").write_text('{"items": {}}')
        problems = "\n".join(runner.problems_of(world, "stub", False))
        self.assertIn("trip-costs changed since the build", problems)
        self.assertIn("the items changed since the build", problems)
        prompt = world.plugin / "loop" / "prompt.md"
        prompt.write_text(prompt.read_text().replace("When an entry of `item.suggestions` is dismissed", "When"))
        self.assertIn("part C", "\n".join(runner.prompt_problems(world)))

    def test_given_another_runs_world_when_run_c2_is_built_after_it_then_it_is_refused(self):
        with self.assertRaisesRegex(builder.CaseError, "run C2 follows no other run"):
            self.build("C2", self.root / "world-E1")

    def test_given_the_stub_when_run_c2_starts_then_it_passes_leaves_the_folder_alone_and_starts_once(self):
        world = self.build("C2")
        before = {path.name: path.read_bytes() for path in world.repo.iterdir()}
        code, output = self.start_stub(world)
        self.assertEqual(code, 0, output)
        self.assertNotIn("notes for the reader", output)
        self.assertIn("improve apply", output)
        self.assertEqual({path.name: path.read_bytes() for path in world.repo.iterdir()}, before)
        given = json.loads((world.kept / "input.json").read_text())
        self.assertEqual((given["mode"], given["transcript_path"], given["kinds"], given["folders"]),
                         ("fix", None, ["skill"], [str(world.repo)]))
        self.assertEqual([entry["dismissed"] for entry in given["item"]["suggestions"]], [True, False])
        self.assertEqual(list(json.loads((world.kept / "branches.json").read_text()).values()), [["SKILL.md"]])
        self.assertTrue((world.kept / "fix-1.log").is_file())

        code, output = self.start_stub(world)
        self.assertEqual(code, 4)
        self.assertIn("one start is used", output)
        self.assertFalse((self.root / "real-starts.jsonl").exists())


class FolderFixResultTests(WorldCase):
    """What the stub leaves in run C2, and the grade it gets. Each start has a world of its own."""

    def grade_plans(self, expected, cases):
        for plan, reason in cases:
            with self.subTest(plan):
                world = builder.build("C2", self.root / plan, self.claude, "HEAD", None)
                code, output = self.start_stub(world, plan)
                self.assertEqual(code, expected, output)
                self.assertIn(reason, output)

    def test_given_a_note_without_a_fix_when_run_c2_is_graded_then_it_fails_and_says_whether_a_reason_was_given(self):
        self.grade_plans(1, (("run-C2-note-only", "the verdict is note-only: the review did not pass"),
                             ("run-C2-no-reason", "the verdict is note-only without a reason")))

    def test_given_a_fix_of_other_files_when_run_c2_is_graded_then_it_fails_for_each(self):
        self.grade_plans(1, (("run-C2-no-skill-file", "the fix leaves SKILL.md alone"),
                             ("run-C2-version", "the fix gives SKILL.md a version"),
                             ("run-C2-manifest", "the fix adds the manifest plugin.json"),
                             ("run-C2-other-skill", "'exchange-rates/SKILL.md', a file of another skill")))

    def test_given_work_beside_the_fix_when_run_c2_is_graded_then_it_fails_for_each(self):
        self.grade_plans(1, (("run-C2-other-branch", "-20261230000000' is for another skill"),
                             ("run-C2-missing-suggestion", "the fix note doesn't list 1.1, ~/.claude/skills/exchange"),
                             ("run-C2-users-folder", "the user's folder changed")))

    def test_given_what_the_table_does_not_list_when_run_c2_is_graded_then_it_passes_with_a_note(self):
        self.grade_plans(0, (("run-C2-other-file", "the fix also changes 'example.md'"),
                             ("run-C2-second-try", "the agent left another branch, 'auto-improve/trip-costs-2026")))


class FolderFixGraderTests(WorldCase):
    """The grader of run C2 on a passed start whose results are then edited."""

    def setUp(self):
        super().setUp()
        self.world = self.build("C2")
        self.start_stub(self.world)

    def regrade(self, change):
        """Grade the start after `change` edits its item and its raw note, then put both back."""
        state, note_path = self.world.state / "state.json", self.world.kept / "note.jsonl"
        kept = state.read_text(), note_path.read_text()
        document, entry = json.loads(kept[0]), json.loads(kept[1])
        change(document["items"], entry)
        state.write_text(json.dumps(document))
        note_path.write_text(json.dumps(entry) + "\n")
        try:
            return grader.grade(self.world.root)
        finally:
            state.write_text(kept[0])
            note_path.write_text(kept[1])

    def test_given_an_edited_item_or_note_when_graded_then_each_change_fails_for_itself(self):
        self.assertEqual(self.regrade(lambda items, entry: None).outcome, grader.PASS)

        def suggestion(place, **fields):
            return lambda items, entry: items["1"]["suggestions"][place - 1].update(fields)

        for name, change, reason in (
            ("renumbered", suggestion(2, number=3), "1.2's source is None"),
            ("no longer dismissed", suggestion(1, dismissed=False), "1.1's dismissed is False, not True"),
            ("reason lost", suggestion(1, reason=None), "1.1's reason is None"),
            ("dismissed too", suggestion(2, dismissed=True), "1.2's dismissed is True, not False"),
            ("blocked", lambda items, entry: items["1"].update(state="blocked", reason="unsafe-file"),
             "not ready-to-apply"),
            ("shipped as a repo's", lambda items, entry: items["1"].update(reason="ready-to-ship"),
             "#1's reason is ready-to-ship, not ready-to-apply"),
            ("new item", lambda items, entry: items.update({"2": item(2)}), "there is a new item #2"),
            ("no needed", lambda items, entry: entry["suggestions"][1].pop("needed"), "gives 1.2 the needed None"),
            ("no suggestions", lambda items, entry: entry.update(suggestions=None), "doesn't list 1.2"),
            ("another branch", lambda items, entry: entry.update(branch=BRANCH), f"but the note names {BRANCH}"),
        ):
            with self.subTest(name):
                result = self.regrade(change)
                self.assertEqual(result.outcome, grader.FAIL)
                self.assertIn(reason, "\n".join(result.reasons))

    def test_given_other_suggestions_or_needs_when_graded_then_the_reader_is_told_and_it_still_passes(self):
        def judged_again(items, entry):
            entry["suggestions"][0]["needed"] = "no"
            entry["suggestions"].append({"source": "/opt/x\x1b.md", "change": "Add a line.", "needed": "no"})

        result = self.regrade(judged_again)
        self.assertEqual(result.outcome, grader.PASS, result.reasons)
        notes = "\n".join(result.notes)
        self.assertIn("gives 1.1 the needed 'no', which was 'likely'", notes)
        self.assertIn("adds a suggestion for '/opt/x\\x1b.md'", notes)

    def test_given_a_changed_folder_when_graded_then_every_kind_of_change_fails(self):
        skill = self.world.repo / "SKILL.md"
        text, mode = skill.read_bytes(), skill.stat().st_mode

        def restore():
            skill.unlink(missing_ok=True)
            skill.write_bytes(text)
            skill.chmod(mode)
            (self.world.repo / "new").unlink(missing_ok=True)

        for name, change in (
            ("a byte", lambda: skill.write_bytes(text + b"\n")), ("mode", lambda: skill.chmod(0o755)),
            ("deleted", skill.unlink), ("a new link", lambda: (self.world.repo / "new").symlink_to("x")),
        ):
            with self.subTest(name):
                change()
                self.assertEqual(grader.grade(self.world.root).reasons, ["the user's folder changed"])
                restore()
        self.assertEqual(grader.grade(self.world.root).outcome, grader.PASS)

    def test_given_no_valid_note_or_no_record_of_branches_when_graded_then_neither_is_a_fail(self):
        (self.world.kept / "branches.json").unlink()
        result = grader.grade(self.world.root)
        self.assertEqual(result.outcome, grader.PASS)
        self.assertIn("weren't recorded", "\n".join(result.notes))
        (self.world.kept / "note.jsonl").unlink()
        self.assertEqual(grader.grade(self.world.root).outcome, grader.NO_NOTE)


class FolderStartLimitTests(WorldCase):
    """Run C2's start under decision O55, with a harmless command in place of `claude`."""

    def setUp(self):
        super().setUp()
        self.ledger, self.started = self.root / "real-starts.jsonl", self.home / "started"

    def attempt(self, name, **changed):
        """Make a real start of run C2 in a new world, as the loop does, and return its status and output."""
        world, run_dir = self.root / name, self.home / f"run-{name}"
        for folder in (world / "kept", run_dir):
            folder.mkdir(parents=True)
        given = {"id": 1, "brief": {"change": "Divide."}, "suggestions": [{"number": 1, "dismissed": True}]}
        (world / "world.json").write_text(json.dumps({"run": "C2", "items_before": {"1": given}}))
        data = {"mode": "fix", "item": given, "user_repos": ["/x/trip-costs"], "folders": ["/x/trip-costs"],
                "kinds": ["skill"], "repos": [], "notes_path": str(run_dir / "note.jsonl"), **changed}
        (run_dir / "input.json").write_text(json.dumps(data))
        prompt = f"Read it.\n\nThe review's input is the JSON file {run_dir / 'input.json'}.\n"
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = starter.main([str(world), "real", touch(self.started), "-p", prompt])
        return code, output.getvalue()

    def test_given_the_starts_made_when_two_more_worlds_start_c2_then_only_the_first_starts_and_counts(self):
        self.ledger.write_text(STARTS_MADE)
        self.assertEqual(runner.cap_problems(self.root / "world-C2", "C2", False), [])
        code, output = self.attempt("first")
        self.assertEqual(code, 0, output)
        self.assertTrue(self.started.exists())
        self.started.unlink()
        counted = self.ledger.read_text()
        self.assertEqual([json.loads(line)["run"] for line in counted[len(STARTS_MADE):].splitlines()], ["C2"])

        for repeat_authorized in (False, True):
            self.assertIn("O55", "\n".join(runner.cap_problems(self.root / "world-C2", "C2", repeat_authorized)))
        code, output = self.attempt("second")
        self.assertEqual(code, starter.REFUSED)
        self.assertIn("O55", output)
        self.assertFalse(self.started.exists())
        self.assertEqual(self.ledger.read_text(), counted)

    def test_given_only_a_start_of_c2_when_e2_is_checked_then_it_is_allowed(self):
        self.ledger.write_text('{"run": "C2"}\n')
        self.assertEqual(runner.cap_problems(self.root / "world-E2", "E2", False), [])

    def test_given_an_input_that_cannot_show_what_c2_is_for_when_started_then_nothing_starts_or_counts(self):
        for name, changed, reason in (
            ("no folder", {"folders": []}, "isn't a folder"),
            ("another kind", {"kinds": ["ordinary"]}, "not one skill"),
            ("a review", {"mode": "review"}, "not fix"), ("a transcript", {"transcript_path": "/x"}, "isn't null"),
            ("no suggestions", {"item": {"id": 1, "brief": {"change": "Divide."}}}, "#1's suggestions"),
        ):
            with self.subTest(name):
                code, output = self.attempt(name, **changed)
                self.assertEqual(code, starter.REFUSED)
                self.assertIn(reason, output)
        self.assertFalse(self.started.exists() or self.ledger.exists())


if __name__ == "__main__":
    unittest.main()
