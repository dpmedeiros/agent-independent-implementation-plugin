"""The git side of session selection: which repo a folder is in, and who made which commits (sections 7.2 and 7.4).

Everything here treats a repo as hostile: its configuration can name a program, a transport or a file that never ends,
and its commits, authors and messages come from anyone. So every command goes through `Git.run`, which adds the
loop's hardening and inspection settings, an environment that allows no transport, no lazy fetch and no lock, and a
time limit that kills the whole process group (R2-14). A repo whose command ran out of time is never asked again in
the same run. A value from a transcript is only ever a folder to run in, an absolute path, and shas are compared with
what git printed, never passed to it. Output that holds text from a commit is NUL-separated: a message can imitate
any other separator but not a NUL.
"""

import os
import re
import subprocess
from typing import NamedTuple

from loop import common

GIT_ENVIRONMENT = {
    "GIT_ALLOW_PROTOCOL": "none", "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
}
COMMIT_LIMIT = 1000
MIB = 1024 * 1024
# One command may print 64 MiB and, on Linux, hold 1 GiB of private memory (R2-21).
OUTPUT_LIMIT, MEMORY_LIMIT = 64 * MIB, 1024 * MIB
# Variables that locate a repo, from `git rev-parse --local-env-vars`. Git sets them for its hooks, and an inherited
# one would make every folder the same repo (R2-24).
LOCATING_VARIABLES = (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_IMPLICIT_WORK_TREE", "GIT_PREFIX", "GIT_GRAFT_FILE", "GIT_SHALLOW_FILE",
    "GIT_REPLACE_REF_BASE",
)
# A plugin or skill has one of these at the top of its checkout (R2-8).
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json", "SKILL.md")
# `--exclude` applies to the `--glob` after it. The loop's own refs, stashes and git notes are never the user's work.
EXCLUDED_REFS = ("--exclude=refs/improvement-loop/*", "--exclude=refs/heads/auto-improve/*",
                 "--exclude=refs/remotes/*/auto-improve/*", "--exclude=refs/stash", "--exclude=refs/notes/*")
# A commit the loop made has a trailer line of its own. -G and -i fix the pattern's meaning whatever grep.* says.
LOOP_COMMITS = ("--basic-regexp", "--regexp-ignore-case", "--grep=^Improvement-Loop:", "--grep=^Improvement-Loop-Item:",
                "--invert-grep")
COMMIT_FORMAT = ("--format=%H%x00%ae%x00%at%x00%ct%x00"
                 "%(trailers:key=Co-authored-by,key=Claude-Session,unfold)%x00")
FOLLOW_UP_FORMAT = "--format=%H%x00%at%x00"
SHA = re.compile(rb"[0-9a-f]{40}|[0-9a-f]{64}")
CLAUDE_NAME = re.compile(r"\bclaude\b", re.IGNORECASE)
CLAUDE_ADDRESS = "noreply@anthropic.com"


class Slow(Exception):
    """A git command ran out of time and its process group was killed."""


class Commit(NamedTuple):
    """One commit as git printed it. `claude` says a Co-Authored-By trailer names Claude; `sessions` are the
    Claude-Session trailers' values, lower case."""

    sha: str
    email: str
    authored: int
    committed: int
    claude: bool
    sessions: tuple


class History(NamedTuple):
    """The newest 1,000 commits in a repo's window, newest first, whether there were more, and the committer time of
    the oldest one read. `problem` is why none could be read, or ""."""

    commits: list
    more: bool
    oldest: int
    problem: str


class Hung(NamedTuple):
    """A folder whose repo ran out of time before it could be identified; `name` is the folder the repo is in."""

    name: str


class Failed(NamedTuple):
    """A folder whose repo git failed to identify, or stopped for printing or holding too much; `name` is the folder
    the repo is in."""

    name: str


def whole_number(text: bytes) -> int:
    """Return git's date text as an integer, or -1 when it isn't one (a date git couldn't read prints as nothing)."""
    try:
        return int(text)
    except ValueError:
        return -1


def parse_commit(fields: list) -> Commit:
    sha, email, authored, committed, trailers = fields
    claude, sessions = False, []
    for line in trailers.decode("utf-8", "replace").split("\n"):
        key, _, value = line.partition(":")
        if key.strip().lower() == "co-authored-by":
            claude = claude or CLAUDE_NAME.search(value) is not None or CLAUDE_ADDRESS in value.lower()
        elif key.strip().lower() == "claude-session":
            sessions.append(value.strip().lower())
    return Commit(sha.lstrip(b"\n").decode("ascii", "replace"), email.decode("utf-8", "replace"),
                  whole_number(authored), whole_number(committed), claude, tuple(sessions))


def parse_history(output: bytes) -> History | None:
    """Parse the commit format, or return None when the output isn't whole records, which a message can't cause."""
    tokens = output.split(b"\0")
    if len(tokens) % 5 != 1 or tokens[-1].strip():
        return None
    records = [tokens[index:index + 5] for index in range(0, len(tokens) - 1, 5)]
    commits = [parse_commit(fields) for fields in records[:COMMIT_LIMIT]]
    if not all(SHA.fullmatch(commit.sha.encode()) for commit in commits):
        return None
    return History(commits, len(records) > COMMIT_LIMIT, commits[-1].committed if commits else 0, "")


def parse_changes(output: bytes) -> dict | None:
    """Parse `log --raw -z --no-renames` into {sha: (authored time, set of paths)}, or None when it doesn't read so.
    After a commit's three header tokens come its changes, each a `:` token and one path. Paths are told from headers
    by position, never by their text."""
    tokens, changes, index = output.split(b"\0"), {}, 0
    while index + 2 < len(tokens):
        sha, authored = tokens[index].lstrip(b"\n"), whole_number(tokens[index + 1])
        if not SHA.fullmatch(sha) or tokens[index + 2] != b"":
            return None
        paths, index = set(), index + 3
        while index + 1 < len(tokens) and tokens[index].lstrip(b"\n").startswith(b":"):
            paths.add(tokens[index + 1])
            index += 2
        changes[sha.decode("ascii")] = (authored, paths)
    return changes


class Repo:
    """A git repository, known by its common git directory, so that linked worktrees of one repo are one repo (R2-9).

    `since` is the earliest window start of the sessions that used it, set before the first question. Each question is
    asked once per run. After a command ran out of time, `problem` says so and every answer is empty.
    """

    def __init__(self, git: "Git", top: str, common_dir: str):
        self.git, self.top = git, top
        # The folder of the main checkout names the repo for the user.
        self.name = os.path.basename(os.path.dirname(common_dir)) if os.path.basename(common_dir) == ".git" \
            else os.path.basename(top)
        self.since = None
        self.problem = ""
        self.email, self.email_read, self.email_problem = None, False, ""
        self.history_read, self.changes, self.changes_problem = None, None, ""

    def ask(self, *arguments: str, accepted: tuple = (0,)) -> bytes | None:
        """Run a command in the repo's checkout and return its output, or None when it failed, ran out of time or
        printed too much. An exit status in `accepted` is an answer."""
        if self.problem:
            return None
        try:
            return self.git.run(self.top, *arguments, accepted=accepted)
        except Slow:
            self.problem = f"git didn't answer in {self.git.seconds} seconds"
            return None

    def user_email(self) -> str | None:
        """Return `git config user.email`, or None when it is unset or empty: no author address is then the user's."""
        if not self.email_read:
            output = self.ask("config", "--get", "user.email", accepted=(0, 1))  # 1: the setting doesn't exist
            if output is None:
                self.email_problem = self.problem or "git couldn't read user.email"
            self.email = output.decode("utf-8", "replace").removesuffix("\n") if output else None
            self.email_read = True
        return self.email or None

    def log_arguments(self, *format_and_more: str) -> list:
        return [*common.inspection_arguments("log", *EXCLUDED_REFS, "--glob=refs/*", f"--since=@{max(int(self.since or 0), 1)}",
                                             f"--max-count={COMMIT_LIMIT + 1}", *LOOP_COMMITS, *format_and_more)]

    def history(self) -> History:
        """Return the commits since `since`, once. The newest 1,000 are read, whatever their authors' dates say."""
        if self.history_read is None:
            output = self.ask(*self.log_arguments(COMMIT_FORMAT))
            parsed = parse_history(output) if output is not None else None
            problem = self.problem or ("" if parsed else "git couldn't read its commits")
            self.history_read = parsed or History([], False, 0, problem)
        return self.history_read

    def changed_files(self) -> dict:
        """Return {sha: (authored time, paths)} for the same commits, or {} when git can't tell, as in a partial clone
        that lacks the trees: a missing object is never fetched."""
        if self.changes is None:
            output = self.ask(*self.log_arguments("--raw", "-z", "--no-renames", FOLLOW_UP_FORMAT))
            parsed = parse_changes(output) if output is not None else None
            if parsed is None:
                self.changes_problem = self.problem or "git couldn't read the files its commits changed"
            self.changes = parsed or {}
        return self.changes


class Git:
    """Runs git for the selector and knows the repos it found. One instance serves one run."""

    def __init__(self, seconds: int):
        self.seconds = seconds
        self.tops = {}  # folder -> the nearest folder holding `.git`, or None
        self.found = {}  # top -> Repo, Hung, Failed or None
        self.repos = {}  # (device, inode) of the common git directory -> Repo

    def run(self, top: str, *arguments: str, accepted: tuple = (0,)) -> bytes | None:
        """Return a command's output, or None when it failed, exited with a status not in `accepted`, or printed more
        than OUTPUT_LIMIT. Raises Slow when it ran out of time."""
        try:
            result = common.git_within(top, *arguments, seconds=self.seconds, env=GIT_ENVIRONMENT, text=False,
                                       max_output=OUTPUT_LIMIT, memory=MEMORY_LIMIT, drop=LOCATING_VARIABLES)
        except subprocess.TimeoutExpired:
            raise Slow() from None
        except common.OutputTooLarge:
            return None
        return result.stdout if result.returncode in accepted else None

    def top_of(self, folder: str) -> str | None:
        """Return the nearest folder, the given one included, that holds a `.git`, or None when the folder is gone or in
        no checkout. Git is not asked: a repo whose configuration hangs it must be recognised without it."""
        if folder not in self.tops:
            path = os.path.normpath(folder)
            self.tops[folder] = next(
                (each for each in with_parents(path) if os.path.lexists(os.path.join(each, ".git"))), None
            ) if os.path.isdir(path) else None
        return self.tops[folder]

    def repo_at(self, folder: str) -> "Repo | Hung | Failed | None":
        """Return the repo a folder is in, Hung when asking git ran out of time, Failed when git couldn't say, or None
        for a folder in no repo."""
        top = self.top_of(folder)
        if top is None:
            return None
        if top not in self.found:
            self.found[top] = self.identify(top)
        return self.found[top]

    def identify(self, top: str) -> "Repo | Hung | Failed | None":
        try:
            output = self.run(top, "rev-parse", "--git-common-dir")
        except Slow:
            return Hung(os.path.basename(top))
        if output is None:
            return Failed(os.path.basename(top))
        if not output:
            return None
        common_dir = os.path.join(top, os.fsdecode(output.removesuffix(b"\n")))
        try:
            status = os.stat(common_dir)
        except OSError:
            return None
        key = (status.st_dev, status.st_ino)
        if key not in self.repos:
            self.repos[key] = Repo(self, top, common_dir)
        return self.repos[key]


def with_parents(path: str):
    """Yield a path and each of its parents, ending with the root."""
    while True:
        yield path
        parent = os.path.dirname(path)
        if parent == path:
            return
        path = parent
