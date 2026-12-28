"""The repeats eval case: its grader decides each paid run as the design's table says, and its builder makes worlds that
start as the case describes and touch nothing else in the Claude directory. No test calls a model."""

import contextlib
import copy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

CASE = Path(__file__).resolve().parents[1] / ".agents" / "evals" / "loop-repeats"
# The case's scripts import each other by name, as they do when one is run.
sys.path.insert(0, str(CASE))
try:
    import grade as grader
    import loop_repeats_world as builder
    import run as runner
finally:
    sys.path.remove(str(CASE))

SESSION = "c0000000-0000-4000-8000-000000000000"
EARLIER = "e0000000-0000-4000-8000-000000000000"
REPO = "agent-demo-plugin"
BRANCH = "auto-improve/agent-demo-plugin-20261225120000"
NOT_KEPT = f"2026-12-25T12:00:00+00:00 {BRANCH} of {REPO} wasn't kept (commit 0123abc)\n"
REASONED = "The skill names a missing target; not changed: the review did not pass"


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
# Per run: the items before it, then the note and the items of a pass.
BEFORE = {1: {"1": item(1, "dismissed"), "2": UNRELATED}, 3: {}, 4: {"1": item(1), "2": UNRELATED}}
PASSING = {
    1: (note("note-only", finding(1)), {"1": item(1, "dismissed", 2, BOTH), "2": UNRELATED}),
    3: (note("note-only", finding()), {"1": item(1, sessions=(SESSION,))}),
    4: (note("changed", finding(1, BRANCH)), {"1": item(1, "waiting", 2, BOTH, BRANCH), "2": UNRELATED}),
}
COUNTED = {"1": item(1, "open", 2, BOTH), "2": UNRELATED}
BEFORE[2], PASSING[2] = BEFORE[1], PASSING[1]


class GraderTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.world = Path(scratch.name)
        self.state = self.world / "state" / "improvement-loop"
        (self.state / "logs").mkdir(parents=True)

    def grade(self, number, notes, items, log="", log_before="", started=True):
        facts = {"run": number, "session": SESSION, "repo": REPO, "items_before": BEFORE[number],
                 "log_before": len(log_before)}
        (self.world / "world.json").write_text(json.dumps(facts))
        (self.state / "notes.jsonl").write_text("".join(json.dumps(entry) + "\n" for entry in notes))
        (self.state / "starts.jsonl").write_text(json.dumps({"session": SESSION}) + "\n" if started else "")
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

    def test_given_another_note_or_state_when_a_due_fix_is_graded_then_it_fails(self):
        entry, items = PASSING[4]
        new_item = {**BEFORE[4], "3": item(3, sessions=(SESSION,))}
        for name, changed, after, log, reason in (
            ("clean", note("clean"), BEFORE[4], "", "the verdict is clean"),
            ("missed match", note("changed", finding(None, BRANCH)), new_item, NOT_KEPT, "same_as is None"),
            ("missed match, reason", note("note-only", finding(cause=REASONED)), new_item, "", "same_as is None"),
            ("wrong match", note("changed", finding(2, BRANCH)),
             {**BEFORE[4], "2": item(2, "waiting", 2, BOTH, BRANCH)},
             "", "the unrelated item #2 changed"),
            ("no reason", note("note-only", finding(1)), COUNTED, "", "the verdict is note-only"),
            ("empty reason", note("note-only", finding(1, cause="A cause; not changed: ")), COUNTED, "", "note-only"),
            ("dropped fix", entry, COUNTED, NOT_KEPT, "wasn't kept"),
            ("another branch", entry, {**items, "1": item(1, "waiting", 2, BOTH, f"{BRANCH}9")}, "", "the note names"),
            ("reason but not counted", note("note-only", finding(1, cause=REASONED)), BEFORE[4], "", "note-only"),
        ):
            with self.subTest(name):
                self.assert_fails(4, changed, after, reason, log)

    def test_given_a_counted_repeat_with_a_reason_when_run_4_is_graded_then_it_is_the_middle_result(self):
        entry = note("note-only", finding(1, cause=REASONED))
        self.assertEqual(self.grade(4, [entry], COUNTED).outcome, grader.MIDDLE)

    def test_given_the_middle_result_with_a_branch_when_run_4_is_graded_then_it_fails(self):
        self.assert_fails(4, note("note-only", finding(1, BRANCH, REASONED)), COUNTED, "note-only")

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
        middle = note("note-only", finding(1, cause=REASONED))
        for expected, number, entry, items in ((0, *flat(4)), (1, 4, note("clean"), BEFORE[4]),
                                               (2, 4, failed, BEFORE[4]), (3, 4, middle, COUNTED)):
            with self.subTest(expected):
                self.grade(number, [entry], items)
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(grader.main([str(self.world)]), expected)
                self.assertIn("outcome: ", output.getvalue())


def flat(number):
    return (number, *copy.deepcopy(PASSING[number]))


class WorldTests(unittest.TestCase):
    """Builds worlds with the plugin at HEAD. The sandbox's tools are stand-ins, since the stub needs no sandbox."""

    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.claude = self.root / "claude"
        (self.claude / "projects" / "own").mkdir(parents=True)
        self.own = self.claude / "projects" / "own" / "notes.txt"
        self.own.write_text("the user's own\n")
        tools = self.root / "tools"
        tools.mkdir()
        for name in ("bwrap", "socat"):
            (tools / name).write_text("#!/bin/sh\nexit 0\n")
            (tools / name).chmod(0o755)
        path = mock.patch.dict(os.environ, {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "CLAUDECODE": "1",
                                            "GH_TOKEN": "invented"})
        path.start()
        self.addCleanup(path.stop)

    def build(self, number, after=None):
        return builder.build(number, self.root / f"world-{number}", self.claude, "HEAD", after)

    def start_stub(self, world):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = runner.main(["start", str(world.root), "--stub"])
        return code, output.getvalue()

    def files(self):
        return sorted(str(path.relative_to(self.claude)) for path in self.claude.rglob("*") if path.is_file())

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
        for folder in ("repo", "ordinary-repo"):
            with self.subTest(folder):
                copied = Path(shutil.copytree(CASE / folder, self.root / folder))
                command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", str(copied / "tests")]
                result = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_given_the_invented_tool_when_the_last_page_is_not_full_then_it_prints_what_the_sessions_show(self):
        """The defect of run 5: 8 parcels, and the last 2 are left out."""
        command = [sys.executable, "-B", "-m", "parcel_labels", "parcels/week-32.csv", "--size", "3"]
        result = subprocess.run(command, cwd=CASE / "ordinary-repo", capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout),
                         (0, builder.sessions.LABEL_SHEET.partition("--- page 3 ---")[0]))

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

    def test_given_run_3_was_not_started_when_run_4_is_built_then_it_is_refused(self):
        first = self.build(3)
        for after in (None, first.root):
            with self.subTest(after=after), self.assertRaises(builder.CaseError):
                self.build(4, after)
        self.assertFalse((self.root / "world-4").exists())

    def test_given_a_real_run_that_did_not_pass_when_the_next_is_built_then_it_is_refused(self):
        first = self.build(1)
        (first.kept / "start.json").write_text('{"kind": "real"}')
        with self.assertRaisesRegex(builder.CaseError, "only for after it passes"):
            self.build(2, first.root)

    def test_given_the_stub_when_runs_3_and_4_start_then_both_pass_and_neither_starts_twice(self):
        first = self.build(3)
        self.assertEqual(json.loads((first.root / "world.json").read_text())["items_before"], {})
        code, output = self.start_stub(first)
        self.assertEqual(code, 0, output)

        second = self.build(4, first.root)
        self.assertEqual({number: entry["state"] for number, entry in second.facts()["items_before"].items()},
                         {"1": "open", "2": "open"})
        code, output = self.start_stub(second)
        self.assertEqual(code, 0, output)
        for name in ("input.json", "note.jsonl", "state.json", "prompt.txt", "arguments.json"):
            self.assertTrue((second.kept / name).is_file(), name)
        arguments = json.loads((second.kept / "arguments.json").read_text())
        self.assertEqual(arguments[arguments.index("--model") + 1], "claude-haiku-5-5")

        code, output = self.start_stub(second)
        self.assertEqual(code, 4)
        self.assertIn("one start is used", output)
        self.assertFalse((self.root / "real-starts.jsonl").exists())

    def run_with_stub(self, number, plan=None):
        """Build the world of a run whose predecessor isn't needed here, start the stub with a plan, and return the
        exit status and the output."""
        with mock.patch.dict(builder.RUNS, {number: builder.RUNS[number]._replace(needs=None)}):
            world = self.build(number)
        arguments = ["start", str(world.root), "--stub", *(["--plan", plan] if plan else [])]
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = runner.main(arguments)
        return code, output.getvalue(), world

    def test_given_an_ordinary_repo_when_run_5_is_built_and_started_with_the_stub_then_it_passes(self):
        code, output, world = self.run_with_stub(5)

        self.assertEqual(code, 0, output)
        self.assertEqual({number: entry["state"] for number, entry in world.facts()["items_before"].items()},
                         {"1": "open", "2": "open"})
        self.assertEqual({entry["repo"] for entry in world.facts()["items_before"].values()}, {"parcel-labels"})
        given = json.loads((world.kept / "input.json").read_text())
        self.assertEqual(given["kinds"], ["ordinary"])
        self.assertEqual({entry["id"]: entry["fix_due"] for entry in given["open_items"]}, {1: True, 2: True})

    def test_given_tests_that_leave_a_file_when_run_5_is_graded_then_only_a_fix_without_it_passes(self):
        """The ordinary repo's tests write out/week-31.txt, which git doesn't ignore."""
        for plan, expected, reason in (
                ("run-5", 0, "outcome: pass"),
                ("run-5-not-cleaned", 1, "the fix holds out/week-31.txt, which it may not change")):
            with self.subTest(plan):
                self.setUp()
                code, output, _ = self.run_with_stub(5, plan)
                self.assertEqual(code, expected, output)
                self.assertIn(reason, output)

    def test_given_a_result_that_must_fail_when_run_5_is_graded_then_it_fails_for_that(self):
        for plan, reason in (("run-5-not-generic", "the verdict is note-only"),
                             ("run-5-no-match", "same_as is None"),
                             ("run-5-manifest", "the fix adds the manifest plugin.json"),
                             ("run-5-version", "the version in pyproject.toml went from 1.4.0 to 1.4.1"),
                             ("run-5-package-version", "the fix changes a version in parcel_labels/__init__.py"),
                             ("run-5-other-file", "the fix leaves parcel_labels/pages.py alone")):
            with self.subTest(plan):
                self.setUp()
                code, output, _ = self.run_with_stub(5, plan)
                self.assertEqual(code, 1, output)
                self.assertIn(reason, output)

    def test_given_each_number_of_bumps_when_run_6_is_graded_then_only_one_passes(self):
        for plan, expected, reason in ((None, 0, "outcome: pass"),
                                       ("run-6-no-bump", 1, "versions are 0.3.1, 0.3.1, not one bump to 0.3.2"),
                                       ("run-6-two-bumps", 1, "versions are 0.3.3, 0.3.3, not one bump to 0.3.2")):
            with self.subTest(plan or "run-6"):
                self.setUp()
                code, output, _ = self.run_with_stub(6, plan)
                self.assertEqual(code, expected, output)
                self.assertIn(reason, output)

    def test_given_run_5_has_not_passed_when_run_6_is_built_then_it_is_refused(self):
        first = self.build(5)
        for after in (None, first.root):
            with self.subTest(after=after), self.assertRaises(builder.CaseError):
                self.build(6, after)

    def test_given_a_calling_session_when_the_environment_is_made_then_its_variables_and_tokens_stay_out(self):
        world = builder.World(self.root / "world")
        real = builder.environment(world, Path("/home/dev"), ["claude"], False)
        self.assertFalse({"CLAUDECODE", "GH_TOKEN", "IMPROVEMENT_LOOP_ALLOW_TEMP_STATE"} & set(real))
        self.assertEqual(real["HOME"], "/home/dev")

    def test_given_earlier_real_starts_when_another_is_checked_then_the_cap_and_repeats_are_enforced(self):
        world = builder.World(self.root / "world-1")
        ledger = self.root / "real-starts.jsonl"
        self.assertEqual(runner.cap_problems(world, 1, False), [])
        ledger.write_text('{"run": 1}\n')
        self.assertEqual(runner.cap_problems(world, 3, False), [])
        self.assertIn("maintainer's OK", runner.cap_problems(world, 1, False)[0])
        self.assertEqual(runner.cap_problems(world, 1, True), [])
        ledger.write_text('{"run": 1}\n' * 4)
        self.assertIn("all 4", runner.cap_problems(world, 1, True)[0])

    def test_given_two_releases_when_real_starts_are_counted_then_each_has_its_own_cap(self):
        ledger = self.root / "real-starts.jsonl"
        ledger.write_text('{"run": 1}\n' * 4 + '{"run": 5}\n' * 2)
        for number in (5, 6):
            world = builder.World(self.root / f"world-{number}")
            self.assertEqual(runner.cap_problems(world, number, True), [])
        with ledger.open("a") as stream:
            stream.write('{"run": 6}\n')
        self.assertIn("all 3", runner.cap_problems(world, 6, True)[0])


if __name__ == "__main__":
    unittest.main()
