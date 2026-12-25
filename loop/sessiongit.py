"""The git side of session selection: which repo a folder is in, and who made which commits (sections 7.2 and 7.4).

Everything here treats a repo as hostile: its configuration can name a program, a transport or a file that never ends,
and its commits, authors and messages come from anyone. So every command goes through `Git.run`, which adds the
loop's hardening and inspection settings, an environment that allows no transport, no lazy fetch and no lock, and a
time limit that kills the whole process group (R2-14). A command that ran the whole limit marks its folder or repo,
which is never asked again in the same run. A session starts no command once its commands have taken the limit in all
(`Share`, R3-2), and what it left unasked is asked again by the next session that needs it. A value from a transcript is
only ever a folder to run in, an absolute path, and shas are compared with what git printed, never passed to it.
Output that holds text from a commit is NUL-separated: a message can imitate any other separator but not a NUL.
"""

import os
import re
import subprocess
import time
from typing import NamedTuple

from loop import common

GIT_ENVIRONMENT = common.BOUNDED_ENVIRONMENT
COMMIT_LIMIT = 1000
# The whole selection, reading transcripts and asking git, gets this long (R3-2).
SELECTION_SECONDS = 600
SUBJECT_CHARACTERS = 100
# One command may print 64 MiB and, on Linux, hold 1 GiB of private memory (R2-21).
OUTPUT_LIMIT, MEMORY_LIMIT = common.OUTPUT_LIMIT, common.MEMORY_LIMIT
# A plugin or skill has one of these at the top of its checkout (R2-8).
MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json", "SKILL.md")
# Only branches, tags and remote branches are searched, so the loop's own refs, stashes, git notes and the copies that
# `git maintenance` prefetches are left out without being named, and no `HEAD` is followed (R2-20). Each `--exclude`
# applies to the `--branches` or `--remotes` after it.
SEARCHED_REFS = ("--exclude=auto-improve/*", "--branches", "--tags", "--exclude=*/auto-improve/*", "--remotes")
# Git reads a smaller `--since=@<seconds>` as something else, often as now (R2-27).
EARLIEST_SINCE = 100000000
# What is kept of one commit is bounded (R2-26): no address of over 1,000 bytes.
MAX_ADDRESS_BYTES = 1000
# A commit the loop made has a trailer line of its own. -G and -i fix the pattern's meaning whatever grep.* says.
LOOP_COMMITS = ("--basic-regexp", "--regexp-ignore-case", "--grep=^Improvement-Loop:", "--grep=^Improvement-Loop-Item:",
                "--invert-grep")
COMMIT_FORMAT = "--format=%H%x00%ae%x00%at%x00%(trailers:key=Co-authored-by,unfold)%x00%s%x00"
FOLLOW_UP_FORMAT = "--format=%H%x00%at%x00"
SHA = re.compile(rb"[0-9a-f]{40}|[0-9a-f]{64}")
# Searched in the bytes of a trailer line, so that a line of any length is never copied or decoded.
CLAUDE_TRAILER = re.compile(rb"\bclaude\b|noreply@anthropic\.com", re.IGNORECASE)


class Slow(Exception):
    """A git command ran out of time and its process group was killed."""


class Short(Exception):
    """The session's time for git was used up before a command could start, so whatever it was to read isn't known to
    hang git."""


class Late(Exception):
    """The selection's time was up before a git command could finish, or start."""


class Share:
    """What is left of one session's time for git, in seconds (R3-2)."""

    def __init__(self, seconds: float):
        self.left = float(seconds)


class Commit(NamedTuple):
    """One commit as git printed it. `claude` says a Co-Authored-By trailer names Claude."""

    sha: str
    email: str
    authored: int
    claude: bool
    subject: str = ""


class History(NamedTuple):
    """The newest 1,000 commits in a repo's window, newest first, and whether there were more. `problem` is why none
    could be read, or ""."""

    commits: list
    more: bool
    problem: str


class Hung(NamedTuple):
    """A folder whose repo ran out of time before it could be identified; `name` is the folder the repo is in. `late`
    says the selection's time was up, not the command's."""

    name: str
    late: bool = False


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
    sha, email, authored, trailers, subject = fields
    claude = False
    for line in trailers.split(b"\n"):
        colon = line.find(b":", 0, 40)
        if colon >= 0 and line[:colon].strip().lower() == b"co-authored-by":
            claude = claude or CLAUDE_TRAILER.search(line, colon + 1) is not None
    address = email.decode("utf-8", "replace") if len(email) <= MAX_ADDRESS_BYTES else ""
    return Commit(sha.lstrip(b"\n").decode("ascii", "replace"), address, whole_number(authored), claude,
                  subject.decode("utf-8", "replace")[:SUBJECT_CHARACTERS])


def parse_history(output: bytes) -> History | None:
    """Parse the commit format, or return None when the output isn't whole records, which a message can't cause."""
    tokens = output.split(b"\0")
    if len(tokens) % 5 != 1 or tokens[-1].strip():
        return None
    records = [tokens[index:index + 5] for index in range(0, len(tokens) - 1, 5)]
    commits = [parse_commit(fields) for fields in records[:COMMIT_LIMIT]]
    if not all(SHA.fullmatch(commit.sha.encode()) for commit in commits):
        return None
    return History(commits, len(records) > COMMIT_LIMIT, "")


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
    asked once per run. After a command ran the whole of its time, `problem` says so and every answer is empty. A
    question the session's time didn't reach leaves `unreached` set for that answer, which isn't kept: the next session
    that needs it asks again. `configured` says the repo is a configured one, whose commands count towards no session.
    """

    def __init__(self, git: "Git", top: str, common_dir: str):
        self.git, self.top = git, top
        # The folder of the main checkout names the repo for the user.
        self.name = os.path.basename(os.path.dirname(common_dir)) if os.path.basename(common_dir) == ".git" \
            else os.path.basename(top)
        self.since, self.configured = None, False
        self.problem, self.late, self.unreached = "", False, ""
        self.email, self.email_read, self.email_problem = None, False, ""
        self.history_read, self.changes_unreadable, self.changes_problem = None, False, ""

    def ask(self, *arguments: str, accepted: tuple = (0,)) -> bytes | None:
        """Run a command in the repo's checkout and return its output, or None when it failed, ran out of time or
        printed too much. An exit status in `accepted` is an answer."""
        self.unreached = ""
        if self.problem:
            return None
        try:
            return self.git.run(self.top, *arguments, accepted=accepted, counted=not self.configured)
        except Slow:
            self.problem = f"git didn't answer in {self.git.seconds} seconds"
            return None
        except Short:
            self.unreached = f"git didn't answer in {self.git.seconds} seconds"
            return None
        except Late:
            self.problem, self.late = "the selection ran out of time", True
            return None

    def user_email(self) -> str | None:
        """Return `git config user.email`, or None when it is unset, empty or over MAX_ADDRESS_BYTES: no author address
        is then the user's (R2-26)."""
        if not self.email_read:
            output = self.ask("config", "--get", "user.email", accepted=(0, 1))  # 1: the setting doesn't exist
            self.email_problem = "" if output is not None else (
                self.problem or self.unreached or "git couldn't read user.email")
            small = output is not None and len(output) <= MAX_ADDRESS_BYTES + 1  # With the newline.
            self.email = output.decode("utf-8", "replace").removesuffix("\n") if output and small else None
            self.email_read = not self.unreached
        return self.email or None

    def log_arguments(self, *format_and_more: str) -> list:
        return [*common.inspection_arguments("log", *SEARCHED_REFS,
                                             f"--since=@{max(int(self.since or 0), EARLIEST_SINCE)}",
                                             f"--max-count={COMMIT_LIMIT + 1}", *LOOP_COMMITS, *format_and_more)]

    def history(self) -> History:
        """Return the commits since `since`, once. The newest 1,000 are read, whatever their authors' dates say. An
        answer the session's time didn't reach is returned and not kept."""
        if self.history_read is None:
            output = self.ask(*self.log_arguments(COMMIT_FORMAT))
            parsed = parse_history(output) if output is not None else None
            problem = self.problem or self.unreached or ("" if parsed else "git couldn't read its commits")
            history = parsed or History([], False, problem)
            if self.unreached:
                return history
            self.history_read = history
        return self.history_read

    def changed_files(self) -> dict:
        """Return {sha: (authored time, paths)} for the same commits, or {} when git can't tell, as in a partial clone
        that lacks the trees: a missing object is never fetched. The answer is not kept, since a repo's lists add up
        across repos (R2-26): each session that needs one asks again. A repo whose list couldn't be read is not asked
        again, and `changes_problem` says why; one the session's time didn't reach is asked again by the next
        session."""
        if self.changes_unreadable:
            return {}
        self.changes_problem = ""
        output = self.ask(*self.log_arguments("--raw", "-z", "--no-renames", FOLLOW_UP_FORMAT))
        parsed = parse_changes(output) if output is not None else None
        if parsed is None:
            self.changes_problem = self.problem or self.unreached or "git couldn't read the files its commits changed"
            self.changes_unreadable = not self.unreached
            return {}
        return parsed


class Git:
    """Runs git for the selector and knows the repos it found. One instance serves one run. Its commands use up `share`,
    which the selector replaces for each session and each configured repo (R3-2)."""

    def __init__(self, seconds: int, deadline: float):
        self.seconds, self.deadline = seconds, deadline
        self.share = Share(seconds)
        self.tops = {}  # folder -> the nearest folder holding `.git`, or None
        self.found = {}  # top -> Repo, Hung, Failed or None
        self.repos = {}  # (device, inode) of the common git directory -> Repo

    def run(self, top: str, *arguments: str, accepted: tuple = (0,), counted: bool = True) -> bytes | None:
        """Return a command's output, or None when it failed, exited with a status not in `accepted`, or printed more
        than OUTPUT_LIMIT. It gets the whole limit, or what is left of the selection's time. Raises Slow when it ran the
        limit out, Late when the selection's time was up, and Short when it is `counted` and the session's commands
        have taken the limit already."""
        share, remaining = self.share if counted else None, self.deadline - time.monotonic()
        if remaining <= 0:
            raise Late()
        if share and share.left <= 0:
            raise Short()
        started = time.monotonic()
        try:
            result = common.git_within(top, *arguments, seconds=min(self.seconds, remaining), env=GIT_ENVIRONMENT,
                                       text=False, max_output=OUTPUT_LIMIT, memory=MEMORY_LIMIT,
                                       drop=common.LOCATING_VARIABLES)
        except subprocess.TimeoutExpired:
            raise (Late() if remaining < self.seconds else Slow()) from None
        except common.OutputTooLarge:
            return None
        finally:
            if share:
                share.left = max(share.left - (time.monotonic() - started), 0)
        return result.stdout if result.returncode in accepted else None

    def top_of(self, folder: str) -> str | None:
        """Return the nearest folder, the given one included, that holds a `.git`, or None when the folder is gone or in
        no checkout. Git is not asked: a repo whose configuration hangs it must be recognised without it. Links in the
        folder are resolved first, so the repo is the one the folder is really in (R2-29). Only a folder that the system
        accepts is resolved: it stops at 40 links, and `os.path.realpath` doesn't."""
        if folder not in self.tops:
            self.tops[folder] = next(
                (each for each in with_parents(os.path.realpath(folder))
                 if os.path.lexists(os.path.join(each, ".git"))), None
            ) if os.path.isdir(folder) else None
        return self.tops[folder]

    def repo_at(self, folder: str) -> "Repo | Hung | Failed | None":
        """Return the repo a folder is in, Hung when asking git ran out of time, Failed when git couldn't say, or None
        for a folder in no repo."""
        top = self.top_of(folder)
        if top is None:
            return None
        if top not in self.found:
            try:
                self.found[top] = self.identify(top)
            except Short:
                return Hung(os.path.basename(top))  # Not kept: the next session that needs the folder asks again.
        return self.found[top]

    def identify(self, top: str) -> "Repo | Hung | Failed | None":
        try:
            output = self.run(top, "rev-parse", "--git-common-dir")
        except Slow:
            return Hung(os.path.basename(top))
        except Late:
            return Hung(os.path.basename(top), late=True)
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
