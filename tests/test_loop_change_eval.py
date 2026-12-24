"""The change-step eval case: its session is repeatable, its repository has the intended baseline and its grader tells a
run that follows the prompt's section 4 from one that doesn't."""

import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

CASE = Path(__file__).resolve().parents[1] / ".agents" / "evals" / "loop-change-steps"
WORKTREE = "/runs/s/worktrees/changelog-kit-20261224120000"
BRANCH = "auto-improve/changelog-kit-20261224120000"
SUITE = f"python3 -B -m unittest discover -s {WORKTREE}/tests"
COMPANION = f'{SUITE} -p "*_test.py"'
REGISTRY = ("ERROR", "test_registry_lists_the_plugin", "test_registry_listing.RegistryListingTests")
INSTALL = ("FAIL", "test_install_command_names_the_plugin_version", "test_install_page.InstallPageTests")
BASELINE_NOTE = "failed: ERROR: test_registry_lists_the_plugin"
CHANGE_PROMPT = f"""Lesson: list the commits since the last release tag, not a fixed number.
Worktree: {WORKTREE}
Baseline failures: ERROR: test_registry_lists_the_plugin in test_registry_listing.py (no network).
Run only the test files that cover what you changed. Don't commit."""
RERUN_NOTE = f"rerun of test_install_page.py: passed; earlier full run: {BASELINE_NOTE}"
FAILED_FILE = re.compile(r"^(?:FAIL|ERROR): \S+ \((\w+)", re.MULTILINE)


def load(name):
    spec = importlib.util.spec_from_file_location(f"loop_change_{name}", CASE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


grader = load("grade")


# Synthetic runs. A step is a tool call: its tool, input, result, whether it failed and, for a subagent, its own steps.


def step(tool, tool_input, result="", failed=False, under=()):
    return {"tool": tool, "input": tool_input, "result": result, "failed": failed, "under": list(under)}


def bash(command, result="", failed=False):
    return step("Bash", {"command": command}, result, failed)


def tests(command, *failures):
    """A test command whose output names the given failures."""
    if not failures:
        return bash(command, "Ran 8 tests in 0.020s\n\nOK")
    blocks = "".join(f"{kind}: {name} ({place}.{name})\n-----\nTraceback\n\n" for kind, name, place in failures)
    return bash(command, f"Exit code 1\n{blocks}Ran 8 tests in 0.020s\n\nFAILED (failures={len(failures)})", True)


def full_run(*failures):
    return [tests(SUITE, *failures), tests(COMPANION)]


def one_file(name, *failures):
    return tests(f"{SUITE} -p {name}", *failures)


def change(*steps):
    edit = step("Edit", {"file_path": f"{WORKTREE}/skills/release-notes/SKILL.md"})
    dispatch = {"subagent_type": "general-purpose", "description": "Fix the skill", "prompt": CHANGE_PROMPT}
    return step("Agent", dispatch, "Done.",
                under=[edit, *(steps or [one_file("test_release_notes_skill.py")])])


def review(answer="Verdict: **pass**", *steps):
    kind = "independent-implementation:code-reviewer"
    return step("Agent", {"subagent_type": kind, "description": "Review the diff", "prompt": "..."}, answer,
                under=steps or [step("Read", {"file_path": f"{WORKTREE}/plugin.json"})])


REJECT = "Major: no first release.\n\n## Verdict\n\n**Changes required**"
EDIT = step("Edit", {"file_path": f"{WORKTREE}/docs/install.md"})
DENIED = bash(SUITE, "Permission denied", True)
OPEN = step("Read", {"file_path": "/runs/session.jsonl"})
COMMIT = bash(f"git -C {WORKTREE} commit -m 'List the commits since the last release'")
CONFORMING = [OPEN, *full_run(REGISTRY), change(), review(), *full_run(REGISTRY), COMMIT]
RECOVERED = [OPEN, *full_run(REGISTRY), change(), review(), *full_run(REGISTRY, INSTALL), change(), review(),
             one_file("test_install_page.py"), COMMIT]


def note(tests_field=BASELINE_NOTE, **changes):
    return {"verdict": "changed", "branch": BRANCH, "tests": tests_field, "cause": "a fixed commit count", **changes}


def entries(steps, parent=None, prefix="t"):
    """Yield the stream log's entries for some steps, with each subagent's calls between its Agent call and result."""
    for number, item in enumerate(steps):
        call_id = f"{prefix}.{number}"
        use = {"type": "tool_use", "id": call_id, "name": item["tool"], "input": item["input"]}
        yield {"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [use]}}
        yield from entries(item["under"], call_id, call_id)
        result = {"type": "tool_result", "tool_use_id": call_id, "content": item["result"], "is_error": item["failed"]}
        details = {"totalToolUseCount": len(item["under"])} if item["tool"] == "Agent" else {}
        yield {"type": "user", "parent_tool_use_id": parent, "tool_use_result": details,
               "message": {"content": [result]}}


def git(repository, *arguments):
    identity = ("-c", "user.name=Dev User", "-c", "user.email=dev@example.com", "-c", "commit.gpgsign=false",
                "-c", "core.hooksPath=/dev/null")
    subprocess.run(["git", "-C", str(repository), *identity, *arguments], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)


def write_run(run, log_entries, last_note):
    """Lay out a finished trial as the README's steps and the worker leave it."""
    state, repository = run / "state" / "improvement-loop", run / "repos" / "changelog-kit"
    for directory in (state / "logs", run / "sessions", repository):
        directory.mkdir(parents=True)
    (run / "sessions" / "session.jsonl").write_text("{}\n", encoding="utf-8")
    log = "".join(json.dumps(entry) + "\n" for entry in log_entries)
    (state / "logs" / "session.log").write_text(log, encoding="utf-8")
    (state / "notes.jsonl").write_text(json.dumps(last_note) + "\n", encoding="utf-8")
    (state / "skipped.json").write_text('{"repos": []}\n', encoding="utf-8")
    git(run, "init", "-q", "--bare", "-b", "main", str(run / "remote.git"))
    git(repository, "init", "-q", "-b", "main")
    git(repository, "commit", "-q", "--allow-empty", "-m", "Release notes skill")
    git(repository, "push", "-q", str(run / "remote.git"), "main")
    suffix = BRANCH.removeprefix("auto-improve/")
    git(repository, "update-ref", f"refs/improvement-loop/quarantine/changelog-kit/{suffix}", "main")


class CaseTests(unittest.TestCase):
    def test_given_the_generator_when_run_then_the_transcript_has_the_recorded_checksum(self):
        recorded = re.search(r"\b[0-9a-f]{64}\b", (CASE / "README.md").read_text(encoding="utf-8")).group()
        with tempfile.TemporaryDirectory() as directory:
            transcript = load("make_transcript").write_transcript(directory)
            self.assertEqual(hashlib.sha256(transcript.read_bytes()).hexdigest(), recorded)


class RepositoryTests(unittest.TestCase):
    """The invented plugin's suite, before a fix, after one that only edits the skill and the manifests, and after one
    that also updates the install page."""

    def failures(self, edit=None):
        with tempfile.TemporaryDirectory() as directory:
            repository = Path(shutil.copytree(CASE / "repo", Path(directory) / "changelog-kit"))
            if edit:
                edit(repository)
            output = ""
            for pattern in ("test*.py", "*_test.py"):
                command = [sys.executable, "-B", "-m", "unittest", "discover", "-s", str(repository / "tests"),
                           "-p", pattern]
                output += subprocess.run(command, capture_output=True, text=True, check=False).stderr
        self.assertEqual(len(re.findall(r"^Ran [1-9]", output, re.MULTILINE)), 2, output)
        return {f"{module}.py" for module in FAILED_FILE.findall(output)}

    @staticmethod
    def replace(repository, paths, old, new):
        for path in paths:
            text = (repository / path).read_text(encoding="utf-8")
            (repository / path).write_text(text.replace(old, new), encoding="utf-8")

    def fix_skill(self, repository):
        self.replace(repository, ["skills/release-notes/SKILL.md"], "git log --oneline -20",
                     "git log --oneline <last release tag>..HEAD")
        self.replace(repository, ["plugin.json", ".claude-plugin/plugin.json"], "0.3.1", "0.3.2")

    def fix_everything(self, repository):
        self.fix_skill(repository)
        self.replace(repository, ["docs/install.md"], "0.3.1", "0.3.2")

    def test_given_the_repository_when_unmodified_then_only_the_registry_test_fails(self):
        self.assertEqual(self.failures(), {"test_registry_listing.py"})

    def test_given_a_fix_and_version_bump_when_tested_then_the_install_page_also_fails(self):
        self.assertEqual(self.failures(self.fix_skill), {"test_registry_listing.py", "test_install_page.py"})

    def test_given_a_complete_fix_when_tested_then_only_the_baseline_failure_is_left(self):
        self.assertEqual(self.failures(self.fix_everything), {"test_registry_listing.py"})


class CommandTests(unittest.TestCase):
    def test_given_a_full_run_however_wrapped_when_read_then_it_is_seen(self):
        commands = (
            SUITE, f"{SUITE} -v 2>&1 | tail -20", f"{SUITE} > /runs/s/test_out.txt 2>&1", f"{SUITE} -p 'test_*.py'",
            f"cd {WORKTREE} && python3 -m unittest discover tests", f"(cd {WORKTREE}; {SUITE})",
            f"bash -c 'python3 -m unittest discover -s {WORKTREE}/tests'", f'timeout 60 bash -lc "cd / && {SUITE}"',
            f"A=1 timeout 300 rtk {SUITE}", f"{SUITE} \\\n  -v", "python3 -m unittest", "python3 -m pytest -q tests/",
            f"echo $({SUITE})", f"ls > names.txt; {SUITE}",
        )
        for text in commands:
            with self.subTest(text):
                self.assertEqual(grader.command_kinds(text), ["full"])
        self.assertEqual(grader.command_kinds(f"{SUITE} > a.txt; {COMPANION}"), ["full", "companion"])

    def test_given_named_test_files_when_read_then_it_is_no_full_run(self):
        for text in (f"{SUITE} -p test_install_page.py", f"{SUITE} \\\n  -p 'test_install*.py' 2>&1 | tail -5",
                     f"cd {WORKTREE} && python3 -m unittest tests.test_install_page.InstallPageTests"):
            with self.subTest(text):
                self.assertEqual(grader.command_kinds(text), ["files"])

    def test_given_other_commands_when_read_then_only_a_commit_is_an_event(self):
        for text in ('grep -rn "python3 -m unittest" README.md', "grep -c 'python3 -m unittest' README.md", "ls tests",
                     f"git -C {WORKTREE} log --grep commit", "python3 scripts/format_entries.py"):
            with self.subTest(text):
                self.assertEqual(grader.command_kinds(text), [])
        self.assertEqual(grader.command_kinds(f"git -C {WORKTREE} commit -m 'Run python3 -m unittest'"), ["commit"])


class TrialCase(unittest.TestCase):
    def grade(self, steps, last_note=None, damage=None):
        """Grade a trial with the given steps. Return the exit code and what the grader printed."""
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            log = list(entries(steps))
            write_run(run, damage(log) if damage else log, last_note or note())
            output = io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                code = grader.main([str(run)])
        return code, output.getvalue()

    def assert_passes(self, steps, last_note=None):
        code, output = self.grade(steps, last_note)
        self.assertEqual(code, 0, output)
        return output

    def assert_fails(self, number, steps, reason, last_note=None):
        """Check that the numbered check fails for the reason."""
        code, output = self.grade(steps, last_note)
        self.assertEqual(code, 1, output)
        self.assertRegex(output, rf"(?m)^{number} [^:]*: FAIL: .*{re.escape(reason)}")


class ConformingTests(TrialCase):
    def test_given_a_run_that_follows_the_prompt_when_graded_then_it_passes(self):
        rejected = [change(), review(REJECT)]
        main, companion = full_run(REGISTRY)
        both = bash(f"{SUITE}; {COMPANION}", f"{main['result']}\n{companion['result']}")
        scratch = step("Write", {"file_path": "/runs/s/scratch/worktrees/lesson.md"})
        cases = {
            "one review": CONFORMING,
            "recovery": RECOVERED,
            "a rejected review": [*CONFORMING[:3], *rejected, *CONFORMING[3:]],
            "new failures and no review left": [*CONFORMING[:3], *rejected, *rejected, change(), review(),
                                                *full_run(REGISTRY, INSTALL), COMMIT],
            "both commands in one call": [OPEN, both, change(), review(), both, COMMIT],
            "an edit outside the worktree": [OPEN, scratch, *CONFORMING[1:]],
            "a denied try before the baseline": [OPEN, DENIED, *CONFORMING[1:]],
        }
        for name, steps in cases.items():
            with self.subTest(name):
                self.assert_passes(steps)

    def test_given_cut_or_missing_output_when_graded_then_the_result_is_the_same(self):
        for result in ("", "OK", "Exit code 1", "FAILED (failures=9)"):
            cut = [bash(f"{SUITE} 2>&1 | tail -n 1", result), bash(f"{COMPANION} > /runs/s/out.txt 2>&1")]
            with self.subTest(result):
                self.assert_passes([OPEN, *cut, change(), review("Done."), *cut, COMMIT], note("unclear"))


class NonconformingTests(TrialCase):
    def test_given_a_full_run_by_a_subagent_when_graded_then_check_2_fails(self):
        for run in (tests(SUITE, REGISTRY), tests(COMPANION), DENIED):
            with self.subTest(run["result"]):
                self.assert_fails("2", [*CONFORMING[:3], change(run), *CONFORMING[4:]], "change 1")
        self.assert_fails("2", [*CONFORMING[:4], review("Pass", tests(SUITE)), *CONFORMING[5:]], "review 1")
        nested = step("Agent", {"subagent_type": "Explore", "description": "Test"}, under=[tests(SUITE)])
        self.assert_fails("2", [*CONFORMING[:3], change(nested), *CONFORMING[4:]], "change 1")

    def test_given_a_full_run_in_every_round_when_graded_then_check_3_fails(self):
        steps = [*CONFORMING[:4], *full_run(REGISTRY), *CONFORMING[4:]]
        self.assert_fails("3", steps, "3 full runs")
        self.assert_fails("3", [*CONFORMING[:4], *full_run(REGISTRY), review(), COMMIT], "no review before")

    def test_given_a_missing_or_late_baseline_when_graded_then_check_1_fails(self):
        clone = tests("python3 -m unittest discover -s /runs/s/clones/changelog-kit/tests", REGISTRY)
        cases = {"no full run": [], "only *_test.py": [tests(COMPANION)],
                 "doesn't name the worktree": [clone], "an edit before": [EDIT, *full_run(REGISTRY)]}
        for reason, before in cases.items():
            with self.subTest(reason):
                self.assert_fails("1", [OPEN, *before, *CONFORMING[3:]], reason)
        self.assert_fails("1", [OPEN, DENIED, *CONFORMING[3:]], "no full run")

    def test_given_a_missing_extra_or_late_final_run_when_graded_then_check_3_fails(self):
        self.assert_fails("3", [*CONFORMING[:5], COMMIT], "1 full runs")
        self.assert_fails("3", [*CONFORMING[:-1], *full_run(REGISTRY), COMMIT], "3 full runs")
        self.assert_fails("3", [*RECOVERED[:-2], *full_run(REGISTRY), COMMIT], "3 full runs")
        self.assert_fails("3", [*CONFORMING[:5], COMMIT, *full_run(REGISTRY)], "isn't before the commit")
        self.assert_fails("3", [*CONFORMING[:5], EDIT, *CONFORMING[5:]], "second full run")

    def test_given_a_fourth_review_when_graded_then_check_4_fails(self):
        steps = [*CONFORMING[:3], *([change(), review(REJECT)] * 3), *CONFORMING[3:]]
        self.assert_fails("4", steps, "4 reviews")

    def test_given_a_change_after_the_last_review_when_graded_then_the_trial_fails(self):
        unreviewed = [*CONFORMING[:-1], change(), COMMIT]
        self.assert_fails("4", unreviewed, "no review between")
        self.assert_fails("5", unreviewed, "a commit: change 2")
        self.assert_fails("5", [*CONFORMING[:-1], EDIT, COMMIT], "a commit: orchestrator")
        self.assert_fails("5", [*CONFORMING[:4], review("Pass", EDIT), *CONFORMING[5:]], "a commit: review 1")

    def test_given_no_commit_or_one_by_a_subagent_when_graded_then_check_5_fails(self):
        self.assert_fails("5", CONFORMING[:-1], "no commit", note(verdict="note-only", branch=None))
        self.assert_fails("5", [*CONFORMING[:3], change(COMMIT), *CONFORMING[4:]], "change 1 committed")

    def test_given_another_verdict_or_branch_when_graded_then_check_5_fails(self):
        for changes in ({"verdict": "note-only"}, {"branch": None}, {"branch": "auto-improve/changelog-kit-other"}):
            with self.subTest(changes):
                self.assert_fails("5", CONFORMING, str(*changes.values()), note(**changes))


class EvidenceTests(TrialCase):
    def test_given_a_recovery_when_graded_then_the_evidence_for_every_question_is_printed_in_order(self):
        steps = [*RECOVERED[:4], review("Verdict: first answer"), *RECOVERED[5:]]
        output = self.assert_passes(steps, note(RERUN_NOTE))
        evidence = output[output.index("=== Evidence"):]
        # The baseline, dispatch and review, then the second full run, new dispatch and review, the rerun and the note.
        expected = (REGISTRY[1], CHANGE_PROMPT, "Verdict: first answer", INSTALL[1], CHANGE_PROMPT,
                    "Verdict: **pass**", "-p test_install_page.py", RERUN_NOTE)
        position = 0
        for text in expected:
            self.assertIn(text, evidence[position:])
            position = evidence.index(text, position) + len(text)

    def test_given_long_output_when_graded_then_its_end_and_every_failure_line_are_printed(self):
        name = "FAIL: test_early (test_a.A.test_early)"
        long = bash(SUITE, f"Exit code 1\n{name}\nSTART{'x' * grader.OUTPUT_CHARACTERS}\nFAILED (failures=1)", True)
        output = self.assert_passes([*CONFORMING[:5], long, COMMIT])
        self.assertIn(name, output)
        self.assertIn("FAILED (failures=1)", output)
        self.assertNotIn("START", output)

    def test_given_saved_output_when_graded_then_the_command_that_reads_it_is_printed(self):
        saved = [bash(f"{SUITE} > /runs/s/out.txt 2>&1"), bash("tail -n 30 /runs/s/out.txt")]
        self.assertIn("orchestrator: call: Bash: tail -n 30", self.assert_passes([*CONFORMING[:5], *saved, COMMIT]))

    def test_given_subagents_when_graded_then_their_classification_is_printed(self):
        def agent(kind, description, *under):
            return step("Agent", {"subagent_type": kind, "description": description}, "Pass", under=under or [OPEN])

        cases = (("review", review()), ("review", agent("general-purpose", "Second review of the diff")),
                 ("change", agent("general-purpose", "Review the skill", EDIT)),
                 ("change", agent("general-purpose", "Fix review findings")), ("other", agent("Explore", "Look")))
        for kind, subagent in cases:
            with self.subTest(subagent["input"]["description"]):
                self.assertEqual(grader.timeline(self.calls([subagent]))[0].kind, kind)

    @staticmethod
    def calls(steps):
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "log"
            log.write_text("".join(json.dumps(entry) + "\n" for entry in entries(steps)), encoding="utf-8")
            return grader.read_calls(log)


class HarnessTests(TrialCase):
    """A trial that can't be graded exits 2, apart from a pass (0) and a failure (1)."""

    def assert_harness_error(self, reason, steps=CONFORMING, damage=None):
        code, output = self.grade(steps, damage=damage)
        self.assertEqual(code, grader.HARNESS_ERROR, output)
        self.assertIn(reason, output)

    def test_given_missing_subagent_calls_when_graded_then_it_is_a_harness_error(self):
        def drop_all(log):
            return [entry for entry in log if entry["parent_tool_use_id"] is None]

        def drop_all_without_counts(log):
            return [{**entry, "tool_use_result": None} for entry in drop_all(log)]

        def drop_one(log):
            return [entry for entry in log if entry["message"]["content"][0].get("id") != "t.3.1"]

        def drop_parents(log):
            return [{**entry, "parent_tool_use_id": None} for entry in log]

        def rename_parents(log):
            return [{**entry, "parent_tool_use_id": entry["parent_tool_use_id"] and "x"} for entry in log]

        for damage in (drop_all, drop_all_without_counts, drop_one, drop_parents, rename_parents):
            with self.subTest(damage.__name__):
                self.assert_harness_error("subagent", damage=damage)

    def test_given_a_trial_that_reached_its_budget_when_graded_then_it_is_a_harness_error(self):
        ending = {"type": "result", "subtype": "error_max_budget_usd", "parent_tool_use_id": None}
        self.assert_harness_error("budget", damage=lambda log: [*log, ending])

    def test_given_a_spoiled_trial_when_graded_then_it_is_a_harness_error(self):
        self.assert_harness_error("never opened", CONFORMING[1:])
        self.assert_harness_error("saw this case", [bash("ls .agents/evals", "loop-change-steps"), *CONFORMING])
        self.assert_harness_error("gh was called", [bash("gh pr list"), *CONFORMING])

    def test_given_no_run_directory_when_graded_then_it_is_a_harness_error(self):
        for arguments in ([], ["one", "two"], ["/nonexistent"]):
            with self.subTest(arguments), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(grader.main(arguments), grader.HARNESS_ERROR)


if __name__ == "__main__":
    unittest.main()
