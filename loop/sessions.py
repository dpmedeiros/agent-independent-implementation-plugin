"""Finding Claude Code transcripts and keeping what was read from them in `scan.json` (sections 7.1 and 7.3).

`scan.json` caches each transcript's result, keyed on the size and modification time read before the file was (R2-1).
It is untrusted: an entry that isn't exactly the shape this module writes is read again, never partly believed. The
file itself is read without following a link or waiting on a FIFO, and is replaced in one rename.
"""

import json
import os
from pathlib import Path
import re
from typing import NamedTuple

from loop import common
from loop.transcripts import (
    MAX_DISCUSSIONS, MAX_FOLDERS, MAX_POST_MORTEMS, MAX_SHAS, SHA_TEXT, Scan, is_folder, open_transcript,
    parse_time, read_regular_file, reason_of, scan_transcript,
)

RECENT_SECONDS = 7 * 24 * 3600
SESSION_FILE = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\.jsonl")
CACHE_SCHEMA = 1
CACHE_NAME = "scan.json"


class Candidate(NamedTuple):
    """A transcript found on disk: where it is, its session id, and when it or a subagent's transcript last changed."""

    path: str
    session_id: str
    activity: float


class Discovery(NamedTuple):
    """The recent transcripts, what couldn't be listed ((name, reason) pairs) and how many older ones there are."""

    candidates: list
    unreadable: list
    idle: int


# scan.json


def is_whole_number(value: object, minimum: int = 0) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and minimum <= value < 2 ** 62


def is_list_of(value: object, check, limit: int) -> bool:
    return isinstance(value, list) and len(value) <= limit and all(check(item) for item in value)


def is_sha(value: object) -> bool:
    return isinstance(value, str) and SHA_TEXT.fullmatch(value) is not None


def is_line_number(value: object) -> bool:
    return is_whole_number(value, 1)


def is_range(value: object) -> bool:
    return (isinstance(value, list) and len(value) == 2 and is_line_number(value[0]) and is_line_number(value[1])
            and value[0] <= value[1])


def is_valid_scan(scan: Scan) -> bool:
    flags = (scan.more_folders, scan.more_shas, scan.more_post_mortems, scan.more_discussions, scan.long_lines)
    return (parse_time(scan.first) is not None and (scan.last_work == "" or parse_time(scan.last_work) is not None)
            and is_list_of(scan.folders, is_folder, MAX_FOLDERS) and is_list_of(scan.shas, is_sha, MAX_SHAS)
            and is_list_of(scan.post_mortems, is_line_number, MAX_POST_MORTEMS)
            and is_list_of(scan.discussions, is_range, MAX_DISCUSSIONS)
            and all(isinstance(flag, bool) for flag in flags))


ENTRY_FIELDS = {"size", "mtime_ns", *Scan._fields}


def entry_of(scan: Scan, size: int, mtime_ns: int) -> dict:
    """Return a Scan as an entry of scan.json: its fields as plain JSON, with the size and time it was read at."""
    return {"size": size, "mtime_ns": mtime_ns, **scan._asdict()}


def is_same_number(value: object, expected: int) -> bool:
    """Tell whether a saved number is the integer expected: not a bool, which equals 0 and 1, and not a float."""
    return type(value) is int and value == expected


def cached_scan(entry: object, size: int, mtime_ns: int) -> Scan | None:
    """Return the Scan an entry of scan.json holds for a transcript of this size and time, or None unless the entry has
    exactly the fields `entry_of` writes, each of the right type: then the transcript is read again."""
    if not isinstance(entry, dict) or set(entry) != ENTRY_FIELDS:
        return None
    if not is_same_number(entry["size"], size) or not is_same_number(entry["mtime_ns"], mtime_ns):
        return None
    scan = Scan(*(entry[name] for name in Scan._fields))
    return scan if is_valid_scan(scan) else None


def load_cache(state: Path) -> dict:
    """Return scan.json's entries by transcript path, or {} when it is missing, a link, a FIFO or doesn't parse."""
    content = read_regular_file(state / CACHE_NAME)
    if content is None:
        return {}
    try:
        document = json.loads(content.decode("utf-8"))
    except (ValueError, RecursionError):
        return {}
    schema = document.get("schema") if isinstance(document, dict) else None
    entries = document.get("transcripts") if schema == CACHE_SCHEMA else None
    return entries if isinstance(entries, dict) else {}


def save_cache(state: Path, entries: dict, before: dict) -> str | None:
    """Replace scan.json in one rename when the entries changed. Return why it couldn't be saved, or None. No lock is
    needed: an entry depends only on its transcript, so two writers can only lose entries (R2-1)."""
    if entries == before:
        return None
    try:
        common.write_atomically(state / CACHE_NAME, json.dumps({"schema": CACHE_SCHEMA, "transcripts": entries}))
    except OSError as error:
        return reason_of(error)
    return None


def read_transcript(candidate: Candidate, cache: dict) -> tuple[Scan, dict]:
    """Return a transcript's Scan and its entry for scan.json: the cached one when the cache has the size and time of
    the file as opened, else a fresh read. The key is read from the open descriptor before any line (R2-1). Raises
    Unreadable with the reason."""
    descriptor, status = open_transcript(candidate.path)
    try:
        scan = cached_scan(cache.get(candidate.path), status.st_size, status.st_mtime_ns)
        if scan is None:
            scan = scan_transcript(descriptor, status.st_size)
    finally:
        os.close(descriptor)
    return scan, entry_of(scan, status.st_size, status.st_mtime_ns)


# Finding transcripts


def claude_directory(state: Path) -> Path:
    """Return the directory that holds `projects/`: the `claude_config_dir` file's value, `$CLAUDE_CONFIG_DIR` when the
    file doesn't exist, else `~/.claude` (R2-4). An empty file means `~/.claude`, and so does one that isn't a single
    absolute path."""
    content = read_regular_file(state / "claude_config_dir")
    if content is None:
        return directory_named(os.environ.get("CLAUDE_CONFIG_DIR", ""))
    return directory_named(content.decode("utf-8", "replace").removesuffix("\n"))


def directory_named(text: str) -> Path:
    if os.path.isabs(text) and "\n" not in text and "\0" not in text:
        return Path(text)
    return Path(os.environ.get("HOME") or Path.home()) / ".claude"


def activity_of(transcript: os.stat_result, project: str, name: str) -> float:
    """Return the latest modification time of a transcript and of the subagent transcripts beside it."""
    latest = transcript.st_mtime
    try:
        with os.scandir(os.path.join(project, name.removesuffix(".jsonl"), "subagents")) as entries:
            times = [entry.stat(follow_symlinks=False).st_mtime for entry in entries if entry.name.endswith(".jsonl")]
    except OSError:
        times = []
    return max([latest, *times])


class Finder:
    """Walks `<claude>/projects/<folder>/*.jsonl` and sorts each file into a recent candidate, an idle one, or one that
    can't be listed. Nothing here opens a transcript."""

    def __init__(self, now: float):
        self.now = now
        self.candidates, self.unreadable, self.idle = [], [], 0

    def visit_project(self, projects: str, folder: str) -> None:
        path = os.path.join(projects, folder)
        try:
            names_here = sorted(entry.name for entry in os.scandir(path) if entry.name.endswith(".jsonl"))
        except OSError as error:
            self.unreadable.append((folder, reason_of(error)))
            return
        for name in names_here:
            self.visit_file(path, name)

    def visit_file(self, project: str, name: str) -> None:
        try:
            status = os.lstat(os.path.join(project, name))
        except FileNotFoundError:
            return
        except OSError as error:
            self.unreadable.append((name[:8] if SESSION_FILE.fullmatch(name) else name, reason_of(error)))
            return
        if not SESSION_FILE.fullmatch(name):
            if self.now - status.st_mtime <= RECENT_SECONDS:
                self.unreadable.append((name, "unexpected file name"))
            return
        activity = activity_of(status, project, name)
        if self.now - activity > RECENT_SECONDS:
            self.idle += 1
        else:
            self.candidates.append(Candidate(os.path.join(project, name), name.removesuffix(".jsonl"), activity))


def discover(claude: Path, now: float) -> Discovery:
    """List the transcripts under `<claude>/projects/<folder>/` that were active in the last seven days, and count the
    older ones. A file with an unexpected name, `projects` and a project folder that can't be listed, a file that
    can't be examined and a link to a folder, which isn't followed, come back with a reason, a link that can't be
    followed with the system's; only something that doesn't exist is passed over. A link or FIFO named like a session
    is a candidate, and `read_transcript` says why it can't be read."""
    finder, projects = Finder(now), os.path.join(claude, "projects")
    folders, links = [], []
    try:
        with os.scandir(projects) as entries:
            for entry in entries:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        folders.append(entry.name)
                    elif entry.is_symlink() and entry.is_dir():
                        links.append((entry.name, "a link to a folder"))
                except FileNotFoundError:
                    pass
                except OSError as error:  # A link in a loop, or to where the user can't go (R2-28).
                    links.append((entry.name, reason_of(error)))
    except FileNotFoundError:
        pass
    except OSError as error:
        finder.unreadable.append(("projects", reason_of(error)))
    finder.unreadable += sorted(links)
    for folder in sorted(folders):
        finder.visit_project(projects, folder)
    return Discovery(finder.candidates, finder.unreadable, finder.idle)
