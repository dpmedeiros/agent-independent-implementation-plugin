"""Reading what selection needs from a Claude Code transcript (section 7.3 of the design).

A transcript is untrusted: every field is text from a web page, a file or a tool, and the file can be a link, a FIFO,
endless, damaged, or growing while it is read. So a file is opened without following a link or waiting for a writer,
its type and size are read from the open descriptor, and it is streamed in chunks: a line over 16 MiB is skipped
without being held, and keeps its number (R2-14). A line that fails to parse is skipped; one bad line, folder or time
never stops the others (R2-19).
"""

from datetime import datetime, timezone
import errno
import itertools
import json
import os
from pathlib import Path
import re
import stat
from typing import NamedTuple

MIB = 1024 * 1024
MAX_TRANSCRIPT_BYTES = 256 * MIB
MAX_LINE_BYTES = 16 * MIB
MAX_FOLDERS, MAX_SHAS, MAX_POST_MORTEMS, MAX_DISCUSSIONS = 64, 1000, 100, 100
MAX_FOLDER_CHARACTERS = 4096
TEXT_LIMIT = 20000
CHUNK = MIB
SHA_TEXT = re.compile(r"[0-9a-f]{7,64}")
GIT_COMMIT_OUTPUT = re.compile(r"^\[[^\]\n]* ([0-9a-f]{7,64})\] ", re.MULTILINE)
COMMAND_TAGS = ("<command-name>", "<command-message>")
TYPED_COMMAND = re.compile(r"<command-name>/([A-Za-z0-9:._-]{1,100})</command-name>")
DISCUSSION_START = "Improvement loop discussion of item "
ITEM_NUMBER = re.compile(r"\d{1,12}(?!\d)")
IMPROVE_ANSWER = re.compile(r"\bimprove\s+answer\s+#?(\d{1,12})(?!\d)")
POST_MORTEM, ANALYST = "implementation-post-mortem", "post-mortem-analyst"
OPEN_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class Scan(NamedTuple):
    """What one transcript says, in the form `scan.json` keeps it.

    `first` and `last_work` are the transcript's own time texts: the earliest of any line with a time and a folder,
    and the latest of a `user` or `assistant` line ("" when there is none). `folders` are the distinct absolute
    `cwd`s in order, `shas` the short shas `git commit` printed, and `post_mortems` and `discussions` line numbers
    ([first line, last line] for a discussion). Each `more_*` flag and `long_lines` mean a limit was reached.
    """

    first: str
    last_work: str
    folders: list
    shas: list
    post_mortems: list
    discussions: list
    more_folders: bool
    more_shas: bool
    more_post_mortems: bool
    more_discussions: bool
    long_lines: bool


class Unreadable(Exception):
    """A transcript that can't be read; the message is the reason `improve review --dry-run` gives."""


# Times and folders


def parse_time(value: object) -> float | None:
    """Return a transcript or note time as seconds since the epoch, or None when it isn't one. A time with no zone is
    UTC. Anything Python can't convert, such as year 1 with an offset or an offset of 99 hours, is None."""
    if not isinstance(value, str) or not 0 < len(value) <= 64:
        return None
    try:
        moment = datetime.fromisoformat(value)
        return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).timestamp()
    except (ValueError, OverflowError, OSError):
        return None


def is_folder(value: object) -> bool:
    """Tell whether a `cwd` is an absolute path text that could name a directory: no NUL, no lone surrogate."""
    if not isinstance(value, str) or not 0 < len(value) <= MAX_FOLDER_CHARACTERS or not value.startswith("/"):
        return False
    try:
        os.fsencode(value)
    except UnicodeEncodeError:
        return False
    return "\0" not in value


def reason_of(error: OSError) -> str:
    if isinstance(error, PermissionError):
        return "permission denied"
    return error.strerror or "can't be read"


# Reading files


def read_regular_file(path: Path | str) -> bytes | None:
    """Return a regular file's content, or None when it is missing, a link, a FIFO, a device or unreadable. Never
    follows a link, never waits for a writer, and reads no more than the file's size when it was opened."""
    try:
        descriptor = os.open(path, OPEN_FLAGS)
    except OSError:
        return None
    try:
        status = os.fstat(descriptor)
        return read_bytes(descriptor, status.st_size) if stat.S_ISREG(status.st_mode) else None
    except OSError:
        return None
    finally:
        os.close(descriptor)


def read_bytes(descriptor: int, size: int) -> bytes:
    pieces, remaining = [], size
    while remaining > 0:
        piece = os.read(descriptor, min(CHUNK, remaining))
        if not piece:
            break
        pieces.append(piece)
        remaining -= len(piece)
    return b"".join(pieces)


def open_transcript(path: str) -> tuple[int, os.stat_result]:
    """Open a transcript and return its descriptor and status. Raises Unreadable, with the reason, for a link, a FIFO,
    a folder, a device, a file over 256 MiB or one the user may not read."""
    try:
        descriptor = os.open(path, OPEN_FLAGS)
    except OSError as error:
        raise Unreadable("not a regular file" if error.errno == errno.ELOOP else reason_of(error)) from None
    try:
        status = os.fstat(descriptor)
        if not stat.S_ISREG(status.st_mode):
            raise Unreadable("not a regular file")
        if status.st_size > MAX_TRANSCRIPT_BYTES:
            raise Unreadable("larger than 256 MiB")
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor, status


class Lines:
    """Cuts chunks into numbered lines. It holds at most one pending line, and drops a line over 16 MiB as it arrives,
    so a long line costs no memory and still takes its number."""

    def __init__(self):
        self.number = 1
        self.pending = bytearray()
        self.skipping = False

    def feed(self, chunk: bytes):
        """Yield (number, line) for each line the chunk ends; `line` is None for one that was over the limit."""
        *ended, partial = chunk.split(b"\n")
        for piece in ended:
            yield self.end_line(piece)
        if not self.skipping:
            self.pending += partial
            self.skipping = len(self.pending) > MAX_LINE_BYTES
            if self.skipping:
                self.pending.clear()

    def end_line(self, piece: bytes) -> tuple[int, bytes | None]:
        line = None if self.skipping else bytes(self.pending) + piece
        self.pending.clear()
        self.skipping = False
        self.number += 1
        return self.number - 1, line if line is not None and len(line) <= MAX_LINE_BYTES else None

    def last(self):
        """Yield the last line when the file doesn't end in a newline."""
        if self.skipping or self.pending:
            yield self.end_line(b"")


def numbered_lines(descriptor: int, size: int):
    """Yield (number, line) for each line of the first `size` bytes, counting every line, one that can't be parsed too.
    The size is the one read when the file was opened, so a file that grows is not followed."""
    lines, remaining = Lines(), size
    while remaining > 0:
        chunk = os.read(descriptor, min(CHUNK, remaining))
        if not chunk:
            break
        remaining -= len(chunk)
        yield from lines.feed(chunk)
    yield from lines.last()


# What a transcript holds


def names(value: object, name: str) -> bool:
    """Tell whether a skill or agent name is `name`, with or without a `plugin:` prefix."""
    return isinstance(value, str) and len(value) <= 200 and (value == name or value.endswith(":" + name))


def result_texts(content: object) -> list:
    """Return the texts of a tool result's content, which is a string or a list of blocks."""
    if isinstance(content, str):
        return [content]
    blocks = content if isinstance(content, list) else []
    return [block["text"] for block in blocks
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)]


class Reader:
    """Collects a transcript's lines into a Scan, a line at a time, in the order of the file."""

    def __init__(self):
        self.first = self.last_work = None  # (seconds, text)
        self.folders, self.shas, self.known_shas = [], [], set()
        self.post_mortems, self.discussions, self.open_discussions = [], [], {}
        self.more = {"folders": False, "shas": False, "post_mortems": False, "discussions": False}
        self.long_lines = False
        self.last_number = 0

    def feed(self, number: int, line: bytes | None) -> None:
        self.last_number = number
        if line is None:
            self.long_lines = True
        elif b'"timestamp"' in line and b'"cwd"' in line:
            self.read_entry(number, line)

    def read_entry(self, number: int, line: bytes) -> None:
        try:
            entry = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            return
        stamp = parse_time(entry.get("timestamp")) if isinstance(entry, dict) else None
        if stamp is None or not isinstance(entry.get("cwd"), str) or not entry["cwd"]:
            return
        self.add_time(stamp, entry["timestamp"], entry.get("type"))
        self.add_folder(entry["cwd"])
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if entry.get("type") == "user":
            self.read_user(number, content)
        elif entry.get("type") == "assistant" and isinstance(content, list):
            for block in content:
                self.read_tool_use(number, block)

    def add_time(self, stamp: float, text: str, line_type: object) -> None:
        if self.first is None or stamp < self.first[0]:
            self.first = (stamp, text)
        if line_type in ("user", "assistant") and (self.last_work is None or stamp > self.last_work[0]):
            self.last_work = (stamp, text)

    def add_folder(self, cwd: str) -> None:
        if not is_folder(cwd) or cwd in self.folders:
            return
        if len(self.folders) < MAX_FOLDERS:
            self.folders.append(cwd)
        else:
            self.more["folders"] = True

    def read_user(self, number: int, content: object) -> None:
        if isinstance(content, str):
            self.read_prompt(number, content)
            self.read_typed_command(number, content[:TEXT_LIMIT])
        blocks = content if isinstance(content, list) else []
        if blocks and isinstance(blocks[0], dict) and isinstance(blocks[0].get("text"), str):
            self.read_prompt(number, blocks[0]["text"])
        for block in blocks:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                self.read_result(result_texts(block.get("content")))

    def read_typed_command(self, number: int, text: str) -> None:
        typed = TYPED_COMMAND.search(text) if text.startswith(COMMAND_TAGS) else None  # A tag further on is a quote.
        if typed and names(typed.group(1), POST_MORTEM):
            self.add_post_mortem(number)

    def read_prompt(self, number: int, text: str) -> None:
        """A Discuss prompt opens a range that `improve answer <id>` or the end of the session closes (7.8)."""
        if not text.startswith(DISCUSSION_START):
            return
        item = ITEM_NUMBER.match(text, len(DISCUSSION_START), len(DISCUSSION_START) + 20)
        if item is None or item.group() in self.open_discussions:
            return
        if len(self.open_discussions) + len(self.discussions) >= MAX_DISCUSSIONS:
            self.more["discussions"] = True
        else:
            self.open_discussions[item.group()] = number

    def read_result(self, texts: list) -> None:
        """Keep the short shas that `git commit` printed in a tool result's text."""
        for text in texts:
            for found in itertools.islice(GIT_COMMIT_OUTPUT.finditer(text), MAX_SHAS + 1):
                self.add_sha(found.group(1))

    def add_sha(self, sha: str) -> None:
        if sha in self.known_shas:
            return
        if len(self.shas) < MAX_SHAS:
            self.shas.append(sha)
            self.known_shas.add(sha)
        else:
            self.more["shas"] = True

    def read_tool_use(self, number: int, block: object) -> None:
        is_call = isinstance(block, dict) and block.get("type") == "tool_use" and isinstance(block.get("input"), dict)
        if not is_call:
            return
        name, tool_input = block.get("name"), block["input"]
        if name == "Skill" and names(tool_input.get("skill"), POST_MORTEM):
            self.add_post_mortem(number)
        elif name in ("Agent", "Task") and names(tool_input.get("subagent_type"), ANALYST):
            self.add_post_mortem(number)
        elif name == "Bash" and isinstance(tool_input.get("command"), str):
            self.close_discussions(number, tool_input["command"][:TEXT_LIMIT])

    def close_discussions(self, number: int, command: str) -> None:
        if not self.open_discussions:
            return
        for answer in itertools.islice(IMPROVE_ANSWER.finditer(command), 20):
            start = self.open_discussions.pop(answer.group(1), None)
            if start is not None:
                self.discussions.append([start, number])

    def add_post_mortem(self, number: int) -> None:
        if len(self.post_mortems) < MAX_POST_MORTEMS:
            self.post_mortems.append(number)
        else:
            self.more["post_mortems"] = True

    def result(self) -> Scan | None:
        """Return the Scan, or None when no line had both a time and a folder. A discussion nobody answered ends at the
        session's last line."""
        if self.first is None:
            return None
        ranges = self.discussions + [[start, self.last_number] for start in self.open_discussions.values()]
        return Scan(self.first[1], self.last_work[1] if self.last_work else "", self.folders, self.shas,
                    self.post_mortems, sorted(ranges), self.more["folders"], self.more["shas"],
                    self.more["post_mortems"], self.more["discussions"], self.long_lines)


def work_time(line: bytes | None) -> float | None:
    """Return the time of a transcript line that is a `user` or `assistant` line with a time and a folder, as `Reader`
    reads them, else None."""
    if line is None or b'"timestamp"' not in line or b'"cwd"' not in line:
        return None
    try:
        entry = json.loads(line.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    if not isinstance(entry, dict) or entry.get("type") not in ("user", "assistant"):
        return None
    if not isinstance(entry.get("cwd"), str) or not entry["cwd"]:
        return None
    return parse_time(entry.get("timestamp"))


def began_of(path: str, since: str | None, through: str) -> float | None:
    """Return when a review's work began (W4): the earliest time of a `user` or `assistant` line later than `since`
    (None for a session never reviewed) and no later than `through`, the time the review reads to; None when there is
    none, as a follow-up may have. The transcript is read again with the limits of `scan_transcript`. Raises Unreadable
    when it can't be read or a bound isn't a time, so a failed read is never taken for a session with no work."""
    after, until = parse_time(since) if since else None, parse_time(through) if through else None
    if (since and after is None) or (through and until is None):
        raise Unreadable("a time the review reads from or to isn't a time")
    descriptor, status = open_transcript(path)
    try:
        times = (work_time(line) for _number, line in numbered_lines(descriptor, status.st_size))
        return min((at for at in times if at is not None and (after is None or at > after)
                    and (until is None or at <= until)), default=None)
    except OSError as error:
        raise Unreadable(reason_of(error)) from None
    finally:
        os.close(descriptor)


def scan_transcript(descriptor: int, size: int) -> Scan:
    """Read a transcript and return its Scan. Raises Unreadable when no line has a time and a folder."""
    reader = Reader()
    try:
        for number, line in numbered_lines(descriptor, size):
            reader.feed(number, line)
    except OSError as error:
        raise Unreadable(reason_of(error)) from None
    scan = reader.result()
    if scan is None:
        raise Unreadable("no line with a time and a folder")
    return scan
