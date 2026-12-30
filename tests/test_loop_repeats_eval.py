"""The repeats eval case: its grader decides each paid run as the design's tables say, and its builder makes worlds that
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

ROOT = Path(__file__).resolve().parents[1]
CASE = ROOT / ".agents" / "evals" / "loop-repeats"
# The case's scripts import each other by name, as they do when one is run.
sys.path.insert(0, str(CASE))
try:
    import grade as grader
    import loop_repeats_world as builder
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


def flat(number):
    return (number, *copy.deepcopy(PASSING[number]))


class WorldCase(unittest.TestCase):
    """Builds worlds with this checkout's plugin. The sandbox's tools are stand-ins, since the stub needs no sandbox."""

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

    def test_given_real_starts_of_e1_and_e2_when_another_is_checked_then_each_has_one_apart_from_other_releases(self):
        world, ledger = builder.World(self.root / "world-E1"), self.root / "real-starts.jsonl"
        ledger.write_text('{"run": 1}\n' * 4 + '{"run": 5}\n' * 2)
        for number in ("E1", "E2"):
            self.assertEqual(runner.cap_problems(world, number, False), [])
        with ledger.open("a") as stream:
            stream.write('{"run": "E1"}\n')
        for repeat_authorized in (False, True):
            self.assertIn("allows no other", runner.cap_problems(world, "E1", repeat_authorized)[0])
        self.assertEqual(runner.cap_problems(world, "E2", False), [])
        with ledger.open("a") as stream:
            stream.write('{"run": "E2"}\n')
        for number in ("E1", "E2"):
            self.assertIn("all 2 real starts of decision O47", runner.cap_problems(world, number, True)[0])

    def test_given_another_prompt_when_checked_then_only_that_of_part_e_is_accepted(self):
        world = self.build(3)
        self.assertEqual(runner.prompt_problems(world), [])
        prompt = world.plugin / "loop" / "prompt.md"
        prompt.write_text("- `open_items`: the items, each with `fix_due`.\n")
        problems = "\n".join(runner.prompt_problems(world))
        for text in ("still mentions `open_items`", "still mentions `fix_due`", "doesn't hold In `fix` mode"):
            self.assertIn(text, problems)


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
        for plan, reasons in (("run-E1-no-match", ("same_as is None, not 1", "there is a new item #401")),
                              ("run-E1-wrong-match", ("same_as is 2, not 1", "the unrelated item #2 changed")),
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
        for reason in ("#1's source is skills/prepare-release", "no brief from this run", "its old cause",
                       "don't start with its old source"):
            self.assertIn(reason, reasons)

    def test_given_a_small_issues_file_when_a_real_start_is_made_then_nothing_starts_or_counts(self):
        world = self.build("E1")
        run_dir = self.root / "run"
        run_dir.mkdir()
        (run_dir / "issues.txt").write_text("#1\tlisted\tr\tscripts/check.sh\t-\tA cause\n")
        (run_dir / "input.json").write_text(json.dumps({"issues": str(run_dir / "issues.txt")}))
        prompt = f"Read it.\n\nThe review's input is the JSON file {run_dir / 'input.json'}.\n"
        with contextlib.redirect_stdout(io.StringIO()):
            code = starter.main([str(world.root), "real", f"touch {run_dir / 'started'}", "-p", prompt])
        self.assertEqual(code, starter.REFUSED)
        self.assertFalse((run_dir / "started").exists() or (self.root / "real-starts.jsonl").exists())
        result = grader.grade(world.root)
        self.assertEqual(result.outcome, grader.NOT_STARTED)
        self.assertIn("finds ['#1'], not #1 and #2", "\n".join(result.reasons))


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
                             ("run-E2-note-only", "the verdict is note-only: the review did not pass"),
                             ("run-E2-other-file", "the fix holds docs/releasing.md, which it may not change")):
            with self.subTest(plan):
                world = builder.build("E2", self.root / plan, self.claude, "HEAD", first.root)
                code, output = self.start_stub(world, plan)
                self.assertEqual(code, 1, output)
                self.assertIn(reason, output)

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


if __name__ == "__main__":
    unittest.main()
