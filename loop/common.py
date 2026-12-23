"""Paths, configuration, git helpers and transcript reading shared by the loop's hooks and commands."""

from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from typing import Mapping
import tomllib
from urllib.parse import urlsplit

from loop import cli

LOOP_BRANCH_PREFIX = "auto-improve/"
# The worker imports the agent's auto-improve/<suffix> branches into the user repo as
# refs/improvement-loop/quarantine/<repo directory name>/<suffix>, which nothing checks out.
QUARANTINE = "refs/improvement-loop/quarantine"
BASE_REF = "refs/remotes/origin/main"
SCP_URL = re.compile(r"[^@/\s]+@([^:/\s]+):(.+)")
URL_SCHEMES = {"http", "https", "ssh", "git"}
SAFE_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
PRIVATE_DIRECTORY_MODE = 0o700
# Variables through which a process could authenticate a push or a GitHub API call.
CREDENTIAL_VARIABLES = (
    "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "SSH_AUTH_SOCK", "GIT_ASKPASS",
    "SSH_ASKPASS",
)
PRIVATE_FILE_MODE = 0o600
# Run every git command with repo hooks and fsmonitor off, so a repo's configuration can't run a program.
HARDENING = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")
# A no-push environment's git configuration: no credential helper or extra header, no signing, and every push URL
# rewritten to a scheme git can't reach. An empty credential.helper resets the list the global configuration builds.
NO_PUSH_URL = "url.no-push-by-improvement-loop:///.pushInsteadOf"
NO_PUSH_CONFIG = (
    ("credential.helper", ""),
    ("http.extraHeader", ""),
    ("commit.gpgsign", "false"),
    *((NO_PUSH_URL, prefix) for prefix in ("https://", "http://", "ssh://", "git@", "file://")),
)
# Test-only: set to exactly "1", it lets the acceptance tests keep state under $TMPDIR. Users never set it, and the
# worker removes it from the agent's environment.
ALLOW_TEMP_STATE = "IMPROVEMENT_LOOP_ALLOW_TEMP_STATE"
# Set for every git command the loop runs, and for no other program (R1-58): a replace ref can't swap one commit's
# content for another's. A missing object is never fetched on demand only where an agent's clone is read, and the
# user's own checkout, a partial clone included, keeps git's behavior (see refs.UPLOAD_PACK).
GIT_OBJECT_VARIABLES = {"GIT_NO_REPLACE_OBJECTS": "1"}
# Settings and flags for every diff or log that a check or `show` relies on (R1-51), so neither the user's git
# settings nor the checkout's files can run a program, hide a change, or change how paths and lines are written: the
# quoting of paths, the a/ and b/ prefixes, colors, a submodule's change, signatures, mailmaps, a root commit's changes
# and the output encoding.
INSPECTION_OVERRIDES = (
    "-c", "core.quotePath=true", "-c", "color.ui=never", "-c", "log.showSignature=false", "-c", "log.mailmap=false",
    "-c", "log.decorate=no", "-c", "log.showRoot=true", "-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false",
    "-c", "diff.ignoreSubmodules=none", "-c", "diff.submodule=short", "-c", "i18n.logOutputEncoding=UTF-8",
)
INSPECTION_FLAGS = (
    "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=none", "--submodule=short",
    "--src-prefix=a/", "--dst-prefix=b/",
)
# Only `log` has a mailmap: a .mailmap in the checkout could otherwise show a private author address as another.
LOG_FLAGS = ("--no-mailmap",)
# Claude Code's sandbox needs these on Linux; macOS needs nothing extra.
LINUX_SANDBOX_TOOLS = ("bwrap", "socat")
SANDBOX_CHECK_SECONDS = 30
# The only host directories the Linux ship test sandbox shows, read-only.
LINUX_SYSTEM_DIRECTORIES = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/opt")
GIT_CONFIG_VARIABLE = re.compile(r"GIT_CONFIG_(?:COUNT|PARAMETERS|KEY_\d+|VALUE_\d+)")
# What json.loads raises for text that doesn't parse: a very deep nesting raises RecursionError, not ValueError, and a
# reader of agent-written or hand-edited text must treat both as "doesn't parse".
JSON_ERRORS = (ValueError, RecursionError)
# What worker.lock may say it is held for, and by what; a `ship` waits this long for a `cleanup` to let go.
LOCK_KINDS = ("review", "ship", "cleanup")
LOCK_STARTERS = ("timer", "session-end", "user")
CLEANUP_WAIT_SECONDS = 5
# How long a process that was killed is waited for before the wait gives up on its pipes.
KILL_WAIT_SECONDS = 10


def state_dir() -> Path:
    """Return the loop's state directory, resolved from the environment at call time. Creates nothing."""
    return cli.state_dir()


def temp_state_reason(state: Path, environ: Mapping[str, str], tempdir: str) -> str | None:
    """Return why state can't hold the loop's state, or None when it can.

    Claude Code's sandbox lets the agent write to the temporary directory, $TMPDIR, /tmp/claude* and
    /private/tmp/claude*, so a state directory equal to or under any of them would be writable by the agent.
    Paths are resolved without requiring them to exist. ALLOW_TEMP_STATE=1 skips the check.
    """
    if environ.get(ALLOW_TEMP_STATE) == "1":
        return None
    candidates = both_forms(state)
    areas = [tempdir, *([environ["TMPDIR"]] if environ.get("TMPDIR") else [])]
    areas += [area for candidate in candidates if (area := sandbox_tmp_area(candidate))]
    for area in areas:
        if any(candidate.is_relative_to(root) for candidate in candidates for root in both_forms(area)):
            return f"the state directory {state} is in the temporary area {area}, which the agent's sandbox can write"
    return None


def both_forms(path: str | Path) -> set[Path]:
    """Return a path made absolute, and also resolved without requiring it to exist."""
    absolute = Path(os.path.abspath(path))
    return {absolute, absolute.resolve(strict=False)}


def sandbox_tmp_area(path: Path) -> str | None:
    """Return the /tmp/claude* or /private/tmp/claude* directory that path is in, or None."""
    parts = path.parts
    if len(parts) > 2 and parts[1] == "tmp" and parts[2].startswith("claude"):
        return os.path.join(*parts[:3])
    if len(parts) > 3 and parts[1:3] == ("private", "tmp") and parts[3].startswith("claude"):
        return os.path.join(*parts[:4])
    return None


def load_config() -> dict | None:
    """Return the parsed config.toml, or None when the loop is not configured."""
    path = state_dir() / "config.toml"
    if not path.is_file():
        return None
    with path.open("rb") as handle:
        return tomllib.load(handle)


def normalize_repo_url(url: str) -> str | None:
    """Return "github.com/<owner>/<name>" in lowercase for a GitHub remote URL, else None."""
    text = url.strip().lower()
    scp = SCP_URL.fullmatch(text)
    if scp and "://" not in text:
        host, path = scp.group(1), scp.group(2)
    else:
        parts = urlsplit(text)
        if parts.scheme not in URL_SCHEMES:
            return None
        host, path = parts.hostname or "", parts.path
    if host != "github.com":
        return None

    segments = path.strip("/").removesuffix(".git").strip("/").split("/")
    if len(segments) != 2 or not all(segments):
        return None
    return f"github.com/{segments[0]}/{segments[1]}"


def is_user_turn(line: bytes) -> bool:
    """Tell whether one transcript line is a user turn with text, not only tool results."""
    if b'"user"' not in line:
        return False
    try:
        entry = json.loads(line)
    except JSON_ERRORS:
        return False
    if not isinstance(entry, dict) or entry.get("type") != "user":
        return False

    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return bool(content)
    if isinstance(content, list):
        return any(isinstance(item, dict) and item.get("type") == "text" for item in content)
    return False


def count_user_turns(transcript: Path, stop_at: int = 2) -> int:
    """Count user turns in a JSONL transcript, streaming lines and returning as soon as stop_at is reached.

    A missing or unreadable file counts as zero turns read so far.
    """
    count = 0
    try:
        with Path(transcript).open("rb") as handle:
            for line in handle:
                count += is_user_turn(line)
                if count >= stop_at:
                    return count
    except OSError:
        return count
    return count


def is_safe_session_id(value: object) -> bool:
    """Tell whether a session id can be used as a file name."""
    return isinstance(value, str) and len(value) <= 200 and bool(SAFE_SESSION_ID.fullmatch(value))


def git_raw(repo: Path, *arguments: str, env: dict | None = None, inherit: bool = True,
            stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """Run git in a repository with HARDENING, capturing bytes. Never raises for a non-zero exit.

    `env`, when given, holds variables added to the current environment for this one command, or, with
    inherit=False, the command's whole environment. GIT_OBJECT_VARIABLES are added either way. `stdin` is the bytes
    the command reads; with none, it reads nothing.
    """
    return subprocess.run(
        ["git", "-C", str(repo), *HARDENING, *arguments], capture_output=True, check=False, input=stdin,
        stdin=None if stdin is not None else subprocess.DEVNULL, env=git_environment(env, inherit),
    )


def git_environment(env: dict | None = None, inherit: bool = True) -> dict:
    """Return the environment of one loop git command: the current one (unless inherit is False) with `env` over it,
    and GIT_OBJECT_VARIABLES over both. The loop's own process and the user's programs keep theirs."""
    return {**(os.environ if inherit else {}), **(env or {}), **GIT_OBJECT_VARIABLES}


def git(repo: Path, *arguments: str, env: dict | None = None, inherit: bool = True) -> subprocess.CompletedProcess:
    """Run git like git_raw and return its output as text. A byte that isn't UTF-8 becomes U+FFFD, and no line ending is
    translated: only a newline ends a line of git's output, so a carriage return in a diff stays where it is."""
    return as_text(git_raw(repo, *arguments, env=env, inherit=inherit))


def as_text(raw: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(raw.args, raw.returncode, raw.stdout.decode("utf-8", errors="replace"),
                                       raw.stderr.decode("utf-8", errors="replace"))


def git_within(repo: Path, *arguments: str, seconds: float) -> subprocess.CompletedProcess:
    """Run git like `git`, in a process group of its own and for at most `seconds`, and return its output as text.

    Whatever the command started, such as the upload-pack of a local fetch, is killed when it ends, however it ends.
    This is for a command that opens a file an agent controls, which can be a FIFO that never ends. Raises
    subprocess.TimeoutExpired when the limit passes; the group is dead by then.
    """
    process = subprocess.Popen(
        ["git", "-C", str(repo), *HARDENING, *arguments], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, env=git_environment(), start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=seconds)
    finally:
        kill_process_group(process)
    return as_text(subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr))


def kill_process_group(process: subprocess.Popen) -> None:
    """Kill every process in the group that `process` leads, then reap it. The process must have been started with
    start_new_session, so the group is its own: one that is this process's own group is never killed.

    A process that left the group, by starting a session of its own, is not reached. It could keep the pipes open, so
    the wait for them is bounded.
    """
    if process.pid != os.getpgrp():
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            # An empty group is gone. macOS also refuses a group whose only members are zombies.
            pass
    try:
        process.communicate(timeout=KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()


def seconds_from_environment(name: str, default: int) -> int:
    """Return the variable's value when it is a positive integer, else the default: a bad value is no value."""
    try:
        seconds = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return seconds if seconds > 0 else default


def inspection_arguments(subcommand: str, *arguments: str) -> list[str]:
    """Return the arguments after `git -C <repo>` for a diff or log of branch content: HARDENING and
    INSPECTION_OVERRIDES, the subcommand, INSPECTION_FLAGS, then the caller's arguments."""
    log_flags = LOG_FLAGS if subcommand == "log" else ()
    return [*HARDENING, *INSPECTION_OVERRIDES, subcommand, *INSPECTION_FLAGS, *log_flags, *arguments]


def is_directory(path: Path) -> bool:
    """Tell whether a directory exists. One that can't be reached doesn't: Python 3.11 and 3.12 raise for it, so a
    checkout the user can't enter would stop everything that reads the others."""
    try:
        return Path(path).is_dir()
    except OSError:
        return False


def git_output(repo: Path, *arguments: str) -> str | None:
    """Return git's stripped stdout, or None when the command fails."""
    result = git(repo, *arguments)
    return result.stdout.strip() if result.returncode == 0 else None


def published_key(repo: Path, branch: str) -> str:
    return f"{Path(repo).name}/{branch}"


def quarantine_ref(repo: Path, branch: str) -> str:
    """Return the user-repo ref that holds the agent branch auto-improve/<suffix>."""
    return f"{QUARANTINE}/{Path(repo).name}/{branch.removeprefix(LOOP_BRANCH_PREFIX)}"


def read_published(state: Path) -> dict[str, dict]:
    """Return published.json: the branches `improve ship` pushed or is pushing, keyed by
    "<repo directory name>/<branch>". A missing or unreadable file counts as no published branches."""
    try:
        entries = json.loads((state / "published.json").read_text(encoding="utf-8"))
    except (OSError, *JSON_ERRORS):
        return {}
    if not isinstance(entries, dict):
        return {}
    return {key: entry for key, entry in entries.items() if isinstance(entry, dict)}


def published_state(state: Path) -> dict[str, dict] | None:
    """Return published.json's entries, {} when the file doesn't exist, or None when it exists and doesn't parse.

    read_published can't tell those two apart, and a reconciliation must not read an unreadable file as "nothing
    was published".
    """
    try:
        text = (state / "published.json").read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError):
        return None
    try:
        entries = json.loads(text)
    except JSON_ERRORS:
        return None
    if not isinstance(entries, dict):
        return None
    return {key: entry for key, entry in entries.items() if isinstance(entry, dict)}


def write_published(state: Path, entries: dict[str, dict]) -> None:
    write_atomically(state / "published.json", json.dumps(entries, indent=2, sort_keys=True) + "\n")


def ready_branches(repo: Path, state: Path) -> list[str]:
    """Return auto-improve/<suffix> for each quarantine ref in the user repo that is ahead of origin/main and has no
    published.json entry, pending or not. A missing repo, or one without origin/main, has no ready branches."""
    if not is_directory(repo) or git_output(repo, "rev-parse", "--verify", "--quiet", BASE_REF) is None:
        return []
    prefix = f"{QUARANTINE}/{Path(repo).name}/"
    listing = git(repo, "for-each-ref", "--format=%(refname)", prefix)
    published = read_published(state)
    # Git ends each name with a newline and allows other line separators inside one, so only newlines split.
    names = listing.stdout.split("\n") if listing.returncode == 0 else []
    branches = [LOOP_BRANCH_PREFIX + ref.removeprefix(prefix) for ref in names if ref]
    return [
        branch for branch in branches
        if published_key(repo, branch) not in published and has_commits_ahead(repo, quarantine_ref(repo, branch))
    ]


def published_branches(repo: Path, state: Path) -> list[str]:
    """Return the branches published.json records for the repo, sorted: shipped, awaiting their PR's outcome."""
    entries = read_published(state)
    return sorted(
        entry["branch"] for key, entry in entries.items()
        if isinstance(entry.get("branch"), str) and key == published_key(repo, entry["branch"])
    )


def has_commits_ahead(repo: Path, ref: str) -> bool:
    count = git_output(repo, "rev-list", "--count", f"{BASE_REF}..{ref}")
    return count is not None and count.isdigit() and int(count) > 0


def clone_url(origin: str) -> str:
    """Return https://github.com/<owner>/<name>.git for a GitHub origin, or the origin unchanged otherwise."""
    normalized = normalize_repo_url(origin)
    return f"https://{normalized}.git" if normalized else origin


def missing_sandbox_tools(platform: str | None = None) -> list[str]:
    """Return the tools Claude Code's sandbox needs on this platform that PATH lacks: bwrap and socat on Linux."""
    platform = platform or sys.platform
    if not platform.startswith("linux"):
        return []
    return [tool for tool in LINUX_SANDBOX_TOOLS if shutil.which(tool) is None]


def sandbox_tool(platform: str) -> str:
    """Return the OS sandbox `improve ship` runs branch tests under: sandbox-exec on macOS, bwrap elsewhere."""
    return "sandbox-exec" if platform == "darwin" else "bwrap"


def sandboxed_command(platform: str, command: list[str], worktree: Path, tmp: Path, home: Path, real_home: Path,
                      profile: Path, git_common_dir: Path | None = None) -> list[str]:
    """Wrap a command in the ship test sandbox: sandbox-exec with the ship-tests profile on macOS, bwrap elsewhere.

    The paths are used as given, and each must already be resolved, so the profile's canonical-path filters match: the
    tests can replace a directory with a link at any moment, and a path resolved here would follow it (R1-61). The
    caller resolves them once, before any branch code runs. The command can write only to the worktree, tmp and home,
    has no network, can't start or reach programs outside the sandbox, and can't read the real home's credentials.
    The tool is named, never given as a path, so PATH decides which one runs.

    On Linux, git_common_dir, when given, is the user repository's common git directory, which no test can replace. It
    is resolved here and bound read-only so git works in the linked worktree, whose `.git` file points into it. macOS
    already reads it, so it is ignored there.
    """
    if sandbox_tool(platform) == "sandbox-exec":
        defines = {"WORKTREE": worktree, "PRIVATE_TMP": tmp, "PRIVATE_HOME": home, "REAL_HOME": real_home}
        return ["sandbox-exec", "-f", str(profile),
                *(part for name, value in defines.items() for part in ("-D", f"{name}={value}")), *command]
    return [
        "bwrap", *bwrap_system_directories(),
        "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
        *read_only_bind(git_common_dir),
        *(part for path in (worktree, tmp, home) for part in ("--bind", str(path), str(path))),
        "--unshare-net", "--unshare-pid", "--unshare-ipc", "--new-session", "--die-with-parent", *command,
    ]


def directory_identity(path: Path) -> tuple[int, int] | None:
    """Return a directory's (device, inode) without following a link, or None when the path is missing, a link or
    anything but a directory. Two reads that differ mean the path was replaced between them."""
    try:
        found = os.lstat(path)
    except OSError:
        return None
    return (found.st_dev, found.st_ino) if stat.S_ISDIR(found.st_mode) else None


def read_only_bind(path: Path | None) -> list[str]:
    """Return the bwrap options that bind the resolved path read-only at itself, or none when path is None."""
    if path is None:
        return []
    resolved = str(Path(path).resolve())
    return ["--ro-bind", resolved, resolved]


def bwrap_system_directories() -> list[str]:
    """Return bwrap options that show the system directories read-only: a symlink stays a symlink to its target,
    as on merged-usr systems, and a missing directory is left out.

    Nothing else of the host's filesystem is visible, so the real home, /run, /var and /home stay hidden.
    """
    options = []
    for path in LINUX_SYSTEM_DIRECTORIES:
        if os.path.islink(path):
            options += ["--symlink", os.readlink(path), path]
        elif os.path.lexists(path):
            options += ["--ro-bind", path, path]
    return options


def sandbox_works(platform: str, profile: Path) -> str | None:
    """Check that the ship test sandbox can run the test interpreter and git. Return a reason naming the tool that
    failed, or None.

    Each check goes through sandboxed_command, the builder ship uses for tests, over its own fresh worktree, tmp
    and home directories, which are deleted afterwards. An argument the sandbox tool rejects, or an interpreter or
    git the sandbox can't see, fails here. The interpreter runs first, and git isn't checked after it fails.
    """
    tool = sandbox_tool(platform)
    if shutil.which(tool) is None:
        return f"{tool} is not on PATH"
    interpreter = os.path.realpath(sys.executable)
    checks = (("python", [interpreter, "-c", "pass"]), ("git", [shutil.which("git") or "git", "--version"]))
    for name, command in checks:
        problem = sandboxed_check(platform, tool, name, command, profile)
        if problem:
            return problem
    return None


def sandboxed_check(platform: str, tool: str, name: str, command: list[str], profile: Path) -> str | None:
    """Run one command in the ship test sandbox over fresh directories. Return a reason naming name, or None."""
    base = Path(tempfile.mkdtemp(prefix="improvement-loop-check-")).resolve()
    try:
        worktree, tmp, home = (make_private_directory(base / part) for part in ("worktree", "tmp", "home"))
        real_home = Path(os.environ.get("HOME") or Path.home()).resolve()
        wrapped = sandboxed_command(platform, command, worktree, tmp, home, real_home, profile)
        environment = {**os.environ, "TMPDIR": str(tmp), "HOME": str(home)}
        return run_sandbox_check(f"{tool} could not run {name} ({command[0]})", wrapped, worktree, environment)
    finally:
        shutil.rmtree(base, ignore_errors=True)


def run_sandbox_check(failure: str, command: list[str], cwd: Path, environment: dict) -> str | None:
    try:
        result = subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True, errors="replace",
                                stdin=subprocess.DEVNULL, timeout=SANDBOX_CHECK_SECONDS, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"{failure}: {error}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        return f"{failure} (exit {result.returncode}){': ' + detail if detail else ''}"
    return None


def marketplace_name(marketplace: Path) -> str | None:
    """Return the `name` in the marketplace checkout's .claude-plugin/marketplace.json, or None."""
    try:
        document = json.loads((Path(marketplace) / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
    except (OSError, *JSON_ERRORS):
        return None
    name = document.get("name") if isinstance(document, dict) else None
    return name if isinstance(name, str) and name else None


def skipped_count(state: Path) -> int:
    """Return how many repos the last worker run skipped, from skipped.json."""
    try:
        repos = json.loads((state / "skipped.json").read_text(encoding="utf-8")).get("repos")
    except (OSError, AttributeError, *JSON_ERRORS):
        return 0
    return len(repos) if isinstance(repos, list) else 0


def skipped_message(state: Path, count: int) -> str:
    return f"{count} repo(s) skipped — see {state}/logs/worker.log"


def configured_repos(config: dict) -> list[Path]:
    return [Path(repo) for repo in config.get("repos", []) if isinstance(repo, str)]


def make_private_directory(path: Path) -> Path:
    """Create a directory readable only by the user, with its missing parents, and return it.

    The mode is set explicitly because mkdir applies the umask, and parents=True ignores the mode for parents.
    An existing directory is left as it is.
    """
    if not path.is_dir():
        path.mkdir(parents=True, exist_ok=True)
        path.chmod(PRIVATE_DIRECTORY_MODE)
    return path


def open_private_append(path: Path):
    """Open a text file for appending, creating it readable and writable only by the user. A character UTF-8 can't
    encode, such as a lone surrogate in a file name, is written as an escape instead of raising."""
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, PRIVATE_FILE_MODE)
    return os.fdopen(descriptor, "a", encoding="utf-8", errors="backslashreplace")


def log_line(state: Path, message: str) -> None:
    """Append a timestamped line to logs/worker.log, creating logs/ readable only by the user."""
    logs = make_private_directory(state / "logs")
    with open_private_append(logs / "worker.log") as log:
        log.write(f"{datetime.now(timezone.utc).isoformat()} {message}\n")


def write_atomically(path: Path, content: str) -> None:
    """Replace a file's content in one rename, so a concurrent reader sees the old or the new text, never part."""
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def write_existing_file_without_links(root: Path, relative: str, content: str) -> None:
    """Replace the text of a regular file that already exists at root/relative, following no link at any component.

    Every directory of the path is opened with O_NOFOLLOW from the root down, and so is the file, so a link anywhere
    in a path that a branch controls raises OSError and nothing outside the root is touched. The file's type is read
    from its open descriptor before anything is truncated, so a FIFO or a device is never opened for writing.
    """
    *directories, name = relative.split("/")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    opened = [os.open(root, os.O_RDONLY | os.O_DIRECTORY)]
    try:
        for directory in directories:
            opened.append(os.open(directory, flags, dir_fd=opened[-1]))
        descriptor = os.open(name, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=opened[-1])
        opened.append(descriptor)
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(f"{relative} is not a regular file")
        os.ftruncate(descriptor, 0)
        with os.fdopen(os.dup(descriptor), "w", encoding="utf-8") as handle:
            handle.write(content)
    finally:
        for descriptor in opened:
            os.close(descriptor)


def open_lock_file(path: Path):
    """Open a lock file for reading and writing, creating it readable and writable only by the user."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, PRIVATE_FILE_MODE)
    return os.fdopen(descriptor, "r+", encoding="utf-8")


def acquire_worker_lock(state: Path, what: str, started_by: str):
    """Return the open worker.lock holding an exclusive flock, its content naming the holder, or None when another
    process holds it.

    `what` is `review`, `ship` or `cleanup`; `started_by` is `timer`, `session-end` or `user`. The lock lasts until
    release_worker_lock is called or the process exits.
    """
    handle = open_lock_file(state / "worker.lock")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    name_holder(handle, what, started_by)
    return handle


def name_holder(lock, what: str, started_by: str) -> None:
    """Write this process as the holder of a lock it has just taken."""
    started_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    write_lock_holder(lock, {"pid": os.getpid(), "agent_pid": None, "what": what, "started_at": started_at,
                             "started_by": started_by})


def acquire_worker_lock_after_cleanup(state: Path, what: str, started_by: str, seconds: float = CLEANUP_WAIT_SECONDS):
    """Take the run lock like acquire_worker_lock, but when a `cleanup` holds it wait up to `seconds` for it to end.

    The wait blocks in flock and is cut short by a timer signal, so it needs the main thread. Another kind of holder,
    or a cleanup that outlasts the wait, gives None. A holder that let go between the failed attempt and the read of
    its name leaves nothing to wait for, so the attempt is made once more.
    """
    lock = acquire_worker_lock(state, what, started_by)
    if lock is not None:
        return lock
    holder = read_lock_holder(state)
    if holder is None:
        return acquire_worker_lock(state, what, started_by)
    return wait_for_lock(state, what, started_by, seconds) if holder["what"] == "cleanup" else None


class LockWaitExpired(Exception):
    """The lock was still held when the wait ended."""


def raise_wait_expired(_signal_number, _frame) -> None:
    raise LockWaitExpired


def wait_for_lock(state: Path, what: str, started_by: str, seconds: float):
    handle = open_lock_file(state / "worker.lock")
    previous = signal.signal(signal.SIGALRM, raise_wait_expired)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
    except LockWaitExpired:
        handle.close()
        return None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    name_holder(handle, what, started_by)
    return handle


def write_lock_holder(lock, holder: dict) -> None:
    lock.seek(0)
    lock.truncate()
    lock.write(json.dumps(holder) + "\n")
    lock.flush()


def set_agent_pid(lock, pid: int) -> None:
    """Name the headless agent in the lock file, beside the process that holds the lock."""
    lock.seek(0)
    holder = parse_lock_holder(lock.read()) or {"pid": os.getpid(), "what": "review", "started_by": "session-end",
                                                "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    write_lock_holder(lock, {**holder, "agent_pid": pid})


def release_worker_lock(lock) -> None:
    """Empty worker.lock, then let go of the lock, so a file with a holder's line in it means a holder (or a crash)."""
    try:
        lock.seek(0)
        lock.truncate()
        lock.flush()
    except (OSError, ValueError):
        pass
    lock.close()


def is_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def parse_lock_holder(text: str) -> dict | None:
    """Return the holder a lock file's JSON line names, or None for anything else."""
    try:
        holder = json.loads(text)
    except JSON_ERRORS:
        return None
    if not isinstance(holder, dict) or not is_integer(holder.get("pid")):
        return None
    agent_pid = holder.get("agent_pid")
    started_at = holder.get("started_at")
    try:
        datetime.fromisoformat(started_at)
    except (TypeError, ValueError):
        return None
    if holder.get("what") not in LOCK_KINDS or holder.get("started_by") not in LOCK_STARTERS:
        return None
    if agent_pid is not None and not is_integer(agent_pid):
        return None
    return {"pid": holder["pid"], "agent_pid": agent_pid, "what": holder["what"], "started_at": started_at,
            "started_by": holder["started_by"]}


def read_lock_holder(state: Path) -> dict | None:
    """Return the holder worker.lock names, or None when the file is missing, empty or unreadable.

    0.2.81 wrote a bare pid, which reads as a `review` started by `session-end` at the file's modification time.
    The file is read without the flock, so what it names may have ended.
    """
    path = state / "worker.lock"
    try:
        text = path.read_text(encoding="utf-8").strip()
        modified = path.stat().st_mtime
    except (OSError, UnicodeDecodeError):
        return None
    if text.isascii() and text.isdigit():
        started_at = datetime.fromtimestamp(modified, timezone.utc).astimezone().isoformat(timespec="seconds")
        return {"pid": int(text), "agent_pid": None, "what": "review", "started_at": started_at,
                "started_by": "session-end"}
    return parse_lock_holder(text) if text else None


def lock_still_held(lock_path: Path) -> bool:
    """Tell whether another open file description holds worker.lock, trying a non-blocking flock on a fresh one.

    The trial lock is released at once. A missing or unreadable lock file counts as not held.
    """
    try:
        descriptor = os.open(lock_path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        return False
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    finally:
        os.close(descriptor)
    return False


def clear_stale_holder(lock_path: Path) -> None:
    """Empty worker.lock while holding its lock, so a line a crashed holder left behind goes away and a holder that
    starts at the same moment can't have its fresh line emptied. When the lock is held, nothing changes."""
    try:
        descriptor = os.open(lock_path, os.O_RDWR | os.O_NOFOLLOW)
    except OSError:
        return
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.ftruncate(descriptor, 0)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def running_holder(state: Path) -> dict | None:
    """Return the holder of the run lock, or None when nothing runs.

    A file the holder emptied is not tested: a test briefly takes the lock, and could turn away a worker that is
    starting. A line in a free lock is a crash's leftover, and is emptied.
    """
    path = state / "worker.lock"
    try:
        if path.stat().st_size == 0:
            return None
    except OSError:
        return None
    if lock_still_held(path):
        return read_lock_holder(state)
    clear_stale_holder(path)
    return None


def failed_run_count(state: Path) -> int:
    """Return how many queued sessions the worker moved to queue/failed/."""
    failed = state / "queue" / "failed"
    return sum(1 for path in failed.glob("*.json") if path.is_file()) if failed.is_dir() else 0


def failed_runs_message(state: Path, count: int) -> str:
    return f"{count} loop run(s) failed — see {state}/logs"


def no_push_environment(base: Mapping[str, str], plugin_root: Path) -> dict[str, str]:
    """Return a copy of base in which git can't push with ambient credentials and gh is unauthenticated.

    Used for the headless agent, the worker's clone, and the repo tests `improve ship` runs. Credential
    variables and any GIT_CONFIG_* pairs in base are removed, NO_PUSH_CONFIG is set through GIT_CONFIG_COUNT, and
    ssh goes through loop/ssh_no_push, which refuses pushes and passes fetches on. This removes ambient
    credentials for pushing; it is not a sandbox. GH_CONFIG_DIR is a new empty directory that the caller removes
    when the process ends.
    """
    environment = {
        name: value for name, value in base.items()
        if name not in CREDENTIAL_VARIABLES and not GIT_CONFIG_VARIABLE.fullmatch(name)
    }
    environment.update(
        GH_CONFIG_DIR=tempfile.mkdtemp(prefix="improvement-loop-gh-"),
        GIT_TERMINAL_PROMPT="0",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_COUNT=str(len(NO_PUSH_CONFIG)),
        GIT_SSH_COMMAND=shlex.quote(str(Path(plugin_root) / "loop" / "ssh_no_push")),
    )
    for index, (key, value) in enumerate(NO_PUSH_CONFIG):
        environment[f"GIT_CONFIG_KEY_{index}"] = key
        environment[f"GIT_CONFIG_VALUE_{index}"] = value
    return environment


def private_terms() -> list[str]:
    """Return the directory names under $HOME/vaultdev, which the privacy scan treats as private words."""
    root = Path(os.environ.get("HOME") or Path.home()) / "vaultdev"
    if not root.is_dir():
        return []
    return sorted(child.name for child in root.iterdir() if child.is_dir())
