"""Synthetic Claude Code transcripts, in the shapes that docs/design/improvement-loop-redesign.md records."""

from datetime import timezone
import json
import os
from pathlib import Path
import uuid

VERSION = "2.1.358"


def transcript_time(at):
    """Format an aware datetime as transcripts do: UTC, with milliseconds."""
    if at.tzinfo is None:
        raise ValueError("a transcript time needs a time zone")
    moment = at.astimezone(timezone.utc)
    return f"{moment:%Y-%m-%dT%H:%M:%S}.{moment.microsecond // 1000:03d}Z"


def typed_command(name, args=""):
    """The content of the `user` line that Claude Code writes when the user types /name."""
    return (
        f"<command-name>/{name}</command-name>\n<command-message>{name}</command-message>\n"
        f"<command-args>{args}</command-args>"
    )


class Transcript:
    """One session's transcript. Each method that adds a line returns that line's 1-based number.

    Nothing is on disk until write().
    """

    def __init__(self, claude_dir, session_id=None, project="-home-user-src-api"):
        self.session_id = session_id or str(uuid.uuid4())
        self.short_id = self.session_id[:8]
        self.folder = Path(claude_dir) / "projects" / project
        self.path = self.folder / f"{self.session_id}.jsonl"
        self.lines = []
        self.last_uuid = None
        self.last_tool_use_id = "toolu_none"

    def raw(self, bytes_line):
        """Add a line exactly as given, without its newline."""
        self.lines.append(bytes_line)
        return len(self.lines)

    def add(self, fields):
        return self.raw(json.dumps(fields).encode("utf-8"))

    def stamped(self, line_type, at, cwd, sidechain=False, **fields):
        """The fields that every user, assistant, attachment and system line carries."""
        line_uuid = str(uuid.uuid4())
        line = {
            "parentUuid": self.last_uuid,
            "isSidechain": sidechain,
            "type": line_type,
            **fields,
            "uuid": line_uuid,
            "timestamp": transcript_time(at),
            "cwd": str(cwd),
            "sessionId": self.session_id,
            "entrypoint": "cli",
            "version": VERSION,
            "gitBranch": "main",
        }
        self.last_uuid = line_uuid
        return line

    def user(self, text, at, cwd):
        return self.add(self.stamped("user", at, cwd, message={"role": "user", "content": text}))

    def assistant(self, text, at, cwd):
        return self.assistant_block({"type": "text", "text": text}, at, cwd)

    def tool_use(self, name, tool_input, at, cwd):
        self.last_tool_use_id = f"toolu_{uuid.uuid4().hex[:24]}"
        block = {"type": "tool_use", "id": self.last_tool_use_id, "name": name, "input": tool_input}
        return self.assistant_block(block, at, cwd)

    def assistant_block(self, block, at, cwd):
        return self.add(self.stamped("assistant", at, cwd, message={"role": "assistant", "content": [block]}))

    def tool_result(self, text, at, cwd):
        """Add the result of the latest tool call. `text` is a string, or a list of content blocks."""
        block = {"type": "tool_result", "tool_use_id": self.last_tool_use_id, "content": text}
        return self.add(self.stamped(
            "user", at, cwd, message={"role": "user", "content": [block]},
            toolUseResult={"stdout": text if isinstance(text, str) else "", "stderr": "", "interrupted": False},
        ))

    def attachment(self, attachment, at, cwd):
        return self.add(self.stamped("attachment", at, cwd, attachment=attachment))

    def bookkeeping(self, line_type, **fields):
        """Add a line with no timestamp or cwd, as `mode` and `ai-title` lines have none."""
        return self.add({"type": line_type, "sessionId": self.session_id, **fields})

    def write(self, last_activity=None):
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(b"".join(line + b"\n" for line in self.lines))
        if last_activity is not None:
            set_mtime(self.path, last_activity)
        return self.path

    def subagent(self, name, last_activity):
        """Write a subagent's transcript, holding one line, beside this session's."""
        folder = self.folder / self.session_id / "subagents"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"agent-{name}.jsonl"
        line = self.stamped(
            "user", last_activity, "/", sidechain=True, message={"role": "user", "content": "Look around."},
            agentId=name,
        )
        path.write_text(json.dumps(line) + "\n", encoding="utf-8")
        set_mtime(path, last_activity)
        return path


def set_mtime(path, at):
    os.utime(path, (at.timestamp(), at.timestamp()))
