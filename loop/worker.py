"""Background worker: run a headless Claude Code triage for each queued session, oldest first.

One worker runs at a time, guarded by an flock on worker.lock, which the claude child also holds until it exits.
It exits 0 when the queue is empty, when another worker holds the lock, or when the loop is not configured. It
exits 1 without running anything when the state directory is in a temporary area the sandbox lets the agent write.

Each item runs in a fresh directory, <state>/runs/<session_id>/, under Claude Code's sandbox, which lets the agent
write only there. The worker clones every configured repo into <run>/clones/, holding no earlier branch. After the
agent exits, the worker kills its process group, appends the agent's note to notes.jsonl, stages the clones'
auto-improve/* branches, applies the note through loop/review.py (which turns the accepted branches into quarantine
refs and the findings into items) and deletes the run directory. A note that can't be applied is logged, the session
moves to queue/failed/, and the branches it names that pass the rules needing no state are kept as quarantine refs, so
a session never runs twice because applying its note failed. A queued item is claimed by moving it to queue/processing/
and leaves it, for queue/failed/ or deletion, whatever is raised while it runs (R1-66). A run directory that can't be
removed is logged and left, and the next run of that session takes a new name. A runs/ that is a link is used and never
emptied, since its target may hold files the loop never made (R1-81). A queued session that can be neither deleted nor
moved to queue/failed/ stays in queue/processing/ and ends the worker (R1-78).

worker.lock names its holder in JSON while a run lasts and is emptied before the lock is let go. State is loaded
before each session; a state the worker can't use is logged and ends the run before Claude starts.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import shlex
import stat
import subprocess
import sys
import tempfile
import traceback
from typing import NamedTuple

sys.dont_write_bytecode = True
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT))

from loop import common, config as loop_config, reconcile, refs, review, state as loop_state  # noqa: E402
from loop.config import Repo  # noqa: E402

PROMPT_FILE = PLUGIN_ROOT / "loop" / "prompt.md"
# The headless agent must not publish anything: only `improve ship`, which the user runs, pushes or writes to GitHub.
DENIED_COMMANDS = ("git push", "gh pr", "gh api", "gh issue", "gh release", "gh repo")
# A user's RTK PreToolUse hook rewrites `gh pr list` to `rtk gh pr list`, which the plain patterns don't match.
DISALLOWED_TOOLS = (
    *(f"Bash({command}:*)" for command in DENIED_COMMANDS),
    *(f"Bash(rtk {command}:*)" for command in DENIED_COMMANDS),
    # Deferred and background tools need no permission, so dontAsk doesn't stop them; a scheduled wakeup kept
    # claude -p alive, holding worker.lock, long after the agent finished.
    "ScheduleWakeup", "CronCreate", "CronDelete", "Monitor", "RemoteTrigger", "PushNotification",
)
DEFAULT_TIMEOUT_SECONDS = 3600
BWRAP_CHECK_SECONDS = 10
# Credential files under the user's home that the agent's Read tool is denied, as a second barrier behind the
# sandbox's lack of network access.
CREDENTIAL_PATHS = (".ssh/**", ".config/gh/**", ".git-credentials", ".netrc", ".config/git/credentials", ".aws/**")
DEFAULT_MODEL = "claude-opus-5-5"
AGENT_PLUGINS = ("independent-implementation",)
MAX_NOTE_BYTES = 64 * 1024
# A session id may be this long, so a suffix still leaves a name a file system takes.
RUN_NAME_LIMIT = 200
IDENTITY_KEYS = ("user.name", "user.email")
NOTE_VERDICTS = ("clean", "note-only", "changed")
LATEST = float("inf")
REVIEW_RUN = "review"
STATE_ERRORS = (loop_state.NewerStateError, loop_state.StateFileError, loop_config.ConfigError)


class Workspace(NamedTuple):
    """The configured repos the agent can work on in this run, each with its clone in the run directory."""

    user_repos: list[Repo]
    clones: list[Path]


# Queue


def read_item(path: Path) -> dict | None:
    try:
        item = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, *common.JSON_ERRORS):
        return None
    return item if isinstance(item, dict) else None


def parse_time(text: object) -> datetime | None:
    """Return an ISO-8601 time as an aware datetime, reading a time without an offset as UTC, or None."""
    try:
        stamp = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def queued_order(path: Path) -> tuple[float, str]:
    """Sort key: queued_at as a UTC timestamp, then the file name. Unreadable times sort last."""
    stamp = parse_time((read_item(path) or {}).get("queued_at"))
    return (stamp.timestamp() if stamp else LATEST), path.name


def next_item(queue: Path) -> Path | None:
    """Rescan the queue and return the oldest unclaimed item."""
    pending = list(queue.glob("*.json"))
    return min(pending, key=queued_order) if pending else None


def json_lines(path: Path) -> list[object]:
    """Return each line of a JSONL file that parses, skipping the rest. A missing file has no lines."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return parse_lines(text)


def parse_lines(text: str) -> list[object]:
    """Parse each line that is JSON. Only a newline ends a line: JSON allows U+2028, U+0085 and the like in a string."""
    parsed = []
    for line in text.split("\n"):
        try:
            parsed.append(json.loads(line))
        except common.JSON_ERRORS:
            continue
    return parsed


def already_noted(notes_history: Path, session_id: str, queued_at: str) -> bool:
    """Tell whether notes.jsonl holds a note for the session whose run started after the item was queued.

    Only `run_started` counts; `at` is ignored. A missing or unparseable time on either side doesn't match.
    """
    queued = parse_time(queued_at)
    if queued is None:
        return False
    starts = [parse_time(note.get("run_started")) for note in json_lines(notes_history)
              if isinstance(note, dict) and note.get("session") == session_id]
    return any(started is not None and started > queued for started in starts)


# Notes


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def select_note(note_path: Path, session_id: str, run_started: str) -> dict:
    """Return the agent's first valid note line with `at` and `run_started` set, or a failed note when none qualifies.

    A valid line is a JSON object whose session is the item's and whose verdict is clean, note-only or changed. Only
    the fields a note may have are kept (R1-44), and a line that can't be read is not valid. The given `run_started`
    replaces any value the agent wrote.
    """
    now = now_utc()
    for note in parse_lines(read_note_file(note_path)):
        if isinstance(note, dict) and note.get("session") == session_id and note.get("verdict") in NOTE_VERDICTS:
            return {**review.stored_fields(note), "at": now, "run_started": run_started}
    return {"session": session_id, "verdict": "failed", "cause": "no valid note", "at": now, "run_started": run_started}


def read_note_file(note_path: Path) -> str:
    """Return the agent's note file text, or "" unless it is a regular file of at most MAX_NOTE_BYTES.

    The agent controls the run directory, so the file is opened without following a link or blocking on a FIFO,
    and checked through the open descriptor before anything is read.
    """
    try:
        descriptor = os.open(note_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return ""
    try:
        status = os.fstat(descriptor)
        if not stat.S_ISREG(status.st_mode) or status.st_size > MAX_NOTE_BYTES:
            return ""
        return os.read(descriptor, MAX_NOTE_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return ""
    finally:
        os.close(descriptor)


def append_note(state: Path, note: dict) -> None:
    with common.open_private_append(state / "notes.jsonl") as notes:
        notes.write(json.dumps(note) + "\n")


def failed_note(session_id: str, cause: str, run_started: str) -> dict:
    return {"session": session_id, "verdict": "failed", "cause": cause, "at": now_utc(), "run_started": run_started,
            "run": REVIEW_RUN}


# Clones


def prepare_clones(config: dict, state: Path, run_dir: Path) -> Workspace:
    """Clone each configured repo into <run>/clones/, unable to push, and record the repos skipped in skipped.json.

    A repo without a readable origin or a git identity, or whose clone fails, is logged and left out of this run.
    """
    clones = common.make_private_directory(run_dir / "clones")
    workspace = Workspace([], [])
    skipped = []
    environment = common.no_push_environment(os.environ, PLUGIN_ROOT)
    # The worker's own clone may authenticate through the SSH agent; claude never gets it. ssh_no_push
    # and pushInsteadOf still refuse pushes.
    if os.environ.get("SSH_AUTH_SOCK"):
        environment["SSH_AUTH_SOCK"] = os.environ["SSH_AUTH_SOCK"]
    try:
        for repo in loop_config.repos(loop_config.with_defaults(config)):
            clone = clones / repo.path.name
            problem = create_clone(repo.path, clone, environment)
            if problem:
                log_line(state, f"skipping {repo.path}: {problem}")
                skipped.append(str(repo.path))
                continue
            workspace.user_repos.append(repo)
            workspace.clones.append(clone)
    finally:
        common.remove_tree(Path(environment["GH_CONFIG_DIR"]))
    write_skipped(state, skipped)
    return workspace


def create_clone(repo: Path, clone: Path, environment: dict) -> str | None:
    """Clone the repo's GitHub origin over https and give the clone the repo's identity. Return the problem met, or
    None. The clone holds no earlier branch: a revision seeds only the branch of its own item (Release 3).

    The identity is checked first, so no clone is made for a repo that can't commit under the user's identity.
    """
    origin = common.git_output(repo, "remote", "get-url", "origin") if common.is_directory(repo) else None
    if not origin:
        return "no readable origin"
    identity = {key: common.git_output(repo, "config", "--get", key) for key in IDENTITY_KEYS}
    missing = [key for key, value in identity.items() if not value]
    if missing:
        return f"{' and '.join(missing)} not set in the repo"
    steps = (
        (clone.parent, ("clone", "--quiet", common.clone_url(origin), str(clone))),
        *((clone, ("config", key, value)) for key, value in identity.items()),
    )
    for directory, arguments in steps:
        result = common.git(directory, *arguments, env=environment, inherit=False)
        if result.returncode != 0:
            return f"git {arguments[0]} failed: {result.stderr.strip()}"
    return None


def write_skipped(state: Path, repos: list[str], items: tuple[str, ...] = ()) -> None:
    """Record what this run skipped, for the SessionStart message: repos, and items the preflight refused."""
    document = {"repos": repos, **({"items": list(items)} if items else {})}
    common.write_atomically(state / "skipped.json", json.dumps(document) + "\n")


# The agent


def build_prompt(item: dict, config: dict, state: Path, run_dir: Path, workspace: Workspace) -> str:
    """Return prompt.md, a blank line, then a fenced json block describing the session."""
    session = {
        "session_id": item.get("session_id"),
        "transcript_path": item.get("transcript_path"),
        "cwd": item.get("cwd"),
        "reason": item.get("reason"),
        "notes_path": str(run_dir / "note.jsonl"),
        "notes_history": str(state / "notes.jsonl"),
        "repos": [str(clone) for clone in workspace.clones],
        "user_repos": [str(repo.path) for repo in workspace.user_repos],
        "marketplace": config.get("marketplace"),
        "plugin_root": str(PLUGIN_ROOT),
    }
    instructions = PROMPT_FILE.read_text(encoding="utf-8").rstrip()
    return f"{instructions}\n\n```json\n{json.dumps(session, indent=2)}\n```\n"


def agent_model(config: dict) -> str:
    """Return the model config.toml names, or the default."""
    model = config.get("model")
    return model if isinstance(model, str) and model else DEFAULT_MODEL


def claude_arguments(prompt: str, run_dir: Path, model: str, marketplace_name: str) -> list[str]:
    """Return the arguments after the claude command: the prompt, only managed settings, the model, dontAsk mode,
    the sandbox settings and the tools it may not use.

    `--setting-sources ""` keeps user, project and local settings out, so the settings below enable the plugin
    the prompt needs. The sandbox lets Bash write only in the cwd, the run directory, and the allow-list lets the
    agent read anywhere and edit only there. `Edit(//<path>/**)` is Claude Code's form for an absolute path.
    The deny list names the user's credential files under the resolved $HOME, read now.
    """
    home = str(Path(os.environ.get("HOME") or Path.home()).resolve()).lstrip("/")
    settings = {
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
        },
        "permissions": {
            "allow": ["Read", "Grep", "Glob", "Agent", "Skill", f"Edit(//{str(run_dir).lstrip('/')}/**)"],
            "deny": [f"Read(//{home}/{path})" for path in CREDENTIAL_PATHS],
        },
        "enabledPlugins": {f"{plugin}@{marketplace_name}": True for plugin in AGENT_PLUGINS},
        # Hook code runs outside the sandbox, as the user. A hook that runs git in the agent's writable directory
        # would let planted repo config run a program, so no hook runs in the headless session.
        "disableAllHooks": True,
    }
    return ["-p", prompt, "--setting-sources", "", "--model", model, "--permission-mode", "dontAsk",
            "--settings", json.dumps(settings), "--disallowedTools", *DISALLOWED_TOOLS]


def timeout_seconds() -> int:
    """Return the run timeout: IMPROVEMENT_LOOP_TIMEOUT when it is a positive integer, else one hour."""
    return common.seconds_from_environment("IMPROVEMENT_LOOP_TIMEOUT", DEFAULT_TIMEOUT_SECONDS)


def run_claude(arguments: list[str], run_dir: Path, log_path: Path, lock) -> int | None:
    """Run the headless agent in the run directory, unable to push or call gh, with its output in the session log.

    Return its exit code, or None when it can't start or outlives the timeout. Session variables such as CLAUDECODE
    pass through unchanged.
    """
    command = shlex.split(os.environ.get("IMPROVEMENT_LOOP_CLAUDE", "claude"))
    environment = {**common.no_push_environment(os.environ, PLUGIN_ROOT), "IMPROVEMENT_LOOP_WORKER": "1"}
    environment.pop(common.ALLOW_TEMP_STATE, None)
    try:
        return run_agent([*command, *arguments], run_dir, log_path, environment, lock)
    finally:
        common.remove_tree(Path(environment["GH_CONFIG_DIR"]))


def run_agent(command: list[str], run_dir: Path, log_path: Path, environment: dict, lock) -> int | None:
    """Start the agent in its own session with output in the log, wait for it up to the timeout, then kill its
    process group, so no process it started outlives the run.

    The agent inherits the worker.lock descriptor, so the lock stays held while it runs even if the worker dies,
    and worker.lock names its pid beside the worker's.
    """
    limit = timeout_seconds()
    with common.open_private_append(log_path) as log:
        try:
            agent = subprocess.Popen(
                command, cwd=run_dir, env=environment, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, start_new_session=True, pass_fds=(lock.fileno(),),
            )
        except OSError as error:
            log.write(f"could not start {command!r}: {error}\n")
            return None
        common.set_agent_pid(lock, agent.pid)
        try:
            returncode = agent.wait(timeout=limit)
        except subprocess.TimeoutExpired:
            log.write(f"killed after {limit} seconds\n")
            returncode = None
        common.kill_process_group(agent)
        return returncode


# One item


class UnsettledClaim(Exception):
    """A claimed session could be neither deleted nor moved to queue/failed/, so it stays in queue/processing/."""


def process(path: Path, config: dict, state: Path, lock) -> None:
    """Claim one queued session into queue/processing/ and run it, unless notes.jsonl shows it already ran.

    queue/failed/ is made and a file moved into it before the claim, so a session that fails always has somewhere to go
    and a queue where it can't be is left untouched (R1-78, R1-82). The claimed file is deleted on success and moved to
    queue/failed/ otherwise, whatever is raised while it runs (R1-66): an error is logged and the next session runs. A
    claim that still can't be settled stays in processing/ and raises UnsettledClaim, which ends this worker: the next
    worker requeues it, and its note, when one was recorded, keeps Claude from running it again. A shutdown such as
    KeyboardInterrupt still ends the worker, after the claim has left processing/, where every worker would requeue it
    first.
    """
    queue = path.parent
    failed, processing = require_settling_directories(queue)
    claimed = processing / path.name
    os.replace(path, claimed)
    succeeded = False
    try:
        succeeded = run_claimed(claimed, config, state, lock)
    except Exception:  # noqa: BLE001 - whatever failed, this session fails and the next one runs.
        log_error(state)
    finally:
        settled = settle_claim(claimed, failed, succeeded, state)
    if not settled:
        raise UnsettledClaim(f"{claimed} could not be settled; it stays in queue/processing/")


def require_settling_directories(queue: Path) -> tuple[Path, Path]:
    """Make queue/failed/ and queue/processing/, readable only by the user, and prove that a file can move from the
    second to the first, as filing a failed session does, which fails between two disks even when a file can be made in
    each (R1-82). Return (failed, processing). Raises OSError otherwise, and leaves no probe in either directory. The
    probe's name doesn't end in .json, so it is never taken for a session, whenever the worker stops."""
    failed = common.make_private_directory(queue / "failed")
    processing = common.make_private_directory(queue / "processing")
    descriptor, name = tempfile.mkstemp(dir=processing, prefix=".probe-", suffix=".tmp")
    os.close(descriptor)
    probe = Path(name)
    try:
        os.replace(probe, failed / probe.name)
    finally:
        probe.unlink(missing_ok=True)
        (failed / probe.name).unlink(missing_ok=True)
    return failed, processing


def run_claimed(claimed: Path, config: dict, state: Path, lock) -> bool:
    """Run a claimed session. Return whether it is done: it ran and succeeded, or notes.jsonl shows it already ran."""
    item = read_item(claimed)
    if item is None:
        return False
    if already_noted(state / "notes.jsonl", item.get("session_id"), item.get("queued_at")):
        return True
    return run_item(item, claimed.stem, config, state, lock)


def settle_claim(claimed: Path, failed: Path, succeeded: bool, state: Path) -> bool:
    """Delete a claimed item that succeeded and move any other into queue/failed/. Return whether the claim is gone from
    queue/processing/. Never raises an error of its own: a claim that can't be settled is logged and stays."""
    try:
        if succeeded:
            claimed.unlink(missing_ok=True)
        else:
            os.replace(claimed, failed / claimed.name)
    except OSError:
        log_error(state)
        return False
    return True


def refuse_item(state: Path, name: str, note: dict) -> None:
    """Record a failed note for an item the worker will not run, and count it as skipped."""
    append_note(state, note)
    write_skipped(state, [], (name,))


def bwrap_problem() -> str | None:
    """On Linux, run `bwrap --ro-bind / / true` and return the cause when bwrap can't set up a sandbox, else None.

    Having bwrap on PATH is not enough: user namespaces may be restricted. The cause names the first line bwrap wrote
    to stderr. macOS needs no check.
    """
    if not sys.platform.startswith("linux"):
        return None
    try:
        result = subprocess.run(["bwrap", "--ro-bind", "/", "/", "true"], capture_output=True, text=True,
                                errors="replace", stdin=subprocess.DEVNULL, timeout=BWRAP_CHECK_SECONDS, check=False)
    except subprocess.TimeoutExpired:
        return f"sandbox not working: bwrap failed (timed out after {BWRAP_CHECK_SECONDS} s)"
    except OSError as error:
        return f"sandbox not working: bwrap failed ({error})"
    if result.returncode == 0:
        return None
    lines = result.stderr.strip().splitlines()
    return f"sandbox not working: bwrap failed ({lines[0].strip() if lines else f'exit {result.returncode}'})"


def apply_review(item: dict, note: dict, state: Path, workspace: Workspace, run_id: str) -> bool:
    """Stage the clones' branches, apply the note to the items and refs, and delete the staging refs again.

    The note is already in notes.jsonl. When applying fails for any reason, the failure is logged with its traceback,
    each branch the note names that passes the rules needing no state is kept as a quarantine ref (R1-29), and the
    result is False, so the session is counted as failed and never runs again.
    """
    pairs = list(zip(workspace.user_repos, workspace.clones))
    try:
        staged = review.stage_branches(state, pairs, run_id, note)
        session = review.session_info({**item, "session_id": note["session"]}, workspace.user_repos)
        review.apply_note(state, note, session, staged)
        return True
    except Exception:  # noqa: BLE001 - whatever failed, the note is kept and the branches are saved below.
        log_error(state)
        keep_unapplied_fixes(state, note, workspace, run_id)
        return False
    finally:
        review.delete_staging(workspace.user_repos, run_id)


def keep_unapplied_fixes(state: Path, note: dict, workspace: Workspace, run_id: str) -> None:
    """Quarantine what a note that couldn't be applied named, from whatever the run staged. It depends on no state file
    and the configuration the run started with, and never raises: a failure here is logged."""
    try:
        staged = review.staged_branches(workspace.user_repos, run_id)
        review.quarantine_unapplied(state, note, workspace.user_repos, staged)
    except Exception:  # noqa: BLE001 - this is the last resort; nothing may escape it.
        log_error(state)


def run_item(item: dict, fallback_name: str, config: dict, state: Path, lock) -> bool:
    """Run one session in a fresh run directory, record its note, then apply it. Return whether the agent exited 0 and
    the note was applied."""
    session_id = item.get("session_id")
    name = run_name(session_id, fallback_name)
    checked = now_utc()
    missing = common.missing_sandbox_tools()
    if missing:
        log_line(state, f"not running {name}: the sandbox needs {', '.join(missing)}")
        refuse_item(state, name, failed_note(session_id, f"sandbox tools missing: {', '.join(missing)}", checked))
        return False
    broken = bwrap_problem()
    if broken:
        log_line(state, f"not running {name}: {broken}")
        refuse_item(state, name, failed_note(session_id, broken, checked))
        return False

    run_dir = make_run_directory(state, name)
    try:
        workspace = prepare_clones(config, state, run_dir)
        prompt = build_prompt(item, config, state, run_dir, workspace)
        marketplace = Path(config.get("marketplace") or "")
        arguments = claude_arguments(prompt, run_dir, agent_model(config),
                                     common.marketplace_name(marketplace) or marketplace.name)
        run_started = now_utc()
        returncode = run_claude(arguments, run_dir, state / "logs" / f"{name}.log", lock)
        note = {**select_note(run_dir / "note.jsonl", session_id, run_started), "run": REVIEW_RUN}
        append_note(state, note)
        applied = apply_review(item, note, state, workspace, secrets.token_hex(6))
    finally:
        remove_run_directory(state, run_dir)
    return returncode == 0 and applied


def run_name(session_id: object, fallback_name: str) -> str:
    """Return the name the run's directory and log carry: the session id, else the queue file's name, when it can be a
    file name, else a random one. A name such as `..` would put the run in the state directory itself."""
    for candidate in (session_id, fallback_name):
        if common.is_safe_session_id(candidate):
            return candidate
    return f"session-{secrets.token_hex(4)}"


def make_run_directory(state: Path, name: str) -> Path:
    """Make and return <state>/runs/<name>, or, when anything is there already, a directory with a random suffix on the
    name. Nothing is removed to make room, since in a linked runs/ it may be the user's own (R1-81), and a run
    directory that is left behind is never reused (R1-66). The directory is new, so it is the worker's and the only
    thing the worker removes there."""
    runs = (state / "runs").resolve()
    try:
        (runs / name).mkdir(mode=common.PRIVATE_DIRECTORY_MODE)
    except FileExistsError:
        return Path(tempfile.mkdtemp(prefix=f"{name[:RUN_NAME_LIMIT]}-", dir=runs))
    return runs / name


def remove_run_directory(state: Path, run_dir: Path) -> bool:
    """Remove a run directory the worker made, or an ordinary runs/ with what a worker left in it, whatever the agent
    did to its permissions or depth. Return whether it is gone; when not, say so in the log, since what is left stays
    until the user removes it."""
    if common.remove_tree(run_dir):
        return True
    log_line(state, f"{run_dir} could not be removed; it is left as it is and never reused")
    return False


# Draining the queue


def requeue_abandoned(queue: Path) -> None:
    """Move items a crashed worker left in queue/processing/ back to the queue, unless the session was queued
    again meanwhile, in which case the newer item is kept."""
    processing = queue / "processing"
    for path in processing.glob("*.json") if processing.is_dir() else ():
        if (queue / path.name).exists():
            path.unlink()
        else:
            os.replace(path, queue / path.name)


def prepare_state(state: Path) -> None:
    """Create logs/, notes.jsonl and runs/ readable only by the user, and remove what a crashed worker left in an
    ordinary runs/. What can't be removed is logged and left, and no run uses it (R1-66).

    Holding worker.lock means no agent is running, because each agent holds the lock until it exits. A link in place of
    runs/, which a user may point at another disk, is used and never emptied, since what it leads to may hold files the
    loop never made (R1-81). One that leads to no directory raises NotADirectoryError, which ends the worker with the
    queue untouched, since the disk may only be unplugged.
    """
    common.make_private_directory(state / "logs")
    common.open_private_append(state / "notes.jsonl").close()
    runs = state / "runs"
    if not runs.is_symlink():
        remove_run_directory(state, runs)
    elif not runs.is_dir():
        raise NotADirectoryError(f"{runs} is a link that leads to no directory; the worker did not run")
    common.make_private_directory(runs)


def load_state(state: Path) -> bool:
    """Load and reconcile state, as every session's start does. Return False, after logging why, when the state
    can't be used: a newer plugin version wrote it, state.json, published.json or config.toml doesn't parse. Nothing
    is written in that case, and the queue is left as it is."""
    try:
        with loop_state.transaction(state) as loaded:
            if not reconcile.apply(loaded):
                log_line(state, "not running: published.json does not parse, so the loop can't tell which fixes were "
                                "published; fix or move it away (R1-39)")
                return False
    except STATE_ERRORS as error:
        log_line(state, str(error))
        return False
    return True


def delete_stale_staging(state: Path) -> None:
    """Delete the staging refs a crashed run left, in every configured repo. Holding worker.lock means none is live."""
    try:
        settings = loop_config.load(state)
    except loop_config.ConfigError:
        return
    for repo in loop_config.repos(loop_config.with_defaults(settings or {})):
        refs.delete_staging(repo.path)


def drain(config: dict, state: Path, lock) -> None:
    """Process queued sessions, oldest first, rescanning after each, until the queue is empty or state can't be used."""
    queue = state / "queue"
    requeue_abandoned(queue)
    delete_stale_staging(state)
    usable = load_state(state)
    while usable:
        reconcile.sweep(state)
        path = next_item(queue)
        if path is None:
            break
        process(path, config, state, lock)
        usable = load_state(state)


def drain_while_locked(config: dict, state: Path) -> bool:
    """Drain the queue under worker.lock. Return whether the lock was taken and no failure was logged.

    It returns False when another process holds the lock, or when a failure was logged, so a repeating failure
    ends the run instead of looping.
    """
    lock = common.acquire_worker_lock(state, "review", "session-end")
    if lock is None:
        return False
    try:
        prepare_state(state)
        drain(config, state, lock)
    except Exception:  # noqa: BLE001 - a failure is logged; the worker still exits 0.
        log_error(state)
        return False
    finally:
        common.release_worker_lock(lock)
        # The agents are gone and this process no longer holds the lock. A fresh flock would conflict with this
        # process's own descriptor, so the check runs after closing it, and a holder may also be a worker that
        # started in between.
        if lock_still_held(state / "worker.lock"):
            log_line(state, "lock still held after the agent exited, by a process the agent started or by a "
                            "newly started worker")
    return True


lock_still_held = common.lock_still_held
log_line = common.log_line


def log_error(state: Path) -> None:
    """Log the exception being handled, with its traceback. A log that can't be written is all there is to lose."""
    try:
        logs = common.make_private_directory(state / "logs")
        with common.open_private_append(logs / "worker.log") as log:
            log.write(f"{datetime.now(timezone.utc).isoformat()}\n{traceback.format_exc()}\n")
    except OSError:
        pass


def work_remains(state: Path) -> bool:
    """Tell whether a session was queued, or a dismissal left a ref, after the last pass released the lock."""
    return next_item(state / "queue") is not None or reconcile.has_dismissed_refs(state)


def main() -> int:
    """Drain the queue, then look once more after releasing the lock.

    A hook can queue a session and start a worker between this worker's last scan and its unlock; that worker
    finds the lock held and exits. The recheck runs once, so a ref git refuses to delete can't make it loop.
    """
    state = common.state_dir()
    try:
        config = loop_config.load(state)
    except loop_config.ConfigError as error:
        log_line(state, str(error))
        return 0
    if config is None:
        return 0
    refusal = common.temp_state_reason(state, os.environ, tempfile.gettempdir())
    if refusal is not None:
        log_line(state, f"not running: {refusal}; set XDG_STATE_HOME to a directory outside it and reinstall")
        return 1
    if drain_while_locked(config, state) and work_remains(state):
        drain_while_locked(config, state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
