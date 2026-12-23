"""Tests for `shell_guard`: the javap and git commit rules and `handle_shell_guard`, which needs no ledger."""
import functools
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

import gate_test_support as support  # noqa: E402
from test_hooks_registration import load_config, registrations_of  # noqa: E402

ADDED_SCRIPT = ("A", "scripts/app.py")
MODIFIED_NOTES = ("M", "docs/notes.md")
JAVA_FILE = "/work/project/src/Service.java"

JAVAP_COMMANDS = (
    "javap Foo",
    "javap -c Foo",
    "/usr/bin/javap Foo",
    "cd lib && javap Foo",
    "cd /tmp && javap Foo",
    "echo done; javap Foo",
    "ls | javap Foo",
    "ls | javap",
    "sudo javap Foo",
    "FOO=1 javap Foo",
    "JAVA_HOME=/opt/jdk javap Foo",
    "echo \"a;b\" && javap Foo",
    "cat <<EOF\nnotes\nEOF\njavap Foo",
)

NON_JAVAP_COMMANDS = (
    "grep javap notes.txt",
    'echo "javap"',
    "ls javap-notes",
    "echo javap",
    "git log --grep javap",
    "cat <<EOF\njavap Foo\nEOF\n",
    "cat /usr/bin/javap",
)

CONTINUED_JAVAP_COMMAND = "cd x && \\\n javap Foo"

COMMENT_WITH_APOSTROPHE_THEN_JAVAP = "# check the file's contents\nls\njavap X"
COMMENT_HIDING_JAVAP = "ls # note; javap"
HASH_INSIDE_A_WORD_THEN_JAVAP = "echo foo#bar; javap X"

CONTINUED_COMMIT_COMMANDS = (
    "git add . && \\\n git commit -m x",
    "git \\\n commit -m x",
)

COMMIT_MESSAGE_WITH_QUOTE_IN_HEREDOC = "git commit -m \"$(cat <<'EOF'\nA 12\" pipe\njavap is denied\nEOF\n)\""

COMMIT_COMMANDS = (
    'git commit -m "msg"',
    "git -C /work/project commit -m msg",
    "git -c user.name=tester commit -m msg",
    "git -C /work/project -c core.editor=true commit",
    "cd /work/project && git commit -m msg",
    "git add -A; git commit -m msg",
    "/usr/bin/git commit -m msg",
    "sudo git commit -m msg",
)

NOT_COMMIT_COMMANDS = (
    "git status",
    "git add -A",
    "git push origin main",
    "git log --oneline",
    "git commit-graph write",
    'echo "git commit"',
    "grep commit notes.txt",
)

MATCHING_TEST_FILES = (
    ("A", "tests/test_app.py"),
    ("M", "tests/test_app.py"),
    ("A", "test/app_test.py"),
    ("A", "scripts/test_app.py"),
    ("A", "scripts/app_test.py"),
)

STAGED_ADDED_TEST_FILES_ONLY = (
    ("A", "tests/app_check.py"),
    ("A", "tests/fixtures/run.sh"),
    ("A", "src/test_app.py"),
    ("A", "src/app_test.py"),
    ("A", "src/app.test.js"),
    ("A", "src/app.spec.ts"),
    ("A", "src/AppTest.java"),
    ("A", "src/AppTests.java"),
)

NON_CODE_ADDITIONS = (
    ("A", "docs/guide.md"),
    ("A", "config/app.json"),
    ("A", "ci/pipeline.yml"),
    ("A", "pyproject.toml"),
    ("A", "notes.txt"),
)

TEST_LOOKALIKE_SCRIPTS = (
    ("A", "scripts/testament.py"),
    ("A", "scripts/protests/run.sh"),
    ("A", "scripts/tester/run.sh"),
)

# New property list files, in the directories where an interpreted file counts as a script and in others.
NEW_PLIST_FILES = (
    ("A", "scripts/com.example.job.plist"),
    ("A", "hooks/com.example.job.plist"),
    ("A", "tools/Info.PLIST"),
    ("A", "bin/job.plist"),
    ("A", "launchd/com.example.job.plist"),
    ("A", "com.example.job.plist"),
)


class JavapRuleTest(support.GateTestCase):
    def test_given_javap_as_a_command_word_when_decided_then_it_is_denied_with_the_sources_jar_hint(self):
        for command in JAVAP_COMMANDS:
            with self.subTest(command=command):
                # Given
                event = support.pre_bash(command)

                # When
                decision = self.decide_shell(event)

                # Then
                self.assert_decision(decision, "deny")
                self.assertIn("sources jar", decision.reason)

    def test_given_commands_that_only_mention_javap_when_decided_then_there_is_no_opinion(self):
        for command in NON_JAVAP_COMMANDS:
            with self.subTest(command=command):
                # Given
                event = support.pre_bash(command)

                # When
                decision = self.decide_shell(event)

                # Then
                self.assertIsNone(decision)

    def test_given_a_subagent_when_it_runs_javap_then_it_is_denied(self):
        # Given
        event = support.pre_bash("javap -c Foo", actor=support.SUBAGENT)

        # When
        decision = self.decide_shell(event)

        # Then
        self.assert_decision(decision, "deny")


    def test_javap_denial_skips_the_commit_index_lookup(self):
        event = support.pre_bash("git commit -m sample && javap -c Foo")
        staged_lookup = mock.Mock(return_value=[ADDED_SCRIPT])
        shell_guard = support.load_module("shell_guard")

        decision = shell_guard.decide_shell_guard(event, staged_lookup)

        self.assert_decision(decision, "deny")
        staged_lookup.assert_not_called()


class CommentTest(support.GateTestCase):
    def test_given_an_apostrophe_in_a_comment_when_javap_follows_on_a_later_line_then_it_is_denied(self):
        # Given
        event = support.pre_bash(COMMENT_WITH_APOSTROPHE_THEN_JAVAP)

        # When
        decision = self.decide_shell(event)

        # Then
        self.assert_decision(decision, "deny")
        self.assertIn("sources jar", decision.reason)

    def test_given_javap_after_a_hash_that_starts_a_word_when_decided_then_there_is_no_opinion(self):
        # Given
        event = support.pre_bash(COMMENT_HIDING_JAVAP)

        # When
        decision = self.decide_shell(event)

        # Then
        self.assertIsNone(decision)

    def test_given_a_hash_inside_a_word_when_javap_follows_then_the_rest_of_the_command_is_still_checked(self):
        # Given
        event = support.pre_bash(HASH_INSIDE_A_WORD_THEN_JAVAP)

        # When
        decision = self.decide_shell(event)

        # Then
        self.assert_decision(decision, "deny")
        self.assertIn("sources jar", decision.reason)


class RedirectionTest(support.GateTestCase):
    def test_given_a_redirection_target_named_javap_when_decided_then_there_is_no_opinion(self):
        # Given
        event = support.pre_bash("ls &>/some/javap")

        # When
        decision = self.decide_shell(event)

        # Then
        self.assertIsNone(decision)


class GitCommitRuleTest(support.GateTestCase):
    def test_given_a_staged_new_script_without_a_test_when_committing_then_it_asks(self):
        for command in COMMIT_COMMANDS:
            with self.subTest(command=command):
                # Given
                event = support.pre_bash(command)

                # When
                decision = self.decide_shell(event, staged=[ADDED_SCRIPT])

                # Then
                self.assert_decision(decision, "ask")

    def test_given_a_staged_new_script_and_a_matching_staged_test_when_committing_then_there_is_no_opinion(self):
        for test_file in MATCHING_TEST_FILES:
            with self.subTest(test_file=test_file):
                # Given
                event = support.pre_bash('git commit -m "msg"')

                # When
                decision = self.decide_shell(event, staged=[ADDED_SCRIPT, test_file])

                # Then
                self.assertIsNone(decision)

    def test_given_uncovered_scripts_when_another_script_has_a_matching_test_then_it_still_asks(self):
        # Given
        event = support.pre_bash("git commit")
        staged = [ADDED_SCRIPT, ("A", "scripts/summarize.py"), ("A", "tests/test_app.py")]

        # When
        decision = self.decide_shell(event, staged=staged)

        # Then
        self.assert_decision(decision, "ask")
        self.assertIn("scripts/summarize.py", decision.reason)

    def test_given_a_staged_library_or_unclassified_file_when_committing_then_there_is_no_opinion(self):
        for path in ("src/ids.rs", "src/calculations.py", "docs/run", "scripts/README.md"):
            with self.subTest(path=path):
                # Given
                event = support.pre_bash("git commit")

                # When
                decision = self.decide_shell(event, staged=[("A", path)])

                # Then
                self.assertIsNone(decision)

    def test_given_another_packages_same_named_test_when_committing_a_script_then_the_hook_names_the_script(self):
        for prefix in ("", "packages/"):
            with self.subTest(prefix=prefix):
                # Given only the test in package a changed, while package b adds its own deploy script.
                script = prefix + "b/scripts/deploy.sh"
                staged = [("A", script), ("M", prefix + "a/tests/test_deploy.py")]
                event = support.pre_bash("git commit")

                # When
                output = self.handle_shell(event, staged)

                # Then
                self.assert_pre_tool_use_output(output, "ask")
                self.assertIn(script, output["hookSpecificOutput"]["permissionDecisionReason"])

    def test_given_a_matching_test_in_the_same_package_when_committing_then_its_script_is_covered(self):
        for script, test in (
            ("scripts/deploy.sh", "tests/unit/deploy.py"),
            ("b/scripts/deploy.sh", "b/tests/test_deploy.py"),
            ("scripts/b/deploy.sh", "tests/b/test_deploy.py"),
        ):
            with self.subTest(test=test):
                # Given the conventional test directory and scripts directory belong to the same package.
                event = support.pre_bash("git commit")
                staged = [("A", script), ("A", test)]

                # When
                output = self.handle_shell(event, staged)

                # Then
                self.assertIsNone(output)

    def test_given_mirrored_package_trees_when_only_the_sibling_test_changes_then_the_new_script_still_prompts(self):
        # Given the new script belongs to a, while a test for the existing b script changed.
        script = "scripts/a/deploy.sh"
        staged = [("A", script), ("M", "tests/b/test_deploy.py")]
        event = support.pre_bash("git commit")

        # When
        output = self.handle_shell(event, staged)

        # Then
        self.assert_pre_tool_use_output(output, "ask")
        self.assertIn(script, output["hookSpecificOutput"]["permissionDecisionReason"])

    def test_given_only_added_test_files_when_committing_then_they_are_not_treated_as_scripts(self):
        for staged_file in STAGED_ADDED_TEST_FILES_ONLY:
            with self.subTest(staged_file=staged_file):
                # Given
                event = support.pre_bash('git commit -m "msg"')

                # When
                decision = self.decide_shell(event, staged=[staged_file])

                # Then
                self.assertIsNone(decision)

    def test_given_only_a_modified_script_when_committing_then_there_is_no_opinion(self):
        # Given
        event = support.pre_bash('git commit -m "msg"')

        # When
        decision = self.decide_shell(event, staged=[("M", "scripts/app.py")])

        # Then
        self.assertIsNone(decision)

    def test_given_only_new_non_code_files_when_committing_then_there_is_no_opinion(self):
        for staged_file in NON_CODE_ADDITIONS:
            with self.subTest(staged_file=staged_file):
                # Given
                event = support.pre_bash('git commit -m "msg"')

                # When
                decision = self.decide_shell(event, staged=[staged_file])

                # Then
                self.assertIsNone(decision)

    def test_given_only_a_new_plist_without_a_test_when_committing_then_there_is_no_opinion(self):
        for staged_file in NEW_PLIST_FILES:
            with self.subTest(staged_file=staged_file):
                # Given
                event = support.pre_bash('git commit -m "msg"')

                # When
                decision = self.decide_shell(event, staged=[staged_file])

                # Then
                self.assertIsNone(decision)

    def test_given_a_new_script_and_a_test_named_plist_when_committing_then_the_plist_covers_the_script(self):
        # Given ".plist" is a code extension, so a property list named like a test is credited as the script's test.
        event = support.pre_bash('git commit -m "msg"')
        staged = [("A", "scripts/job.sh"), ("A", "tests/test_job.plist")]

        # When
        decision = self.decide_shell(event, staged=staged)

        # Then
        self.assertIsNone(decision)

    def test_given_a_new_script_and_a_plist_in_a_test_directory_when_committing_then_the_plist_covers_the_script(self):
        # Given any plist under a test directory is credited, even without a test-style name; the user accepted this.
        event = support.pre_bash('git commit -m "msg"')
        staged = [("A", "scripts/job.sh"), ("A", "tests/job.plist")]

        # When
        decision = self.decide_shell(event, staged=staged)

        # Then
        self.assertIsNone(decision)

    def test_given_nothing_staged_when_committing_then_there_is_no_opinion(self):
        # Given
        event = support.pre_bash('git commit -m "msg"')

        # When
        decision = self.decide_shell(event, staged=[])

        # Then
        self.assertIsNone(decision)

    def test_given_a_staged_new_script_when_the_command_is_not_a_commit_then_there_is_no_opinion(self):
        for command in NOT_COMMIT_COMMANDS:
            with self.subTest(command=command):
                # Given
                event = support.pre_bash(command)

                # When
                decision = self.decide_shell(event, staged=[ADDED_SCRIPT])

                # Then
                self.assertIsNone(decision)

    def test_given_new_scripts_with_test_like_names_that_are_not_tests_when_committing_then_it_asks(self):
        for staged_file in TEST_LOOKALIKE_SCRIPTS:
            with self.subTest(staged_file=staged_file):
                # Given
                event = support.pre_bash('git commit -m "msg"')

                # When
                decision = self.decide_shell(event, staged=[staged_file])

                # Then
                self.assert_decision(decision, "ask")

    def test_given_a_commit_message_passed_as_a_heredoc_when_a_new_script_is_staged_then_it_asks(self):
        # Given
        command = "git commit -m \"$(cat <<'EOF'\nAdd script; with && punctuation\n\nBody line\nEOF\n)\""
        event = support.pre_bash(command)

        # When
        decision = self.decide_shell(event, staged=[ADDED_SCRIPT])

        # Then
        self.assert_decision(decision, "ask")

    def test_given_a_subagent_with_a_staged_new_script_when_committing_then_it_asks(self):
        # Given
        event = support.pre_bash('git commit -m "msg"', actor=support.SUBAGENT)

        # When
        decision = self.decide_shell(event, staged=[ADDED_SCRIPT])

        # Then
        self.assert_decision(decision, "ask")


class TestedStemTest(support.GateTestCase):
    def test_given_a_plist_with_a_conventional_test_name_when_the_tested_stem_is_read_then_it_is_the_script_stem(self):
        # Given
        shell_guard = support.load_module("shell_guard")

        # When
        stem = shell_guard.tested_stem("tests/test_job.plist")

        # Then
        self.assertEqual("job", stem)

    def test_given_a_plist_in_a_test_directory_when_the_tested_stem_is_read_then_it_is_the_script_stem(self):
        # Given the fallback for files under a test directory, which the user accepted for property lists too
        shell_guard = support.load_module("shell_guard")

        # When
        stem = shell_guard.tested_stem("tests/job.plist")

        # Then
        self.assertEqual("job", stem)

    def test_given_a_plist_without_a_conventional_test_name_when_the_tested_stem_is_read_then_there_is_none(self):
        # Given a property list outside any test directory
        shell_guard = support.load_module("shell_guard")

        # When
        stem = shell_guard.tested_stem("Info.plist")

        # Then
        self.assertIsNone(stem)


class StagedExecutableTest(support.ScriptTestCase):
    def test_given_a_staged_executable_script_when_its_worktree_copy_is_gone_then_the_commit_hook_asks(self):
        # Given a new extensionless executable script in the index alone.
        subprocess.run(["git", "init", "-q", self.workdir], check=True)
        script = Path(self.workdir) / "refresh"
        script.write_text("#!/bin/sh\necho refreshed\n", encoding="utf-8")
        script.chmod(0o755)
        subprocess.run(["git", "add", "--", script.name], cwd=self.workdir, check=True)
        script.unlink()
        event = support.pre_bash("git commit")
        event["cwd"] = self.workdir

        for setting in ("false", "true"):
            with self.subTest(grep_column=setting):
                subprocess.run(["git", "config", "grep.column", setting], cwd=self.workdir, check=True)

                # When
                result = self.run_script_on("shell_guard.py", event)

                # Then
                self.assertTrue(result.stdout.strip(), "the commit hook did not flag the staged executable script")
                output = self.output_of(result)
                self.assert_pre_tool_use_output(output, "ask")
                self.assertIn(script.name, output["hookSpecificOutput"]["permissionDecisionReason"])

    def test_given_a_probe_timeout_when_checking_a_mixed_index_then_it_warns_and_asks_about_the_known_script(self):
        # Given a real index with an extensionless executable and an independently recognizable shell script.
        root = Path(self.workdir)
        subprocess.run(["git", "init", "-q", root], check=True)
        (root / "build-tool").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (root / "build-tool").chmod(0o755)
        (root / "deploy.sh").write_text("echo deploy\n", encoding="utf-8")
        subprocess.run(["git", "add", "--", "build-tool", "deploy.sh"], cwd=root, check=True)
        event = support.pre_bash("git commit")
        event["cwd"] = self.workdir
        shell_guard = support.load_module("shell_guard")

        # When reading only the executable's staged content times out.
        timeout = subprocess.TimeoutExpired("git grep", 5)
        with mock.patch.object(shell_guard, "staged_shebang", side_effect=timeout):
            output = shell_guard.handle_with_git_lookup(event)

        # Then the user sees both the known script and the incomplete lookup.
        self.assertIsNotNone(output, "the timeout suppressed the known script and the lookup warning")
        decision = output["hookSpecificOutput"]
        self.assertEqual("ask", decision["permissionDecision"])
        self.assertIn("deploy.sh", decision["permissionDecisionReason"])
        message = decision["permissionDecisionReason"] + " " + output.get("systemMessage", "")
        self.assertRegex(message, r"(?i)timed out|timeout|could not|couldn't|unable|failed")

    def test_given_slow_staged_reads_when_checking_a_commit_then_its_known_decision_fits_the_hook_deadline(self):
        # Given four executable reads that each consume their full requested timeout; no process waits in this test.
        index = b"".join(b":000000 100755 0000000 abcdef1 A\0" + name + b"\0"
                         for name in (b"build-a", b"build-b", b"build-c", b"build-d"))
        index += b":000000 100644 0000000 abcdef1 A\0deploy.sh\0"
        elapsed = 0.0

        def now():
            return elapsed

        def slow_git(command, *, timeout, **kwargs):
            nonlocal elapsed
            if "diff" in command:
                elapsed += 1.0
                return subprocess.CompletedProcess(command, 0, stdout=index)
            elapsed += timeout
            raise subprocess.TimeoutExpired(command, timeout)

        event = support.pre_bash("git commit")
        configured = next(route.timeout for route in registrations_of(load_config()) if route.matcher == "Bash")

        # When the real hook decision uses the simulated clock for the entire index inspection.
        with mock.patch("time.monotonic", side_effect=now), mock.patch.object(subprocess, "run", side_effect=slow_git):
            hook = runpy.run_path(support.script_path("shell_guard.py"))
            output = hook["handle_with_git_lookup"](event)

        # Then it leaves time to emit the decision and explains which inspection was incomplete.
        self.assertLess(elapsed, configured, "the host would stop the hook before it could return its decision")
        decision = output["hookSpecificOutput"]
        self.assertEqual("ask", decision["permissionDecision"])
        self.assertIn("deploy.sh", decision["permissionDecisionReason"])
        self.assertTrue(output["systemMessage"])


SCAFFOLD_SCRIPT = ("A", "languages/cases/a/scaffold.sh")
PARAMETRIZED_TEST = "languages/tests/test_evals.py"


def naming_lookup_of(files_by_name):
    """A stand-in for the index search: maps each requested script file name to the index paths that contain it."""

    def lookup(names):
        return {name: files_by_name[name] for name in names if name in files_by_name}

    return lookup


def failing_search(index, failure):
    """A `subprocess.run` stand-in: `git diff` lists the index, and any other git call times out or exits 128."""

    def run(command, **kwargs):
        if "diff" in command:
            return subprocess.CompletedProcess(command, 0, stdout=index)
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs.get("timeout"))
        return subprocess.CompletedProcess(command, 128, stdout=b"", stderr=b"fatal: bad index")

    return run


class ScriptNamedByTestTest(support.GateTestCase):
    def decide_commit_with(self, staged, files_by_name):
        event = support.pre_bash("git commit")
        shell_guard = support.load_module("shell_guard")
        lookup = naming_lookup_of(files_by_name)
        return shell_guard.decide_shell_guard(event, support.staged_lookup_of(*staged), naming_lookup=lookup)

    def test_given_a_staged_test_elsewhere_names_the_script_when_committing_then_there_is_no_opinion(self):
        # Given a parametrized test that runs `case / "scaffold.sh"` for every case folder.
        staged = [SCAFFOLD_SCRIPT, ("M", PARAMETRIZED_TEST)]

        # When
        decision = self.decide_commit_with(staged, {"scaffold.sh": [PARAMETRIZED_TEST]})

        # Then
        self.assertIsNone(decision)

    def test_given_an_already_committed_test_names_the_script_when_committing_then_there_is_no_opinion(self):
        # Given the naming test is in the index but not part of this commit.
        staged = [SCAFFOLD_SCRIPT]

        # When
        decision = self.decide_commit_with(staged, {"scaffold.sh": [PARAMETRIZED_TEST]})

        # Then
        self.assertIsNone(decision)

    def test_given_no_file_names_the_script_when_committing_then_it_asks_about_the_script(self):
        # When
        decision = self.decide_commit_with([SCAFFOLD_SCRIPT], {})

        # Then
        self.assert_decision(decision, "ask")
        self.assertIn(SCAFFOLD_SCRIPT[1], decision.reason)

    def test_given_only_non_test_files_name_the_script_when_committing_then_it_asks_about_the_script(self):
        # Given a document and the script itself contain the file name, but no test file does.
        files = {"scaffold.sh": ["docs/evals.md", "languages/cases/b/run_cases.py", SCAFFOLD_SCRIPT[1]]}

        # When
        decision = self.decide_commit_with([SCAFFOLD_SCRIPT], files)

        # Then
        self.assert_decision(decision, "ask")
        self.assertIn(SCAFFOLD_SCRIPT[1], decision.reason)

    def test_given_two_new_scripts_when_a_test_names_only_one_then_it_asks_about_the_other_alone(self):
        # Given
        staged = [SCAFFOLD_SCRIPT, ("A", "tools/build.sh")]

        # When
        decision = self.decide_commit_with(staged, {"scaffold.sh": [PARAMETRIZED_TEST]})

        # Then
        self.assert_decision(decision, "ask")
        self.assertIn("tools/build.sh", decision.reason)
        self.assertNotIn(SCAFFOLD_SCRIPT[1], decision.reason)


class ScriptNamedInIndexTest(support.GateTestCase):
    def git(self, *arguments):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *arguments],
                       cwd=self.workdir, check=True, capture_output=True)

    def write(self, relative, text):
        path = Path(self.workdir) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_given_a_committed_test_naming_one_script_when_committing_two_then_only_the_unnamed_one_prompts(self):
        # Given an earlier commit holds the parametrized test; the other script's name exists only at runtime
        # in a test and literally only in a non-test document.
        self.git("init", "-q")
        self.write(PARAMETRIZED_TEST, 'for case in CASES:\n    run(case / "scaffold.sh")\n    run("deploy" + ".sh")\n')
        self.git("add", "--", PARAMETRIZED_TEST)
        self.git("commit", "-q", "-m", "tests")
        self.write(SCAFFOLD_SCRIPT[1], "echo scaffold\n")
        self.write("tools/deploy.sh", "echo deploy\n")
        self.write("docs/usage.md", "Run tools/deploy.sh to deploy.\n")
        self.git("add", "--", SCAFFOLD_SCRIPT[1], "tools/deploy.sh", "docs/usage.md")
        event = support.pre_bash("git commit")
        event["cwd"] = self.workdir

        # When
        output = support.load_module("shell_guard").handle_with_git_lookup(event)

        # Then
        self.assert_pre_tool_use_output(output, "ask")
        reason = output["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("tools/deploy.sh", reason)
        self.assertNotIn(SCAFFOLD_SCRIPT[1], reason)

    def test_given_the_index_search_fails_when_committing_a_script_then_it_asks_about_the_script(self):
        index = b":000000 100644 0000000 abcdef1 A\0" + SCAFFOLD_SCRIPT[1].encode() + b"\0"
        for failure in ("timeout", "git error"):
            with self.subTest(failure=failure):
                # Given the staged-file listing works, while every other git call fails.
                event = support.pre_bash("git commit")

                # When
                with mock.patch.object(subprocess, "run", side_effect=failing_search(index, failure)):
                    output = support.load_module("shell_guard").handle_with_git_lookup(event)

                # Then
                self.assertIsNotNone(output, "the failed search let the script through")
                decision = output["hookSpecificOutput"]
                self.assertEqual("ask", decision["permissionDecision"])
                self.assertIn(SCAFFOLD_SCRIPT[1], decision["permissionDecisionReason"])


HARDENING_OPTIONS = {("-c", "core.fsmonitor=false"), ("-c", "protocol.allow=never")}
HARDENING_ENVIRONMENT = {
    "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "",
}
SHEBANG_PATH = "tools/build-tool"
SEARCHED_NAME = "deploy.sh"
# Distinct from the hook's five-second git timeout, so each call site's timeout source is identifiable.
SHEBANG_TIMEOUT_SECONDS = 3.25
SECONDS_TO_DEADLINE = 2.5
TIMEOUT_TOLERANCE_SECONDS = 0.5

# Each call site's git arguments before hardening, after the `git` executable.
UNHARDENED_ARGUMENTS = {
    "staged_files": ["diff", "--cached", "--no-relative", "--raw", "--diff-filter=AM", "-z"],
    "staged_shebang": ["grep", "--cached", "--no-color", "--no-column", "-I", "-h", "-n", "-m1", "^#!",
                       "--", ":(top,literal)" + SHEBANG_PATH],
    "index_files_containing": ["grep", "--cached", "--no-color", "--full-name", "-I", "-l", "-F", "-z",
                               "-e", SEARCHED_NAME, "--", ":/"],
}


def recording_git(calls):
    """A `subprocess.run` stand-in that records each call and reports an empty index or no match."""

    def run(command, **kwargs):
        calls.append((list(command), kwargs))
        returncode = 0 if "diff" in command else 1  # git grep exits 1 when nothing matches
        return subprocess.CompletedProcess(command, returncode, stdout=b"", stderr=b"")

    return run


class HardenedGitCallTest(support.GateTestCase):
    """G1: every git call ignores repository fsmonitor and transport settings and cannot fetch or prompt."""

    def git_calls_of(self, call_site):
        """Run one call site against a recording `subprocess.run` and return the calls it made."""
        shell_guard = support.load_module("shell_guard")
        deadline = time.monotonic() + SECONDS_TO_DEADLINE
        invocations = {
            "staged_files": functools.partial(shell_guard.staged_files, self.workdir, [], deadline),
            "staged_shebang": functools.partial(shell_guard.staged_shebang, self.workdir, SHEBANG_PATH,
                                                SHEBANG_TIMEOUT_SECONDS),
            "index_files_containing": functools.partial(
                shell_guard.index_files_containing, self.workdir, SEARCHED_NAME, deadline),
        }
        calls = []
        with mock.patch.object(subprocess, "run", side_effect=recording_git(calls)):
            invocations[call_site]()
        self.assertEqual(1, len(calls), f"{call_site} should run git exactly once")
        return calls

    def test_given_each_git_call_site_when_it_runs_git_then_the_hardening_options_precede_the_subcommand(self):
        for call_site, arguments in UNHARDENED_ARGUMENTS.items():
            with self.subTest(call_site=call_site):
                # When
                [(command, _)] = self.git_calls_of(call_site)

                # Then git is told to ignore fsmonitor and refuse transports, and the subcommand is unchanged.
                self.assertEqual("git", command[0])
                options = set(zip(command[1:5:2], command[2:5:2]))
                self.assertEqual(HARDENING_OPTIONS, options, f"hardening options missing from {command}")
                self.assertEqual(arguments, command[5:])

    def test_given_each_git_call_site_when_it_runs_git_then_its_environment_adds_the_hardening_variables(self):
        # Given an inherited variable, plus inherited prompt and protocol settings that the hardening must override.
        inherited = {"SHELL_GUARD_TEST_INHERITED": "kept", "GIT_TERMINAL_PROMPT": "1", "GIT_ALLOW_PROTOCOL": "ssh"}
        for call_site in UNHARDENED_ARGUMENTS:
            with self.subTest(call_site=call_site), mock.patch.dict(os.environ, inherited):
                expected = dict(os.environ, **HARDENING_ENVIRONMENT)

                # When
                [(_, kwargs)] = self.git_calls_of(call_site)

                # Then the call keeps the inherited environment and adds the hardening variables.
                self.assertIn("env", kwargs, f"{call_site} ran git without an explicit environment")
                hardening = {name: kwargs["env"].get(name) for name in HARDENING_ENVIRONMENT}
                self.assertEqual(HARDENING_ENVIRONMENT, hardening)
                self.assertEqual(expected, kwargs["env"])

    def test_given_each_git_call_site_when_it_runs_git_then_it_keeps_its_cwd_output_capture_and_timeout(self):
        shell_guard = support.load_module("shell_guard")
        expected_timeouts = {
            "staged_files": shell_guard.GIT_TIMEOUT_SECONDS,
            "staged_shebang": SHEBANG_TIMEOUT_SECONDS,
            "index_files_containing": SECONDS_TO_DEADLINE,  # the time remaining before the deadline
        }
        for call_site, expected_timeout in expected_timeouts.items():
            with self.subTest(call_site=call_site):
                # When
                [(_, kwargs)] = self.git_calls_of(call_site)

                # Then
                self.assertEqual(self.workdir, kwargs.get("cwd"))
                self.assertIs(True, kwargs.get("capture_output"))
                self.assertIsNotNone(kwargs.get("timeout"), f"{call_site} ran git without a timeout")
                self.assertAlmostEqual(expected_timeout, kwargs["timeout"], delta=TIMEOUT_TOLERANCE_SECONDS)
                self.assertLessEqual(kwargs["timeout"], expected_timeout)


RETRY_ARGUMENTS = ["diff", "--cached", "--no-relative", "--no-renames", "--raw", "--diff-filter=AM", "-z"]
RETRIED_LISTING = b":000000 100644 0000000 abcdef1 A\0tools/run.sh\0"
LAZY_FETCH_REFUSED = (128, b"", b"fatal: transport 'file' not allowed\nfatal: unable to read 9f3c2a1\n")
UNEXPECTED_CALL = (128, b"", b"fatal: the test did not expect this git call\n")
NOT_A_REPOSITORY = (128, b"", b"fatal: not a git repository (or any of the parent directories): .git\n")

# G11: each way the first hardened read can fail. Fresh exceptions are built per use.
FIRST_READ_FAILURES = {
    "non-zero exit": lambda: LAZY_FETCH_REFUSED,
    "timeout": lambda: subprocess.TimeoutExpired(["git", "diff"], 5),
    "OSError": lambda: OSError("git could not start"),
}


def scripted_git(calls, outcomes):
    """A `subprocess.run` stand-in that records each call and answers with the next outcome.

    An outcome is an exception to raise or a (returncode, stdout, stderr) tuple. Calls beyond the script fail.
    """
    remaining = iter(outcomes)

    def run(command, **kwargs):
        calls.append((list(command), kwargs))
        outcome = next(remaining, UNEXPECTED_CALL)
        if isinstance(outcome, BaseException):
            raise outcome
        returncode, stdout, stderr = outcome
        return subprocess.CompletedProcess(command, returncode, stdout=stdout, stderr=stderr)

    return run


class StagedIndexRetryTest(support.GateTestCase):
    """G11-G13: one unrenamed retry after a failed index read, and silence outside a repository."""

    def list_staged(self, outcomes, seconds_to_deadline=SECONDS_TO_DEADLINE):
        """Call `staged_files` against scripted git outcomes. Returns (entries or the raised error, calls)."""
        shell_guard = support.load_module("shell_guard")
        calls = []
        deadline = time.monotonic() + seconds_to_deadline
        with mock.patch.object(subprocess, "run", side_effect=scripted_git(calls, outcomes)):
            try:
                return shell_guard.staged_files(self.workdir, [], deadline), calls
            except shell_guard.StagedIndexReadError as error:
                return error, calls

    def commit_event(self):
        event = support.pre_bash("git commit -m x")
        event["cwd"] = self.workdir
        return event

    def claude_hook_output(self, outcomes):
        """Run the handler that the Claude entry point wires into `run_hook`, against scripted git outcomes."""
        shell_guard = support.load_module("shell_guard")
        with mock.patch.object(shell_guard, "run_hook") as run_hook:
            shell_guard.main()
        [handler] = run_hook.call_args.args
        calls = []
        with mock.patch.object(subprocess, "run", side_effect=scripted_git(calls, outcomes)):
            return handler(self.commit_event()), calls

    def test_given_a_failed_first_read_when_listing_the_index_then_it_retries_once_hardened_without_renames(self):
        inherited = {"SHELL_GUARD_TEST_INHERITED": "kept", "GIT_ALLOW_PROTOCOL": "ssh"}
        for failure, first_outcome in FIRST_READ_FAILURES.items():
            with self.subTest(first_read=failure), mock.patch.dict(os.environ, inherited):
                # Given the first read fails and a second read would succeed.
                expected_environment = dict(os.environ, **HARDENING_ENVIRONMENT)

                # When
                _, calls = self.list_staged([first_outcome(), (0, RETRIED_LISTING, b"")])

                # Then exactly one retry runs, through the hardened options and environment, within the deadline.
                commands = [command for command, _ in calls]
                self.assertEqual(2, len(calls), f"expected one retry after a {failure}, got {commands}")
                command, kwargs = calls[1]
                self.assertEqual("git", command[0])
                self.assertEqual(HARDENING_OPTIONS, set(zip(command[1:5:2], command[2:5:2])))
                self.assertEqual(RETRY_ARGUMENTS, command[5:])
                self.assertEqual(expected_environment, kwargs.get("env"))
                self.assertEqual(self.workdir, kwargs.get("cwd"))
                self.assertIs(True, kwargs.get("capture_output"))
                self.assertIsNotNone(kwargs.get("timeout"), "the retry ran without a timeout")
                self.assertGreater(kwargs["timeout"], 0)
                self.assertLessEqual(kwargs["timeout"], SECONDS_TO_DEADLINE)  # what is left before the deadline
                self.assertGreater(kwargs["timeout"], SECONDS_TO_DEADLINE - TIMEOUT_TOLERANCE_SECONDS)

    def test_given_a_failed_first_read_when_the_retry_succeeds_then_its_entries_are_returned(self):
        for failure, first_outcome in FIRST_READ_FAILURES.items():
            with self.subTest(first_read=failure):
                # When
                entries, _ = self.list_staged([first_outcome(), (0, RETRIED_LISTING, b"")])

                # Then
                self.assertIsInstance(entries, list, f"the successful retry raised {entries!r}")
                self.assertEqual([("A", "tools/run.sh")], [(entry.status, entry.path) for entry in entries])

    def test_given_both_reads_fail_when_listing_the_index_then_it_raises_an_index_read_error(self):
        shell_guard = support.load_module("shell_guard")
        for failure, first_outcome in FIRST_READ_FAILURES.items():
            with self.subTest(first_read=failure):
                # When
                result, calls = self.list_staged([first_outcome(), LAZY_FETCH_REFUSED])

                # Then
                self.assertIsInstance(result, shell_guard.StagedIndexReadError)
                self.assertEqual(2, len(calls))

    def test_given_no_time_left_after_a_failed_first_read_when_listing_the_index_then_it_raises_without_a_retry(self):
        shell_guard = support.load_module("shell_guard")

        # Given the deadline has already passed when the first read fails.
        result, calls = self.list_staged([LAZY_FETCH_REFUSED, (0, RETRIED_LISTING, b"")], seconds_to_deadline=-1)

        # Then
        self.assertIsInstance(result, shell_guard.StagedIndexReadError)
        self.assertEqual(1, len(calls), "the retry ran after the deadline")

    def test_given_a_successful_first_read_when_listing_the_index_then_there_is_no_retry(self):
        # When
        entries, calls = self.list_staged([(0, RETRIED_LISTING, b""), (0, RETRIED_LISTING, b"")])

        # Then
        self.assertEqual(1, len(calls))
        self.assertEqual([("A", "tools/run.sh")], [(entry.status, entry.path) for entry in entries])

    def test_given_the_cwd_is_not_a_repository_when_listing_the_index_then_there_is_no_retry(self):
        shell_guard = support.load_module("shell_guard")

        # When
        result, calls = self.list_staged([NOT_A_REPOSITORY, (0, RETRIED_LISTING, b"")])

        # Then
        self.assertIsInstance(result, shell_guard.StagedIndexReadError)
        self.assertEqual(1, len(calls), "git retried outside a repository")

    def test_given_the_cwd_is_not_a_repository_when_the_claude_hook_checks_a_commit_then_it_has_no_output(self):
        # When
        output, calls = self.claude_hook_output([NOT_A_REPOSITORY, (0, RETRIED_LISTING, b"")])

        # Then
        self.assertIsNone(output)
        self.assertEqual(1, len(calls))

    def test_given_both_reads_fail_when_the_claude_hook_checks_a_commit_then_it_asks_with_the_read_failure(self):
        shell_guard = support.load_module("shell_guard")

        # When
        output, calls = self.claude_hook_output([LAZY_FETCH_REFUSED, LAZY_FETCH_REFUSED])

        # Then
        self.assertEqual(shell_guard.pre_tool_use_output(shell_guard.INDEX_READ_FAILURE), output)
        self.assertEqual(2, len(calls))

    def test_given_a_callers_failure_decision_when_both_reads_fail_then_the_lookup_returns_that_decision(self):
        shell_guard = support.load_module("shell_guard")
        failure = shell_guard.Decision(shell_guard.ASK, "the caller's unreadable-index decision")
        calls = []

        # When
        with mock.patch.object(subprocess, "run", side_effect=scripted_git(calls, [LAZY_FETCH_REFUSED] * 2)):
            output = shell_guard.handle_with_git_lookup(self.commit_event(), index_read_failure=failure)

        # Then
        self.assertEqual(shell_guard.pre_tool_use_output(failure), output)

    def test_given_a_callers_failure_decision_when_the_cwd_is_not_a_repository_then_the_lookup_returns_it(self):
        # Given the decision the Conocidex guard passes, which still denies outside a repository (G12).
        shell_guard = support.load_module("shell_guard")
        failure = shell_guard.Decision(shell_guard.DENY, "the caller's unreadable-index decision")
        calls = []

        # When
        with mock.patch.object(subprocess, "run", side_effect=scripted_git(calls, [NOT_A_REPOSITORY])):
            output = shell_guard.handle_with_git_lookup(self.commit_event(), index_read_failure=failure)

        # Then
        self.assertEqual(shell_guard.pre_tool_use_output(failure), output)


class LineContinuationTest(support.GateTestCase):
    def test_given_a_line_continuation_in_a_commit_when_a_new_script_is_staged_then_it_asks(self):
        for command in CONTINUED_COMMIT_COMMANDS:
            with self.subTest(command=command):
                # Given
                event = support.pre_bash(command)

                # When
                decision = self.decide_shell(event, staged=[ADDED_SCRIPT])

                # Then
                self.assert_decision(decision, "ask")

    def test_given_a_line_continuation_before_javap_when_decided_then_it_is_denied_with_the_sources_jar_hint(self):
        # Given
        event = support.pre_bash(CONTINUED_JAVAP_COMMAND)

        # When
        decision = self.decide_shell(event)

        # Then
        self.assert_decision(decision, "deny")
        self.assertIn("sources jar", decision.reason)


class HeredocInCommandSubstitutionTest(support.GateTestCase):
    def test_given_a_quote_inside_a_nested_heredoc_when_only_docs_are_staged_then_the_message_text_is_not_denied(self):
        # Given
        event = support.pre_bash(COMMIT_MESSAGE_WITH_QUOTE_IN_HEREDOC)

        # When
        decision = self.decide_shell(event, staged=[MODIFIED_NOTES])

        # Then
        self.assertIsNone(decision)

    def test_given_a_quote_inside_a_nested_heredoc_when_a_new_script_is_staged_then_it_asks_instead_of_denying(self):
        # Given
        event = support.pre_bash(COMMIT_MESSAGE_WITH_QUOTE_IN_HEREDOC)

        # When
        decision = self.decide_shell(event, staged=[ADDED_SCRIPT])

        # Then
        self.assert_decision(decision, "ask")
        self.assertNotIn("sources jar", decision.reason)


class HandleShellGuardTest(support.GateTestCase):
    def handle_without_a_temp_directory_footprint(self, event, staged=()):
        """Handle the event with the temp directory pointed at an empty folder; return the output and what it holds."""
        sandbox = os.path.join(self.workdir, "sandbox")
        os.makedirs(sandbox)
        with mock.patch.object(tempfile, "tempdir", sandbox):
            output = self.handle_shell(event, staged=staged)
        return output, os.listdir(sandbox)

    def test_given_a_new_script_is_staged_when_the_main_thread_commits_then_the_staged_lookup_drives_an_ask(self):
        # Given
        event = support.pre_bash('git commit -m "msg"')

        # When
        output = self.handle_shell(event, staged=[ADDED_SCRIPT])

        # Then
        self.assert_pre_tool_use_output(output, "ask")

    def test_given_a_harmless_command_when_handled_then_nothing_is_returned(self):
        # Given
        event = support.pre_bash("ls -l")

        # When
        output = self.handle_shell(event, staged=[ADDED_SCRIPT])

        # Then
        self.assertIsNone(output)

    def test_given_events_for_other_tools_when_handled_then_they_are_ignored(self):
        # Given an edit, an agent dispatch, a skill call and a plan exit, none of them a Bash call
        events = (
            support.pre_edit(JAVA_FILE),
            support.pre_agent("general-purpose"),
            support.pre_skill("code-review"),
            support.pre_exit_plan_mode(),
        )
        for event in events:
            with self.subTest(tool_name=event["tool_name"]):
                # When
                output = self.handle_shell(event, staged=[ADDED_SCRIPT])

                # Then
                self.assertIsNone(output)

    def test_given_no_ledger_and_no_docs_root_when_a_commit_is_handled_then_it_asks_and_nothing_is_written(self):
        # Given
        event = support.pre_bash('git commit -m "msg"')

        # When
        output, created = self.handle_without_a_temp_directory_footprint(event, staged=[ADDED_SCRIPT])

        # Then
        self.assert_pre_tool_use_output(output, "ask")
        self.assertEqual([], created)

    def test_given_javap_when_handled_then_the_output_is_a_pre_tool_use_deny_with_the_sources_jar_hint(self):
        # Given
        event = support.pre_bash("javap -c Foo")

        # When
        output = self.handle_shell(event)

        # Then
        self.assert_pre_tool_use_output(output, "deny")
        self.assertIn("sources jar", output["hookSpecificOutput"]["permissionDecisionReason"])

    def test_given_no_ledger_and_no_docs_root_when_javap_is_handled_then_it_is_denied_and_nothing_is_written(self):
        # Given
        event = support.pre_bash("javap -c Foo")

        # When
        output, created = self.handle_without_a_temp_directory_footprint(event)

        # Then
        self.assert_pre_tool_use_output(output, "deny")
        self.assertEqual([], created)


if __name__ == "__main__":
    unittest.main()
