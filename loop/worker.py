"""What one review of a session is made of: the clones, the input, the agent, the note.

`loop/runner.py` orders these steps and owns the run lock and `improve review`; this module holds the steps. Each
review runs in a fresh directory, <state>/runs/<session id>/, under Claude Code's sandbox, which lets the agent write
only there. The clones in <run>/clones/ are made from the refs of the user's checkouts, with no fetch (R3-11), and hold
no branch of the agent's before it starts. After the agent exits, its process group is killed, its note is read, the
clones' auto-improve/* branches are staged, and the note is applied through loop/review.py, which turns the branches it
keeps into quarantine refs and the findings into items. A note that can't be applied is still kept, with `unapplied`, so
a session never runs twice because applying its note failed; it keeps no branch. The log names each branch that wasn't
kept. A run directory that can't be removed is logged and left, and the next run of that session takes a new name. A
runs/ that is a link is used and never emptied, since its target may hold files the loop never made (R1-81).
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

from loop import checks, common, config as loop_config, review, state as loop_state  # noqa: E402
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
MAX_NOTE_BYTES = 64 * 1024
# A session id may be this long, so a suffix still leaves a name a file system takes.
RUN_NAME_LIMIT = 200
IDENTITY_KEYS = ("user.name", "user.email")
NOTE_VERDICTS = ("clean", "note-only", "changed")
UNAPPLIED_CHARACTERS = 300
# R3-12: the most entries of each list of the input.
INPUT_CAPS = {"commits": 100, "open_items": 50, "reasons": 50}


class Workspace(NamedTuple):
    """The configured repos the agent can work on in this run, each with its clone in the run directory, and what to
    say about the repos left out."""

    user_repos: list[Repo]
    clones: list[Path]
    problems: list[str]


def parse_time(text: object) -> datetime | None:
    """Return an ISO-8601 time as an aware datetime, reading a time without an offset as UTC, or None."""
    try:
        stamp = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def parse_lines(text: str) -> list[object]:
    """Parse each line that is JSON. Only a newline ends a line: JSON allows U+2028, U+0085 and the like in a string."""
    parsed = []
    for line in text.split("\n"):
        try:
            parsed.append(json.loads(line))
        except common.JSON_ERRORS:
            continue
    return parsed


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
    common.append_to_note_file(state / "notes.jsonl", json.dumps(note) + "\n")


def failed_note(session_id: str, cause: str, run_started: str, run: str) -> dict:
    return {"session": session_id, "verdict": "failed", "cause": cause, "at": now_utc(), "run_started": run_started,
            "run": run}


def finish_review(state: Path, note: dict, apply: Callable[[dict], None]) -> dict:
    """Apply a note and append it (R3-8). An `Exception` from `apply` is logged with its traceback and recorded in the
    note as `unapplied`, so the note is kept all the same. Anything else, such as Ctrl+C, appends nothing and is
    raised again. An `OSError` from the append is raised. Return the note as appended."""
    try:
        apply(note)
    except Exception as error:  # noqa: BLE001 - whatever failed, the note is kept.
        log_error(state)
        lines = str(error).splitlines()
        text = f"{type(error).__name__}: {lines[0]}" if lines and lines[0] else type(error).__name__
        note = {**note, "unapplied": text[:UNAPPLIED_CHARACTERS]}
    append_note(state, note)
    return note


# Clones


def seconds_text(count: int) -> str:
    return f"{count} second" if count == 1 else f"{count} seconds"


def first_line(text: str, fallback: str) -> str:
    lines = text.strip().splitlines()
    return lines[0] if lines else fallback


def prepare_clones(config: dict, state: Path, run_dir: Path, unreadable: dict) -> Workspace:
    """Clone each configured repo from its checkout into <run>/clones/, unable to push, and record the repos left out
    in skipped.json. `unreadable` holds the repos whose checkout a read of this run couldn't finish, with the problem:
    later reviews of the run leave them out without running git there again (R3-19).

    A repo without a git identity, or whose clone fails, is logged and left out of this review."""
    clones = common.make_private_directory(run_dir / "clones")
    workspace = Workspace([], [], [])
    skipped = []
    environment = {**common.no_push_environment(os.environ), "GIT_CONFIG_GLOBAL": "/dev/null",
                   "GIT_ALLOW_PROTOCOL": "file", "GIT_DEFAULT_REF_FORMAT": "files"}
    try:
        for repo in loop_config.repos(loop_config.with_defaults(config)):
            clone = clones / loop_config.repo_name(repo.path)
            problem = unreadable.get(repo.path) or clone_repo(repo, clone, environment, unreadable)
            if problem:
                log_line(state, f"skipping {repo.path}: {problem}")
                skipped.append(str(repo.path))
                workspace.problems.append(f"{repo.key} wasn't available to the review: {problem}")
                continue
            workspace.user_repos.append(repo)
            workspace.clones.append(clone)
    finally:
        common.remove_tree(Path(environment["GH_CONFIG_DIR"]))
    write_skipped(state, skipped)
    return workspace


def kind_of(path: Path) -> str:
    """Return the kind of a repo, `plugin`, `skill` or `ordinary`, read at its checkout's default branch (K9). A repo
    whose kind can't be read is `ordinary`, the kind that has no manifest to keep."""
    try:
        return checks.kind_of_checkout(path)
    except checks.RepoUnreadable:
        return checks.ORDINARY


def clone_repo(repo: Repo, clone: Path, environment: dict, unreadable: dict) -> str | None:
    """Make the repo's clone. Return the problem met, or None, and remember a checkout git couldn't read."""
    try:
        return create_clone(repo.path, clone, environment)
    except common.CheckoutUnreadable as problem:
        unreadable[repo.path] = str(problem)
        return str(problem)


def create_clone(repo: Path, clone: Path, environment: dict) -> str | None:
    """Make a clone of the checkout's `origin/*` refs, checked out at its default branch, which the clone calls
    origin/main whatever its name. Return the problem met, or None. The clone holds no branch of the agent's, and no
    step reaches the network (R3-11). Raises CheckoutUnreadable when reading the identity or the default branch ran out
    of time or printed too much (R3-19), or a clone step ran out of time: the repo is then left out for the rest of the
    run (K27).

    The identity is checked first, so no clone is made for a repo that can't commit under the user's identity. The
    first fetch leaves out the checkout's own `main` and the branches below it, which the second fetch's `main` could
    not live beside; the other branches stay, since the commits the prompt lists may be on them (H7).
    """
    identity = {key: common.checkout_output(repo, "config", "--get", key) for key in IDENTITY_KEYS}
    missing = [key for key, value in identity.items() if not value]
    if missing:
        return f"{' and '.join(missing)} not set in the repo"
    base = common.base_ref(repo)
    if base is None:
        return common.NO_DEFAULT_BRANCH
    fetch_options = ("--quiet", "--no-tags", "--no-recurse-submodules", "--update-shallow", str(repo))
    steps = (
        ("init", clone.parent, ("--quiet", "--template=", str(clone))),
        *(("config", clone, (key, value)) for key, value in identity.items()),
        ("fetch", clone, (*fetch_options, f"+{common.ORIGIN_REFS}*:{common.ORIGIN_REFS}*", f"^{common.FALLBACK_BASE}",
                          f"^{common.FALLBACK_BASE}/*")),
        ("fetch", clone, (*fetch_options, f"+{base}:{common.FALLBACK_BASE}")),
        ("checkout", clone, ("--quiet", "--no-recurse-submodules", "--detach", common.FALLBACK_BASE)),
    )
    for name, directory, arguments in steps:
        try:
            result = common.git_within(directory, name, *arguments, seconds=CLONE_SECONDS, env=environment,
                                       inherit=False)
        except subprocess.TimeoutExpired:
            raise common.CheckoutUnreadable(f"git {name} ran out of time after {seconds_text(CLONE_SECONDS)}") from None
        if result.returncode != 0:
            return f"git {name} failed: {first_line(common.failure_text(result.stderr), f'exit {result.returncode}')}"
    return None


def write_skipped(state: Path, repos: list[str]) -> None:
    """Record the repos this run skipped, for the SessionStart message."""
    common.write_atomically(state / "skipped.json", json.dumps({"repos": repos}) + "\n")


# The input


def build_input(fixed: dict, commits: list[dict], notes: list[dict], document: dict, keys: list[str]) -> dict:
    """Return the input of a review (R3-12): `fixed`, `since` from the session's notes, and the lists cut to INPUT_CAPS.

    `commits` is the window's commits, each with `at`, its author time; those in an earlier note that isn't `failed`
    are left out, the rest go newest first and `at` is dropped. `document` is state.json's; `keys` the configured
    repo keys. `left_out` counts what the caps dropped."""
    kept = [note for note in notes if note.get("verdict") != "failed"]
    covered = {entry.get("sha") for note in kept for entry in note.get("commits") or [] if isinstance(entry, dict)}
    fresh = sorted((entry for entry in commits if entry["sha"] not in covered), key=lambda entry: -entry["at"])
    lists = {
        "commits": [{name: entry[name] for name in ("sha", "repo", "by", "subject")} for entry in fresh],
        "open_items": open_items(document, keys, fixed["session_id"]),
        "reasons": reasons(document, keys),
    }
    data = {**fixed, "since": since_of(kept), "left_out": {}}
    for name, entries in lists.items():
        data[name] = entries[:INPUT_CAPS[name]]
        data["left_out"][name] = len(entries) - len(data[name])
    return data


def since_of(kept: list[dict]) -> str | None:
    """Return the `reviewed_through` of the last note that isn't `failed`, else its `run_started`, else None."""
    last = kept[-1] if kept else {}
    return last.get("reviewed_through") or last.get("run_started")


def configured_items(document: dict, keys: list[str]) -> list[dict]:
    return [item for item in loop_state.all_items(document) if item.get("repo") in keys]


def moment(text: object) -> float:
    stamp = parse_time(text)
    return stamp.timestamp() if stamp else 0.0


def shown_items(document: dict, keys: list[str]) -> list[dict]:
    """The listed and the dismissed items of the configured repos."""
    return [item for item in configured_items(document, keys) if loop_state.is_listed(item)
            or item.get("state") == "dismissed"]


def open_items(document: dict, keys: list[str], session_id: str) -> list[dict]:
    """The input's items (C1): the listed ones, then the dismissed ones, each group by latest `updated`, then higher
    id, with whether a fix is due for the session under review."""
    items = sorted(shown_items(document, keys),
                   key=lambda item: (item["state"] == "dismissed", -moment(item.get("updated")), -item["id"]))
    return [{"id": item["id"], "repo": item["repo"], "source": str(item.get("source") or "")[:200],
             "cause": (str(item.get("summary") or "").splitlines() or [""])[0][:200],
             "fix_due": loop_state.fix_due(item, session_id)} for item in items]


def reasons(document: dict, keys: list[str]) -> list[dict]:
    """The replies of the listed and dismissed items of the configured repos, latest first."""
    found = []
    for item in shown_items(document, keys):
        for reply in item.get("replies") or []:
            if isinstance(reply, dict):
                found.append((moment(reply.get("at")), item["id"], reply))
    found.sort(key=lambda entry: entry[:2], reverse=True)
    return [{"id": number, "via": reply.get("via"), "text": str(reply.get("text") or "")[:300]}
            for _, number, reply in found]


def write_input(run_dir: Path, data: dict) -> Path:
    """Write the review's input to <run dir>/input.json and return its path. The ASCII escapes of `json.dumps` can write
    any string, a lone surrogate included."""
    path = run_dir / "input.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def build_prompt(path: Path) -> str:
    """Return prompt.md, a blank line, then the sentence that names the input file."""
    instructions = PROMPT_FILE.read_text(encoding="utf-8").rstrip()
    return f"{instructions}\n\nThe review's input is the JSON file {path}.\n"


# The agent


def agent_model(config: dict) -> str:
    """Return the model config.toml names, or the default."""
    model = config.get("model")
    return model if isinstance(model, str) and model else DEFAULT_MODEL


def denied_paths(claude_directory: Path, home: Path) -> list[str]:
    """Return the credential paths the agent may not read (R3-14), in Claude Code's `//<path>` form: the user's under
    `home`, Claude Code's login in its directory and the default login under `home`. Each is listed as written and, when
    that differs, at its real path; for a folder (`/**`), the folder before `/**` is resolved. Each appears once.

    The files of `gh` and git's credential store follow the user's configured folders: `$GH_CONFIG_DIR`, and
    `$XDG_CONFIG_HOME/gh` and `$XDG_CONFIG_HOME/git/credentials`, each when its variable holds an absolute path
    (K26)."""
    written = [*(f"{home}/{path}" for path in CREDENTIAL_PATHS),
               f"{claude_directory}/.credentials.json", f"{claude_directory}/.claude.json",
               f"{home}/.claude/.credentials.json", f"{home}/.claude.json", *configured_credential_paths()]
    return [f"//{path.lstrip('/')}" for path in dict.fromkeys(chain.from_iterable(map(with_real_path, written)))]


def configured_credential_paths() -> list[str]:
    """Return the credential paths under the folders GH_CONFIG_DIR and XDG_CONFIG_HOME name, for each that is set to an
    absolute path."""
    gh_folder, config_home = (os.environ.get(name, "") for name in ("GH_CONFIG_DIR", "XDG_CONFIG_HOME"))
    paths = [f"{gh_folder.rstrip('/')}/**"] if os.path.isabs(gh_folder) else []
    if os.path.isabs(config_home):
        paths += [f"{config_home.rstrip('/')}/gh/**", f"{config_home.rstrip('/')}/git/credentials"]
    return paths


def with_real_path(path: str) -> tuple[str, str]:
    """Return a path as written and at its real path."""
    if path.endswith("/**"):
        return path, f"{os.path.realpath(path.removesuffix('/**'))}/**"
    return path, os.path.realpath(path)


def claude_arguments(prompt: str, run_dir: Path, model: str, claude_directory: Path, home: Path) -> list[str]:
    """Return the arguments after the claude command: the prompt, only managed settings, the model, the plugin the
    prompt needs, no MCP server but the managed ones, dontAsk mode, the sandbox settings and the tools it may not use.

    `--setting-sources ""` keeps user, project and local settings out, so `--plugin-dir` loads the plugin the prompt
    needs: the copy that runs the loop (K7). The sandbox lets Bash write only in the cwd, the run directory, and the
    allow-list lets the agent read anywhere and edit only there. `Edit(//<path>/**)` is Claude Code's form for an
    absolute path.
    The deny list names the user's credential files under `home` and the folders they configured, and Claude Code's own
    login (R3-14), each as written and by its real path.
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
        # Hook code runs outside the sandbox, as the user. A hook that runs git in the agent's writable directory
        # would let planted repo config run a program, so no hook runs in the headless session.
        "disableAllHooks": True,
    }
    return ["-p", prompt, "--setting-sources", "", "--model", model, "--plugin-dir", str(PLUGIN_ROOT),
            "--strict-mcp-config", "--permission-mode", "dontAsk", "--settings", json.dumps(settings),
            "--disallowedTools", *DISALLOWED_TOOLS]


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
    killing the agent's group (R3-7)."""
    command = shlex.split(os.environ.get("IMPROVEMENT_LOOP_CLAUDE", "claude"))
    environment = {**common.no_push_environment(common.claude_environment(state, os.environ)),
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
    """Stage the clones' branches, apply the note to the items and refs, and return the ids of the items the note
    created or joined. However this ends, it logs each branch that wasn't kept and then deletes the staging refs. A note
    that can't be applied keeps no branch."""
    pairs = list(zip(workspace.user_repos, workspace.clones))
    staged: dict[str, dict[str, str]] = {}
    try:
        review.stage_branches(state, pairs, run_id, note, staged)
        return review.apply_note(state, note, session, staged)
    finally:
        log_unkept_branches(state, workspace.user_repos, staged)
        review.delete_staging(workspace.user_repos, run_id)


def log_unkept_branches(state: Path, repos: list[Repo], staged: dict[str, dict[str, str]]) -> None:
    """Name in logs/worker.log each branch that wasn't kept; its commit stays in the user's checkout until git prunes
    it. A log that can't be written is all there is to lose: it must not keep the staging refs, nor fail a note that
    was applied."""
    try:
        for branch, key, sha in review.unkept_branches(repos, staged):
            log_line(state, f"{branch} of {key} wasn't kept (commit {sha})")
    except OSError:
        pass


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


log_line = common.log_line


def log_error(state: Path) -> None:
    """Log the exception being handled, with its traceback. A log that can't be written is all there is to lose."""
    try:
        logs = common.make_private_directory(state / "logs")
        with common.open_private_append(logs / "worker.log") as log:
            log.write(f"{datetime.now(timezone.utc).isoformat()}\n{traceback.format_exc()}\n")
    except OSError:
        pass
