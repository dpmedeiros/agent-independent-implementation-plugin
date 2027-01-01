"""An isolated HOME, state directory and PATH for running the improvement-loop commands."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
SUPPORT = Path(__file__).resolve().parent
REAL_GIT = shutil.which("git")
REAL_CAT = shutil.which("cat")
UNREACHABLE_PROXY = "http://127.0.0.1:1"
ALL_TOOLS = ("git", "gh", "jq", "claude", "python3")


def write_executable(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


GIT_CALL_LOGGER = (
    "import json, os, sys\n"
    "with open(os.environ['STUB_GIT_CALL_LOG'], 'a', encoding='utf-8') as log:\n"
    "    log.write(json.dumps({'argv': sys.argv[1:], 'cwd': os.getcwd(), 'env': dict(os.environ)}) + '\\n')\n"
    "os.execv(os.environ['FAKE_SSH_GIT'], ['git', *sys.argv[1:]])\n"
)


def install_stub_git(directory, work, *rules):
    """Put a git in the directory that logs its calls and follows these rules (stub_git.py). Return the log's path. It
    needs nothing in the environment."""
    settings, log = work / "stub-git.json", work / "stub-git-calls.jsonl"
    settings.write_text(json.dumps({"git": REAL_GIT, "log": str(log), "rules": rules}), encoding="utf-8")
    command = shlex.join([sys.executable, str(SUPPORT / "stub_git.py"), str(settings)])
    write_executable(directory / "git", f'#!/bin/sh\nexec {command} "$@"\n')
    return log


PATCHED_COMMAND = """
import importlib, json, pathlib, sys
sys.dont_write_bytecode = True
root, patches, script, *arguments = sys.argv[1:]
sys.path.insert(0, root)
for module, name, kind, value in json.loads(patches):
    setattr(importlib.import_module(module), name, pathlib.Path(value) if kind == "path" else value)
name = pathlib.Path(script).stem
if name not in ("improve", "install"):
    sys.exit(f"patched_command runs improve.py or install.py, not {script}")
sys.exit(importlib.import_module(f"loop.{name}").main(arguments))
"""


def patched_command(patches, script, *arguments):
    """The command that runs improve.py or install.py with some module attributes replaced: {"loop.checks.NAME": value},
    where a value is a number or a Path."""
    entries = [(*name.rsplit(".", 1), "path" if isinstance(value, Path) else "number",
                str(value) if isinstance(value, Path) else value) for name, value in patches.items()]
    return [sys.executable, "-c", PATCHED_COMMAND, str(PLUGIN_ROOT), json.dumps(entries), script, *arguments]


def install_git_call_logger(sandbox):
    """Replace the sandbox git with one that records each call's arguments, cwd and environment.

    Return the environment it needs and the log. The variable's name doesn't start with GIT_, because a loop process
    drops the GIT_* variables it doesn't know (R3-15)."""
    logger = sandbox.root / "git_call_logger.py"
    logger.write_text(GIT_CALL_LOGGER, encoding="utf-8")
    log = sandbox.root / "git-calls.jsonl"
    write_executable(sandbox.bin / "git",
                     f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(logger))} "$@"\n')
    return {"STUB_GIT_CALL_LOG": str(log)}, log


def fsmonitor_settings(argv):
    """The values a logged git call gives core.fsmonitor with -c, in order. Only an empty one is off on every git the
    loop supports: before 2.36, `false` or any other word is the name of a program that git runs."""
    given = [argv[index + 1] for index, word in enumerate(argv[:-1]) if word == "-c"]
    return [setting.partition("=")[2] for setting in given if setting.lower().startswith("core.fsmonitor=")]


def toml_string_list(values):
    return "[" + ", ".join(json.dumps(str(value)) for value in values) + "]"


class Sandbox:
    """Temporary directories plus the environment that points every command at them."""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.home = self.root / "home"
        self.state_home = self.root / "state-home"
        self.state = self.state_home / "improvement-loop"
        self.bin = self.root / "bin"
        self.remotes = self.root / "remotes"
        self.gh_log = self.root / "gh-calls.jsonl"
        self.claude_record = self.root / "claude-runs.jsonl"
        self.systemctl_log = self.root / "systemctl-calls.jsonl"
        for directory in (self.home, self.state_home, self.bin, self.remotes, self.root / "xdg-config"):
            directory.mkdir(parents=True)
        self.write_git_identity()

    def write_git_identity(self, identity=True):
        """Write the global git config: an identity unless told otherwise, and https://github.com/ served locally.

        The worker clones from https://github.com/<owner>/<name>.git (A52). The insteadOf rule sends those
        fetches to the local bare repositories, while the clone still records the https URL as its origin.
        """
        user = "[user]\n\tname = Loop Tester\n\temail = tester@example.com\n" if identity else ""
        (self.home / ".gitconfig").write_text(
            user + "[init]\n\tdefaultBranch = main\n[commit]\n\tgpgsign = false\n[advice]\n\tdetachedHead = false\n"
            f'[url "{self.remotes.as_uri()}/"]\n\tinsteadOf = https://github.com/\n',
            encoding="utf-8",
        )

    def install_tools(self, names=ALL_TOOLS, directory=None):
        target = directory or self.bin
        target.mkdir(parents=True, exist_ok=True)
        wrappers = {
            "git": f'#!/bin/sh\nexec {shlex.quote(REAL_GIT)} "$@"\n',
            "python3": f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$@"\n',
            "gh": f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(SUPPORT / "stub_gh.py"))} "$@"\n',
            "jq": "#!/bin/sh\nexit 0\n",
            "claude": "#!/bin/sh\nexit 0\n",
        }
        for name in names:
            write_executable(target / name, wrappers[name])
        # The shim runs `cat`, which is not one of the checked tools, so every tool directory carries it.
        write_executable(target / "cat", f'#!/bin/sh\nexec {shlex.quote(REAL_CAT)} "$@"\n')
        # Whatever runs `ssh` by its name reaches the fake remotes too, never a real host.
        fake_ssh = shlex.quote(str(SUPPORT / "fake_ssh.py"))
        write_executable(target / "ssh", f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {fake_ssh} "$@"\n')
        # A64 sandboxes ship's test runs; A49 needs socat on Linux. Stubs record each call and run the command.
        stub_sandbox = shlex.quote(str(SUPPORT / "stub_sandbox.py"))
        for tool in ("sandbox-exec", "bwrap"):
            command = f"{shlex.quote(sys.executable)} {stub_sandbox} {tool}"
            write_executable(target / tool, f'#!/bin/sh\nexec {command} "$@"\n')
        write_executable(target / "socat", "#!/bin/sh\nexit 0\n")
        return target

    def env(self, path=None, **extra):
        fake_ssh = SUPPORT / "fake_ssh.py"
        environment = {
            "HOME": str(self.home),
            "XDG_STATE_HOME": str(self.state_home),
            "XDG_CONFIG_HOME": str(self.root / "xdg-config"),
            "PATH": path if path is not None else str(self.bin),
            "TMPDIR": os.environ.get("TMPDIR", tempfile.gettempdir()),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_SSH_COMMAND": f"{shlex.quote(sys.executable)} {shlex.quote(str(fake_ssh))}",
            "GIT_SSH_VARIANT": "simple",
            "FAKE_SSH_ROOT": str(self.remotes),
            "FAKE_SSH_GIT": REAL_GIT,
            "STUB_GH_LOG": str(self.gh_log),
            "STUB_CLAUDE_RECORD": str(self.claude_record),
            "STUB_SANDBOX_LOG": str(self.root / "sandbox-calls.jsonl"),
            # Nothing here may reach the real github.com: an https URL that no insteadOf rule rewrites fails at once.
            "HTTPS_PROXY": UNREACHABLE_PROXY,
            # Nor may anything here reach the computer's own service manager.
            "IMPROVEMENT_LOOP_SYSTEMCTL": shlex.join([sys.executable, str(SUPPORT / "stub_systemctl.py")]),
            "STUB_SYSTEMCTL_LOG": str(self.systemctl_log),
            "IMPROVEMENT_LOOP_SPAWN": "0",
            # A59's test-only permission: the sandbox state lives under $TMPDIR, which real installs refuse.
            "IMPROVEMENT_LOOP_ALLOW_TEMP_STATE": "1",
        }
        environment.update(extra)
        return environment

    def write_config(self, repos, marketplace, model=None):
        """Configure these repos, and the marketplace unless it is None."""
        self.state.mkdir(parents=True, exist_ok=True)
        marketplace_line = f"marketplace = {json.dumps(str(marketplace))}\n" if marketplace is not None else ""
        model_line = f"model = {json.dumps(model)}\n" if model else ""
        (self.state / "config.toml").write_text(
            f"repos = {toml_string_list(repos)}\n{marketplace_line}{model_line}", encoding="utf-8")

    def sandbox_calls(self):
        return read_json_lines(self.root / "sandbox-calls.jsonl")

    def stub_claude_command(self, *extra_arguments):
        parts = [sys.executable, str(SUPPORT / "stub_claude.py"), *extra_arguments]
        return " ".join(shlex.quote(part) for part in parts)

    def seed_pr(self, branch, state, merge_commit=None, head_oid=None, cross_repository=False):
        """Record a pull request the gh stub already knows about, as if an earlier ship (or a fork) opened it."""
        prs_file = self.gh_log.with_suffix(".prs.json")
        prs = json.loads(prs_file.read_text()) if prs_file.exists() else []
        number = len(prs) + 1
        prs.append({"number": number, "head": branch, "state": state, "mergeCommit": merge_commit,
                    "url": f"https://github.com/example/pull/{number}", "headRefOid": head_oid,
                    "isCrossRepository": cross_repository})
        prs_file.write_text(json.dumps(prs))

    def settle_pr(self, url, state, merge_commit=None):
        """Give the gh stub's pull request at `url` this state, as the host would after the user acts on it."""
        prs = self.prs()
        for pr in prs:
            if pr["url"] == url:
                pr.update(state=state, mergeCommit=merge_commit)
        self.gh_log.with_suffix(".prs.json").write_text(json.dumps(prs))

    def prs(self):
        """The pull requests the gh stub knows about, oldest first."""
        prs_file = self.gh_log.with_suffix(".prs.json")
        return json.loads(prs_file.read_text()) if prs_file.exists() else []

    def gh_calls(self):
        return read_json_lines(self.gh_log)

    def claude_runs(self):
        return read_json_lines(self.claude_record)

    def systemctl_calls(self):
        """Each systemctl call: its `argv`, and the unit `files` that were there when it began (stub_systemctl.py)."""
        return read_json_lines(self.systemctl_log)

    def snapshot(self, directory):
        """Return every file under a directory with its bytes, for comparing before and after."""
        if not directory.exists():
            return None
        return {
            str(path.relative_to(directory)): path.read_bytes()
            for path in sorted(directory.rglob("*"))
            if path.is_file()
        }


def read_json_lines(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def run(command, env, cwd=None, stdin=None, timeout=60):
    return subprocess.run(
        command, env=env, cwd=cwd, input=stdin, capture_output=True, text=True, timeout=timeout, check=False
    )
