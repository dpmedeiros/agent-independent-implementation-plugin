"""Black-box tests of `improve review --dry-run` when the transcripts, repos and saved files it reads are hostile.

They follow "Threat model for Release 2" in docs/design/improvement-loop-redesign.md; R2-n names a choice in the section
before it. Each run holds a healthy control session that must still be listed as `would review`, so listing nothing
never passes, and `dry_run` checks after every run that nothing in the sandbox changed but scan.json, that no program a
configuration names was started, and that the output has only the lines the design allows.

Every payload is harmless: a "hostile program" only creates a marker file inside the test's sandbox. Where a test relies
on such a program, it also runs git without the loop's guards afterwards, to show that the program would have started.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import pty
import re
import resource
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

from loop_sandbox import (  # noqa: E402
    PLUGIN_ROOT, REAL_GIT, install_stub_git, read_json_lines, write_executable,
)
from session_fixtures import Transcript, set_mtime, transcript_time, typed_command  # noqa: E402
from test_loop_acceptance import IMPROVE, LoopCommandTestCase  # noqa: E402

USER = "tester@example.com"
OTHER = "mallory@example.com"
CONTROL_ID = "c0a7201d-0000-4000-8000-00000000000a"
MODEL_TRAILER = b"\n\nCo-Authored-By: Claude <noreply@anthropic.com>\n"
MIB = 1024 * 1024
RUN_SECONDS = 30
# Too little to hold a 256 MiB line or file, whatever else the process maps.
SMALL_MEMORY = 256 * MIB
# R2-21 lets one git command use 1 GiB. A run and all its children together stay below TOTAL_MEMORY only when the
# command itself stops git there. PROCESS_MEMORY is a second safeguard for the computer, far above both.
TOTAL_MEMORY = 1536 * MIB
PROCESS_MEMORY = 3072 * MIB
HOUR = timedelta(hours=1)
WOULD_REVIEW = "would review"
FOLLOW_UP = "would review: follow-up"
NO_COMMITS = "skipped: no commits by you or the model since it started"
NO_REPO = "skipped: no git repo found in its folders"
NOT_CONFIGURED = "skipped: no configured repo involved"
# A session id no test uses. A line that starts with it was written by a hostile value.
FORGED_ID = "f0f0f0f0"
FORGED_ROW = f"\n{FORGED_ID}  control  2026-12-23 13:05  would review\n"
# ESC, CR, BEL, DEL, a C1 control, a right-to-left override and isolate, zero-width space and joiner, a byte order mark
# and a tag character.
UNSAFE = "\x1b[31m\r\x07\x7f\x9b\u202e\u2066\u200b\u200d\ufeff\U000e0041"

VERDICT = (r"would review(?:: follow-up)?(?: \(active in the last two hours\))?"
           r"|skipped: (?:last active before the loop was installed|its last two reviews failed or were stopped"
           r"|nothing new since its review|no git repo found in its folders"
           r"|no commits by you or the model since it started|no configured repo involved)")
ROW = re.compile(rf"(\S+)  (?:(.*)  )?\d{{4}}-\d\d-\d\d \d\d:\d\d  ({VERDICT})")
DETAIL = re.compile(r"    (?:.+: \d+ by the model, \d+ by you, \d+ by others"
                    r"|post-mortem: lines? [\d, ]+"
                    r"|left out: lines? [\d, -]+ \(discussion of an item\)|note: .+)")
COUNT = re.compile(r"\d+ (?:sessions? idle|of the loop's own) .+ listed\.")
UNREADABLE_HEADING = "Can't read:"
FIXED_LINES = ("", "Dry run: nothing is reviewed. Run improve review to review these now.", UNREADABLE_HEADING,
               "Automatic reviews need the timer: run improve timer on.")


@dataclass
class Commit:
    """One commit for `make_repo`. `at` is when it was authored; it was committed then too unless `committed` is set."""

    at: datetime
    email: str = USER
    name: bytes = b"Loop Tester"
    message: bytes = b"Change the data\n"
    files: dict = field(default_factory=dict)
    committed: datetime | None = None
    encoding: bytes | None = None

    def stream(self):
        stamps = [int(moment.timestamp()) for moment in (self.at, self.committed or self.at)]
        people = [b"%s %s <%s> %d +0000\n" % (role, self.name, self.email.encode(), stamp)
                  for role, stamp in zip((b"author", b"committer"), stamps)]
        encoding = b"encoding %s\n" % self.encoding if self.encoding else b""
        files = b"".join(b"M 100644 inline %s\n%s" % (path.encode(), data_block(content))
                         for path, content in self.files.items())
        return b"commit refs/heads/main\n" + b"".join(people) + encoding + data_block(self.message) + files


def data_block(content):
    return b"data %d\n%s\n" % (len(content), content)


@dataclass
class Listing:
    """What one dry run printed: rows are {short id: (name, verdict, detail lines)}, unreadable the lines below
    `Can't read:`."""

    stdout: str
    stderr: str
    seconds: float
    rows: dict
    unreadable: list


def tree_state(root, skip=()):
    """Return {path: identity} for everything under root. A directory's modification time shows even a file that was
    created and removed again, such as .git/index.lock."""
    found = {}
    for folder, folders, files in os.walk(os.fsencode(root)):
        for name in (b".", *folders, *files):
            path = os.path.normpath(os.path.join(folder, name))
            if os.fsdecode(path) not in skip:
                found[path] = entry_state(path)
    return found


def entry_state(path):
    try:
        status = os.lstat(path)
    except PermissionError:  # Its folder can be listed but not entered.
        return None
    content = None
    if stat.S_ISREG(status.st_mode) and status.st_size < MIB and os.access(path, os.R_OK):
        with open(path, "rb") as handle:
            content = handle.read()
    return stat.filemode(status.st_mode), status.st_ino, status.st_size, status.st_mtime_ns, content


def processes_using(root):
    """Return the ids of the processes whose environment names the sandbox, which every process a run started inherits.
    Where there is no /proc, the command line has to name it."""
    needle = os.fsencode(root)
    if not os.path.isdir("/proc/self"):
        listing = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, timeout=10, check=True).stdout
        return [int(line.split()[0]) for line in listing.splitlines() if needle in line]
    return [int(entry) for entry in os.listdir("/proc") if entry.isdigit() and needle in environment_of(entry)]


def environment_of(pid):
    try:
        return Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return b""


def kill_all(pids):
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def limit_memory(size):
    def apply():
        resource.setrlimit(resource.RLIMIT_AS, (size, size))
    return apply


def process_tree(pid):
    """Return a process and all its descendants, from Linux's /proc. One that ends meanwhile is left out."""
    found, pending = [], [pid]
    while pending:
        parent = pending.pop()
        found.append(parent)
        for children in Path(f"/proc/{parent}/task").glob("*/children"):
            pending += [int(child) for child in read_or_empty(children).split()]
    return found


def read_or_empty(path):
    try:
        return path.read_text()
    except OSError:
        return ""


def memory_of(pids):
    """Return how many bytes the processes hold together, in memory or in swap. What two of them share counts twice, so
    a process that was just forked briefly adds its parent's size."""
    sizes = [re.findall(r"^Vm(?:RSS|Swap):\s+(\d+) kB$", read_or_empty(Path(f"/proc/{pid}/status")), re.MULTILINE)
             for pid in pids]
    return 1024 * sum(int(size) for each in sizes for size in each)


class MemoryWatch:
    """Kills a process and all its descendants once they hold more than `limit` bytes together. `peak` is the most it
    saw. The kernel announces no such event to an ordinary user, so this looks every 5 ms until it is closed."""

    def __init__(self, pid, limit):
        self.pid, self.limit, self.peak = pid, limit, 0
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def watch(self):
        while not self.done.wait(0.005) and not self.exceeded():
            pids = process_tree(self.pid)
            self.peak = max(self.peak, memory_of(pids))
            if self.exceeded():
                kill_all(pids)

    def exceeded(self):
        return self.peak > self.limit

    def close(self):
        self.done.set()
        self.thread.join(timeout=10)


class HostileSessionsTestCase(LoopCommandTestCase):
    """A sandbox with one configured plugin repo, `control`, and one healthy session that made a commit in it."""

    # Set to a number of bytes, it is the most a run and all its children may hold together.
    total_memory = None

    def setUp(self):
        super().setUp()
        self.now = datetime.now(timezone.utc)
        self.root = self.sandbox.root
        self.state = self.sandbox.state
        self.claude = self.root / "claude"
        self.src = self.root / "src"
        self.markers = self.root / "markers"
        self.programs = self.root / "programs"
        for folder in (self.src, self.markers, self.programs):
            folder.mkdir()
        self.state.mkdir(mode=0o700)
        self.use_claude_directory(self.claude)
        self.short_ids = set()
        self.addCleanup(self.kill_leftovers)
        shutil.copy(self.program("claude"), self.sandbox.bin / "claude")

        self.control_repo = self.make_repo("control", [
            Commit(self.ago(4), files={"plugin.json": b'{"name": "control", "version": "1.0.0"}\n'})], checkout=True)
        self.git(self.control_repo, "config", "user.email", USER)
        # A configured repo is configured work only with an origin and its default branch.
        self.git(self.control_repo, "remote", "add", "origin", str(self.sandbox.root / "origins" / "control.git"))
        self.git(self.control_repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.configure(self.control_repo)
        self.control = self.session(self.control_repo, session_id=CONTROL_ID)

    # Building the world

    def ago(self, hours):
        return self.now - hours * HOUR

    def configure(self, *repos):
        """Write config.toml as Release 1 leaves it."""
        lines = [f"installed_at = {json.dumps((self.now - timedelta(days=30)).isoformat(timespec='seconds'))}",
                 f"repos = {json.dumps([str(repo) for repo in repos])}"]
        for repo in repos:
            lines += [f"[repo.{json.dumps(str(repo))}]", f"key = {json.dumps(repo.name)}", 'ship = "prepare"']
        (self.state / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def use_claude_directory(self, directory):
        """Record where sessions are, as install.py does; the environment no longer decides it (R3-1)."""
        (self.state / "claude_dir").write_text(f"{directory}\n", encoding="utf-8")

    def git_environment(self):
        """The sandbox's environment without its ssh command, which would win over any core.sshCommand."""
        environment = self.sandbox.env(CLAUDE_CONFIG_DIR=str(self.claude))
        for name in ("GIT_SSH_COMMAND", "GIT_SSH_VARIANT"):
            environment.pop(name)
        return environment

    def git(self, cwd, *arguments, stdin=b"", check=True):
        """Run git with no guard of any kind, and return its output."""
        result = subprocess.run([REAL_GIT, *arguments], cwd=cwd, env=self.git_environment(), input=stdin,
                                capture_output=True, timeout=RUN_SECONDS, check=False)
        if check and result.returncode != 0:
            raise RuntimeError(f"git {arguments} failed: {result.stderr!r}")
        return result.stdout

    def make_repo(self, name, commits, config="", checkout=False):
        repo = self.src / name
        repo.mkdir(parents=True)
        self.git(repo, "init", "-q", "-b", "main")
        if commits:
            self.git(repo, "fast-import", "--quiet", "--force", stdin=b"".join(each.stream() for each in commits))
        if checkout:
            self.git(repo, "reset", "-q", "--hard")
        self.add_config(repo, config)
        return repo

    def add_config(self, repo, text):
        with open(repo / ".git" / "config", "a", encoding="utf-8") as handle:
            handle.write(text)

    def raw_commit(self, repo, author=None, message=b"Change the data\n", signature=None):
        """Commit HEAD's tree on main with a header git's own commands would not write, and return its id."""
        head = self.git(repo, "rev-parse", "HEAD").strip()
        tree = self.git(repo, "rev-parse", "HEAD^{tree}").strip()
        good = b"Loop Tester <%s> %d +0000" % (USER.encode(), int(self.ago(1).timestamp()))
        lines = [b"tree " + tree, b"parent " + head]
        if author != b"":
            lines.append(b"author " + (author or good))
        lines.append(b"committer " + good)
        if signature:
            lines += [b"gpgsig -----BEGIN %s-----" % signature, b" ", b" YWJjZA==", b" -----END %s-----" % signature]
        sha = self.git(repo, "hash-object", "-t", "commit", "-w", "--literally", "--stdin",
                       stdin=b"\n".join(lines) + b"\n\n" + message).strip()
        self.git(repo, "update-ref", "refs/heads/main", sha.decode())
        return sha.decode()

    def program(self, name, body="exit 0"):
        """Write a program that creates the marker <name> when it runs."""
        path = self.programs / name
        write_executable(path, f"#!/bin/sh\n: > {shlex.quote(str(self.markers / name))}\n{body}\n")
        return path

    def session(self, cwd, fill=None, start=5, last=3, session_id=None, project="-home-user-src-api"):
        """Write a session that worked in `cwd` from `start` to `last` hours ago. `fill(transcript)` adds lines after
        the first."""
        transcript = Transcript(self.claude, session_id, project)
        transcript.user("Please change the data.", self.ago(start), cwd)
        if fill:
            fill(transcript)
        transcript.assistant("Done.", self.ago(last), cwd)
        transcript.write(self.ago(last))
        self.short_ids.add(transcript.short_id)
        return transcript

    def reviewed_session(self, cwd):
        """Write a session that was reviewed after its last line."""
        transcript = self.session(cwd)
        self.add_note({"session": transcript.session_id, "verdict": "clean", "run": "review",
                       "run_started": self.ago(2.5).isoformat(), "at": self.ago(2.4).isoformat()})
        return transcript

    def add_note(self, note):
        line = note if isinstance(note, bytes) else json.dumps(note).encode()
        with open(self.state / "notes.jsonl", "ab") as handle:
            handle.write(line + b"\n")

    # Running it

    def dry_run(self, seconds=RUN_SECONDS, memory=None, volatile=(), **env):
        """Run the dry run, check everything that must hold after any run and that the control is listed as it should
        be, and return the Listing."""
        listing = self.sound_run(seconds, memory, volatile, **env)
        self.assertVerdict(listing, self.control, WOULD_REVIEW)
        self.assertIn("    control: 0 by the model, 1 by you, 0 by others", listing.rows[self.control.short_id][2])
        return listing

    def sound_run(self, seconds=RUN_SECONDS, memory=None, volatile=(), **env):
        """Do what `dry_run` does without expecting anything of the control, for a test that configures other repos."""
        result, elapsed = self.checked_run(seconds, memory, volatile, env)
        stdout, stderr = result.stdout.decode("utf-8"), result.stderr.decode("utf-8")
        self.assertEqual(result.returncode, 0, f"stdout:\n{stdout}\nstderr:\n{stderr}")
        self.assertNotIn("Traceback", stderr)
        self.assertPrintable(stdout)
        self.assertPrintable(stderr)
        rows, unreadable = self.parsed(stdout)
        return Listing(stdout, stderr, elapsed, rows, unreadable)

    def checked_run(self, seconds, memory, volatile, env):
        skip = {str(self.state), str(self.state / "scan.json"), *(str(path) for path in volatile)}
        before = tree_state(self.root, skip)
        started = time.monotonic()
        result = self.bounded_run(seconds, memory, env)
        elapsed = time.monotonic() - started
        self.assertEqual(self.remaining_processes(), [], "a process outlived the run")
        self.assertEqual(sorted(path.name for path in self.markers.iterdir()), [], "a configured program was run")
        after = tree_state(self.root, skip)
        self.assertEqual({path for path in before.keys() | after.keys() if before.get(path) != after.get(path)}, set(),
                         "the run changed something besides scan.json")
        return result, elapsed

    def bounded_run(self, seconds, memory, env):
        environment = {**self.git_environment(), **env}
        process = subprocess.Popen(
            [sys.executable, str(PLUGIN_ROOT / IMPROVE), "review", "--dry-run"], cwd=self.root,
            env={name: value for name, value in environment.items() if value is not None},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            preexec_fn=limit_memory(memory) if memory else None,
        )
        watch = MemoryWatch(process.pid, self.total_memory) if self.total_memory else None
        try:
            stdout, stderr = process.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            self.kill_leftovers()
            process.communicate(timeout=10)
            self.fail(f"the dry run was still running after {seconds} seconds")
        finally:
            if watch:
                watch.close()
        if watch and watch.exceeded():
            self.kill_leftovers()
            self.fail(f"the run and its children held {watch.peak // MIB} MiB together and were killed by the test")
        return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)

    def remaining_processes(self):
        """Return the run's processes that are still there. One that was just killed can take a moment to go, and
        nothing reports the end of a process this one didn't start, so this asks again for up to two seconds."""
        deadline = time.monotonic() + 2
        while (found := processes_using(self.root)) and time.monotonic() < deadline:
            time.sleep(0.02)
        return found

    def kill_leftovers(self):
        kill_all(processes_using(self.root))

    def parsed(self, stdout):
        """Return the rows and the lines below `Can't read:`, and fail on any line the design doesn't have."""
        listed, _, tail = stdout.partition(f"\n{UNREADABLE_HEADING}\n")
        rows, current = {}, None
        for line in listed.split("\n"):
            row = ROW.fullmatch(line)
            if row:
                current = row.group(1)
                self.assertIn(current, self.short_ids, f"a row for no known session: {line!r}")
                self.assertNotIn(current, rows, f"a session is listed twice: {line!r}")
                rows[current] = (row.group(2) or "", row.group(3), [])
            elif DETAIL.fullmatch(line):
                rows[current][2].append(line)
            else:
                self.assertAllowed(line)
        unreadable = tail.split("\n\n")[0].splitlines()
        for line in tail.split("\n")[len(unreadable):]:
            self.assertAllowed(line)
        return rows, unreadable

    def assertAllowed(self, line):
        self.assertTrue(line in FIXED_LINES or COUNT.fullmatch(line), f"not a line of the design's output: {line!r}")

    def assertPrintable(self, text):
        """No control, bidirectional, zero-width or otherwise invisible character, and no lone surrogate."""
        unsafe = re.compile("[\x00-\x09\x0b-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff"
                            "\ud800-\udfff\U000e0000-\U000e0fff]")
        self.assertEqual(sorted({hex(ord(match)) for match in unsafe.findall(text)}), [], text.encode("unicode_escape"))

    # What a listing says about one session

    def assertVerdict(self, listing, transcript, verdict):
        self.assertIn(transcript.short_id, listing.rows, listing.stdout + listing.stderr)
        self.assertEqual(listing.rows[transcript.short_id][1], verdict, listing.stdout)

    def assertAllReviewed(self, listing, transcripts):
        """`transcripts` is {case: transcript}."""
        for case, transcript in transcripts.items():
            with self.subTest(case=case):
                self.assertVerdict(listing, transcript, WOULD_REVIEW)

    def assertListed(self, listing, transcripts):
        """Each session is a row or an unreadable one, whatever its verdict."""
        for case, transcript in transcripts.items():
            with self.subTest(case=case):
                unreadable = [line for line in listing.unreadable if line.startswith(transcript.short_id + "  ")]
                self.assertEqual(len(unreadable) + (transcript.short_id in listing.rows), 1, listing.stdout)

    def assertUnreadable(self, listing, transcript, reason):
        self.assertIn(f"{transcript.short_id}  {reason}", listing.unreadable, listing.stdout)

    def counts(self, listing, transcript):
        """Return (by the model, by you, by others) summed over the session's repos."""
        found = [re.findall(r"(\d+) by", line) for line in listing.rows[transcript.short_id][2] if " by you, " in line]
        return tuple(sum(int(numbers[index]) for numbers in found) for index in range(3))

    def notes_of(self, listing, transcript):
        return [line for line in listing.rows[transcript.short_id][2] if line.startswith("    note: ")]

    def lines_after(self, listing, transcript, label):
        """Return the line numbers of a detail line such as `post-mortem: lines 210, 455`."""
        return [number for line in listing.rows[transcript.short_id][2] if line.startswith(f"    {label}: ")
                for number in re.findall(r"\d+(?:-\d+)?", line)]


@dataclass
class HostileSetting:
    """A git setting that names a program, and an ordinary git command that then runs it."""

    config: str
    command: tuple
    signature: bytes | None = None
    on_terminal: bool = False


class RepoProgramTests(HostileSessionsTestCase):
    """Reading a session never runs a program a repo's configuration names, and never opens a transport."""

    def changed_repo(self, name, signature=None):
        """A repo where someone changed, after the session, a line the model wrote, and with every attribute set."""
        repo = self.make_repo(name, [
            Commit(self.ago(4.5), files={".gitattributes": b"data.txt diff=tc filter=fl\n", "data.txt": b"one\n"},
                   message=b"Add the data" + MODEL_TRAILER),
            Commit(self.ago(1), OTHER, files={"data.txt": b"two\n"}),
        ], checkout=True)
        self.raw_commit(repo, signature=signature or b"PGP SIGNATURE")
        # git sees this file as possibly changed, so a command that refreshes the index would run filters and write it.
        set_mtime(repo / "data.txt", self.ago(30))
        return repo

    def settings(self):
        """Return {name: HostileSetting}. Each names a program that creates the marker <name>."""
        run = {name: str(self.program(name)) for name in (
            "fsmonitor", "gpg", "gpg-x509", "gpg-ssh", "external-diff", "diff-command", "textconv", "clean-filter",
            "pager", "log-pager", "ssh", "ext", "uploadpack", "alias")}
        hooks = self.programs / "hooks"
        hooks.mkdir()
        shutil.copy(self.program("hooks-path"), hooks / "post-index-change")
        signers = self.programs / "signers"
        signers.write_text("", encoding="utf-8")
        signed = "[log]\n\tshowSignature = true\n"
        remote = '[remote "origin"]\n\tfetch = +refs/heads/*:refs/remotes/origin/*\n\turl = '
        return {
            "fsmonitor": HostileSetting(f"[core]\n\tfsmonitor = {run['fsmonitor']}\n", ("status",)),
            "hooks-path": HostileSetting(f"[core]\n\thooksPath = {hooks}\n", ("status",)),
            "gpg": HostileSetting(f"{signed}[gpg]\n\tprogram = {run['gpg']}\n", ("log", "-1", "--format=%H")),
            "gpg-x509": HostileSetting(f'{signed}[gpg "x509"]\n\tprogram = {run["gpg-x509"]}\n',
                                       ("log", "-1", "--format=%H"), signature=b"SIGNED MESSAGE"),
            "gpg-ssh": HostileSetting(
                f'{signed}[gpg "ssh"]\n\tprogram = {run["gpg-ssh"]}\n\tallowedSignersFile = {signers}\n',
                ("log", "-1", "--format=%H"), signature=b"SSH SIGNATURE"),
            "external-diff": HostileSetting(f"[diff]\n\texternal = {run['external-diff']}\n", ("diff", "HEAD~2")),
            "diff-command": HostileSetting(f'[diff "tc"]\n\tcommand = {run["diff-command"]}\n', ("diff", "HEAD~2")),
            "textconv": HostileSetting(f'[diff "tc"]\n\ttextconv = {run["textconv"]}\n', ("log", "-p")),
            "clean-filter": HostileSetting(f'[filter "fl"]\n\tclean = {run["clean-filter"]}\n', ("status",)),
            "pager": HostileSetting(f"[core]\n\tpager = {run['pager']}\n", ("log",), on_terminal=True),
            "log-pager": HostileSetting(f"[pager]\n\tlog = {run['log-pager']}\n", ("log",), on_terminal=True),
            "ssh": HostileSetting(f"[core]\n\tsshCommand = {run['ssh']}\n{remote}ssh://host.invalid/x\n", ("fetch",)),
            "ext": HostileSetting(f'[protocol "ext"]\n\tallow = always\n{remote}"ext::{run["ext"]}"\n', ("fetch",)),
            "uploadpack": HostileSetting(f"{remote}{self.control_repo}\n\tuploadpack = {run['uploadpack']}\n",
                                         ("fetch",)),
            # git never runs an alias named after one of its own commands, so `log` here can't start; `zz` can.
            "alias": HostileSetting("[alias]\n" + "".join(f"\t{name} = !{run['alias']}\n" for name in (
                "log", "rev-parse", "config", "zz")), ("zz",)),
        }

    def assertStarts(self, name, repo, setting):
        """git without the loop's guards runs the program, so the marker's absence after the dry run meant something."""
        if setting.on_terminal:
            self.git_on_terminal(repo, *setting.command)
        else:
            self.git(repo, *setting.command, check=False)
        self.assertTrue((self.markers / name).exists(), f"{name}: git {setting.command} did not run the program")

    def git_on_terminal(self, repo, *arguments):
        master, slave = pty.openpty()
        try:
            process = subprocess.Popen([REAL_GIT, *arguments], cwd=repo, stdin=slave, stdout=slave, stderr=slave,
                                       env={**self.git_environment(), "TERM": "xterm"})
            process.wait(timeout=RUN_SECONDS)
        finally:
            os.close(slave)
            os.close(master)

    def test_repo_settings_that_name_programs_start_none_and_every_session_is_listed(self):
        # Given one repo for each setting, each with a new session and one that is due a follow-up.
        settings = self.settings()
        repos = {name: self.changed_repo(name, setting.signature) for name, setting in settings.items()}
        for name, setting in settings.items():
            self.add_config(repos[name], setting.config)
        repos["hooks-folder"] = self.changed_repo("hooks-folder")
        shutil.copy(self.program("hooks-folder"), repos["hooks-folder"] / ".git" / "hooks" / "post-index-change")
        settings["hooks-folder"] = HostileSetting("", ("status",))
        new = {name: self.session(repo) for name, repo in repos.items()}
        reviewed = {name: self.reviewed_session(repo) for name, repo in repos.items()}

        # When
        listing = self.dry_run()

        # Then
        self.assertAllReviewed(listing, new)
        for name, transcript in reviewed.items():
            with self.subTest(follow_up=name):
                self.assertVerdict(listing, transcript, FOLLOW_UP)
        for name, setting in settings.items():
            with self.subTest(starts=name):
                self.assertStarts(name, repos[name], setting)

    def test_the_users_own_settings_that_name_programs_start_none(self):
        # Given the same settings in ~/.gitconfig, where only the ones a single file can hold together are kept.
        settings = {name: setting for name, setting in self.settings().items()
                    if name not in ("gpg-x509", "gpg-ssh", "diff-command", "ext", "uploadpack", "log-pager")}
        repo = self.changed_repo("changed")
        new, reviewed = self.session(repo), self.reviewed_session(repo)
        global_config = self.sandbox.home / ".gitconfig"
        original = global_config.read_text(encoding="utf-8")
        global_config.write_text(original + "".join(setting.config for setting in settings.values()), encoding="utf-8")

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdict(listing, new, WOULD_REVIEW)
        self.assertVerdict(listing, reviewed, FOLLOW_UP)
        for name, setting in settings.items():
            with self.subTest(starts=name):
                global_config.write_text(original + setting.config, encoding="utf-8")
                set_mtime(repo / "data.txt", self.ago(40 + len(name)))
                self.assertStarts(name, repo, setting)

    def test_a_pager_is_not_started_when_the_command_runs_on_a_terminal(self):
        # Given
        settings = self.settings()
        repo = self.changed_repo("paged")
        self.add_config(repo, settings["pager"].config + settings["log-pager"].config)
        transcript = self.session(repo)
        master, slave = pty.openpty()
        output = []
        reader = threading.Thread(target=read_terminal, args=(master, output), daemon=True)
        reader.start()

        # When
        process = subprocess.Popen([sys.executable, str(PLUGIN_ROOT / IMPROVE), "review", "--dry-run"], cwd=self.root,
                                   env={**self.git_environment(), "TERM": "xterm"}, stdin=slave, stdout=slave,
                                   stderr=slave, start_new_session=True)
        os.close(slave)
        try:
            code = process.wait(timeout=RUN_SECONDS)
        finally:
            self.kill_leftovers()
            process.wait(timeout=10)
            reader.join(timeout=10)
            os.close(master)

        # Then
        text = b"".join(output).decode("utf-8")
        self.assertEqual(code, 0, text)
        for listed in (self.control, transcript):
            self.assertRegex(text, rf"(?m)^{listed.short_id}  .*  {WOULD_REVIEW}\r?$")
        self.assertEqual(list(self.markers.iterdir()), [])

    def test_a_partial_clones_missing_objects_are_never_fetched(self):
        # Given clones without trees or without file contents, whose follow-up check meets a missing object: a list of
        # changed files needs the trees, and following the rename needs the contents.
        text = b"".join(b"line %d\n" % number for number in range(50))
        upstream = self.make_repo("upstream", [
            Commit(self.ago(4.5), files={"data.txt": text}, message=b"Add the data" + MODEL_TRAILER),
            Commit(self.ago(1), OTHER, files={"data.txt": text + b"more\n"}),
        ])
        self.git(upstream, "fast-import", "--quiet", "--force", stdin=(
            b"commit refs/heads/main\ncommitter M <%s> %d +0000\ndata 6\nRename\nfrom refs/heads/main^0\n"
            b"D data.txt\nM 100644 inline renamed.txt\n%s"
            % (OTHER.encode(), int(self.ago(0.9).timestamp()), data_block(text + b"other\n"))))
        self.git(upstream, "config", "uploadpack.allowFilter", "true")
        remotes = {
            "ssh": f"[core]\n\tsshCommand = {self.program('ssh')}\n[remote \"origin\"]\n\turl = ssh://host.invalid/x\n",
            "ext": f'[protocol "ext"]\n\tallow = always\n[remote "origin"]\n\turl = "ext::{self.program("ext")}"\n',
            "uploadpack": f"[remote \"origin\"]\n\tuploadpack = {self.program('uploadpack')}\n",
            "file": "",  # A fetch from it succeeds and leaves new files in the clone.
        }
        clones = {(kind, remote): self.partial_clone(upstream, kind, remote, config)
                  for kind in ("tree:0", "blob:none") for remote, config in remotes.items()}
        new = {case: self.session(clone) for case, clone in clones.items()}
        reviewed = {case: self.reviewed_session(clone) for case, clone in clones.items()}

        # When
        listing = self.dry_run()

        # Then
        self.assertAllReviewed(listing, new)
        self.assertListed(listing, reviewed)
        for (kind, remote), clone in clones.items():
            with self.subTest(fetches=kind, remote=remote):
                self.assertFetches(clone, remote)

    def partial_clone(self, upstream, kind, remote, config):
        clone = self.src / f"{kind.replace(':', '-')}-{remote}"
        self.git(self.src, "clone", "-q", "--no-checkout", f"--filter={kind}", upstream.as_uri(), str(clone))
        if "url = " in config:
            self.git(clone, "config", "--unset", "remote.origin.url")
        self.add_config(clone, config)
        return clone

    def assertFetches(self, clone, remote):
        marker = self.markers / remote
        marker.unlink(missing_ok=True)
        before = tree_state(clone)
        self.git(clone, "log", "--all", "--name-only", "--format=%H", check=False)
        self.assertTrue(marker.exists() or tree_state(clone) != before, "the clone is not missing anything")

    def test_a_repo_with_a_stale_index_is_left_exactly_as_it_was(self):
        # Given a repo that `git status` would write to: `dry_run` compares every file and folder time in it.
        repo = self.changed_repo("stale")
        (repo / "untracked.txt").write_text("new\n", encoding="utf-8")
        transcripts = {"new": self.session(repo), "in a subfolder": self.session(repo / ".git")}
        self.reviewed_session(repo)

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdict(listing, transcripts["new"], WOULD_REVIEW)
        self.assertListed(listing, transcripts)
        before = tree_state(repo)
        self.git(repo, "status")
        self.assertNotEqual(tree_state(repo), before, "git status had nothing to write")

    def test_a_dry_run_starts_no_review(self):
        # When / Then: `dry_run` sees any change.
        self.dry_run()
        self.assertFalse((self.state / "worker.lock").exists())


def read_terminal(master, output):
    while True:
        try:
            data = os.read(master, 65536)
        except OSError:  # Linux reports a closed terminal as an error, macOS as an empty read.
            return
        if not data:
            return
        output.append(data)


class HungGitTests(HostileSessionsTestCase):
    """A FIFO in a repo makes git wait for ever; the command doesn't."""

    LIMIT = 1

    def hung_repo(self, name="hung"):
        """A repo whose configuration includes a FIFO nobody writes to."""
        repo = self.make_repo(name, [Commit(self.ago(4))])
        os.mkfifo(repo / ".git" / "endless")
        self.add_config(repo, "[include]\n\tpath = endless\n")
        with self.assertRaises(subprocess.TimeoutExpired):
            subprocess.run([REAL_GIT, "-C", str(repo), "log"], env=self.git_environment(), capture_output=True,
                           timeout=0.3, check=False)
        return repo

    def test_a_hung_repo_is_waited_for_once_however_many_sessions_name_it(self):
        # Given ten sessions in it, which would take at least ten seconds one after the other.
        repo = self.hung_repo()
        self.configure(self.control_repo, repo)
        transcripts = {number: self.session(repo) for number in range(10)}

        # When
        listing = self.dry_run(IMPROVEMENT_LOOP_SCAN_TIMEOUT=str(self.LIMIT))

        # Then
        self.assertListed(listing, transcripts)
        self.assertLess(listing.seconds, 8 * self.LIMIT)
        for transcript in transcripts.values():
            self.assertTrue(self.notes_of(listing, transcript), listing.stdout)

    def test_a_hung_repo_is_waited_for_once_however_many_of_its_folders_a_session_names(self):
        # Given
        repo = self.hung_repo()
        folders = [repo / f"part{number}" for number in range(12)]
        for folder in folders:
            folder.mkdir()

        def visit_all(transcript):
            for folder in folders:
                transcript.user("Look here.", self.ago(4), folder)

        transcript = self.session(repo, visit_all)

        # When
        listing = self.dry_run(IMPROVEMENT_LOOP_SCAN_TIMEOUT=str(self.LIMIT))

        # Then
        self.assertListed(listing, {"folders": transcript})
        self.assertLess(listing.seconds, 8 * self.LIMIT)

    def test_a_repo_whose_log_hangs_is_waited_for_once_however_many_sessions_use_it(self):
        """R2-19."""
        # Given a FIFO that git opens to read the branches, and not to say which repo a folder is in.
        repo = self.make_repo("hung-log", [Commit(self.ago(4))])
        os.mkfifo(repo / ".git" / "packed-refs")
        self.assertEqual(self.git(repo, "rev-parse", "--show-toplevel").decode().strip(), str(repo))
        with self.assertRaises(subprocess.TimeoutExpired):
            subprocess.run([REAL_GIT, "-C", str(repo), "log", "--all"], env=self.git_environment(),
                           capture_output=True, timeout=0.3, check=False)
        transcripts = {number: self.session(repo) for number in range(10)}

        # When
        listing = self.dry_run(IMPROVEMENT_LOOP_SCAN_TIMEOUT=str(self.LIMIT))

        # Then
        self.assertListed(listing, transcripts)
        self.assertLess(listing.seconds, 8 * self.LIMIT)
        for transcript in transcripts.values():
            self.assertTrue(self.notes_of(listing, transcript), listing.stdout)

    def repo_whose_changed_files_hang(self, name):
        """A repo whose list of changed files is ordered by a FIFO nobody writes to, though its history reads fine."""
        order = self.root / f"{name}-order"
        os.mkfifo(order)
        return self.make_repo(name, [
            Commit(self.ago(4), files={"data.txt": b"one\n"}, message=b"Add the data" + MODEL_TRAILER),
            Commit(self.ago(1), OTHER, files={"data.txt": b"two\n"}),
        ], f"[diff]\n\torderFile = {order}\n")

    def test_a_repo_whose_changed_files_hang_is_asked_once_however_many_sessions_check_it(self):
        """R2-26, R3-2: a repo that was configured, and one that wasn't, each with reviewed sessions to follow up."""
        # Given
        repos = {"configured": self.repo_whose_changed_files_hang("configured-order"),
                 "unconfigured": self.repo_whose_changed_files_hang("plain-order")}
        self.configure(self.control_repo, repos["configured"])
        sessions = {case: [self.reviewed_session(repo) for _ in range(6)] for case, repo in repos.items()}
        work = self.root / "stub-git"
        work.mkdir()
        log = install_stub_git(self.sandbox.bin, work)

        # When
        listing = self.dry_run(volatile=(work, log), IMPROVEMENT_LOOP_SCAN_TIMEOUT=str(self.LIMIT))

        # Then each repo's changed files were asked for once, and every session says they weren't read.
        for case, repo in repos.items():
            with self.subTest(case=case):
                asked = [call["argv"] for call in read_json_lines(log) if self.folder_of(call) == str(repo)]
                self.assertEqual(len([argv for argv in asked if "--raw" in argv]), 1)
                note = (f"    note: git didn't answer in {self.LIMIT} seconds for {repo.name}; the files its commits "
                        "changed weren't read, so a follow-up wasn't checked")
                for transcript in sessions[case]:
                    self.assertIn(note, listing.rows[transcript.short_id][2])

    @staticmethod
    def folder_of(call):
        argv = call["argv"]
        return argv[argv.index("-C") + 1] if "-C" in argv else call["cwd"]

    def test_fifos_in_a_worktree_do_not_hold_the_run(self):
        # Given a .mailmap git would read, and manifests a check for a plugin or skill could open.
        mapped = self.make_repo("mapped", [Commit(self.ago(4))])
        os.mkfifo(mapped / ".mailmap")
        skill = self.make_repo("skill", [Commit(self.ago(4))])
        for name in ("plugin.json", "SKILL.md"):
            os.mkfifo(skill / name)
        self.configure(self.control_repo, skill)
        transcripts = {"mailmap": self.session(mapped), "manifest": self.session(skill)}

        # When
        listing = self.dry_run(seconds=15, IMPROVEMENT_LOOP_SCAN_TIMEOUT="5")

        # Then
        self.assertAllReviewed(listing, transcripts)


class GitCostTests(HostileSessionsTestCase):
    """R2-21: a small repo can't make git or the command use up the computer's memory and lose the list."""

    def reworked_repo(self, name, config=""):
        """A repo in which someone changed, after the review, a file the model had changed."""
        return self.make_repo(name, [
            Commit(self.ago(4), files={"data.txt": b"one\n"}, message=b"Add the data" + MODEL_TRAILER),
            Commit(self.ago(1), OTHER, files={"data.txt": b"two\n"}),
        ], config)

    def listed_beside_a_healthy_repo(self, bad):
        """Run with the memory of the command and its children watched, and check the healthy sessions' rows."""
        healthy = self.reworked_repo("healthy")
        new, reviewed = self.session(healthy), self.reviewed_session(healthy)
        self.total_memory = TOTAL_MEMORY if os.path.isdir("/proc/self/task") else None
        listing = self.dry_run(memory=PROCESS_MEMORY)
        self.assertVerdict(listing, new, WOULD_REVIEW)
        self.assertVerdict(listing, reviewed, FOLLOW_UP)
        self.assertEqual(self.notes_of(listing, new) + self.notes_of(listing, reviewed), [], listing.stdout)
        self.assertListed(listing, bad)
        return listing

    def assertExhaustsMemory(self, repo, *arguments):
        """The git command needs more than 300 MiB in this repo, and runs within that in the control."""
        results = [subprocess.run([REAL_GIT, *arguments], cwd=folder, env=self.git_environment(), timeout=RUN_SECONDS,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=False,
                                  preexec_fn=limit_memory(300 * MIB)) for folder in (self.control_repo, repo)]
        self.assertEqual(results[0].returncode, 0, results[0].stderr)
        self.assertNotEqual(results[1].returncode, 0, "git had enough memory")
        self.assertIn(b"memory", results[1].stderr.lower())

    def test_a_repo_whose_log_is_over_64_mib_gets_a_note(self):
        # Given 8 commits that each hold a trailer of 12 MiB, which take a few hundred kilobytes on disk.
        trailer = b"Change\n\nCo-authored-by: " + b"x" * (12 * MIB) + b" <x@example.com>\n"
        repo = self.make_repo("trailers", [Commit(self.ago(4) + timedelta(seconds=number), message=trailer)
                                           for number in range(8)])
        self.assertLess(sum(path.stat().st_size for path in (repo / ".git").rglob("*") if path.is_file()), 2 * MIB)
        bad = self.session(repo)

        # When
        listing = self.listed_beside_a_healthy_repo({"trailers": bad})

        # Then
        self.assertTrue(self.notes_of(listing, bad), listing.stdout)

    @unittest.skipUnless(sys.platform.startswith("linux"), "only Linux enforces R2-21's memory limit")
    def test_a_tree_of_repeated_folders_gets_a_note(self):
        # Given a commit by the model whose few objects name 16 to the power of 6 files, one of which was changed since.
        repo = self.make_repo("tree", [Commit(self.ago(100), OTHER)])
        entry = b"100644 blob " + self.git(repo, "hash-object", "-w", "--stdin", stdin=b"x\n").strip()
        for _ in range(6):
            names = b"".join(b"%s\t%x\n" % (entry, number) for number in range(16))
            entry = b"040000 tree " + self.git(repo, "mktree", stdin=names).strip()
        self.git(repo, "fast-import", "--quiet", "--force", stdin=(
            b"commit refs/heads/main\ncommitter Loop Tester <%s> %d +0000\n%sfrom refs/heads/main^0\n"
            b"M 040000 %s deep\nM 100644 inline data.txt\n%s"
            % (USER.encode(), int(self.ago(4).timestamp()), data_block(b"Add the data" + MODEL_TRAILER),
               entry.split()[-1], data_block(b"one\n"))
            + Commit(self.ago(1), OTHER, files={"data.txt": b"two\n"}).stream()))
        reviewed = self.reviewed_session(repo)

        # When
        listing = self.listed_beside_a_healthy_repo({"tree": reviewed})

        # Then
        self.assertTrue(self.notes_of(listing, reviewed), listing.stdout)
        self.assertExhaustsMemory(repo, "log", "--name-only", "--format=%H")

    @unittest.skipUnless(sys.platform.startswith("linux"), "only Linux enforces R2-21's memory limit")
    def test_endless_alternates_get_a_note(self):
        # Given
        repo = self.reworked_repo("alternates")
        (repo / ".git" / "objects" / "info").mkdir(exist_ok=True)
        (repo / ".git" / "objects" / "info" / "alternates").symlink_to("/dev/zero")
        bad = self.session(repo)

        # When
        listing = self.listed_beside_a_healthy_repo({"alternates": bad})

        # Then
        self.assertTrue(self.notes_of(listing, bad), listing.stdout)
        self.assertExhaustsMemory(repo, "log", "--format=%H")

    @unittest.skipUnless(sys.platform.startswith("linux"), "only Linux enforces R2-21's memory limit")
    def test_an_endless_common_directory_file_does_not_lose_the_list(self):
        # Given a repo that git can't even name, so whether the session has a repo is open.
        repo = self.reworked_repo("commondir")
        (repo / ".git" / "commondir").symlink_to("/dev/zero")

        bad = self.session(repo)

        # When
        listing = self.listed_beside_a_healthy_repo({"commondir": bad})

        # Then
        self.assertTrue(self.notes_of(listing, bad), listing.stdout)
        self.assertExhaustsMemory(repo, "rev-parse", "--show-toplevel")

    @unittest.skipUnless(sys.platform.startswith("linux"), "only Linux enforces R2-21's memory limit")
    def test_an_endless_order_file_gets_a_note(self):
        # Given a setting that only a list of changed files reads.
        repo = self.reworked_repo("order", "[diff]\n\torderFile = /dev/zero\n")
        reviewed = self.reviewed_session(repo)

        # When
        listing = self.listed_beside_a_healthy_repo({"order": reviewed})

        # Then
        self.assertTrue(self.notes_of(listing, reviewed), listing.stdout)
        self.assertExhaustsMemory(repo, "log", "--name-only", "--format=%H")

    def test_a_follow_up_check_that_fails_or_hangs_leaves_a_note(self):
        """R2-22. A repo with no user.email has answered, so it gets none."""
        # Given two repos whose list of changed files can't be had, and one like them that nobody gave an address.
        self.sandbox.write_git_identity(identity=False)
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        orders = {"hangs": fifo, "fails": self.root / "missing"}
        bad = {case: self.reviewed_session(self.reworked_repo(case, f"[diff]\n\torderFile = {path}\n"))
               for case, path in orders.items()}
        no_address = self.reworked_repo("no-address")
        self.assertEqual(self.git(no_address, "config", "--get", "user.email", check=False), b"")
        fine = {WOULD_REVIEW: self.session(no_address), FOLLOW_UP: self.reviewed_session(no_address)}

        # When
        listing = self.dry_run(IMPROVEMENT_LOOP_SCAN_TIMEOUT="1")

        # Then
        for verdict, transcript in fine.items():
            self.assertVerdict(listing, transcript, verdict)
            self.assertEqual(self.notes_of(listing, transcript), [], listing.stdout)
        self.assertListed(listing, bad)
        for case, transcript in bad.items():
            with self.subTest(case=case):
                self.assertTrue(self.notes_of(listing, transcript), listing.stdout)

    def test_a_checkout_git_cannot_identify_leaves_a_note_on_the_repos_other_sessions(self):
        """R2-22. The repo is shown as not configured, though its other worktree may be."""
        # Given a configured linked worktree that has lost its way to the repo.
        repo = self.make_repo("api", [Commit(self.ago(4))])
        worktree = self.src / "api-worktree"
        self.git(repo, "worktree", "add", "-q", "--detach", str(worktree))
        (worktree / ".git").write_text("gitdir: /missing/worktree\n", encoding="utf-8")
        self.configure(self.control_repo, worktree)
        transcript = self.session(repo)

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdict(listing, transcript, WOULD_REVIEW)
        self.assertTrue(self.notes_of(listing, transcript), listing.stdout)
        self.assertEqual(self.notes_of(listing, self.control), [], listing.stdout)

    def test_a_checkout_git_cannot_identify_leaves_a_note_on_a_session_without_commits(self):
        """R2-22. The repo may be the configured one, which would change the verdict."""
        # Given no configured plugin, and a reviewed session with new lines in a repo without commits since it started.
        plain = self.make_repo("plain", [Commit(self.ago(4))])
        self.git(plain, "remote", "add", "origin", str(self.sandbox.root / "origins" / "plain.git"))
        self.git(plain, "update-ref", "refs/remotes/origin/main", "HEAD")
        repo = self.make_repo("api", [Commit(self.ago(100))])
        worktree = self.src / "api-worktree"
        self.git(repo, "worktree", "add", "-q", "--detach", str(worktree))
        (worktree / ".git").write_text("gitdir: /missing/worktree\n", encoding="utf-8")
        healthy, resumed = self.session(plain), self.session(repo)
        self.add_note({"session": resumed.session_id, "verdict": "clean", "run": "review",
                       "run_started": self.ago(3.5).isoformat(), "at": self.ago(3.4).isoformat()})
        self.configure(plain)
        without = self.sound_run()
        self.assertVerdict(without, healthy, WOULD_REVIEW)
        self.assertVerdict(without, resumed, NOT_CONFIGURED)
        self.assertEqual(self.notes_of(without, resumed), [], without.stdout)
        self.configure(plain, worktree)

        # When
        listing = self.sound_run()

        # Then
        self.assertVerdict(listing, healthy, WOULD_REVIEW)
        self.assertEqual(self.notes_of(listing, healthy), [], listing.stdout)
        self.assertTrue(self.notes_of(listing, resumed), listing.stdout)

    def test_an_unreadable_user_address_is_noted_only_where_a_count_needed_it(self):
        """R2-22."""
        # Given a git that fails or hangs when asked for the address in the repos named for it.
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        write_executable(self.sandbox.bin / "git", f"""#!/bin/sh
case "$*" in
    *address-fails*user.email*) echo "fatal: refused for the test" >&2; exit 128 ;;
    *address-hangs*user.email*) read -r line < {shlex.quote(str(fifo))} ;;
esac
exec {shlex.quote(REAL_GIT)} "$@"
""")
        by_user = Commit(self.ago(4))
        by_model = Commit(self.ago(4), message=b"Add the data" + MODEL_TRAILER)
        needed = {case: self.session(self.make_repo(f"address-{case}-user", [by_user])) for case in ("fails", "hangs")}
        unneeded = {case: self.session(self.make_repo(f"address-{case}-model", [by_model]))
                    for case in ("fails", "hangs")}

        # When
        listing = self.dry_run(IMPROVEMENT_LOOP_SCAN_TIMEOUT="1")

        # Then
        self.assertListed(listing, needed)
        self.assertAllReviewed(listing, unneeded)
        for case in needed:
            with self.subTest(case=case):
                self.assertTrue(self.notes_of(listing, needed[case]), listing.stdout)
                self.assertEqual(self.notes_of(listing, unneeded[case]), [], listing.stdout)

    def test_unreadable_changed_files_are_not_noted_where_no_verdict_asked_for_them(self):
        """R2-22."""
        # Given a repo whose changed files can't be listed, a session never reviewed and one with new work.
        repo = self.reworked_repo("order", f"[diff]\n\torderFile = {self.root / 'missing'}\n")
        new, resumed, reviewed = self.session(repo), self.session(repo), self.reviewed_session(repo)
        self.add_note({"session": resumed.session_id, "verdict": "clean", "run": "review",
                       "run_started": self.ago(3.5).isoformat(), "at": self.ago(3.4).isoformat()})

        # When
        listing = self.dry_run()

        # Then
        for transcript in (new, resumed):
            self.assertVerdict(listing, transcript, WOULD_REVIEW)
            self.assertEqual(self.notes_of(listing, transcript), [], listing.stdout)
        self.assertTrue(self.notes_of(listing, reviewed), listing.stdout)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the test measures the run's memory through /proc")
    def test_what_is_kept_from_many_repos_does_not_add_up(self):
        """R2-26."""
        # Given repos of a few kilobytes whose one commit has an address of 60 MiB, below the limit for one command.
        # Decoded as text, its first character makes each of the others take four bytes: 240 MiB for each repo.
        first = self.make_repo("address-0", [])
        address = "\U0001f600".encode() + b"\xff" * (60 * MIB)
        stamp = int(self.ago(4).timestamp())
        self.git(first, "fast-import", "--quiet", "--force", stdin=(
            b"commit refs/heads/main\nauthor M <%s> %d +0000\ncommitter M <%s> %d +0000\n%s"
            % (address, stamp, OTHER.encode(), stamp, data_block(b"Change"))))
        self.assertLess(sum(path.stat().st_size for path in (first / ".git").rglob("*") if path.is_file()), MIB)
        repos = [first, *(self.src / f"address-{number}" for number in range(1, 8))]
        for repo in repos[1:]:
            shutil.copytree(first, repo)

        def visit_all(transcript):
            for repo in repos:
                transcript.user("Look here.", self.ago(4), repo)

        # When / Then
        self.listed_beside_a_healthy_repo({"addresses": self.session(first, visit_all)})

    @unittest.skipUnless(sys.platform.startswith("linux"), "the test measures the run's memory through /proc")
    def test_the_users_addresses_of_many_repos_do_not_add_up(self):
        """R2-26."""
        # Given repos that all include one file, which sets a user.email of 60 MiB, below the limit for one command.
        # Decoded as text, its first character makes each of the others take four bytes: 240 MiB for each repo.
        shared = self.root / "shared-config"
        shared.write_bytes(b"[user]\n\temail = " + "\U0001f600".encode() + b"a" * (60 * MIB) + b"\n")
        repos = [self.make_repo(f"included-{number}", [Commit(self.ago(4))], f"[include]\n\tpath = {shared}\n")
                 for number in range(7)]

        def visit_all(transcript):
            for repo in repos:
                transcript.user("Look here.", self.ago(4), repo)

        # When / Then
        self.listed_beside_a_healthy_repo({"addresses": self.session(repos[0], visit_all)})

    def test_inherited_variables_that_name_a_repo_change_nothing(self):
        """R2-24."""
        # Given the variables git sets for a hook, naming a repo with other commits.
        decoy = self.make_repo("decoy", [Commit(self.ago(4), OTHER)])
        repo = self.reworked_repo("api")
        self.session(repo)
        self.reviewed_session(repo)
        expected = self.dry_run().stdout
        variables = {"GIT_DIR": str(decoy / ".git"), "GIT_WORK_TREE": str(decoy),
                     "GIT_COMMON_DIR": str(decoy / ".git")}

        for case, names in {**{name: [name] for name in variables}, "all": list(variables)}.items():
            with self.subTest(case=case):
                # When / Then
                listing = self.dry_run(**{name: variables[name] for name in names})
                self.assertEqual(listing.stdout, expected)


class TranscriptFileTests(HostileSessionsTestCase):
    """One bad transcript never stops the others from being listed."""

    def setUp(self):
        super().setUp()
        self.repo = self.make_repo("api", [Commit(self.ago(4))])

    def replace(self, make):
        """Write a healthy session, then let make(path) put something else in its place."""
        transcript = self.session(self.repo)
        transcript.path.unlink()
        make(transcript.path)
        return transcript

    def test_files_that_are_not_regular_are_listed_as_unreadable(self):
        # Given
        cases = {"fifo": self.replace(os.mkfifo), "folder": self.replace(os.mkdir)}

        # When
        listing = self.dry_run()

        # Then
        for case, transcript in cases.items():
            with self.subTest(case=case):
                self.assertUnreadable(listing, transcript, "not a regular file")

    def test_links_never_hold_the_run_or_fill_memory(self):
        # Given a link to a file elsewhere, to a FIFO, to an endless device and to nothing.
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        elsewhere = self.root / "elsewhere.jsonl"
        shutil.copy(self.control.path, elsewhere)
        for target in (elsewhere, fifo, "/dev/zero", self.root / "missing"):
            self.replace(lambda path, target=target: path.symlink_to(target))

        # When / Then
        self.dry_run(memory=SMALL_MEMORY)

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_files_and_folders_without_permission_leave_the_rest_listed(self):
        # Given
        locked = self.session(self.repo)
        locked.path.chmod(0)
        hidden = self.session(self.repo, project="-home-user-hidden")
        hidden.folder.chmod(0)
        self.addCleanup(hidden.folder.chmod, 0o755)

        # When
        listing = self.dry_run()

        # Then
        self.assertUnreadable(listing, locked, "permission denied")
        self.assertIn("-home-user-hidden  permission denied", listing.unreadable, listing.stdout)

    def test_a_linked_project_folder_is_named_and_not_followed(self):
        """R2-28."""
        # Given a qualifying session in a folder outside `projects/`, which a link there leads to.
        transcript = self.session(self.repo, project="-home-user-linked")
        elsewhere = self.root / "elsewhere"
        transcript.folder.rename(elsewhere)
        transcript.folder.symlink_to(elsewhere, target_is_directory=True)

        # When
        listing = self.dry_run()

        # Then
        self.assertIn("-home-user-linked  a link to a folder", listing.unreadable, listing.stdout)
        self.assertNotIn(transcript.short_id, listing.stdout)

    def sessions_among(self, links):
        """Write 12 healthy project folders, and between them the links {name: target}. Return the sessions."""
        names, healthy = list(links), {}
        for number in range(12):
            healthy[number] = self.session(self.repo, project=f"-home-user-{number:02}")
            for name in names[number::12]:
                (self.claude / "projects" / name).symlink_to(links[name])
        return healthy

    def assertOnlyLinksUnreadable(self, listing, links, healthy):
        self.assertAllReviewed(listing, healthy)
        for name in links:
            with self.subTest(link=name):
                self.assertEqual(sum(bool(re.fullmatch(rf"{name}  \S.*", line)) for line in listing.unreadable), 1,
                                 listing.stdout)
        self.assertEqual(len(listing.unreadable), len(links), listing.stdout)

    def test_project_folders_that_link_to_themselves_hide_no_other(self):
        """R2-28."""
        # Given more than one, since the folder can be read in any order.
        links = {f"-loop-{number}": f"-loop-{number}" for number in range(6)}
        healthy = self.sessions_among(links)

        # When / Then
        self.assertOnlyLinksUnreadable(self.dry_run(), links, healthy)

    @unittest.skipIf(os.geteuid() == 0, "root enters every folder")
    def test_project_folders_that_link_where_the_user_cannot_go_hide_no_other(self):
        """R2-28."""
        # Given
        locked = self.root / "locked"
        (locked / "inner").mkdir(parents=True)
        links = {f"-locked-{number}": locked / "inner" for number in range(6)}
        healthy = self.sessions_among(links)
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o755)

        # When / Then
        self.assertOnlyLinksUnreadable(self.dry_run(), links, healthy)

    def chain_of_links(self, name, length, detour=""):
        """Make a repo with a folder `end` and links that lead to it one through the other. Return the first."""
        repo = self.make_repo(name, [Commit(self.ago(4))])
        for folder in ("end", "x"):
            (repo / folder).mkdir()
        target = "end"
        for number in range(length):
            (repo / f"link-{number}").symlink_to(detour + target)
            target = f"link-{number}"
        return repo / target

    def test_a_folder_behind_more_links_than_the_system_follows_is_gone(self):
        """R2-29."""
        # Given a chain that the system follows and one that it doesn't.
        short, long = self.chain_of_links("short", 3), self.chain_of_links("long", 45)
        self.assertTrue(short.is_dir())
        with self.assertRaises(OSError):
            os.stat(long)
        followed, refused = self.session(short), self.session(long)

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdict(listing, followed, WOULD_REVIEW)
        self.assertVerdict(listing, refused, NO_REPO)

    def test_a_long_chain_of_long_links_does_not_hold_the_command(self):
        """R2-29."""
        # Given links as long as the system allows, and a session that names the first in 60 spellings.
        start = self.chain_of_links("chain", 300, detour="x/../" * 800)
        spellings = [f"{start.parent}/{'x/../' * number}{start.name}" for number in range(60)]

        def visit_all(transcript):
            for spelling in spellings:
                transcript.user("Look here.", self.ago(4), spelling)

        transcript = self.session(self.repo, visit_all)

        # When
        listing = self.dry_run(seconds=20)

        # Then
        self.assertVerdict(listing, transcript, WOULD_REVIEW)
        self.assertLess(listing.seconds, 8)

    def test_a_long_project_name_is_cut_at_80_characters(self):
        """R2-29."""
        # Given a session whose first folder is gone, so its name is the project's.
        transcript = self.session(self.root / ("x" * 200))

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdict(listing, transcript, NO_REPO)
        self.assertEqual(listing.rows[transcript.short_id][0], "x" * 80)

    @unittest.skipIf(os.geteuid() == 0, "root reads every folder")
    def test_a_projects_folder_that_cannot_be_read_is_listed_and_a_missing_one_is_not(self):
        """R2-23."""
        # Given
        empty = self.root / "no-sessions"
        empty.mkdir()
        self.use_claude_directory(empty)
        missing, _ = self.checked_run(RUN_SECONDS, None, (), {})
        self.use_claude_directory(self.claude)
        self.assertEqual(missing.returncode, 0, missing.stderr)
        self.assertIn(b"No sessions were active in the last seven days.\n", missing.stdout)
        self.assertNotIn(UNREADABLE_HEADING.encode(), missing.stdout)
        projects = self.claude / "projects"
        projects.chmod(0)
        self.addCleanup(projects.chmod, 0o755)

        # When
        result, _ = self.checked_run(RUN_SECONDS, None, (), {})

        # Then
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertIn(f"\n{UNREADABLE_HEADING}\nprojects  permission denied\n", result.stdout.decode())

    @unittest.skipIf(os.geteuid() == 0, "root enters every folder")
    def test_a_transcript_in_a_folder_that_cannot_be_entered_is_listed(self):
        """R2-23."""
        # Given a project folder whose names can be read and nothing else.
        transcript = self.session(self.repo, project="-home-user-listable")
        transcript.folder.chmod(0o444)
        self.addCleanup(transcript.folder.chmod, 0o755)

        # When
        listing = self.dry_run()

        # Then
        self.assertUnreadable(listing, transcript, "permission denied")

    def test_a_transcript_of_256_mib_is_read_and_a_larger_one_is_not(self):
        # Given sparse files whose padding is one long line.
        at_limit, above = self.session(self.repo), self.session(self.repo)
        for transcript, size in ((at_limit, 256 * MIB), (above, 256 * MIB + 1)):
            os.truncate(transcript.path, size)
            set_mtime(transcript.path, self.ago(3))

        # When the run may hold a line of 16 MiB in memory, but not one of nearly 256.
        listing = self.dry_run(memory=SMALL_MEMORY)

        # Then
        self.assertVerdict(listing, at_limit, WOULD_REVIEW)
        self.assertTrue(self.notes_of(listing, at_limit), "the skipped line is not mentioned")
        self.assertUnreadable(listing, above, "larger than 256 MiB")

    def test_a_line_above_16_mib_is_skipped_and_keeps_its_number(self):
        # Given a post-mortem on a line just below or above the limit, and one on the line after it.
        def long_line(size):
            def fill(transcript):
                transcript.user(typed_command("implementation-post-mortem", "x" * size), self.ago(4), self.repo)
                transcript.user(typed_command("implementation-post-mortem"), self.ago(4), self.repo)
            return fill

        below = self.session(self.repo, long_line(16 * MIB - 2048))
        above = self.session(self.repo, long_line(16 * MIB + 2048))

        # When
        listing = self.dry_run()

        # Then
        self.assertAllReviewed(listing, {"below": below, "above": above})
        self.assertEqual(self.lines_after(listing, below, "post-mortem"), ["2", "3"])
        self.assertEqual(self.notes_of(listing, below), [])
        self.assertEqual(self.lines_after(listing, above, "post-mortem"), ["3"])
        self.assertTrue(self.notes_of(listing, above))

    def test_lines_that_are_not_transcript_entries_are_passed_over(self):
        # Given the byte patterns a reader could look for, inside lines that don't parse or aren't objects.
        words = b'"timestamp" "cwd" "tool_use" "Skill" "implementation-post-mortem" "tool_result"'
        lines = {
            "invalid utf-8": b'{"type":"user","timestamp":"\xff\xfe","cwd":"\xc3\x28"} ' + words,
            "invalid utf-8 in a string": b'{"type":"user","timestamp":"2026-12-23T10:00:00.000Z","cwd":"/\xff\xfe"}',
            "nul bytes": b"\x00" * 5000 + words + b"\x00",
            "deeply nested": b'{"timestamp":' + b"[" * 200000 + words,
            "deep but valid": b'{"cwd":' + b"[" * 50000 + b"]" * 50000 + b"}",
            "a list": b"[" + words.replace(b" ", b",") + b"]",
            "a number": b"12",
            "a huge number": b'{"timestamp":' + b"9" * 10000 + b',"cwd":1e999}',
            "a string": b'"timestamp cwd"',
            "null": b"null",
            "empty": b"",
            "a lone carriage return": b"\r",
            "repeated keys": b'{"cwd":1,"cwd":2,"timestamp":3}',
        }
        transcripts = {case: self.session(self.repo, lambda transcript, line=line: transcript.raw(line))
                       for case, line in lines.items()}
        transcripts["cut-off last line"] = cut_off = self.session(self.repo)
        with open(cut_off.path, "ab") as handle:
            handle.write(b'{"type":"user","timestamp":"2026-12-2')
        set_mtime(cut_off.path, self.ago(3))
        only_bad = Transcript(self.claude)
        for line in lines.values():
            only_bad.raw(line)
        only_bad.write(self.ago(3))

        # When
        listing = self.dry_run()

        # Then
        self.assertAllReviewed(listing, transcripts)
        self.assertUnreadable(listing, only_bad, "no line with a time and a folder")

    def test_messages_of_the_wrong_shape_hide_no_later_line(self):
        # Given each wrong shape before a real post-mortem.
        text = "implementation-post-mortem post-mortem-analyst improve answer 7 [main abc1234] x"
        blocks = [
            7, None, [], text, {"type": "tool_use"}, {"type": "tool_use", "name": 7, "input": text},
            {"type": "tool_use", "name": "Skill", "input": None},
            {"type": "tool_use", "name": "Skill", "input": [text]},
            {"type": "tool_use", "name": "Skill", "input": {"skill": {"name": text}}},
            {"type": "tool_use", "name": "Agent", "input": {"subagent_type": [text]}},
            {"type": "tool_use", "name": "Bash", "input": {"command": 7, "note": text}},
            {"type": "tool_result", "content": {"text": text}}, {"type": "tool_result", "content": [7, {"text": 7}]},
            {"type": "text", "text": {"a": text}}, {"type": [text]},
        ]
        messages = [7, None, [text], text, {"content": None}, {"content": 7}, {"content": {"text": text}},
                    *({"content": [block]} for block in blocks)]

        def fill(transcript):
            for message in messages:
                for line_type in ("user", "assistant", ["user"]):
                    transcript.add(transcript.stamped(line_type, self.ago(4), self.repo, message=message))
            transcript.tool_use("Skill", {"skill": "implementation-post-mortem"}, self.ago(4), self.repo)

        transcript = self.session(self.repo, fill)

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdict(listing, transcript, WOULD_REVIEW)
        self.assertEqual(self.lines_after(listing, transcript, "post-mortem"), [str(len(messages) * 3 + 2)])

    def test_folders_of_the_wrong_kind_leave_the_sessions_real_folder_in_use(self):
        # Given each wrong `cwd` on a session's first line, before the real one.
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        folders = {
            "number": 7, "list": [str(self.repo)], "object": {"a": 1}, "null": None, "true": True, "empty": "",
            "relative": "missing/folder", "option": "--output=x", "option -C": "-C", "nul": "/tmp/\x00x",
            "newline": f"/tmp/x{FORGED_ROW}", "unsafe": f"/tmp/{UNSAFE}", "surrogate": "/tmp/\ud800",
            "100,000 characters": "/" + "x" * 100000, "too long for an argument": "/" + "x/" * 100000,
            "fifo": str(fifo), "file": str(self.control.path), "missing": str(self.root / "missing"),
            "like the state folder": f"{self.state}-other/runs/1",
        }
        transcripts = {}
        for case, folder in folders.items():
            line = {"type": "user", "timestamp": transcript_time(self.ago(5)), "cwd": folder,
                    "message": {"role": "user", "content": "Hello."}}
            transcripts[case] = self.with_first_line(line)

        # When
        listing = self.dry_run()

        # Then
        self.assertAllReviewed(listing, transcripts)

    def with_first_line(self, line):
        transcript = self.session(self.repo)
        transcript.lines.insert(0, line if isinstance(line, bytes) else json.dumps(line).encode())
        transcript.write(self.ago(3))
        return transcript

    def test_times_of_the_wrong_kind_do_not_stop_the_list(self):
        # Given each wrong time on a session's first line, before a right one.
        good = transcript_time(self.ago(5))
        not_times = {"number": 7, "infinite": float("inf"), "huge": 10 ** 4000, "list": [good], "null": None,
                     "true": True, "empty": "", "words": "yesterday", "long": "2" * 100000,
                     "offset of 99 hours": "2026-12-23T10:00:00+99:99", "month 13": "2026-13-41T25:61:61Z"}
        far_times = {"year 9999": "9999-12-31T23:59:59.999Z", "after year 9999": "9999-12-31T23:59:59-14:00",
                     "no zone": good[:-1], "nanoseconds": good[:-1] + "456789Z", "odd offset": good[:-1] + "+23:59",
                     "other digits": good.replace("2", "\u0662")}
        transcripts = {case: self.with_first_time(value, self.repo)
                       for case, value in {**not_times, **far_times}.items()}

        # When
        listing = self.dry_run()

        # Then
        self.assertAllReviewed(listing, {case: transcripts[case] for case in not_times})
        self.assertListed(listing, {case: transcripts[case] for case in far_times})

    def with_first_time(self, value, repo):
        transcript = self.session(repo)
        line = {"type": "user", "timestamp": value, "cwd": str(repo), "message": {"content": "Hi."}}
        transcript.lines.insert(0, json.dumps(line).encode())
        transcript.write(self.ago(3))
        return transcript

    def test_a_very_early_time_hides_no_commit_on_any_day_of_the_month(self):
        """R2-27. git reads `--since=@5` as the 5th of this month, so on the 5th it means now."""
        # Given the first second of 1970, one second for each day a month can have, and times before it, each in a repo
        # of its own that a session with ordinary times used too.
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        times = {f"second {number}": transcript_time(epoch + timedelta(seconds=number)) for number in range(32)}
        times |= {"1969": "1969-12-31T23:59:59.000Z", "year 1": "0001-01-01T00:00:00.000Z",
                  "before year 1": "0001-01-01T00:00:00+14:00"}
        early, ordinary = {}, {}
        for case, value in times.items():
            repo = self.make_repo(case.replace(" ", "-"), [Commit(self.ago(4))])
            early[case], ordinary[case] = self.with_first_time(value, repo), self.session(repo)

        # When
        listing = self.dry_run()

        # Then
        hidden = [case for sessions in (early, ordinary) for case, transcript in sessions.items()
                  if listing.rows[transcript.short_id][1] != WOULD_REVIEW]
        self.assertEqual(hidden, [], "these times hid the commit of a session in their repo")

    def test_a_transcript_that_grows_while_it_is_read_does_not_hold_the_run(self):
        # Given a writer that adds about 1 MiB at a time, up to 48 MiB, until the run ends.
        growing = self.session(self.repo)
        chunk = (growing.lines[-1] + b"\n") * (MIB // len(growing.lines[-1]))
        stop = threading.Event()

        def grow():
            with open(growing.path, "ab") as handle:
                for _ in range(48):
                    handle.write(chunk)
                    handle.flush()
                    if stop.wait(0.02):
                        return

        writer = threading.Thread(target=grow, daemon=True)
        writer.start()

        # When
        try:
            listing = self.dry_run(volatile=[growing.path])
        finally:
            stop.set()
            writer.join(timeout=10)

        # Then
        self.assertListed(listing, {"growing": growing})


class HostileValueTests(HostileSessionsTestCase):
    """A value from a transcript, a file name or a repo is never an option, a revision, or a line of its own."""

    def test_session_files_with_unexpected_names_are_reported_without_their_characters(self):
        # Given
        names = [b"-rf", b"--output=x", UNSAFE.encode(), b"x" + FORGED_ROW.encode(), b"\xff\xfe", b".hidden", b"a b",
                 b"x" * 240]
        folder = os.fsencode(self.control.folder)
        for name in names:
            shutil.copy(self.control.path, os.path.join(folder, name + b".jsonl"))
            set_mtime(os.path.join(folder, name + b".jsonl"), self.ago(3))

        # When
        listing = self.dry_run()

        # Then
        self.assertLessEqual(len(listing.unreadable), len(names))
        self.assertGreaterEqual(sum(line.endswith("  unexpected file name") for line in listing.unreadable), 5,
                                listing.stdout)
        self.assertEqual([line for line in listing.unreadable if line.startswith(FORGED_ID)], [])

    def test_sessions_in_oddly_named_project_folders_are_listed(self):
        # Given
        repo = self.make_repo("api", [Commit(self.ago(4))])
        names = ["-", "--output=x", UNSAFE, f"x{FORGED_ROW}", os.fsdecode(b"\xff\xfe"), "[a-z]*", "x" * 255]
        transcripts = {name.encode("unicode_escape"): self.session(repo, project=name) for name in names}

        # When / Then
        self.assertAllReviewed(self.dry_run(), transcripts)

    def named_repos(self, names):
        """Return {name: session} for one repo of each name, with one commit by the user."""
        repos = {name: self.make_repo(name, [Commit(self.ago(4))]) for name in names}
        return {name: self.session(repo) for name, repo in repos.items()}

    def test_repo_names_reach_the_output_without_unsafe_characters_or_new_lines(self):
        # Given names that are options, that hold unsafe characters or a forged row, and one that isn't UTF-8.
        transcripts = self.named_repos(["-C", "--output=x", "--git-dir=x", f"red{UNSAFE}", f"x{FORGED_ROW}y",
                                        "x\u2028y\u2029z\x85w", "tab\tname", "50% {0} \\n"])
        not_utf8 = self.named_repos([os.fsdecode(b"raw\xff\xfe")])

        # When
        listing = self.dry_run()

        # Then
        self.assertAllReviewed(listing, {name.encode("unicode_escape"): each for name, each in transcripts.items()})
        self.assertListed(listing, {"not utf-8": each for each in not_utf8.values()})

    def test_the_c_locale_lists_names_it_cannot_write(self):
        # Given
        self.named_repos(["r\u00e9po-\u65e5\u672c", os.fsdecode(b"raw\xff")])

        # When
        listing = self.dry_run(LANG="C", LC_ALL="C", PYTHONCOERCECLOCALE="0", PYTHONUTF8="0")

        # Then
        self.assertEqual(listing.rows.keys(), self.short_ids)

    def test_damaged_repos_with_hostile_names_never_pass_git_messages_on_unfiltered(self):
        # Given repos git refuses with a message that quotes the path, the setting or the ref.
        broken = {}
        for number, damage in enumerate((self.break_config, self.break_head, self.break_ref, self.break_objects,
                                         self.break_git_file, self.leave_empty)):
            repo = self.make_repo(f"bad{number}{UNSAFE}{FORGED_ROW}", [Commit(self.ago(4))])
            damage(repo)
            broken[damage.__name__] = self.session(repo)
        bare = self.src / "bare"
        self.git(self.src, "init", "-q", "--bare", str(bare))
        broken["bare"] = self.session(bare)

        # When / Then
        self.assertListed(self.dry_run(), broken)

    def break_config(self, repo):
        self.add_config(repo, f"[core\x1b[31m\r\n{FORGED_ROW}")

    def break_head(self, repo):
        (repo / ".git" / "HEAD").write_text(f"ref: refs/heads/{UNSAFE}\n", encoding="utf-8")

    def break_ref(self, repo):
        (repo / ".git" / "refs" / "heads" / "broken").write_bytes(b"\x1b[31mnot a sha\n")

    def break_objects(self, repo):
        for path in (repo / ".git" / "objects").rglob("*"):
            if path.is_file():
                path.chmod(0o644)
                path.write_bytes(b"\x1b[31mnot an object")

    def break_git_file(self, repo):
        shutil.rmtree(repo / ".git")
        (repo / ".git").write_text(f"gitdir: /missing/{UNSAFE}\n", encoding="utf-8")

    def leave_empty(self, repo):
        shutil.rmtree(repo / ".git")
        self.git(repo, "init", "-q", "-b", "main")

    def test_shas_in_commit_output_are_only_compared(self):
        # Given a repo with one commit by someone else, and output that names an option, a revision or too few digits.
        repo = self.make_repo("api", [Commit(self.ago(4), OTHER)])
        sha = self.git(repo, "rev-parse", "HEAD").decode().strip()
        shown = ["--output=x", "--all", "HEAD", "@{-1}", "main", "HEAD~0", "", sha[0], sha[:3], "[0-9a-f]*", ".......",
                 "0" * 100000, sha[:7] + "zz"]
        transcripts = {text[:20]: self.session(repo, self.prints(f"[main {text}] Change the data\n 1 file changed\n"))
                       for text in shown}
        real = self.session(repo, self.prints(f"[main {sha[:7]}] Change the data\n"))

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdict(listing, real, WOULD_REVIEW)
        for case, transcript in transcripts.items():
            with self.subTest(shown=case):
                self.assertVerdict(listing, transcript, NO_COMMITS)

    def prints(self, text):
        def fill(transcript):
            transcript.tool_use("Bash", {"command": "git commit -m x"}, self.ago(4), "/")
            transcript.tool_result(text, self.ago(4), "/")
        return fill

    def test_text_made_to_slow_a_pattern_down_does_not(self):
        # Given 300 KB of what a pattern for each kind of line could try again and again.
        many = 300000
        prompt = "Improvement loop discussion of item "
        discussed = [prompt + "(a+)+$.", prompt + "1" * many + ".", prompt + "1 " * (many // 2), prompt * 8000,
                     prompt + "7" + "." * many, prompt + UNSAFE + "."]
        commands = ["improve answer " * 20000, "improve" + " " * many + "x", "improve answer " + "1" * many + "x",
                    "improve answer (a+)+$", "improve answer [", "/" * many, "a/" * (many // 2) + "improve"]
        results = ["[" * many, "[" + "a " * (many // 2), "[main " + "0" * many, "[main 0000000" + " " * many,
                   "[a 0000000] " * 20000, "\n[" * (many // 2)]
        typed = ["<command-name>" * 20000, "<command-name>/" + "a" * many, "<command-name>/" + "a:" * (many // 2),
                 "<command-name>" + " " * many, "<command-message>x</command-message>" * 8000]
        trailer = b"Change\n\n" + b"Co-Authored-By: " * 15000 + b"\n" + b" " * many + b"\nCo-Authored-By:" + b"a" * many
        repo = self.make_repo("api", [Commit(self.ago(4)), Commit(self.ago(4), OTHER, message=trailer)])

        def fill(transcript):
            for text in (*discussed, *typed):
                transcript.user(text, self.ago(4), repo)
            for command in commands:
                transcript.tool_use("Bash", {"command": command}, self.ago(4), repo)
            for text in results:
                transcript.tool_result(text, self.ago(4), repo)

        transcript = self.session(repo, fill)

        # When
        listing = self.dry_run(seconds=20)

        # Then
        self.assertVerdict(listing, transcript, WOULD_REVIEW)
        self.assertLess(listing.seconds, 10)


class CommitTests(HostileSessionsTestCase):
    """Commits come from anyone, and the user's git settings can change what git prints about them."""

    def test_odd_commits_are_counted_by_their_real_author(self):
        # Given one repo for each odd commit.
        named = f"Loop{UNSAFE}\x1f\x1e\x1d\x01\t|Tester".replace("\r", "").encode()
        commits = {
            "control characters": (Commit(self.ago(4), name=named, message=f"{UNSAFE}\x1f\x1e\n\n{UNSAFE}\n".encode()),
                                   (0, 1, 0)),
            "bytes that aren't utf-8": (Commit(self.ago(4), name=b"\xff\xfe", message=b"\xff\xfe\xc3\x28"), (0, 1, 0)),
            "no message": (Commit(self.ago(4), message=b""), (0, 1, 0)),
            "no name": (Commit(self.ago(4), name=b""), (0, 1, 0)),
            "many lines": (Commit(self.ago(4), message=b"x\n" * 200000), (0, 1, 0)),
            "model trailer": (Commit(self.ago(4), message=UNSAFE.encode() + MODEL_TRAILER), (1, 0, 0)),
        }
        transcripts = {case: self.session(self.make_repo(case, [commit])) for case, (commit, _) in commits.items()}
        encoded = {name: self.session(self.make_repo(f"encoding-{number}", [
            Commit(self.ago(4)), Commit(self.ago(4), encoding=name, message=b"caf\xe9\n")]))
            for number, name in enumerate((b"ISO-8859-1", b"UTF-16", b"UTF-7", b"none\x1b[31m", b"-x"))}

        # When
        listing = self.dry_run()

        # Then
        self.assertAllReviewed(listing, {**transcripts, **encoded})
        for case, (_, expected) in commits.items():
            with self.subTest(case=case):
                self.assertEqual(self.counts(listing, transcripts[case]), expected)

    def test_commits_dated_outside_the_window_do_not_count(self):
        # Given commits whose committer date is fine and whose author date isn't.
        author = b"Loop Tester <" + USER.encode() + b"> "
        dates = {"before 1970": b"-86400 +0000", "overflow": b"9" * 40 + b" +0000", "no number": b"soon +0000",
                 "no date": b"", "huge zone": b"0 +99999999"}
        repos = {case: self.make_repo(case.replace(" ", "-"), [Commit(self.ago(100))]) for case in dates}
        for case, date in dates.items():
            self.raw_commit(repos[case], author + date)
        repos["far future"] = self.make_repo("future", [
            Commit(datetime(2099, 1, 1, tzinfo=timezone.utc), committed=self.ago(4))])
        repos["before the session"] = self.make_repo("before", [Commit(self.ago(100), committed=self.ago(4))])
        transcripts = {case: self.session(repo) for case, repo in repos.items()}
        headless = self.make_repo("headless", [Commit(self.ago(4))])
        self.raw_commit(headless, author=b"")
        no_author = self.session(headless)

        # When
        listing = self.dry_run()

        # Then
        for case, transcript in transcripts.items():
            with self.subTest(case=case):
                self.assertVerdict(listing, transcript, NO_COMMITS)
        self.assertListed(listing, {"no author": no_author})

    def test_an_empty_author_address_is_not_the_user_who_set_none(self):
        # Given one repo with no user.email anywhere, and one that sets it to nothing.
        self.sandbox.write_git_identity(identity=False)
        unset = self.make_repo("unset", [Commit(self.ago(4), email="")])
        empty = self.make_repo("empty", [Commit(self.ago(4), email="")], "[user]\n\temail =\n")
        transcripts = {"unset": self.session(unset), "empty": self.session(empty)}

        # When
        listing = self.dry_run()

        # Then
        for case, transcript in transcripts.items():
            with self.subTest(case=case):
                self.assertVerdict(listing, transcript, NO_COMMITS)

    def test_a_message_that_imitates_the_fields_of_a_commit_adds_none(self):
        # Given commits by someone else whose name and message hold the user's address between likely separators.
        now = str(int(self.ago(4).timestamp()))
        repos = {}
        separators = ("\n", "\x1f", "\x1e", "\x1d", "\x01", "\x02", "\t", "|", " ", "\n\n", "%x00")
        for number, separator in enumerate(separators):
            fields = separator.join(["", "a" * 40, USER, now, now, "Loop Tester", USER, "subject", ""])
            name = fields.replace("\n", " ").encode()
            repos[separator] = self.make_repo(f"imitation-{number}", [
                Commit(self.ago(4), OTHER, name=name, message=(fields * 3).encode())])
        nul = self.make_repo("imitation-nul", [Commit(self.ago(100), OTHER)])
        fields = b"\x00".join([b"", b"a" * 40, USER.encode(), now.encode(), USER.encode(), b"subject", b""])
        self.raw_commit(nul, f"M <{OTHER}> {now} +0000".encode(), message=b"x" + fields * 3)
        repos["nul"] = nul
        transcripts = {case: self.session(repo) for case, repo in repos.items()}

        # When
        listing = self.dry_run()

        # Then
        for case, transcript in transcripts.items():
            with self.subTest(separator=case):
                self.assertVerdict(listing, transcript, NO_COMMITS)

    def test_grep_settings_do_not_make_the_loops_own_commits_count(self):
        # Given a commit by the user that the loop marked, under each setting that changes what a pattern means.
        settings = {"fixed": "patternType = fixed", "perl": "patternType = perl", "basic": "patternType = basic",
                    "extended": "extendedRegexp = true", "plain": "lineNumber = false"}
        marked = b"Update the pin\n\nImprovement-Loop: pin\n"
        repos = {case: self.make_repo(case, [Commit(self.ago(4), message=marked)], f"[grep]\n\t{line}\n")
                 for case, line in settings.items()}
        transcripts = {case: self.session(repo) for case, repo in repos.items()}

        # When
        listing = self.dry_run()

        # Then
        for case, transcript in transcripts.items():
            with self.subTest(case=case):
                self.assertVerdict(listing, transcript, NO_COMMITS)
        filtered = self.git(repos["fixed"], "log", "--all", "--invert-grep", "--grep=^Improvement-Loop", "--format=%H")
        self.assertNotEqual(filtered, b"", "the setting doesn't defeat git's own filter")

    def test_a_mailmap_changes_no_commits_author(self):
        # Given a .mailmap that makes someone else the user, and one that makes the user someone else.
        lines = {"theirs": f"Loop Tester <{USER}> <{OTHER}>\n", "mine": f"Mallory <{OTHER}> <{USER}>\n"}
        authors = {"theirs": OTHER, "mine": USER}
        transcripts = {}
        for case, line in lines.items():
            repo = self.make_repo(case, [Commit(self.ago(4), authors[case], files={".mailmap": line.encode()})],
                                  "[log]\n\tmailmap = true\n", checkout=True)
            transcripts[case] = self.session(repo)
            self.assertNotEqual(self.git(repo, "log", "--format=%ae"), self.git(repo, "log", "--format=%aE"))

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdict(listing, transcripts["theirs"], NO_COMMITS)
        self.assertVerdict(listing, transcripts["mine"], WOULD_REVIEW)

    def test_output_settings_change_neither_labels_nor_follow_ups(self):
        # Given settings that change how git writes ids, dates, encodings, colors and paths, and a changed file whose
        # name git would quote, outside the folder the session worked in.
        settings = ("[log]\n\tdate = format:%H\n\tdecorate = full\n\tshowRoot = false\n\tabbrevCommit = true\n"
                    "\tfollow = true\n[format]\n\tpretty = oneline\n[i18n]\n\tlogOutputEncoding = UTF-16\n"
                    "[core]\n\tquotePath = true\n\tabbrev = {}\n[color]\n\tui = always\n"
                    "[diff]\n\trelative = true\n\tnoprefix = true\n\trenames = copies\n")
        path = "d\u00e9 \"quoted\"\u65e5.txt"
        reviewed, labelled = {}, {}
        for abbreviation in ("4", "40"):
            repo = self.make_repo(f"settings-{abbreviation}", [
                Commit(self.ago(4.5), files={path: b"one\n", "sub/x": b"x\n"}, message=b"Add" + MODEL_TRAILER),
                Commit(self.ago(4), files={"other.txt": b"one\n"}),
                Commit(self.ago(1), OTHER, files={path: b"two\n"}),
            ], checkout=True)
            sha = self.git(repo, "rev-parse", "HEAD~1").decode()[:7]
            self.add_config(repo, settings.format(abbreviation))
            labelled[abbreviation] = self.session(
                repo, lambda transcript, sha=sha: transcript.tool_result(f"[main {sha}] x", self.ago(4), "/"))
            reviewed[abbreviation] = self.reviewed_session(repo / "sub")

        # When
        listing = self.dry_run()

        # Then
        for abbreviation in ("4", "40"):
            with self.subTest(abbreviation=abbreviation):
                self.assertVerdict(listing, labelled[abbreviation], WOULD_REVIEW)
                self.assertEqual(self.counts(listing, labelled[abbreviation]), (2, 0, 1))
                self.assertVerdict(listing, reviewed[abbreviation], FOLLOW_UP)


class DamagedStateTests(HostileSessionsTestCase):
    """scan.json and notes.jsonl can hold anything, and can be something other than a file."""

    def setUp(self):
        super().setUp()
        self.scan = self.state / "scan.json"

    def healthy_sessions(self, count):
        repo = self.make_repo("api", [Commit(self.ago(4))])

        def fill(transcript):
            transcript.user(typed_command("implementation-post-mortem"), self.ago(4), repo)
            transcript.user("Improvement loop discussion of item 7. Explain it.", self.ago(4), repo)
            transcript.tool_result("[main abc1234] x", self.ago(4), repo)

        return [self.session(repo, fill) for _ in range(count)]

    def test_a_scan_file_that_is_not_a_cache_is_read_past(self):
        # Given
        self.healthy_sessions(2)
        healthy = self.dry_run()
        contents = {"not json": b"\x00\xff{", "empty": b"", "a list": b"[1, 2]", "a number": b"7", "null": b"null",
                    "nested": b"[" * 200000, "nested in an object": b'{"entries":' * 100000,
                    "a huge number": b'{"schema":' + b"9" * 10000 + b"}"}

        for case, content in contents.items():
            with self.subTest(case=case):
                self.scan.write_bytes(content)

                # When / Then
                self.assertEqual(self.dry_run().stdout, healthy.stdout)

    def test_scan_entries_of_the_wrong_shape_are_read_again(self):
        # Given a saved scan in which each session's entry has another of its values replaced by one of another type, in
        # as many rounds as an entry needs to have each of its values replaced once.
        transcripts = self.healthy_sessions(24)
        healthy = self.dry_run()
        text = self.scan.read_text(encoding="utf-8")
        count = len(entry_damages(json.loads(text), transcripts[0]))
        self.assertGreater(count, 4, "too little of an entry can be damaged to show anything")

        for first in range(0, count, len(transcripts)):
            saved = json.loads(text)
            for number, transcript in enumerate(transcripts, first):
                damages = entry_damages(saved, transcript)
                self.assertEqual(len(damages), count, "the sessions' entries differ in shape")
                for parent, name, replacement in damages[number:number + 1]:
                    parent[name] = replacement
            self.scan.write_text(json.dumps(saved), encoding="utf-8")

            # When / Then
            with self.subTest(first=first):
                self.assertEqual(self.dry_run().stdout, healthy.stdout)

    def test_transcripts_that_are_no_longer_listed_leave_the_scan(self):
        # Given a saved scan of three sessions, of which one is then deleted and one is older than seven days.
        kept, deleted, aged = self.healthy_sessions(3)
        self.dry_run()
        saved = json.loads(self.scan.read_text(encoding="utf-8"))
        for transcript in (kept, deleted, aged):
            saved_entry(saved, transcript)
        deleted.path.unlink()
        set_mtime(aged.path, self.ago(8 * 24))

        # When
        listing = self.dry_run()

        # Then
        self.assertEqual(listing.rows.keys(), {self.control.short_id, kept.short_id})
        text = self.scan.read_text(encoding="utf-8")
        saved_entry(json.loads(text), kept)
        for transcript in (deleted, aged):
            self.assertNotIn(transcript.session_id, text)

    def test_an_unusable_install_time_counts_as_missing(self):
        """R2-29, with the message of R2-2."""
        config = self.state / "config.toml"
        healthy = config.read_text(encoding="utf-8")
        for value in ("0001-01-01T00:00:00", "10:00:00", "7", '"yesterday"', "[]"):
            with self.subTest(installed_at=value):
                # Given a TOML value: the first is a date and time that Python can't convert, the others are none.
                config.write_text(re.sub("installed_at = .*", f"installed_at = {value}", healthy), encoding="utf-8")

                # When
                result, _ = self.checked_run(RUN_SECONDS, None, (), {})

                # Then
                self.assertNotIn(b"Traceback", result.stderr, result.stderr.decode())
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn(b"the loop hasn't recorded when it was installed; run improve once, then try again",
                              result.stderr)
                self.assertEqual(result.stdout, b"")

    def test_hostile_text_in_a_scan_entry_reaches_neither_the_output_nor_a_path(self):
        # Given a saved scan whose strings, except the control's, are options, escapes and rows.
        transcripts = self.healthy_sessions(3)
        self.dry_run()
        saved = json.loads(self.scan.read_text(encoding="utf-8"))
        for transcript, text in zip(transcripts, (f"/tmp/{UNSAFE}{FORGED_ROW}", "--output=x", "\ud800\x00")):
            holder, key = saved_entry(saved, transcript)
            for parent, name in value_places(holder, key):
                if isinstance(parent[name], str):
                    parent[name] = text
        self.scan.write_text(json.dumps(saved), encoding="utf-8")

        # When / Then
        self.assertListed(self.dry_run(), dict(enumerate(transcripts)))

    def test_a_scan_file_that_is_a_link_or_a_fifo_is_never_written_through(self):
        # Given; `dry_run` compares the file the link leads to.
        victim = self.sandbox.home / "victim"
        victim.write_text("original\n", encoding="utf-8")
        cases = {"a link": lambda: self.scan.symlink_to(victim),
                 "a link to nothing": lambda: self.scan.symlink_to(self.sandbox.home / "missing"),
                 "a link to an endless file": lambda: self.scan.symlink_to("/dev/zero"),
                 "a fifo": lambda: os.mkfifo(self.scan)}

        for case, make in cases.items():
            with self.subTest(case=case):
                self.scan.unlink(missing_ok=True)
                make()

                # When / Then
                self.dry_run(seconds=15, memory=SMALL_MEMORY)

    @unittest.skipIf(os.geteuid() == 0, "root writes everywhere")
    def test_a_scan_that_cannot_be_saved_still_lists_and_says_so(self):
        # Given a folder in its place, and then a state directory that can't be written.
        self.scan.mkdir()
        blocked = self.dry_run()
        self.scan.rmdir()
        self.state.chmod(0o500)
        self.addCleanup(self.state.chmod, 0o700)

        # When
        read_only = self.dry_run()

        # Then
        self.assertNotEqual(blocked.stderr, "")
        self.assertNotEqual(read_only.stderr, "")

    def test_damaged_notes_leave_every_session_listed(self):
        # Given notes that aren't notes, and one damaged note for each of several sessions.
        for line in (b"\xff\x00\xfe", b"[]", b"7", b"null", b'"x"', b"[" * 200000, b"", b'{"session": 7}',
                     b'{"session": ["x"], "verdict": {}}', b'{"run_started": ' + b"9" * 10000 + b"}"):
            self.add_note(line)
        repo = self.make_repo("api", [Commit(self.ago(4))])
        early = self.ago(4.5)
        fields = {
            "no zone": {"run_started": early.replace(tzinfo=None).isoformat()},
            "huge number": {"run_started": 10 ** 4000, "at": 10 ** 4000}, "infinite": {"run_started": float("inf")},
            "words": {"run_started": "yesterday"}, "no time": {}, "null": {"run_started": None},
            "list": {"run_started": [early.isoformat()], "reviewed_through": {}},
            "year 1": {"run_started": "0001-01-01T00:00:00+14:00"},
            "year 9999": {"reviewed_through": "9999-12-31T23:59:59-14:00"},
            "unsafe": {"run_started": UNSAFE, "run": UNSAFE, "verdict": UNSAFE},
            "commits": {"run_started": early.isoformat(), "commits": [7, {"sha": "--output=x", "repo": 7}, None]},
            "verdict": {"run_started": early.isoformat(), "verdict": ["failed"], "run": 7},
        }
        transcripts = {case: self.session(repo) for case in fields}
        for case, transcript in transcripts.items():
            self.add_note({"session": transcript.session_id, "verdict": "clean", "run": "review", **fields[case]})
        with open(self.state / "notes.jsonl", "ab") as handle:
            handle.write(b'{"session": "cut o')

        # When / Then
        self.assertListed(self.dry_run(), transcripts)

    def test_a_fifo_in_place_of_the_notes_does_not_hold_the_command(self):
        # Given
        os.mkfifo(self.state / "notes.jsonl")

        # When
        result, _ = self.checked_run(15, None, (), {})

        # Then whether it lists or refuses is open, but it ends and says one of the two.
        self.assertNotIn(b"Traceback", result.stderr)
        self.assertNotIn(b"unknown argument", result.stderr)
        self.assertTrue(CONTROL_ID[:8].encode() in result.stdout or b"notes.jsonl" in result.stderr, result.stderr)


def saved_entry(saved, transcript):
    found = find_entry(saved, str(transcript.path))
    if found is None:
        raise AssertionError("scan.json does not name the transcript's path, as section 7.3 of the design says it does")
    return found


def find_entry(value, path):
    """Return (container, key) of the saved entry for a transcript, wherever scan.json keeps its entries."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key == path or (isinstance(child, dict) and path in child.values()):
                return value, key
    children = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    for child in children:
        found = find_entry(child, path) if isinstance(child, (dict, list)) else None
        if found:
            return found
    return None


def value_places(holder, key):
    """Return (container, key) for every value inside an entry that isn't null, containers before what they hold."""
    places, pending = [], [holder[key]]
    while pending:
        container = pending.pop(0)
        names = list(container) if isinstance(container, dict) else range(len(container))
        for name in names:
            if container[name] is not None:
                places.append((container, name))
            if isinstance(container[name], (dict, list)):
                pending.append(container[name])
    return places


def entry_damages(saved, transcript):
    """Return (container, key, replacement) for every value inside a transcript's entry but its size and time, which
    decide whether the entry is used at all, and then for the entry itself."""
    holder, key = saved_entry(saved, transcript)
    status = transcript.path.stat()
    kept = (status.st_size, status.st_mtime, status.st_mtime_ns)  # A tuple, since a value can be a list or an object.
    damages = [(parent, name, of_another_type(parent[name])) for parent, name in value_places(holder, key)
               if parent[name] not in kept]
    return [*damages, (holder, key, "\x1b[31m")]


def of_another_type(value):
    return 7 if isinstance(value, (str, list, dict)) else "\x1b[31m"


def store_commit(repo, text):
    """Write a commit object as git stores it, whatever its header holds, and return its id."""
    stored = b"commit %d\x00%s" % (len(text), text)
    sha = hashlib.sha1(stored).hexdigest()
    path = repo / ".git" / "objects" / sha[:2] / sha[2:]
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(zlib.compress(stored, 1))
    return sha


class LimitTests(HostileSessionsTestCase):
    """R2-14: at each limit everything is read; one past it, the session is still listed and a note says so."""

    def assertNoted(self, listing, at_limit, above):
        self.assertEqual(self.notes_of(listing, at_limit), [], listing.stdout)
        self.assertTrue(self.notes_of(listing, above), listing.stdout)

    def test_the_65th_folder_of_a_session_is_not_read(self):
        # Given the only repo in the 64th or the 65th folder.
        repo = self.make_repo("api", [Commit(self.ago(4))])
        folders = [self.src / "many" / f"{number:02}" for number in range(64)]
        for folder in folders:
            folder.mkdir(parents=True)

        def visit(count):
            def fill(transcript):
                for folder in folders[1:count]:
                    transcript.user("Look here.", self.ago(4), folder)
            return fill

        at_limit, above = (self.session_ending_in(folders[0], repo, visit(count)) for count in (63, 64))

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdict(listing, at_limit, WOULD_REVIEW)
        self.assertVerdict(listing, above, NO_REPO)
        self.assertNoted(listing, at_limit, above)

    def session_ending_in(self, first, last, fill):
        def fill_then_move(transcript):
            fill(transcript)
            transcript.user("Now here.", self.ago(4), last)
        return self.session(first, fill_then_move)

    def test_shas_post_mortems_and_discussions_past_the_limit_are_left_out(self):
        # Given
        repo = self.make_repo("api", [Commit(self.ago(4))])

        def shas(transcript, count):
            text = "".join(f"[main {number:07x}] x\n" for number in range(count))
            transcript.tool_result(text, self.ago(4), repo)

        def post_mortems(transcript, count):
            for _ in range(count):
                transcript.user(typed_command("implementation-post-mortem"), self.ago(4), repo)

        def discussions(transcript, count):
            for number in range(count):
                transcript.user(f"Improvement loop discussion of item {number}. Explain it.", self.ago(4), repo)
                transcript.tool_use("Bash", {"command": f"improve answer {number} yes"}, self.ago(4), repo)
                transcript.user("Back to the data.", self.ago(4), repo)  # So no two ranges touch.

        cases = {"shas": (shas, 1000), "post-mortem": (post_mortems, 100), "left out": (discussions, 100)}
        sessions = {case: [self.session(repo, lambda transcript, add=add, count=count: add(transcript, count))
                           for count in (limit, limit + 1)] for case, (add, limit) in cases.items()}

        # When
        listing = self.dry_run()

        # Then
        for case, (at_limit, above) in sessions.items():
            with self.subTest(case=case):
                self.assertVerdict(listing, above, WOULD_REVIEW)
                self.assertNoted(listing, at_limit, above)
        for case in ("post-mortem", "left out"):
            for transcript in sessions[case]:
                self.assertEqual(len(self.lines_after(listing, transcript, case)), 100)

    def flooded_session(self, name, committer_lines, printed):
        """A session in a repo where the user made one commit, and a remote branch holds 1,100 by someone else, whose
        header ends with `committer_lines` and whose committer date git prints as `printed`. They are written as git
        stores them, since one git command for each would take seconds."""
        repo = self.make_repo(name, [Commit(self.ago(4))])
        tree = self.git(repo, "rev-parse", "HEAD^{tree}").strip()
        # In UTF-7 a plus sign starts an encoded character, so the time zone has a minus sign.
        authored = b"M <%s> %d -0000" % (OTHER.encode(), int(self.ago(4).timestamp()))
        parent = b""
        for _ in range(1100):
            text = b"tree %s\n%sauthor %s\n%s\n\nFlood\n" % (tree, parent, authored, committer_lines)
            sha = store_commit(repo, text)
            parent = b"parent %s\n" % sha.encode()
        self.git(repo, "update-ref", "refs/remotes/origin/flood", sha)
        newest = self.git(repo, "log", "--all", "--max-count=1000", "--format=%ae %ct").decode().splitlines()
        self.assertEqual({line.rstrip() for line in newest}, {f"{OTHER} {printed}".rstrip()},
                         "the flood does not push the user's commit out, or git prints another date")
        return self.session(repo)

    def assertFloodsNoted(self, floods):
        listing = self.dry_run()
        self.assertListed(listing, floods)
        for case, transcript in floods.items():
            with self.subTest(case=case):
                self.assertTrue(self.notes_of(listing, transcript), listing.stdout)

    def test_a_flood_of_commits_leaves_a_note_whatever_date_git_prints(self):
        """R2-31."""
        # Given a flood dated in the future, one whose date git can't read, and one that git sorts by the first of two
        # dates and prints the second of.
        floods = {
            "future": self.flooded_session("future", b"committer M <o@x> 4070908800 +0000", "4070908800"),
            "unreadable": self.flooded_session("unreadable", b"committer M <o@x> -5 +0000", ""),
            "two dates": self.flooded_session(
                "two-dates", b"committer M <o@x> 4070908800 +0000\ncommitter M <o@x> 1 +0000", "1"),
        }

        # When / Then
        self.assertFloodsNoted(floods)

    def test_a_flood_of_commits_leaves_a_note_when_their_encoding_changes_the_date(self):
        """R2-31. git sorts by the header as it is stored, and prints it converted."""
        # Given a committer name that holds, in UTF-7, a line break and a whole committer line dated 1.
        self.skip_without_utf7()
        committer = b"committer M+AAo-committer Z +ADw-z+AD4- 1 -0000+AAo-x <o@x> 4070908800 -0000\nencoding UTF-7"

        # When / Then
        self.assertFloodsNoted({"utf-7": self.flooded_session("utf-7", committer, "1")})

    def skip_without_utf7(self):
        repo = self.make_repo("probe", [Commit(self.ago(4))])
        tree = self.git(repo, "rev-parse", "HEAD^{tree}").strip()
        person = b"M <o@x> 1000000000 -0000"
        header = b"tree %s\nauthor %s\ncommitter %s\nencoding UTF-7\n" % (tree, person, person)
        sha = store_commit(repo, header + b"\n+AGE-\n")
        if self.git(repo, "log", "-1", "--format=%s", sha).strip() != b"a":
            self.skipTest("this git can't convert UTF-7")

    def test_the_1001st_commit_of_a_repo_is_not_read(self):
        # Given
        start = self.ago(4)
        sessions = [self.session(self.make_repo(f"many-{count}", [
            Commit(start + timedelta(seconds=number)) for number in range(count)])) for count in (1000, 1001)]

        # When
        listing = self.dry_run()

        # Then
        for transcript in sessions:
            self.assertVerdict(listing, transcript, WOULD_REVIEW)
            self.assertEqual(self.counts(listing, transcript), (0, 1000, 0))
        self.assertNoted(listing, *sessions)


if __name__ == "__main__":
    unittest.main()
