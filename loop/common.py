"""Paths, configuration, git helpers and transcript reading shared by the loop's hooks and commands."""

from dataclasses import dataclass
from datetime import datetime, timezone
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from typing import Mapping
from urllib.parse import urlsplit

from loop import cli
from loop.config import repo_name
from loop.transcripts import read_bytes, read_regular_file

LOOP_BRANCH_PREFIX = "auto-improve/"
# The worker imports the agent's auto-improve/<suffix> branches into the user repo as
# refs/improvement-loop/quarantine/<repo directory name>/<suffix>, which nothing checks out.
QUARANTINE = "refs/improvement-loop/quarantine"
ORIGIN_REFS = "refs/remotes/origin/"
ORIGIN_HEAD = f"{ORIGIN_REFS}HEAD"
FALLBACK_BASE = f"{ORIGIN_REFS}main"
NO_DEFAULT_BRANCH = "can't tell the default branch; run git remote set-head origin --auto"
NEEDS_GIT = "needs git and an origin"
SCP_URL = re.compile(r"[^@/\s]+@([^:/\s]+):(.+)")
URL_SCHEMES = {"http", "https", "ssh", "git"}
# A scheme is short, so each start of the scan ends within SCHEME_LENGTH characters; a URL ends at white space only, so
# a quote in its user part or its query is cut with it.
SCHEME_LENGTH = 32
URL_IN_TEXT = re.compile(rf"[A-Za-z][A-Za-z0-9+.-]{{0,{SCHEME_LENGTH - 1}}}://\S+")
# The most characters of a failed command's text that a message holds.
FAILURE_TEXT_LIMIT = 2000
SAFE_SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
CONTROL_CHARACTER = re.compile("[\x00-\x1f\x7f]")
PRIVATE_DIRECTORY_MODE = 0o700
# Variables through which a process could authenticate a push or a GitHub API call.
CREDENTIAL_VARIABLES = (
    "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "SSH_AUTH_SOCK", "GIT_ASKPASS",
    "SSH_ASKPASS",
)
PRIVATE_FILE_MODE = 0o600
# git's githooks(5) events (git 2.56). Configuration can define a hook by name, which core.hooksPath doesn't turn off,
# so each event's configured hooks are switched off too (R3-17). A later git's new event isn't in the list until added.
HOOK_EVENTS = (
    "applypatch-msg", "pre-applypatch", "post-applypatch", "pre-commit", "pre-merge-commit", "prepare-commit-msg",
    "commit-msg", "post-commit", "pre-rebase", "post-checkout", "post-merge", "pre-push", "pre-receive", "update",
    "proc-receive", "post-receive", "post-update", "reference-transaction", "push-to-checkout", "pre-auto-gc",
    "post-rewrite", "sendemail-validate", "fsmonitor-watchman", "p4-changelist", "p4-prepare-changelist",
    "p4-post-changelist", "p4-pre-submit", "post-index-change",
)
# Run every git command with repo hooks and fsmonitor off, so a repo's configuration can't run a program, and with no
# bundle URI, so none downloads one, a partial clone's on-demand fetch included (R3-16). The fsmonitor value is empty:
# git 2.32 to 2.35 read `false` as the name of a program and ran the first `false` on PATH, and an empty value turns the
# feature off on every git from 2.32 on without running anything.
HARDENING = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=", "-c", "fetch.bundleURI=",
             *(part for event in HOOK_EVENTS for part in ("-c", f"hook.{event}.enabled=false")))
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
# content for another's. A missing object can be fetched on demand only by a command that doesn't use
# BOUNDED_ENVIRONMENT: `improve ship`'s own commands and its checks (R3-20), which run in the user's own checkout, a
# partial clone included. The ref transactions of refs.update_refs use it too, with no time limit.
GIT_OBJECT_VARIABLES = {"GIT_NO_REPLACE_OBJECTS": "1"}
# Settings and flags for every diff or log that a check or `show` relies on (R1-51), so neither the user's git
# settings nor the checkout's files can run a program, hide a change, or change how paths and lines are written: the
# quoting of paths, the a/ and b/ prefixes, colors, a submodule's change, signatures, mailmaps, a root commit's changes,
# paths shown relative to the checkout's folder (which would drop the changes outside it) and the output encoding.
INSPECTION_OVERRIDES = (
    "-c", "core.quotePath=true", "-c", "color.ui=never", "-c", "log.showSignature=false", "-c", "log.mailmap=false",
    "-c", "log.decorate=no", "-c", "log.showRoot=true", "-c", "diff.noprefix=false", "-c", "diff.mnemonicPrefix=false",
    "-c", "diff.ignoreSubmodules=none", "-c", "diff.submodule=short", "-c", "diff.relative=false",
    "-c", "i18n.logOutputEncoding=UTF-8",
)
INSPECTION_FLAGS = (
    "--no-ext-diff", "--no-textconv", "--no-color", "--ignore-submodules=none", "--submodule=short",
    "--src-prefix=a/", "--dst-prefix=b/",
)
# Only `log` has a mailmap: a .mailmap in the checkout could otherwise show a private author address as another.
LOG_FLAGS = ("--no-mailmap",)
# The version of the merge rules a stored check was made under. A check made under another version is run again. It
# rises with any later released change to the rules in checks.py or privacy.py that decide which changes merge or ship
# without a person.
CHECK_RULES = 5
# Claude Code's sandbox needs these on Linux; macOS needs nothing extra.
LINUX_SANDBOX_TOOLS = ("bwrap", "socat")
SANDBOX_CHECK_SECONDS = 30
# The only host directories the Linux ship test sandbox shows, read-only.
LINUX_SYSTEM_DIRECTORIES = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/opt")
GIT_CONFIG_VARIABLE = re.compile(r"GIT_CONFIG_(?:COUNT|PARAMETERS|KEY_\d+|VALUE_\d+)")
# The only GIT_* variables a loop process keeps (R3-15): git reads dozens, and a later version adds more.
KEPT_GIT_VARIABLES = (
    "GIT_SSH", "GIT_SSH_COMMAND", "GIT_SSH_VARIANT", "GIT_ASKPASS", "GIT_SSL_CAINFO", "GIT_SSL_CAPATH",
    "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL",
    "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
)
# Variables that locate a repo, from `git rev-parse --local-env-vars`. Git sets them for its hooks, and an inherited
# one would make every folder the same repo (R2-24).
LOCATING_VARIABLES = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_IMPLICIT_WORK_TREE", "GIT_PREFIX", "GIT_GRAFT_FILE", "GIT_SHALLOW_FILE",
    "GIT_REPLACE_REF_BASE",
)
# What a read in a transcript's folder or in a configured checkout is allowed (R2-14, R2-21, R3-19): no transport, no
# lazy fetch, no lock, no prompt; at most 64 MiB of output and, on Linux, 1 GiB of private memory. Git before 2.45 knows
# GIT_NO_LAZY_FETCH only in a release with the fix for CVE-2024-32465, so GIT_ALLOW_PROTOCOL is what keeps a lazy fetch
# from starting a program there.
#
# The protocol list names a transport that no repository setting or file can stand for. `none` is not that: it is an
# ordinary name, so `remote.<name>.vcs`, a URL `none::x`, an alias `remote-none` or a file `git-remote-none` on an empty
# or relative PATH entry makes git run a program as that transport. NO_TRANSPORT is 4096 slashes: git runs
# `git-remote-<name>` and, when that fails, looks for an alias or an autocorrection with the same name, but a name this
# long makes exec fail with ENAMETOOLONG before it looks, and a program file can't have a slash in its name. One slash
# isn't enough: `help.autocorrect` reads it as a near miss of a short alias. This relies on the operating system's path
# limit, PATH_MAX, which is 4096 on Linux and 1024 on macOS; no test ran on macOS. A system with a longer limit needs a
# longer value.
NO_TRANSPORT = "/" * 4096
BOUNDED_ENVIRONMENT = {
    "GIT_ALLOW_PROTOCOL": NO_TRANSPORT, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
}
MIB = 1024 * 1024
OUTPUT_LIMIT, MEMORY_LIMIT = 64 * MIB, 1024 * MIB
SCAN_TIMEOUT_VARIABLE, DEFAULT_SCAN_SECONDS = "IMPROVEMENT_LOOP_SCAN_TIMEOUT", 20
LOG_ROTATION_BYTES = 1024 * 1024
RUN_LOG_DAYS = 14
# What json.loads raises for text that doesn't parse: a very deep nesting raises RecursionError, not ValueError, and a
# reader of agent-written or hand-edited text must treat both as "doesn't parse".
JSON_ERRORS = (ValueError, RecursionError)
# What worker.lock may say it is held for, and by what; a `ship` waits this long for a `cleanup` to let go.
LOCK_KINDS = ("review", "ship", "cleanup", "fix")
LOCK_STARTERS = ("timer", "session-end", "user")
CLEANUP_WAIT_SECONDS = 5
# How long a process that was killed is waited for before the wait gives up on its pipes.
KILL_WAIT_SECONDS = 10
# How often read_tail looks whether its process has ended, and the most it reads of a pipe after that.
END_CHECK_SECONDS = 0.25
PIPE_DRAIN_BYTES = 1024 * 1024
# remove_tree makes at most this many passes over a tree and works at most this long (R1-67): a process that keeps
# writing in the tree can't keep it busy for ever.
REMOVAL_PASSES = 3
REMOVAL_SECONDS = 600
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# A directory that only has to be named, to find and remove an entry in it: where the system has O_PATH, one the user
# can search but not read is still reachable (S3).
NAMING_FLAGS = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_CLOEXEC
OWNER_ACCESS = 0o700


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


def shim_path() -> Path:
    """Return where the installer puts the `improve` command, which the timer's service runs."""
    return Path(os.environ.get("HOME") or Path.home()) / ".local" / "bin" / "improve"


def normalize_repo_url(url: str) -> str | None:
    """Return "github.com/<owner>/<name>" in lowercase for a GitHub remote URL, else None, also for one that doesn't
    parse."""
    text = url.strip().lower()
    scp = SCP_URL.fullmatch(text)
    if scp and "://" not in text:
        host, path = scp.group(1), scp.group(2)
    else:
        try:
            parts = urlsplit(text)
            host = parts.hostname or ""
        except ValueError:
            return None
        if parts.scheme not in URL_SCHEMES:
            return None
        path = parts.path
    if host != "github.com":
        return None

    segments = path.strip("/").removesuffix(".git").strip("/").split("/")
    if len(segments) != 2 or not all(segments):
        return None
    return f"github.com/{segments[0]}/{segments[1]}"


def failure_text(text: str) -> str:
    """Return what a failed command said, as a message holds it: each URL of the whole text cut to its host and path
    first, then the first FAILURE_TEXT_LIMIT characters (H10)."""
    return cut_urls(text.strip())[:FAILURE_TEXT_LIMIT]


def cut_urls(text: str) -> str:
    """Return text with each URL cut to its host and path. The user part, which can be a token, the query and the
    fragment go, and a URL that doesn't parse becomes `origin`. For git's and gh's own text, which names the remote's
    URL as the user wrote it (H10)."""
    return URL_IN_TEXT.sub(host_and_path, text)


def host_and_path(match: re.Match) -> str:
    """Return a URL as its host and path. What follows the last `@` of the whole text, cut at the first `?` or `#`, when
    it holds one: a password may hold any character but white space. Otherwise the host and path of what `urlsplit`
    reads, and `origin` when it reads none."""
    url = match.group()
    if "@" in url:
        return re.split("[?#]", url.partition("://")[2].rpartition("@")[2], maxsplit=1)[0]
    try:
        parts = urlsplit(url)
    except ValueError:
        return "origin"
    return parts.netloc + parts.path


def is_safe_session_id(value: object) -> bool:
    """Tell whether a session id can be used as a file name."""
    return isinstance(value, str) and len(value) <= 200 and bool(SAFE_SESSION_ID.fullmatch(value))


def is_checkout(path: Path) -> bool:
    """Tell whether a folder is the root of a git checkout: it has its own .git, a directory or a file. Only a missing
    one says no: one that can't be examined counts, so that git's read of it fails and is reported as a failure."""
    try:
        os.stat(path / ".git")
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        pass
    return True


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


def git_environment(env: dict | None = None, inherit: bool = True, drop: tuple = ()) -> dict:
    """Return the environment of one loop git command: the current one (unless inherit is False) without the variables
    named in `drop`, with `env` over it, and GIT_OBJECT_VARIABLES over both. The loop's own process and the user's
    programs keep theirs."""
    inherited = {name: value for name, value in os.environ.items() if name not in drop} if inherit else {}
    return {**inherited, **(env or {}), **GIT_OBJECT_VARIABLES}


def git(repo: Path, *arguments: str, env: dict | None = None, inherit: bool = True) -> subprocess.CompletedProcess:
    """Run git like git_raw and return its output as text. A byte that isn't UTF-8 becomes U+FFFD, and no line ending is
    translated: only a newline ends a line of git's output, so a carriage return in a diff stays where it is."""
    return as_text(git_raw(repo, *arguments, env=env, inherit=inherit))


def as_text(raw: subprocess.CompletedProcess) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(raw.args, raw.returncode, raw.stdout.decode("utf-8", errors="replace"),
                                       raw.stderr.decode("utf-8", errors="replace"))


class OutputTooLarge(Exception):
    """A command printed more than the limit it was given. The process group is dead by then."""


def limit_data_memory(size: int):
    """Return a function for `preexec_fn` that limits a process's private writable memory to `size` bytes. Where the
    system refuses or doesn't enforce it, as macOS doesn't, the command runs unlimited: it must never fail to start."""
    def apply() -> None:
        try:
            import resource
            resource.setrlimit(resource.RLIMIT_DATA, (size, size))
        except (ImportError, ValueError, OSError):
            pass
    return apply


def read_limited(process: subprocess.Popen, seconds: float, limit: int) -> tuple[bytes, bytes]:
    """Return a started process's stdout and stderr once it has ended. Raises subprocess.TimeoutExpired when it hasn't
    within `seconds` of this call, and OutputTooLarge when the two together pass `limit` bytes; the caller kills it."""
    deadline = time.monotonic() + seconds
    pieces, total = {process.stdout.fileno(): [], process.stderr.fileno(): []}, 0
    with selectors.DefaultSelector() as pipes:
        for pipe in (process.stdout, process.stderr):
            pipes.register(pipe, selectors.EVENT_READ)
        while pipes.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(process.args, seconds)
            for key, _ in pipes.select(remaining):
                data = os.read(key.fd, 65536)
                if not data:
                    pipes.unregister(key.fileobj)
                    continue
                total += len(data)
                if total > limit:
                    raise OutputTooLarge(f"more than {limit} bytes of output")
                pieces[key.fd].append(data)
    process.wait(timeout=max(deadline - time.monotonic(), 0))
    return b"".join(pieces[process.stdout.fileno()]), b"".join(pieces[process.stderr.fileno()])


def drain_within(pipes: list, seconds: float, limit: int) -> None:
    """Read each pipe to its end and keep none of it. Raises subprocess.TimeoutExpired when they aren't all at their end
    within `seconds` of this call, and OutputTooLarge when together they hold more than `limit` bytes; the caller kills
    their processes."""
    deadline = time.monotonic() + seconds
    total = 0
    with selectors.DefaultSelector() as selector:
        for pipe in pipes:
            selector.register(pipe, selectors.EVENT_READ)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired("drain", seconds)
            for key, _ in selector.select(remaining):
                data = os.read(key.fd, 65536)
                total += len(data)
                if total > limit:
                    raise OutputTooLarge(f"more than {limit} bytes of output")
                if not data:
                    selector.unregister(key.fileobj)


def read_below(root: Path, relative: str, limit: int) -> bytes:
    """Return the content of the regular file at root/relative, of at most `limit` bytes. No link is followed at any
    component, `root` included, and a FIFO or a device is never waited for. Raises FileNotFoundError when a component is
    missing, and another OSError for anything else that stops the read."""
    *directories, name = relative.split("/")
    opened = []
    try:
        opened.append(os.open(root, DIRECTORY_FLAGS))
        for directory in directories:
            opened.append(os.open(directory, DIRECTORY_FLAGS, dir_fd=opened[-1]))
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=opened[-1])
        opened.append(descriptor)
        status = os.fstat(descriptor)
        if not stat.S_ISREG(status.st_mode) or status.st_size > limit:
            raise OSError(errno.EINVAL, f"{relative} is not a regular file of at most {limit} bytes")
        return read_bytes(descriptor, status.st_size)
    finally:
        for descriptor in opened:
            os.close(descriptor)


def git_within(repo: Path, *arguments: str, seconds: float, env: dict | None = None, text: bool = True,
               max_output: int | None = None, memory: int | None = None, drop: tuple = (),
               inherit: bool = True, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """Run git like `git`, in a process group of its own and for at most `seconds`, and return its output as text.

    Whatever the command started, such as the program a fetch runs, is killed when it ends, however it ends.
    This is for a command that opens a file an agent controls, which can be a FIFO that never ends. Raises
    subprocess.TimeoutExpired when the limit passes; the group is dead by then. `env` adds variables for this one
    command, as in git_raw. With text=False the output stays bytes, for a path or a message that may not be UTF-8.

    The rest is for a command on a repo nobody vouches for, and is off by default. `max_output` is the most bytes
    stdout and stderr may hold together; past it the group is killed and OutputTooLarge is raised. `memory` limits the
    command's private writable memory in bytes, on Linux only. `drop` names inherited variables to leave out, and
    with inherit=False `env` is the command's whole environment, as in git_raw. `stdin` is the command's input, which
    it reads from a temporary file, so a command that stops reading never blocks this one (R3-20).
    """
    with tempfile.TemporaryFile() as input_file:
        if stdin is not None:
            input_file.write(stdin)
            input_file.seek(0)
        process = subprocess.Popen(
            ["git", "-C", str(repo), *HARDENING, *arguments],
            stdin=input_file if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=git_environment(env, inherit, drop),
            start_new_session=True,
            preexec_fn=limit_data_memory(memory) if memory and sys.platform.startswith("linux") else None,
        )
        try:
            if max_output is None:
                stdout, stderr = process.communicate(timeout=seconds)
            else:
                stdout, stderr = read_limited(process, seconds, max_output)
        finally:
            kill_process_group(process)
    result = subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)
    return as_text(result) if text else result


class CheckoutUnreadable(Exception):
    """A read in a configured checkout ran out of time or printed too much (R3-19). The text says which."""


def checkout_seconds() -> int:
    """Return how long one read in a configured checkout may take: IMPROVEMENT_LOOP_SCAN_TIMEOUT when it is a positive
    integer, else 20, as for the selector's reads (R3-19)."""
    return seconds_from_environment(SCAN_TIMEOUT_VARIABLE, DEFAULT_SCAN_SECONDS)


def checkout_git(repo: Path, *arguments: str, text: bool = True) -> subprocess.CompletedProcess:
    """Run git in a configured checkout like the selector runs it in a transcript's folder (R3-19): no transport and no
    lazy fetch, within `checkout_seconds()`, 64 MiB of output and, on Linux, 1 GiB of memory. Raises CheckoutUnreadable
    when it runs out of time or prints too much. Anything else, a failing exit included, is the result's."""
    seconds = checkout_seconds()
    try:
        return git_within(repo, *arguments, seconds=seconds, env=BOUNDED_ENVIRONMENT, text=text,
                          max_output=OUTPUT_LIMIT, memory=MEMORY_LIMIT, drop=LOCATING_VARIABLES)
    except subprocess.TimeoutExpired:
        unit = "second" if seconds == 1 else "seconds"
        raise CheckoutUnreadable(f"git {subcommand_of(arguments)} ran out of time after {seconds} {unit}") from None
    except OutputTooLarge:
        raise CheckoutUnreadable(
            f"git {subcommand_of(arguments)} printed more than {OUTPUT_LIMIT // MIB} MiB") from None


def subcommand_of(arguments: tuple) -> str:
    """Return the git subcommand in arguments: the first one that isn't a `-c <setting>` pair."""
    rest = list(arguments)
    while rest[0] == "-c":
        del rest[:2]
    return rest[0]


def checkout_output(repo: Path, *arguments: str) -> str | None:
    """Return the stripped stdout of checkout_git, or None when the command fails."""
    result = checkout_git(repo, *arguments)
    return result.stdout.strip() if result.returncode == 0 else None


def base_ref(checkout: Path) -> str | None:
    """Return the full ref of the checkout's default branch, or None when it can't be told (H6).

    That is the ref `git symbolic-ref --quiet refs/remotes/origin/HEAD` prints, when it is under
    refs/remotes/origin/ and names a commit, or `refs/remotes/origin/main` when origin/HEAD is no symbolic ref and that
    names a commit. It is a local read, bounded like every read of a configured checkout, and never fetches. The
    branch's name is the origin owner's text: callers pass this ref to git as it is, never to a shell, and never print
    it unsanitized. A path without a `.git` of its own has none, and no git runs there, so a folder inside a repository
    is never taken for that repository. Raises CheckoutUnreadable when a read runs out of time or prints too much."""
    if not is_checkout(checkout):
        return None
    named = checkout_output(checkout, "symbolic-ref", "--quiet", ORIGIN_HEAD)
    ref = named or FALLBACK_BASE
    if not ref.startswith(ORIGIN_REFS):
        return None
    committed = checkout_output(checkout, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return ref if committed else None


def no_base_reason(checkout: Path) -> str:
    """Return why base_ref answers nothing for a configured path: it lacks `.git` or an origin, or its default branch
    can't be told. `git remote get-url` exits 2 only for a remote that isn't there; a `.git` git can't read exits
    otherwise.
    Raises CheckoutUnreadable as base_ref does."""
    if not is_checkout(checkout) or checkout_git(checkout, "remote", "get-url", "origin").returncode == 2:
        return NEEDS_GIT
    return NO_DEFAULT_BRANCH


def kill_process_group(process: subprocess.Popen) -> None:
    """Kill every process in the group that `process` leads, then reap it. The process must have been started with
    start_new_session, so the group is its own: one that is this process's own group is never killed.

    A process that left the group, by starting a session of its own, is not reached. It could keep the pipes open, so
    the wait for them is bounded.
    """
    kill_group(process)
    try:
        process.communicate(timeout=KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()


def kill_group(process: subprocess.Popen) -> None:
    """Kill every process in the group that `process` leads. The process must have been started with start_new_session,
    so the group is its own: one that is this process's own group is never killed."""
    if process.pid != os.getpgrp():
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            # An empty group is gone. macOS also refuses a group whose only members are zombies.
            pass


def read_tail(process: subprocess.Popen, seconds: float, keep: int) -> bytes:
    """Read the stderr of a process while it runs and return the last `keep` bytes of it, once the process has ended,
    with what it had written by then. The pipe isn't read to its end, since a process that left the group may hold the
    pipe open for ever, and at most one pipe's worth is read after the end. Raises subprocess.TimeoutExpired when the
    process hasn't ended within `seconds` of this call.

    A process's end can't be waited for together with its pipe on every platform, so the wait is in slices."""
    pipe = process.stderr
    os.set_blocking(pipe.fileno(), False)
    deadline = time.monotonic() + seconds
    tail, ended, budget = b"", False, PIPE_DRAIN_BYTES
    with selectors.DefaultSelector() as selector:
        selector.register(pipe, selectors.EVENT_READ)
        while not (ended and budget <= 0):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(process.args, seconds)
            ended = process.poll() is not None
            if not selector.select(0 if ended else min(remaining, END_CHECK_SECONDS)):
                if ended:
                    break
                continue
            try:
                data = os.read(pipe.fileno(), 65536)
            except BlockingIOError:
                break
            if not data:
                break
            tail = (tail + data)[-keep:]
            budget -= len(data) if ended else 0
    process.wait(timeout=max(deadline - time.monotonic(), 0))
    return tail


def seconds_from_environment(name: str, default: int) -> int:
    """Return the variable's value when it is a positive integer, else the default: a bad value is no value."""
    try:
        seconds = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return seconds if seconds > 0 else default


def drop_git_variables() -> None:
    """Remove every GIT_* variable but KEPT_GIT_VARIABLES from this process's environment (R3-21's rule 1), so no
    program the loop starts inherits one that points git at another repo or another configuration."""
    for name in [name for name in os.environ if name.startswith("GIT_") and name not in KEPT_GIT_VARIABLES]:
        del os.environ[name]


def keep_absolute_path_entries() -> None:
    """Drop every PATH entry that isn't an absolute path from this process's environment, so each program lookup the
    loop makes, and each program it starts, sees only absolute entries.

    An empty entry, `.` or `tools` names a folder relative to the working directory, and the loop often runs in a
    repository's checkout or an agent's branch worktree. A program named by a bare name (bwrap, gh, git, claude) would
    then run a file from that folder as the user, outside the sandbox; shutil.which also returns a relative path for
    such an entry. Call this first in each command, before any program is looked for or started.

    An unset PATH stays unset, so Python and execvp use their default, as before. A PATH left with no entry is set to
    os.devnull, which names no folder: an empty PATH would be read as the current folder. A program reachable only
    through a dropped entry is then not found, as when it is nowhere.
    """
    path = os.environ.get("PATH")
    if path is None:
        return
    kept = [entry for entry in path.split(os.pathsep) if os.path.isabs(entry)]
    os.environ["PATH"] = os.pathsep.join(kept) if kept else os.devnull


def is_one_absolute_path(text: str) -> bool:
    """Tell whether text is one absolute path with no control character: none below U+0020, so no line break, and no
    U+007F (R3-1)."""
    return os.path.isabs(text) and CONTROL_CHARACTER.search(text) is None


def home_claude_directory() -> Path:
    return Path(os.environ.get("HOME") or Path.home()) / ".claude"


def recorded_claude_directory(state: Path) -> Path | None:
    """Return the directory `install.py` recorded in `claude_dir`, or None when the file is missing, empty, or isn't
    exactly one absolute path (R3-1)."""
    content = read_regular_file(state / "claude_dir")
    text = content.decode("utf-8", "replace").removesuffix("\n") if content is not None else ""
    return Path(text) if is_one_absolute_path(text) else None


def claude_environment(state: Path, base: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of base for a `claude` the loop starts: with `CLAUDE_CONFIG_DIR` the recorded directory, or none
    (R3-1)."""
    environment = {name: value for name, value in base.items() if name != "CLAUDE_CONFIG_DIR"}
    directory = recorded_claude_directory(state)
    if directory is not None:
        environment["CLAUDE_CONFIG_DIR"] = str(directory)
    return environment


def inspection_arguments(subcommand: str, *arguments: str) -> list[str]:
    """Return the arguments after `git -C <repo>` for a diff or log of branch content: HARDENING and
    INSPECTION_OVERRIDES, the subcommand, INSPECTION_FLAGS, then the caller's arguments."""
    return [*HARDENING, *inspection_options(subcommand, *arguments)]


def inspection_options(subcommand: str, *arguments: str, settings: tuple[str, ...] = ()) -> list[str]:
    """Return inspection_arguments without HARDENING, for a call that adds it itself, as git_within does. `settings` are
    `-c <name>=<value>` words that come after INSPECTION_OVERRIDES, and so win over them."""
    log_flags = LOG_FLAGS if subcommand == "log" else ()
    return [*INSPECTION_OVERRIDES, *settings, subcommand, *INSPECTION_FLAGS, *log_flags, *arguments]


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


def published_prefix(repo: Path) -> str:
    """Return what every `published.json` key of a repo starts with."""
    return f"{repo_name(repo)}/"


def published_key(repo: Path, branch: str) -> str:
    return f"{published_prefix(repo)}{branch}"


def quarantine_prefix(repo: Path) -> str:
    """Return what every quarantine ref of a repo starts with."""
    return f"{QUARANTINE}/{repo_name(repo)}/"


def quarantine_ref(repo: Path, branch: str) -> str:
    """Return the user-repo ref that holds the agent branch auto-improve/<suffix>."""
    return f"{quarantine_prefix(repo)}{branch.removeprefix(LOOP_BRANCH_PREFIX)}"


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
    """Return auto-improve/<suffix> for each quarantine ref in the user repo that is ahead of its default branch and has
    no published.json entry, pending or not. A missing repo, or one whose default branch can't be told or read, has no
    ready branches."""
    try:
        base = base_ref(repo) if is_directory(repo) else None
    except CheckoutUnreadable:
        base = None
    if base is None:
        return []
    prefix = quarantine_prefix(repo)
    listing = git(repo, "for-each-ref", "--format=%(refname)", prefix)
    published = read_published(state)
    # Git ends each name with a newline and allows other line separators inside one, so only newlines split.
    names = listing.stdout.split("\n") if listing.returncode == 0 else []
    branches = [LOOP_BRANCH_PREFIX + ref.removeprefix(prefix) for ref in names if ref]
    return [
        branch for branch in branches
        if published_key(repo, branch) not in published and has_commits_ahead(repo, base, quarantine_ref(repo, branch))
    ]


def published_branches(repo: Path, state: Path) -> list[str]:
    """Return the branches published.json records for the repo, sorted: shipped, awaiting their PR's outcome."""
    entries = read_published(state)
    return sorted(
        entry["branch"] for key, entry in entries.items()
        if isinstance(entry.get("branch"), str) and key == published_key(repo, entry["branch"])
    )


def has_commits_ahead(repo: Path, base: str, ref: str) -> bool:
    count = git_output(repo, "rev-list", "--count", f"{base}..{ref}")
    return count is not None and count.isdigit() and int(count) > 0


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
    The tool is named, never given as a path, so PATH decides which one runs. The command has already dropped every
    PATH entry that isn't absolute (keep_absolute_path_entries), so no file of that name in the worktree can run.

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
        remove_tree(base)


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
    """Return the configured repos, which ship publishes from."""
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


class LinkedDirectory(NotADirectoryError):
    """A directory the loop deletes things in is a link, or isn't a directory (R3-21)."""


def own_directory(path: Path) -> Path:
    """Return a directory the loop deletes things in, made like make_private_directory when it is missing. Raises
    LinkedDirectory, a NotADirectoryError, when `path` is a link or anything but a directory, so nothing is deleted
    through it (R3-21)."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return make_private_directory(path)
    if not stat.S_ISDIR(mode):
        raise LinkedDirectory(f"{path} is a link or not a directory; the loop deletes nothing through it")
    return path


def replace_queue(state: Path) -> None:
    """Leave an empty regular file at <state>/queue, where 0.4.1 kept a directory of queued sessions, so 0.4.1's hooks
    and workers find nothing to do (R3-26). A regular file there stays. Anything else is removed, a link without its
    target, and the file is made even when that fails, with no link followed. Raises OSError when it can't be made."""
    queue = state / "queue"
    try:
        if stat.S_ISREG(os.lstat(queue).st_mode):
            return
    except FileNotFoundError:
        pass
    remove_tree(queue)
    try:
        os.close(os.open(queue, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, PRIVATE_FILE_MODE))
    except FileExistsError:
        if not stat.S_ISREG(os.lstat(queue).st_mode):
            raise


def paused_at(state: Path) -> str | None:
    """Return the `at` of the pause file, or None when it isn't a file that holds one."""
    try:
        descriptor = os.open(state / "paused", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as paused:
            document = json.loads(paused.read(4096))
    except (OSError, ValueError):
        return None
    at = document.get("at") if isinstance(document, dict) else None
    return at if isinstance(at, str) else None


def is_paused(state: Path) -> bool:
    """Tell whether automatic reviews are paused: anything at <state>/paused, whatever it holds (R3-24)."""
    return os.path.lexists(state / "paused")


# Removing a tree


@dataclass
class Level:
    """A directory remove_tree has gone down into: its name, its (device, inode), and the subdirectories not yet
    visited, as (name, stat) pairs. `pending` is None until the directory has been listed."""

    name: str
    identity: tuple[int, int]
    pending: list | None = None


def remove_tree(path: Path) -> bool:
    """Remove a file, a link or a whole directory tree, which a process we ran may have made unreadable, read-only or
    very deep. Return whether nothing is left. Never raises an error of its own; a shutdown such as KeyboardInterrupt
    goes through.

    A link is unlinked and never followed. Every directory is opened through its parent's descriptor without
    following a link, checked to be the one that was listed, and given its owner's permissions back through the
    descriptor, never through a path, so a directory swapped for a link while this runs can't redirect a chmod or a
    removal (R1-67). The walk goes down one directory at a time holding one descriptor, and back up through `..`, whose
    directory must be the one it came from, so neither the depth of the tree nor the open file limit matters. It makes
    at most REMOVAL_PASSES passes and takes at most REMOVAL_SECONDS, so a process that keeps writing in the tree can't
    keep it busy for ever; what is left then is reported, not retried.
    """
    path = Path(path)
    if path.name in ("", "..") or path == Path("/"):
        return False
    try:
        parent = os.open(path.parent, NAMING_FLAGS)
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    try:
        return remove_entry(parent, path.name)
    except Exception:  # noqa: BLE001 - "never raises" is this function's contract; the caller learns from the result.
        return False
    finally:
        os.close(parent)


class UnsafeDirectory(Exception):
    """A link leads to a directory that must never be emptied. The message says which, and nothing was removed."""


def empty_linked_directory(link: Path) -> bool:
    """Empty the directory a link leads to, and leave the link. Return whether nothing is left in it, or False when it
    can't be opened. Never raises an error of its own, except UnsafeDirectory.

    The link is resolved once, by opening it: everything removed afterwards is found through that descriptor, so a link
    that is replaced while this runs can't send the removal elsewhere. A target that is `/`, the home directory or a
    parent of it is refused before anything is removed, whatever the link is for. The removal is bounded as
    remove_tree's is.
    """
    try:
        descriptor = os.open(link, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return False
    try:
        if directory_id(os.fstat(descriptor)) in protected_directories():
            raise UnsafeDirectory(f"{link} leads to {os.path.realpath(link)}, which is the root directory, your home "
                                  "directory or a parent of it; nothing was removed")
        return empty_open_directory(descriptor)
    except OSError:
        return False
    finally:
        os.close(descriptor)


def protected_directories() -> set[tuple[int, int]]:
    """Return the (device, inode) of `/`, the home directory and every directory above it, by each spelling of the home
    that the environment and the account give, a link followed or not."""
    homes = {Path(os.environ.get("HOME") or Path.home()), Path.home()}
    homes |= {home.resolve() for home in homes}
    names = {Path("/"), *homes, *(parent for home in homes for parent in home.parents)}
    return {identity for name in names if (identity := directory_identity_following(name)) is not None}


def directory_identity_following(path: Path) -> tuple[int, int] | None:
    try:
        return directory_id(os.stat(path))
    except OSError:
        return None


def empty_open_directory(descriptor: int) -> bool:
    """Remove everything below an open directory, in at most REMOVAL_PASSES passes, and return whether it is empty."""
    deadline = time.monotonic() + REMOVAL_SECONDS
    restore_owner_access(descriptor)
    for _ in range(REMOVAL_PASSES):
        top = Level("", directory_id(os.fstat(descriptor)))
        clear_open_directory(os.dup(descriptor), top, deadline)
        if not entries_of(descriptor):
            return True
    return False


def entries_of(descriptor: int) -> list[os.DirEntry]:
    with os.scandir(descriptor) as scanned:
        return list(scanned)


def remove_entry(parent: int, name: str) -> bool:
    deadline = time.monotonic() + REMOVAL_SECONDS
    for _ in range(REMOVAL_PASSES):
        listed = entry_status(parent, name)
        if listed is None:
            return True
        if stat.S_ISDIR(listed.st_mode):
            remove_directory(parent, name, listed, deadline)
        else:
            unlink_if_possible(parent, name)
    return entry_status(parent, name) is None


def entry_status(parent: int, name: str) -> os.stat_result | None:
    """Return what an entry is, without following a link, or None when it doesn't exist."""
    try:
        return os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return None


def remove_directory(parent: int, name: str, listed: os.stat_result, deadline: float) -> None:
    """Empty the directory and remove it. What can't be removed is left, and so is the directory."""
    clear_directory(parent, name, listed, deadline)
    try:
        os.rmdir(name, dir_fd=parent)
    except OSError:
        pass


def clear_directory(parent: int, name: str, listed: os.stat_result, deadline: float) -> None:
    """Remove everything below a directory, going down iteratively with one descriptor open."""
    current = open_directory(parent, name, listed)
    if current is not None:
        clear_open_directory(current, Level(name, directory_id(listed)), deadline)


def clear_open_directory(current: int, top: Level, deadline: float) -> None:
    """Remove everything below the open directory `top` names, and close the descriptor `current` it was given."""
    chain = [top]
    while current is not None and chain and time.monotonic() < deadline:
        current = advance(current, chain, deadline)
    if current is not None:
        os.close(current)


def advance(current: int, chain: list[Level], deadline: float) -> int | None:
    """Do the next piece of work in the directory the walk is in: list it and remove what isn't a directory, enter its
    next subdirectory, or leave it for its parent once none is left. Return the descriptor the walk is in afterwards, or
    None, with every descriptor closed, when it can't go on."""
    level = chain[-1]
    if level.pending is None:
        level.pending = clear_files(current, deadline)
        return current
    if level.pending:
        return enter_subdirectory(current, chain)
    return leave_directory(current, chain)


def clear_files(directory: int, deadline: float) -> list[tuple[str, os.stat_result]]:
    """Unlink every entry of a directory that isn't a directory, links included. Return the directories as (name,
    stat) pairs. An entry that can't be listed or removed is left."""
    try:
        with os.scandir(directory) as scanned:
            entries = list(scanned)
    except OSError:
        return []
    subdirectories = []
    for entry in entries:
        if time.monotonic() >= deadline:
            break
        listed = classify(entry)
        if listed is not None:
            subdirectories.append((entry.name, listed))
        else:
            unlink_if_possible(directory, entry.name)
    return subdirectories


def classify(entry: os.DirEntry) -> os.stat_result | None:
    """Return a real directory's status, or None for anything else: a link to a directory isn't one."""
    try:
        listed = entry.stat(follow_symlinks=False)
    except OSError:
        return None
    return listed if stat.S_ISDIR(listed.st_mode) else None


def unlink_if_possible(directory: int, name: str) -> None:
    try:
        os.unlink(name, dir_fd=directory)
    except OSError:
        pass


def enter_subdirectory(current: int, chain: list[Level]) -> int:
    """Go down into the next pending subdirectory. One that can't be opened as the directory that was listed is
    skipped, and the walk stays where it is."""
    level = chain[-1]
    name, listed = level.pending.pop()
    child = open_directory(current, name, listed)
    if child is None:
        return current
    os.close(current)
    chain.append(Level(name, directory_id(listed)))
    return child


def leave_directory(current: int, chain: list[Level]) -> int | None:
    """Go back up from a finished directory and remove it. The way up is `..`, and it must lead to the directory the
    walk came down from; if a process moved the directory, nothing more is removed."""
    finished = chain.pop()
    if not chain:
        return current
    parent = open_parent(current, chain[-1].identity)
    os.close(current)
    if parent is None:
        chain.clear()
        return None
    unlink_directory(parent, finished.name)
    return parent


def unlink_directory(parent: int, name: str) -> None:
    try:
        os.rmdir(name, dir_fd=parent)
    except OSError:
        pass


def open_parent(directory: int, expected: tuple[int, int]) -> int | None:
    """Open the directory's `..` and return it with owner access restored, or None when it isn't the expected one."""
    try:
        parent = os.open("..", DIRECTORY_FLAGS, dir_fd=directory)
    except OSError:
        return None
    if directory_id(os.fstat(parent)) != expected:
        os.close(parent)
        return None
    restore_owner_access(parent)
    return parent


def open_directory(parent: int, name: str, listed: os.stat_result) -> int | None:
    """Open a subdirectory without following a link, and return its descriptor with owner access restored, or None when
    it can't be opened or isn't the directory that was listed."""
    descriptor = open_without_following(parent, name)
    if descriptor is None:
        grant_owner_access(parent, name, listed)
        descriptor = open_without_following(parent, name)
    if descriptor is None:
        return None
    if directory_id(os.fstat(descriptor)) != directory_id(listed):
        os.close(descriptor)
        return None
    restore_owner_access(descriptor)
    return descriptor


def open_without_following(parent: int, name: str) -> int | None:
    try:
        return os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
    except OSError:
        return None


def restore_owner_access(directory: int) -> None:
    """Give the owner read, write and search permission on an open directory, through its descriptor."""
    mode = stat.S_IMODE(os.fstat(directory).st_mode)
    if mode & OWNER_ACCESS != OWNER_ACCESS:
        try:
            os.fchmod(directory, mode | OWNER_ACCESS)
        except OSError:
            pass


def grant_owner_access(parent: int, name: str, listed: os.stat_result) -> None:
    """Give the owner access to a directory it can't open, which has no descriptor to give it through.

    On Linux that is a descriptor that only names the directory (O_PATH), checked to be the listed one, and /proc's name
    for that descriptor, which reaches the directory itself whatever its name becomes. Where there is no O_PATH, the
    system's own non-following chmod relative to the parent's descriptor; it changes a link, if one was swapped in, not
    its target. Either way a directory that stays closed is left in place.
    """
    mode = stat.S_IMODE(listed.st_mode) | OWNER_ACCESS
    try:
        if hasattr(os, "O_PATH"):
            grant_through_named_descriptor(parent, name, listed, mode)
        elif os.chmod in os.supports_follow_symlinks and os.chmod in os.supports_dir_fd:
            os.chmod(name, mode, dir_fd=parent, follow_symlinks=False)
    except OSError:
        pass


def grant_through_named_descriptor(parent: int, name: str, listed: os.stat_result, mode: int) -> None:
    handle = os.open(name, os.O_PATH | DIRECTORY_FLAGS, dir_fd=parent)
    try:
        if directory_id(os.fstat(handle)) == directory_id(listed):
            os.chmod(f"/proc/self/fd/{handle}", mode)
    finally:
        os.close(handle)


def directory_id(status: os.stat_result) -> tuple[int, int]:
    return status.st_dev, status.st_ino


def open_private_append(path: Path):
    """Open a text file for appending, creating it readable and writable only by the user. A character UTF-8 can't
    encode, such as a lone surrogate in a file name, is written as an escape instead of raising."""
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, PRIVATE_FILE_MODE)
    return os.fdopen(descriptor, "a", encoding="utf-8", errors="backslashreplace")


class NotRegularFile(OSError):
    """A file the loop keeps is a link, a folder or another kind of entry."""

    def __init__(self, path: Path):
        super().__init__(f"{path} is a link or not a regular file; move the file back")


def open_note_file(path: Path, flags: int) -> int:
    """Open notes.jsonl or starts.jsonl, to read or to append, and return the descriptor. No link is followed, a FIFO is
    never waited for, and only a regular file is returned. Raises NotRegularFile for a link, a folder or another kind
    of entry, and another OSError when the file can't be opened."""
    try:
        descriptor = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, PRIVATE_FILE_MODE)
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.EISDIR, errno.ENXIO):
            raise NotRegularFile(path) from error
        raise
    if not stat.S_ISREG(os.fstat(descriptor).st_mode):
        os.close(descriptor)
        raise NotRegularFile(path)
    return descriptor


def append_to_note_file(path: Path, text: str) -> None:
    """Append text to a file opened by open_note_file, creating it readable and writable only by the user. A character
    UTF-8 can't encode, such as a lone surrogate, is written as an escape instead of raising."""
    descriptor = open_note_file(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    with os.fdopen(descriptor, "a", encoding="utf-8", errors="backslashreplace") as file:
        file.write(text)


def read_note_file(path: Path) -> str:
    """Return the text of a file opened by open_note_file; a byte that isn't UTF-8 becomes U+FFFD."""
    with os.fdopen(open_note_file(path, os.O_RDONLY), "rb") as file:
        return file.read().decode("utf-8", errors="replace")


def log_line(state: Path, message: str) -> None:
    """Append a timestamped line to logs/worker.log, creating logs/ readable only by the user."""
    logs = make_private_directory(state / "logs")
    with open_private_append(logs / "worker.log") as log:
        log.write(f"{datetime.now(timezone.utc).isoformat()} {message}\n")


def is_own_run_log(name: str) -> bool:
    """Tell whether a file name in logs/ is one the loop makes and may delete: `<session id>.log`, `hook_end.log` or a
    ship log, never `worker.log` (R3-21)."""
    stem = name.removesuffix(".log")
    return name.endswith(".log") and stem != "worker" and is_safe_session_id(stem)


def rotate_log(logs: int, name: str) -> None:
    """Rename a regular `name` over `name.1` through the descriptor of logs/ when it passes 1 MiB."""
    try:
        status = os.stat(name, dir_fd=logs, follow_symlinks=False)
        if stat.S_ISREG(status.st_mode) and status.st_size > LOG_ROTATION_BYTES:
            os.rename(name, f"{name}.1", src_dir_fd=logs, dst_dir_fd=logs)
    except OSError:
        pass


def delete_old_log(logs: int, name: str, cutoff: float) -> None:
    """Delete a run log through the descriptor of logs/ when it is a regular file last changed before `cutoff`."""
    try:
        status = os.stat(name, dir_fd=logs, follow_symlinks=False)
        if stat.S_ISREG(status.st_mode) and status.st_mtime < cutoff:
            os.unlink(name, dir_fd=logs)
    except OSError:
        pass


def keep_logs_small(state: Path) -> None:
    """Rename worker.log to `.1` when it passes 1 MiB, and delete run logs not changed in 14 days (R3-13). It acts
    only through the descriptor of an ordinary logs/ and on regular files the loop names (R3-21): when logs/ is a
    link, it does nothing. A rename or deletion that fails is skipped."""
    try:
        logs = os.open(state / "logs", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return
    try:
        rotate_log(logs, "worker.log")
        cutoff = time.time() - RUN_LOG_DAYS * 24 * 3600
        for name in [name for name in os.listdir(logs) if is_own_run_log(name)]:
            delete_old_log(logs, name, cutoff)
    except OSError:
        pass
    finally:
        os.close(logs)


def write_atomically(path: Path, content: str | bytes) -> None:
    """Replace a file's content in one rename, so a concurrent reader sees the old or the new text, never part. The new
    file is private and takes the name; a link or another name of the old file is never written through."""
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "wb" if isinstance(content, bytes) else "w",
                       encoding=None if isinstance(content, bytes) else "utf-8") as handle:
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

    `what` is `review`, `ship`, `cleanup` or `fix`; `started_by` is `timer` or `user`. The lock lasts until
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
    started_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="microseconds")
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
    """Write the holder over what the file holds, in one write. A reader that has no lock never sees the file empty or
    half written: the new line is padded with spaces to the old length, so the file is never shorter than what it held
    and no old text is left behind it, and a reader strips the white space."""
    line = json.dumps(holder)
    old_size = os.fstat(lock.fileno()).st_size
    lock.seek(0)
    lock.write(line + " " * max(0, old_size - len(line) - 1) + "\n")
    lock.flush()


def set_agent_pid(lock, pid: int) -> None:
    """Name the headless agent in the lock file, beside the process that holds the lock."""
    lock.seek(0)
    holder = parse_lock_holder(lock.read()) or {
        "pid": os.getpid(), "what": "review", "started_by": "user",
        "started_at": datetime.now(timezone.utc).isoformat(timespec="microseconds")}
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


def failed_runs_message(state: Path, count: int) -> str:
    return f"{count} loop run(s) failed — see {state}/logs"


def no_push_environment(base: Mapping[str, str]) -> dict[str, str]:
    """Return a copy of base in which git can't push with ambient credentials and gh is unauthenticated.

    Used for the headless agent, the worker's clone, and the repo tests `improve ship` runs. Credential
    variables and any GIT_CONFIG_* pairs in base are removed, NO_PUSH_CONFIG is set through GIT_CONFIG_COUNT, and ssh is
    off (GIT_SSH_COMMAND=/usr/bin/false, absolute so no `false` found on PATH runs): reviews and ship's tests need none.
    This removes ambient credentials for pushing; it is not a sandbox. GH_CONFIG_DIR is a new empty directory that the
    caller removes when the process ends.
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
        GIT_SSH_COMMAND="/usr/bin/false",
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
