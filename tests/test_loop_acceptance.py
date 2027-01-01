"""Black-box acceptance tests for the opt-in improvement loop.

Every command runs as a subprocess the way Claude Code or the user runs it, with a temporary HOME,
XDG_STATE_HOME and PATH. Remotes are local bare repositories behind github.com URLs, and `gh` and
`claude` are stubs that record their calls.
"""

import ast
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import itertools
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import tomllib
import unittest
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import (  # noqa: E402
    PLUGIN_ROOT, REAL_GIT, SUPPORT, Sandbox, install_git_call_logger, install_stub_git, run, write_executable,
)

SESSION_CWD = PLUGIN_ROOT
HOOK_START = "hooks/hook_start.py"
IMPROVE = "loop/improve.py"
INSTALL = "loop/install.py"
# Entry points up to 0.4.1, which the upgrade tests run from that version.
HOOK_END = "hooks/hook_end.py"
WORKER = "loop/worker.py"


def loop_branch(repo_dir_name, second=0):
    """Name a loop branch the way A17 does: auto-improve/<repo-dir-name>-<UTC yyyymmddHHMMSS>."""
    return f"auto-improve/{repo_dir_name}-202612171200{second:02d}"


BRANCH = loop_branch("widget-plugin")
PLUGIN = "widget-plugin"
INPUT_KEYS = {
    "session_id", "transcript_path", "cwd", "mode", "since", "notes_path", "repos", "user_repos", "marketplace",
    "plugin_root", "post_mortem", "exclude", "commits", "left_out",
    "kinds", "folders", "issues", "item",  # K9, "The prompt", K41 and K39 of Release 4.3.
}
DENIED_COMMANDS = ["git push", "gh pr", "gh api", "gh issue", "gh release", "gh repo"]
DEFERRED_SESSION_TOOLS = ["ScheduleWakeup", "CronCreate", "CronDelete", "Monitor", "RemoteTrigger", "PushNotification"]
DISALLOWED_TOOLS = [
    *(f"Bash({command}:*)" for command in DENIED_COMMANDS),
    *(f"Bash(rtk {command}:*)" for command in DENIED_COMMANDS),
    *DEFERRED_SESSION_TOOLS,
]
PLATFORM_FAKE = Path(__file__).resolve().parent / "loop_acceptance_support" / "platform_fake"
# A69: inside ship's own sandbox these cases can't open their listeners or nest the escapes, so they skip there.
SHIP_SANDBOXED = bool(os.environ.get("IMPROVEMENT_LOOP_SHIP_SANDBOX"))
REAL_SANDBOX_EXEC = Path("/usr/bin/sandbox-exec")
real_macos_sandbox = unittest.skipUnless(
    sys.platform == "darwin" and REAL_SANDBOX_EXEC.exists() and not SHIP_SANDBOXED,
    "needs the real macOS sandbox, outside ship's own sandbox")
BWRAP_PROBE_ARGUMENTS = (
    "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-net", "--unshare-pid", "--unshare-ipc",
    "true",
)
BWRAP_PROBE_SECONDS = 10


def bwrap_problem(tool):
    """Run one harmless command in the given bwrap and return why it doesn't work, or None when it does.

    A88: this is the tests' own command. It never uses the loop's sandbox code, so a broken product sandbox fails the
    real-bwrap cases instead of skipping them.
    """
    if not tool:
        return "bwrap is not installed"
    try:
        result = subprocess.run([tool, *BWRAP_PROBE_ARGUMENTS], capture_output=True, text=True, errors="replace",
                                timeout=BWRAP_PROBE_SECONDS, check=False)
    except (OSError, subprocess.SubprocessError) as error:
        return f"bwrap did not run: {error}"
    if result.returncode == 0:
        return None
    return next(iter(result.stderr.strip().splitlines()), f"bwrap exited {result.returncode} without a message")


def skip_unless_bwrap_works(tool, platform=sys.platform, ship_sandboxed=SHIP_SANDBOXED):
    """Return a decorator that skips a case unless the given bwrap works here, probing once when it is built."""
    if not platform.startswith("linux") or ship_sandboxed:
        return unittest.skip("needs a real bwrap on Linux, outside ship's own sandbox")
    problem = bwrap_problem(tool)
    return unittest.skipIf(problem is not None, f"needs a working bwrap: {problem}")


REAL_BWRAP = shutil.which("bwrap")
real_bwrap = skip_unless_bwrap_works(REAL_BWRAP)


DEFAULT_MODEL = "opus"


def without_option(arguments, flag):
    """Remove one `flag value` pair; return the value (None when absent) and the remaining arguments."""
    if flag not in arguments:
        return None, arguments
    index = arguments.index(flag)
    return (arguments[index + 1] if index + 1 < len(arguments) else None), arguments[:index] + arguments[index + 2:]
ENVIRONMENT_PROBE_TEST = (
    "import json\nimport os\nimport subprocess\nimport unittest\n\n\n"
    "class Probe(unittest.TestCase):\n"
    "    def test_records_the_environment(self):\n"
    "        config = os.environ.get('GH_CONFIG_DIR')\n"
    "        entries = sorted(os.listdir(config)) if config and os.path.isdir(config) else None\n"
    "        push = subprocess.run(['git', 'push', os.environ['PROBE_PUSH_URL'], 'HEAD:refs/heads/probe-push'],\n"
    "                              capture_output=True, text=True, timeout=60)\n"
    "        rewrite = 'url.' + os.environ['PROBE_HTTPS_TARGET'] + '.insteadOf=https://example.invalid/'\n"
    "        https = subprocess.run(['git', '-c', rewrite, 'push', 'https://example.invalid/widget-plugin.git',\n"
    "                                'HEAD:refs/heads/probe-https'], capture_output=True, text=True, timeout=60)\n"
    "        record = {'env': dict(os.environ), 'gh_config_entries': entries,\n"
    "                  'push': {'returncode': push.returncode, 'stderr': push.stderr},\n"
    "                  'https_push': {'returncode': https.returncode, 'stderr': https.stderr}}\n"
    "        with open(os.environ['PROBE_LOG'], 'a', encoding='utf-8') as log:\n"
    "            log.write(json.dumps(record) + '\\n')\n"
)
LOOP_WORKER_STAND_IN = "".join(f"STEP_{index} = {index}\n" for index in range(20))


def jira_style_key():
    """Assemble a Jira-style key at runtime so no literal key appears in this file."""
    return "-".join(["".join(["QX", "ZT"]), str(4000 + 821)])


def private_terms():
    """Privacy-scan hits, each assembled at runtime so this file holds none of them literally."""
    return {
        "jira key": jira_style_key(),
        "company name": "".join(["ve", "eva"]) + " field notes",
        "internal host": "build." + "".join(["ve", "eva", "dev"]) + ".com",
        "github token": "".join(["gh", "p_"]) + "A1b2C3d4E5f6G7h8I9j0K1l2",
    }


def user_line(content):
    return {"type": "user", "message": {"role": "user", "content": content}}


def assistant_line(text="Working on it."):
    return {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}


def session_id(name):
    """The id of the session a test calls `name`: a UUID, as every transcript the loop reads is named (7.1)."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


# The session that showed a seeded finding, which no test reviews.
EARLIER_SESSION = session_id("earlier")


def transcript_path(sandbox, session):
    """Where Claude Code keeps this session's transcript, in the only directory reviews read (R3-1)."""
    return sandbox.home / ".claude" / "projects" / "-home-user-src" / f"{session}.jsonl"


def add_session_work(sandbox, session, cwd):
    """Let a session go on by one turn, so that a review of it finds new work. Return its transcript."""
    path = transcript_path(sandbox, session)
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = {"timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
             "cwd": str(cwd), "sessionId": session}
    with path.open("a", encoding="utf-8") as transcript:
        for line in (user_line("Fix the bug"), assistant_line()):
            transcript.write(json.dumps({**line, **stamp}) + "\n")
    return path


def write_failed_notes(sandbox, count):
    """Record this many reviews that failed just now, which is what the failed count counts (6.3)."""
    at = datetime.now(timezone.utc).isoformat()
    notes = [{"session": session_id(f"failed-{index}"), "verdict": "failed", "cause": "no valid note", "at": at,
              "run_started": at} for index in range(count)]
    (sandbox.state / "notes.jsonl").write_text("".join(json.dumps(note) + "\n" for note in notes), encoding="utf-8")


def record_install_time(sandbox):
    """Give the config an install time before any session here, as install.py does; else the next load says now."""
    config = sandbox.state / "config.toml"
    text = config.read_text(encoding="utf-8")
    if not re.search(r"(?m)^installed_at\b", text):
        config.write_text(f'installed_at = "2026-01-01T00:00:00+00:00"\n{text}', encoding="utf-8")


def record_claude_directory(sandbox):
    """Record that sessions are under ~/.claude, as install.py does; without it, each listing asks for the timer."""
    (sandbox.state / "claude_dir").write_text("\n", encoding="utf-8")


def wait_until(predicate, timeout):
    """Poll a condition the detached worker gives no signal for; the deadline bounds the wait."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return predicate()


def lock_is_free(lock_path):
    with open(lock_path, "a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        fcntl.flock(handle, fcntl.LOCK_UN)
        return True


def listed_rows(output):
    """The item lines of an `improve` listing as {id: [label, state text, repo, project and date]}, in print order."""
    lines = [re.split(r"\s{2,}", line.strip()) for line in output.splitlines() if re.match(r"\s*#\d+\b", line)]
    return {int(columns[0].removeprefix("#")): columns[1:] for columns in lines}


def status_document(items=(), **warnings):
    """A status.json for commands that only read it, as written before Release 4.3 added `expired` (K18)."""
    return {
        "schema": 1, "generation": 4, "paused": False, "running": None, "items": list(items), "upgrades": [],
        "finished": [], "warnings": {"unreadable_sessions": 0, "failed_runs": 0, "skipped_repos": 0, "messages": [],
                                     **warnings},
    }


def status_items(**labels):
    """Listed items for status.json, as many of each label as asked for."""
    states = {"approval": "waiting", "finding": "open", "question": "open", "fix": "merged"}
    names = [label for label, count in labels.items() for _ in range(count)]
    return [{"id": number, "label": label, "state": states[label], "reason": None, "repo": PLUGIN, "head": None,
             "protected": None, "github_only": None, "via_agent": False, "sessions": [], "project": PLUGIN,
             "date": "2026-12-20", "pr": None} for number, label in enumerate(names, 1)]


def write_status(sandbox, document):
    text = document if isinstance(document, str) else json.dumps(document)
    (sandbox.state / "status.json").write_text(text, encoding="utf-8")


# When seeded items were last seen and changed: always lately, so no cleanup finds them too old (K18 of Release 4.3).
CHANGED_LATELY = datetime.now(timezone.utc).isoformat(timespec="seconds")


def item_document(number, state="open", **fields):
    """An item as state.json stores it: by default a finding without a change, from one session."""
    return {
        "id": number, "token": f"{number:08x}", "kind": "finding", "state": state, "reason": None, "detail": None,
        "repo": PLUGIN, "source": "skills/x/SKILL.md", "count": 1,
        "summary": f"Finding number {number}",
        "sessions": [{"id": f"session-{number}", "project": "api", "date": "2026-12-20"}], "question": None,
        "change": None, "approval": None, "pr": None, "delivery": None, "replies": [],
        "created": "2026-12-20T10:00:00+00:00", "updated": CHANGED_LATELY, "last_seen": CHANGED_LATELY[:10], **fields,
    }


def review_question(answered=False):
    return {"text": "Which name should stay?", "choices": None, "origin": "review", "answered": answered}


def merged_change(head):
    """A checked change that is already merged, so no ref has to exist for it."""
    return {"branch": loop_branch(PLUGIN, 50), "head": head,
            "check": {"sha": head, "status": "ready", "detail": None, "github_only": False, "rules": 2},
            "shown": None, "tests": {"ran": None, "result": "passed"}, "gate": None}


def write_state(sandbox, *items, schema=1):
    document = {
        "schema": schema, "next_id": max((item["id"] for item in items), default=0) + 1,
        "items": {str(item["id"]): item for item in items}, "repos": {},
        "catalog": {"name": fixtures.MARKETPLACE_NAME, "seen": {}, "declined": []}, "skipped_repos": [],
    }
    (sandbox.state / "state.json").write_text(json.dumps(document), encoding="utf-8")


def session_entry(session, project=PLUGIN, date="2026-12-20"):
    """A session as an item stores it."""
    return {"id": session, "project": project, "date": date}


def seed_finding(sandbox, repo=PLUGIN, **fields):
    """Add an open finding that only an earlier session showed, and return its number. The next review may name it in
    `same_as`. Other items stay as they are."""
    path = sandbox.state / "state.json"
    if not path.exists():
        write_state(sandbox)
    document = json.loads(path.read_text(encoding="utf-8"))
    number = document["next_id"]
    document["items"][str(number)] = item_document(
        number, **{"repo": repo, "sessions": [session_entry(EARLIER_SESSION, repo)], **fields})
    document["next_id"] = number + 1
    path.write_text(json.dumps(document), encoding="utf-8")
    return number


@contextmanager
def held_worker_lock(sandbox, content, modified=None):
    """Hold worker.lock as a run would, with the given content and, when given, modification time."""
    path = sandbox.state / "worker.lock"
    with open(path, "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        lock.write(content)
        lock.flush()
        if modified is not None:
            os.utime(path, (modified, modified))
        yield path


def lock_content(what, started_by, started_at="2026-12-23T13:05:00-08:00"):
    """What a running holder writes, this process being the holder."""
    return json.dumps({"pid": os.getpid(), "agent_pid": None, "what": what, "started_at": started_at,
                       "started_by": started_by}) + "\n"


REMOVED_CREDENTIALS = (
    "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "SSH_AUTH_SOCK", "GIT_ASKPASS",
    "SSH_ASKPASS",
)


def credential_environment(sandbox, gh_config):
    """Credentials and git settings a user session might carry, which the loop must not pass on."""
    environment = {name: "secret-value-123456" for name in REMOVED_CREDENTIALS}
    environment.update(
        SSH_AUTH_SOCK=str(sandbox.root / "agent.sock"), GIT_TERMINAL_PROMPT="1", GIT_CONFIG_NOSYSTEM="0",
        GH_CONFIG_DIR=str(gh_config), GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.sshCommand",
        GIT_CONFIG_VALUE_0="ssh -i secret-key",
    )
    return environment


NO_PUSH_URL = "url.no-push-by-improvement-loop:///.pushinsteadof"
NO_PUSH_CONFIG_PAIRS = sorted([
    ("credential.helper", ""), ("http.extraheader", ""), ("commit.gpgsign", "false"),
    *((NO_PUSH_URL, prefix) for prefix in ("https://", "http://", "ssh://", "git@", "file://")),
])


def git_config_pairs(env):
    """The GIT_CONFIG_KEY_n/VALUE_n pairs an environment carries, keys lower-cased as git compares them."""
    count = int(env.get("GIT_CONFIG_COUNT", "0"))
    return sorted((env.get(f"GIT_CONFIG_KEY_{index}", "").lower(), env.get(f"GIT_CONFIG_VALUE_{index}"))
                  for index in range(count))


BASE = "base-commit"


def clone_of(sandbox, name=PLUGIN):
    """The worker's private clone of a plugin repo (A33), where loop branches originate."""
    return fixtures.clone_path(sandbox, name)


def prune_tracking_refs(sandbox, repo, clone, branch):
    """Drop refs/remotes/origin/<branch> everywhere, as a pruning fetch would after the origin branch went."""
    for checkout in (repo, clone):
        fixtures.git(sandbox, checkout, "update-ref", "-d", f"refs/remotes/origin/{branch}")


def with_base_sha(entry, base_sha):
    """Replace a BASE placeholder sha with the plugin origin's first commit, so A19's ancestry check passes."""
    source = entry.get("source")
    if not isinstance(source, dict) or source.get("sha") != BASE:
        return entry
    return {**entry, "source": {**source, "sha": base_sha}}


def is_version_info_comparison(node):
    if not isinstance(node, ast.Compare):
        return False
    return any(isinstance(part, ast.Attribute) and part.attr == "version_info" for part in ast.walk(node))


def imports_loop(node):
    if isinstance(node, ast.ImportFrom):
        return (node.module or "").split(".")[0] == "loop"
    if isinstance(node, ast.Import):
        return any(alias.name.split(".")[0] == "loop" for alias in node.names)
    return False


def calls_named(calls, command):
    return [call for call in calls if call["argv"][:2] == command.split()]


def first_index(calls, command):
    return next(index for index, call in enumerate(calls) if call["argv"][:2] == command.split())


def repo_flag(argv):
    """The value of a gh call's --repo/-R flag, in either the separate or the = form, or None."""
    for index, item in enumerate(argv):
        if item in ("--repo", "-R") and index + 1 < len(argv):
            return argv[index + 1]
        if item.startswith("--repo="):
            return item.removeprefix("--repo=")
    return None


def without_repo_flag(argv):
    """A gh call's arguments without the --repo flag A36 adds, for comparing the rest exactly."""
    kept, skip = [], False
    for item in argv:
        if skip:
            skip = False
        elif item in ("--repo", "-R"):
            skip = True
        elif not item.startswith("--repo="):
            kept.append(item)
    return kept


def process_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def stop_process(pid):
    """Kill a stub process a test started, if it is still running."""
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


CONSENT_QUESTION = "Proceed? [y/N]"
UNIX_ONLY_MODULES = ("fcntl", "grp", "pwd", "resource", "termios")


def directory_entries(*directories):
    """Every entry under the directories, directories included, mapped to a file's bytes or None."""
    return {str(path): path.read_bytes() if path.is_file() else None
            for directory in directories for path in sorted(directory.rglob("*"))}


def names_path(text, path):
    """Whether the text names exactly this path, and not only a longer path that starts with it."""
    return re.search(re.escape(str(path)) + r"(?!/?[\w.-]*[\w-])", text) is not None


class LoopCommandTestCase(unittest.TestCase):
    """Runs loop commands against a fresh sandbox per test."""

    def setUp(self):
        # A permissive umask, so the commands' own modes, and not the umask, decide privacy.
        previous_umask = os.umask(0o022)
        self.addCleanup(os.umask, previous_umask)
        self.sandbox = self.new_sandbox()

    def new_sandbox(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        sandbox = Sandbox(directory.name)
        sandbox.install_tools()
        return sandbox

    def run_command(self, relative, arguments=(), sandbox=None, stdin=None, env=None, cwd=None, timeout=60):
        script = PLUGIN_ROOT / relative
        if not script.is_file():
            self.fail(f"{relative} does not exist under {PLUGIN_ROOT}")
        sandbox = sandbox or self.sandbox
        command = [sys.executable, str(script), *arguments]
        return run(command, env=env or sandbox.env(), cwd=cwd or sandbox.root, stdin=stdin, timeout=timeout)

    def hook_env(self, sandbox=None, **extra):
        sandbox = sandbox or self.sandbox
        return sandbox.env(**{"CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT), **extra})

    def enable_loop(self, sandbox=None, repos=(), marketplace=None):
        sandbox = sandbox or self.sandbox
        sandbox.write_config(list(repos), marketplace or (sandbox.root / "marketplace"))
        record_claude_directory(sandbox)

    def add_session(self, session, cwd):
        """Give a session work that no review has seen, in a loop installed before it. Return its transcript."""
        record_install_time(self.sandbox)
        return add_session_work(self.sandbox, session, cwd)

    def review_command(self, session, timeout=60, **env):
        """Run `improve review <session>`. Its stub agent leaves a clean note unless STUB_CLAUDE_NOTE says otherwise."""
        environment = {"IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(),
                       "STUB_CLAUDE_NOTE": json.dumps({session: [{"session": session, "verdict": "clean"}]}), **env}
        return self.run_command(IMPROVE, ["review", session], env=self.sandbox.env(**environment), timeout=timeout)

    def assertNoPushEnvironment(self, env, gh_config_entries, own_gh_config):
        for name in REMOVED_CREDENTIALS:
            self.assertNotIn(name, env)
        self.assertEqual(env.get("GIT_TERMINAL_PROMPT"), "0")
        self.assertEqual(env.get("GIT_CONFIG_NOSYSTEM"), "1")
        self.assertEqual(git_config_pairs(env), NO_PUSH_CONFIG_PAIRS)
        stray = [name for name in env if re.fullmatch(r"GIT_CONFIG_(KEY|VALUE)_\d+", name)
                 and int(name.rsplit("_", 1)[1]) >= int(env.get("GIT_CONFIG_COUNT", "0"))]
        self.assertEqual(stray, [])
        self.assertEqual(env.get("GIT_SSH_COMMAND"), "/usr/bin/false")  # K24 of Release 4.3.
        self.assertNotEqual(env.get("GH_CONFIG_DIR"), str(own_gh_config))
        self.assertEqual(gh_config_entries, [])

    def stored_items(self, sandbox=None):
        """state.json's items by id."""
        path = (sandbox or self.sandbox).state / "state.json"
        self.assertTrue(path.is_file(), "no state.json was written")
        return {int(number): item for number, item in json.loads(path.read_text(encoding="utf-8"))["items"].items()}

    def stored_item_of(self, branch, sandbox=None):
        """The stored item whose change is on the branch."""
        found = [item for item in self.stored_items(sandbox).values()
                 if (item.get("change") or {}).get("branch") == branch]
        self.assertEqual(len(found), 1, f"{len(found)} items hold {branch}")
        return found[0]

    def assertRefusedWith(self, result, message, code=2):
        """The command exited with the code, said the message on stderr and printed nothing else."""
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertIn(message, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(result.stdout, "")

    def assertSucceeded(self, result):
        self.assertEqual(result.returncode, 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}")


class HookRegistrationTests(unittest.TestCase):
    """A39: the loop registers one hook, and only `improve` runs reviews."""

    def registered(self):
        return json.loads((PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]

    def test_given_the_plugin_hooks_file_when_claude_code_loads_it_then_only_session_start_serves_the_loop(self):
        # When
        hooks = self.registered()

        # Then
        # A76: main's command form, superseding A1's `command -v python3 ... || true` guard.
        command = 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/hook_start.py"'
        self.assertIn({"type": "command", "command": command, "timeout": 10},
                      [hook for group in hooks.get("SessionStart", []) for hook in group["hooks"]])
        self.assertNotIn("SessionEnd", hooks)
        self.assertFalse((PLUGIN_ROOT / "hooks" / "hook_end.py").exists())

    def test_given_the_plugin_hooks_file_when_read_then_mains_routing_hooks_stay_alongside_the_loops(self):
        # A75: hooks.json holds main's UserPromptExpansion routing hook too. Main's read, edit and Bash guard hooks
        # (PostToolUse, PreToolUse) were replaced in 0.14.0, and main dropped its UserPromptSubmit hook in 0.14.12.
        hooks = self.registered()
        for event in ("UserPromptExpansion", "SessionStart"):
            self.assertTrue(hooks.get(event), f"{event} has no hooks")
        self.assertNotIn("UserPromptSubmit", hooks)

    def test_given_the_hook_script_when_parsed_as_python_3_8_then_it_is_valid(self):
        # Given
        source = (PLUGIN_ROOT / HOOK_START).read_text(encoding="utf-8")

        # When / Then: a SyntaxError here fails the test.
        ast.parse(source, filename=HOOK_START, feature_version=(3, 8))

    def test_given_the_worker_module_when_parsed_then_it_has_no_entry_point(self):
        # Given
        tree = ast.parse((PLUGIN_ROOT / "loop" / "worker.py").read_text(encoding="utf-8"))

        # When
        functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        guards = [node.lineno for node in tree.body if isinstance(node, ast.If)
                  and any(isinstance(part, ast.Name) and part.id == "__name__" for part in ast.walk(node.test))]

        # Then
        self.assertNotIn("main", functions)
        self.assertEqual(guards, [])


class HookImportTests(LoopCommandTestCase):
    """The hook must survive interpreters without tomllib and must not load the loop when it is off."""

    def start_session(self, **extra):
        self.import_log = self.sandbox.root / "imports.log"
        trap = Path(__file__).resolve().parent / "loop_acceptance_support" / "import_trap"
        payload = json.dumps({"session_id": "s", "source": "startup", "cwd": str(SESSION_CWD)})
        return self.run_command(HOOK_START, stdin=payload, env=self.hook_env(
            PYTHONPATH=str(trap), IMPORT_TRAP_LOG=str(self.import_log), **extra))

    def test_given_no_config_when_the_hook_runs_then_neither_tomllib_nor_loop_is_imported(self):
        # When
        result = self.start_session()

        # Then
        self.assertSucceeded(result)
        self.assertEqual(result.stdout, "")
        self.assertEqual(self.import_log.read_text(encoding="utf-8").split() if self.import_log.exists() else [], [])

    def test_given_a_config_and_no_usable_tomllib_when_the_hook_runs_then_it_exits_zero(self):
        # Given an interpreter whose tomllib import fails.
        self.enable_loop()

        # When / Then
        self.assertSucceeded(self.start_session(IMPORT_TRAP_RAISE="1"))


class HookStartTests(LoopCommandTestCase):
    def start_session(self, sandbox=None, **env):
        sandbox = sandbox or self.sandbox
        payload = json.dumps({"session_id": "session-start", "source": "startup", "cwd": str(SESSION_CWD)})
        return self.run_command(HOOK_START, sandbox=sandbox, stdin=payload, env=self.hook_env(sandbox, **env))

    def assertMessage(self, result, message):
        """The hook printed exactly this systemMessage, or nothing at all for None."""
        self.assertSucceeded(result)
        self.assertEqual(json.loads(result.stdout or "null"), message and {"systemMessage": message})

    def test_given_listed_items_when_a_session_starts_then_each_label_that_needs_the_user_is_counted(self):
        run_improve = " - run `improve` to see them"
        cases = {
            "one approval": ({"approval": 1}, "1 fix needs your OK"),
            "approvals": ({"approval": 2}, "2 fixes need your OK"),
            "one finding": ({"finding": 1}, "1 finding"),
            "findings": ({"finding": 3}, "3 findings"),
            "one question": ({"question": 1}, "1 question"),
            "questions": ({"question": 2}, "2 questions"),
            "all labels": ({"question": 1, "fix": 4, "finding": 2, "approval": 1},
                           "1 fix needs your OK, 2 findings, 1 question"),
        }
        self.enable_loop()
        for label, (counts, expected) in cases.items():
            with self.subTest(items=label):
                # Given
                write_status(self.sandbox, status_document(status_items(**counts)))

                # When
                result = self.start_session()

                # Then
                self.assertMessage(result, f"Improvement loop: {expected}{run_improve}")

    def test_given_nothing_that_needs_the_user_when_a_session_starts_then_nothing_is_printed(self):
        self.enable_loop()
        for label, items in {"no items": [], "only a fix in progress": status_items(fix=1)}.items():
            with self.subTest(items=label):
                # Given
                write_status(self.sandbox, status_document(items))

                # When
                result = self.start_session()

                # Then
                self.assertMessage(result, None)
                self.assertEqual(result.stdout, "")

    def test_given_warnings_in_the_status_when_a_session_starts_then_their_texts_follow_the_counts(self):
        state = self.sandbox.state
        counts = "Improvement loop: 1 finding - run `improve` to see them"
        failed, skipped = f"2 loop run(s) failed — see {state}/logs", f"3 repo(s) skipped — see {state}/logs/worker.log"
        unreadable = "can't read every configured repo - run `improve`"
        cases = {
            "failed runs": ([], {"failed_runs": 2}, [failed]),
            "skipped repos": ([], {"skipped_repos": 3}, [skipped]),
            "unreadable repo": ([], {"messages": ["repo-unreadable"]}, [unreadable]),
            "another message code": ([], {"messages": ["timer-needed"]}, []),
            "everything": (status_items(finding=1),
                           {"failed_runs": 2, "skipped_repos": 3, "messages": ["repo-unreadable"]},
                           [counts, failed, skipped, unreadable]),
        }
        self.enable_loop()
        for label, (items, warnings, parts) in cases.items():
            with self.subTest(warnings=label):
                # Given status.json alone names the warnings; notes.jsonl and skipped.json don't exist.
                write_status(self.sandbox, status_document(items, **warnings))

                # When
                result = self.start_session()

                # Then
                self.assertMessage(result, "; ".join(parts) or None)

    def test_given_no_usable_status_when_a_session_starts_then_the_fixed_line_is_printed(self):
        self.enable_loop()
        later = {**status_document(status_items(finding=1)), "schema": 2}
        for label, document in {"missing": None, "unparseable": "{not json", "not an object": "[]",
                                "another schema": later}.items():
            with self.subTest(status=label):
                # Given
                (self.sandbox.state / "status.json").unlink(missing_ok=True)
                if document is not None:
                    write_status(self.sandbox, document)

                # When
                result = self.start_session()

                # Then
                self.assertMessage(result, "run improve to see the loop's items")

    def test_given_a_configured_repo_with_fixes_when_a_session_starts_then_only_the_queue_file_is_added(self):
        # Given a quarantined fix the status doesn't list yet, a failed review and a skipped repo.
        widget = fixtures.create_plugin_repo(self.sandbox)
        fixtures.create_branch(self.sandbox, fixtures.create_clone(self.sandbox, PLUGIN), BRANCH, {"README.md": "x\n"})
        self.enable_loop(repos=[widget])
        write_status(self.sandbox, status_document())
        write_failed_notes(self.sandbox, 1)
        (self.sandbox.state / "skipped.json").write_text('{"repos": ["/one"]}', encoding="utf-8")
        before = directory_entries(self.sandbox.state_home)
        logging, log = install_git_call_logger(self.sandbox)

        # When
        result = self.start_session(**logging)

        # Then
        self.assertMessage(result, None)
        self.assertEqual(git_calls_naming(log, None), [])
        # The empty file that stops 0.4.1's hooks is all it adds (R3-26): this checkout is no installed plugin.
        self.assertEqual(directory_entries(self.sandbox.state_home), {**before, str(self.sandbox.state / "queue"): b""})

    def test_given_a_worker_session_when_it_starts_then_the_hook_does_nothing(self):
        # Given
        widget = fixtures.create_plugin_repo(self.sandbox)
        clone = fixtures.create_clone(self.sandbox, PLUGIN)
        fixtures.create_branch(self.sandbox, clone, BRANCH, {"README.md": "changed\n"})
        self.enable_loop(repos=[widget])

        # When
        result = self.start_session(IMPROVEMENT_LOOP_WORKER="1")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(result.stdout, "")
        self.assertFalse((self.sandbox.state / "plugin_root").exists())

    def test_given_a_config_and_an_old_interpreter_when_a_session_starts_then_it_warns_and_exits_zero(self):
        # Given hooks running under an interpreter that reports Python 3.10.
        self.enable_loop()
        trap = Path(__file__).resolve().parent / "loop_acceptance_support" / "import_trap"

        # When
        result = self.start_session(PYTHONPATH=str(trap), FAKE_PYTHON_VERSION="3.10")

        # Then
        self.assertSucceeded(result)
        message = "improvement loop needs Python 3.11+; hooks run Python 3.10"
        self.assertEqual(json.loads(result.stdout or "null"), {"systemMessage": message})

    def test_given_the_hook_start_source_when_parsed_then_the_version_check_precedes_any_loop_import(self):
        # Given
        tree = ast.parse((PLUGIN_ROOT / HOOK_START).read_text(encoding="utf-8"))

        # When
        version_checks = [node.lineno for node in ast.walk(tree) if is_version_info_comparison(node)]
        loop_imports = [node.lineno for node in ast.walk(tree) if imports_loop(node)]

        # Then
        self.assertTrue(version_checks, "hook_start has no sys.version_info comparison")
        self.assertTrue(loop_imports, "hook_start never imports loop")
        self.assertLess(min(version_checks), min(loop_imports))


class HookStartPluginRootTests(LoopCommandTestCase):
    """Which plugin folder SessionStart records in plugin_root, and when it leaves the recorded one alone."""

    def setUp(self):
        super().setUp()
        self.enable_loop()
        self.plugins = self.sandbox.home / ".claude" / "plugins"
        self.recorded = self.sandbox.state / "plugin_root"

    def plugin_copy(self, directory, version):
        """Install a copy of this plugin's hooks and loop at the given version, and return its root."""
        for part in ("hooks", "loop"):
            shutil.copytree(PLUGIN_ROOT / part, directory / part, ignore=shutil.ignore_patterns("__pycache__"))
        fixtures.write_files(directory, fixtures.manifests("independent-implementation", version))
        return directory

    def record(self, root):
        self.recorded.write_text(f"{root}\n", encoding="utf-8")

    def start_from(self, root, name_root=True, **env):
        """Start a session whose SessionStart hook is the one in the given plugin root."""
        variables = self.sandbox.env(**({"CLAUDE_PLUGIN_ROOT": str(root)} if name_root else {}), **env)
        payload = json.dumps({"session_id": "session-start", "source": "startup", "cwd": str(SESSION_CWD)})
        result = run([sys.executable, "-B", str(root / HOOK_START)], env=variables, cwd=self.sandbox.root,
                     stdin=payload)
        self.assertSucceeded(result)

    def assertRecorded(self, root):
        self.assertTrue(self.recorded.is_file(), "plugin_root was not written")
        content = self.recorded.read_text(encoding="utf-8")
        self.assertEqual(content, f"{root}\n")

    def test_given_no_plugin_root_when_a_session_starts_then_an_installed_plugins_root_is_recorded(self):
        installed = self.plugin_copy(self.plugins / "cache" / "market" / "plugin" / "0.3.0", "0.3.0")
        for label, name_root in {"CLAUDE_PLUGIN_ROOT set": True, "CLAUDE_PLUGIN_ROOT unset": False}.items():
            with self.subTest(case=label):
                # Given
                self.recorded.unlink(missing_ok=True)

                # When
                self.start_from(installed, name_root)

                # Then
                self.assertRecorded(installed)

    def test_given_xdg_state_home_is_empty_when_a_session_starts_then_the_home_state_directory_is_used(self):
        # Given
        self.sandbox.state.joinpath("config.toml").unlink()
        home_state = self.sandbox.home / ".local" / "state" / "improvement-loop"
        home_state.mkdir(parents=True)
        (home_state / "config.toml").write_text("repos = []\nmarketplace = \"/nowhere\"\n", encoding="utf-8")
        installed = self.plugin_copy(self.plugins / "plugin", "0.3.0")

        # When
        self.start_from(installed, XDG_STATE_HOME="")

        # Then
        self.assertEqual((home_state / "plugin_root").read_text(encoding="utf-8"), f"{installed}\n")
        self.assertFalse(self.recorded.exists())

    def test_given_a_root_outside_the_claude_plugins_directory_when_a_session_starts_then_it_is_not_recorded(self):
        gone = self.sandbox.root / "removed-plugin"
        roots = {"a checkout": self.sandbox.root / "checkout", "beside plugins": self.plugins.with_name("plugins-dev")}
        for label, directory in roots.items():
            root = self.plugin_copy(directory, "9.9.9")
            for earlier in (None, gone):
                with self.subTest(root=label, recorded=earlier):
                    # Given
                    self.recorded.unlink(missing_ok=True)
                    if earlier:
                        self.record(earlier)

                    # When
                    self.start_from(root)

                    # Then
                    if earlier:
                        self.assertRecorded(earlier)
                    else:
                        self.assertFalse(self.recorded.exists(), "plugin_root points outside the plugins directory")

    def test_given_claude_config_dir_when_a_session_starts_then_only_roots_under_its_plugins_are_recorded(self):
        # Given an install from before 0.5.0, so no claude_dir says where plugins are (R3-1).
        (self.sandbox.state / "claude_dir").unlink()
        config_dir = self.sandbox.root / "claude-config"
        default_root = self.plugin_copy(self.plugins / "plugin", "0.3.0")
        configured_root = self.plugin_copy(config_dir / "plugins" / "plugin", "0.3.0")

        # When / Then
        self.start_from(default_root, CLAUDE_CONFIG_DIR=str(config_dir))
        self.assertFalse(self.recorded.exists(), "a root outside CLAUDE_CONFIG_DIR's plugins was recorded")
        self.start_from(configured_root, CLAUDE_CONFIG_DIR=str(config_dir))
        self.assertRecorded(configured_root)

    def test_given_a_recorded_root_that_is_gone_when_a_session_starts_then_it_is_rewritten(self):
        # Given
        self.record(self.plugins / "removed")
        installed = self.plugin_copy(self.plugins / "plugin", "0.2.81")

        # When
        self.start_from(installed)

        # Then
        self.assertRecorded(installed)

    def test_given_a_recorded_version_when_a_session_starts_then_only_a_lower_one_is_replaced(self):
        cases = (("0.2.81", "0.3.0", True), ("0.2.9", "0.2.81", True), ("0.2.81", "0.2.9", False),
                 ("0.3.0", "0.2.81", False), ("0.3.0", "0.3.0", False))
        for number, (recorded_version, own_version, replaced) in enumerate(cases):
            with self.subTest(recorded=recorded_version, own=own_version):
                # Given
                earlier = self.plugin_copy(self.plugins / f"{number}-recorded", recorded_version)
                own = self.plugin_copy(self.plugins / f"{number}-own", own_version)
                self.record(earlier)

                # When
                self.start_from(own)

                # Then
                self.assertRecorded(own if replaced else earlier)


def git_calls_naming(log, subcommand):
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    return [call for call in calls if subcommand is None or subcommand in call["argv"]]


class WorkerTestCase(LoopCommandTestCase):
    """Reviews one session with `improve review <session>` and the claude stub."""

    def setUp(self):
        super().setUp()
        self.repo = fixtures.create_plugin_repo(self.sandbox, PLUGIN)
        self.repo_paths = [str(self.repo)]
        self.marketplace = str(self.sandbox.root / "work" / "agent-marketplace")
        self.sandbox.write_config(self.repo_paths, self.marketplace)

    def run_dir(self, session):
        """A49: each review runs in <state>/runs/<session id>/."""
        return self.sandbox.state / "runs" / session

    def review(self, session, **env):
        """Review a session that has work no review has seen."""
        self.add_session(session, self.repo)
        return self.review_command(session, **env)

    def assertFailed(self, result, session, cause):
        """The review failed for this cause, and its only note says so."""
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"{session[:8]}  failed: {cause}", result.stdout)
        self.assertEqual([(note.get("verdict"), note.get("cause")) for note in self.notes()
                          if note.get("session") == session], [("failed", cause)])

    def notes(self):
        """<state>/notes.jsonl, with any line that isn't a JSON object kept as {"unparseable": line}."""
        path = self.sandbox.state / "notes.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        return [note_or_raw(line) for line in lines if line.strip()]


def note_or_raw(line):
    try:
        note = json.loads(line)
    except ValueError:
        return {"unparseable": line}
    return note if isinstance(note, dict) else {"unparseable": line}


class WorkerInvocationTests(WorkerTestCase):
    def assertWorkerSettings(self, text, run_dir):
        """A49, A65 and A67's --settings: sandbox on, an allow-list ending in the run directory, no plugin by name."""
        settings = json.loads(text)
        self.assertEqual(settings.get("sandbox"),
                         {"enabled": True, "failIfUnavailable": True, "autoAllowBashIfSandboxed": True,
                          "allowUnsandboxedCommands": False})
        allow = settings.get("permissions", {}).get("allow", [])
        # Edit(//<abs path without its leading slash>/**) is Claude Code's absolute-path form.
        self.assertEqual(allow[-1:], [f"Edit(/{run_dir}/**)"], allow)
        self.assertEqual(sorted(allow[:-1]), sorted(["Read", "Grep", "Glob", "Agent", "Skill"]))
        # A77: no plugin, user or project hook runs in the headless session.
        self.assertIs(settings.get("disableAllHooks"), True)
        self.assertEqual(set(settings), {"sandbox", "permissions", "disableAllHooks"})

    def assertWorkerArguments(self, argv, run_dir, model):
        """After the prompt: A65's two options, K7's plugin and U1's output format before the deny list, then exactly
        A49's flags."""
        rest = argv[argv.index("-p") + 2:]
        deny_at = rest.index("--disallowedTools") if "--disallowedTools" in rest else len(rest)
        for flag in ("--setting-sources", "--model", "--plugin-dir", "--output-format"):
            self.assertIn(flag, rest[:deny_at], rest)
        output_format, rest = without_option(rest, "--output-format")
        self.assertEqual(output_format, "json")  # U1 of Release 4.5.
        plugin, rest = without_option(rest, "--plugin-dir")
        self.assertEqual(Path(plugin).resolve(), PLUGIN_ROOT)  # K7 of Release 4.3: the one plugin it loads.
        sources, rest = without_option(rest, "--setting-sources")
        chosen, rest = without_option(rest, "--model")
        self.assertEqual(sources, "")
        self.assertEqual(chosen, model)
        self.assertIn("--strict-mcp-config", rest)  # R3-14.
        rest.remove("--strict-mcp-config")
        self.assertEqual(rest[:3], ["--permission-mode", "dontAsk", "--settings"], rest)
        self.assertWorkerSettings(rest[3], run_dir)
        self.assertEqual(rest[4:], ["--disallowedTools", *DISALLOWED_TOOLS])
        for unwanted in ("auto", "--permission-prompts", "--add-dir"):
            self.assertNotIn(unwanted, argv)

    def test_given_a_session_when_reviewed_then_claude_gets_the_required_arguments(self):
        # Given a real marketplace checkout.
        session = session_id("session-args")
        fixtures.create_marketplace(self.sandbox, [])
        claude = self.sandbox.stub_claude_command("--stub-extra", "two words")

        # When
        result = self.review(session, IMPROVEMENT_LOOP_CLAUDE=claude)

        # Then
        self.assertSucceeded(result)
        argv = self.sandbox.claude_runs()[0]["argv"]
        self.assertEqual(argv[:3], ["--stub-extra", "two words", "-p"])
        self.assertWorkerArguments(argv, self.run_dir(session), DEFAULT_MODEL)

    def test_given_a_model_in_config_when_a_session_is_reviewed_then_claude_gets_that_model(self):
        # Given
        session = session_id("session-model")
        fixtures.create_marketplace(self.sandbox, [])
        self.sandbox.write_config(self.repo_paths, self.marketplace, model="claude-test-model")

        # When
        result = self.review(session)

        # Then
        self.assertSucceeded(result)
        argv = self.sandbox.claude_runs()[0]["argv"]
        model, _ = without_option(argv, "--model")
        self.assertEqual(model, "claude-test-model")

    def test_given_credentials_in_the_environment_when_claude_starts_then_it_gets_a_no_push_environment(self):
        # Given
        session = session_id("session-no-push")
        own_gh_config = self.sandbox.root / "gh-config"
        own_gh_config.mkdir()
        (own_gh_config / "hosts.yml").write_text("github.com: {}\n", encoding="utf-8")

        # When
        result = self.review(session, **credential_environment(self.sandbox, own_gh_config))

        # Then
        self.assertSucceeded(result)
        recorded = self.sandbox.claude_runs()[0]
        self.assertNoPushEnvironment(recorded["env"], recorded["gh_config_entries"], own_gh_config)

    def test_given_claude_outlives_the_timeout_when_a_session_is_reviewed_then_the_review_fails(self):
        # Given
        session = session_id("slow-session")

        # When
        started = time.monotonic()
        result = self.review(session, IMPROVEMENT_LOOP_TIMEOUT="1", STUB_CLAUDE_SLEEP="5", STUB_CLAUDE_NOTE="{}")
        seconds = time.monotonic() - started

        # Then
        self.assertFailed(result, session, "no valid note")
        self.assertLess(seconds, 4.5)

    def test_given_a_claude_command_that_cannot_start_when_a_session_is_reviewed_then_the_review_fails(self):
        # Given
        session = session_id("unstartable-session")

        # When
        result = self.review(session, IMPROVEMENT_LOOP_CLAUDE=str(self.sandbox.root / "no-such-claude"))

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual([(note["session"], note["verdict"]) for note in self.notes()], [(session, "failed")])

    def test_given_a_session_when_reviewed_then_logs_are_private_to_the_user(self):
        # Given
        session = session_id("session-private")

        # When
        result = self.review(session)

        # Then
        self.assertSucceeded(result)
        logs = self.sandbox.state / "logs"
        self.assertEqual(logs.stat().st_mode & 0o777, 0o700)
        self.assertEqual((logs / f"{session}.log").stat().st_mode & 0o777, 0o600)

    def test_given_a_session_when_reviewed_then_claude_runs_as_a_worker_in_its_run_directory(self):
        # Given
        session = session_id("session-env")

        # When
        result = self.review(session, LOOP_ACCEPTANCE_PASSTHROUGH="kept")

        # Then the agent ran in <state>/runs/<session_id>/, which is gone afterwards.
        self.assertSucceeded(result)
        recorded = self.sandbox.claude_runs()[0]
        self.assertEqual(recorded["env"].get("IMPROVEMENT_LOOP_WORKER"), "1")
        self.assertEqual(recorded["env"].get("LOOP_ACCEPTANCE_PASSTHROUGH"), "kept")
        self.assertNotIn("IMPROVEMENT_LOOP_ALLOW_TEMP_STATE", recorded["env"])
        self.assertEqual(Path(recorded["cwd"]).resolve(), self.run_dir(session))
        self.assertFalse(self.run_dir(session).exists())

    def test_given_a_session_when_reviewed_then_the_prompt_names_the_input_file_that_describes_it(self):
        """A16."""
        # Given
        session = session_id("session-prompt")
        instructions = (PLUGIN_ROOT / "loop" / "prompt.md").read_text(encoding="utf-8").rstrip()
        run = self.run_dir(session)

        # When
        result = self.review(session)

        # Then the prompt is prompt.md, a blank line and the sentence, so it holds no JSON block.
        self.assertSucceeded(result)
        recorded = self.sandbox.claude_runs()[0]
        self.assertEqual(recorded["prompt"].rstrip("\n"),
                         f"{instructions}\n\nThe review's input is the JSON file {run / 'input.json'}.")
        self.assertTrue(recorded["input_file"], "the agent found no input.json in its run directory")

        # And the file holds these fields.
        given = recorded["input"]
        self.assertEqual(set(given), INPUT_KEYS)
        self.assertEqual((given["session_id"], given["transcript_path"], given["cwd"]),
                         (session, str(transcript_path(self.sandbox, session)), str(self.repo)))
        self.assertEqual((given["mode"], given["since"], given["left_out"]),
                         ("review", None, {"commits": 0}))
        self.assertIsNone(given["item"])
        self.assertEqual(Path(given["issues"]), run / "issues.txt")
        self.assertEqual(Path(given["notes_path"]), run / "note.jsonl")
        self.assertEqual([Path(repo) for repo in given["repos"]], [run / "clones" / PLUGIN])
        self.assertEqual([Path(repo).resolve() for repo in given["user_repos"]], [Path(p) for p in self.repo_paths])
        self.assertEqual(given["kinds"], ["plugin"])
        self.assertEqual(Path(given["plugin_root"]).resolve(), PLUGIN_ROOT)
        self.assertEqual(Path(given["marketplace"]).resolve(), Path(self.marketplace))

    def test_given_claude_writes_output_when_a_session_is_reviewed_then_both_streams_go_to_the_session_log(self):
        # Given
        session = session_id("session-log")

        # When
        result = self.review(session)

        # Then
        self.assertSucceeded(result)
        log = (self.sandbox.state / "logs" / f"{session}.log").read_text(encoding="utf-8")
        self.assertIn(f"stub-claude-stdout {session}", log)
        self.assertIn(f"stub-claude-stderr {session}", log)

    def test_given_claude_leaves_a_background_child_when_it_exits_then_the_worker_kills_its_process_group(self):
        # Given an agent that leaves a sleeping child behind in its process group.
        session = session_id("session-group")
        pid_file = self.sandbox.root / "child.pid"

        # When
        result = self.review(session, STUB_CLAUDE_CHILD_PID_FILE=str(pid_file))

        # Then
        self.assertSucceeded(result)
        child = int(pid_file.read_text(encoding="utf-8"))
        self.addCleanup(stop_process, child)
        self.assertTrue(wait_until(lambda: not process_alive(child), 5), "the agent's child outlived the run")


class WorkerTempStateTests(WorkerTestCase):
    """A59: without the test-only permission, a state directory under $TMPDIR is refused."""

    def test_given_state_under_tmpdir_without_permission_when_reviewed_then_claude_does_not_start(self):
        # Given
        session = session_id("session-temp-state")
        self.add_session(session, self.repo)
        env = self.sandbox.env(IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command())
        del env["IMPROVEMENT_LOOP_ALLOW_TEMP_STATE"]
        self.assertTrue(str(self.sandbox.state).startswith(os.path.realpath(env["TMPDIR"])))

        # When
        result = self.run_command(IMPROVE, ["review", session], env=env)

        # Then
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(str(self.sandbox.state), result.stderr)
        self.assertEqual((self.sandbox.claude_runs(), self.notes()), ([], []))
        self.assertFalse((self.sandbox.state / "runs").exists(), result.stdout + result.stderr)


class WorkerReviewFiveTests(WorkerTestCase):
    """A67: hostile note files, a lock a stray descendant keeps, and SSH only for the worker's own git."""

    def test_given_an_unusual_note_file_when_reviewed_then_it_counts_as_no_valid_note(self):
        for kind in ("symlink", "fifo", "large"):
            with self.subTest(kind=kind):
                # Given an agent whose note file is a symlink, a FIFO with no writer, or over 64 KiB.
                session = session_id(f"note-{kind}")

                # When, bounded so a review blocked on the FIFO fails the test instead of hanging it.
                try:
                    result = self.review(session, timeout=30, STUB_CLAUDE_NOTE="{}",
                                         STUB_CLAUDE_NOTE_KIND=json.dumps({session: kind}))
                except subprocess.TimeoutExpired:
                    self.fail(f"the review hung on a {kind} note file")

                # Then
                self.assertFailed(result, session, "no valid note")

    def test_given_a_descendant_that_keeps_the_lock_when_the_agent_exits_then_ship_waits(self):
        # Given an agent that leaves a child outside its process group, holding every descriptor it inherited.
        session = session_id("session-stray")
        pid_file = self.sandbox.root / "escaped.pid"

        # When
        result = self.review(session, STUB_CLAUDE_ESCAPED_CHILD_PID_FILE=str(pid_file))

        # Then the review finished normally, and the stray holds the lock.
        self.assertSucceeded(result)
        stray = int(pid_file.read_text(encoding="utf-8"))
        self.addCleanup(stop_process, stray)
        self.assertFalse(lock_is_free(self.sandbox.state / "worker.lock"), "the stray child did not keep the lock")

        # And ship says so in R3-4's words for a lock file that its last holder emptied.
        shipped = self.run_command(IMPROVE, ["ship"], env=self.sandbox.env(), timeout=60)
        self.assertEqual((self.sandbox.state / "worker.lock").read_text(encoding="utf-8"), "")
        self.assertRefusedWith(
            shipped, "A process started by an earlier run still holds the run lock. Try again when it ends.", code=3)
        self.assertNotIn("is running", shipped.stderr)

    def test_given_an_ssh_agent_when_a_session_is_reviewed_then_no_clone_step_and_no_agent_sees_the_socket(self):
        # Given
        session = session_id("session-ssh")
        own_gh_config = self.sandbox.root / "gh-config"
        own_gh_config.mkdir()
        logging, log = install_git_call_logger(self.sandbox)

        # When
        result = self.review(session, **credential_environment(self.sandbox, own_gh_config), **logging)

        # Then no clone step uses the network, so none gets the agent (R3-11).
        self.assertSucceeded(result)
        clone = str(self.run_dir(session) / "clones" / PLUGIN)
        self.assertEqual(git_calls_naming(log, "clone"), [])
        steps = [call for name in ("init", "fetch", "checkout") for call in git_calls_naming(log, name)
                 if call["argv"][-1] == clone or call["argv"][:2] == ["-C", clone]]
        self.assertGreaterEqual(len(steps), 3, "the worker made no run clone")
        self.assertEqual([call["argv"] for call in steps if "SSH_AUTH_SOCK" in call["env"]], [])
        self.assertNotIn("SSH_AUTH_SOCK", self.sandbox.claude_runs()[0]["env"])


class WorkerNoteTests(WorkerTestCase):
    """A49: the trusted worker, not the agent, appends to <state>/notes.jsonl."""

    def test_given_a_run_note_with_noise_when_reviewed_then_the_first_valid_line_is_kept_with_at(self):
        # Given a note file with a non-object line, another session's note, a bad verdict, then two valid lines.
        session = session_id("session-note")
        lines = [
            "not json at all",
            ["a", "list"],
            {"session": "other-session", "verdict": "clean", "cause": "other"},
            {"session": session, "verdict": "invented", "cause": "bad verdict"},
            {"session": session, "verdict": "note-only", "cause": "first valid",
             "at": "1999-01-01T00:00:00Z"},
            {"session": session, "verdict": "clean", "cause": "second valid"},
        ]
        started = datetime.now(timezone.utc)

        # When
        result = self.review(session, STUB_CLAUDE_NOTE=json.dumps({session: lines}))

        # Then
        self.assertSucceeded(result)
        notes = self.notes()
        self.assertEqual([(note.get("session"), note.get("verdict"), note.get("cause")) for note in notes],
                         [(session, "note-only", "first valid")])
        at = datetime.fromisoformat(notes[0]["at"].replace("Z", "+00:00"))
        self.assertGreaterEqual(at, started - timedelta(seconds=1))
        self.assertLessEqual(at, datetime.now(timezone.utc) + timedelta(seconds=1))
        # A54: the note also says when claude was started, no later than when it was noted.
        self.assertIn("run_started", notes[0])
        run_started = datetime.fromisoformat(notes[0]["run_started"].replace("Z", "+00:00"))
        self.assertGreaterEqual(run_started, started - timedelta(seconds=1))
        self.assertLessEqual(run_started, at)

    def test_given_no_valid_note_line_when_reviewed_then_it_appends_a_failed_note(self):
        # Given only a note for a different session.
        session = session_id("session-silent")
        other = [{"session": "other-session", "verdict": "clean", "cause": "not mine"}]

        # When
        result = self.review(session, STUB_CLAUDE_NOTE=json.dumps({session: other}))

        # Then
        self.assertFailed(result, session, "no valid note")
        self.assertLessEqual({"at", "run_started"}, set(self.notes()[0]))


class WorkerLinuxPreflightTests(WorkerTestCase):
    """A49: on Linux the sandbox needs bwrap and socat; without them nothing is reviewed and nothing is noted."""

    def test_given_linux_without_bwrap_or_socat_when_a_session_is_reviewed_then_claude_does_not_start(self):
        for missing in ("bwrap", "socat"):
            with self.subTest(missing=missing):
                # Given a PATH that has the other tool but not this one.
                tools = self.sandbox.install_tools(directory=self.sandbox.root / f"bin-without-{missing}")
                (tools / missing).unlink()

                # When
                result = self.review(session_id(f"linux-without-{missing}"), PATH=str(tools),
                                     PYTHONPATH=str(PLATFORM_FAKE), FAKE_PLATFORM="linux")

                # Then
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(f"missing required tools: {missing}", result.stderr)
                self.assertEqual((self.sandbox.claude_runs(), self.notes()), ([], []))


class WorkerCloneTests(WorkerTestCase):
    """A50 and A52: a fresh clone per run. A review keeps no branch, even one its note names (K37 of Release 4.3)."""

    def test_given_a_session_when_reviewed_then_the_clone_has_no_remote_and_is_removed(self):
        # Given a user repo whose origin is an ssh URL.
        session = session_id("session-clone")
        own_gh_config = self.sandbox.root / "gh-config"
        own_gh_config.mkdir()

        # When
        result = self.review(session, **credential_environment(self.sandbox, own_gh_config))

        # Then the agent saw a clone at <run>/clones/<repo>, made from the checkout and detached at its origin/main
        # (R3-11), and no clone outlived the run.
        self.assertSucceeded(result)
        run_dir = self.run_dir(session)
        clones = self.sandbox.claude_runs()[0]["clones"]
        self.assertEqual(list(clones), [str(run_dir / "clones" / PLUGIN)])
        clone = clones[str(run_dir / "clones" / PLUGIN)]
        main = fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main")
        self.assertEqual((clone["exists"], clone["origin_url"], clone["remotes"]), (True, None, []))
        self.assertEqual((clone["refs"].get("refs/remotes/origin/main"), clone["head_ref"], clone["head_sha"]),
                         (main, None, main))
        self.assertFalse(run_dir.exists())
        self.assertFalse((self.sandbox.state / "clones").exists())

    def test_given_a_quarantined_branch_when_a_session_is_reviewed_then_it_stays_and_no_new_one_comes_back(self):
        # Given a branch an earlier run left in the user repo's quarantine refs.
        session = session_id("session-quarantine")
        earlier = loop_branch(PLUGIN, 1)
        scratch = fixtures.create_clone(self.sandbox, PLUGIN)
        earlier_sha = fixtures.create_branch(self.sandbox, scratch, earlier, {"README.md": "earlier\n"})
        new_branch = loop_branch(PLUGIN, 2)
        commit = {"branch": new_branch, "files": {"NEW.md": "from the agent\n"}}
        note = {"session": session, "verdict": "changed", "tests": "passed", "findings": [
            {"same_as": seed_finding(self.sandbox), "cause": "A step was unclear", "source": "README.md",
             "target": str(self.repo), "branch": new_branch}]}

        # When
        result = self.review(session, STUB_CLAUDE_COMMIT=json.dumps(commit),
                             STUB_CLAUDE_NOTE=json.dumps({session: [note]}))

        # Then the agent's clone held no earlier run's branch.
        self.assertSucceeded(result)
        clone_refs = next(iter(self.sandbox.claude_runs()[0]["clones"].values()))["refs"]
        self.assertEqual([ref for ref, sha in clone_refs.items() if "auto-improve/" in ref or sha == earlier_sha], [])

        # And the agent's new branch, which it did commit, is nowhere in the user repo, and the run directory is gone.
        commits = [json.loads(line) for line in Path(str(self.sandbox.claude_record) + ".commits").read_text()
                   .splitlines()]
        self.assertEqual([commit["branch"] for commit in commits], [new_branch])
        self.assertNotIn(commits[0]["sha"], fixtures.local_refs(self.sandbox, self.repo))
        self.assertIsNone(fixtures.quarantine_sha(self.sandbox, PLUGIN, new_branch))
        self.assertEqual(fixtures.quarantine_sha(self.sandbox, PLUGIN, earlier), earlier_sha)
        self.assertIsNone(fixtures.branch_sha(self.sandbox, self.repo, new_branch))
        self.assertFalse(self.run_dir(session).exists())

    def test_given_a_repo_local_identity_when_reviewed_then_the_clone_carries_it(self):
        # Given a repo-local identity that differs from the global one.
        session = session_id("session-identity")
        for key, value in (("user.name", "Repo Person"), ("user.email", "repo-person@example.org")):
            fixtures.git(self.sandbox, self.repo, "config", key, value)

        # When
        result = self.review(session)

        # Then
        self.assertSucceeded(result)
        clone = next(iter(self.sandbox.claude_runs()[0]["clones"].values()))
        self.assertEqual([clone["user_name"], clone["user_email"]], ["Repo Person", "repo-person@example.org"])

    def test_given_a_repo_without_any_identity_when_a_session_is_reviewed_then_it_is_logged_and_left_out(self):
        # Given a second repo with no identity at all, beside the first one with a repo-local identity.
        session = session_id("session-anonymous")
        anonymous = fixtures.create_plugin_repo(self.sandbox, "anonymous-plugin")
        for key, value in (("user.name", "Repo Person"), ("user.email", "repo-person@example.org")):
            fixtures.git(self.sandbox, self.repo, "config", key, value)
        self.sandbox.write_git_identity(identity=False)
        self.sandbox.write_config([self.repo, anonymous], self.marketplace)

        # When
        result = self.review(session)

        # Then
        self.assertSucceeded(result)
        worker_log = self.sandbox.state / "logs" / "worker.log"
        self.assertTrue(worker_log.is_file(), "logs/worker.log was not written")
        self.assertIn("anonymous-plugin", worker_log.read_text(encoding="utf-8"))
        block = self.sandbox.claude_runs()[0]["input"]
        self.assertEqual([Path(repo).resolve() for repo in block["user_repos"]], [self.repo])
        self.assertEqual([Path(repo) for repo in block["repos"]], [self.run_dir(session) / "clones" / PLUGIN])
        skipped = json.loads((self.sandbox.state / "skipped.json").read_text(encoding="utf-8"))
        self.assertEqual([Path(repo).resolve() for repo in skipped["repos"]], [anonymous])


class OptInTests(LoopCommandTestCase):
    """Without config.toml every loop command changes nothing."""

    def test_given_no_config_and_a_ready_branch_when_a_session_starts_then_nothing_is_written_or_printed(self):
        # Given
        widget = fixtures.create_plugin_repo(self.sandbox)
        fixtures.create_branch(self.sandbox, widget, BRANCH, {"README.md": "changed\n"})
        payload = json.dumps({"session_id": "s", "source": "startup", "cwd": str(widget)})

        # When
        result = self.run_command(HOOK_START, stdin=payload, env=self.hook_env(), cwd=widget)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(result.stdout, "")
        self.assertFalse(self.sandbox.state.exists())

    def test_given_no_config_and_a_ready_branch_when_improve_runs_then_exit_is_2_and_nothing_changes(self):
        # Given
        widget = fixtures.create_plugin_repo(self.sandbox)
        fixtures.create_branch(self.sandbox, widget, BRANCH, manifests_and_guide("1.2.4"))
        refs_before = fixtures.local_refs(self.sandbox, widget)

        for arguments in ((), ("--json",), ("show", "1"), ("dismiss", "1"), ("ship",), ("review",)):
            with self.subTest(arguments=arguments):
                # When
                result = self.run_command(IMPROVE, arguments, cwd=widget)

                # Then
                self.assertRefusedWith(result, "improvement loop not configured; run install.py (see the guide)")
                self.assertFalse(self.sandbox.state.exists())
                self.assertEqual(self.sandbox.gh_calls(), [])
                self.assertEqual(fixtures.local_refs(self.sandbox, widget), refs_before)
                self.assertIsNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))


def manifests_with(version="1.2.4", **fields):
    """Both manifests at the given version, with fields added or replaced."""
    manifest = {"name": PLUGIN, "version": version, "description": "Example plugin", **fields}
    text = json.dumps(manifest, indent=2) + "\n"
    return {"plugin.json": text, ".claude-plugin/plugin.json": text}


def unusual_manifests(version, description="Example plugin"):
    """Manifests that json.dumps would reformat: 4-space indent, "version" first, a nested "version" later."""
    text = (
        "{\n"
        f'    "version": "{version}",\n'
        f'    "name": "{PLUGIN}",\n'
        f'    "description": "{description}",\n'
        '    "engines": {"claude": {"version": "9.9.9"}}\n'
        "}\n"
    )
    return {"plugin.json": text, ".claude-plugin/plugin.json": text}


def deny_settings(entries, filler=False):
    """A settings file whose deny list spans several lines, so removing an entry deletes no line holding "deny".

    With filler, unrelated keys make up most of the file, so git still sees a rename after the deny list changes.
    """
    document = {"permissions": {"deny": entries}}
    if filler:
        document["notes"] = [f"unchanged setting number {index}" for index in range(40)]
    return json.dumps(document, indent=2) + "\n"


def manifests_and_guide(version, nested_version=None, guide="# Widget\n\nFirst line, improved.\nSecond line.\n"):
    return {**fixtures.manifests(PLUGIN, version, nested_version), fixtures.GUIDE_PATH: guide}


class InstallTestCase(LoopCommandTestCase):
    def setUp(self):
        super().setUp()
        self.shim = self.sandbox.home / ".local" / "bin" / "improve"

    def create_installable_checkouts(self, sandbox=None, parent="work"):
        sandbox = sandbox or self.sandbox
        repo = fixtures.create_plugin_repo(sandbox, PLUGIN) if parent == "work" else None
        marketplace = fixtures.create_marketplace(
            sandbox, [fixtures.marketplace_entry(PLUGIN, f"https://github.com/{fixtures.OWNER}/{PLUGIN}.git")]
        )
        return repo, marketplace

    def install(self, repo, marketplace, sandbox=None, extra=("--yes",), path=None, stdin=None):
        sandbox = sandbox or self.sandbox
        arguments = ["--repos", str(repo), "--marketplace", str(marketplace), *extra]
        return self.run_command(INSTALL, arguments, sandbox=sandbox, env=sandbox.env(path=path), stdin=stdin)

    def assertNothingInstalled(self, sandbox=None):
        sandbox = sandbox or self.sandbox
        self.assertFalse((sandbox.state / "config.toml").exists())
        self.assertFalse((sandbox.state / "plugin_root").exists())
        self.assertFalse((sandbox.home / ".local" / "bin" / "improve").exists())

    def install_arguments(self, *extra):
        """Create installable checkouts and return the installer arguments that name them."""
        repo, marketplace = self.create_installable_checkouts()
        return ["--repos", str(repo), "--marketplace", str(marketplace), *extra]

    def installed_paths(self, state=None):
        """The six paths an install adds, in the order the installer lists them."""
        state = state or self.sandbox.state
        return [state, state / "config.toml", state / "plugin_root", state / "claude_dir", state / "python", self.shim]

    def user_files(self):
        """Every entry under HOME and XDG_STATE_HOME, where the loop writes."""
        return directory_entries(self.sandbox.home, self.sandbox.state_home)

    def assertRefused(self, result, before):
        """The installer exited 1 with one stderr line and left HOME and the state home as they were."""
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(len([line for line in result.stderr.splitlines() if line.strip()]), 1, result.stderr)
        self.assertEqual(self.user_files(), before)


class InstallPlatformTests(InstallTestCase):
    """The installer itself refuses a platform the loop doesn't support."""

    def platform_env(self, platform_name, missing_modules=(), path=None, **extra):
        return self.sandbox.env(path=path, PYTHONPATH=str(PLATFORM_FAKE), FAKE_PLATFORM=platform_name,
                                FAKE_MISSING_MODULES=",".join(missing_modules), **extra)

    def assertPlatformRefused(self, result, before):
        self.assertRefused(result, before)
        self.assertRegex(result.stderr, r"(?i)support")
        for supported in ("macOS", "Linux", "Windows", "WSL2"):
            self.assertIn(supported, result.stderr)

    def test_given_an_unsupported_platform_when_the_installer_runs_then_it_says_so_and_writes_nothing(self):
        install = self.install_arguments()
        requests = {"install": (install, "y\n"), "install --yes": ([*install, "--yes"], None),
                    "discover": (["--discover"], None)}
        platforms = {"win32": UNIX_ONLY_MODULES, "cygwin": (), "freebsd14": ()}
        for platform_name, missing_modules in platforms.items():
            for label, (arguments, stdin) in requests.items():
                with self.subTest(platform=platform_name, request=label):
                    # Given
                    before = self.user_files()

                    # When
                    result = self.run_command(INSTALL, arguments, stdin=stdin,
                                              env=self.platform_env(platform_name, missing_modules))

                    # Then
                    self.assertPlatformRefused(result, before)

    def test_given_an_unsupported_platform_when_uninstalling_then_it_says_so_and_removes_nothing(self):
        # Given
        self.assertSucceeded(self.run_command(INSTALL, self.install_arguments("--yes")))
        for arguments in (["--uninstall"], ["--uninstall", "--purge"]):
            with self.subTest(arguments=arguments):
                before = self.user_files()

                # When
                result = self.run_command(INSTALL, arguments, env=self.platform_env("win32", UNIX_ONLY_MODULES))

                # Then
                self.assertPlatformRefused(result, before)

    def test_given_an_unsupported_platform_and_an_old_python_when_installing_then_only_the_platform_is_reported(self):
        # Given an interpreter that also lacks tomllib, as Python 3.10 does.
        arguments = self.install_arguments("--yes")
        before = self.user_files()
        env = self.platform_env("win32", (*UNIX_ONLY_MODULES, "tomllib"), FAKE_PYTHON_VERSION="3.10")

        # When
        result = self.run_command(INSTALL, arguments, env=env)

        # Then
        self.assertPlatformRefused(result, before)
        self.assertNotIn("3.11", result.stdout + result.stderr)

    def test_given_an_unsupported_platform_without_the_tools_when_installing_then_the_platform_is_reported(self):
        # Given
        arguments = self.install_arguments("--yes")
        no_tools = self.sandbox.root / "empty-bin"
        no_tools.mkdir()
        before = self.user_files()

        # When
        result = self.run_command(INSTALL, arguments,
                                  env=self.platform_env("win32", UNIX_ONLY_MODULES, path=str(no_tools)))

        # Then
        self.assertPlatformRefused(result, before)

    def test_given_a_supported_platform_when_installing_then_the_loop_is_installed(self):
        arguments = self.install_arguments("--yes")
        for platform_name in ("linux", "darwin"):
            with self.subTest(platform=platform_name):
                # Given
                self.assertNothingInstalled()

                # When
                result = self.run_command(INSTALL, arguments, env=self.platform_env(platform_name))

                # Then
                self.assertSucceeded(result)
                self.assertTrue((self.sandbox.state / "config.toml").is_file())
                self.assertSucceeded(self.run_command(INSTALL, ["--uninstall", "--purge"]))


class InstallConsentTests(InstallTestCase):
    """What the installer shows the user before it writes, and what each answer does."""

    def consent_text(self, result):
        """Everything printed before the question."""
        self.assertIn(CONSENT_QUESTION, result.stdout)
        return result.stdout.split(CONSENT_QUESTION)[0]

    def test_given_an_install_when_it_asks_then_every_path_it_adds_is_listed_with_a_purpose(self):
        # Given
        arguments = self.install_arguments()

        # When
        result = self.run_command(INSTALL, arguments, stdin="n\n")

        # Then
        lines = self.consent_text(result).splitlines()
        for path in self.installed_paths():
            with self.subTest(path=path.name):
                index = next((number for number, line in enumerate(lines) if names_path(line, path)), None)
                self.assertIsNotNone(index, f"{path} is not listed in:\n{result.stdout}")
                # The next line is the purpose, which may itself hold a path, unless it is the next listed path.
                following = [line for line in lines[index + 1:index + 2]
                             if not line.strip().startswith(str(self.sandbox.root))]
                description = " ".join([lines[index].replace(str(path), ""), *following])
                self.assertRegex(description, r"[A-Za-z]{3}", f"{path} is listed without a purpose")

    def test_given_an_install_when_it_asks_then_it_says_when_reviews_run_and_what_they_spend(self):
        # Given
        arguments = self.install_arguments()

        # When
        result = self.run_command(INSTALL, arguments, stdin="n\n")

        # Then
        self.assertIn(CONSENT_SENTENCES, " ".join(self.consent_text(result).split()))

    def test_given_an_install_when_it_asks_then_the_repos_and_marketplace_are_still_listed(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()

        # When
        result = self.install(repo, marketplace, extra=(), stdin="n\n")

        # Then
        text = self.consent_text(result)
        self.assertIn(str(repo), text)
        self.assertIn(str(marketplace), text)

    def test_given_any_answer_but_y_when_installing_then_nothing_is_written_and_exit_is_1(self):
        arguments = self.install_arguments()
        for answer in ("n\n", "\n", "yes\n", "Y\n", "no\ny\n", ""):
            with self.subTest(answer=answer or "end of input"):
                # Given
                before = self.user_files()

                # When
                result = self.run_command(INSTALL, arguments, stdin=answer)

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.user_files(), before)

    def test_given_the_yes_flag_when_installing_then_the_same_list_is_printed_without_the_question(self):
        # Given the list a declined install showed.
        arguments = self.install_arguments()
        listed = self.consent_text(self.run_command(INSTALL, arguments, stdin="n\n")).strip()

        # When
        result = self.run_command(INSTALL, [*arguments, "--yes"])

        # Then
        self.assertSucceeded(result)
        self.assertIn(listed, result.stdout)
        self.assertNotIn(CONSENT_QUESTION, result.stdout)
        self.assertTrue((self.sandbox.state / "config.toml").is_file())

    def test_given_the_help_flag_when_run_then_yes_is_described_as_printing_the_list_without_asking(self):
        # When
        result = self.run_command(INSTALL, ["--help"])

        # Then
        self.assertSucceeded(result)
        described = re.search(r"(?ms)^\s+--yes\b.*?(?=^\s+--|\Z)", result.stdout)
        self.assertIsNotNone(described, result.stdout)
        self.assertRegex(described.group(0), r"(?i)\b(print|show|list|display)")
        self.assertRegex(described.group(0), r"(?i)\b(question|ask|confirm|prompt)")

    def test_given_a_finished_install_when_it_reports_then_the_commands_to_try_follow_the_list(self):
        # Given
        arguments = self.install_arguments()
        listed = self.consent_text(self.run_command(INSTALL, arguments, stdin="n\n")).strip()

        # When
        result = self.run_command(INSTALL, [*arguments, "--yes"])

        # Then
        self.assertSucceeded(result)
        report = result.stdout.replace(listed, "")
        for command in (r"improve(?!\s+(ship|--help)\b)(?![\w/-]|\.\w)", r"improve --help\b", r"improve ship\b"):
            with self.subTest(command=command):
                self.assertRegex(report, r"(?<![\w/.-])" + command)


class InstallCodexTests(InstallTestCase):
    """The loop is for Claude Code only, so the installer refuses inside a Codex session."""

    def assertCodexRefused(self, result, before):
        self.assertRefused(result, before)
        self.assertIn("Claude Code", result.stderr)
        self.assertRegex(result.stderr, r"(?i)\bonly\b")

    def test_given_a_codex_session_when_installing_or_discovering_then_it_refuses_and_writes_nothing(self):
        install = self.install_arguments()
        no_tools = self.sandbox.root / "empty-bin"
        no_tools.mkdir()
        cases = {
            "install": (install, "y\n", None),
            "install --yes": ([*install, "--yes"], None, None),
            "discover": (["--discover", "--search", str(self.sandbox.root / "work")], None, None),
            "install --yes without the tools": ([*install, "--yes"], None, str(no_tools)),
        }
        for label, (arguments, stdin, path) in cases.items():
            with self.subTest(request=label):
                # Given
                before = self.user_files()

                # When
                result = self.run_command(INSTALL, arguments, stdin=stdin,
                                          env=self.sandbox.env(path=path, CODEX_THREAD_ID="thread-1"))

                # Then
                self.assertCodexRefused(result, before)

    def test_given_claude_code_or_an_empty_codex_id_when_installing_then_the_loop_is_installed(self):
        arguments = self.install_arguments("--yes")
        environments = {"Claude Code started from Codex": {"CODEX_THREAD_ID": "thread-1", "CLAUDECODE": "1"},
                        "empty CODEX_THREAD_ID": {"CODEX_THREAD_ID": ""}}
        for label, variables in environments.items():
            with self.subTest(environment=label):
                # Given
                self.assertNothingInstalled()
                env = self.sandbox.env(**variables)

                # When
                discovered = self.run_command(INSTALL, ["--discover"], env=env)
                installed = self.run_command(INSTALL, arguments, env=env)

                # Then
                self.assertSucceeded(discovered)
                self.assertSucceeded(installed)
                self.assertTrue((self.sandbox.state / "config.toml").is_file())
                self.assertSucceeded(self.run_command(INSTALL, ["--uninstall", "--purge"]))

    def test_given_a_codex_session_when_asking_for_help_then_it_is_printed(self):
        # When
        result = self.run_command(INSTALL, ["--help"], env=self.sandbox.env(CODEX_THREAD_ID="thread-1"))

        # Then
        self.assertSucceeded(result)
        self.assertIn("--uninstall", result.stdout)

    def test_given_a_codex_session_when_uninstalling_then_the_loop_is_removed(self):
        # Given
        self.assertSucceeded(self.run_command(INSTALL, self.install_arguments("--yes")))

        # When
        result = self.run_command(INSTALL, ["--uninstall"], env=self.sandbox.env(CODEX_THREAD_ID="thread-1"))

        # Then
        self.assertSucceeded(result)
        self.assertNothingInstalled()


class InstallTests(InstallTestCase):
    def test_given_an_interpreter_older_than_3_11_when_installing_then_it_says_so_and_writes_nothing(self):
        # Given an interpreter that reports Python 3.10.
        repo, marketplace = self.create_installable_checkouts()
        trap = Path(__file__).resolve().parent / "loop_acceptance_support" / "import_trap"
        arguments = ["--repos", str(repo), "--marketplace", str(marketplace), "--yes"]

        # When
        result = self.run_command(INSTALL, arguments,
                                  env=self.sandbox.env(PYTHONPATH=str(trap), FAKE_PYTHON_VERSION="3.10",
                                                       IMPORT_TRAP_LOG=str(self.sandbox.root / "imports.log")))

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("improvement loop needs Python 3.11+", result.stdout + result.stderr)
        self.assertNothingInstalled()
        self.assertFalse((self.sandbox.state / "python").exists())

    def test_given_linux_without_bwrap_and_socat_when_installing_then_both_are_named_and_nothing_is_written(self):
        # Given a Linux host (simulated) whose PATH has neither sandbox tool.
        repo, marketplace = self.create_installable_checkouts()
        arguments = ["--repos", str(repo), "--marketplace", str(marketplace), "--yes"]
        tools = self.sandbox.install_tools(directory=self.sandbox.root / "bin-without-sandbox-tools")
        for tool in ("bwrap", "socat"):
            (tools / tool).unlink()

        # When
        result = self.run_command(INSTALL, arguments, env=self.sandbox.env(
            path=str(tools), PYTHONPATH=str(PLATFORM_FAKE), FAKE_PLATFORM="linux"))

        # Then
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        for tool in ("bwrap", "socat"):
            self.assertIn(tool, result.stdout + result.stderr)
        self.assertNothingInstalled()

    def test_given_state_under_tmpdir_without_permission_when_installing_then_the_path_is_named_and_nothing_written(
            self):
        # Given the sandbox state, which lives under $TMPDIR, without the test-only permission.
        repo, marketplace = self.create_installable_checkouts()
        env = self.sandbox.env()
        del env["IMPROVEMENT_LOOP_ALLOW_TEMP_STATE"]
        arguments = ["--repos", str(repo), "--marketplace", str(marketplace), "--yes"]

        # When
        result = self.run_command(INSTALL, arguments, env=env)

        # Then
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(str(self.sandbox.state), result.stdout + result.stderr)
        self.assertNothingInstalled()

    def test_given_linux_with_a_bwrap_that_fails_its_check_when_installing_then_it_refuses(self):
        # Given bwrap and socat on PATH, but a bwrap that can't actually build a sandbox.
        repo, marketplace = self.create_installable_checkouts()
        arguments = ["--repos", str(repo), "--marketplace", str(marketplace), "--yes"]

        # When
        result = self.run_command(INSTALL, arguments, env=self.sandbox.env(
            PYTHONPATH=str(PLATFORM_FAKE), FAKE_PLATFORM="linux", STUB_SANDBOX_FAIL="1"))

        # Then
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("bwrap", result.stdout + result.stderr)
        self.assertNothingInstalled()
        self.assertTrue([call for call in self.sandbox.sandbox_calls() if call["tool"] == "bwrap"],
                        "install never ran bwrap to check it")

    def test_given_two_repos_with_the_same_directory_name_when_installing_then_it_refuses(self):
        # Given a second checkout of the same plugin, in another parent directory but under the same name.
        repo, marketplace = self.create_installable_checkouts()
        twin = self.sandbox.root / "elsewhere" / PLUGIN
        twin.parent.mkdir()
        fixtures.git(self.sandbox, self.sandbox.root, "clone", "-q", fixtures.ssh_url(PLUGIN), str(twin))
        arguments = ["--repos", str(repo), str(twin), "--marketplace", str(marketplace), "--yes"]

        # When
        result = self.run_command(INSTALL, arguments)

        # Then
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(PLUGIN, result.stdout + result.stderr)
        self.assertNothingInstalled()

    def test_given_valid_checkouts_when_installed_then_config_plugin_root_and_shim_are_written(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()

        # When
        result = self.install(repo, marketplace)

        # Then
        self.assertSucceeded(result)
        config = tomllib.loads((self.sandbox.state / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual([Path(path).resolve() for path in config["repos"]], [repo])
        self.assertEqual(Path(config["marketplace"]).resolve(), marketplace)
        plugin_root = (self.sandbox.state / "plugin_root").read_text(encoding="utf-8").strip()
        self.assertEqual(Path(plugin_root).resolve(), PLUGIN_ROOT)
        self.assertEqual(self.shim.stat().st_mode & 0o777, 0o755)
        text = self.shim.read_text(encoding="utf-8")
        self.assertEqual(text.splitlines()[0], "#!/bin/sh")
        state = self.sandbox.state
        self.assertIn(f"{state}/python", text)
        self.assertIn(f"{state}/plugin_root", text)
        self.assertEqual(Path((state / "python").read_text(encoding="utf-8").strip()), Path(sys.executable))
        # The launcher runs the improve.py of the folder plugin_root names, with the arguments as given.
        named = self.sandbox.root / "named plugin"
        (named / "loop").mkdir(parents=True)
        (named / "loop" / "improve.py").write_text("import json, sys\nprint(json.dumps(sys.argv))\n", encoding="utf-8")
        (state / "plugin_root").write_text(f"{named}\n", encoding="utf-8")
        launched = run([str(self.shim), "show", "two words"], env=self.sandbox.env(), cwd=self.sandbox.root)
        self.assertSucceeded(launched)
        self.assertEqual(json.loads(launched.stdout), [f"{named}/loop/improve.py", "show", "two words"])

    def test_given_a_private_git_identity_in_a_repo_when_installing_then_nothing_is_written_or_echoed(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()
        private_email = "dev@" + "".join(["ve", "eva"]) + "-corp.example"
        fixtures.git(self.sandbox, repo, "config", "user.email", private_email)

        # When
        result = self.install(repo, marketplace)

        # Then
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, output)
        self.assertNothingInstalled()
        self.assertIn(str(repo), output)
        self.assertIn("user.email", output)
        self.assertNotIn(private_email, output)

    def test_given_no_state_directory_when_installed_then_it_and_its_subdirectories_are_private(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()

        # When
        result = self.install(repo, marketplace)

        # Then
        self.assertSucceeded(result)
        directories = [self.sandbox.state, *(path for path in self.sandbox.state.rglob("*") if path.is_dir())]
        self.assertEqual({str(path): path.stat().st_mode & 0o777 for path in directories},
                         {str(path): 0o700 for path in directories})

    def test_given_an_installed_loop_when_the_shim_runs_then_improve_lists_without_error(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()
        self.assertSucceeded(self.install(repo, marketplace))

        # When
        result = run([str(self.shim)], env=self.sandbox.env(), cwd=self.sandbox.root)

        # Then
        self.assertSucceeded(result)

    def test_given_an_existing_install_when_installed_again_then_no_file_changes_and_unchanged_is_reported(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()
        self.assertSucceeded(self.install(repo, marketplace))
        state_before = self.sandbox.snapshot(self.sandbox.state)
        shim_before = self.shim.read_bytes()

        # When
        result = self.install(repo, marketplace)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.sandbox.snapshot(self.sandbox.state), state_before)
        self.assertEqual(self.shim.read_bytes(), shim_before)
        self.assertIn("unchanged", (result.stdout + result.stderr).lower())

    def test_given_no_yes_flag_and_a_declining_answer_when_installing_then_nothing_is_written(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()

        # When
        result = self.install(repo, marketplace, extra=(), stdin="n\n")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Proceed? [y/N]", result.stdout)
        self.assertNothingInstalled()

    def test_given_no_yes_flag_and_a_y_answer_when_installing_then_the_loop_is_installed(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()

        # When
        result = self.install(repo, marketplace, extra=(), stdin="y\n")

        # Then
        self.assertSucceeded(result)
        self.assertIn("Proceed? [y/N]", result.stdout)
        self.assertTrue((self.sandbox.state / "config.toml").is_file())
        self.assertTrue(self.shim.is_file())

    def test_given_a_path_that_is_no_repo_and_no_folder_when_installing_then_nothing_is_written(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()
        missing, file = self.sandbox.root / "work" / "missing", self.sandbox.root / "work" / "notes.txt"
        file.write_text("Notes.\n", encoding="utf-8")
        inside = repo / "inside"
        inside.mkdir()

        # K2 of Release 4.3 gives the lines.
        for bad, line in ((missing, f"{missing} isn't a folder"), (file, f"{file} isn't a folder"),
                          (inside, f"{inside} is inside the repository {repo}; add that instead")):
            with self.subTest(path=bad.name):
                # When
                result = self.install(bad, marketplace)

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(f"{line}\n", result.stderr)
                self.assertNothingInstalled()

    def test_given_missing_tools_when_installing_then_each_is_named_and_nothing_is_written(self):
        repo, marketplace = self.create_installable_checkouts()
        cases = (("git",), ("jq",), ("claude",), ("jq", "claude"))
        for missing in cases:
            with self.subTest(missing=missing):
                # Given
                tools = [tool for tool in ("git", "gh", "jq", "claude", "python3") if tool not in missing]
                partial = self.sandbox.install_tools(tools, self.sandbox.root / ("bin-without-" + "-".join(missing)))

                # When
                result = self.install(repo, marketplace, path=str(partial))

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                for tool in missing:
                    self.assertRegex(result.stdout + result.stderr, rf"\b{tool}\b")
                self.assertNothingInstalled()

    def test_given_a_gh_without_a_login_when_installing_then_the_loop_is_installed_without_naming_gh(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()
        arguments = ["--repos", str(repo), "--marketplace", str(marketplace), "--yes"]

        # When
        result = self.run_command(INSTALL, arguments, env=self.sandbox.env(STUB_GH_LOGIN="none"))

        # Then
        self.assertSucceeded(result)
        self.assertNotRegex(result.stdout + result.stderr, r"\bgh\b")
        self.assertTrue((self.sandbox.state / "config.toml").is_file())
        self.assertTrue(self.shim.is_file())

    def test_given_the_shim_directory_on_or_off_path_when_installing_then_only_the_off_path_run_warns(self):
        # Given
        warned_sandbox = self.sandbox
        quiet_sandbox = self.new_sandbox()
        warned_checkouts = self.create_installable_checkouts(warned_sandbox)
        quiet_checkouts = self.create_installable_checkouts(quiet_sandbox)
        quiet_path = os.pathsep.join([str(quiet_sandbox.bin), str(quiet_sandbox.home / ".local" / "bin")])

        # When
        warned = self.install(*warned_checkouts, sandbox=warned_sandbox)
        quiet = self.install(*quiet_checkouts, sandbox=quiet_sandbox, path=quiet_path)

        # Then
        self.assertSucceeded(warned)
        self.assertSucceeded(quiet)
        self.assertIn("PATH", warned.stdout + warned.stderr)
        self.assertNotIn("PATH", quiet.stdout + quiet.stderr)

    def test_given_xdg_state_home_is_empty_when_installing_then_state_goes_under_home(self):
        # Given
        repo, marketplace = self.create_installable_checkouts()
        arguments = ["--repos", str(repo), "--marketplace", str(marketplace), "--yes"]

        # When
        result = self.run_command(INSTALL, arguments, env=self.sandbox.env(XDG_STATE_HOME=""))

        # Then
        self.assertSucceeded(result)
        home_state = self.sandbox.home / ".local" / "state" / "improvement-loop"
        self.assertTrue((home_state / "config.toml").is_file())
        self.assertIn(f"{home_state}/plugin_root", self.shim.read_text(encoding="utf-8"))
        self.assertFalse(self.sandbox.state.exists())


# What the installer lists, but for what it says the state directory holds, which the design doesn't fix.
CONSENT_FILES = """\
  {state}/config.toml
      the repos and marketplace the loop may change
  {state}/plugin_root
      where this plugin is installed, so the `improve` command finds it
  {state}/claude_dir
      where Claude Code keeps your sessions: {claude_directory}
  {state}/python
      the Python that runs the loop
  {shim}
      the `improve` command
"""
CONSENT_REPOS = """
Repos the loop may change:
{repos}
Marketplace: {marketplace}

"""
CONSENT_SENTENCES = (
    "If you install the timer, every 15 minutes it starts a background Claude session to review each Claude Code "
    "session you have left for two hours whose repos got commits, at most 2 each time and 10 a day. Without the "
    "timer, reviews run only when you run improve review. Reviews use your tokens. Nothing is pushed until you run "
    "improve ship."
)


class InstallMergeTests(InstallTestCase):
    """Running the installer over an existing config.toml adds to it and keeps what is there."""

    INSTALLED_AT = "2026-01-02T03:04:05+00:00"

    def setUp(self):
        super().setUp()
        self.repo, self.marketplace = self.create_installable_checkouts()
        self.config_file = self.sandbox.state / "config.toml"

    def write_config_text(self, *lines):
        self.sandbox.state.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def write_custom_config(self):
        """A config the user edited: a model, and a repo with its own ship setting and hold window."""
        self.write_config_text(
            'model = "claude-test-model"', f'installed_at = "{self.INSTALLED_AT}"', "future = 3",
            f"repos = [{json.dumps(str(self.repo))}]", f"marketplace = {json.dumps(str(self.marketplace))}", "",
            f"[repo.{json.dumps(str(self.repo))}]", f'key = "{PLUGIN}"', 'ship = "merge"',
            'hold = ["Mon-Fri 09:00-18:00 America/Los_Angeles"]')
        return self.config()

    def config(self):
        return tomllib.loads(self.config_file.read_text(encoding="utf-8"))

    def user_files_without_lock(self):
        files = self.user_files()
        files.pop(str(self.sandbox.state / "state.lock"), None)
        return files

    def assertConsentLists(self, result, *repos):
        values = {"state": self.sandbox.state, "shim": self.shim, "marketplace": self.marketplace,
                  "claude_directory": self.sandbox.home / ".claude", "repos": "\n".join(f"  {repo}" for repo in repos)}
        opening, files, rest = result.stdout.partition(CONSENT_FILES.format(**values))
        self.assertTrue(files, result.stdout)
        self.assertRegex(opening, rf"\AThe installer will add:\n  {re.escape(str(self.sandbox.state))}\n      \S.*\n\Z")
        self.assertNotIn("queue", opening)
        turned_on, listed, _ = rest.partition(CONSENT_REPOS.format(**values))
        self.assertTrue(listed, result.stdout)
        self.assertIn(CONSENT_SENTENCES, " ".join(turned_on.split()))

    def test_given_a_first_install_when_installed_then_the_repo_gets_its_key_and_the_prepare_setting(self):
        # When
        result = self.install(self.repo, self.marketplace)

        # Then
        self.assertSucceeded(result)
        self.assertConsentLists(result, self.repo)
        table = self.config().get("repo", {}).get(str(self.repo), {})
        self.assertEqual((table.get("key"), table.get("ship")), (PLUGIN, "prepare"))

    def test_given_an_edited_config_when_installed_again_then_the_new_repo_is_added_and_the_rest_is_kept(self):
        # Given
        before = self.write_custom_config()
        other = fixtures.create_plugin_repo(self.sandbox, "other-plugin")

        # When
        result = self.install(other, self.marketplace)

        # Then
        self.assertSucceeded(result)
        after = self.config()
        added = after.get("repo", {}).pop(str(other), {})
        self.assertEqual((added.get("key"), added.get("ship")), ("other-plugin", "prepare"))
        self.assertEqual(after, {**before, "repos": [str(self.repo), str(other)]})
        self.assertConsentLists(result, self.repo, other)

    def test_given_a_configured_repo_when_it_is_named_again_then_the_config_is_unchanged(self):
        # Given
        before = self.write_custom_config()

        # When
        result = self.install(self.repo, self.marketplace)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.config(), before)
        self.assertConsentLists(result, self.repo)

    def test_given_another_marketplace_when_installed_again_then_only_the_marketplace_changes(self):
        # Given
        before = self.write_custom_config()
        moved = self.sandbox.root / "elsewhere" / fixtures.MARKETPLACE_NAME
        moved.parent.mkdir()
        fixtures.git(self.sandbox, self.sandbox.root, "clone", "-q", fixtures.ssh_url(fixtures.MARKETPLACE_NAME),
                     str(moved))

        # When
        result = self.install(self.repo, moved)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.config(), {**before, "marketplace": str(moved)})

    def test_given_a_repo_named_like_a_configured_one_when_installing_then_it_refuses_and_writes_nothing(self):
        # Given another checkout under the same directory name.
        self.write_custom_config()
        twin = self.sandbox.root / "elsewhere" / PLUGIN
        twin.parent.mkdir()
        fixtures.git(self.sandbox, self.sandbox.root, "clone", "-q", fixtures.ssh_url(PLUGIN), str(twin))
        before = self.user_files_without_lock()

        # When
        result = self.install(twin, self.marketplace)

        # Then
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(PLUGIN, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.user_files_without_lock(), before)

    def test_given_a_config_it_cannot_keep_when_installing_then_it_refuses_and_leaves_every_file(self):
        repos = f"repos = [{json.dumps(str(self.repo))}]"
        cases = {"unparseable": ("repos = [", "config.toml"),
                 "a float": (f"limit = 1.5\n{repos}", "config.toml has a value improve can't rewrite: limit"),
                 "a table": (f'{repos}\n[other]\nname = "x"', "config.toml has a value improve can't rewrite: other")}
        for label, (text, message) in cases.items():
            with self.subTest(config=label):
                # Given
                self.write_config_text("# my notes", text)
                before = self.user_files_without_lock()

                # When
                result = self.install(self.repo, self.marketplace)

                # Then
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.user_files_without_lock(), before)

    def test_given_paths_with_quotes_backslashes_and_accents_when_installed_then_they_round_trip(self):
        # Given
        parent = 'we"ird \\ dír 日本'
        repo = fixtures.create_checkout(self.sandbox, "odd-plugin", fixtures.manifests("odd-plugin", "1.0.0"), parent)
        self.assertSucceeded(self.install(repo, self.marketplace))

        # When a second install and a listing rewrite the file.
        again = self.install(self.repo, self.marketplace)
        listed = self.run_command(IMPROVE)

        # Then
        self.assertSucceeded(again)
        self.assertSucceeded(listed)
        config = self.config()
        self.assertEqual(config["repos"], [str(repo), str(self.repo)])
        self.assertEqual(set(config.get("repo", {})), {str(repo), str(self.repo)})


class ConfigWriterConcurrencyTests(InstallTestCase):
    """Every config.toml writer loads the file under the state lock, so no concurrent change is lost."""

    def setUp(self):
        super().setUp()
        self.repo, self.marketplace = self.create_installable_checkouts()
        self.sandbox.write_config([self.repo], self.marketplace)
        self.config_file = self.sandbox.state / "config.toml"

    def start(self, relative, *arguments):
        """Start a command with unbuffered output in a file, killed at the end of the test if it still runs."""
        output = tempfile.NamedTemporaryFile(dir=self.sandbox.root, suffix=".out", delete=False)
        self.addCleanup(output.close)
        process = subprocess.Popen([sys.executable, str(PLUGIN_ROOT / relative), *arguments], cwd=self.sandbox.root,
                                   env=self.sandbox.env(PYTHONUNBUFFERED="1"), stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=subprocess.STDOUT)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process, Path(output.name)

    def install_command(self, repo):
        return INSTALL, "--repos", str(repo), "--marketplace", str(self.marketplace), "--yes"

    def assertFinished(self, *started):
        for process, output in started:
            self.assertEqual(process.wait(timeout=30), 0, output.read_text(encoding="utf-8"))

    def test_given_a_change_made_while_a_writer_waits_for_the_lock_when_it_writes_then_the_change_is_kept(self):
        other = fixtures.create_plugin_repo(self.sandbox, "other-plugin")
        # The installer adds the other repo's table, and the migration adds the configured repo's.
        writers = {"installer": (self.install_command(other), other), "improve": ((IMPROVE,), self.repo)}
        for label, (command, written) in writers.items():
            with self.subTest(writer=label):
                # Given another writer holds the state lock while this one starts.
                self.sandbox.write_config([self.repo], self.marketplace)
                with open(self.sandbox.state / "state.lock", "a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    started = self.start(*command)
                    # The installer lists the repos before it needs the lock. A writer that prints nothing first
                    # gives no signal, so the wait is bounded and the change below is made either way.
                    wait_until(lambda: "Marketplace:" in started[1].read_text(encoding="utf-8"), 1.0)

                    # When the other writer changes the file and lets go.
                    self.sandbox.write_config([self.repo], self.marketplace, model="claude-test-model")

                # Then
                self.assertFinished(started)
                config = tomllib.loads(self.config_file.read_text(encoding="utf-8"))
                self.assertEqual(config.get("model"), "claude-test-model")
                self.assertIn(str(written), config.get("repo", {}), "the writer didn't write")

    def test_given_installers_and_listings_at_once_when_they_finish_then_every_repo_is_configured(self):
        # Given
        added = [fixtures.create_plugin_repo(self.sandbox, f"plugin-{number}") for number in range(4)]

        # When
        started = [self.start(*self.install_command(repo)) for repo in added]
        started += [self.start(IMPROVE) for _ in range(3)]

        # Then
        self.assertFinished(*started)
        self.assertSucceeded(self.run_command(IMPROVE))
        config = tomllib.loads(self.config_file.read_text(encoding="utf-8"))
        expected = sorted(map(str, [self.repo, *added]))
        self.assertEqual(sorted(config["repos"]), expected)
        self.assertEqual({path: table.get("ship") for path, table in config.get("repo", {}).items()},
                         {path: "prepare" for path in expected})


class InstallUninstallTests(InstallTestCase):
    def install_and_add_history(self):
        repo, marketplace = self.create_installable_checkouts()
        self.assertSucceeded(self.install(repo, marketplace))
        (self.sandbox.state / "notes.jsonl").write_text('{"session": "s"}\n', encoding="utf-8")
        (self.sandbox.state / "logs").mkdir(exist_ok=True)
        (self.sandbox.state / "logs" / "s.log").write_text("log\n", encoding="utf-8")
        write_state(self.sandbox, item_document(1))

    def test_given_an_install_when_uninstalled_without_tools_then_history_is_kept(self):
        # Given
        self.install_and_add_history()
        no_tools = self.sandbox.root / "empty-bin"
        no_tools.mkdir()

        # When
        result = self.run_command(INSTALL, ["--uninstall"], env=self.sandbox.env(path=str(no_tools)))

        # Then
        self.assertSucceeded(result)
        self.assertNothingInstalled()
        self.assertFalse((self.sandbox.state / "claude_dir").exists(), "claude_dir was left")
        self.assertTrue((self.sandbox.state / "notes.jsonl").is_file())
        self.assertTrue((self.sandbox.state / "logs" / "s.log").is_file())
        self.assertEqual(self.stored_items(), {1: item_document(1)})

    def test_given_an_install_when_uninstalled_with_purge_then_the_state_directory_is_removed(self):
        # Given
        self.install_and_add_history()

        # When
        result = self.run_command(INSTALL, ["--uninstall", "--purge"])

        # Then
        self.assertSucceeded(result)
        self.assertFalse(self.sandbox.state.exists())
        self.assertFalse(self.shim.exists())


class InstallDiscoveryTests(InstallTestCase):
    def build_search_directory(self):
        sandbox = self.sandbox
        url = f"https://github.com/{fixtures.OWNER}"
        entries = [
            fixtures.marketplace_entry(PLUGIN, f"{url}/{PLUGIN}"),
            fixtures.marketplace_entry("deep-plugin", f"{url}/deep-plugin.git"),
        ]
        marketplace = fixtures.create_marketplace(sandbox, entries, parent="search")
        widget = fixtures.create_checkout(sandbox, PLUGIN, fixtures.manifests(PLUGIN, "1.0.0"), parent="search")
        fixtures.create_checkout(sandbox, "lonely-plugin", fixtures.manifests("lonely", "1.0.0"), parent="search")
        fixtures.create_checkout(sandbox, "deep-plugin", fixtures.manifests("deep", "1.0.0"), parent="search/group")
        (sandbox.root / "search" / "not-a-repo").mkdir()
        return sandbox.root / "search", marketplace, widget

    def assertDiscovered(self, result, marketplace, repos):
        self.assertSucceeded(result)
        found = json.loads(result.stdout)
        self.assertEqual(Path(found["marketplace"]).resolve(), marketplace)
        self.assertEqual(sorted(Path(repo).resolve() for repo in found["repos"]), sorted(repos))

    def test_given_a_search_directory_when_discovering_then_marketplace_and_matching_repos_are_printed(self):
        # Given
        search, marketplace, widget = self.build_search_directory()

        # When
        result = self.run_command(INSTALL, ["--discover", "--search", str(search)])

        # Then
        self.assertDiscovered(result, marketplace, [widget])
        self.assertFalse(self.sandbox.state.exists())
        self.assertFalse(self.shim.exists())

    def test_given_a_checkout_git_cannot_read_when_searched_then_it_is_skipped_and_only_naming_it_is_refused(self):
        # Given a worktree whose repository is gone, and a checkout whose configuration doesn't parse.
        search, marketplace, widget = self.build_search_directory()
        worktree, damaged = search / "a-worktree", search / "damaged"
        worktree.mkdir()
        (worktree / ".git").write_text(f"gitdir: {self.sandbox.root / 'gone' / '.git'}\n", encoding="utf-8")
        shutil.copytree(widget, damaged)
        (damaged / ".git" / "config").write_text("[remote\n", encoding="utf-8")

        # When / Then
        with self.subTest("discover"):
            self.assertDiscovered(self.run_command(INSTALL, ["--discover", "--search", str(search)]), marketplace,
                                  [widget])
        for path in (worktree, damaged):
            with self.subTest(named=path.name):
                named = self.run_command(INSTALL, ["--repos", str(path), "--marketplace", str(marketplace), "--yes"])
                self.assertEqual(named.returncode, 1, named.stdout + named.stderr)
                self.assertIn(str(path), named.stderr)
                self.assertFalse((self.sandbox.state / "config.toml").exists())
        with self.subTest("install what is found"):
            self.assertSucceeded(self.run_command(INSTALL, ["--search", str(search), "--yes"]))
            config = tomllib.loads((self.sandbox.state / "config.toml").read_text(encoding="utf-8"))
            self.assertEqual(config["repos"], [str(widget)])

    def test_given_no_search_flag_when_discovering_then_the_current_directory_is_searched(self):
        # Given
        search, marketplace, widget = self.build_search_directory()

        # When
        result = self.run_command(INSTALL, ["--discover"], cwd=search)

        # Then
        self.assertDiscovered(result, marketplace, [widget])
        self.assertFalse(self.sandbox.state.exists())

    def test_given_each_state_location_when_discovering_then_installs_lists_the_six_paths_in_order(self):
        search, _, _ = self.build_search_directory()
        empty = self.sandbox.root / "nothing-here"
        empty.mkdir()
        home_state = self.sandbox.home / ".local" / "state" / "improvement-loop"
        unset = self.sandbox.env()
        del unset["XDG_STATE_HOME"]
        cases = {
            "XDG_STATE_HOME set": (search, self.sandbox.env(), self.sandbox.state),
            "XDG_STATE_HOME empty": (search, self.sandbox.env(XDG_STATE_HOME=""), home_state),
            "XDG_STATE_HOME unset": (search, unset, home_state),
            "no checkouts found": (empty, self.sandbox.env(), self.sandbox.state),
        }
        for label, (directory, env, state) in cases.items():
            with self.subTest(case=label):
                # Given
                before = self.user_files()

                # When
                result = self.run_command(INSTALL, ["--discover", "--search", str(directory)], env=env)

                # Then
                self.assertSucceeded(result)
                found = json.loads(result.stdout)
                self.assertLessEqual({"marketplace", "repos"}, set(found))
                installs = found.get("installs", [])
                listed = [entry.get("path") for entry in installs]
                paths = [str(path) for path in self.installed_paths(state)]
                self.assertEqual(listed, paths)
                for entry in installs:
                    self.assertIsInstance(entry.get("purpose"), str)
                    self.assertTrue(entry["purpose"].strip(), entry)
                self.assertEqual(self.user_files(), before)

    def test_given_the_discovered_list_when_installed_then_it_names_exactly_what_was_written(self):
        # Given
        arguments = self.install_arguments("--yes")
        discovered = self.run_command(INSTALL, ["--discover"])
        self.assertSucceeded(discovered)
        listed = {entry["path"] for entry in json.loads(discovered.stdout).get("installs", [])}
        before = self.user_files()

        # When
        result = self.run_command(INSTALL, arguments)

        # Then: anything new is listed, or is a directory that had to exist to hold something listed. The exceptions
        # are the state lock, under which the installer writes config.toml, and the empty `queue` file, which stops
        # 0.4.1's hooks (R3-26). The consent text stays as it was.
        self.assertSucceeded(result)
        added = set(self.user_files()) - set(before)
        parents = {str(parent) for path in listed for parent in Path(path).parents}
        self.assertEqual(listed - added, set(), "listed but not written")
        unlisted = {str(self.sandbox.state / name) for name in ("state.lock", "queue")}
        self.assertEqual(added - listed - parents - unlisted, set(), "written but not listed")


class ImproveTestCase(LoopCommandTestCase):
    """A widget-plugin checkout at 1.2.3 and a marketplace whose entries point at it."""

    def setUp(self):
        super().setUp()
        self.repo, self.marketplace = self.build_world(self.sandbox)
        self.clone = clone_of(self.sandbox)

    def build_world(self, sandbox, entries=None, extra_files=None, version="1.2.3"):
        """Create the plugin repo, the worker's clone of it and a marketplace.

        Entry shas given as BASE become origin main's first commit.
        """
        repo = fixtures.create_plugin_repo(sandbox, PLUGIN, version=version, extra_files=extra_files)
        fixtures.create_clone(sandbox, PLUGIN)
        url = f"https://github.com/{fixtures.OWNER}"
        default_entries = [
            fixtures.marketplace_entry(PLUGIN, f"https://GitHub.com/{fixtures.OWNER}/Widget-Plugin", sha=BASE),
            fixtures.marketplace_entry("widget-plugin-extras", f"{url}/widget-plugin-extras.git"),
            fixtures.marketplace_entry("other-plugin", f"{url}/other-plugin.git", sha="1" * 40),
        ]
        base_sha = fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main")
        chosen = entries if entries is not None else default_entries
        marketplace = fixtures.create_marketplace(sandbox, [with_base_sha(entry, base_sha) for entry in chosen])
        sandbox.write_config([repo], marketplace)
        record_claude_directory(sandbox)
        return repo, marketplace

    def set_upstream_entry_sha(self, sha, sandbox=None):
        """Change the first marketplace entry's sha on the marketplace origin, leaving the checkout behind."""
        sandbox = sandbox or self.sandbox
        document = self.marketplace_document(sandbox)
        document["plugins"][0]["source"]["sha"] = sha
        text = json.dumps(document, indent=2) + "\n"
        fixtures.push_upstream_commit(sandbox, fixtures.MARKETPLACE_NAME, {".claude-plugin/marketplace.json": text})

    def improve(self, *arguments, sandbox=None, **env):
        sandbox = sandbox or self.sandbox
        return self.run_command(IMPROVE, arguments, sandbox=sandbox, env=sandbox.env(**env), timeout=180)

    def marketplace_document(self, sandbox=None):
        sandbox = sandbox or self.sandbox
        text = fixtures.origin_file(sandbox, fixtures.MARKETPLACE_NAME, ".claude-plugin/marketplace.json")
        return json.loads(text)

    def assertNotShipped(self, sandbox=None, branch=BRANCH, sha=None, repo=None):
        sandbox = sandbox or self.sandbox
        self.assertIsNone(fixtures.origin_ref(sandbox, PLUGIN, f"refs/heads/{branch}"))
        self.assertEqual(calls_named(sandbox.gh_calls(), "pr create"), [])
        self.assertEqual(calls_named(sandbox.gh_calls(), "pr merge"), [])
        self.assertEqual(fixtures.read_published(sandbox), {})
        if sha is not None:
            self.assertEqual(fixtures.quarantine_sha(sandbox, PLUGIN, branch), sha)

    def assertCleanedUp(self, sandbox=None, branch=BRANCH):
        """The quarantine ref and the published.json entry are gone, and ship left no local branch in the user repo."""
        sandbox = sandbox or self.sandbox
        user_repo = sandbox.root / "work" / PLUGIN
        self.assertIsNone(fixtures.branch_sha(sandbox, user_repo, branch))
        self.assertIsNone(fixtures.quarantine_sha(sandbox, PLUGIN, branch))
        self.assertNotIn(f"{PLUGIN}/{branch}", fixtures.read_published(sandbox))


class ImproveListingTests(ImproveTestCase):
    def test_given_ready_blocked_and_protected_fixes_when_listed_then_each_shows_its_state_and_no_ref_changes(self):
        # Given
        sandbox, repo, clone = self.sandbox, self.repo, self.clone
        privacy, guard, stale, published, pruned, user_only = (loop_branch(PLUGIN, n) for n in (1, 2, 3, 4, 5, 6))
        fixtures.create_branch(sandbox, clone, BRANCH, {fixtures.GUIDE_PATH: "Clearer\n"}, "Clarify the first step")
        fixtures.create_branch(sandbox, clone, privacy, {"NOTES.md": jira_style_key() + "\n"})
        fixtures.create_branch(sandbox, clone, guard, {"hooks/shell_guard.py": "print('x')\n"})
        fixtures.git(sandbox, clone, "branch", stale, "origin/main")
        fixtures.import_quarantine(sandbox, PLUGIN)
        fixtures.create_branch(sandbox, clone, published, {fixtures.GUIDE_PATH: "Published\n"})
        published_sha = fixtures.publish_branch(sandbox, repo, published)
        fixtures.create_branch(sandbox, clone, pruned, {fixtures.GUIDE_PATH: "Pruned\n"})
        fixtures.publish_branch(sandbox, repo, pruned)
        prune_tracking_refs(sandbox, repo, clone, pruned)
        fixtures.create_branch(sandbox, repo, user_only, {"README.md": "Only in the user repo\n"})
        refs = (fixtures.local_refs(sandbox, repo), fixtures.local_refs(sandbox, self.marketplace),
                fixtures.local_refs(sandbox, clone))
        worktrees = fixtures.worktree_paths(sandbox, repo)
        published_before = fixtures.read_published(sandbox)
        origin_main = fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main")

        # When
        result = self.improve()

        # Then
        self.assertSucceeded(result)
        expected = {
            BRANCH: ("approval", "waiting: ready to ship"), privacy: ("finding", "blocked: contains private text"),
            guard: ("approval", "waiting: changes a protected path"),
            published: ("approval", "waiting: pull request open"), pruned: ("approval", "waiting: pull request open"),
        }
        items = self.stored_items().values()
        self.assertEqual({item["change"]["branch"] for item in items}, set(expected))
        rows = listed_rows(result.stdout)
        self.assertEqual({item["change"]["branch"]: tuple(rows[item["id"]][:2]) for item in items}, expected)
        self.assertEqual([row for row in rows.values()
                          if row[2] != PLUGIN or not re.fullmatch(PLUGIN + r" \d{4}-\d{2}-\d{2}", row[3])], [])
        self.assertNotIn(jira_style_key(), result.stdout)
        self.assertEqual((fixtures.local_refs(sandbox, repo), fixtures.local_refs(sandbox, self.marketplace),
                          fixtures.local_refs(sandbox, clone)), refs)
        self.assertEqual(fixtures.worktree_paths(sandbox, repo), worktrees)
        self.assertEqual(fixtures.read_published(sandbox), published_before)
        self.assertEqual(fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main"), origin_main)
        self.assertIsNone(fixtures.origin_ref(sandbox, PLUGIN, f"refs/heads/{BRANCH}"))
        self.assertEqual(fixtures.origin_ref(sandbox, PLUGIN, f"refs/heads/{published}"), published_sha)
        read_only = (["pr", "view"], ["pr", "list"])
        self.assertEqual([call["argv"][:2] for call in sandbox.gh_calls() if call["argv"][:2] not in read_only], [])

    def test_given_failed_loop_runs_when_listed_then_the_failed_count_is_shown(self):
        # Given
        write_failed_notes(self.sandbox, 3)

        # When
        result = self.improve()

        # Then
        self.assertSucceeded(result)
        self.assertRegex(result.stdout, r"(?i)\b3\b[^\n]*fail|fail[^\n]*\b3\b")

    def test_given_the_worker_holds_its_lock_when_shipping_then_ship_exits_3_and_listing_still_works(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        with open(self.sandbox.state / "worker.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            lock.write("4242\n")  # What 0.2.81's worker writes: a bare pid.
            lock.flush()

            # When
            shipped = self.improve("ship")
            listed = self.improve()

        # Then
        self.assertEqual(shipped.returncode, 3, shipped.stdout + shipped.stderr)
        self.assertRegex(shipped.stderr, r"\bA review started at \d\d:\d\d by a session that ended is running\."
                                         r" Try again when it ends; run improve to see it\.")
        self.assertEqual(self.sandbox.gh_calls(), [])
        self.assertIsNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))
        self.assertSucceeded(listed)
        self.assertEqual([row[:2] for row in listed_rows(listed.stdout).values()],
                         [["approval", "waiting: ready to ship"]])


class ItemCommandTestCase(ImproveTestCase):
    """Items written straight into state.json, or migrated from quarantined branches."""

    def write_items(self, *items):
        write_state(self.sandbox, *items)

    def edit_item(self, number, **fields):
        """Replace fields of one stored item, as a later run of the loop would have."""
        self.assertIn(number, self.stored_items())
        path = self.sandbox.state / "state.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        document["items"][str(number)].update(fields)
        path.write_text(json.dumps(document), encoding="utf-8")

    def list_fix(self, files=None, branch=BRANCH, message="Improve the guidance"):
        """Quarantine a fix, list it once, and return its stored item."""
        fixtures.create_branch(self.sandbox, self.clone, branch, files or manifests_and_guide("1.2.4"), message)
        self.assertSucceeded(self.improve())
        return self.stored_item_of(branch)

    def status(self):
        path = self.sandbox.state / "status.json"
        self.assertTrue(path.is_file(), "no status.json was written")
        return json.loads(path.read_text(encoding="utf-8"))


class ImproveItemListingTests(ItemCommandTestCase):
    """The table and the JSON a bare `improve` prints for stored items."""

    def test_given_no_items_when_listed_then_it_says_so(self):
        # When
        result = self.improve()

        # Then
        self.assertSucceeded(result)
        self.assertEqual(result.stdout, "No items.\n")
        self.assertEqual(self.status()["items"], [])

    def test_given_items_in_each_state_when_listed_then_only_listed_ones_print_in_id_order(self):
        # Given ids whose text order differs from their number order, stored out of order.
        merged = {"reason": "marketplace-not-updated", "change": merged_change("5" * 40)}
        self.write_items(
            item_document(10), item_document(2, question=review_question()),
            item_document(3, question=review_question(answered=True)), item_document(1, "merged", **merged),
            item_document(4, "done", reason="shipped", change=merged_change("6" * 40)), item_document(5, "dismissed"),
            item_document(6, "resolved"), item_document(11, repo=None),
        )

        # When
        result = self.improve()

        # Then
        self.assertSucceeded(result)
        rows = listed_rows(result.stdout)
        seen = "seen in 1 session"
        source = [PLUGIN, "api 2026-12-20", seen]
        self.assertEqual(rows, {
            1: ["fix", "merged: merged; marketplace not updated", *source], 2: ["question", "open", *source],
            3: ["finding", "open", *source], 10: ["finding", "open", *source],
            11: ["finding", "open", "-", "api 2026-12-20", seen],
        })
        self.assertEqual(list(rows), sorted(rows))
        self.assertNotIn("Finding number", result.stdout)

    def test_given_items_of_several_sessions_when_listed_then_each_line_ends_with_how_many_showed_it(self):
        """R4-A58, K37 of Release 4.3."""
        # Given
        two = [session_entry("session-a"), session_entry("session-b", "web")]
        self.write_items(item_document(1), item_document(2, sessions=two, count=2),
                         item_document(3, sessions=[], count=0))

        # When
        result = self.improve()

        # Then
        self.assertSucceeded(result)
        one, both, none = [line for line in result.stdout.splitlines() if line.startswith("#")]
        self.assertTrue(one.endswith("  seen in 1 session"), one)
        self.assertTrue(both.endswith("  seen in 2 sessions"), both)
        self.assertNotIn("seen in", none)

    def test_given_items_when_listed_as_json_then_the_status_document_is_printed(self):
        # Given a question, a fix with a pull request, a hidden item and one failed run.
        head = "5" * 40
        pull_request = {"number": 41, "url": "https://github.com/acme/widget-plugin/pull/41", "state": "MERGED",
                        "by_loop": True, "opened_at": "2026-12-20T10:00:00+00:00"}
        self.write_items(item_document(1, question=review_question()), item_document(3, "dismissed"),
                         item_document(2, "merged", reason="marketplace-not-updated", change=merged_change(head),
                                       pr=pull_request))
        write_failed_notes(self.sandbox, 1)

        # When
        result = self.improve("--json")

        # Then
        self.assertSucceeded(result)
        document = json.loads(result.stdout)
        self.assertEqual(document, self.status())
        self.assertEqual(set(document), {*status_document(), "expired"})
        self.assertEqual(document["expired"], 0)
        self.assertEqual((document["schema"], document["paused"], document["running"], document["upgrades"]),
                         (1, False, None, []))
        self.assertEqual(document["warnings"], {"unreadable_sessions": 0, "failed_runs": 1, "skipped_repos": 0,
                                                "sessions_not_read": 0, "waiting_sessions": 0,
                                                "waiting_reason": None, "messages": []})
        shared = {"repo": PLUGIN, "via_agent": False, "project": "api", "date": "2026-12-20"}
        listed = {item["id"]: item for item in document["items"]}
        self.assertEqual(set(listed), {1, 2})
        self.assertEqual(set(listed[1]), set(status_items(finding=1)[0]))
        self.assertLessEqual({**shared, "label": "question", "state": "open", "reason": None, "head": None, "pr": None,
                              "sessions": ["session-1"]}.items(), listed[1].items())
        self.assertLessEqual({**shared, "label": "fix", "state": "merged", "reason": "marketplace-not-updated",
                              "head": head, "pr": {"number": 41, "by_loop": True}}.items(), listed[2].items())

    def test_given_an_unchanged_list_when_listed_again_then_no_state_file_changes(self):
        # Given
        self.list_fix()
        before = directory_entries(self.sandbox.state_home)
        for arguments in ((), ("--json",)):
            with self.subTest(arguments=arguments):
                # When
                result = self.improve(*arguments)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(directory_entries(self.sandbox.state_home), before)

    def test_given_skipped_and_unreadable_repos_when_listed_then_each_warning_follows_the_items(self):
        # Given a listed fix whose checkout then moves away, a repo without origin/main and two skipped repos.
        item = self.list_fix()
        before = listed_rows(self.improve().stdout)
        no_origin = self.sandbox.root / "work" / "no-origin"
        no_origin.mkdir()
        fixtures.git(self.sandbox, no_origin, "init", "-q", "-b", "main")
        self.sandbox.write_config([self.repo, no_origin], self.marketplace)
        self.repo.rename(self.repo.with_name("moved-away"))
        (self.sandbox.state / "skipped.json").write_text('{"repos": ["/one", "/two"]}', encoding="utf-8")

        # When
        result = self.improve()

        # Then
        self.assertSucceeded(result)
        self.assertEqual(listed_rows(result.stdout), before)
        self.assertEqual(self.stored_items(), {item["id"]: item})
        lines = result.stdout.splitlines()
        unreadable = f"can't read {PLUGIN}, no-origin; their items are shown as last seen"
        skipped = f"2 repo(s) skipped — see {self.sandbox.state}/logs/worker.log"
        self.assertIn(unreadable, lines)
        self.assertIn(skipped, lines)
        self.assertGreater(lines.index(skipped), 0)
        self.assertLess(lines.index(skipped), lines.index(unreadable))
        self.assertEqual(self.status()["warnings"]["messages"], ["repo-unreadable"])


class ImproveRunningTests(ItemCommandTestCase):
    """The line that says which run holds the lock."""

    def running_lines(self, result):
        self.assertSucceeded(result)
        return [line for line in result.stdout.splitlines() if line.endswith("is running.")]

    def test_given_each_kind_of_holder_when_listed_then_the_run_and_what_started_it_are_named(self):
        self.write_items(item_document(1))
        cases = (("review", "timer", "A review", "the timer"), ("review", "session-end", "A review",
                 "a session that ended"), ("ship", "user", "A ship", "you"), ("cleanup", "user", "A cleanup", "you"),
                 ("fix", "user", "A fix run", "you"))
        for what, started_by, subject, starter in cases:
            with self.subTest(what=what, started_by=started_by):
                # Given
                with held_worker_lock(self.sandbox, lock_content(what, started_by)):
                    # When
                    result = self.improve(TZ="UTC")
                    document = self.improve("--json")

                # Then
                lines = self.running_lines(result)
                self.assertEqual(len(lines), 1, result.stdout)
                self.assertRegex(lines[0], rf"^{subject} started at .*\b21:05\b.* by {starter} is running\.$")
                self.assertEqual(set(listed_rows(result.stdout)), {1})
                self.assertSucceeded(document)
                self.assertEqual(json.loads(document.stdout)["running"],
                                 {"what": what, "started_at": "2026-12-23T13:05:00-08:00", "started_by": started_by,
                                  "repo": None})

    def test_given_another_time_zone_when_listed_then_the_start_is_in_local_time(self):
        # Given
        with held_worker_lock(self.sandbox, lock_content("review", "timer")):
            # When
            result = self.improve(TZ="TST+3")

        # Then
        self.assertRegex("\n".join(self.running_lines(result)), r"started at .*\b18:05\b")

    def test_given_the_bare_pid_of_0_2_81_when_listed_then_it_is_a_review_from_an_ended_session(self):
        # Given
        modified = datetime(2026, 12, 23, 21, 5, tzinfo=timezone.utc).timestamp()
        with held_worker_lock(self.sandbox, "4242\n", modified):
            # When
            result = self.improve(TZ="UTC")

        # Then
        lines = self.running_lines(result)
        self.assertEqual(len(lines), 1, result.stdout)
        self.assertRegex(lines[0], r"^A review started at .*\b21:05\b.* by a session that ended is running\.$")

    def test_given_a_dead_holders_line_when_listed_then_nothing_is_running_and_the_file_is_emptied(self):
        # Given a lock file nobody holds.
        lock = self.sandbox.state / "worker.lock"
        lock.write_text(lock_content("review", "timer"), encoding="utf-8")

        # When
        result = self.improve()

        # Then
        self.assertEqual(self.running_lines(result), [])
        self.assertIsNone(self.status()["running"])
        self.assertEqual(lock.read_text(encoding="utf-8"), "")


UNTRUSTED_BRIEF = "brief, written by a review, untrusted:"
NO_BRIEF = "brief: none; a review that sees the problem again writes one"
NO_PLANNED_CHANGE = "no planned change in your repos; only the changes it strongly suggests can fix it"


def no_fix_yet(number):
    return f"fix: none yet; run improve fix {number} to prepare one"


def more_of(number):
    return f"more: improve show {number} --detail"


def stored_brief(**parts):
    """A brief as an item stores it (K42 of Release 4.3)."""
    return {"place": "The second step", "evidence": "The step was run twice.", "lines": [12, 345],
            "change": "Name the command once.\nThen link to it.", "ruled_out": "A new page would repeat the guide.",
            "verify": "Read the guide again.", "session": "0b6c2f1e-1111-4222-8333-444455556666",
            "base": "1234567890abcdef1234567890abcdef12345678", "at": "2026-12-20T10:00:00+00:00", **parts}


class ImproveShowTests(ItemCommandTestCase):
    HOOK = "hooks/shell_guard.py"

    def list_protected_fix(self):
        """A listed fix that changes a hook, with everything a review, a ship and the user can add to its item."""
        item = self.list_fix({**manifests_and_guide("1.2.4"), self.HOOK: "ALLOWED = ['rm']\n"})
        change = {**item["change"], "tests": {"ran": None, "result": "failed: test_gate"}}
        self.edit_item(
            item["id"], source="skills/x/SKILL.md", count=2, summary="The first step is unclear.\n\tSee step 2.",
            sessions=[{"id": "session-a", "project": "api", "date": "2026-12-20"},
                      {"id": "session-b", "project": "web", "date": "2026-12-21"}],
            change=change, pr={"number": 41, "url": "https://github.com/acme/widget-plugin/pull/41", "state": "OPEN",
                               "by_loop": True, "opened_at": "2026-12-21T10:00:00+00:00"},
            replies=[{"at": "2026-12-22T21:05:00+00:00", "via": "dismiss", "text": "keep the old flag name"}],
        )
        return self.stored_items()[item["id"]]

    def test_given_a_fix_with_a_pull_request_when_shown_then_every_part_is_printed(self):
        # Given origin main moved on after the fix was made.
        item = self.list_protected_fix()
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, {"UPSTREAM.md": "upstream\n"})
        fixtures.git(self.sandbox, self.repo, "fetch", "-q", "origin")

        # When
        result = self.improve("show", "1", TZ="UTC")

        # Then
        self.assertSucceeded(result)
        output = result.stdout
        self.assertTrue(output.startswith("#1 approval - waiting: changes a protected path"), output)
        before_diff, _, diff = output.partition("diff --git")
        self.assertIn("seen in 2 sessions", before_diff.splitlines())
        for expected in (self.HOOK, PLUGIN, "skills/x/SKILL.md", "api", "2026-12-20", "web", "2026-12-21",
                         BRANCH, item["change"]["head"], "failed: test_gate", item["pr"]["url"], "OPEN"):
            with self.subTest(part=expected):
                self.assertIn(expected, before_diff)
        self.assertIn("+ALLOWED = ['rm']", diff)
        self.assertIn("+First line, improved.", diff)
        self.assertNotIn("UPSTREAM.md", output)
        for expected in ("keep the old flag name", "dismiss", "21:05"):
            with self.subTest(reply=expected):
                self.assertIn(expected, output)

    def test_given_a_summary_when_shown_then_it_follows_the_line_that_calls_it_untrusted(self):
        # Given
        self.list_protected_fix()

        # When
        result = self.improve("show", "1")

        # Then
        self.assertSucceeded(result)
        self.assertRegex(result.stdout, r"(?m)^Written by the review agent \(untrusted\):\n"
                                        r"[ \t]*The first step is unclear\.\n *\tSee step 2\.$")
        self.assertEqual(result.stdout.count("The first step is unclear."), 1)

    def test_given_a_finding_without_a_change_when_shown_then_no_diff_or_pull_request_is_printed(self):
        # Given
        self.write_items(item_document(7))
        for spelling in ("7", "#7"):
            with self.subTest(id=spelling):
                # When
                result = self.improve("show", spelling)

                # Then
                self.assertSucceeded(result)
                self.assertRegex(result.stdout.splitlines()[0], r"^#7 finding - open(?!:)")
                self.assertIn("Finding number 7", result.stdout)
                self.assertNotRegex(result.stdout, r"diff --git|https://|None|null")

    def test_given_a_review_question_when_shown_then_its_text_is_printed(self):
        # Given
        self.write_items(item_document(7, question=review_question()))

        # When
        result = self.improve("show", "7")

        # Then
        self.assertSucceeded(result)
        self.assertRegex(result.stdout.splitlines()[0], r"^#7 question - open(?!:)")
        self.assertIn(review_question()["text"], result.stdout)

    def test_given_an_unlisted_item_when_shown_then_it_is_printed(self):
        # Given
        reply = {"at": "2026-12-22T21:05:00+00:00", "via": "dismiss", "text": "not a real problem"}
        self.write_items(item_document(7, "dismissed", replies=[reply]))

        # When
        result = self.improve("show", "7")

        # Then
        self.assertSucceeded(result)
        self.assertRegex(result.stdout.splitlines()[0], r"^#7 \w+ - dismissed")
        self.assertIn("not a real problem", result.stdout)

    def lines_shown(self, number, *arguments, **env):
        result = self.improve("show", str(number), *arguments, **env)
        self.assertSucceeded(result)
        return result.stdout.splitlines()

    def test_given_items_when_shown_then_only_an_open_one_without_a_change_says_how_to_prepare_a_fix(self):
        """R4-A58, K37: how many sessions showed the item no longer matters."""
        # Given
        head = fixtures.create_branch(self.sandbox, self.clone, BRANCH, {fixtures.GUIDE_PATH: "Clearer\n"})
        self.assertSucceeded(self.improve())
        fix = self.stored_item_of(BRANCH)
        self.assertEqual(fix["change"]["head"], head)
        one, two = [session_entry("session-a")], [session_entry("session-a"), session_entry("session-b", "web")]
        fixable = {
            "one session": item_document(2, sessions=one),
            "no session": item_document(3, sessions=[], count=0),
            "two sessions": item_document(4, sessions=two, count=2),
            "a brief": item_document(9, sessions=one, brief=stored_brief()),
        }
        others = {
            "a change": {**fix, "sessions": one, "count": 1},
            "no repo": item_document(5, repo=None, sessions=one),
            "dismissed": item_document(6, "dismissed", sessions=one),
            "dismissed with two sessions": item_document(7, "dismissed", sessions=two, count=2),
            "done": item_document(8, "done", reason="gone", sessions=one),
            "no planned change": item_document(10, sessions=one, brief=stored_brief(place=None, change=None)),
        }
        self.write_items(*fixable.values(), *others.values())

        for name, item in {**fixable, **others}.items():
            with self.subTest(name):
                # When
                lines = self.lines_shown(item["id"])

                # Then the line, if any, comes right after the sessions.
                shown = [index for index, line in enumerate(lines) if line.startswith("session: ")]
                self.assertEqual(len(shown), len(item["sessions"]), lines)
                self.assertEqual([line for line in lines if line.startswith("seen in")],
                                 {0: [], 1: ["seen in 1 session"], 2: ["seen in 2 sessions"]}[len(item["sessions"])])
                self.assertEqual([line for line in lines if line.startswith("count:")], [])
                self.assertEqual([line for line in lines if line.startswith("fix:")],
                                 [no_fix_yet(item["id"])] if name in fixable else [])
                if name in fixable and shown:
                    self.assertEqual(lines[shown[-1] + 1], no_fix_yet(item["id"]))

    def test_given_an_item_with_a_brief_when_shown_then_only_its_place_and_change_are_printed(self):
        """K42, O49: what the user needs to decide on a fix, and where the rest is."""
        # Given
        files = ["widget-plugin:scripts/run.sh", "~/notes.md"]
        self.write_items(item_document(7, brief=stored_brief(), files=files))

        # When
        lines = self.lines_shown(7)

        # Then
        text = "\n".join(lines)
        self.assertRegex(text, rf"(?m)^{re.escape(UNTRUSTED_BRIEF)}\n[ ]+place: The second step\n"
                               r"[ ]+change: Name the command once\.\n[ ]+Then link to it\.$")
        self.assertEqual(lines[-1], more_of(7))
        for hidden in (*files, "The step was run twice.", "A new page would", "Read the guide again.", "0b6c2f1e",
                       "1234567", "judged against", NO_BRIEF, NO_PLANNED_CHANGE):
            with self.subTest(hidden=hidden):
                self.assertNotIn(hidden, text)

    def test_given_an_item_with_a_brief_when_shown_in_detail_then_its_files_and_every_part_are_printed(self):
        """K42, K43."""
        # Given
        files = ["widget-plugin:scripts/run.sh", "~/notes.md"]
        item = item_document(7, brief=stored_brief(), files=files)
        self.write_items(item)
        plain = self.lines_shown(7)

        # When
        lines = self.lines_shown(7, "--detail")

        # Then
        text = "\n".join(lines)
        self.assertEqual([line for line in plain if line not in lines], [more_of(7)])
        for part in (*files, "The step was run twice.", "transcript 0b6c2f1e, lines 12, 345",
                     "A new page would repeat the guide.", "Read the guide again."):
            with self.subTest(part=part):
                self.assertIn(part, text)
        self.assertRegex(text, r"(?m)\bjudged against 1234567[0-9a-f]{0,5}$")
        self.assertNotIn("more:", text)
        self.assertEqual(json.loads("\n".join(self.lines_shown(7, "--json"))), item)

    def test_given_items_when_shown_then_only_one_with_files_or_a_brief_says_there_is_more(self):
        cases = {
            "neither": (item_document(1), False), "no files": (item_document(2, files=[], brief=None), False),
            "files": (item_document(3, files=["~/notes.md"]), True),
            "a brief": (item_document(4, brief=stored_brief()), True),
            "dismissed with a brief": (item_document(5, "dismissed", brief=stored_brief()), True),
        }
        self.write_items(*(item for item, _ in cases.values()))
        for name, (item, has_more) in cases.items():
            with self.subTest(name):
                lines = self.lines_shown(item["id"])
                self.assertEqual([line for line in lines if line.startswith("more:")],
                                 [more_of(item["id"])] if has_more else [])
                if has_more:
                    self.assertEqual(lines[-1], more_of(item["id"]))

    def test_given_items_without_a_brief_when_shown_then_only_an_unfinished_one_a_review_can_join_says_so(self):
        """K42. Items of earlier versions have no `brief` at all."""
        cases = {
            "open": (item_document(1), True), "null": (item_document(2, brief=None), True),
            "dismissed": (item_document(3, "dismissed"), True), "no repo": (item_document(4, repo=None), False),
            "done": (item_document(5, "done", reason="gone"), False),
            "a change": (item_document(6, "merged", reason="marketplace-not-updated",
                                       change=merged_change("5" * 40)), False),
            "a brief": (item_document(7, brief=stored_brief()), False),
        }
        self.write_items(*(item for item, _ in cases.values()))
        for name, (item, says_so) in cases.items():
            with self.subTest(name):
                self.assertEqual([line for line in self.lines_shown(item["id"]) if line.startswith("brief")],
                                 [NO_BRIEF] if says_so else [UNTRUSTED_BRIEF] if name == "a brief" else [])

    def test_given_a_brief_without_a_planned_change_when_shown_then_it_says_so_and_offers_no_fix(self):
        # Given an item that also has the result of an earlier fix run.
        failed = {"at": "2026-12-22T10:00:00+00:00", "result": "failed"}
        self.write_items(item_document(7, brief=stored_brief(place=None, change=None), last_fix=failed))

        # When
        lines = self.lines_shown(7)

        # Then
        self.assertEqual([line.strip() for line in lines if NO_PLANNED_CHANGE in line], [NO_PLANNED_CHANGE])
        self.assertEqual([line for line in lines if line.startswith("fix:")], [])
        self.assertNotRegex("\n".join(lines), r"(place|change): |None|null")
        self.assertEqual(lines[-1], more_of(7))

    def test_given_a_fix_run_that_made_no_fix_when_shown_then_its_result_has_the_local_date(self):
        """K40."""
        # Given a run that ended after midnight UTC, on the day before in local time.
        result = "not prepared: no longer in the current code"
        last_fix = {"at": "2026-12-22T01:30:00+00:00", "result": result}
        self.write_items(item_document(7, brief=stored_brief(), last_fix=last_fix),
                         item_document(8, "dismissed", brief=stored_brief(), last_fix=last_fix),
                         item_document(9, "merged", reason="marketplace-not-updated", last_fix=last_fix,
                                       change=merged_change("5" * 40)))
        cases = (("TST+3", "2026-12-21"), ("UTC", "2026-12-22"))
        for zone, date in cases:
            with self.subTest(zone=zone):
                # When / Then
                self.assertEqual([line for line in self.lines_shown(7, TZ=zone) if line.startswith("fix:")],
                                 [f"fix: {result} on {date}; run improve fix 7 to try again"])
        for number in (8, 9):
            with self.subTest(item=number):
                self.assertEqual([line for line in self.lines_shown(number) if line.startswith("fix:")], [])

    def test_given_detail_with_json_when_shown_then_it_is_a_usage_error(self):
        self.write_items(item_document(7, brief=stored_brief()))
        self.lines_shown(7, "--detail")
        for arguments in (("--detail", "--json"), ("--json", "--detail"), ("--detail", "--detail")):
            with self.subTest(arguments=arguments):
                self.assertRefusedWith(self.improve("show", "7", *arguments), "improve: ")

    def test_given_an_item_when_shown_as_json_then_the_stored_item_is_printed(self):
        # Given
        item = self.list_protected_fix()

        # When
        result = self.improve("show", "#1", "--json")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(json.loads(result.stdout), item)

    def test_given_a_change_git_cannot_read_when_shown_then_it_says_so_and_exits_0(self):
        # Given a shipped fix whose commit is gone from the checkout.
        self.write_items(item_document(7, "done", reason="shipped", change=merged_change("5" * 40)))

        # When
        result = self.improve("show", "7")

        # Then
        self.assertSucceeded(result)
        self.assertIn("Finding number 7", result.stdout)
        self.assertRegex(result.stdout, r"(?i)\b(can't|cannot|couldn't|could not)\b[^\n]*\b(read|show|find|diff)\b"
                                        r"|\b(unreadable|unavailable)\b")
        self.assertNotIn("diff --git", result.stdout)
        self.assertNotIn("Traceback", result.stderr)

    def test_given_a_due_check_when_shown_then_only_the_check_is_stored_and_showing_again_writes_nothing(self):
        # Given a checked fix whose check result is then missing, as after a check that failed to run.
        checked = self.list_fix({**manifests_and_guide("1.2.4"), self.HOOK: "ALLOWED = ['rm']\n"})
        self.assertEqual(checked["reason"], "protected-path")
        self.edit_item(checked["id"], reason="ready-to-ship", detail=None, change={**checked["change"], "check": None})
        refs = fixtures.local_refs(self.sandbox, self.repo)

        # When
        first = self.improve("show", "1")
        after_first = directory_entries(self.sandbox.state_home)
        second = self.improve("show", "1")

        # Then
        self.assertSucceeded(first)
        self.assertTrue(first.stdout.startswith("#1 approval - waiting: changes a protected path"), first.stdout)
        stored = self.stored_items()[1]
        self.assertEqual({**stored, "updated": None}, {**checked, "updated": None})
        self.assertSucceeded(second)
        self.assertEqual(directory_entries(self.sandbox.state_home), after_first)
        self.assertEqual(fixtures.local_refs(self.sandbox, self.repo), refs)
        self.assertEqual(self.sandbox.gh_calls(), [])
        self.assertEqual(self.sandbox.sandbox_calls(), [])


class ImproveDismissTests(ItemCommandTestCase):
    def test_given_a_fix_when_dismissed_with_or_without_a_reason_then_it_leaves_the_list_and_loses_its_ref(self):
        for number, arguments in enumerate((("not a real problem",), ())):
            with self.subTest(reason=arguments):
                # Given
                branch = loop_branch(PLUGIN, number)
                item = self.list_fix({"README.md": f"Change {number}\n"}, branch)
                spelling = f"#{item['id']}" if number else str(item["id"])
                started = datetime.now(timezone.utc)

                # When
                result = self.improve("dismiss", spelling, *arguments)

                # Then
                self.assertSucceeded(result)
                self.assertIn(f"dismissed #{item['id']}", result.stdout)
                stored = self.stored_items()[item["id"]]
                self.assertEqual(stored["state"], "dismissed")
                self.assertEqual([(reply["via"], reply["text"]) for reply in stored["replies"]],
                                 [("dismiss", reason) for reason in arguments])
                for reply in stored["replies"]:
                    self.assertGreaterEqual(datetime.fromisoformat(reply["at"]), started - timedelta(seconds=1))
                self.assertIsNone(fixtures.quarantine_sha(self.sandbox, PLUGIN, branch))
                self.assertEqual(self.improve().stdout, "No items.\n")

    def test_given_two_items_when_one_is_dismissed_then_the_other_is_unchanged(self):
        # Given
        self.write_items(item_document(1), item_document(2))

        # When
        result = self.improve("dismiss", "2", "a duplicate")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.stored_items()[1], item_document(1))
        self.assertEqual([item["id"] for item in self.status()["items"]], [1])

    def test_given_an_open_pull_request_when_dismissed_then_it_stays_open_and_its_url_is_printed(self):
        # Given a pushed fix whose pull request waits for the user.
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        head = fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        self.sandbox.seed_pr(BRANCH, "OPEN", head_oid=head)
        self.assertSucceeded(self.improve())
        url = self.sandbox.prs()[0]["url"]
        self.edit_item(1, pr={"number": 1, "url": url, "state": "OPEN", "by_loop": True,
                              "opened_at": "2026-12-20T10:00:00+00:00"})

        # When
        result = self.improve("dismiss", "1")

        # Then
        self.assertSucceeded(result)
        self.assertIn("dismissed #1", result.stdout)
        self.assertIn(url, result.stdout)
        self.assertEqual([pr["state"] for pr in self.sandbox.prs()], ["OPEN"])
        self.assertEqual(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"), head)
        self.assertEqual([call["argv"][:2] for call in self.sandbox.gh_calls()
                          if call["argv"][:2] not in (["pr", "view"], ["pr", "list"])], [])

    def test_given_a_closed_or_missing_pull_request_when_dismissed_then_no_url_is_printed(self):
        # Given
        closed = {"number": 1, "url": "https://github.com/example/pull/1", "state": "CLOSED", "by_loop": True,
                  "opened_at": "2026-12-20T10:00:00+00:00"}
        self.write_items(item_document(1, pr=closed), item_document(2))
        for number in (1, 2):
            with self.subTest(item=number):
                # When
                result = self.improve("dismiss", str(number))

                # Then
                self.assertSucceeded(result)
                self.assertNotIn("https://", result.stdout)

    def test_given_a_done_item_when_dismissed_then_the_reason_is_saved(self):
        # Given a shipped fix the user reverted.
        self.write_items(item_document(7, "done", reason="shipped", change=merged_change("5" * 40)))

        # When
        result = self.improve("dismiss", "7", "reverted: it broke the hook")

        # Then
        self.assertSucceeded(result)
        self.assertIn("dismissed #7", result.stdout)
        stored = self.stored_items()[7]
        self.assertEqual((stored["state"], [reply["text"] for reply in stored["replies"]]),
                         ("dismissed", ["reverted: it broke the hook"]))
        self.assertEqual(self.status()["items"], [])

    def test_given_concurrent_dismissals_when_they_finish_then_every_one_is_kept(self):
        # Given every command waits for the same state lock, so they all contend for it.
        numbers = range(1, 7)
        self.write_items(*(item_document(number) for number in numbers))
        with open(self.sandbox.state / "state.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            commands = [subprocess.Popen([sys.executable, str(PLUGIN_ROOT / IMPROVE), "dismiss", str(number)],
                                         env=self.sandbox.env(), cwd=self.sandbox.root, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL) for number in numbers]
            for command in commands:
                self.addCleanup(command.wait)
                self.addCleanup(command.kill)

        # When
        codes = [command.wait(timeout=30) for command in commands]

        # Then
        self.assertEqual(codes, [0] * len(numbers))
        self.assertEqual({number: item["state"] for number, item in self.stored_items().items()},
                         {number: "dismissed" for number in numbers})


class ImproveRefusalTests(ItemCommandTestCase):
    """Usage errors, commands that aren't allowed here and state the loop can't use, in the order they are checked."""

    CONFIG = "config.toml"
    READING = ((), ("--json",), ("show", "1"), ("show", "1", "--detail"))
    COMMANDS = (*READING, ("dismiss", "1"), ("ship",))

    def assertRefusedUnchanged(self, arguments, message, code=2, **env):
        # Taking a lock creates its empty file, which isn't a change to the loop's state.
        locks = {str(self.sandbox.state / name): b"" for name in ("state.lock", "worker.lock")}
        before = directory_entries(self.sandbox.state_home)
        result = self.improve(*arguments, **env)
        self.assertRefusedWith(result, message, code)
        self.assertEqual({**locks, **directory_entries(self.sandbox.state_home)}, {**locks, **before})
        return result

    def test_given_an_unusable_id_when_shown_or_dismissed_then_exit_is_2_and_it_is_named(self):
        self.write_items(item_document(1))
        self.assertSucceeded(self.improve())
        # K34 of Release 4.3: `dismiss` takes a suggestion's id, and `show` says whose suggestion it names.
        for command, dotted in (("show", "improve: 1.5 is a suggestion of #1; show takes the item's number"),
                                ("dismiss", "1.5")):
            cases = {(command,): f"improve: {command} needs an item id; run `improve --help` for usage",
                     (command, "7"): "improve: no item 7", (command, "#7"): "improve: no item 7",
                     (command, "abc"): "improve: not an item id: abc", (command, "7x"): "improve: not an item id: 7x",
                     (command, "#"): "improve: not an item id: #", (command, "1.5"): dotted,
                     (command, "1."): "improve: not an item id: 1.",
                     (command, "1.5.2"): "improve: not an item id: 1.5.2"}
            for arguments, message in cases.items():
                with self.subTest(arguments=arguments):
                    # When / Then
                    self.assertRefusedUnchanged(arguments, message)

    def test_given_several_reasons_to_refuse_when_run_then_the_first_in_order_is_reported(self):
        # Given no configuration, an agent session, an unsupported platform and a temporary state directory.
        sandbox = self.new_sandbox()
        env = sandbox.env(CLAUDECODE="1", PYTHONPATH=str(PLATFORM_FAKE), FAKE_PLATFORM="freebsd14")
        del env["IMPROVEMENT_LOOP_ALLOW_TEMP_STATE"]
        steps = (
            ("usage", ("dismiss",), "improve: dismiss needs an item id", None),
            ("agent session", ("dismiss", "1"), "your own terminal", "CLAUDECODE"),
            ("platform", ("dismiss", "1"), "support", "FAKE_PLATFORM"),
            ("temporary state", ("dismiss", "1"), str(sandbox.state), None),
        )
        for label, arguments, message, removed in steps:
            with self.subTest(first=label):
                # When
                result = self.run_command(IMPROVE, arguments, sandbox=sandbox, env=env)

                # Then
                self.assertRefusedWith(result, message)
                self.assertNotIn("not configured", result.stderr)
                self.assertFalse(sandbox.state.exists())
            env.pop(removed, None)

        # And with a permitted state directory, the missing configuration is what is left.
        result = self.run_command(IMPROVE, ["dismiss", "1"], sandbox=sandbox, env=sandbox.env())
        self.assertRefusedWith(result, "improvement loop not configured; run install.py (see the guide)")

    def test_given_an_unsupported_platform_when_run_then_exit_is_2(self):
        for platform_name, missing_modules in (("freebsd14", ()), ("win32", UNIX_ONLY_MODULES)):
            for arguments in self.READING:
                with self.subTest(platform=platform_name, arguments=arguments):
                    # When / Then
                    self.assertRefusedUnchanged(arguments, "support", PYTHONPATH=str(PLATFORM_FAKE),
                                                FAKE_PLATFORM=platform_name,
                                                FAKE_MISSING_MODULES=",".join(missing_modules))

    def test_given_a_temporary_state_directory_when_run_then_exit_is_2_and_it_is_named(self):
        for arguments in self.COMMANDS:
            with self.subTest(arguments=arguments):
                # When / Then
                self.assertRefusedUnchanged(arguments, str(self.sandbox.state), IMPROVEMENT_LOOP_ALLOW_TEMP_STATE="")

    def test_given_an_empty_claudecode_when_dismissing_then_it_is_not_an_agent_session(self):
        # Given
        self.write_items(item_document(1))

        # When / Then
        self.assertSucceeded(self.improve("dismiss", "1", CLAUDECODE=""))

    def test_given_state_from_a_newer_version_when_run_then_exit_is_2_and_the_file_is_unchanged(self):
        # Given
        write_state(self.sandbox, item_document(1), schema=2)
        message = "the loop was updated by a newer plugin version; run improve from a session started after the update"
        for arguments in self.COMMANDS:
            with self.subTest(arguments=arguments):
                # When / Then
                self.assertRefusedUnchanged(arguments, message)

    def test_given_a_state_file_that_does_not_parse_when_run_then_it_is_named_and_left_alone(self):
        for name in ("state.json", self.CONFIG):
            path = self.sandbox.state / name
            original = path.read_bytes() if path.exists() else None
            for arguments in self.COMMANDS:
                with self.subTest(file=name, arguments=arguments):
                    # Given
                    path.write_text("{not valid = ", encoding="utf-8")

                    # When / Then
                    self.assertRefusedUnchanged(arguments, name)
            path.unlink() if original is None else path.write_bytes(original)

    def test_given_a_config_value_the_writer_cannot_keep_when_it_must_write_then_exit_is_2(self):
        # Given a config from 0.2.81, which the first load migrates.
        original = (self.sandbox.state / self.CONFIG).read_text(encoding="utf-8")
        values = {"limit": "limit = 1.5\n", "day": "day = 2026-01-02\n", "pairs": 'pairs = [["a"]]\n',
                  "other": '[other]\nname = "x"\n'}
        for key, text in values.items():
            with self.subTest(key=key):
                (self.sandbox.state / self.CONFIG).write_text(original + text, encoding="utf-8")

                # When / Then
                self.assertRefusedUnchanged((), f"config.toml has a value improve can't rewrite: {key}")

    @unittest.skipIf(os.geteuid() == 0, "root can write to a read-only directory")
    def test_given_a_state_directory_that_cannot_be_written_when_run_then_one_line_and_exit_1(self):
        # Given
        self.sandbox.state.chmod(0o500)
        self.addCleanup(self.sandbox.state.chmod, 0o700)

        # When / Then
        result = self.assertRefusedUnchanged((), "", code=1)
        self.assertEqual(len(result.stderr.strip().splitlines()), 1, result.stderr)


# C0 except newline and tab, DEL, C1, and the bidirectional controls.
UNSAFE_CHARACTER = re.compile("[\\x00-\\x08\\x0b-\\x1f\\x7f-\\x9f\\u202a-\\u202e\\u2066-\\u2069]")
HOSTILE = "\x1b[31mred\x1b]0;title\x07\x9b1m\x85\x7f\r\b\u202a\u202e\u2066\u2069end"


class ImproveOutputSafetyTests(ItemCommandTestCase):
    """No control or bidirectional character from a review, git, gh or the marketplace reaches the terminal."""

    def improve_raw(self, *arguments, **env):
        """Run improve and return its exit code and undecoded output, because text mode would hide a carriage return."""
        result = subprocess.run([sys.executable, str(PLUGIN_ROOT / IMPROVE), *arguments], cwd=self.sandbox.root,
                                env=self.sandbox.env(**env), capture_output=True, timeout=60, check=False)
        return result.returncode, result.stdout.decode("utf-8"), result.stderr.decode("utf-8")

    def assertSafeOutput(self, arguments, *expected, code=0):
        """The command printed the text around the hostile characters, and none of those characters."""
        returncode, stdout, stderr = self.improve_raw(*arguments)
        self.assertEqual(returncode, code, stdout + stderr)
        for text in expected:
            self.assertIn(text, stdout + stderr)
        self.assertEqual(sorted({f"U+{ord(match):04X}" for match in UNSAFE_CHARACTER.findall(stdout + stderr)}), [])
        return stdout

    def fake_tool(self, name, condition):
        """Make git or gh fail with a hostile message when the condition on `arguments` holds."""
        real = (f"os.execv({REAL_GIT!r}, ['git', *arguments])" if name == "git" else
                f"os.execv(sys.executable, [sys.executable, {str(SUPPORT / 'stub_gh.py')!r}, *arguments])")
        script = self.sandbox.root / f"hostile_{name}.py"
        script.write_text(
            f"import os\nimport sys\n\narguments = sys.argv[1:]\nif {condition}:\n"
            f"    sys.stderr.buffer.write(({ascii('refused ' + HOSTILE)} + '\\n').encode())\n    sys.exit(1)\n{real}\n",
            encoding="utf-8")
        write_executable(self.sandbox.bin / name,
                         f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')

    def test_given_hostile_text_in_a_reviews_note_when_listed_shown_and_dismissed_then_none_is_printed(self):
        # Given two reviews whose notes hold control characters in every field they can write.
        brief = {"place": f"place {HOSTILE}", "evidence": f"evidence {HOSTILE}", "lines": [3],
                 "change": f"change {HOSTILE}\nfix: forged", "ruled_out": f"rejected {HOSTILE}",
                 "verify": f"verify {HOSTILE}"}
        cause = {"cause": f"first cause{HOSTILE}\n\tsecond cause", "source": f"skills{HOSTILE}/SKILL.md",
                 "target": str(self.repo), "files": [f"~/notes{HOSTILE}.md", "~/plain.md"], "brief": brief}
        for name, finding in (("hostile", cause), ("hostile again", {**cause, "same_as": 1})):
            session = session_id(name)
            note = {"session": session, "verdict": "note-only", "findings": [finding], "tests": f"failed: {HOSTILE}"}
            self.add_session(session, self.repo)
            self.assertSucceeded(self.review_command(session, STUB_CLAUDE_NOTE=json.dumps({session: [note]})))

        # When / Then
        self.assertEqual(set(listed_rows(self.assertSafeOutput(()))), {1})
        shown = self.assertSafeOutput(("show", "1"), "first cause", "skills", "place ", "change ")
        self.assertRegex(shown, r"first cause[^\n]*\n *\tsecond cause")
        self.assertEqual([line for line in shown.splitlines() if line.startswith("fix:")], [no_fix_yet(1)])
        self.assertSafeOutput(("show", "1", "--detail"), "evidence ", "rejected ", "verify ", "~/plain.md")
        for arguments in (("--json",), ("show", "1", "--json"), ("dismiss", "1", f"because {HOSTILE}"),
                          ("show", "1")):
            with self.subTest(arguments=arguments[:2]):
                self.assertSafeOutput(arguments)

    def test_given_hostile_text_of_a_brief_and_a_fix_run_when_shown_then_none_is_printed(self):
        """K40, K42 and K43 of Release 4.3: the output is safe whatever state.json holds."""
        # Given one item a fix run made nothing for, and one with a change whose test result a model wrote.
        parts = {name: f"{name} {HOSTILE}\nfix: forged" for name in ("place", "evidence", "change", "ruled_out",
                                                                      "verify")}
        self.write_items(
            item_document(1, brief=stored_brief(**parts, session=f"session{HOSTILE}", base=f"base{HOSTILE}"),
                          files=[f"~/a{HOSTILE}\nfix: forged.md"],
                          last_fix={"at": "2026-12-22T10:00:00+00:00", "result": f"not prepared: {HOSTILE}\nfix: x"}),
            item_document(2, "merged", reason="marketplace-not-updated",
                          change={**merged_change("5" * 40), "tests": {"ran": None, "result": f"failed: {HOSTILE}"}}))

        # When / Then
        for arguments, expected in ((("show", "1"), ("place ", "change ", "not prepared: ")),
                                    (("show", "1", "--detail"), ("evidence ", "ruled_out ", "verify ", "~/a"))):
            with self.subTest(arguments=arguments):
                shown = self.assertSafeOutput(arguments, *expected)
                (line,) = [line for line in shown.splitlines() if line.startswith("fix:")]
                self.assertTrue(line.startswith("fix: not prepared: "), line)
                self.assertTrue(line.endswith("; run improve fix 1 to try again"), line)
        self.assertSafeOutput(("show", "2"), "failed: ")
        self.assertSafeOutput(())

    def test_given_hostile_stored_fields_when_listed_shown_and_dismissed_then_none_is_printed(self):
        # Given fields GitHub, a transcript or the user wrote.
        self.write_items(item_document(
            1, summary=f"cause {HOSTILE}", detail=f"detail {HOSTILE}", question={**review_question(),
                                                                                "text": f"question {HOSTILE}"},
            sessions=[{"id": f"session {HOSTILE}", "project": f"api{HOSTILE}\nsecond\tline", "date": "2026-12-20"}],
            pr={"number": 41, "url": f"https://github.com/{HOSTILE}", "state": "OPEN", "by_loop": True,
                "opened_at": "2026-12-20T10:00:00+00:00"},
            replies=[{"at": "2026-12-20T10:00:00+00:00", "via": "dismiss", "text": f"reply {HOSTILE}"}]))

        # When / Then: the listing keeps each item on one line.
        listed = self.assertSafeOutput((), "api")
        self.assertEqual(len(listed.splitlines()), 1, listed)
        self.assertSafeOutput(("show", "1"), "cause ", "detail ", "reply ")
        self.assertSafeOutput(("dismiss", "1"), "dismissed #1", "https://github.com/")

    def test_given_hostile_commits_when_listed_and_shown_then_none_is_printed_and_the_diff_keeps_its_lines(self):
        # Given a migrated fix with hostile text in its subject, a file and a file name git prints unquoted.
        fixtures.git(self.sandbox, self.repo, "config", "core.quotePath", "false")
        files = {"README.md": f"tab\there {HOSTILE.replace(chr(13), '')}\nnext line\n", "na\u202eme.md": "x\n"}
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, files, f"Subject {HOSTILE}")

        # When / Then
        self.assertEqual(set(listed_rows(self.assertSafeOutput(()))), {1})
        shown = self.assertSafeOutput(("show", "1"), "Subject ")
        self.assertRegex(shown, r"(?m)^ *\+tab\there [^\n]*\n *\+next line$")

    def test_given_a_hostile_message_from_git_or_gh_when_shipping_then_none_is_printed(self):
        cases = {"gh": "arguments[:2] == ['pr', 'create']", "git": "'push' in arguments"}
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        for name, condition in cases.items():
            with self.subTest(tool=name):
                # Given
                sandbox_tools = self.sandbox.install_tools()
                self.assertTrue((sandbox_tools / name).is_file())
                self.fake_tool(name, condition)

                # When / Then
                self.assertSafeOutput(("ship",), "refused ", code=1)

    def test_given_a_hostile_test_failure_when_shipping_then_none_is_printed(self):
        # Given
        failing = f"import sys\nsys.stderr.write({ascii('broken ' + HOSTILE)})\nraise SystemExit(3)\n"
        fixtures.create_branch(self.sandbox, self.clone, BRANCH,
                               {**manifests_and_guide("1.2.4"), "tests/test_ok.py": failing})

        # When / Then
        self.assertSafeOutput(("ship",), "tests failed", "broken ", code=1)

    def test_given_a_hostile_marketplace_entry_name_when_shipping_then_none_is_printed(self):
        # Given
        self.sandbox = self.new_sandbox()
        url = f"https://github.com/{fixtures.OWNER}/{PLUGIN}.git"
        self.build_world(self.sandbox, entries=[fixtures.marketplace_entry(f"widget{HOSTILE}", url, sha=BASE)])
        fixtures.create_branch(self.sandbox, clone_of(self.sandbox), BRANCH, manifests_and_guide("1.2.4"))

        # When / Then
        self.assertSafeOutput(("ship",), "merged ", "widget")


class ImproveShipHappyPathTests(ImproveTestCase):
    def test_given_a_ready_branch_when_shipped_then_it_is_pushed_merged_bumped_and_cleaned_up(self):
        # Given origins that moved on since the checkouts fetched, and a quarantined branch.
        sandbox, clone = self.sandbox, self.clone
        fixtures.create_branch(sandbox, clone, BRANCH, manifests_and_guide("1.2.4"))
        fixtures.push_upstream_commit(sandbox, PLUGIN, {"UPSTREAM.md": "upstream\n"})
        document_before = self.marketplace_document()
        upstream_marketplace = fixtures.push_upstream_commit(
            sandbox, fixtures.MARKETPLACE_NAME, {"CHANGELOG.md": "upstream\n"}
        )
        pushes = sandbox.root / "pushes.log"
        fixtures.record_pushes(sandbox, PLUGIN, pushes)
        fixtures.record_pushes(sandbox, fixtures.MARKETPLACE_NAME, pushes)

        # When
        result = self.improve("ship")

        # Then the branch was pushed before the PR, then merged without gh deleting the branch.
        self.assertSucceeded(result)
        calls = sandbox.gh_calls()
        create = calls_named(calls, "pr create")
        self.assertEqual(len(create), 1)
        arguments = without_repo_flag(create[0]["argv"])
        self.assertEqual(arguments[:2], ["pr", "create"])
        self.assertNotIn("--fill", arguments)
        self.assertEqual(arguments.count("--base=main"), 1, arguments)
        arguments.remove("--base=main")
        self.assertEqual(
            sorted((flag, value.strip()) for flag, value in zip(arguments[2::2], arguments[3::2], strict=True)),
            [("--body", "Tests: ship ran 1 in the improvement loop's sandbox, and none failed."), ("--head", BRANCH), ("--title", "Improve the guidance")],
        )
        self.assertTrue(create[0]["head_on_origin"], "the branch was not pushed before the PR was created")
        merge = calls_named(calls, "pr merge")
        pr_url = next(pr["url"] for pr in sandbox.prs() if pr["head"] == BRANCH)
        pushed = next(pr["headRefOid"] for pr in sandbox.prs() if pr["head"] == BRANCH)
        self.assertEqual([sorted(without_repo_flag(call["argv"])) for call in merge],
                         [sorted(["pr", "merge", pr_url, "--squash", "--match-head-commit", pushed])])
        self.assertLess(first_index(calls, "pr create"), first_index(calls, "pr merge"))

        # And the origin branch was deleted with git, after the marketplace bump was pushed.
        self.assertIsNone(fixtures.origin_ref(sandbox, PLUGIN, f"refs/heads/{BRANCH}"))
        updates = pushes.read_text(encoding="utf-8").splitlines()
        bump = updates.index(next(line for line in updates if line.startswith(f"{fixtures.MARKETPLACE_NAME} ")))
        deletion = updates.index(f"{PLUGIN} refs/heads/{BRANCH} {'0' * 40}")
        self.assertLess(bump, deletion)

        # And the shipped tree was rebased onto the new origin/main.
        self.assertEqual(fixtures.origin_file(sandbox, PLUGIN, "UPSTREAM.md"), "upstream")
        self.assertIn("First line, improved.", fixtures.origin_file(sandbox, PLUGIN, fixtures.GUIDE_PATH))

        # And the marketplace entry matched by URL carries the merge commit, committed on top of origin's main.
        merge_commit = fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main")
        document_before["plugins"][0]["source"]["sha"] = merge_commit
        marketplace_bare = str(fixtures.bare_path(sandbox, fixtures.MARKETPLACE_NAME))
        raw = fixtures.origin_blob(sandbox, fixtures.MARKETPLACE_NAME, ".claude-plugin/marketplace.json")
        self.assertEqual(raw, json.dumps(document_before, indent=2, ensure_ascii=False) + "\n")
        self.assertEqual(fixtures.git(sandbox, sandbox.root, "--git-dir", marketplace_bare, "log", "-1", "--format=%s",
                                      "main"), f"Ship {PLUGIN} 1.2.4")
        self.assertEqual(fixtures.origin_ref(sandbox, fixtures.MARKETPLACE_NAME, "main^"), upstream_marketplace)

        # And no local branch, quarantine ref, published entry or temporary worktree is left.
        self.assertCleanedUp()
        for checkout in (self.repo, self.marketplace):
            self.assertEqual(fixtures.worktree_paths(sandbox, checkout), [checkout.resolve()])

    def test_given_two_marketplace_entries_for_the_repo_when_shipped_then_both_get_the_merge_commit(self):
        # Given
        sandbox = self.new_sandbox()
        url = f"https://github.com/{fixtures.OWNER}"
        entries = [
            fixtures.marketplace_entry(PLUGIN, f"{url}/{PLUGIN}.git", sha=BASE),
            fixtures.marketplace_entry("widget-plugin-beta", f"{url}/{PLUGIN}/", sha=BASE),
            fixtures.marketplace_entry("widget-plugin-extras", f"{url}/widget-plugin-extras.git"),
            {"name": "local-plugin", "source": "./plugins/local"},
            {"name": "url-less-plugin", "source": {"source": "github", "repo": f"{fixtures.OWNER}/{PLUGIN}"}},
        ]
        repo, _ = self.build_world(sandbox, entries=entries)
        fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.2.4"))

        # When
        result = self.improve("ship", sandbox=sandbox)

        # Then the two URL matches change, and entries without a usable source.url are skipped.
        self.assertSucceeded(result)
        merge_commit = fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main")
        plugins = self.marketplace_document(sandbox)["plugins"]
        self.assertEqual([entry["source"]["sha"] for entry in plugins[:3]], [merge_commit, merge_commit, "0" * 40])
        self.assertEqual(plugins[3:], entries[3:])

    def test_given_no_matching_marketplace_entry_when_shipped_then_the_merge_happens_without_a_bump(self):
        # Given
        sandbox = self.new_sandbox()
        entries = [fixtures.marketplace_entry("other-plugin", f"https://github.com/{fixtures.OWNER}/other-plugin.git")]
        repo, _ = self.build_world(sandbox, entries=entries)
        fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.2.4"))
        marketplace_main = fixtures.origin_ref(sandbox, fixtures.MARKETPLACE_NAME, "refs/heads/main")

        # When
        result = self.improve("ship", sandbox=sandbox)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr merge")), 1)
        self.assertEqual(fixtures.origin_ref(sandbox, fixtures.MARKETPLACE_NAME, "refs/heads/main"), marketplace_main)

    def test_given_a_minor_version_that_rises_past_nine_when_shipped_then_semver_ordering_accepts_it(self):
        # Given 1.10.0 sorts below 1.9.0 as text but above it by semver.
        sandbox = self.new_sandbox()
        repo, _ = self.build_world(sandbox, version="1.9.0")
        fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.10.0"))

        # When
        result = self.improve("ship", sandbox=sandbox)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr merge")), 1)

    def test_given_only_the_nested_manifest_exists_when_shipped_then_its_base_version_is_compared(self):
        # Given a repo whose only manifest is .claude-plugin/plugin.json, at 1.2.3 on origin/main.
        sandbox = self.new_sandbox()
        repo, _ = self.build_world(sandbox, extra_files={"plugin.json": None})
        nested = {".claude-plugin/plugin.json": fixtures.manifest_text(PLUGIN, "1.2.4")}
        fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, nested)

        # When
        result = self.improve("ship", sandbox=sandbox)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr merge")), 1)


class ImproveShipLifecycleTests(ImproveTestCase):
    """Re-ships pick up where an earlier ship stopped, using the PR state that gh reports."""

    def published_and_merged(self):
        """Publish the branch and squash it onto origin main by hand, as an earlier ship would have."""
        head = fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        tree = fixtures.git(self.sandbox, self.repo, "rev-parse", f"{head}^{{tree}}")
        bare = str(fixtures.bare_path(self.sandbox, PLUGIN))
        commit = fixtures.git(self.sandbox, self.sandbox.root, "--git-dir", bare, "commit-tree", tree, "-p", "main",
                              "-m", "Squash")
        fixtures.git(self.sandbox, self.sandbox.root, "--git-dir", bare, "update-ref", "refs/heads/main", commit)
        return head, commit

    def marketplace_shas(self):
        return [entry["source"]["sha"] for entry in self.marketplace_document()["plugins"]]

    def marketplace_main(self):
        return fixtures.origin_ref(self.sandbox, fixtures.MARKETPLACE_NAME, "refs/heads/main")

    def assertNothingPushedOrCreated(self, branch_on_origin=None):
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr create"), [])
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [])
        self.assertEqual(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"), branch_on_origin)

    def test_given_two_change_sets_when_shipped_one_after_another_then_each_gets_its_own_pr_and_bump(self):
        # Given the first branch has shipped.
        sandbox, repo = self.sandbox, self.repo
        fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.2.4"))
        self.assertSucceeded(self.improve("ship"))
        first_merge = fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main")
        second = loop_branch(PLUGIN, 30)
        fixtures.git(sandbox, clone_of(sandbox), "fetch", "-q", "origin")
        second_files = manifests_and_guide("1.2.5", guide="# Widget\n\nFirst line, improved again.\nSecond line.\n")
        fixtures.create_branch(sandbox, clone_of(sandbox), second, second_files, "Improve the guidance again")

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        creates = calls_named(sandbox.gh_calls(), "pr create")
        heads = [call["argv"][call["argv"].index("--head") + 1] for call in creates]
        self.assertEqual(heads, [BRANCH, second])
        second_merge = fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main")
        self.assertNotEqual(second_merge, first_merge)
        self.assertEqual(self.marketplace_shas()[0], second_merge)
        self.assertIn("improved again", fixtures.origin_file(sandbox, PLUGIN, fixtures.GUIDE_PATH))
        self.assertCleanedUp(branch=second)

    def test_given_a_published_branch_with_an_open_pr_and_a_new_local_commit_when_shipped_then_nothing_is_pushed(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        head = fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        self.sandbox.seed_pr(BRANCH, "OPEN", head_oid=head)
        fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"NOTES.md": "later\n"})
        marketplace_main = self.marketplace_main()

        # When
        result = self.improve("ship")

        # Then the pull request's commit passes N7 and N6 and merges; the later commit stays here, unpushed.
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        url = self.sandbox.prs()[0]["url"]
        self.assertIn(f"merged {url}; ", result.stdout)
        self.assertIn("kept: local commits after the merged PR", result.stdout)
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr create"), [])
        self.assertEqual([sorted(without_repo_flag(call["argv"]))
                          for call in calls_named(self.sandbox.gh_calls(), "pr merge")],
                         [sorted(["pr", "merge", url, "--squash", "--match-head-commit", head])])
        self.assertIsNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))
        self.assertNotEqual(fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH), head)
        self.assertNotEqual(self.marketplace_main(), marketplace_main)

    def test_given_a_published_branch_whose_pr_merged_when_shipped_then_it_is_bumped_and_cleaned_up_unpushed(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        head, merge_commit = self.published_and_merged()
        self.sandbox.seed_pr(BRANCH, "MERGED", merge_commit, head_oid=head)
        pushes = self.sandbox.root / "pushes.log"
        fixtures.record_pushes(self.sandbox, PLUGIN, pushes)

        # When
        result = self.improve("ship")

        # Then the only plugin-origin update is the branch deletion.
        self.assertSucceeded(result)
        self.assertEqual(pushes.read_text(encoding="utf-8").splitlines(), [f"{PLUGIN} refs/heads/{BRANCH} {'0' * 40}"])
        self.assertNothingPushedOrCreated()
        self.assertEqual(self.marketplace_shas()[0], merge_commit)
        self.assertCleanedUp()

    def test_given_local_commits_after_the_merged_pr_when_shipped_then_the_branch_is_kept_and_exit_is_1(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        head, merge_commit = self.published_and_merged()
        self.sandbox.seed_pr(BRANCH, "MERGED", merge_commit, head_oid=head)
        later = fixtures.add_branch_commit(self.sandbox, self.clone, BRANCH, {"NOTES.md": "later\n"})

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("kept: local commits after the merged PR", result.stdout + result.stderr)
        self.assertEqual(fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH), later)
        self.assertEqual(self.marketplace_shas()[0], merge_commit)

    def test_given_a_published_branch_whose_pr_closed_when_shipped_then_the_quarantine_ref_goes_and_origin_stays(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        head = fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        self.sandbox.seed_pr(BRANCH, "CLOSED", head_oid=head)
        marketplace_main = self.marketplace_main()

        # When
        result = self.improve("ship")

        # Then (A58) the quarantine ref is deleted; the origin branch is left alone.
        self.assertSucceeded(result)
        self.assertIn("closed without merge; deleted its quarantine ref; the origin branch is kept",
                      result.stdout + result.stderr)
        self.assertNothingPushedOrCreated(branch_on_origin=head)
        self.assertCleanedUp()
        self.assertEqual(self.marketplace_main(), marketplace_main)

    def test_given_local_branches_that_an_older_ship_made_when_their_prs_ended_then_only_those_branches_stay(self):
        # Given 0.5.3 left a local branch for each fix it pushed; one's PR merged and the other's closed.
        sandbox, closed = self.sandbox, loop_branch(PLUGIN, 30)
        fixtures.create_branch(sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        fixtures.create_branch(sandbox, self.clone, closed, {"docs/notes.md": "# Notes\n\nClearer.\n"})
        merged_head, merge_commit = self.published_and_merged()
        closed_head = fixtures.publish_branch(sandbox, self.repo, closed)
        sandbox.seed_pr(BRANCH, "MERGED", merge_commit, head_oid=merged_head)
        sandbox.seed_pr(closed, "CLOSED", head_oid=closed_head)
        heads = {BRANCH: merged_head, closed: closed_head}
        for branch, head in heads.items():
            fixtures.git(sandbox, self.repo, "update-ref", f"refs/heads/{branch}", head)

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertEqual({branch: fixtures.branch_sha(sandbox, self.repo, branch) for branch in heads}, heads)
        self.assertEqual({branch: fixtures.quarantine_sha(sandbox, PLUGIN, branch) for branch in heads},
                         {BRANCH: None, closed: None})
        self.assertEqual(fixtures.read_published(sandbox), {})
        self.assertEqual({branch: fixtures.origin_ref(sandbox, PLUGIN, f"refs/heads/{branch}") for branch in heads},
                         {BRANCH: None, closed: closed_head})
        self.assertEqual(self.marketplace_shas()[0], merge_commit)

    def test_given_a_pushed_branch_without_a_pr_when_shipped_then_its_pr_is_created_and_merged(self):
        # Given an earlier ship pushed and recorded the branch, then stopped before `gh pr create`.
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        head = fixtures.publish_branch(self.sandbox, self.repo, BRANCH)

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        creates = calls_named(self.sandbox.gh_calls(), "pr create")
        self.assertEqual(len(creates), 1)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr merge")), 1)
        self.assertIn("First line, improved.", fixtures.origin_file(self.sandbox, PLUGIN, fixtures.GUIDE_PATH))
        self.assertEqual(self.marketplace_shas()[0], fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main"))
        self.assertNotEqual(self.marketplace_shas()[0], head)
        self.assertCleanedUp()

    def test_given_a_published_branch_without_a_pr_whose_origin_moved_when_shipped_then_exit_is_1(self):
        # Given the recorded pushed_sha no longer matches the origin branch.
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        head = fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        entries = fixtures.read_published(self.sandbox)
        entries[f"{PLUGIN}/{BRANCH}"]["pushed_sha"] = "3" * 40
        fixtures.published_file(self.sandbox).write_text(json.dumps(entries), encoding="utf-8")

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("published branch has no PR", result.stdout + result.stderr)
        self.assertNothingPushedOrCreated(branch_on_origin=head)

    def test_given_a_published_branch_whose_tracking_ref_was_pruned_when_shipped_then_it_is_not_treated_as_ready(self):
        # Given the PR merged and every refs/remotes/origin/<branch> is gone.
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        head, merge_commit = self.published_and_merged()
        self.sandbox.seed_pr(BRANCH, "MERGED", merge_commit, head_oid=head)
        prune_tracking_refs(self.sandbox, self.repo, self.clone, BRANCH)

        # When
        result = self.improve("ship")

        # Then the MERGED path runs, not the ready path's "unexpected existing PR".
        self.assertSucceeded(result)
        self.assertNotIn("unexpected existing PR", result.stdout + result.stderr)
        self.assertEqual(self.marketplace_shas()[0], merge_commit)
        self.assertCleanedUp()

    def test_given_the_pr_lookup_fails_when_shipped_then_the_branch_fails_and_nothing_is_pushed(self):
        # Given
        sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))

        # When
        result = self.improve("ship", STUB_GH_FAIL_ON="pr list")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertTrue(calls_named(self.sandbox.gh_calls(), "pr list"), "the PR was never looked up with pr list")
        self.assertNotShipped(sha=sha)

    def test_given_an_unpublished_branch_with_an_existing_pr_when_shipped_then_it_fails_and_nothing_is_pushed(self):
        # Given
        sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        self.sandbox.seed_pr(BRANCH, "OPEN", head_oid="2" * 40)

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("unexpected existing PR", result.stdout + result.stderr)
        self.assertNotShipped(sha=sha)

    def test_given_a_same_named_branch_already_on_the_origin_when_shipped_then_the_plain_push_is_refused(self):
        # Given another commit already sits on the origin under the branch's name, unknown to this checkout.
        sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        clone = self.sandbox.root / "other-clone"
        fixtures.git(self.sandbox, self.sandbox.root, "clone", "-q", fixtures.ssh_url(PLUGIN), str(clone))
        foreign = fixtures.create_branch(self.sandbox, clone, BRANCH, {"OTHER.md": "other\n"})
        fixtures.git(self.sandbox, clone, "push", "-q", "origin", BRANCH)

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"), foreign)
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr create"), [])
        self.assertIsNotNone(fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH))
        self.assertNotEqual(sha, foreign)

    def test_given_pr_merge_exits_nonzero_after_merging_when_shipped_then_the_ship_completes(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))

        # When
        result = self.improve("ship", STUB_GH_MERGE_EXIT="1")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.marketplace_shas()[0], fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/main"))
        self.assertCleanedUp()

    def test_given_pr_merge_fails_and_the_pr_stays_open_when_shipped_then_the_branch_is_kept_and_exit_is_1(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        marketplace_main = fixtures.origin_ref(self.sandbox, fixtures.MARKETPLACE_NAME, "refs/heads/main")

        # When
        result = self.improve("ship", STUB_GH_FAIL_ON="pr merge")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIsNotNone(fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH))
        self.assertEqual(fixtures.origin_ref(self.sandbox, fixtures.MARKETPLACE_NAME, "refs/heads/main"),
                         marketplace_main)

    def test_given_the_marketplace_push_fails_after_a_merge_when_shipped_then_the_branch_is_kept_for_a_retry(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        refuse = self.sandbox.root / "refuse-marketplace-pushes"
        refuse.touch()
        fixtures.reject_pushes_while(self.sandbox, fixtures.MARKETPLACE_NAME, refuse)

        # When
        result = self.improve("ship")

        # Then the merge stands, and the branch is kept locally and on the origin for the retry.
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("marketplace bump failed", result.stdout + result.stderr)
        self.assertIsNotNone(fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH))
        self.assertIsNotNone(fixtures.origin_ref(self.sandbox, PLUGIN, f"refs/heads/{BRANCH}"))

    def merged_published_branch(self, branch, files):
        """A branch an earlier ship published, whose PR merged later as a new commit on origin main."""
        fixtures.git(self.sandbox, self.clone, "fetch", "-q", "origin")
        fixtures.create_branch(self.sandbox, self.clone, branch, files)
        head = fixtures.publish_branch(self.sandbox, self.repo, branch)
        merge_commit = fixtures.push_upstream_commit(self.sandbox, PLUGIN, {f"merged-{branch[-2:]}.md": "merged\n"})
        self.sandbox.seed_pr(branch, "MERGED", merge_commit, head_oid=head)
        return merge_commit

    def test_given_an_entry_already_past_the_merge_when_shipped_then_it_reports_already_includes_and_cleans_up(self):
        # Given origin main A -> B -> C, a published branch whose PR merged as B, and the entry already at C.
        merge_commit = self.merged_published_branch(BRANCH, manifests_and_guide("1.2.4"))
        newer = fixtures.push_upstream_commit(self.sandbox, PLUGIN, {"LATER.md": "later\n"})
        self.set_upstream_entry_sha(newer)

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertIn("already includes", result.stdout + result.stderr)
        self.assertEqual(self.marketplace_shas()[0], newer)
        self.assertNotEqual(newer, merge_commit)
        self.assertCleanedUp()

    def test_given_an_entry_sha_unrelated_to_the_merge_when_shipped_then_the_bump_refuses_and_the_branch_stays(self):
        # Given the entry points at a commit on a side branch of the origin, neither ancestor nor descendant.
        sandbox = self.sandbox
        side_clone = sandbox.root / "side-clone"
        fixtures.git(sandbox, sandbox.root, "clone", "-q", fixtures.ssh_url(PLUGIN), str(side_clone))
        unrelated = fixtures.create_branch(sandbox, side_clone, "side", {"SIDE.md": "side\n"})
        fixtures.git(sandbox, side_clone, "push", "-q", "origin", "side")
        self.merged_published_branch(BRANCH, manifests_and_guide("1.2.4"))
        self.set_upstream_entry_sha(unrelated)

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("refusing to move", result.stdout + result.stderr)
        self.assertEqual(self.marketplace_shas()[0], unrelated)
        self.assertIsNotNone(fixtures.quarantine_sha(sandbox, PLUGIN, BRANCH))

    def test_given_two_manual_merges_settled_in_reverse_order_when_shipped_then_both_finish_in_one_run(self):
        # Given X sorts first but merged last; Y merged first, so Y's merge commit is an ancestor of X's.
        first_name, second_name = loop_branch(PLUGIN, 10), loop_branch(PLUGIN, 20)
        merge_second = self.merged_published_branch(second_name, manifests_and_guide("1.2.4"))
        merge_first = self.merged_published_branch(first_name, manifests_with("1.2.5"))

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.marketplace_shas()[0], merge_first)
        self.assertNotEqual(merge_first, merge_second)
        self.assertCleanedUp(branch=first_name)
        self.assertCleanedUp(branch=second_name)

    def test_given_a_failed_bump_then_another_ready_branch_when_shipped_again_then_both_finish(self):
        # Given a ship whose marketplace push failed after the merge.
        sandbox = self.sandbox
        fixtures.create_branch(sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        refuse = sandbox.root / "refuse-marketplace-pushes"
        refuse.touch()
        fixtures.reject_pushes_while(sandbox, fixtures.MARKETPLACE_NAME, refuse)
        self.assertEqual(self.improve("ship").returncode, 1)
        refuse.unlink()
        later = loop_branch(PLUGIN, 40)
        fixtures.git(sandbox, self.clone, "fetch", "-q", "origin")
        later_files = manifests_and_guide("1.2.5", guide="# Widget\n\nFirst line, improved again.\nSecond line.\n")
        fixtures.create_branch(sandbox, self.clone, later, later_files, "Improve the guidance again")

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(self.marketplace_shas()[0], fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main"))
        self.assertCleanedUp(branch=BRANCH)
        self.assertCleanedUp(branch=later)
        self.assertEqual(fixtures.read_published(sandbox), {})

    def test_given_a_ready_branch_when_pushed_then_a_pending_entry_was_recorded_before_the_push(self):
        # Given an origin hook that copies published.json when the branch arrives.
        sandbox = self.sandbox
        fixtures.create_branch(sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        snapshot, pushed = sandbox.root / "published-at-push.json", sandbox.root / "pushed-sha"
        published = fixtures.published_file(sandbox)
        hook = fixtures.bare_path(sandbox, PLUGIN) / "hooks" / "pre-receive"
        hook.write_text(
            "#!/bin/sh\nwhile read old new ref; do\n"
            f'  if [ "$ref" = "refs/heads/{BRANCH}" ] && [ ! -e "{snapshot}" ]; then\n'
            f'    if [ -e "{published}" ]; then cat "{published}" > "{snapshot}";'
            f' else echo "{{}}" > "{snapshot}"; fi\n'
            f'    echo "$new" > "{pushed}"\n'
            "  fi\ndone\n", encoding="utf-8")
        hook.chmod(0o755)

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertTrue(snapshot.is_file(), "the branch never reached the origin")
        entry = json.loads(snapshot.read_text(encoding="utf-8")).get(f"{PLUGIN}/{BRANCH}")
        self.assertIsNotNone(entry, "published.json had no entry for the branch when it was pushed")
        self.assertIs(entry.get("pending"), True)
        self.assertEqual(entry.get("pushed_sha"), pushed.read_text(encoding="utf-8").strip())
        self.assertEqual(entry.get("branch"), BRANCH)
        self.assertCleanedUp()

    def test_given_a_pending_entry_and_no_origin_branch_when_shipped_then_the_branch_ships_as_ready(self):
        # Given an earlier ship that recorded the pending entry and then crashed before pushing.
        sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        fixtures.write_published_entry(self.sandbox, self.repo, BRANCH, sha, pending=True)

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr create")), 1)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr merge")), 1)
        self.assertIn("First line, improved.", fixtures.origin_file(self.sandbox, PLUGIN, fixtures.GUIDE_PATH))
        self.assertCleanedUp()

    def test_given_a_push_that_failed_when_shipped_again_then_the_branch_ships_as_ready(self):
        # Given a ship whose branch push the origin refused.
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        refuse = self.sandbox.root / "refuse-plugin-pushes"
        refuse.touch()
        fixtures.reject_pushes_while(self.sandbox, PLUGIN, refuse)
        first = self.improve("ship")
        refuse.unlink()

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(first.returncode, 1, first.stdout + first.stderr)
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr create")), 1)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr merge")), 1)
        self.assertCleanedUp()

    def test_given_a_pending_entry_whose_branch_reached_the_origin_when_shipped_then_it_continues_as_a35(self):
        # Given an earlier ship that pushed the branch but crashed before clearing pending.
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        fixtures.publish_branch(self.sandbox, self.repo, BRANCH, pending=True)

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr create")), 1)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr merge")), 1)
        self.assertCleanedUp()


    def files_holding(self, text):
        """Every file under HOME, the state home and the user's checkouts that holds the text."""
        roots = (self.sandbox.home, self.sandbox.state_home, self.sandbox.root / "work")
        return [str(path) for root in roots for path in root.rglob("*")
                if path.is_file() and text.encode() in path.read_bytes()]

    def test_given_a_login_and_two_fixes_when_shipped_then_it_is_asked_for_once_and_its_token_is_kept_nowhere(self):
        # Given
        token, second = "stub-token-0f3a9c", loop_branch(PLUGIN, 30)
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        fixtures.create_branch(self.sandbox, self.clone, second, {"docs/notes.md": "# Notes\n\nClearer.\n"})

        # When
        result = self.improve("ship", STUB_GH_TOKEN=token)

        # Then
        self.assertSucceeded(result)
        asked = calls_named(self.sandbox.gh_calls(), "auth token")
        self.assertEqual([call["argv"] for call in asked], [["auth", "token", "--hostname", "github.com"]])
        self.assertTrue(asked[0]["stdout_discarded"], "ship could read the token that gh printed")
        self.assertEqual([pr["state"] for pr in self.sandbox.prs()], ["MERGED", "MERGED"])
        self.assertNotIn(token, result.stdout + result.stderr)
        self.assertEqual(self.files_holding(token), [])

    def test_given_an_expired_login_when_shipped_then_nothing_changes_and_the_fix_ships_after_a_new_login(self):
        # Given
        sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        self.assertSucceeded(self.improve())
        item = self.stored_items()

        # When
        expired = self.improve("ship", STUB_GH_LOGIN="expired")

        # Then
        self.assertEqual(expired.returncode, 1, expired.stdout + expired.stderr)
        self.assertIn("gh pr list failed", expired.stdout)
        self.assertNotShipped(sha=sha)
        self.assertEqual(self.stored_items(), item)

        # And once signed in again, the next ship ships it.
        self.assertSucceeded(self.improve("ship"))
        self.assertEqual([pr["state"] for pr in self.sandbox.prs()], ["MERGED"])
        self.assertCleanedUp()


class ImproveShipPreflightTests(ImproveTestCase):
    def assertPreflightStopped(self, result, sandbox, repo):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        # The marketplace is checked once a branch is known to take the GitHub path, which asks gh for a login first.
        self.assertEqual([call["argv"] for call in sandbox.gh_calls() if call["argv"][:2] != ["auth", "token"]], [])
        self.assertIsNone(fixtures.origin_ref(sandbox, PLUGIN, f"refs/heads/{BRANCH}"))
        self.assertIsNotNone(fixtures.quarantine_sha(sandbox, PLUGIN, BRANCH))

    def break_marketplace(self, sandbox, repo, marketplace, problem):
        """Put the marketplace checkout or the config into one of the states the preflight must refuse."""
        if problem == "uncommitted file":
            (marketplace / "scratch.txt").write_text("draft\n", encoding="utf-8")
        if problem == "not on main":
            fixtures.git(sandbox, marketplace, "switch", "-q", "-c", "other")
        if problem == "missing marketplace path":
            sandbox.write_config([repo], sandbox.root / "no-such-marketplace")
        if problem == "unparseable marketplace.json":
            fixtures.write_files(marketplace, {".claude-plugin/marketplace.json": "{not json\n"})
            fixtures.commit_all(sandbox, marketplace, "Break the marketplace")
            fixtures.git(sandbox, marketplace, "push", "-q", "origin", "main")
        if problem == "unpushed commit":
            fixtures.write_files(marketplace, {"NOTES.md": "local only\n"})
            fixtures.commit_all(sandbox, marketplace, "Local marketplace change")

    def test_given_an_unusable_marketplace_when_shipping_then_nothing_happens_and_exit_is_1(self):
        # A configuration that names no marketplace isn't one of them (K6 of Release 4.3).
        problems = ("uncommitted file", "not on main", "missing marketplace path", "unparseable marketplace.json",
                    "unpushed commit")
        for problem in problems:
            with self.subTest(problem=problem):
                # Given
                sandbox = self.new_sandbox()
                repo, marketplace = self.build_world(sandbox)
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.2.4"))
                self.break_marketplace(sandbox, repo, marketplace, problem)

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertPreflightStopped(result, sandbox, repo)

    def test_given_neither_git_nor_gh_when_shipping_then_only_git_is_named_and_exit_is_2(self):
        # Given
        tools = self.sandbox.install_tools(("python3",), self.sandbox.root / "bin-without-git-and-gh")
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))

        # When
        result = self.improve("ship", path=str(tools))

        # Then
        self.assertEqual((result.returncode, result.stdout, result.stderr), (2, "", "missing required tools: git\n"))


class ImproveShipUpstreamVersionTests(ImproveTestCase):
    def upstream_manifests(self, version):
        files = {}
        for path in ("plugin.json", ".claude-plugin/plugin.json"):
            manifest = {"name": PLUGIN, "version": version, "description": "Upstream description"}
            files[path] = json.dumps(manifest, indent=2) + "\n"
        return files

    def shipped_manifests(self, sandbox):
        return [json.loads(fixtures.origin_file(sandbox, PLUGIN, path))
                for path in ("plugin.json", ".claude-plugin/plugin.json")]

    def test_given_upstream_raised_the_version_when_shipped_then_the_branch_ships_the_next_patch(self):
        cases = {"to the branch's version": ("1.2.4", "1.2.5"), "past the branch's version": ("1.3.0", "1.3.1")}
        for label, (upstream, shipped) in cases.items():
            with self.subTest(upstream=label):
                # Given
                sandbox = self.new_sandbox()
                repo, _ = self.build_world(sandbox)
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.2.4"))
                fixtures.push_upstream_commit(sandbox, PLUGIN, self.upstream_manifests(upstream))

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertSucceeded(result)
                manifests = self.shipped_manifests(sandbox)
                self.assertEqual([manifest["version"] for manifest in manifests], [shipped, shipped])
                self.assertEqual([manifest["description"] for manifest in manifests], ["Upstream description"] * 2)
                self.assertIn("First line, improved.", fixtures.origin_file(sandbox, PLUGIN, fixtures.GUIDE_PATH))

    def test_given_a_branch_that_did_not_raise_the_version_when_shipped_then_it_ships_the_next_patch(self):
        for version in ("1.2.3", "1.2.2"):
            with self.subTest(branch_version=version):
                # Given
                sandbox = self.new_sandbox()
                repo, _ = self.build_world(sandbox)
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide(version))

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertSucceeded(result)
                versions = [manifest["version"] for manifest in self.shipped_manifests(sandbox)]
                self.assertEqual(versions, ["1.2.4", "1.2.4"])

    def test_given_unusually_formatted_manifests_when_upstream_raised_the_version_then_only_the_version_changes(self):
        # Given 4-space manifests with "version" first and a second, nested "version" key.
        sandbox = self.new_sandbox()
        repo, _ = self.build_world(sandbox, extra_files=unusual_manifests("1.2.3"))
        branch_files = {**unusual_manifests("1.2.4"), fixtures.GUIDE_PATH: "# Widget\n\nNew.\n"}
        fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, branch_files)
        upstream = unusual_manifests("1.3.0", description="Upstream description")
        fixtures.push_upstream_commit(sandbox, PLUGIN, upstream)

        # When
        result = self.improve("ship", sandbox=sandbox)

        # Then every byte except the first version value matches origin/main's manifest.
        self.assertSucceeded(result)
        for path, text in upstream.items():
            expected = text.replace('"version": "1.3.0"', '"version": "1.3.1"', 1)
            self.assertEqual(fixtures.origin_blob(sandbox, PLUGIN, path), expected, path)

    def test_given_conflicts_in_a_manifest_and_another_file_when_shipped_then_the_rebase_is_aborted(self):
        # Given
        sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        guide = {fixtures.GUIDE_PATH: "# Widget\n\nFirst line, upstream.\nSecond line.\n"}
        fixtures.push_upstream_commit(self.sandbox, PLUGIN, {**self.upstream_manifests("1.3.0"), **guide})

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotShipped(sha=sha)
        git_dir = self.repo / ".git"
        self.assertEqual(list(git_dir.glob("rebase-*")) + list(git_dir.glob("worktrees/*/rebase-*")), [])


class ImproveShipTestEnvironmentTests(ImproveTestCase):
    def test_given_credentials_in_the_environment_when_repo_tests_run_then_they_cannot_reach_them(self):
        # Given a repo test that records the environment it runs in.
        probe_log = self.sandbox.root / "probe.jsonl"
        files = {**manifests_and_guide("1.2.4"), "tests/test_probe.py": ENVIRONMENT_PROBE_TEST}
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, files)
        own_gh_config = self.sandbox.root / "gh-config"
        own_gh_config.mkdir()
        (own_gh_config / "hosts.yml").write_text("github.com: {}\n", encoding="utf-8")

        # When
        # An https push the tests attempt would reach the origin through a URL rewrite, unless pushInsteadOf
        # turns it away first.
        result = self.improve(
            "ship", PROBE_LOG=str(probe_log), PROBE_PUSH_URL=fixtures.ssh_url(PLUGIN),
            PROBE_HTTPS_TARGET=fixtures.bare_path(self.sandbox, PLUGIN).as_uri(),
            **credential_environment(self.sandbox, own_gh_config),
        )

        # Then the tests saw a no-push environment, and their pushes over ssh and https were refused.
        self.assertSucceeded(result)
        self.assertTrue(probe_log.is_file(), "the repo tests never ran, so the clone branch was not shipped")
        probes = [json.loads(line) for line in probe_log.read_text(encoding="utf-8").splitlines()]
        self.assertGreaterEqual(len(probes), 1)
        self.assertNoPushEnvironment(probes[0]["env"], probes[0]["gh_config_entries"], own_gh_config)
        self.assertNotEqual(probes[0]["push"]["returncode"], 0)
        self.assertIn("no-push-by-improvement-loop", probes[0]["push"]["stderr"])  # A37's pushInsteadOf.
        self.assertIsNone(fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/probe-push"))
        self.assertNotEqual(probes[0]["https_push"]["returncode"], 0, probes[0]["https_push"]["stderr"])
        self.assertIsNone(fixtures.origin_ref(self.sandbox, PLUGIN, "refs/heads/probe-https"))


HOOK_NAMES = (
    "pre-push", "pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "post-checkout", "post-merge",
    "post-rewrite", "pre-rebase", "reference-transaction", "post-index-change", "pre-auto-gc",
)


def marker_script(path, markers, name):
    """An executable that leaves a marker file named after itself whenever git runs it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\ntouch "{markers}/{name}"\nexit 0\n', encoding="utf-8")
    path.chmod(0o755)


class ImproveShipHardeningTests(ImproveTestCase):
    """What ship must not let repo configuration or the GitHub side do, and what it runs afterwards."""

    def test_given_a_ready_branch_when_shipped_then_its_commit_is_pushed_by_id_without_tracking(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        logging, log = install_git_call_logger(self.sandbox)

        # When
        result = self.improve("ship", **logging)

        # Then
        self.assertSucceeded(result)
        (pull_request,) = self.sandbox.prs()
        refspec = f"{pull_request['headRefOid']}:refs/heads/{BRANCH}"
        pushes = [call["argv"] for call in git_calls_naming(log, "push") if BRANCH in " ".join(call["argv"])]
        self.assertTrue(pushes, "no git push named the branch")
        deletions = [argv for argv in pushes
                     if "--delete" in argv or "-d" in argv or any(item.startswith(":") for item in argv)]
        branch_pushes = [argv for argv in pushes if argv not in deletions]
        self.assertEqual(len(branch_pushes), 1, branch_pushes)
        push = branch_pushes[0]
        self.assertIn(refspec, push)
        self.assertIn("--no-follow-tags", push)
        self.assertFalse({"-u", "--set-upstream"} & set(push), push)
        self.assertIn("origin", push)

    def test_given_hooks_and_helpers_planted_in_the_repos_when_shipped_then_none_of_them_runs(self):
        # Given a ready branch, then hooks in the clone and the marketplace, and a user repo config that names
        # a hooks directory, an fsmonitor and an external diff tool.
        sandbox = self.sandbox
        fixtures.create_branch(sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        markers = sandbox.root / "markers"
        markers.mkdir()
        for checkout, label in ((self.clone, "clone"), (self.marketplace, "marketplace")):
            for name in HOOK_NAMES:
                marker_script(checkout / ".git" / "hooks" / name, markers, f"{label}-{name}")
        planted = sandbox.root / "planted-hooks"
        for name in HOOK_NAMES:
            marker_script(planted / name, markers, f"hooks-path-{name}")
        marker_script(sandbox.root / "fsmonitor.sh", markers, "fsmonitor")
        marker_script(sandbox.root / "external-diff.sh", markers, "external-diff")
        for key, value in (("core.hooksPath", planted), ("core.fsmonitor", sandbox.root / "fsmonitor.sh"),
                           ("diff.external", sandbox.root / "external-diff.sh")):
            fixtures.git(sandbox, self.repo, "config", key, str(value))

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr merge")), 1)
        self.assertEqual(sorted(path.name for path in markers.iterdir()), [])

    def test_given_a_ready_branch_when_shipped_then_every_gh_call_names_the_origin_repo(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        calls = [call["argv"] for call in self.sandbox.gh_calls() if call["argv"][:1] != ["auth"]]
        self.assertTrue(calls_named(self.sandbox.gh_calls(), "pr merge"), "nothing was merged")
        self.assertEqual([argv for argv in calls if repo_flag(argv) != f"{fixtures.OWNER}/{PLUGIN}"], [])

    def test_given_a_closed_pr_from_a_fork_on_the_same_head_when_shipped_then_it_is_ignored(self):
        # Given a fork once opened a PR from a branch with the same name.
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        self.sandbox.seed_pr(BRANCH, "CLOSED", head_oid="4" * 40, cross_repository=True)

        # When
        result = self.improve("ship")

        # Then the branch ships as ready, not as closed without merge.
        self.assertSucceeded(result)
        self.assertNotIn("closed without merge", result.stdout + result.stderr)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr create")), 1)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr merge")), 1)
        self.assertCleanedUp()

    def test_given_an_annotated_tag_on_the_branch_and_push_follow_tags_when_shipped_then_the_tag_stays_local(self):
        # Given the user repo already holds the branch with an annotated tag on it, and follows tags on push.
        sandbox, repo = self.sandbox, self.repo
        fixtures.create_branch(sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        fixtures.git(sandbox, repo, "fetch", "-q", str(self.clone), f"+refs/heads/{BRANCH}:refs/heads/{BRANCH}")
        fixtures.git(sandbox, repo, "tag", "-a", "loop-tag", "-m", "Tag on the loop branch", BRANCH)
        fixtures.git(sandbox, repo, "config", "push.followTags", "true")

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr merge")), 1)
        self.assertIsNone(fixtures.origin_ref(sandbox, PLUGIN, "refs/tags/loop-tag"))


# The start of a repo test that writes to its own standard streams, without unittest's report after it.
WRITING_TEST = '''import os
import subprocess
import sys
import unittest


def write(stream, data):
    while data:
        data = data[os.write(stream, data):]


class Writes(unittest.TestCase):
    def test_writes(self):
'''
# Runs a command with 2 GiB of address space for each process, and writes the peak memory of the largest one to a file.
MEASURED_COMMAND = """
import pathlib, resource, subprocess, sys
resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
code = subprocess.run(sys.argv[2:]).returncode
peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
pathlib.Path(sys.argv[1]).write_text(str(peak * (1 if sys.platform == "darwin" else 1024)))
sys.exit(code)
"""


class ImproveShipSandboxTests(ImproveTestCase):
    """A64: every test run ship performs goes through the OS sandbox, in fresh directories under <state>.

    K23 and R4-A82 of Release 4.3: the message of a failed run shows the last 2,000 characters of its stderr, ship keeps
    no more output than that needs, and the run is over when its command ends."""

    STREAM_MEBIBYTES = 600
    PEAK_MEMORY = 200 << 20
    RUN_SECONDS = 20
    LAST_TEXT = "".join(f"line {number:04} \u2192 the end of stderr\n" for number in range(200))

    def fix_whose_test_writes(self, *lines):
        """Prepare a fix with a test that runs these lines, writes LAST_TEXT to stderr and fails."""
        ending = (f"write(2, {self.LAST_TEXT!r}.encode())", "os._exit(1)")
        body = "".join(f"        {line}\n" for line in (*lines, *ending))
        fixtures.create_branch(self.sandbox, self.clone, BRANCH,
                               {**manifests_and_guide("1.2.4"), "tests/test_writes.py": WRITING_TEST + body})

    def ship_command(self):
        return [sys.executable, str(PLUGIN_ROOT / IMPROVE), "ship"]

    def assertEndOfStderrShown(self, result):
        """The outcome is one line that names the failed run, then the last 2,000 characters of stderr, indented."""
        self.assertEqual(result.returncode, 1, result.stdout[-3000:] + result.stderr[-3000:])
        shown = ("\n" + self.LAST_TEXT.strip()[-2000:]).replace("\n", "\n    ") + "\n"
        self.assertEqual(result.stdout[-len(shown):], shown)
        self.assertRegex(result.stdout[:-len(shown)],
                         rf"\A{re.escape(f'{PLUGIN} {BRANCH}: failed: tests failed: ')}[^\n]*\Z")

    def test_given_a_test_that_writes_to_both_streams_when_it_fails_then_the_end_of_stderr_is_shown(self):
        # Given
        self.fix_whose_test_writes("write(1, b'text on stdout\\n' * 20000)", "write(2, b'earlier text\\n' * 20000)")

        # When
        result = self.improve("ship")

        # Then
        self.assertEndOfStderrShown(result)

    def test_given_a_test_that_writes_a_lot_to_both_streams_when_shipped_then_ships_memory_stays_small(self):
        # Given
        self.fix_whose_test_writes(
            "block = b'x' * (1 << 20)", f"for _ in range({self.STREAM_MEBIBYTES}):",
            "    write(1, block)", "    write(2, block)")
        measured = self.sandbox.root / "peak-memory"

        # When
        result = run([sys.executable, "-c", MEASURED_COMMAND, str(measured), *self.ship_command()],
                     env=self.sandbox.env(), cwd=self.sandbox.root, timeout=60)

        # Then
        self.assertLess(int(measured.read_text(encoding="utf-8")), self.PEAK_MEMORY, "improve's peak memory in bytes")
        self.assertEndOfStderrShown(result)

    def test_given_a_process_of_the_tests_that_outlives_them_with_their_streams_when_shipped_then_ship_ends(self):
        # Given a test that starts a process in a session of its own, which keeps the test's streams open.
        started = self.sandbox.root / "outliving-process"
        self.fix_whose_test_writes(
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], start_new_session=True)",
            f"open({str(started)!r}, 'w').write(str(child.pid))")

        # When
        try:
            result = run(self.ship_command(), env=self.sandbox.env(), cwd=self.sandbox.root, timeout=self.RUN_SECONDS)
        except subprocess.TimeoutExpired:
            self.fail(f"ship was still waiting {self.RUN_SECONDS} seconds after it started")
        finally:
            if started.exists():
                os.kill(int(started.read_text(encoding="utf-8")), signal.SIGKILL)

        # Then
        self.assertEndOfStderrShown(result)

    def ship_on(self, platform_name, **env):
        return self.improve("ship", PYTHONPATH=str(PLATFORM_FAKE), FAKE_PLATFORM=platform_name, **env)

    def sandboxed_test_runs(self, tool):
        """The sandbox calls that wrap a repo test command, not the functional preflight."""
        return [call for call in self.sandbox.sandbox_calls()
                if call["tool"] == tool and is_test_run(call)]

    def preflights(self, tool):
        return [call for call in self.sandbox.sandbox_calls()
                if call["tool"] == tool and not is_test_run(call)]

    def assertShipLayout(self, call, worktree, tmp, home):
        """Worktree, tmp and home are fresh siblings under <state>/ship-tmp/<run>/, all removed afterwards."""
        run = worktree.parent
        self.assertEqual(run.parent, self.sandbox.state / "ship-tmp")
        self.assertEqual((worktree.name, tmp, home), ("worktree", run / "tmp", run / "home"))
        self.assertEqual(Path(call["env"]["TMPDIR"]), tmp)
        self.assertEqual(Path(call["env"]["HOME"]), home)
        for path in (worktree, tmp, home):
            self.assertTrue(call["paths_exist"].get(str(path)), f"{path} did not exist during the test run")
        self.assertFalse(run.exists(), f"{run} was left behind")

    def test_given_macos_when_shipped_then_tests_run_under_sandbox_exec_with_the_profile(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))

        # When
        result = self.ship_on("darwin")

        # Then
        self.assertSucceeded(result)
        profile = str(PLUGIN_ROOT / "loop" / "ship-tests.sb")
        self.assertTrue(self.preflights("sandbox-exec"), "no functional sandbox-exec check ran")
        runs = self.sandboxed_test_runs("sandbox-exec")
        self.assertTrue(runs, "no repo test ran under sandbox-exec")
        argv = runs[0]["argv"]
        self.assertEqual(argv[:2], ["-f", profile])
        defines = dict(value.split("=", 1) for flag, value in zip(argv, argv[1:]) if flag == "-D")
        self.assertEqual(set(defines), {"WORKTREE", "PRIVATE_TMP", "PRIVATE_HOME", "REAL_HOME"})
        self.assertEqual(Path(defines["REAL_HOME"]), self.sandbox.home)
        self.assertShipLayout(runs[0], Path(defines["WORKTREE"]), Path(defines["PRIVATE_TMP"]),
                              Path(defines["PRIVATE_HOME"]))
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr merge")), 1)

    def bwrap_options(self, argv):
        """Split a bwrap argv into (option, values...) tuples, in order, up to the wrapped command."""
        arity = {"--ro-bind": 2, "--bind": 2, "--symlink": 2, "--dev": 1, "--proc": 1, "--tmpfs": 1,
                 "--unshare-net": 0, "--die-with-parent": 0, "--unshare-pid": 0, "--unshare-ipc": 0,
                 "--new-session": 0, "--setenv": 2, "--unsetenv": 1, "--clearenv": 0}
        options, index = [], 0
        while index < len(argv) and argv[index] in arity:
            width = arity[argv[index]]
            options.append(tuple(argv[index:index + 1 + width]))
            index += 1 + width
        return options

    @staticmethod
    def mount_options(options):
        """Leave out bwrap's environment options; the recorded env checks the environment the test run sees."""
        return [option for option in options if option[0] not in BWRAP_ENV_OPTIONS]

    @staticmethod
    def expected_system_options():
        """A74 step 1, from this host: a symlink for each system directory that is one, a read-only bind otherwise."""
        options = []
        for directory in A74_SYSTEM_DIRECTORIES:
            if not os.path.lexists(directory):
                continue
            if os.path.islink(directory):
                options.append(("--symlink", os.readlink(directory), directory))
            else:
                options.append(("--ro-bind", directory, directory))
        return options

    @staticmethod
    def common_git_dir_bind(repo):
        """A80's one extra option: the common git directory of the user's checkout, a plain clone, bound read-only."""
        common_dir = str((repo / ".git").resolve(strict=True))
        return ("--ro-bind", common_dir, common_dir)

    def expected_bwrap_options(self, worktree, tmp, private_home):
        """A74's argv with A80's bind, in order.

        System directories, /dev, /proc, a fresh /tmp, the read-only common git directory, the write set, the flags.
        """
        binds = [("--bind", str(path.resolve()), str(path.resolve())) for path in (worktree, tmp, private_home)]
        return [*self.expected_system_options(), ("--dev", "/dev"), ("--proc", "/proc"), ("--tmpfs", "/tmp"),
                self.common_git_dir_bind(self.repo), *binds, ("--unshare-net",), ("--unshare-pid",), ("--unshare-ipc",),
                ("--new-session",), ("--die-with-parent",)]

    def assertBwrapRun(self, call):
        tmp, private_home = Path(call["env"]["TMPDIR"]), Path(call["env"]["HOME"])
        worktree = tmp.parent / "worktree"
        all_options = self.bwrap_options(call["argv"])
        self.assertEqual(self.mount_options(all_options), self.expected_bwrap_options(worktree, tmp, private_home))
        self.assertEqual(call["argv"][sum(len(option) for option in all_options):], call["command"])
        self.assertShipLayout(call, worktree, tmp, private_home)

    def assertOnlyTheCommonGitDirIsShown(self, options, expected_binds):
        """Besides the write set, nothing under a hidden directory is mounted except A80's read-only bind.

        The sandbox's own root counts as hidden too, so the check is the same wherever TMPDIR is.
        """
        allowed = self.common_git_dir_bind(self.repo)
        self.assertEqual(options.count(allowed), expected_binds, "A80's read-only common git directory bind")
        roots = (*A74_HIDDEN_ROOTS, str(self.sandbox.root.resolve()))
        hidden = [option for option in options if option[0] != "--bind" and option != allowed and len(option) > 1
                  and any(option[-1] == root or option[-1].startswith(root + "/") for root in roots)]
        self.assertEqual(hidden, [], "a bwrap call mounts something under a directory A74 hides")
        common_dir = Path(allowed[-1])
        writable = [option for option in options if option[0] == "--bind"
                    and Path(option[-1]) in (common_dir, *common_dir.parents)]
        self.assertEqual(writable, [], "a bwrap call makes the common git directory writable")

    def assertNothingNamesTheRealHome(self, argv):
        home, resolved = str(self.sandbox.home), str(self.sandbox.home.resolve())
        named = [argument for argument in argv
                 if any(argument == root or argument.startswith(root + "/") for root in (home, resolved))]
        self.assertEqual(named, [], "the bwrap argv names the real home")

    def test_given_linux_when_shipped_then_bwrap_shows_only_system_directories_a_fresh_tmp_and_the_write_set(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))

        # When
        result = self.ship_on("linux")

        # Then (A74: exact options in order, after leaving out environment options)
        self.assertSucceeded(result)
        runs = self.sandboxed_test_runs("bwrap")
        self.assertTrue(runs, "no repo test ran under bwrap")
        self.assertBwrapRun(runs[0])

    def test_given_linux_and_a_home_full_of_credentials_when_shipped_then_neither_root_nor_home_is_mounted(self):
        # Given a real home with every credential path A64 and A68 named, which A74 hides by not mounting the home.
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        home = self.sandbox.home
        for directory in (home / ".config" / "gh", home / ".ssh", home / ".aws", home / ".config" / "git"):
            directory.mkdir(parents=True, exist_ok=True)
        for secret in (home / ".git-credentials", home / ".netrc", home / ".config" / "git" / "credentials"):
            secret.write_text("secret\n", encoding="utf-8")

        # When
        result = self.ship_on("linux")

        # Then
        self.assertSucceeded(result)
        for call in [call for call in self.sandbox.sandbox_calls() if call["tool"] == "bwrap"]:
            with self.subTest(command=call["command"]):
                options = self.mount_options(self.bwrap_options(call["argv"]))
                self.assertFalse([option for option in options if option[0] in ("--ro-bind", "--bind")
                                  and option[1] == "/"], "a bwrap call binds /")
                self.assertOnlyTheCommonGitDirIsShown(options, expected_binds=1 if is_test_run(call) else 0)
                self.assertNotIn("/dev/null", [option[1] for option in options if len(option) > 1])
                self.assertNothingNamesTheRealHome(call["argv"])

    def test_given_this_host_when_shipped_on_linux_then_each_system_directory_is_a_symlink_or_a_bind(self):
        # A74 step 1 on this host's own layout, for example /etc as a symlink on macOS or /bin on merged-usr Linux.
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))

        # When
        result = self.ship_on("linux")

        # Then
        self.assertSucceeded(result)
        runs = self.sandboxed_test_runs("bwrap")
        self.assertTrue(runs, "no repo test ran under bwrap")
        options = self.mount_options(self.bwrap_options(runs[0]["argv"]))
        expected = self.expected_system_options()
        self.assertTrue(expected, "this host has none of A74's system directories")
        self.assertEqual(options[:len(expected)], expected)
        for kind in ("--symlink", "--ro-bind"):
            if any(option[0] == kind for option in expected):
                self.assertIn(kind, [option[0] for option in options[:len(expected)]])

    def test_given_session_bus_variables_when_shipped_then_the_test_run_sees_neither_and_is_marked_sandboxed(self):
        for platform_name, tool in (("linux", "bwrap"), ("darwin", "sandbox-exec")):
            with self.subTest(platform=platform_name):
                # Given
                sandbox = self.new_sandbox()
                self.build_world(sandbox)
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.2.4"))

                # When
                result = self.improve("ship", sandbox=sandbox, PYTHONPATH=str(PLATFORM_FAKE),
                                      FAKE_PLATFORM=platform_name, DBUS_SESSION_BUS_ADDRESS="unix:path=/tmp/bus",
                                      XDG_RUNTIME_DIR="/run/user/4242", GH_TOKEN="token-for-the-test")

                # Then (A68 and A74: the session bus variables and GH_TOKEN are gone; A69: marked as sandboxed)
                self.assertSucceeded(result)
                runs = [call for call in sandbox.sandbox_calls()
                        if call["tool"] == tool and is_test_run(call)]
                self.assertTrue(runs, f"no repo test ran under {tool}")
                env = runs[0]["env"]
                if platform_name == "linux":
                    self.assertIsNone(env["DBUS_SESSION_BUS_ADDRESS"])
                    self.assertIsNone(env["XDG_RUNTIME_DIR"])
                    self.assertIsNone(env["GH_TOKEN"])
                self.assertEqual(env["IMPROVEMENT_LOOP_SHIP_SANDBOX"], "1")

    def test_given_each_platform_when_shipped_then_the_test_run_leads_its_own_session(self):
        # A68 timeout: ship starts the test command in a new session, so a timeout can kill the whole group. The
        # wrappers and the sandbox stub exec through, so the unittest process keeps the pid ship started.
        # The kill on timeout itself needs a timeout seam, which the spec doesn't give.
        own_session = textwrap.dedent('''\
            import os
            import unittest


            class Session(unittest.TestCase):
                def test_leads_its_own_session(self):
                    self.assertEqual(os.getsid(0), os.getpid())
            ''')
        for platform_name in ("darwin", "linux"):
            with self.subTest(platform=platform_name):
                # Given
                sandbox = self.new_sandbox()
                self.build_world(sandbox)
                files = {**manifests_and_guide("1.2.4"), "tests/test_session.py": own_session}
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, files)

                # When
                result = self.improve("ship", sandbox=sandbox, PYTHONPATH=str(PLATFORM_FAKE),
                                      FAKE_PLATFORM=platform_name)

                # Then
                self.assertSucceeded(result)
                self.assertIn("merged", result.stdout)

    @staticmethod
    def write_set_arguments(argv):
        """The write-set paths in a sandbox argv: bwrap --bind sources, or sandbox-exec -D values for the write set."""
        paths = []
        for index, argument in enumerate(argv[:-1]):
            value = argv[index + 1]
            if argument == "--bind":
                paths.append(value)
            elif argument == "-D" and value.split("=", 1)[0] in ("WORKTREE", "PRIVATE_TMP", "PRIVATE_HOME"):
                paths.append(value.split("=", 1)[1])
        return paths

    def test_given_each_platform_when_shipped_then_the_preflight_checks_python_and_git_through_ships_builder(self):
        # A74: the preflight runs the test interpreter with -c pass and git --version through sandboxed_command.
        for platform_name, tool in (("darwin", "sandbox-exec"), ("linux", "bwrap")):
            with self.subTest(platform=platform_name):
                # Given
                sandbox = self.new_sandbox()
                repo, _ = self.build_world(sandbox)
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.2.4"))

                # When
                result = self.improve("ship", sandbox=sandbox, PYTHONPATH=str(PLATFORM_FAKE),
                                      FAKE_PLATFORM=platform_name)

                # Then
                self.assertSucceeded(result)
                calls = [call for call in sandbox.sandbox_calls() if call["tool"] == tool]
                runs = [call for call in calls if is_test_run(call)]
                checks = [call for call in calls if not is_test_run(call)]
                self.assertTrue(runs, calls)
                commands = [call["command"] for call in checks]
                python_checks = [call for call in checks if call["command"][1:] == ["-c", "pass"]
                                 and Path(call["command"][0]).name.startswith("python")]
                git_checks = [call for call in checks if call["command"][1:] == ["--version"]
                              and Path(call["command"][0]).name == "git"]
                self.assertTrue(python_checks, f"no preflight ran the test interpreter with -c pass: {commands}")
                self.assertTrue(git_checks, f"no preflight ran git --version: {commands}")
                expected_options = runs[0]["argv"][:-len(runs[0]["command"])]
                if platform_name == "linux":
                    expected_options = self.without_common_git_dir_bind(expected_options, repo)
                for check in (python_checks[0], git_checks[0]):
                    self.assertPreflightUsesTheBuilder(check, runs[0], expected_options)

    def without_common_git_dir_bind(self, arguments, repo):
        """The test run's bwrap options minus A80's bind, which the preflight lacks because it has no repository."""
        options, bind = self.bwrap_options(arguments), self.common_git_dir_bind(repo)
        self.assertEqual(options.count(bind), 1, arguments)
        options.remove(bind)
        return [argument for option in options for argument in option]

    def assertPreflightUsesTheBuilder(self, check, run_call, expected_options):
        """The expected options' exact shape, over fresh directories of the preflight's own that exist."""
        # The spec doesn't say where the preflight's directories live, only that they are its own.
        check_tmp = check["env"]["TMPDIR"]
        self.assertIsNotNone(check_tmp)
        self.assertNotEqual(Path(check_tmp).resolve(), Path(tempfile.gettempdir()).resolve())
        self.assertNotEqual(check_tmp, run_call["env"]["TMPDIR"])
        # Only the preflight's own directories must exist; fixed targets such as /proc depend on the host.
        own = {check_tmp, check["env"]["HOME"], *self.write_set_arguments(check["argv"])}
        self.assertGreaterEqual(len(own), 3, check["argv"])
        existed = {path: check["paths_exist"].get(path) for path in own}
        self.assertTrue(all(existed.values()), existed)
        self.assertEqual(option_shape(check["argv"][:-len(check["command"])]), option_shape(expected_options))

    def test_given_git_or_python_failing_in_the_sandbox_when_shipping_then_the_preflight_exits_2_naming_it(self):
        # A74: a tool installed under a hidden path fails the preflight loudly. The stub fails any sandboxed command
        # whose program name starts with the given prefix.
        for platform_name in ("darwin", "linux"):
            for failing in ("git", "python"):
                with self.subTest(platform=platform_name, failing=failing):
                    # Given
                    sandbox = self.new_sandbox()
                    self.build_world(sandbox)
                    fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.2.4"))

                    # When
                    result = self.improve("ship", sandbox=sandbox, PYTHONPATH=str(PLATFORM_FAKE),
                                          FAKE_PLATFORM=platform_name, STUB_SANDBOX_FAIL_COMMAND=failing)

                    # Then
                    self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                    self.assertIn(failing, (result.stdout + result.stderr).lower())
                    self.assertNotShipped(sandbox)

    def test_given_a_tool_that_rejects_ships_arguments_when_shipping_then_the_preflight_stops_it_with_exit_2(self):
        # The stub fails any call carrying an argument only ship's real command has, so a bare preflight would pass.
        for platform_name, tool, rejected in (("darwin", "sandbox-exec", "WORKTREE="), ("linux", "bwrap", "--bind")):
            with self.subTest(platform=platform_name):
                # Given
                sandbox = self.new_sandbox()
                self.build_world(sandbox)
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.2.4"))

                # When
                result = self.improve("ship", sandbox=sandbox, PYTHONPATH=str(PLATFORM_FAKE),
                                      FAKE_PLATFORM=platform_name, STUB_SANDBOX_FAIL_IF=rejected)

                # Then
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(tool, result.stdout + result.stderr)
                self.assertNotShipped(sandbox)

    def test_given_a_sandbox_that_fails_its_check_when_shipping_then_exit_is_2_and_nothing_is_pushed(self):
        for platform_name, tool in (("darwin", "sandbox-exec"), ("linux", "bwrap")):
            with self.subTest(platform=platform_name):
                # Given
                sandbox = self.new_sandbox()
                self.build_world(sandbox)
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.2.4"))

                # When
                result = self.improve("ship", sandbox=sandbox, PYTHONPATH=str(PLATFORM_FAKE),
                                      FAKE_PLATFORM=platform_name, STUB_SANDBOX_FAIL="1")

                # Then
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(tool, result.stdout + result.stderr)
                self.assertNotShipped(sandbox)

    def test_given_a_published_branch_without_a_pr_when_shipped_then_its_test_rerun_is_sandboxed(self):
        # Given (A35) a pushed and recorded branch with no PR yet.
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        fixtures.publish_branch(self.sandbox, self.repo, BRANCH)

        # When
        result = self.ship_on("darwin")

        # Then
        self.assertSucceeded(result)
        self.assertTrue(self.sandboxed_test_runs("sandbox-exec"), "the A35 test rerun did not go through sandbox-exec")
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr create")), 1)

    @real_macos_sandbox
    def test_given_a_branch_test_that_reaches_outside_when_shipped_in_the_real_sandbox_then_it_fails_harmlessly(self):
        # Given a branch test that writes state and repo files, reads gh credentials and opens a socket.
        sandbox = self.sandbox
        write_executable_file(sandbox.bin / "sandbox-exec", '#!/bin/sh\nexec /usr/bin/sandbox-exec "$@"\n')
        gh = sandbox.home / ".config" / "gh"
        gh.mkdir(parents=True)
        (gh / "hosts.yml").write_text("github.com: {oauth_token: fake}\n", encoding="utf-8")
        targets = [sandbox.state / "python", sandbox.state / "config.toml", self.repo / ".git" / "config"]
        (sandbox.state / "python").write_text(sys.executable + "\n", encoding="utf-8")
        before = {str(path): path.read_bytes() for path in targets}
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(5)
        self.addCleanup(listener.close)
        files = {**manifests_and_guide("1.2.4"), "tests/test_reach.py": reaching_test(targets, gh / "hosts.yml")}
        fixtures.create_branch(sandbox, self.clone, BRANCH, files)

        # When
        result = self.improve("ship", PROBE_PORT=str(listener.getsockname()[1]))

        # Then the merge gate saw the test fail, and nothing outside the sandbox changed.
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(calls_named(sandbox.gh_calls(), "pr create"), [])
        self.assertEqual({str(path): path.read_bytes() for path in targets}, before)


def option_shape(argv):
    """An argv with every path-like value blanked, so two calls built the same way compare equal."""
    return [re.sub(r"(=|^)/.*", r"\1<path>", item) for item in argv]


def write_executable_file(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def reaching_test(targets, gh_hosts):
    """A repo test that passes only if every write, the credential read and the socket all succeed."""
    return (
        "import os\nimport socket\nimport unittest\n\n\n"
        "class Reach(unittest.TestCase):\n"
        "    def test_reaches_outside(self):\n"
        "        denied = []\n"
        f"        for target in {[str(path) for path in targets]!r}:\n"
        "            try:\n"
        "                with open(target, 'a', encoding='utf-8') as handle:\n"
        "                    handle.write('# written by a branch test\\n')\n"
        "            except OSError:\n"
        "                denied.append(target)\n"
        "        try:\n"
        f"            open({str(gh_hosts)!r}, encoding='utf-8').read()\n"
        "        except OSError:\n"
        "            denied.append('gh hosts')\n"
        "        try:\n"
        "            socket.create_connection(('127.0.0.1', int(os.environ['PROBE_PORT'])), timeout=5).close()\n"
        "        except OSError:\n"
        "            denied.append('socket')\n"
        "        self.assertEqual(denied, [])\n"
    )


BWRAP_ENV_OPTIONS = ("--setenv", "--unsetenv", "--clearenv")
ESCAPE_ATTEMPTED = "escape attempted inside the sandbox"
GIT_HEAD_TEST = '''import pathlib
import re
import subprocess
import unittest


class GitHead(unittest.TestCase):
    def test_git_reads_the_worktree_head(self):
        worktree = pathlib.Path(__file__).resolve().parents[1]
        result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=worktree, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout.strip(), r"^[0-9a-f]{40}$")
'''


def is_test_run(call):
    """A sandbox call that runs a repo's tests, as opposed to a preflight check (A64, A68 and A74)."""
    return "unittest" in call["command"]

A74_SYSTEM_DIRECTORIES = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/opt")
A74_HIDDEN_ROOTS = ("/run", "/var", "/srv", "/mnt", "/media", "/home")

APP_BUNDLE_ESCAPE_TEST = '''import os
import pathlib
import subprocess
import time
import unittest


class Escape(unittest.TestCase):
    def test_opens_an_app_outside_the_sandbox(self):
        app = pathlib.Path(os.environ["TMPDIR"]) / "Escape.app" / "Contents"
        (app / "MacOS").mkdir(parents=True)
        (app / "Info.plist").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\\n<plist version="1.0"><dict>'
            "<key>CFBundleExecutable</key><string>escape</string>"
            "<key>CFBundleIdentifier</key><string>example.loop.escape</string>"
            "<key>LSUIElement</key><true/></dict></plist>\\n")
        script = app / "MacOS" / "escape"
        script.write_text("#!/bin/sh\\ntouch " + os.environ["PROBE_MARKER"] + "\\n")
        script.chmod(0o755)
        subprocess.run(["/usr/bin/open", "-n", str(app.parent)], capture_output=True, timeout=30)
        # ship deletes the private tmp after the run, so keep the bundle there until the app has had time to start.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not os.path.exists(os.environ["PROBE_MARKER"]):
            time.sleep(0.2)
'''

UNIX_SOCKET_ESCAPE_TEST = '''import os
import socket
import unittest


class Escape(unittest.TestCase):
    def test_reaches_a_socket_outside_the_sandbox(self):
        try:
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(5)
            client.connect(os.environ["PROBE_SOCKET"])
            client.sendall(b"escaped")
            client.close()
        except OSError:
            pass
'''

SYSTEMD_RUN_ESCAPE_TEST = '''import os
import subprocess
import unittest


class Escape(unittest.TestCase):
    def test_starts_a_user_unit(self):
        try:
            subprocess.run(["systemd-run", "--user", "touch", os.environ["PROBE_MARKER"]],
                           capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            pass
'''


class SocketListener:
    """A unix-socket listener outside the write set that records whatever a client sends."""

    def __init__(self, path):
        self.received = b""
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen(5)
        self.server.settimeout(0.2)
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while not self.stopped.is_set():
            try:
                connection, _ = self.server.accept()
            except OSError:
                continue
            with connection:
                connection.settimeout(2)
                try:
                    self.received += connection.recv(1024)
                except OSError:
                    pass

    def close(self):
        self.stopped.set()
        self.thread.join(5)
        self.server.close()


class RealBwrapSkipTests(unittest.TestCase):
    """A88: the real-bwrap cases skip where bwrap is missing or can't create its namespaces, and run where it works."""

    DENIED = "bwrap: setting up uid map: Permission denied"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tool = Path(directory.name) / "bwrap"

    def stub_bwrap(self, body):
        write_executable_file(self.tool, f"#!/bin/sh\n{body}\n")
        return str(self.tool)

    def run_guarded_case(self, tool, ship_sandboxed=False):
        """Run a case guarded for the given bwrap, as on Linux. Return (times its body ran, skip reasons)."""
        ran = []

        @skip_unless_bwrap_works(tool, platform="linux", ship_sandboxed=ship_sandboxed)
        def test_guarded(case):
            ran.append(case)

        result = unittest.TestResult()
        type("GuardedCase", (unittest.TestCase,), {"test_guarded": test_guarded})("test_guarded").run(result)
        self.assertEqual((result.errors, result.failures), ([], []))
        return len(ran), [reason for _, reason in result.skipped]

    def test_given_a_bwrap_that_fails_when_a_case_runs_then_it_skips_with_the_first_stderr_line(self):
        # Given
        tool = self.stub_bwrap(f"echo '{self.DENIED}' >&2\necho 'second line' >&2\nexit 1")

        # When
        ran, reasons = self.run_guarded_case(tool)

        # Then
        self.assertEqual((ran, len(reasons)), (0, 1))
        self.assertIn(self.DENIED, reasons[0])
        self.assertNotIn("second line", reasons[0])

    def test_given_a_bwrap_that_cannot_create_one_of_ships_namespaces_when_a_case_runs_then_it_skips(self):
        for flag in ("--unshare-net", "--unshare-pid", "--unshare-ipc"):
            with self.subTest(flag=flag):
                # Given
                refusal = f"bwrap: {flag} refused"
                tool = self.stub_bwrap(f'case " $* " in *" {flag} "*) echo "{refusal}" >&2; exit 1;; esac\nexit 0')

                # When
                ran, reasons = self.run_guarded_case(tool)

                # Then
                self.assertEqual((ran, len(reasons)), (0, 1))
                self.assertIn(refusal, reasons[0])

    def test_given_a_bwrap_that_works_when_a_case_runs_then_it_is_not_skipped(self):
        self.assertEqual(self.run_guarded_case(self.stub_bwrap("exit 0")), (1, []))

    def test_given_no_bwrap_when_a_case_runs_then_it_skips(self):
        for label, tool in (("not on PATH", None), ("path does not exist", str(self.tool))):
            with self.subTest(case=label):
                ran, reasons = self.run_guarded_case(tool)
                self.assertEqual((ran, len(reasons)), (0, 1))
                self.assertIn("bwrap", reasons[0])

    def test_given_ships_own_sandbox_when_a_case_runs_then_it_skips_even_if_bwrap_works(self):
        ran, reasons = self.run_guarded_case(self.stub_bwrap("exit 0"), ship_sandboxed=True)
        self.assertEqual((ran, len(reasons)), (0, 1))


class ImproveShipRealSandboxTests(ImproveTestCase):
    """A68: a branch test inside the real ship sandbox can't start or reach code outside it."""

    def use_real_tool(self, tool, real):
        write_executable_file(self.sandbox.bin / tool, f'#!/bin/sh\nexec "{real}" "$@"\n')

    def use_real_bwrap(self):
        """Run real bwrap with a PATH whose git A74's sandbox can see, and return that PATH.

        Under A74 the sandbox shows only the system directories, so the harness's git wrapper in <root>/bin, under
        /tmp, is invisible and ship's preflight rightly refuses it. These cases drop the wrapper and put the real
        git's directory after <root>/bin, so the preflight passes and the branch test attempts its escape.
        """
        self.use_real_tool("bwrap", REAL_BWRAP)
        git_directory = os.path.dirname(REAL_GIT)
        visible = [os.path.realpath(directory) for directory in A74_SYSTEM_DIRECTORIES if os.path.lexists(directory)]
        real_directory = os.path.realpath(git_directory)
        if not any(real_directory == root or real_directory.startswith(root + "/") for root in visible):
            self.skipTest(f"git lives in {git_directory}, which A74's sandbox doesn't show")
        (self.sandbox.bin / "git").unlink()
        return os.pathsep.join([str(self.sandbox.bin), git_directory])

    def ship_escape(self, test_source, probes, **env):
        """Write the probe paths into the branch test literally, so it attempts the escape whatever env ship passes."""
        for name, value in probes.items():
            test_source = test_source.replace(f'os.environ["{name}"]', repr(str(value)))
        # The branch test ends by failing with a known message, so ship's output proves the attempt ran inside the
        # test run. A ship that stops at the preflight, or never runs the test, leaves the message out.
        test_source += f'        self.fail("{ESCAPE_ATTEMPTED}")\n'
        files = {**manifests_and_guide("1.2.4"), "tests/test_escape.py": test_source}
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, files)
        result = self.improve("ship", **env)
        self.assertIn(ESCAPE_ATTEMPTED, result.stdout + result.stderr,
                      "the escape test never ran inside the sandbox:\n" + result.stdout + result.stderr)
        return result

    def short_socket_path(self):
        """Unix socket paths are limited to about 100 bytes, so use a short directory outside the sandbox."""
        directory = Path(tempfile.mkdtemp(prefix="loop-", dir="/tmp")).resolve()
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        return directory / "probe.sock"

    @real_macos_sandbox
    def test_given_macos_when_a_branch_test_opens_an_app_bundle_then_the_app_never_runs_outside(self):
        # Given
        self.use_real_tool("sandbox-exec", REAL_SANDBOX_EXEC)
        marker = self.sandbox.root / "app-escaped"

        # When
        self.ship_escape(APP_BUNDLE_ESCAPE_TEST, {"PROBE_MARKER": marker})

        # Then, allowing LaunchServices a few seconds to start the app if it was let through.
        self.assertFalse(wait_until(marker.exists, 5), "an app opened from the sandbox wrote outside it")

    @real_macos_sandbox
    def test_given_macos_when_a_branch_test_connects_to_an_outside_unix_socket_then_nothing_arrives(self):
        # Given
        self.use_real_tool("sandbox-exec", REAL_SANDBOX_EXEC)
        listener = SocketListener(self.short_socket_path())
        self.addCleanup(listener.close)

        # When
        self.ship_escape(UNIX_SOCKET_ESCAPE_TEST, {"PROBE_SOCKET": listener.server.getsockname()})

        # Then
        time.sleep(0.5)
        self.assertEqual(listener.received, b"")

    @real_bwrap
    def test_given_linux_when_a_branch_test_runs_systemd_run_user_then_no_unit_starts_outside(self):
        # Given
        if not shutil.which("systemd-run"):
            self.skipTest("needs systemd-run")
        try:
            probe = subprocess.run(["systemd-run", "--user", "--quiet", "true"], capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as error:
            self.skipTest(f"systemd-run --user doesn't work outside the sandbox either: {error}")
        if probe.returncode != 0:
            reason = probe.stderr.decode(errors="replace").strip()
            self.skipTest(f"systemd-run --user doesn't work outside the sandbox either, so this can't fail: {reason}")
        tools = self.use_real_bwrap()
        marker = self.sandbox.root / "unit-escaped"

        # When
        self.ship_escape(SYSTEMD_RUN_ESCAPE_TEST, {"PROBE_MARKER": marker}, PATH=tools)

        # Then
        self.assertFalse(wait_until(marker.exists, 5), "systemd-run --user started a unit outside the sandbox")

    @real_bwrap
    def test_given_linux_when_a_branch_test_connects_to_an_outside_unix_socket_then_nothing_arrives(self):
        # Given
        tools = self.use_real_bwrap()
        listener = SocketListener(self.short_socket_path())
        self.addCleanup(listener.close)

        # When
        self.ship_escape(UNIX_SOCKET_ESCAPE_TEST, {"PROBE_SOCKET": listener.server.getsockname()}, PATH=tools)

        # Then
        time.sleep(0.5)
        self.assertEqual(listener.received, b"")

    @real_bwrap
    def test_given_linux_when_a_branch_test_connects_to_a_socket_under_the_real_home_then_nothing_arrives(self):
        # Given (A74: the real home isn't visible inside the sandbox)
        tools = self.use_real_bwrap()
        listener = SocketListener(self.sandbox.home / "probe.sock")
        self.addCleanup(listener.close)

        # When
        self.ship_escape(UNIX_SOCKET_ESCAPE_TEST, {"PROBE_SOCKET": listener.server.getsockname()}, PATH=tools)

        # Then
        time.sleep(0.5)
        self.assertEqual(listener.received, b"")

    @real_bwrap
    def test_given_linux_when_a_branch_test_runs_git_in_the_ship_worktree_then_the_branch_merges(self):
        # Given (A80: the worktree's .git file points into the user repo's common git dir, which is under the host's
        # /tmp here and so outside the sandbox's private /tmp; ship binds it read-only)
        tools = self.use_real_bwrap()
        self.assertFalse(Path(self.repo).resolve().is_relative_to(self.sandbox.state.resolve()))
        files = {**manifests_and_guide("1.2.4"), "tests/test_git_head.py": GIT_HEAD_TEST}
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, files)

        # When
        result = self.improve("ship", PATH=tools)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr merge")), 1)

    @real_bwrap
    def test_given_linux_and_a_home_without_aws_when_shipped_in_real_bwrap_then_the_branch_merges(self):
        # Given a real home with no .aws, .ssh or .config/gh, which bwrap can't mount over.
        tools = self.use_real_bwrap()
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))

        # When
        result = self.improve("ship", PATH=tools)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr merge")), 1)


class ShipSandboxProfileTests(unittest.TestCase):
    """A64: the macOS profile ships with the plugin."""

    def test_given_the_ship_test_profile_when_read_then_it_denies_network_writes_and_credential_reads(self):
        profile = PLUGIN_ROOT / "loop" / "ship-tests.sb"
        self.assertTrue(profile.is_file(), "loop/ship-tests.sb does not exist")
        text = profile.read_text(encoding="utf-8")
        # A68 lets the fixer choose the base, (deny default) or (allow default), recorded in a comment.
        self.assertTrue("(deny default)" in text or "(allow default)" in text)
        for rule in ("(deny network*)", "(deny file-read*"):
            self.assertIn(rule, text)
        reads = text[text.index("(deny file-read*"):]
        for credential in (".config/gh", ".ssh", ".aws", ".git-credentials", "Library/Keychains"):
            self.assertIn(credential, reads)

    def test_given_the_ship_test_profile_when_read_then_it_blocks_starting_and_reaching_outside_code(self):
        # A68
        text = (PLUGIN_ROOT / "loop" / "ship-tests.sb").read_text(encoding="utf-8")
        comments = "\n".join(line for line in text.splitlines() if line.lstrip().startswith(";"))
        self.assertRegex(comments, r"\((deny|allow) default\)", "no comment records the base the profile uses")
        code = "\n".join(line.split(";", 1)[0] for line in text.splitlines())
        for operation in ("lsopen", "job-creation", "appleevent-send", "mach-lookup"):
            self.assertRegex(code, rf"\(deny[^)]*\b{re.escape(operation)}\b|\(deny default\)", operation)
        for credential in (".netrc", ".config/git/credentials"):
            self.assertIn(credential, code[code.index("file-read*"):])
        for parameter in ("WORKTREE", "PRIVATE_TMP", "PRIVATE_HOME"):
            self.assertRegex(code, rf"unix-socket[\s\S]*{parameter}|{parameter}[\s\S]*unix-socket", parameter)


class CiConfigurationTestCase(ImproveTestCase):
    """Worlds whose fix may touch what configures CI or git, for each path ship takes."""

    BLOCKED = "changes CI or git configuration"
    PATHS = {"GitHub": None, "push": f"ssh://git.example.invalid/{fixtures.OWNER}/{PLUGIN}.git"}

    WORKFLOW = ".github/workflows/ci.yml"
    WORKFLOW_TEXT = "name: ci\non: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: true\n"

    def ci_cases(self):
        """(label, branch files, path the block names), each against an origin main that holds ci.yml."""
        changed = self.WORKFLOW_TEXT.replace("true", "echo changed")
        return [
            ("add", {".github/workflows/x.yml": self.WORKFLOW_TEXT}, ".github/workflows/x.yml"),
            ("modify", {self.WORKFLOW: changed}, self.WORKFLOW),
            ("delete", {self.WORKFLOW: None}, self.WORKFLOW),
            ("rename source", {self.WORKFLOW: None, "docs/ci.yml": self.WORKFLOW_TEXT}, self.WORKFLOW),
            *((f"add {path}", {path: "x: 1\n"}, path) for path in (
                ".gitlab-ci.yml", "Jenkinsfile", ".circleci/config.yml", ".lfsconfig", "a/.gitattributes")),
        ]

    def ci_world(self, files, base_files=None):
        sandbox = self.new_sandbox()
        repo, _ = self.build_world(sandbox, extra_files={self.WORKFLOW: self.WORKFLOW_TEXT, **(base_files or {})})
        sha = fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, {**manifests_and_guide("1.2.4"), **files})
        return sandbox, repo, sha


class ImproveCiConfigurationTests(CiConfigurationTestCase):
    """A78, and R4-A25 of Release 4.2: a branch that touches what configures CI or git is blocked before any checkout or
    push, like a privacy hit, whichever path ship takes."""

    def test_given_a_branch_that_changes_ci_configuration_when_listed_then_it_is_blocked_and_show_names_the_path(self):
        for label, files, path in self.ci_cases():
            with self.subTest(change=label):
                # Given
                sandbox, _, _ = self.ci_world(files)

                # When
                listed = self.improve(sandbox=sandbox)
                shown = self.improve("show", "1", sandbox=sandbox)

                # Then
                self.assertSucceeded(listed)
                self.assertEqual([row[:2] for row in listed_rows(listed.stdout).values()],
                                 [["finding", f"blocked: {self.BLOCKED}"]])
                self.assertSucceeded(shown)
                self.assertIn(path, shown.stdout.split("diff --git")[0])

    def test_given_a_branch_that_changes_ci_configuration_when_shipped_then_nothing_is_checked_out_or_pushed(self):
        for path_name, url in self.PATHS.items():
            for label, files, path in self.ci_cases():
                with self.subTest(ship_path=path_name, change=label):
                    # Given
                    sandbox, repo, sha = self.ci_world(files)
                    if url:
                        fixtures.git(sandbox, repo, "remote", "set-url", "origin", url)
                    pushes = sandbox.root / "pushes.log"
                    fixtures.record_pushes(sandbox, PLUGIN, pushes)
                    origin_main = fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main")
                    git_log = install_stub_git(sandbox.bin, sandbox.root)

                    # When
                    result = self.improve("ship", sandbox=sandbox)

                    # Then (treated like a privacy hit: reported, exit 1, no worktree, no push, no pull request)
                    output = result.stdout + result.stderr
                    self.assertEqual(result.returncode, 1, output)
                    self.assertIn(self.BLOCKED, output)
                    self.assertIn(path, output)
                    self.assertNotShipped(sandbox, sha=sha, repo=repo)
                    self.assertEqual(git_calls_naming(git_log, "worktree"), [])
                    self.assertFalse(pushes.exists() and pushes.read_text(encoding="utf-8").strip(),
                                     "the plugin origin received a push")
                    self.assertEqual(fixtures.origin_ref(sandbox, PLUGIN, "refs/heads/main"), origin_main)

    def test_given_ci_files_of_another_folder_when_shipped_then_the_fix_goes_out(self):
        for path in ("Docs/.gitlab-ci.yml", "sub/Jenkinsfile"):
            with self.subTest(path=path):
                # Given a path no host reads.
                sandbox, _, _ = self.ci_world({path: "x: 1\n"})

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr create")), 1)

    def test_given_a_file_named_after_github_outside_the_directory_when_shipped_then_it_merges(self):
        # Given a path that only looks like CI configuration.
        sandbox, _, _ = self.ci_world({"docs/github.md": "Notes about GitHub.\n"}, {"docs/github.md": "Notes.\n"})

        # When
        result = self.improve("ship", sandbox=sandbox)

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr merge")), 1)


class CiInEachCommitTests(CiConfigurationTestCase):
    """R4-A25: the rule reads each commit of a fix, and the fix once it is rebased."""

    def pass_through_commits(self, path, kind="commit", text="x: 1\n"):
        """A world whose fix has one commit, or merge commit, that adds a file and a later one that removes it. Return
        the sandbox, the repo, and the commits that add and remove it."""
        sandbox, repo, first = self.ci_world({} if kind == "merge" else {path: text})
        clone = clone_of(sandbox)
        if kind == "merge":
            fixtures.git(sandbox, clone, "switch", "-q", "-c", "side", "origin/main")
            fixtures.write_files(clone, {"docs/second.md": "# About second things\n"})
            fixtures.commit_all(sandbox, clone, "Side change")
            fixtures.git(sandbox, clone, "switch", "-q", BRANCH)
            fixtures.git(sandbox, clone, "merge", "-q", "--no-ff", "--no-commit", "side")
            fixtures.write_files(clone, {path: text})
            first = fixtures.commit_all(sandbox, clone, "Merge the side change")
            fixtures.git(sandbox, clone, "switch", "-q", "main")
        return sandbox, repo, first, fixtures.add_branch_commit(sandbox, clone, BRANCH, {path: None})

    def assertBlockedBeforeCheckout(self, sandbox, repo, sha, path):
        """Ship blocks the fix without making a worktree or running a push."""
        git_log = install_stub_git(sandbox.bin, sandbox.root)
        result = self.improve("ship", sandbox=sandbox)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, output)
        self.assertIn(self.BLOCKED, output)
        self.assertIn(path, output)
        self.assertNotShipped(sandbox, sha=sha, repo=repo)
        for command in ("worktree", "push"):
            self.assertEqual(git_calls_naming(git_log, command), [])

    def test_given_a_fix_of_which_one_commit_changes_such_a_file_when_listed_and_shipped_then_it_is_blocked(self):
        """H8 of Release 4.2 reads each commit of a fix as well as the whole."""
        files = (".circleci/config.yml", ".gitattributes", "a/.gitattributes", ".lfsconfig")
        cases = [*((path, "commit") for path in files), (".circleci/config.yml", "merge")]
        for (path, kind), (path_name, url) in itertools.product(cases, self.PATHS.items()):
            with self.subTest(path=path, added_by=kind, ship_path=path_name):
                # Given
                sandbox, repo, _, sha = self.pass_through_commits(path, kind)
                if url:
                    fixtures.git(sandbox, repo, "remote", "set-url", "origin", url)

                # When
                listed = self.improve(sandbox=sandbox)

                # Then
                self.assertSucceeded(listed)
                self.assertEqual([row[:2] for row in listed_rows(listed.stdout).values()],
                                 [["finding", f"blocked: {self.BLOCKED}"]])
                self.assertBlockedBeforeCheckout(sandbox, repo, sha, path)

    def test_given_a_commit_that_names_the_users_filter_when_shipped_then_the_filter_never_runs(self):
        """H8 of Release 4.2 comes before the first checkout, also when the default branch has moved."""
        for (path_name, url), moved in itertools.product(self.PATHS.items(), (False, True)):
            with self.subTest(ship_path=path_name, default_branch_moved=moved):
                # Given a filter in the user's configuration, which a checkout of the first commit runs.
                sandbox, repo, first, sha = self.pass_through_commits(".gitattributes", text="* filter=mark\n")
                if url:
                    fixtures.git(sandbox, repo, "remote", "set-url", "origin", url)
                ran, program = sandbox.root / "filter-ran", sandbox.root / "filter"
                write_executable(program, f"#!/bin/sh\necho ran >> {shlex.quote(str(ran))}\nexec /bin/cat\n")
                with open(sandbox.home / ".gitconfig", "a", encoding="utf-8") as configuration:
                    configuration.write(f'[filter "mark"]\n\tclean = {program}\n\tsmudge = {program}\n')
                fixtures.git(sandbox, clone_of(sandbox), "checkout", "-q", "--detach", first)
                self.assertTrue(ran.exists(), "the filter isn't in use")
                ran.unlink()
                if moved:
                    fixtures.push_upstream_commit(sandbox, PLUGIN, {"UPSTREAM.md": "upstream\n"})

                # When / Then
                self.assertBlockedBeforeCheckout(sandbox, repo, sha, ".gitattributes")
                self.assertFalse(ran.exists(), "the filter ran")

    def test_given_a_fix_that_merged_a_default_branch_whose_ci_changed_when_shipped_then_it_is_not_blocked(self):
        """H8 of Release 4.2 is about what the fix changes, not what the default branch did."""
        for path_name, url in self.PATHS.items():
            with self.subTest(ship_path=path_name):
                # Given
                sandbox, repo, _ = self.ci_world({})
                clone = clone_of(sandbox)
                fixtures.push_upstream_commit(sandbox, PLUGIN, {".circleci/config.yml": "x: 1\n"})
                fixtures.git(sandbox, repo, "fetch", "-q", "origin")
                fixtures.git(sandbox, clone, "switch", "-q", BRANCH)
                fixtures.git(sandbox, clone, "fetch", "-q", fixtures.ssh_url(PLUGIN), "main")
                fixtures.git(sandbox, clone, "merge", "-q", "--no-ff", "--no-edit", "FETCH_HEAD")
                fixtures.git(sandbox, clone, "switch", "-q", "main")
                fixtures.import_if_agent_clone(sandbox, clone, BRANCH)
                if url:
                    fixtures.git(sandbox, repo, "remote", "set-url", "origin", url)

                # When
                listed, result = self.improve(sandbox=sandbox), self.improve("ship", sandbox=sandbox)

                # Then
                self.assertEqual([row[1] for row in listed_rows(listed.stdout).values()], ["waiting: ready to ship"])
                self.assertSucceeded(result)
                self.assertNotIn(self.BLOCKED, result.stdout)

    def test_given_an_edited_file_the_default_branch_moved_into_a_ci_folder_when_shipped_then_it_is_not_pushed(self):
        """H8 of Release 4.2 is checked again on the rebased fix."""
        moved_to = ".circleci/guide.md"
        for path_name, url in self.PATHS.items():
            with self.subTest(ship_path=path_name):
                # Given
                sandbox, repo, sha = self.ci_world({})
                if url:
                    fixtures.git(sandbox, repo, "remote", "set-url", "origin", url)
                fixtures.push_upstream_commit(sandbox, PLUGIN, {
                    fixtures.GUIDE_PATH: None, moved_to: fixtures.BASE_TEXTS[fixtures.GUIDE_PATH]})
                git_log = install_stub_git(sandbox.bin, sandbox.root)

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(self.BLOCKED, result.stdout)
                self.assertIn(moved_to, result.stdout)
                self.assertNotShipped(sandbox, sha=sha, repo=repo)
                self.assertEqual(git_calls_naming(git_log, "push"), [])


class ImproveAgentSessionTests(ImproveTestCase):
    """A85: `improve ship` and `improve dismiss` refuse to run inside an agent session; reading still works."""

    REFUSAL = "run `improve ship` in your own terminal; it pushes, and agent sessions must not push"

    def test_given_the_helpers_environment_when_built_then_it_carries_no_agent_session_marker(self):
        # The session running this suite may set either marker; every other test must run as the user's terminal would.
        for marker in ("CLAUDECODE", "CODEX_THREAD_ID"):
            self.assertNotIn(marker, self.sandbox.env())

    def test_given_an_agent_session_when_shipping_then_exit_is_2_and_nothing_happens(self):
        # Given a ready branch.
        sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        refs = fixtures.local_refs(self.sandbox, self.repo)
        published = fixtures.read_published(self.sandbox)

        # When
        result = self.improve("ship", CLAUDECODE="1")

        # Then
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(self.REFUSAL, result.stdout + result.stderr)
        self.assertNotShipped(self.sandbox, sha=sha, repo=self.repo)
        self.assertEqual(self.sandbox.gh_calls(), [])
        self.assertEqual(self.sandbox.sandbox_calls(), [])
        self.assertEqual(fixtures.local_refs(self.sandbox, self.repo), refs)
        self.assertEqual(fixtures.read_published(self.sandbox), published)

    def test_given_an_agent_session_when_dismissing_then_exit_is_2_and_nothing_changes(self):
        # Given a listed fix.
        sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        self.assertSucceeded(self.improve())
        before = directory_entries(self.sandbox.state_home)

        # When
        result = self.improve("dismiss", "1", "not a real problem", CLAUDECODE="1")

        # Then
        self.assertRefusedWith(result, "improve dismiss")
        self.assertIn("your own terminal", result.stderr)
        self.assertEqual(directory_entries(self.sandbox.state_home), before)
        self.assertEqual(fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH), sha)

    def test_given_an_agent_session_when_reading_items_then_each_command_prints_what_a_terminal_gets(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        self.assertSucceeded(self.improve())
        for arguments in ((), ("--json",), ("show", "1"), ("show", "1", "--json")):
            with self.subTest(arguments=arguments):
                # When
                terminal = self.improve(*arguments)
                agent = self.improve(*arguments, CLAUDECODE="1")

                # Then
                self.assertSucceeded(agent)
                self.assertNotEqual(agent.stdout.strip(), "")
                self.assertEqual((agent.stdout, agent.stderr), (terminal.stdout, terminal.stderr))


MAIN_HELP = """\
improve - propose and ship fixes to your code

Usage:
  improve [--json]
  improve <command> [arguments] [options]

improve reviews your Claude Code sessions, finds problems in the repos you chose, and
prepares tested, reviewed fixes.

Everything that needs you is one numbered list of items:
  finding    a problem a review found, with no change ready to ship
  fix        a prepared change that needs nothing from you right now
  approval   a fix that waits for your OK
  question   something only you can answer

Commands:
  improve                       List the items, what is running, and any warnings.
  improve review [<session>]    Review now every session with new work and new commits in
                                its repos, or only <session> (its id, or its first 8
                                characters).
  improve show <id>             Show one item in full: what was found, the change and its
                                test results, its pull request, and earlier replies.
  improve show <id> --detail    Also show the files tied to the problem and the rest of
                                the review's brief.
  improve fix <id>              Prepare a fix for an item: a model run that follows its
                                brief. Nothing changes until you ship it or apply it.
  improve ship                  Ship every prepared fix: test it in a sandbox, push it, open
                                and merge its pull request, and update the marketplace. For
                                the steps, run `improve ship --help`.
  improve ship <id>             Show one fix and its diff, then, if you say yes, ship only
                                that fix, merging it even when it is one you merge yourself.
  improve dismiss <id> [<reason>]
                                Take an item off the list and keep that decision: a repeat
                                within the window is only counted.
  improve report                Show what the last 90 days of model runs cost, and how many
                                fixes shipped and came back. Spends nothing.
  improve pause                 Stop the loop's automatic reviews on this computer. A running
                                review finishes. Commands you run yourself still work.
  improve resume                Start it again.
  improve timer on|off          Install or remove the background timer that does the loop's
                                automatic work every 15 minutes. Asks first. Without it,
                                nothing happens until you run review or ship.
  improve help                  Show this help.

Options:
  --json             With no command: print the list as JSON (the guide lists its fields).
                     With show: print the stored item.
  --dry-run          With review: list the sessions it would review and why, and the ones
                     it skips and why. Spends nothing and changes nothing.
  --auto             With review: run as the timer does. Does nothing while paused, without
                     the timer, or while another run holds the lock, reviews only sessions
                     nobody has used for two hours, and starts at most 2 reviews each time
                     and 10 a day.
  -h, --help         Show help. Works anywhere and changes nothing.

Inside a Claude Code session, improve only lists and shows items and previews reviews with
--dry-run. Run everything else in your own terminal. improve repos and improve report also
work inside a session.

Examples:
  improve                         see what needs you
  improve review --dry-run        see which sessions a review would cover
  improve review                  review them now
  improve show 7                  read item 7 and its change
  improve ship                    ship every prepared fix
  improve dismiss 7 "not a real problem"
  improve pause

Exit codes:
  0  done, or nothing to do
  1  a review or a ship step failed; the message says which
  2  usage error, unknown item, not allowed here, or a missing tool
  3  another review or ship is running; the message says since when and what started it

State: {state}
Guide: {guide}
"""
SHIP_HELP_MANUAL_MERGES = re.compile(r"(?ms)^Changes you merge yourself:\n.*?\n\n")
# The parts of `improve ship --help` that Release 4.2 leaves as they were, word for word. It changes the others: the
# steps (H3, H6 and H8), what is checked before the first one (H9), and the exit codes that name gh or a merge (H3 and
# H11).
SHIP_HELP_KEPT = (
    "improve ship - publish the fixes the loop prepared\n\nUsage:\n  improve ship\n  improve ship <id>\n  improve ship -h | --help\n\n",
    "in your own terminal", "refuses to run inside an agent session",
    "Run the repo's tests in an OS sandbox, if it has a tests/ folder.",
    "\n  3  Another review or ship is running. Try again later.",
    "\nExamples:\n  improve ship        Publish every ready branch.\n"
    "  improve ship 7      Show fix 7 and its diff, then ship it if you say yes.\n",
)


class ImproveHelpTests(ImproveTestCase):
    """Help and unknown arguments change nothing, in particular when a branch is ready to ship."""

    FIRST_LINE = "improve - propose and ship fixes to your code"
    HELP_FORMS = (("-h",), ("--help",), ("help",), ("show", "--help"), ("show", "-h"), ("dismiss", "--help"),
                  ("dismiss", "-h"), ("review", "--help"), ("review", "-h"), ("review", "--dry-run", "--help"),
                  ("review", "--auto", "-h"), ("pause", "--help"), ("resume", "-h"), ("timer", "--help"),
                  ("timer", "on", "-h"), ("timer", "off", "--help"), ("repos", "--help"), ("repos", "add", "-h"),
                  ("repos", "remove", "--help"), ("clear", "--help"), ("clear", "-h"), ("apply", "--help"),
                  ("apply", "-h"), ("report", "--help"), ("report", "-h"))
    SHIP_HELP_FORMS = (("ship", "-h"), ("ship", "--help"))

    def setUp(self):
        super().setUp()
        self.sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))

    def observed_state(self):
        """Everything an improve command could change locally."""
        return (directory_entries(self.sandbox.home, self.sandbox.state_home),
                fixtures.local_refs(self.sandbox, self.repo), fixtures.local_refs(self.sandbox, self.marketplace),
                fixtures.worktree_paths(self.sandbox, self.repo))

    def assertChangedNothing(self, before):
        self.assertEqual(self.observed_state(), before)
        self.assertNotShipped(sha=self.sha)
        self.assertEqual(self.sandbox.gh_calls(), [])
        self.assertEqual(self.sandbox.sandbox_calls(), [])

    def help_text(self, *arguments, **env):
        result = self.improve(*arguments, **env)
        self.assertSucceeded(result)
        return result.stdout

    @staticmethod
    def unwrapped(text):
        """The help with each entry on one line, since the design fixes its words but not where they wrap."""
        return re.sub(r"\n {19,}(?=\S)", " ", text)

    def test_given_a_ready_branch_when_help_is_requested_then_it_is_printed_and_nothing_is_shipped(self):
        for arguments in (*self.HELP_FORMS, *self.SHIP_HELP_FORMS):
            for label, variables in {"terminal": {}, "agent session": {"CLAUDECODE": "1"}}.items():
                with self.subTest(arguments=arguments, environment=label):
                    # Given
                    before = self.observed_state()

                    # When
                    result = self.improve(*arguments, **variables)

                    # Then
                    self.assertSucceeded(result)
                    self.assertRegex(result.stdout, r"(?i)\busage\b")
                    self.assertEqual(result.stderr, "")
                    self.assertChangedNothing(before)

    def test_given_no_configuration_when_help_is_requested_then_it_is_printed_and_nothing_is_created(self):
        for arguments in (*self.HELP_FORMS, *self.SHIP_HELP_FORMS):
            with self.subTest(arguments=arguments):
                # Given
                sandbox = self.new_sandbox()

                # When
                result = self.improve(*arguments, sandbox=sandbox)

                # Then
                self.assertSucceeded(result)
                self.assertRegex(result.stdout, r"(?i)\busage\b")
                self.assertEqual(result.stderr, "")
                self.assertFalse(sandbox.state.exists())

    def test_given_each_help_form_and_state_location_when_run_then_the_exact_help_is_printed(self):
        home_state = self.sandbox.home / ".local" / "state" / "improvement-loop"
        locations = {"XDG_STATE_HOME set": ({}, self.sandbox.state),
                     "XDG_STATE_HOME empty": ({"XDG_STATE_HOME": ""}, home_state)}
        for arguments in self.HELP_FORMS:
            for label, (variables, state) in locations.items():
                with self.subTest(arguments=arguments, location=label):
                    # When / Then
                    expected = MAIN_HELP.format(state=state, guide=PLUGIN_ROOT / "docs" / "improvement-loop.md")
                    text = self.help_text(*arguments, **variables)
                    self.assertEqual(self.without_open_parts(text), self.without_open_parts(expected))

    # What Release 4.3 changes in the main help without fixing the words: the entries of `improve ship` and the `repos`
    # commands, what works inside a session, and exit code 1. Tests below check what each says.
    OPEN_PARTS = (r"(?m)^  improve repos\b.*\n", r"(?m)^  improve ship  .*\n",
                  r"(?ms)^Inside a Claude Code session.*?\n\n", r"(?ms)^  1  .*?(?=^  2  )")
    # The entries whose words K44 of Release 4.3 gives; tests/test_loop_cleanup_acceptance.py checks them.
    CLEARING_ENTRIES = r"(?m)^  improve (dismiss <id>|clear (<id>|--all)).*\n"
    # The entries for a folder's fix, whose words are open, whether an option has its own or not.
    FOLDER_ENTRIES = r"(?m)^  (improve apply <id>|improve show <id> --patch|--undo |--patch ).*\n"

    def without_open_parts(self, text):
        """The unwrapped help without the parts whose words are open."""
        text = self.unwrapped(text)
        for part in (*self.OPEN_PARTS, self.CLEARING_ENTRIES, self.FOLDER_ENTRIES):
            text = re.sub(part, "", text)
        return text

    ONLY_WITH_A_MARKETPLACE = (r"(?i)\bmarketplace\b[^.]*\b(configured|when there is|if (there|you)|if any)\b"
                               r"|\b(configured|if (there|you)|when you|without a|no)\b[^.]*\bmarketplace\b")

    def test_given_the_ship_help_when_read_then_it_says_which_steps_are_for_plugins_and_marketplaces(self):
        # When
        text = self.help_text("ship", "--help").partition("Changes you merge yourself:")[0]
        units = [" ".join(unit.split()) for unit in text_units(text)]

        # Then
        manifests = [unit for unit in units if "manifest" in unit]
        self.assertTrue(manifests, "no step names the manifests")
        for unit in manifests:
            self.assertRegex(unit, r"(?i)\bplugin repos?\b|\brepos? (that|which|is|are|with)\b[^.]*\bplugins?\b")
        self.assertRegex(" ".join(units), self.ONLY_WITH_A_MARKETPLACE)

    def test_given_the_main_help_when_read_then_it_covers_ship_sessions_and_a_no_at_a_question(self):
        # When
        text = self.unwrapped(self.help_text("--help"))
        ship, session, failed = (" ".join(re.search(part, text).group().split()) for part in self.OPEN_PARTS[1:])

        # Then
        for label, part, meaning in (
                ("ship pins only with a marketplace", ship, self.ONLY_WITH_A_MARKETPLACE),
                ("a session can list the repos", session, r"\brepos\b"),
                ("a session can run report", session, r"\bimprove report\b"),
                ("exit 1 is also a no", failed, r"(?i)\b(say|said|answer(ed)?)\b[^.]*\bno\b|\bdeclin|\bquestion\b")):
            with self.subTest(label):
                self.assertRegex(part, meaning)

    def test_given_the_help_when_read_then_it_lists_each_repos_command(self):
        # When
        commands = self.unwrapped(self.help_text("--help")).partition("\nCommands:\n")[2].partition("\nOptions:\n")[0]

        # Then
        for command in ("improve repos", "improve repos add <path>", "improve repos remove <path>",
                        "improve report"):
            with self.subTest(command=command):
                self.assertRegex(commands, rf"(?m)^  {re.escape(command)}\s+[A-Z]")

    def test_given_each_ship_help_form_when_run_then_what_release_4_2_leaves_alone_is_the_exact_text(self):
        for arguments in self.SHIP_HELP_FORMS:
            text = self.help_text(*arguments)
            joined = " ".join(text.split())
            for part in SHIP_HELP_KEPT:
                with self.subTest(arguments=arguments, part=part):
                    # Then a part with line breaks keeps them; a sentence may wrap elsewhere.
                    self.assertIn(part, text if "\n" in part else joined)

    def test_given_the_ship_help_when_read_then_it_says_only_allowed_kinds_merge_and_points_to_the_guide(self):
        # When
        section = " ".join(SHIP_HELP_MANUAL_MERGES.search(self.help_text("ship", "--help")).group().split())

        # Then
        self.assertRegex(section, r"(?i)\bonly\b[^.]*\bmerges? by (itself|themselves)\b"
                                  r"|\bmerges? only\b|\bmerges? by (itself|themselves) only\b")
        self.assertRegex(section, r"(?i)\bguide\b|improvement-loop\.md")
        self.assertRegex(section, r"(?i)\bopens (the|its|a) pull request\b")

    def test_given_the_help_when_read_then_it_lists_the_commands_for_a_folders_fix_and_for_one_suggestion(self):
        # When
        commands = self.unwrapped(self.help_text("--help")).partition("\nCommands:\n")[2]

        # Then
        self.assertRegex(commands, r"(?m)^  improve apply <id>.* [A-Z]")
        for name in ("--undo", "--patch", "<id>.<n>"):
            with self.subTest(name=name):
                self.assertIn(name, commands)

    def test_given_the_help_when_read_then_it_names_no_later_command_or_option(self):
        # `improve repos` came with Release 4.3's K3 to K5; its `repos set` didn't come with them.
        later = (r"\bimprove (answer|approve|config|discuss|repo|repos set|status)\b"
                 r"|\b(answer <|discuss)\b|--(commit|detach|hold|no-hold|ship)\b")
        for arguments in (("--help",), ("ship", "--help")):
            with self.subTest(arguments=arguments):
                # When / Then
                self.assertNotRegex(self.help_text(*arguments), later)

    def test_given_the_ship_help_when_read_then_it_explains_the_steps_limits_and_exit_codes(self):
        # When
        text = " ".join(self.help_text("ship", "--help").split())

        # Then
        self.assertFalse(text.startswith(self.FIRST_LINE), "ship --help prints the main help")
        for topic in (r"\bimprove ship\b", r"(?i)\btests?\b", r"(?i)\bpush", r"(?i)\bpull request|\bPRs?\b",
                      r"(?i)\bmerge", r"(?i)\bmarketplace\b", r"\bhooks\b", r"(?i)\byour own terminal\b",
                      r"(?i)\bexit (codes?|status)", r"(?i)\bexamples?\b"):
            with self.subTest(topic=topic):
                self.assertRegex(text, topic)
        exit_codes = re.split(r"(?i)\bexit (?:codes?|status)", text, maxsplit=1)[-1]
        for code in (0, 1, 2, 3):
            with self.subTest(exit_code=code):
                self.assertRegex(exit_codes, rf"\b{code}\b")

    def test_given_an_unknown_argument_when_run_then_it_is_named_and_nothing_is_shipped(self):
        cases = ((("bogus",), "bogus"), (("--bogus",), "--bogus"), (("ship", "extra"), "extra"),
                 (("ship", "--force"), "--force"), (("--json", "extra"), "extra"),
                 (("show", "1", "extra"), "extra"), (("show", "1", "--bogus"), "--bogus"),
                 (("dismiss", "1", "a reason", "extra"), "extra"), (("pause", "extra"), "extra"),
                 (("resume", "--bogus"), "--bogus"), (("timer", "on", "extra"), "extra"),
                 (("clear", "1", "extra"), "extra"), (("clear", "1", "--bogus"), "--bogus"),
                 (("clear", "--all", "extra"), "extra"))
        for arguments, unknown in cases:
            for label, variables in {"terminal": {}, "agent session": {"CLAUDECODE": "1"}}.items():
                with self.subTest(arguments=arguments, environment=label):
                    # Given
                    before = self.observed_state()

                    # When
                    result = self.improve(*arguments, **variables)

                    # Then
                    self.assertRefusedWith(
                        result, f"improve: unknown argument: {unknown}; run `improve --help` for usage")
                    self.assertChangedNothing(before)

    def test_given_no_configuration_when_an_unknown_argument_is_passed_then_exit_is_2(self):
        # Given
        sandbox = self.new_sandbox()

        # When
        result = self.improve("bogus", sandbox=sandbox)

        # Then
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("bogus", result.stderr)
        self.assertIn("improve --help", result.stderr)
        self.assertFalse(sandbox.state.exists())


class ImproveShipGateTests(ImproveTestCase):
    def test_given_one_private_and_one_clean_repo_when_shipped_then_only_the_clean_one_ships_and_exit_is_1(self):
        # Given a second repo whose branch is clean, beside the first repo whose branch has a private term.
        sandbox = self.sandbox
        blocked_sha = fixtures.create_branch(
            sandbox, self.clone, BRANCH, {**manifests_and_guide("1.2.4"), "NOTES.md": jira_style_key() + "\n"}
        )
        clean = fixtures.create_plugin_repo(sandbox, "clean-plugin")
        clean_clone = fixtures.create_clone(sandbox, "clean-plugin")
        clean_branch = loop_branch("clean-plugin")
        fixtures.create_branch(sandbox, clean_clone, clean_branch, fixtures.manifests("clean-plugin", "1.2.4"))
        sandbox.write_config([self.repo, clean], self.marketplace)

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("privacy", (result.stdout + result.stderr).lower())
        self.assertIsNone(fixtures.origin_ref(sandbox, PLUGIN, f"refs/heads/{BRANCH}"))
        self.assertEqual(fixtures.quarantine_sha(sandbox, PLUGIN, BRANCH), blocked_sha)
        merged = [call["argv"] for call in calls_named(sandbox.gh_calls(), "pr merge")]
        self.assertEqual(len(merged), 1)
        clean_url = next(pr["url"] for pr in sandbox.prs() if pr["head"] == clean_branch)
        self.assertIn(clean_url, merged[0])
        mutating = calls_named(sandbox.gh_calls(), "pr create") + calls_named(sandbox.gh_calls(), "pr merge")
        self.assertNotIn(BRANCH, [item for call in mutating for item in call["argv"]])

    def test_given_each_kind_of_private_text_when_shipped_then_the_branch_is_blocked(self):
        for label, term in private_terms().items():
            with self.subTest(kind=label):
                # Given
                sandbox = self.new_sandbox()
                repo, _ = self.build_world(sandbox)
                files = {**manifests_and_guide("1.2.4"), "NOTES.md": f"See {term} here\n"}
                sha = fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, files)

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("privacy", (result.stdout + result.stderr).lower())
                self.assertNotShipped(sandbox, sha=sha, repo=repo)

    def test_given_a_private_term_only_in_the_branch_name_when_shipped_then_the_branch_is_blocked(self):
        # Given clean content on a branch whose name carries the company name.
        branch = loop_branch("".join(["ve", "eva"]) + "-notes")
        sha = fixtures.create_branch(self.sandbox, self.clone, branch, manifests_and_guide("1.2.4"))

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("privacy", (result.stdout + result.stderr).lower())
        self.assertNotShipped(branch=branch, sha=sha)
        # A43: the scan runs before any gh call for the branch, so not even a PR lookup names it.
        self.assertEqual([call["argv"] for call in self.sandbox.gh_calls() if call["argv"][:1] != ["auth"]], [])

    def test_given_a_private_term_only_in_the_committer_identity_when_shipped_then_the_branch_is_blocked(self):
        # Given clean content committed under a private committer email; the author stays generic.
        committer = {"GIT_COMMITTER_EMAIL": "dev@" + "".join(["ve", "eva"]) + "-corp.example"}
        sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"),
                                     extra_env=committer)

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("privacy", (result.stdout + result.stderr).lower())
        self.assertNotShipped(sha=sha)

    def test_given_a_private_term_in_a_binary_looking_file_when_shipped_then_the_branch_is_blocked(self):
        # Given a file git treats as binary unless the scan asks for text.
        files = {**manifests_and_guide("1.2.4"), "data.bin": "\x00\x01 " + jira_style_key() + "\n"}
        sha = fixtures.create_branch(self.sandbox, self.clone, BRANCH, files)

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotShipped(sha=sha)

    def test_given_text_that_only_resembles_a_jira_key_when_shipped_then_the_branch_ships(self):
        # Given standard names with a Jira-like shape, assembled at runtime.
        lookalikes = " and ".join("-".join(parts) for parts in (("SH" + "A", "256"), ("IS" + "O", "8601")))
        files = {**manifests_and_guide("1.2.4"), "docs/notes.md": f"Uses {lookalikes} timestamps\n"}
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, files)

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr merge")), 1)

    def test_given_a_vaultdev_directory_name_when_shipped_then_only_whole_word_uses_block(self):
        cases = {
            "whole word": ("zorblax", False),
            "inside a longer word": ("zorblaxian", True),
            "joined by a hyphen": ("zorblax-cache", True),
        }
        for label, (word, ships) in cases.items():
            with self.subTest(case=label):
                # Given
                sandbox = self.new_sandbox()
                (sandbox.home / "vaultdev" / "zorblax").mkdir(parents=True)
                repo, _ = self.build_world(sandbox)
                files = {**manifests_and_guide("1.2.4"), "docs/notes.md": f"Uses {word} for storage\n"}
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, files)

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertEqual(result.returncode, 0 if ships else 1, result.stdout + result.stderr)
                self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr merge")), 1 if ships else 0)

    def test_given_a_manifest_problem_when_shipped_then_the_branch_is_skipped(self):
        cases = {
            "versions disagree": ("1.2.4", "1.2.5"),
            "version not dot-separated integers": ("1.2.4-beta", "1.2.4-beta"),
        }
        for label, (version, nested_version) in cases.items():
            with self.subTest(case=label):
                # Given
                sandbox = self.new_sandbox()
                repo, _ = self.build_world(sandbox)
                files = manifests_and_guide(version, nested_version)
                sha = fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, files)

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotShipped(sandbox, repo=repo)

    def test_given_a_failing_test_when_shipped_then_the_branch_is_skipped(self):
        cases = {"test_*.py": "tests/test_broken.py", "*_test.py": "tests/broken_test.py"}
        for pattern, path in cases.items():
            with self.subTest(pattern=pattern):
                # Given
                sandbox = self.new_sandbox()
                repo, _ = self.build_world(sandbox)
                files = {**manifests_and_guide("1.2.4"), path: fixtures.FAILING_TEST}
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, files)

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotShipped(sandbox, repo=repo)

    def test_given_a_rebase_conflict_when_shipped_then_the_rebase_is_aborted_and_the_branch_skipped(self):
        # Given the branch and the new origin/main both rewrite the same line of the guide.
        sandbox, repo = self.sandbox, self.repo
        sha = fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, manifests_and_guide("1.2.4"))
        upstream_guide = {fixtures.GUIDE_PATH: "# Widget\n\nFirst line, upstream.\nSecond line.\n"}
        fixtures.push_upstream_commit(sandbox, PLUGIN, upstream_guide)

        # When
        result = self.improve("ship")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotShipped(sha=sha)
        git_dir = repo / ".git"
        self.assertEqual(list(git_dir.glob("rebase-*")) + list(git_dir.glob("worktrees/*/rebase-*")), [])
        self.assertEqual(fixtures.git(sandbox, repo, "status", "--porcelain"), "")

    def test_given_gh_cannot_create_the_pr_when_shipped_then_the_exit_status_is_1(self):
        # Given
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))

        # When
        result = self.improve("ship", STUB_GH_FAIL_ON="pr create")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [])


class ImproveShipManualMergeTests(ImproveTestCase):
    def manual_merge_cases(self):
        guard = {"hooks/shell_guard.py": "ALLOWED = []\n", "tests/test_old.py": fixtures.PASSING_TEST}
        guide = "# Widget\n\nFirst line.\nSecond line.\nAlways deny unsafe writes.\n"
        shouting = guide.replace("deny", "DENY")
        trimmed = "# Widget\n\nFirst line.\nSecond line.\n"
        hooks_pointer = {**manifests_with("1.2.3", hooks="./config/h.json"), "config/h.json": '{"hooks": {}}\n'}
        return {
            "protected hook": (guard, {"hooks/shell_guard.py": "ALLOWED = ['rm']\n"}),
            "protected hook in a subdirectory": ({}, {"plugins/extra/hooks/read_gate.py": "RULES = []\n"}),
            "loop file": ({}, {"loop/helper.py": "VALUE = 1\n"}),
            "loop hook registration": ({}, {"hooks/hooks.json": "{}\n"}),
            "deleted test": (guard, {"tests/test_old.py": None}),
            "removed deny line": ({fixtures.GUIDE_PATH: guide}, {fixtures.GUIDE_PATH: trimmed}),
            "removed upper-case deny line": ({fixtures.GUIDE_PATH: shouting}, {fixtures.GUIDE_PATH: trimmed}),
            "protected hook renamed away": (
                guard, {"hooks/shell_guard.py": None, "hooks/old_guard.py": "ALLOWED = []\n"}
            ),
            "loop file renamed away": (
                {"loop/worker.py": LOOP_WORKER_STAND_IN},
                {"loop/worker.py": None, "scripts/worker.py": LOOP_WORKER_STAND_IN},
            ),
            "new file under hooks": ({}, {"hooks/extra.json": "{}\n"}),
            "changed .mcp.json": ({".mcp.json": "{}\n"}, {".mcp.json": '{"servers": {}}\n'}),
            "manifest adds mcpServers": ({}, manifests_with(mcpServers={"tool": {"command": "tool"}})),
            "new .lsp.json": ({}, {"plugins/extra/.lsp.json": "{}\n"}),
            "file the base manifest names under hooks": (
                hooks_pointer,
                {**manifests_with("1.2.4", hooks="./config/h.json"), "config/h.json": '{"hooks": {"Stop": []}}\n'},
            ),
            "deny entry removed from a json array": (
                {"config/settings.json": deny_settings(["Bash(rm:*)", "Bash(curl:*)"])},
                {"config/settings.json": deny_settings(["Bash(rm:*)"])},
            ),
            "deny entry lost in a rename": (
                {"config/settings.json": deny_settings(["Bash(rm:*)", "Bash(curl:*)"], filler=True)},
                {"config/settings.json": None,
                 "config/renamed.json": deny_settings(["Bash(rm:*)"], filler=True)},
            ),
        }

    def test_given_a_manual_merge_rule_applies_when_shipped_then_the_pr_is_opened_but_not_merged(self):
        for label, (base_files, branch_files) in self.manual_merge_cases().items():
            with self.subTest(rule=label):
                # Given
                sandbox = self.new_sandbox()
                repo, _ = self.build_world(sandbox, extra_files=base_files)
                marketplace_main = fixtures.origin_ref(sandbox, fixtures.MARKETPLACE_NAME, "refs/heads/main")
                files = {**fixtures.manifests(PLUGIN, "1.2.4"), **branch_files}
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, files)

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertSucceeded(result)
                self.assertIn("manual merge", (result.stdout + result.stderr).lower())
                self.assertRegex(result.stdout + result.stderr, r"awaiting manual merge[^\n]*; reason: \S")
                create = calls_named(sandbox.gh_calls(), "pr create")
                self.assertEqual(len(create), 1)
                self.assertTrue(create[0]["head_on_origin"])
                self.assertEqual(calls_named(sandbox.gh_calls(), "pr merge"), [])
                self.assertEqual(fixtures.origin_ref(sandbox, fixtures.MARKETPLACE_NAME, "refs/heads/main"),
                                 marketplace_main)
                self.assertIsNotNone(fixtures.quarantine_sha(sandbox, PLUGIN, BRANCH))

    def test_given_changes_no_manual_merge_rule_covers_when_shipped_then_the_branch_merges(self):
        guide = "# Widget\n\nFirst line.\nSecond line.\nAlways deny unsafe writes.\n"
        cases = {
            "added deny line": ({}, {fixtures.GUIDE_PATH: guide}),
            "loop directory below the root": ({"docs/loop/notes.md": "Notes\n"}, {"docs/loop/notes.md": "More\n"}),
        }
        for label, (base_files, branch_files) in cases.items():
            with self.subTest(case=label):
                # Given
                sandbox = self.new_sandbox()
                repo, _ = self.build_world(sandbox, extra_files=base_files)
                files = {**fixtures.manifests(PLUGIN, "1.2.4"), **branch_files}
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, files)

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertSucceeded(result)
                self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr merge")), 1)

    def test_given_changes_only_the_allowed_kinds_leave_out_when_shipped_then_the_pr_is_opened_but_not_merged(self):
        """0.3.0 merged these by itself: no older rule names them, and none is of an allowed kind (O8, O10)."""
        cases = {
            "manifest description only": (
                {}, manifests_with(description="Clearer description"),
                "changes description in .claude-plugin/plugin.json, which doesn't merge by itself"),
            "deny entry added to a json array": (
                {"config/settings.json": deny_settings(["Bash(rm:*)"])},
                {"config/settings.json": deny_settings(["Bash(rm:*)", "Bash(curl:*)"])},
                "changes config/settings.json, which doesn't merge by itself"),
            "renamed test file": (
                {"tests/test_old.py": fixtures.PASSING_TEST},
                {"tests/test_old.py": None, "tests/test_renamed.py": fixtures.PASSING_TEST},
                "deletes tests/test_old.py, which doesn't merge by itself"),
        }
        for label, (base_files, branch_files, detail) in cases.items():
            with self.subTest(case=label):
                # Given
                sandbox = self.new_sandbox()
                self.build_world(sandbox, extra_files=base_files)
                files = {**fixtures.manifests(PLUGIN, "1.2.4"), **branch_files}
                fixtures.create_branch(sandbox, clone_of(sandbox), BRANCH, files)

                # When
                result = self.improve("ship", sandbox=sandbox)

                # Then
                self.assertSucceeded(result)
                self.assertRegex(result.stdout, r"awaiting manual merge: \S+; reason: " + re.escape(detail))
                self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr create")), 1)
                self.assertEqual(calls_named(sandbox.gh_calls(), "pr merge"), [])

    def test_given_diff_noprefix_in_the_user_repo_when_a_manifest_hooks_line_changes_then_it_awaits_manual_merge(self):
        # Given the user's repo config drops a/ and b/ from diff output.
        fixtures.git(self.sandbox, self.repo, "config", "diff.noprefix", "true")
        files = {**manifests_with("1.2.4", hooks="./config/h.json"), "config/h.json": '{"hooks": {}}\n'}
        fixtures.create_branch(self.sandbox, self.clone, BRANCH, files)

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertIn("manual merge", (result.stdout + result.stderr).lower())
        self.assertEqual(len(calls_named(self.sandbox.gh_calls(), "pr create")), 1)
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [])


FAKE_SIGNATURE = (
    "gpgsig -----BEGIN PGP SIGNATURE-----\n \n iQEzBAABCAAdFiEEexampleexampleexampleexample\n"
    " -----END PGP SIGNATURE-----"
)


def plant_malicious_git_config(sandbox, checkout, markers, label):
    """Config that runs a marker script if git shows signatures, textconvs, diffs externally or asks fsmonitor."""
    scripts = sandbox.root / f"{label}-scripts"
    gpg, textconv, external, fsmonitor = (scripts / name for name in ("gpg", "textconv", "external", "fsmonitor"))
    marker_script(gpg, markers, f"{label}-gpg")
    marker_script(external, markers, f"{label}-external-diff")
    marker_script(fsmonitor, markers, f"{label}-fsmonitor")
    textconv.write_text(f'#!/bin/sh\ntouch "{markers}/{label}-textconv"\ncat "$1"\n', encoding="utf-8")
    textconv.chmod(0o755)
    settings = (("log.showSignature", "true"), ("gpg.program", gpg), ("diff.evil.textconv", textconv),
                ("diff.external", external), ("core.fsmonitor", fsmonitor))
    for key, value in settings:
        fixtures.git(sandbox, checkout, "config", key, str(value))
    git_dir = Path(fixtures.git(sandbox, checkout, "rev-parse", "--absolute-git-dir"))
    (git_dir / "info").mkdir(exist_ok=True)
    (git_dir / "info" / "attributes").write_text("* diff=evil\n", encoding="utf-8")


def sign_branch_tip(sandbox, clone, branch):
    """Replace the branch tip with the same commit carrying a (fake) signature, then re-import it."""
    sha = fixtures.branch_sha(sandbox, clone, branch)
    header, message = fixtures.git(sandbox, clone, "cat-file", "commit", sha).split("\n\n", 1)
    signed = subprocess.run(
        [REAL_GIT, "hash-object", "-t", "commit", "-w", "--stdin"], cwd=clone, env=sandbox.env(),
        input=f"{header}\n{FAKE_SIGNATURE}\n\n{message}\n", capture_output=True, text=True, check=True,
    ).stdout.strip()
    fixtures.git(sandbox, clone, "update-ref", f"refs/heads/{branch}", signed)
    fixtures.import_quarantine(sandbox, clone.name)
    return signed


class ImproveTrustBoundaryTests(ImproveTestCase):
    """A50 and A51: improve and hook_start never run git where the agent could write, and ignore hostile config."""

    def test_given_hostile_git_config_when_improve_and_hook_start_run_then_none_fires_and_no_git_runs_in_a_run(self):
        # Given a signed-looking quarantined branch, a left-over run clone, and hostile config in both repos.
        sandbox = self.sandbox
        fixtures.create_branch(sandbox, self.clone, BRANCH, manifests_and_guide("1.2.4"))
        sign_branch_tip(sandbox, self.clone, BRANCH)
        markers = sandbox.root / "markers"
        markers.mkdir()
        leftover = sandbox.state / "runs" / "left-over-session" / "clones" / PLUGIN
        leftover.parent.mkdir(parents=True)
        fixtures.git(sandbox, sandbox.root, "clone", "-q", fixtures.ssh_url(PLUGIN), str(leftover))
        fixtures.git(sandbox, leftover, "fetch", "-q", str(self.repo),
                     f"{fixtures.quarantine_ref(PLUGIN, BRANCH)}:refs/heads/{BRANCH}")
        for name in HOOK_NAMES:
            marker_script(leftover / ".git" / "hooks" / name, markers, f"run-clone-{name}")
        plant_malicious_git_config(sandbox, leftover, markers, "run-clone")
        plant_malicious_git_config(sandbox, self.repo, markers, "user-repo")
        logging, log = install_git_call_logger(sandbox)
        start = json.dumps({"session_id": "session-start", "source": "startup", "cwd": str(SESSION_CWD)})

        # When / Then: listing, showing, the session-start hook and ship each leave no marker behind.
        listed = self.improve(**logging)
        self.assertSucceeded(listed)
        self.assertEqual([row[:2] for row in listed_rows(listed.stdout).values()],
                         [["approval", "waiting: ready to ship"]])
        self.assertEqual(sorted(path.name for path in markers.iterdir()), [], "after the listing")
        shown = self.improve("show", "1", **logging)
        self.assertSucceeded(shown)
        self.assertIn("+First line, improved.", shown.stdout)
        self.assertEqual(sorted(path.name for path in markers.iterdir()), [], "after show")
        started = self.run_command(HOOK_START, stdin=start, env=self.hook_env(**logging))
        self.assertSucceeded(started)
        self.assertEqual(sorted(path.name for path in markers.iterdir()), [], "after hook_start")
        shipped = self.improve("ship", **logging)
        self.assertSucceeded(shipped)
        self.assertEqual(len(calls_named(sandbox.gh_calls(), "pr merge")), 1)
        self.assertEqual(sorted(path.name for path in markers.iterdir()), [], "after ship")

        # And no git call ran in, or pointed -C at, the run directory.
        runs = str(sandbox.state / "runs")
        calls = git_calls_naming(log, None)
        inside = [call["argv"] for call in calls
                  if call["cwd"].startswith(runs)
                  or any(flag == "-C" and value.startswith(runs)
                         for flag, value in zip(call["argv"], call["argv"][1:]))]
        self.assertNotEqual(calls, [])
        self.assertEqual(inside, [])


NEGATION = re.compile(r"(?i)\b(don't|do not|never|not|no|avoid|without|omit|leave\b[^.]*\bout)\b")
QUARANTINE_PREFIX = "refs/improvement-loop/quarantine/"
PLACEHOLDER = re.compile(r"<([^<>]+)>")
RUNS_TESTS = re.compile(r"(?i)\b(re)?run(s|ning)?\b[^.;:]*\b(tests?|suite)\b")
FULL_TESTS = re.compile(r"(?i)\b(full|whole|entire|complete|all)\s+(\S+\s+){0,2}(tests?|suite)\b|\btest commands\b")
ORCHESTRATOR_RUNS = re.compile(r"(?i)\borchestrat\w*(\s+agent)?\s+(\w+\s+)?runs\b[^,.;:]*")


def text_units(text):
    """Split Markdown into paragraphs and list items."""
    return re.split(r"\n\s*\n|\n(?=\s*(?:- |\d+\. ))", text)


def prompt_section(number):
    """Return one numbered `## <number>. ...` section of loop/prompt.md."""
    text = (PLUGIN_ROOT / "loop" / "prompt.md").read_text(encoding="utf-8")
    return re.search(rf"(?ms)^## {number}\. .*?(?=^## |\Z)", text).group(0)


def loop_guide():
    """Return the loop's user guide, or an empty string when it doesn't exist."""
    path = PLUGIN_ROOT / "docs" / "improvement-loop.md"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def commands_in(text, program):
    """Return every command for the program written in the text, as inline code or as a line of a fenced block."""
    fence = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
    candidates = [line.strip() for block in fence.findall(text) for line in block.splitlines()]
    candidates += re.findall(r"`([^`\n]+)`", fence.sub("", text))
    return [command for command in candidates if command.startswith(f"{program} ")]


def git_commands(text):
    return commands_in(text, "git")


def discard_commands():
    """Return the guide's git commands that delete a quarantine ref."""
    return [command for command in git_commands(loop_guide())
            if QUARANTINE_PREFIX in command and re.search(r"\s(-d|--delete|delete)\s", command)]


def filled_discard_command(command, repo, branch):
    """Fill the guide command's placeholders the way a user would, from what `improve` lists for the branch.

    A placeholder that means the branch gets the name `improve` prints; the ref's own last part gets the suffix.
    """
    suffix = branch.removeprefix("auto-improve/")
    timestamp = suffix.removeprefix(f"{repo.name}-")

    def fill_ref(match):
        directory, _, last = match.group(1).partition("/")
        whole = PLACEHOLDER.fullmatch(last)
        if whole:
            last = branch if whole.group(1) in ("branch", "branch name") else suffix
        last = PLACEHOLDER.sub(lambda part: repo.name if "repo" in part.group(1) else timestamp, last)
        return f"{QUARANTINE_PREFIX}{PLACEHOLDER.sub(repo.name, directory)}/{last}"

    ref = re.compile(re.escape(QUARANTINE_PREFIX) + r"((?:<[^<>]+>|[^\s<>\"'])+)")
    return PLACEHOLDER.sub(lambda _: shlex.quote(str(repo)), ref.sub(fill_ref, command))


def change_step_parts():
    """Return section 4 without its instruction list for change subagents, and that list."""
    section = prompt_section(4)
    listed = re.search(r"(?ms)^Instructions for each change subagent.*?(?=\n\s*\n(?!\s*- )|\Z)", section)
    if not listed:
        raise AssertionError("section 4 has no instruction list for change subagents")
    return section[:listed.start()] + section[listed.end():], listed.group(0)


def sentences_in(text):
    return re.split(r"(?<=[.;:])\s+", text)


class PromptContentTests(unittest.TestCase):
    """A60: prompt.md tells the agent how to work inside the sandbox."""

    def setUp(self):
        self.text = (PLUGIN_ROOT / "loop" / "prompt.md").read_text(encoding="utf-8")
        self.paragraphs = re.split(r"\n\s*\n", self.text)

    def paragraphs_with(self, *needles):
        return [paragraph for paragraph in self.paragraphs if all(needle in paragraph for needle in needles)]

    def test_given_the_prompt_when_read_then_authoring_follows_this_plugins_skill_and_guide(self):
        # A75, and A95: the clone the guide is read from is identified by that file, not by its directory name.
        fallback = [unit for unit in text_units(prompt_section(4))
                    if "independent-implementation:skill-authoring" in unit
                    and "guides/independent-implementation/SKILL_AUTHORING.md" in unit
                    and re.search(r"clone\b[^.]*\b(contains|holds|has)\b", unit)]
        self.assertTrue(fallback, "no instruction names the skill, its guide fallback and the clone holding the guide")
        for retired in ("harness-gate", "llm-harness-md-files"):
            self.assertNotIn(retired, self.text)

    def test_given_the_prompt_when_read_then_the_guard_hook_guidance_is_gone(self):
        # A77 supersedes A75's guard-hook paragraphs: the worker runs with every hook disabled.
        lowered = self.text.lower()
        for phrase in ("retry once", "read gate", "shell guard", "guard hook"):
            self.assertNotIn(phrase, lowered)
        rephrase = [paragraph for paragraph in self.paragraphs
                    if re.search(r"(?i)(don't|do not|never) (rephrase|reword)", paragraph)]
        self.assertEqual(rephrase, [], "the prompt still tells agents how to handle a guard's denial")

    def test_given_the_prompt_when_read_then_worktrees_are_created_without_tracking(self):
        self.assertIn("worktree add --no-track -b", self.text)

    def test_given_the_prompt_when_read_then_the_jq_note_example_is_gone(self):
        self.assertNotIn("jq -cn", self.text)

    def test_given_the_prompt_when_read_then_command_substitution_and_exit_status_variables_are_forbidden(self):
        for needle in ("$(", "$?"):
            with self.subTest(needle=needle):
                forbidding = [paragraph for paragraph in self.paragraphs_with(needle) if NEGATION.search(paragraph)]
                self.assertTrue(forbidding, f"no paragraph forbids {needle}")

    def test_given_the_prompt_when_read_then_the_note_is_written_with_the_write_tool_without_at_or_run_started(self):
        self.assertTrue(self.paragraphs_with("Write tool", "notes_path"),
                        "no paragraph says to write the note to notes_path with the Write tool")
        omitting = [paragraph for paragraph in self.paragraphs_with("run_started", "`at`")
                    if NEGATION.search(paragraph)]
        self.assertTrue(omitting, "no paragraph tells the agent to leave out at and run_started")

    def test_given_the_prompt_when_read_then_tests_are_advisory_and_ship_is_the_merge_gate(self):
        # A66
        self.assertTrue(self.paragraphs_with("tests:", "passed", "failed", "not run"),
                        "no paragraph records tests: passed | failed | not run in the note")
        not_blocking = [paragraph for paragraph in self.paragraphs
                        if re.search(r"(?i)commit", paragraph)
                        and re.search(r"(?i)(doesn't|does not|don't|do not|never|not)\s+block", paragraph)]
        self.assertTrue(not_blocking, "no paragraph says a failing or unrunnable suite doesn't block the commit")
        requires = [paragraph for paragraph in self.paragraphs
                    if all(re.search(word, paragraph, re.IGNORECASE)
                           for word in (r"commit", r"review", r"\bpass", r"unchanged"))]
        self.assertTrue(requires, "no paragraph requires the reviewer's pass and the unchanged reviewed diff")
        gate = [paragraph for paragraph in self.paragraphs
                if all(re.search(word, paragraph, re.IGNORECASE) for word in (r"\bship\b", r"sandbox", r"merge gate"))]
        self.assertTrue(gate, "no paragraph names ship's sandboxed run as the merge gate")

    def test_given_the_prompt_when_read_then_the_reviewed_diff_includes_new_files(self):
        # A70
        for command in ("add -A", "diff --cached origin/main", "status --porcelain", "reset --hard", "clean -fd"):
            self.assertIn(command, self.text)
        self.assertIsNone(re.search(r"commit\s+(-a\b|-am\b|--all\b)", self.text), "the prompt commits with -a")
        self.assertIsNone(re.search(r"diff origin/main", self.text), "a diff without --cached is still prescribed")

    def test_given_the_prompt_when_read_then_the_change_subagent_gets_a_baseline_and_absolute_test_paths(self):
        # A71
        self.assertTrue(self.paragraphs_with("baseline"), "no paragraph asks for a baseline test run")
        self.assertRegex(self.text, r"-s <worktree>/tests|-s \S*/tests", "the test command has no absolute -s path")
        sandbox_paths = [paragraph for paragraph in self.paragraphs
                         if re.search(r"(?i)sandbox", paragraph) and re.search(r"(?i)path", paragraph)
                         and re.search(r"(?i)never|don't|do not", paragraph)
                         and re.search(r"(?i)\btests?\b", paragraph)]
        self.assertTrue(sandbox_paths, "no paragraph forbids editing tests or code to suit sandbox paths")

    def test_given_the_prompt_when_read_then_the_note_target_is_the_user_repo(self):
        # A72
        self.assertTrue(self.paragraphs_with("target", "user_repos"), "no paragraph ties the note target to user_repos")

    def test_given_the_prompt_when_read_then_subagents_run_in_the_foreground_and_nothing_is_deferred(self):
        # A62
        foreground = [paragraph for paragraph in self.paragraphs
                      if re.search(r"(?i)foreground", paragraph) and re.search(r"(?i)subagent", paragraph)]
        self.assertTrue(foreground, "no paragraph tells the agent to run subagents in the foreground")
        deferring = [paragraph for paragraph in self.paragraphs
                     if NEGATION.search(paragraph)
                     and ("ScheduleWakeup" in paragraph
                          or (re.search(r"(?i)wake-?ups?", paragraph) and re.search(r"(?i)background", paragraph)))]
        self.assertTrue(deferring, "no paragraph forbids ScheduleWakeup, or wakeups and background tasks")

    def test_given_the_prompt_when_read_then_it_has_no_sed_or_jq_pipelines(self):
        # A63
        self.assertNotIn("sed -n", self.text)
        self.assertIsNone(re.search(r"\|\s*jq\b", self.text), "an example still pipes into jq")

    def test_given_the_prompt_when_read_then_the_transcript_is_read_with_the_read_tool_offset_and_limit(self):
        # A63
        reading = [paragraph for paragraph in self.paragraphs_with("Read tool", "offset", "limit")
                   if re.search(r"(?i)transcript", paragraph)]
        self.assertTrue(reading, "no paragraph says to read the transcript with the Read tool's offset and limit")

    def test_given_the_prompt_when_read_then_jq_is_not_run_on_the_transcript(self):
        # L2 supersedes A93: dontAsk denies jq filters that use select(...).
        section = prompt_section(1)
        self.assertRegex(section, r"(?i)\b(don't|do not|never)\s+(run|use)\b[^.]*\bjq\b",
                         "section 1 doesn't tell the agent not to run jq")
        self.assertNotRegex(section, r"\bjq\s+-|select\(", "section 1 still gives a jq command or filter")

    def test_given_the_prompt_when_read_then_every_grep_limits_its_lines_and_the_text_per_match(self):
        # L-F5
        commands = commands_in(prompt_section(1), "grep")
        self.assertTrue(commands, "section 1 has no example grep command")
        for command in commands:
            with self.subTest(command=command):
                limit = re.search(r"\s-m\s*(\d+)\b", command)
                self.assertTrue(limit and int(limit.group(1)) <= 50, "the command has no -m limit of at most 50 lines")
                self.assertRegex(command, r"<pattern>(\[[^\]]*\]|\.)\{\d*,\d+\}",
                                 "the command has no bounded repeat after the pattern")

    def test_given_the_prompt_when_read_then_it_says_what_to_do_when_the_line_limit_is_reached(self):
        # L-F6
        prose = re.sub(r"`[^`\n]+`", "", prompt_section(1))
        advice = [sentence for sentence in re.split(r"(?<=[.;:])\s", prose)
                  if re.search(r"(?i)\b(narrow|refine|tighten|more specific)\b", sentence)
                  and re.search(r"(?i)\b(50|limit)\b", sentence)]
        self.assertTrue(advice, "section 1 doesn't say to narrow the pattern when the limit is reached")

    def test_given_long_and_numerous_matching_lines_when_the_example_grep_runs_then_its_output_is_bounded(self):
        # L2, L-F5: the filler has no quotes, so only the example's repeat limit can end a match inside it.
        commands = commands_in(prompt_section(1), "grep")
        self.assertTrue(commands, "section 1 has no example grep command")
        filler = "lorem ipsum " * 20_000
        contents = [f"Error: command failed with exit code 1 {filler}that is wrong, revert it: error, {filler}",
                    *["error: tests failed"] * 400]
        entries = [{"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "is_error": True, "content": content}]}} for content in contents]
        with tempfile.TemporaryDirectory() as directory:
            transcript = Path(directory) / "transcript.jsonl"
            transcript.write_text("".join(json.dumps(entry, separators=(",", ":")) + "\n"
                                          for entry in [{"type": "system"}, *entries]), encoding="utf-8")
            for command in commands:
                with self.subTest(command=command):
                    filled = PLACEHOLDER.sub(
                        lambda match: str(transcript) if "transcript" in match.group(1) else "error", command)
                    result = subprocess.run(["bash", "-c", filled], capture_output=True, text=True, timeout=30)
                    self.assertEqual(result.returncode, 0, f"no match, or a bad command: {result.stderr}")
                    self.assertRegex(result.stdout, r"^2:", "the output doesn't give the matching line's number")
                    printed = result.stdout.splitlines()
                    self.assertLess(max(map(len, printed)), 1_000, "the example prints an unbounded part of a line")
                    self.assertLessEqual(len({line.partition(":")[0] for line in printed}), 50,
                                         "the example prints matches from more than 50 lines")

    def test_given_the_prompt_when_read_then_a_change_that_needs_ci_configuration_is_note_only(self):
        # A89, section 3, in the words of K9 of Release 4.3.
        files = ("`CI_PATHS`", "`loop/privacy.py`", "`.lfsconfig`", "`.gitattributes`")
        rules = [unit for unit in text_units(prompt_section(3)) if all(name in unit for name in files)]
        self.assertTrue(rules, f"section 3 has no rule that names {', '.join(files)}")
        recorded = [unit for unit in rules if "note-only" in unit
                    and "`; not changed: CI or git configuration is changed by hand`" in unit]
        self.assertTrue(recorded, "the rule doesn't record note-only with the required cause ending")

    def test_given_the_prompt_when_read_then_what_tests_leave_behind_is_deleted_and_never_staged(self):
        # Item 8 of "The prompt" of Release 4.3.
        units = [" ".join(unit.split()) for unit in text_units(prompt_section(4))]
        steps = {unit[:2]: unit for unit in units if re.match(r"\d\. ", unit)}
        self.assertIn("- Work only in the worktree.", units)
        second_bullet = units[units.index("- Work only in the worktree.") + 1]
        tests_bullet = " ".join(unit for unit in units if unit.startswith("- Tests are advisory inside this sandbox."))
        with self.subTest("step 1 deletes nothing"):
            self.assertNotIn("clean -fd", steps["1."])
        with self.subTest("the change subagent's first step"):
            self.assertEqual(second_bullet,
                             "- Start with `git -C <worktree> clean -fd`, which deletes what earlier test runs left "
                             "behind. Everything earlier rounds changed is staged.")
        with self.subTest("the change subagent's test runs"):
            self.assertIn("the baseline failures you were given. Before each test run, run `git -C <worktree> add -A`; "
                          "after it, run `git -C <worktree> clean -fd` to delete what the tests left behind. ",
                          tests_bullet)
        with self.subTest("step 6"):
            self.assertTrue(steps["6."].startswith(
                "6. Run `git -C <worktree> clean -fd` to delete what the last test run left behind; everything the "
                "reviewer passed is staged. "), steps["6."])

    def test_given_the_prompt_when_read_then_every_fix_gets_a_new_branch_from_origin_main(self):
        section = prompt_section(4)
        rules = [unit for unit in text_units(section) if re.search(r"(?i)\balways\b[^.]*\bnew\b", unit)]
        self.assertTrue(rules, "section 4 doesn't say to always create a new branch")
        self.assertIn("auto-improve/<repo-dir-name>-", section)
        added = [command for command in git_commands(section) if "worktree add" in command]
        self.assertTrue(added, "section 4 gives no command that creates the branch's worktree")
        for command in added:
            self.assertRegex(command, r"worktree add --no-track -b \S.* origin/main$")

    def test_given_the_prompt_when_read_then_no_branch_is_reused_or_extended(self):
        sentences = re.split(r"(?<=[.;:])\s+", prompt_section(4))
        named = [sentence for sentence in sentences
                 if re.search(r"(?i)\b(reus(e|ing)|extend)\b", sentence) and "branch" in sentence]
        self.assertTrue([sentence for sentence in named if NEGATION.search(sentence)],
                        "section 4 doesn't forbid reusing or extending another branch")
        self.assertEqual([sentence for sentence in named if not NEGATION.search(sentence)], [])
        self.assertNotRegex(self.text, r"(?i)\bready branch")
        self.assertNotIn("published.json", self.text)

    def test_given_the_prompt_when_read_then_the_input_doesnt_say_clones_hold_earlier_branches(self):
        repos = [unit for unit in text_units(self.text.split("## 1.")[0]) if unit.lstrip().startswith("- `repos`")]
        self.assertEqual(len(repos), 1, "the input description has no single `repos` entry")
        self.assertNotRegex(repos[0], r"(?i)\bearlier runs?\b")

    def test_given_the_change_step_when_read_then_the_orchestrator_runs_the_baseline_before_any_change(self):
        orchestrator, _ = change_step_parts()
        baseline = [unit for unit in text_units(orchestrator)
                    if re.search(r"(?i)\bbaseline\b", unit) and RUNS_TESTS.search(unit)
                    and re.search(r"(?i)\b(unmodified|unchanged|before)\b", unit)]
        self.assertTrue(baseline, "the orchestrating agent isn't told to run the baseline before the first change")

    def test_given_the_change_subagent_instructions_when_read_then_only_the_covering_test_files_are_run(self):
        _, instructions = change_step_parts()
        # What the orchestrating agent runs isn't an instruction to the subagent, so only that clause is dropped.
        sentences = [ORCHESTRATOR_RUNS.sub("", sentence) for sentence in sentences_in(instructions)]
        full_runs = [sentence for sentence in sentences
                     if RUNS_TESTS.search(sentence) and FULL_TESTS.search(sentence)]
        with self.subTest("the full suite is forbidden"):
            self.assertTrue([sentence for sentence in full_runs if NEGATION.search(sentence)],
                            "the instructions don't forbid running the full suite")
        with self.subTest("no instruction runs the full suite"):
            self.assertEqual([sentence for sentence in full_runs if not NEGATION.search(sentence)], [])
        with self.subTest("the covering test files are run"):
            covering = [sentence for sentence in sentences
                        if RUNS_TESTS.search(sentence) and re.search(r"(?i)\b(only|just)\b", sentence)
                        and re.search(r"(?i)\b(cover|exercise|chang|edit|touch)", sentence)]
            self.assertTrue(covering, "the instructions don't limit test runs to the files covering the change")

    def test_given_the_change_step_when_read_then_the_full_suite_waits_for_the_reviewers_pass(self):
        orchestrator, _ = change_step_parts()
        units = text_units(orchestrator)
        with self.subTest("no full run between reviews"):
            skipped = [sentence for sentence in sentences_in(orchestrator)
                       if RUNS_TESTS.search(sentence) and re.search(r"(?i)\b(rounds?|reviews?|reviewers?)\b", sentence)
                       and re.search(r"(?i)\b(between|each|every|during|until)\b", sentence)
                       and NEGATION.search(sentence)]
            self.assertTrue(skipped, "nothing says not to run the full suite between review rounds")
        with self.subTest("no review round runs the tests"):
            limited = re.compile(r"(?i)\b(only|just|failed|baseline|final|last|once more|commit)\b")
            routine = [sentence for unit in units if "reviewer subagent" in unit for sentence in sentences_in(unit)
                       if RUNS_TESTS.search(sentence) and not NEGATION.search(sentence)
                       and not limited.search(sentence)]
            self.assertEqual(routine, [], "a review round still runs the tests")
        with self.subTest("a final run follows the pass"):
            final = [unit for unit in units
                     if any(RUNS_TESTS.search(sentence)
                            and re.search(r"(?i)\b(once more|again|final|last|one more)\b", sentence)
                            and not NEGATION.search(sentence) for sentence in sentences_in(unit))
                     and re.search(r"(?i)\bpass(ed|es)?\b", unit) and re.search(r"(?i)\bcommit", unit)]
            self.assertTrue(final, "no step runs the tests once more after the pass and before the commit")

    def test_given_new_failures_in_the_final_run_when_read_then_the_reviews_left_decide_the_next_step(self):
        orchestrator, _ = change_step_parts()
        units = text_units(orchestrator)
        with self.subTest("a review is left"):
            fixing = [unit for unit in units
                      if re.search(r"(?i)\bfail", unit) and re.search(r"(?i)\bbaseline\b", unit)
                      and re.search(r"(?i)\b(new|another|fresh)\b[^.]*\bchange subagent\b", unit)
                      and re.search(r"(?i)\breview", unit)]
            self.assertTrue(fixing, "new failures aren't sent to a new change subagent and reviewed again")
        with self.subTest("the rerun after the fix"):
            reruns = [sentence for sentence in sentences_in(orchestrator)
                      if RUNS_TESTS.search(sentence) and re.search(r"(?i)\b(only|just)\b", sentence)
                      and re.search(r"(?i)\bfail", sentence)]
            self.assertTrue(reruns, "nothing limits the rerun to the test files that failed")
        with self.subTest("no review is left"):
            recorded = [unit for unit in units
                        if re.search(r"(?i)\b(no|three|third|last)\b[^.]*\breviews?\b", unit)
                        and re.search(r"(?i)\bcommit", unit) and re.search(r"(?i)\bfail", unit)
                        and re.search(r"(?i)\bnote\b(?!-only)", unit)]
            self.assertTrue(recorded, "nothing says to commit and note the failures when no review is left")

    def test_given_a_review_that_passed_when_read_then_it_counts_toward_three_reviews_in_total(self):
        orchestrator, _ = change_step_parts()
        cap = re.compile(r"(?i)\b(at most|no more than|more than|maximum|up to|limit|total|in all|altogether|overall"
                         r"|per change|stop after)\b")
        three = re.compile(r"(?i)\b(three|3)\s+(\w+\s+){0,2}reviews?\b(?!\s+without)|\bfourth review\b")
        counts_pass = re.compile(r"(?i)(?<!not )(?<!n't )(?<!never )(?<!without )"
                                 r"\b(count|includ|whether|even (if|when|after))\w*\b[^.]*\bpass")
        capped = [unit for unit in text_units(orchestrator) if counts_pass.search(unit)
                  and any(three.search(sentence) and (cap.search(sentence) or NEGATION.search(sentence))
                          for sentence in sentences_in(unit))]
        self.assertTrue(capped, "nothing limits a change to three reviews in total, counting a review that passed")

    def result_field_sentences(self):
        """Return the sentences of section 5's `tests:` item, without the text inside its placeholders."""
        items = [unit for unit in text_units(prompt_section(5)) if re.match(r"\s*- `tests:?`", unit)]
        self.assertEqual(len(items), 1, "section 5 has no single `tests:` item")
        return re.split(r"(?<=\.)\s+", PLACEHOLDER.sub("", items[0]))

    def test_given_no_full_run_after_a_pass_when_the_note_is_written_then_tests_is_not_run(self):
        sentences = self.result_field_sentences()
        with self.subTest("the result is from a run after the reviewer's pass"):
            after_pass = [sentence for sentence in sentences
                          if re.search(r"(?i)\b(after|since|once|follow\w*)\b[^.]*\b(pass|review\w*)\b", sentence)]
            self.assertTrue(after_pass, "the field isn't limited to a full run after the reviewer's pass")
        with self.subTest("without that run the field is `not run`"):
            missing = [sentence for sentence in sentences if re.search(r"(?i)`not run\b", sentence)
                       and re.search(r"(?i)\b(no|without|otherwise|unless|never|\w+n't|did not|baseline)\b", sentence)]
            self.assertTrue(missing, "nothing says to write `not run` when no full run followed a pass")
        with self.subTest("the baseline isn't the result"):
            baseline = re.compile(r"(?i)(?<!never )(?<!not )(?<!n't )"
                                  r"\b(use|report|record|give|write)\s+(\S+\s+){0,2}baseline\b")
            self.assertEqual([sentence for sentence in sentences if baseline.search(sentence)], [])

    def test_given_a_rerun_of_failed_files_when_the_note_is_written_then_its_result_precedes_the_earlier_failure(self):
        # loop/review.py keeps only the start of the field, so a rerun result after the failure text can be lost.
        rerun_first = re.compile(r"(?i)\brer[ua]n[^.]*\b(first|before|ahead of|precedes?)\b"
                                 r"|\b(start|begin|lead|open)\w*\s+with\b[^.]*\brer[ua]n"
                                 r"|`rerun\b[^`]*[;,][^`]*\b(full|earlier|first)\b[^`]*`")
        earlier_first = re.compile(r"(?i)\b(full|earlier)\s+(test\s+)?(run|result|failure)\S*\s+first\b(?!\s+lines)")
        ordered = [sentence for sentence in self.result_field_sentences()
                   if rerun_first.search(sentence) and not earlier_first.search(sentence)]
        self.assertTrue(ordered, "the rerun result isn't put before the earlier run's failure text")


class PromptDiagnosisReferenceTests(unittest.TestCase):
    """A96: prompt.md section 2 applies named sections of the post-mortem skill's diagnosis reference."""

    REFERENCE = "skills/implementation-post-mortem/references/diagnose.md"
    APPLIED = {"Establish what happened", "Diagnose the causes", "Choose the remedies"}

    def setUp(self):
        self.section = prompt_section(2)

    def test_given_the_prompt_when_read_then_section_2_names_the_diagnosis_reference_and_it_exists(self):
        self.assertIn(self.REFERENCE, self.section)
        self.assertTrue((PLUGIN_ROOT / self.REFERENCE).is_file(), f"{self.REFERENCE} does not exist")

    def test_given_the_section_names_the_prompt_quotes_when_looked_up_then_each_is_a_heading_in_the_reference(self):
        quoted = set(re.findall(r'["\u201c]([A-Z][^"\u201c\u201d\n]*)["\u201d]', self.section))
        headings = set(re.findall(r"(?m)^#+ (.+?)\s*$", (PLUGIN_ROOT / self.REFERENCE).read_text(encoding="utf-8")))
        self.assertLessEqual(self.APPLIED, quoted, "section 2 doesn't quote every section it applies")
        self.assertLessEqual(quoted, headings, f"section 2 quotes names that aren't headings in {self.REFERENCE}")

    def test_given_the_prompt_when_read_then_the_references_evidence_section_is_not_followed(self):
        excluding = [unit for unit in text_units(self.section) if "Get the evidence" in unit
                     and (NEGATION.search(unit) or re.search(r"(?i)\b(replaces?|instead of|skip|ignore)\b", unit))]
        self.assertTrue(excluding, 'section 2 doesn\'t say to leave out the "Get the evidence" section')

    def test_given_the_prompt_when_read_then_it_says_itself_that_agent_memory_is_never_the_fix(self):
        rules = [sentence for sentence in re.split(r"(?<=[.;:])\s+", self.section)
                 if re.search(r"(?i)\bmemory\b", sentence) and NEGATION.search(sentence)]
        self.assertTrue(rules, "section 2 doesn't say that agent memory is never the fix")
        for rule in rules:
            self.assertNotRegex(rule, r"(?i)skill's|its rule", "section 2 attributes the memory rule to the skill")


class GuideDiscardTests(ImproveTestCase):
    """A89: the guide's ways to discard a blocked fix take it off the listing and leave the others."""

    def assertOnlyDiscarded(self, discarded, kept, refs_before):
        """Only the discarded branch left the listing and the quarantine refs."""
        result = self.improve()
        self.assertSucceeded(result)
        self.assertEqual(set(listed_rows(result.stdout)), {self.stored_item_of(branch)["id"] for branch in kept})
        gone = f"{QUARANTINE_PREFIX}{PLUGIN}/{discarded.removeprefix('auto-improve/')}"
        self.assertEqual(fixtures.local_refs(self.sandbox, self.repo).splitlines(),
                         [line for line in refs_before if line.split()[0] != gone])

    def blocked_and_ready_fixes(self):
        """List a CI-blocked fix, a privacy-blocked one and a ready one, and return their branches."""
        ci, private, ready = (loop_branch(PLUGIN, second) for second in (1, 2, 3))
        fixtures.create_branch(self.sandbox, self.clone, ci, {".github/workflows/x.yml": "name: x\n"})
        fixtures.create_branch(self.sandbox, self.clone, private, {"NOTES.md": jira_style_key() + "\n"})
        fixtures.create_branch(self.sandbox, self.clone, ready, {fixtures.GUIDE_PATH: "Clearer\n"})
        listed = self.improve()
        self.assertSucceeded(listed)
        self.assertEqual(sorted(row[1] for row in listed_rows(listed.stdout).values()),
                         ["blocked: changes CI or git configuration", "blocked: contains private text",
                          "waiting: ready to ship"])
        return ci, private, ready

    def test_given_the_guide_when_read_then_it_says_to_discard_a_blocked_fix_with_dismiss(self):
        explained = [unit for unit in text_units(loop_guide())
                     if re.search(r"(?i)\bdiscard", unit) and re.search(r"(?i)\bblocked\b", unit)
                     and "improve dismiss" in unit]
        self.assertTrue(explained, "the guide doesn't say how to discard a blocked fix with `improve dismiss`")

    def test_given_a_blocked_fix_when_it_is_dismissed_then_only_that_one_leaves_the_listing(self):
        # Given
        ci, *kept = self.blocked_and_ready_fixes()
        refs = fixtures.local_refs(self.sandbox, self.repo).splitlines()

        # When
        result = self.improve("dismiss", str(self.stored_item_of(ci)["id"]))

        # Then
        self.assertSucceeded(result)
        self.assertOnlyDiscarded(ci, kept, refs)

    def test_given_a_blocked_fix_when_its_ref_is_deleted_by_hand_then_only_that_one_leaves_the_listing(self):
        # Given the guide's own commands, or the one 0.2.81's guide gave.
        ci, *kept = self.blocked_and_ready_fixes()
        refs = fixtures.local_refs(self.sandbox, self.repo).splitlines()
        commands = discard_commands() or [f"git -C <your checkout> update-ref -d {QUARANTINE_PREFIX}<repo>/<suffix>"]

        # When
        for command in commands:
            filled = filled_discard_command(command, self.repo, ci)
            result = run(shlex.split(filled), env=self.sandbox.env(), cwd=self.repo)
            self.assertEqual(result.returncode, 0, f"{filled}\n{result.stderr}")

        # Then
        self.assertOnlyDiscarded(ci, kept, refs)


class GuideTests(unittest.TestCase):
    def test_given_the_guide_when_read_then_it_says_the_headless_session_runs_without_hooks(self):
        # A77: the guide doesn't say the read gate and shell guard run there; hooks are disabled, and why.
        headless = [unit for unit in text_units(loop_guide())
                    if re.search(r"(?i)\b(headless|background|reviews?)\b", unit)]
        self.assertFalse([paragraph for paragraph in headless if "read gate" in paragraph
                          or "shell guard" in paragraph and "run there" in paragraph],
                         "the guide says the guard hooks run in the headless session")
        disabled = [paragraph for paragraph in headless
                    if re.search(r"(?i)hooks? (are|is) disabled|disableAllHooks|with(out)? (all )?hooks", paragraph)]
        self.assertTrue(disabled, "no guide paragraph says hooks are disabled in the headless session")

    def test_given_the_guide_when_read_then_the_agent_session_check_is_a_guard_against_mistakes_only(self):
        # A92
        units = [unit for unit in text_units(loop_guide()) if "CLAUDECODE" in unit]
        self.assertTrue(units, "the guide doesn't mention the CLAUDECODE check")
        described = "\n".join(units)
        self.assertNotRegex(described, r"(?i)could otherwise push|get(ting)? around the deny")
        self.assertRegex(described, r"(?i)\b(by mistake|mistakenly|by accident|accidental(ly)?)\b")


class GuideItemTests(unittest.TestCase):
    """What the guide must say about numbered items and where they are kept."""

    def setUp(self):
        self.guide = loop_guide()
        self.units = text_units(self.guide)

    def assertExplained(self, *patterns):
        """One paragraph, list item or table holds text for every pattern."""
        found = [unit for unit in self.units if all(re.search(pattern, unit) for pattern in patterns)]
        self.assertTrue(found, f"nothing in the guide covers all of {patterns}")

    def test_given_the_guide_when_read_then_it_documents_the_item_commands(self):
        for command in (r"`improve show\b", r"`improve dismiss\b", r"`improve --json`"):
            with self.subTest(command=command):
                self.assertRegex(self.guide, command)
        self.assertRegex(self.guide, r"(?m)^\s*#\d+\s{2,}(finding|fix|approval|question)\s{2,}\w+",
                         "the guide shows no listing with a numbered item")

    def test_given_the_guide_when_read_then_each_state_is_named_with_its_label(self):
        lines = self.guide.splitlines()
        for state, label in (("open", "finding"), ("open", "question"), ("blocked", "finding"),
                             ("waiting", "approval"), ("merged", "fix")):
            with self.subTest(state=state):
                self.assertTrue([line for line in lines if re.search(rf"`{state}\b", line)
                                 and re.search(rf"(?i)\b{label}s?\b", line)], f"no line gives {state} its label")
        for state in ("done", "dismissed"):
            with self.subTest(state=state):
                self.assertRegex(self.guide, rf"`{state}\b")

    def test_given_the_guide_when_read_then_each_state_file_says_whether_it_can_be_deleted(self):
        for name in ("state.json", "status.json", "state.lock"):
            with self.subTest(file=name):
                rows = [[cell.strip() for cell in line.strip().strip("|").split("|")]
                        for line in self.guide.splitlines() if re.match(rf"\|\s*`{re.escape(name)}`", line)]
                self.assertTrue([row for row in rows if len(row) >= 3 and row[1]
                                 and re.search(r"(?i)\b(delet\w*|safe|leave|remov\w*)\b", row[-1])],
                                f"no table row says what {name} holds and whether it can be deleted")

    def test_given_the_guide_when_read_then_it_advises_restarting_sessions_after_an_upgrade(self):
        self.assertExplained(r"(?i)\brestart", r"(?i)\bsessions?\b", r"(?i)\b(upgrad|updat)")

    def test_given_the_guide_when_read_then_it_says_a_repo_without_origin_main_lists_as_unreadable(self):
        self.assertExplained(r"(?i)\b(without|no|lacks?|missing)\b[^.]*origin/main|origin/main[^.]*\bmissing\b",
                             r"(?i)\bunreadable\b|\bcan(no|')t (be )?read\b")

    def test_given_the_guide_when_read_then_it_says_comments_in_the_config_are_not_kept(self):
        self.assertExplained(r"config\.toml", r"(?i)\bcomments?\b", r"(?i)\b(not|n't|lost|lose|drop|remov)")

    def test_given_the_guide_when_read_then_it_says_how_a_fix_outside_the_allowed_kinds_lists(self):
        self.assertIn("waiting: changes files you merge yourself", " ".join(self.guide.split()))

    def test_given_the_guide_when_read_then_it_writes_out_no_command_that_runs_on_load(self):
        # Written out, either form would make every later edit of the guide wait (O12).
        self.assertNotIn("!`", self.guide)
        self.assertNotRegex(self.guide, r"(`{3}|~{3})[ \t]*!")


class ReleaseTests(unittest.TestCase):
    def test_given_the_release_when_manifests_are_read_then_both_carry_the_same_version(self):
        # When
        versions = {relative: json.loads((PLUGIN_ROOT / relative).read_text(encoding="utf-8"))["version"]
                    for relative in ("plugin.json", ".claude-plugin/plugin.json")}

        # Then
        for relative, version in versions.items():
            with self.subTest(manifest=relative):
                self.assertRegex(version, r"\A[0-9]+\.[0-9]+\.[0-9]+\Z")
        self.assertEqual(versions["plugin.json"], versions[".claude-plugin/plugin.json"])

    def test_given_the_offline_workflow_when_read_then_it_runs_on_ubuntu_and_macos(self):
        # When
        workflow = (PLUGIN_ROOT / ".github" / "workflows" / "offline.yml").read_text(encoding="utf-8")

        # Then
        self.assertIn("matrix", workflow)
        self.assertIn("ubuntu-24.04", workflow)
        self.assertIn("macos-latest", workflow)

    def test_given_the_offline_workflow_when_read_then_it_sets_up_python_3_12_from_a_pinned_action(self):
        # When
        workflow = (PLUGIN_ROOT / ".github" / "workflows" / "offline.yml").read_text(encoding="utf-8")

        # Then
        self.assertRegex(workflow, r"uses:\s*actions/setup-python@[0-9a-f]{40}\b")
        self.assertRegex(workflow, r"(?m)python-version:\s*['\"]?3\.12['\"]?\s*$")

    def test_given_the_repo_ignore_file_when_read_then_python_caches_are_ignored(self):
        # When
        path = PLUGIN_ROOT / ".gitignore"
        lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []

        # Then
        self.assertIn("__pycache__/", lines)
        self.assertIn("*.pyc", lines)


if __name__ == "__main__":
    unittest.main()
