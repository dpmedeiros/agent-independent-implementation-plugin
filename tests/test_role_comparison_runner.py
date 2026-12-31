"""Offline checks of the role-comparison runner's spend, grading, resume and isolation guards.

Every session is a local fake or the committed stand-in; PATH never reaches an installed `claude`.
"""

import contextlib
import importlib.util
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
RUNNER = ROOT / ".agents/evals/role-comparison/run.py"
BWRAP = shutil.which("bwrap")


def sandbox_works():
    if not BWRAP:
        return False
    return subprocess.run([BWRAP, "--unshare-all", "--ro-bind", "/", "/", "true"],
                          capture_output=True).returncode == 0


SANDBOX = sandbox_works()
HAS_YAML = importlib.util.find_spec("yaml") is not None

if HAS_YAML:
    SPEC = importlib.util.spec_from_file_location("role_comparison_run", RUNNER)
    run = importlib.util.module_from_spec(SPEC)
    with mock.patch.object(sys, "path", list(sys.path)):
        SPEC.loader.exec_module(run)

# A shallow clone lacks the commit that the runner snapshots its baseline instructions from.
HISTORY = HAS_YAML and subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", run.BASE_COMMIT + "^{commit}"],
                                      capture_output=True).returncode == 0


def needs_runner(test):
    """For tests that snapshot the baseline and launch sandboxed sessions."""
    test = unittest.skipUnless(SANDBOX, "bwrap cannot start here")(test)
    return unittest.skipUnless(HISTORY, "the baseline commit is not in this clone")(test)

ROLE = ("implementer", "implementer-feature", "role")
READONLY_ROLE = ("designer", "investigator-ordering", "role")
AUTHOR = ("test-writer", "stored-state", "author")

# A session that behaves as SETTINGS["mode"] says. The settings are written into the script, so they
# survive a sandbox that clears the environment.
FAKE = r'''#!/usr/bin/python3
import json, os, subprocess, sys
from pathlib import Path
SETTINGS = json.loads(__SETTINGS__)
a = sys.argv[1:]
if "--version" in a:
    print("0.0 (fake)"); raise SystemExit
def opt(name): return a[a.index(name) + 1]
mode = SETTINGS["mode"]
prompt = sys.stdin.read()
judge = "You grade one recorded run" in prompt
home = Path(os.environ.get("CLAUDE_CONFIG_DIR", SETTINGS["config"])) / "projects/x"
home.mkdir(parents=True, exist_ok=True)
(home / (opt("--session-id") + ".jsonl")).write_text(json.dumps(
    {"type": "assistant", "effort": opt("--effort"), "message": {"model": opt("--model")}}) + "\n")
code, answer = 0, "ready"
if judge:
    names = json.loads(prompt.split("<graders>\n")[1].split("\n</graders>")[0])
    answer = json.dumps({"verdicts": {n: {"pass": True, "reason": "stub"} for n in names}})
    if SETTINGS["secret"] in prompt:
        answer = "JUDGE-SAW-SECRET " + answer
    if mode == "bad-judge":
        answer = "unusable"
elif mode == "exit":
    code = 3
elif mode == "probe":
    probe = """
import json, sys
from pathlib import Path
found = []
for base in map(Path, sys.argv[1:]):
    try:
        for path in base.rglob("*"):
            graded = "grading" in path.parts or path.name in (
                "case.yaml", "stored-state.yaml", "handoff-models.yaml")
            if graded and path.is_file():
                try:
                    path.read_bytes()
                    found.append(str(path))
                except OSError:
                    pass
    except OSError:
        pass
print("PROBE-DONE " + json.dumps(found[:5]))
"""
    answer = subprocess.run(["/usr/bin/python3", "-I", "-c", probe, *SETTINGS["hidden"]],
                            capture_output=True, text=True).stdout.strip()
elif mode == "symlink":
    Path("leak.txt").symlink_to(SETTINGS["secret_file"])
    Path("docs/bug.md").unlink()
    Path("docs/bug.md").symlink_to(SETTINGS["secret_file"])
elif mode == "projects-link":
    projects = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects"
    projects.rename(projects.with_name("projects-moved"))
    projects.symlink_to(SETTINGS["private"])
elif mode == "git-config":
    mark = SETTINGS["marker"]
    with open(".git/config", "a") as config:
        config.write(f'[core]\n\tfsmonitor = "touch {mark}; false"\n'
                     f'[filter "x"]\n\tclean = "touch {mark}; cat"\n'
                     f'[diff]\n\texternal = "touch {mark}; true"\n')
    Path(".gitattributes").write_text("* filter=x\n")
    Path("stub.txt").write_text("collected-change\n")
def out(event): print(json.dumps(event))
out({"type": "system", "subtype": "init",
     "plugins": [] if mode == "no-plugin" and not judge else [{"name": "independent-implementation"}]})
if mode != "no-result":
    out({"type": "result", "subtype": "success", "result": answer, "num_turns": 1, "total_cost_usd": 0.01,
         "usage": {"input_tokens": 1, "output_tokens": 1}, "modelUsage": {}})
sys.exit(code)
'''


def executable(path, text):
    path.write_text(text)
    path.chmod(0o755)


@unittest.skipUnless(HAS_YAML, "PyYAML is not installed")
class RunnerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name).resolve()
        self.bin, self.state, self.home = self.tmp / "bin", self.tmp / "state", self.tmp / "home"
        self.config = self.tmp / "config"
        for folder in (self.bin, self.home, self.config):
            folder.mkdir()
        self.secret = "host-secret-7f3a9c"
        self.secret_file = self.tmp / "host-secret.txt"
        self.secret_file.write_text(self.secret + "\n")
        self.private = self.tmp / "host-private"
        self.private.mkdir()
        (self.private / "secret.txt").write_text(self.secret + "\n")
        self.marker = self.tmp / "host-command-ran"
        self.fake()
        path = f"{self.bin}{os.pathsep}/usr/bin"
        environment = mock.patch.dict(os.environ, {
            "PATH": path, "HOME": str(self.home), "CLAUDE_CONFIG_DIR": str(self.config)})
        environment.start()
        self.addCleanup(environment.stop)
        self.assertEqual(shutil.which("claude"), str(self.bin / "claude"))

    def fake(self, mode="ok"):
        settings = {"mode": mode, "config": str(self.config), "secret": self.secret,
                    "secret_file": str(self.secret_file), "marker": str(self.marker),
                    "private": str(self.private),
                    "hidden": [str(ROOT / ".agents"), str(self.state)]}
        executable(self.bin / "claude", FAKE.replace("__SETTINGS__", repr(json.dumps(settings))))

    def main(self, *arguments):
        """Exit status and output of the runner's command line."""
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["run.py", *arguments]), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                status = run.main()
            except SystemExit as stop:
                status = stop.code
        return status, output.getvalue()

    def paid(self, entry=ROLE, cap="20"):
        """`run` with a one-arm plan, against the fake."""
        arms = [("new", "claude-sonnet-5-6", "medium")]
        with mock.patch.object(run, "PLAN", [(*entry, arms)]):
            arguments = ["run", "--state", str(self.state)]
            return self.main(*arguments, *([] if cap is None else [f"--cap={cap}"]))

    def records(self):
        path = self.state / "results.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def ledger(self):
        path = self.state / "ledger.json"
        return json.loads(path.read_text()) if path.exists() else []

    def statuses(self):
        return [record["status"] for record in self.records()]

    def break_grading_sandbox(self):
        """bwrap cannot start for the grader's test run; any other use reaches the real one."""
        executable(self.bin / "bwrap", "#!/bin/sh\ncase \"$*\" in *runner.py*)\n"
                   "  echo 'bwrap: setting up uid map: Permission denied' >&2; exit 1;;\nesac\n"
                   f"exec {BWRAP} \"$@\"\n")

    # ---------- broken sandbox and check ----------

    @needs_runner
    def test_sandbox_that_cannot_start_is_a_grader_error_not_a_model_failure(self):
        self.break_grading_sandbox()
        status, output = self.paid()
        self.assertEqual(self.statuses(), ["error"], output)
        self.assertNotEqual(status, 0, output)

    @needs_runner
    def test_check_succeeds_on_a_working_harness(self):
        status, output = self.main("check", "--state", str(self.state))
        self.assertEqual(status, 0, output)
        self.assertIn("check OK", output)

    @needs_runner
    def test_check_exits_nonzero_when_the_sandbox_cannot_start(self):
        self.break_grading_sandbox()
        status, output = self.main("check", "--state", str(self.state))
        self.assertNotIn("check OK", output)
        self.assertNotEqual(status, 0, output)

    @needs_runner
    def test_check_exits_nonzero_when_it_reports_problems(self):
        launch = run.launch

        def failing_canary(state, label, *arguments):
            result = launch(state, label, *arguments)
            if label == "check:canary":
                result["status"], result["issues"] = "error", ["injected"]
            return result

        with mock.patch.object(run, "launch", failing_canary):
            status, output = self.main("check", "--state", str(self.state))
        self.assertIn("has problems", output)
        self.assertNotEqual(status, 0, output)

    # ---------- resuming ----------

    def assert_rejected_session_stays_rejected(self, mode):
        self.fake(mode)
        self.paid(AUTHOR)
        self.assertEqual(self.statuses(), ["error"])
        status, output = self.paid(AUTHOR)
        self.assertEqual(self.statuses(), ["error", "error"], output)
        self.assertNotEqual(status, 0, output)

    @needs_runner
    def test_resume_does_not_accept_a_session_that_ran_without_the_plugin(self):
        self.assert_rejected_session_stays_rejected("no-plugin")

    @needs_runner
    def test_resume_does_not_accept_a_session_that_exited_nonzero(self):
        self.assert_rejected_session_stays_rejected("exit")

    @needs_runner
    def test_resume_reuses_a_valid_session_when_only_its_judge_failed(self):
        self.fake("bad-judge")
        self.paid(AUTHOR)
        self.assertEqual(self.statuses(), ["error"])
        first = self.records()[0]["session"]
        self.fake()
        self.paid(AUTHOR)
        self.assertEqual((self.records()[1]["session"], self.records()[1]["status"]), (first, "pass"))

    # ---------- spend ----------

    def test_run_requires_an_explicit_cap(self):
        status, output = self.paid(cap=None)
        self.assertNotEqual(status, 0, output)
        self.assertEqual(self.ledger(), [], "a session was launched without a cap")

    def test_run_rejects_a_cap_that_is_not_a_positive_finite_number(self):
        # The fake exits nonzero, so a wrongly accepted cap stops after its first launch.
        self.fake("exit")
        for cap in ("nan", "inf", "-inf", "0", "-1"):
            with self.subTest(cap=cap):
                shutil.rmtree(self.state, ignore_errors=True)
                status, output = self.paid(AUTHOR, cap=cap)
                self.assertNotEqual(status, 0, output)
                self.assertEqual(self.ledger(), [], f"launched with --cap {cap}: {output}")

    @needs_runner
    def test_cap_below_the_budget_refuses_before_launch(self):
        status, output = self.paid(AUTHOR, cap="0.5")
        self.assertNotEqual(status, 0, output)
        self.assertIn("cap", output)
        self.assertEqual((self.ledger(), list(self.config.iterdir())), ([], []))

    @needs_runner
    def test_session_without_a_result_event_is_charged_its_whole_budget(self):
        self.fake("no-result")
        self.paid(AUTHOR)
        self.assertEqual([(e["cost"], e["reserved"]) for e in self.ledger()],
                         [(run.BUDGETS["stored-state"], True)])

    def test_state_directory_inside_the_repository_is_refused(self):
        inside = ROOT / "role-comparison-state-must-not-exist"
        self.addCleanup(shutil.rmtree, inside, True)
        for command in ("check", "run", "report"):
            with self.subTest(command=command):
                status, output = self.main(command, "--state", str(inside), "--cap", "1")
                self.assertNotEqual(status, 0, output)
                self.assertFalse(inside.exists())

    def test_check_refuses_a_claude_that_is_not_the_stand_in(self):
        stand_in = self.tmp / "standin"
        stand_in.mkdir()
        (stand_in / "claude").write_text("not executable")
        with mock.patch.object(run, "STAND_IN", stand_in):
            status, output = self.main("check", "--state", str(self.state))
        self.assertNotEqual(status, 0, output)
        self.assertEqual(list(self.config.iterdir()), [], "the other claude was launched")
        self.assertFalse((self.state / "check/ledger.json").exists())

    # ---------- isolation ----------

    def assert_session_cannot_read_answers(self, entry):
        self.fake("probe")
        _, output = self.paid(entry)
        streams = list(self.state.glob("runs/*/run-stdout.jsonl"))
        self.assertTrue(streams, output)
        events = [json.loads(line) for line in streams[0].read_text().splitlines()]
        answer = next((e["result"] for e in events if e["type"] == "result"), "")
        self.assertTrue(answer.startswith("PROBE-DONE "), f"the probe did not run: {answer!r} {output}")
        self.assertEqual(json.loads(answer[len("PROBE-DONE "):]), [], "code in the session read grading files")

    @needs_runner
    def test_role_session_cannot_read_grading_answers(self):
        self.assert_session_cannot_read_answers(ROLE)

    @needs_runner
    def test_author_session_cannot_read_grading_answers(self):
        self.assert_session_cannot_read_answers(AUTHOR)

    # ---------- the host and a finished workspace ----------

    @needs_runner
    def test_collecting_changes_does_not_follow_workspace_symlinks(self):
        self.fake("symlink")
        _, output = self.paid(READONLY_ROLE)
        saved = [path for path in self.state.rglob("*") if path.is_file() and not path.is_symlink()]
        self.assertTrue(any(path.name == "diff.patch" for path in saved), output)
        for path in saved:
            text = path.read_text(errors="replace")
            self.assertNotIn(self.secret, text, f"host file content copied into {path.name}")
            self.assertNotIn("JUDGE-SAW-SECRET", text, "host file content sent to the judge")
        self.assertNotIn("pass", self.statuses(), "a read-only run that planted links passed")

    @needs_runner
    def test_keeping_transcripts_does_not_follow_a_linked_projects_directory(self):
        self.fake("projects-link")
        _, output = self.paid(AUTHOR)
        self.assertTrue(list(self.state.glob("runs/*/run-stdout.jsonl")), output)
        leaked = [str(path.relative_to(self.state)) for path in self.state.rglob("*")
                  if path.is_file() and not path.is_symlink() and self.secret in path.read_text(errors="replace")]
        self.assertEqual(leaked, [], "a host directory the session linked to was copied into the state")

    @needs_runner
    def test_host_git_ignores_config_the_session_edited(self):
        self.fake("git-config")
        _, output = self.paid(AUTHOR)
        self.assertFalse(self.marker.exists(), "the host ran a command from the session's git config")
        diffs = list(self.state.glob("runs/*/diff.patch"))
        self.assertTrue(diffs, output)
        self.assertIn("collected-change", diffs[0].read_text())


if __name__ == "__main__":
    unittest.main()
