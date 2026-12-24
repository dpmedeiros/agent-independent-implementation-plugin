"""What one review of a session is made of: the clones, the input, the agent, the note.

`loop/runner.py` orders these steps and owns the run lock, the queue and `improve review`; this module holds the
steps. Each review runs in a fresh directory, <state>/runs/<session id>/, under Claude Code's sandbox, which lets the
agent write only there. The clones in <run>/clones/ are made from the user's checkouts, whose `origin/*` refs a refresh
from GitHub brought up to date, and hold no branch of the agent's before it starts. After the agent exits, its process
group is killed, its note is read, the clones' auto-improve/* branches are staged, and the note is applied through
loop/review.py, which turns the accepted branches into quarantine refs and the findings into items. A note that can't
be applied is still kept, with `unapplied`, and the branches it names that pass the rules needing no state are kept as
quarantine refs, so a session never runs twice because applying its note failed. A run directory that can't be removed
is logged and left, and the next run of that session takes a new name. A runs/ that is a link is used and never
emptied, since its target may hold files the loop never made (R1-81).

`python3 loop/worker.py` is the process `SessionEnd` starts: it drains the queue (`runner.queue_main`).
"""

from datetime import datetime, timezone
from itertools import chain
import json
import os
from pathlib import Path
import secrets
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import traceback
from typing import Callable, NamedTuple

sys.dont_write_bytecode = True
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT))

from loop import common, config as loop_config, review, state as loop_state  # noqa: E402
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
CLONE_SECONDS = 600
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
UNAPPLIED_CHARACTERS = 300
# R3-22: for each list of the input, its most entries and its most bytes as JSON; and the prompt's most bytes.
INPUT_CAPS = {"commits": (100, 25000), "open_items": (50, 25000), "reasons": (50, 15000)}
PROMPT_BYTES = 100000
TIME_FORMAT = "%Y-%m-%d %H:%M"
UNKNOWN_TIME = "an unknown time"


class Workspace(NamedTuple):
    """The configured repos the agent can work on in this run, each with its clone in the run directory, the repos
    (key, time) whose refresh failed, and what to say about the repos left out."""

    user_repos: list[Repo]
    clones: list[Path]
    stale: list[tuple[str, str]]
    problems: list[str]


class InputTooLarge(Exception):
    """The prompt is over PROMPT_BYTES."""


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


def failed_note(session_id: str, cause: str, run_started: str, run: str) -> dict:
    return {"session": session_id, "verdict": "failed", "cause": cause, "at": now_utc(), "run_started": run_started,
            "run": run}


def finish_review(state: Path, note: dict, apply: Callable[[dict], None]) -> dict:
    """Apply a note, append it and remove active_run.json (R3-18). An `Exception` from `apply` is logged with its
    traceback and recorded in the note as `unapplied`, so the note is kept all the same. Anything else, such as
    Ctrl+C, appends nothing and leaves active_run.json, which the next run records as `interrupted` (R3-16). An
    `OSError` from the append is raised, and active_run.json stays; one from removing the file is only logged.
    Return the note as appended."""
    try:
        apply(note)
    except Exception as error:  # noqa: BLE001 - whatever failed, the note is kept.
        log_error(state)
        lines = str(error).splitlines()
        text = f"{type(error).__name__}: {lines[0]}" if lines and lines[0] else type(error).__name__
        note = {**note, "unapplied": text[:UNAPPLIED_CHARACTERS]}
    append_note(state, note)
    try:
        (state / "active_run.json").unlink(missing_ok=True)
    except OSError:
        log_error(state)  # The note is recorded, so the next run only removes the file (R3-16).
    return note


# Clones


def seconds_text(count: int) -> str:
    return f"{count} second" if count == 1 else f"{count} seconds"


def first_line(text: str, fallback: str) -> str:
    lines = text.strip().splitlines()
    return lines[0] if lines else fallback


def last_fetch_time(checkout: Path) -> str:
    """Return the local time the checkout was last fetched, from the modification time of its FETCH_HEAD, which a failed
    fetch empties: an unknown time when the file is missing or empty."""
    path = common.checkout_output(checkout, "rev-parse", "--git-path", "FETCH_HEAD")
    try:
        status = (checkout / path).stat() if path else None
    except OSError:
        status = None
    if status is None or status.st_size == 0:
        return UNKNOWN_TIME
    return datetime.fromtimestamp(status.st_mtime).strftime(TIME_FORMAT)


def refresh(repo: Repo, state: Path) -> str | None:
    """Bring the checkout's `refs/remotes/origin/*` up to date from GitHub (R3-21). Return None when that worked, else
    the time of the last fetch, after logging why. The checkout's origin is its configured URL, before any `insteadOf`
    rule rewrites it. Raises CheckoutUnreadable when a read of the checkout ran out of time (R3-44)."""
    since = last_fetch_time(repo.path)
    seconds = common.fetch_seconds()
    name = common.normalize_repo_url(common.checkout_output(repo.path, "config", "--get", "remote.origin.url") or "")
    if name is None:
        reason = "no GitHub origin"
    else:
        prune = "--prune" if common.fetch_prunes(repo.path) else "--no-prune"
        try:
            result = common.github_git(
                repo.path, *common.NO_BUNDLE_URI, "fetch", "--quiet", "--no-tags", "--no-prune-tags",
                "--no-recurse-submodules", "--no-auto-maintenance", "--refmap=", prune, f"https://{name}.git",
                "+refs/heads/*:refs/remotes/origin/*", seconds=seconds)
        except subprocess.TimeoutExpired:
            result, reason = None, f"ran out of time after {seconds_text(seconds)}"
        else:
            reason = first_line(result.stderr, f"git exited with status {result.returncode}")
        if result is not None and result.returncode == 0:
            return None
    log_line(state, f"couldn't fetch {repo.key} ({reason}); reviewing against origin refs from {since}")
    return since


def prepare_clones(config: dict, state: Path, run_dir: Path, refreshed: dict) -> Workspace:
    """Refresh each configured repo not yet refreshed in this run (`refreshed` says what came of it), then clone it
    from the checkout into <run>/clones/, unable to push, and record the repos skipped in skipped.json.

    A repo without a git identity, or whose clone fails, is logged and left out of this run."""
    clones = common.make_private_directory(run_dir / "clones")
    workspace = Workspace([], [], [], [])
    skipped = []
    environment = {**common.no_push_environment(os.environ, PLUGIN_ROOT), "GIT_CONFIG_GLOBAL": "/dev/null"}
    try:
        for repo in loop_config.repos(loop_config.with_defaults(config)):
            problem = refresh_and_clone(repo, state, clones / repo.path.name, environment, refreshed)
            if problem:
                log_line(state, f"skipping {repo.path}: {problem}")
                skipped.append(str(repo.path))
                workspace.problems.append(f"{repo.key} wasn't available to the review: {problem}")
                continue
            workspace.user_repos.append(repo)
            workspace.clones.append(clones / repo.path.name)
            if refreshed[repo.path] is not None:
                workspace.stale.append((repo.key, refreshed[repo.path]))
    finally:
        common.remove_tree(Path(environment["GH_CONFIG_DIR"]))
    write_skipped(state, skipped)
    return workspace


class Unreadable(str):
    """In `refreshed`, the text of the CheckoutUnreadable that left a repo out: the run leaves it out again, running no
    git there (R3-44)."""


def refresh_and_clone(repo: Repo, state: Path, clone: Path, environment: dict, refreshed: dict) -> str | None:
    """Refresh the repo when this run hasn't, then make its clone. Return the problem met, or None."""
    try:
        if repo.path not in refreshed:
            refreshed[repo.path] = refresh(repo, state)
        if isinstance(refreshed[repo.path], Unreadable):
            return str(refreshed[repo.path])
        return create_clone(repo.path, clone, environment)
    except common.CheckoutUnreadable as unreadable:
        refreshed[repo.path] = Unreadable(str(unreadable))
        return str(unreadable)


def create_clone(repo: Path, clone: Path, environment: dict) -> str | None:
    """Make a clone of the checkout's `origin/*` refs, checked out at origin/main, with the checkout's identity. Return
    the problem met, or None. The clone holds no branch of the agent's, and no step reaches the network (R3-21). Raises
    CheckoutUnreadable when reading the identity ran out of time or printed too much (R3-44).

    The identity is checked first, so no clone is made for a repo that can't commit under the user's identity.
    """
    identity = {key: common.checkout_output(repo, "config", "--get", key) for key in IDENTITY_KEYS}
    missing = [key for key, value in identity.items() if not value]
    if missing:
        return f"{' and '.join(missing)} not set in the repo"
    steps = (
        ("init", clone.parent, ("--quiet", "--template=", str(clone))),
        *(("config", clone, (key, value)) for key, value in identity.items()),
        ("fetch", clone, ("--quiet", "--no-tags", "--no-recurse-submodules", "--update-shallow", str(repo),
                          "+refs/remotes/origin/*:refs/remotes/origin/*")),
        ("checkout", clone, ("--quiet", "--no-recurse-submodules", "--detach", common.BASE_REF)),
    )
    for name, directory, arguments in steps:
        try:
            result = common.git_within(directory, name, *arguments, seconds=CLONE_SECONDS, env=environment,
                                       inherit=False)
        except subprocess.TimeoutExpired:
            return f"git {name} ran out of time after {seconds_text(CLONE_SECONDS)}"
        if result.returncode != 0:
            return f"git {name} failed: {first_line(result.stderr, f'exit {result.returncode}')}"
    return None


def write_skipped(state: Path, repos: list[str]) -> None:
    """Record the repos this run skipped, for the SessionStart message."""
    common.write_atomically(state / "skipped.json", json.dumps({"repos": repos}) + "\n")


# The input


def build_input(fixed: dict, commits: list[dict], notes: list[dict], document: dict, keys: list[str]) -> dict:
    """Return the input of a review (R3-22): `fixed`, `since` from the session's notes, and the lists cut to their caps.

    `commits` is the window's commits, each with `at`, its author time; those in an earlier note that isn't `failed`
    are left out, the rest go newest first and `at` is dropped. `document` is state.json's; `keys` the configured
    repo keys. `left_out` counts what the caps dropped."""
    kept = [note for note in notes if note.get("verdict") != "failed"]
    covered = {entry.get("sha") for note in kept for entry in note.get("commits") or [] if isinstance(entry, dict)}
    fresh = sorted((entry for entry in commits if entry["sha"] not in covered), key=lambda entry: -entry["at"])
    lists = {
        "commits": [{name: entry[name] for name in ("sha", "repo", "by", "subject")} for entry in fresh],
        "open_items": open_items(document, keys),
        "reasons": reasons(document, keys),
    }
    data = {**fixed, "since": since_of(kept), "left_out": {}}
    for name, entries in lists.items():
        data[name] = capped(name, common.replace_surrogates(entries))
        data["left_out"][name] = len(entries) - len(data[name])
    return common.replace_surrogates(data)


def since_of(kept: list[dict]) -> str | None:
    """Return the `reviewed_through` of the last note that isn't `failed`, else its `run_started`, else None."""
    last = kept[-1] if kept else {}
    return last.get("reviewed_through") or last.get("run_started")


def capped(name: str, entries: list) -> list:
    """Return the entries that fit the list's caps, taken in order."""
    most, size = INPUT_CAPS[name]
    kept, used = [], 2
    for entry in entries[:most]:
        width = len(json.dumps(entry, ensure_ascii=False).encode("utf-8")) + (2 if kept else 0)
        if used + width > size:
            break
        kept.append(entry)
        used += width
    return kept


def configured_items(document: dict, keys: list[str]) -> list[dict]:
    return [item for item in loop_state.all_items(document) if item.get("repo") in keys]


def moment(text: object) -> float:
    stamp = parse_time(text)
    return stamp.timestamp() if stamp else 0.0


def open_items(document: dict, keys: list[str]) -> list[dict]:
    items = [item for item in configured_items(document, keys) if loop_state.is_listed(item)]
    items.sort(key=lambda item: (-moment(item.get("updated")), -item["id"]))
    return [{"id": item["id"], "repo": item["repo"], "source": str(item.get("source") or "")[:200],
             "cause": (str(item.get("summary") or "").splitlines() or [""])[0][:200]} for item in items]


def reasons(document: dict, keys: list[str]) -> list[dict]:
    """The replies of the listed and dismissed items of the configured repos, latest first."""
    found = []
    for item in configured_items(document, keys):
        if loop_state.is_listed(item) or item.get("state") == "dismissed":
            for reply in item.get("replies") or []:
                if isinstance(reply, dict):
                    found.append((moment(reply.get("at")), item["id"], reply))
    found.sort(key=lambda entry: entry[:2], reverse=True)
    return [{"id": number, "via": reply.get("via"), "text": str(reply.get("text") or "")[:300]}
            for _, number, reply in found]


def build_prompt(data: dict) -> str:
    """Return prompt.md, a blank line, then the input as a fenced json block. Raises InputTooLarge over PROMPT_BYTES."""
    instructions = PROMPT_FILE.read_text(encoding="utf-8").rstrip()
    prompt = f"{instructions}\n\n```json\n{json.dumps(data, indent=2, ensure_ascii=False)}\n```\n"
    if len(prompt.encode("utf-8")) > PROMPT_BYTES:
        raise InputTooLarge(f"the prompt is over {PROMPT_BYTES} bytes")
    return prompt


# The agent


def agent_model(config: dict) -> str:
    """Return the model config.toml names, or the default."""
    model = config.get("model")
    return model if isinstance(model, str) and model else DEFAULT_MODEL


def denied_paths(claude_directory: Path, home: Path) -> list[str]:
    """Return the credential paths the agent may not read (R3-25), in Claude Code's `//<path>` form: the user's under
    `home`, Claude Code's login in its directory and the default login under `home`. Each is listed as written and, when
    that differs, at its real path; for a folder (`/**`), the folder before `/**` is resolved. Each appears once."""
    written = [*(f"{home}/{path}" for path in CREDENTIAL_PATHS),
               f"{claude_directory}/.credentials.json", f"{claude_directory}/.claude.json",
               f"{home}/.claude/.credentials.json", f"{home}/.claude.json"]
    return [f"//{path.lstrip('/')}" for path in dict.fromkeys(chain.from_iterable(map(with_real_path, written)))]


def with_real_path(path: str) -> tuple[str, str]:
    """Return a path as written and at its real path."""
    if path.endswith("/**"):
        return path, f"{os.path.realpath(path.removesuffix('/**'))}/**"
    return path, os.path.realpath(path)


def claude_arguments(prompt: str, run_dir: Path, model: str, marketplace_name: str, claude_directory: Path,
                     home: Path) -> list[str]:
    """Return the arguments after the claude command: the prompt, only managed settings, the model, no MCP server
    but the managed ones, dontAsk mode, the sandbox settings and the tools it may not use.

    `--setting-sources ""` keeps user, project and local settings out, so the settings below enable the plugin
    the prompt needs. The sandbox lets Bash write only in the cwd, the run directory, and the allow-list lets the
    agent read anywhere and edit only there. `Edit(//<path>/**)` is Claude Code's form for an absolute path.
    The deny list names the user's credential files under `home`, and Claude Code's own login (R3-25), each as
    written and by its real path.
    """
    paths = denied_paths(Path(claude_directory), Path(home))
    settings = {
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
        },
        "permissions": {
            "allow": ["Read", "Grep", "Glob", "Agent", "Skill", f"Edit(//{str(run_dir).lstrip('/')}/**)"],
            "deny": [f"Read({path})" for path in paths],
        },
        "enabledPlugins": {f"{plugin}@{marketplace_name}": True for plugin in AGENT_PLUGINS},
        # Hook code runs outside the sandbox, as the user. A hook that runs git in the agent's writable directory
        # would let planted repo config run a program, so no hook runs in the headless session.
        "disableAllHooks": True,
    }
    return ["-p", prompt, "--setting-sources", "", "--model", model, "--strict-mcp-config", "--permission-mode",
            "dontAsk", "--settings", json.dumps(settings), "--disallowedTools", *DISALLOWED_TOOLS]


def timeout_seconds() -> int:
    """Return the run timeout: IMPROVEMENT_LOOP_TIMEOUT when it is a positive integer, else one hour."""
    return common.seconds_from_environment("IMPROVEMENT_LOOP_TIMEOUT", DEFAULT_TIMEOUT_SECONDS)


class Stopped(Exception):
    """A signal stopped the loop while the agent ran. The agent's process group is dead."""

    def __init__(self, number: int):
        super().__init__(signal.Signals(number).name)
        self.number = number


def raise_stopped(number: int, _frame) -> None:
    raise Stopped(number)


def run_claude(state: Path, arguments: list[str], run_dir: Path, log, lock) -> tuple[int | None, bool]:
    """Run the headless agent in the run directory, unable to push or call gh, with its output in the open run log.

    Return its exit code, or None when it can't start or outlives the timeout, and whether the timeout ran out.
    Session variables such as CLAUDECODE pass through unchanged. Raises Stopped on SIGINT, SIGHUP or SIGTERM, after
    killing the agent's group (R3-17)."""
    command = shlex.split(os.environ.get("IMPROVEMENT_LOOP_CLAUDE", "claude"))
    environment = {**common.no_push_environment(common.claude_environment(state, os.environ), PLUGIN_ROOT),
                   "IMPROVEMENT_LOOP_WORKER": "1"}
    environment.pop(common.ALLOW_TEMP_STATE, None)
    handled = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)
    previous = {number: signal.signal(number, raise_stopped) for number in handled}
    try:
        return run_agent([*command, *arguments], run_dir, log, environment, lock)
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
        common.remove_tree(Path(environment["GH_CONFIG_DIR"]))


def run_agent(command: list[str], run_dir: Path, log, environment: dict, lock) -> tuple[int | None, bool]:
    """Start the agent in its own session with output in the log, wait for it up to the timeout, then kill its
    process group, so no process it started outlives the run.

    The agent inherits the worker.lock descriptor, so the lock stays held while it runs even if the loop dies,
    and worker.lock names its pid beside the loop's.
    """
    limit = timeout_seconds()
    agent = None
    try:
        try:
            agent = subprocess.Popen(
                command, cwd=run_dir, env=environment, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, start_new_session=True, pass_fds=(lock.fileno(),),
            )
        except OSError as error:
            log.write(f"could not start {command!r}: {error}\n")
            return None, False
        common.set_agent_pid(lock, agent.pid)
        try:
            return agent.wait(timeout=limit), False
        except subprocess.TimeoutExpired:
            log.write(f"killed after {limit} seconds\n")
            return None, True
    finally:
        if agent is not None:
            common.kill_process_group(agent)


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
        return f"bwrap failed (timed out after {BWRAP_CHECK_SECONDS} s)"
    except OSError as error:
        return f"bwrap failed ({error})"
    if result.returncode == 0:
        return None
    lines = result.stderr.strip().splitlines()
    return f"bwrap failed ({lines[0].strip() if lines else f'exit {result.returncode}'})"


# Applying the note


def apply_review(state: Path, note: dict, workspace: Workspace, session: review.SessionInfo, run_id: str) -> list[int]:
    """Stage the clones' branches, apply the note to the items and refs, delete the staging refs again and return the
    ids of the items the note created or joined.

    When applying fails for any reason, each branch the note names that passes the rules needing no state is kept as a
    quarantine ref (R1-29) before the failure is raised again."""
    pairs = list(zip(workspace.user_repos, workspace.clones))
    try:
        staged = review.stage_branches(state, pairs, run_id, note)
        return review.apply_note(state, note, session, staged)
    except Exception:  # noqa: BLE001 - whatever failed, the branches are saved, and the note is kept by its caller.
        keep_unapplied_fixes(state, note, workspace, run_id)
        raise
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


# Run directories


def run_name(session_id: object) -> str:
    """Return the name a run's directory carries: the session id, when it can be a file name."""
    return session_id if common.is_safe_session_id(session_id) else f"session-{secrets.token_hex(4)}"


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


def main() -> int:
    """Drain the queue (`runner.queue_main`)."""
    common.drop_git_variables()
    from loop import runner
    return runner.queue_main()


if __name__ == "__main__":
    sys.exit(main())
