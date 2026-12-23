"""Print a compact, line-referenced digest of a saved Claude Code session transcript."""

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import IntEnum
import json
import os
from pathlib import Path
import re
import sys


DEFAULT_MAX_CHARS = 60000
GAP_SECONDS = 300
USER_LIMIT = 2000
HARNESS_LIMIT = 300
ASSISTANT_LIMIT = 800
CALL_LIMIT = 200
FAILURE_LIMIT = 500
SUBAGENT_FIELD_LIMIT = 100
SUBAGENT_SHARE = 4
CONTEXT_FIELDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
SESSION_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
# Control characters, including the C1 range that some terminals obey, and the Unicode line separators.
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
# Command output that the harness stores as a user entry. The tempered dot keeps a wrapper from absorbing the user's
# words between two wrappers of the same kind.
COMMAND_OUTPUT = re.compile(
    r"(?:\s*<(local-command-stdout|local-command-stderr|bash-stdout|bash-stderr)>(?:(?!</\1>).)*</\1>)+\s*",
    re.DOTALL,
)


class Refusal(Exception):
    """The request has no usable transcript or entry."""


class DropOrder(IntEnum):
    CALL = 0
    ASSISTANT = 1
    HARNESS = 2
    ESSENTIAL = 3


@dataclass
class Item:
    text: str
    drop_order: DropOrder


@dataclass
class Call:
    tool: str
    item: Item


@dataclass
class Usage:
    context: int
    output: int


@dataclass
class Session:
    skipped: int = 0
    conversation_entries: int = 0
    user_turns: int = 0
    compactions: int = 0
    failures: int = 0
    gaps: int = 0
    started: datetime | None = None
    ended: datetime | None = None
    requests: dict[str, Usage | None] = field(default_factory=dict)
    calls: dict[str, Call] = field(default_factory=dict)
    items: list[Item] = field(default_factory=list)

    def add_entry(self, line, entry):
        entry = unwrap_queued_message(entry)
        time = parse_time(entry.get("timestamp"))
        prefix = f"L{line} {time:%H:%M:%S}" if time else f"L{line}"
        kind = entry.get("type")

        if kind == "system" and entry.get("subtype") == "compact_boundary":
            self.compactions += 1
            self.add_item(f"{prefix} compaction", DropOrder.ESSENTIAL)
        elif kind in ("user", "assistant"):
            self.conversation_entries += 1
            self.track_time(prefix, time)
            add_message = self.add_user if kind == "user" else self.add_assistant
            add_message(prefix, entry)

    def add_item(self, text, drop_order):
        item = Item(clean(text), drop_order)
        self.items.append(item)
        return item

    def track_time(self, prefix, time):
        if time is None:
            return
        waited = int((time - self.ended).total_seconds()) if self.ended else 0
        if waited >= GAP_SECONDS:
            self.gaps += 1
            self.add_item(f"{prefix} gap: {waited} seconds", DropOrder.ESSENTIAL)
        self.started = min(self.started or time, time)
        self.ended = max(self.ended or time, time)

    def add_user(self, prefix, entry):
        content = object_at(entry, "message").get("content")
        for block in blocks_of(content):
            if block.get("type") == "tool_result" and block.get("is_error") is True:
                self.add_failure(prefix, block)

        text = text_of(content)
        if text and is_human(entry) and not COMMAND_OUTPUT.fullmatch(text):
            self.user_turns += 1
            self.add_item(f"{prefix} user: {shorten(text, USER_LIMIT)}", DropOrder.ESSENTIAL)
        elif text:
            self.add_item(f"{prefix} harness: {shorten(text, HARNESS_LIMIT)}", DropOrder.HARNESS)

    def add_failure(self, prefix, result):
        self.failures += 1
        call_id = result.get("tool_use_id")
        call = self.calls.get(call_id) if isinstance(call_id, str) else None
        if call:
            call.item.drop_order = DropOrder.ESSENTIAL

        tool = call.tool if call else "unknown"
        text = shorten_start(text_of(result.get("content")), FAILURE_LIMIT)
        self.add_item(f"{prefix} failed {tool}: {text}", DropOrder.ESSENTIAL)

    def add_assistant(self, prefix, entry):
        message = object_at(entry, "message")
        self.add_request(message)
        for block in blocks_of(message.get("content")):
            text = text_of([block])
            if text:
                self.add_item(f"{prefix} assistant: {shorten(text, ASSISTANT_LIMIT)}", DropOrder.ASSISTANT)
            elif block.get("type") == "tool_use":
                self.add_call(prefix, block)

    def add_request(self, message):
        """Key usage by message ID, because one response spans several entries that repeat it."""
        message_id = message.get("id")
        if isinstance(message_id, str):
            self.requests[message_id] = parse_usage(message.get("usage")) or self.requests.get(message_id)

    def add_call(self, prefix, block):
        tool = name_or_unknown(block.get("name"))
        arguments = json.dumps(block.get("input"), ensure_ascii=False, separators=(",", ":"))
        item = self.add_item(f"{prefix} call {tool}: {shorten(arguments, CALL_LIMIT)}", DropOrder.CALL)
        if isinstance(block.get("id"), str):
            self.calls[block["id"]] = Call(tool, item)

    def token_totals(self):
        usages = [usage for usage in self.requests.values() if usage]
        if not usages:
            return "unknown", "unknown"
        return sum(usage.context for usage in usages), sum(usage.output for usage in usages)

    def context_sizes(self):
        """Leave out empty contexts, which come from messages the harness wrote without a model request."""
        return [usage.context for usage in self.requests.values() if usage and usage.context]


def clean(text):
    return CONTROL.sub(" ", text)


def shorten(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + "…"


def shorten_start(text, limit):
    return text if len(text) <= limit else "…" + text[len(text) - limit + 1:]


def name_or_unknown(value):
    return clean(value) if isinstance(value, str) and value.strip() else "unknown"


def object_at(record, key):
    value = record.get(key)
    return value if isinstance(value, dict) else {}


def blocks_of(content):
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict)]


def text_of(content):
    texts = [block.get("text") for block in blocks_of(content) if block.get("type") == "text"]
    return "\n".join(text for text in texts if isinstance(text, str)).strip()


def is_human(entry):
    injected = entry.get("isMeta") or entry.get("isCompactSummary")
    return not injected and object_at(entry, "origin").get("kind", "human") == "human"


def unwrap_queued_message(entry):
    """Return a message queued while the agent worked as a user entry, and any other entry unchanged."""
    attachment = object_at(entry, "attachment")
    text = text_of(attachment.get("prompt"))
    if entry.get("type") != "attachment" or attachment.get("type") != "queued_command" or not text:
        return entry

    typed_as_prompt = attachment.get("commandMode", "prompt") == "prompt"
    return {
        "type": "user",
        "timestamp": entry.get("timestamp"),
        "isMeta": entry.get("isMeta") or attachment.get("isMeta") or not typed_as_prompt,
        "origin": object_at(entry, "origin") | object_at(attachment, "origin"),
        "message": {"content": text},
    }


def parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        time = datetime.fromisoformat(value)
        return time.astimezone(timezone.utc) if time.tzinfo else time.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError):
        return None


def parse_usage(usage):
    if not isinstance(usage, dict):
        return None
    counts = {key: value for key, value in usage.items() if type(value) is int}
    return Usage(sum(counts.get(key, 0) for key in CONTEXT_FIELDS), counts.get("output_tokens", 0))


def parse_object(raw):
    try:
        value = json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def find_transcript(session):
    path = Path(session)
    if path.is_file():
        return path.absolute()
    if not SESSION_ID.fullmatch(session):
        raise Refusal(f"{session!r} is neither an existing file nor a valid session ID")

    projects = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    matches = list(projects.glob(f"*/{session}.jsonl"))
    if not matches:
        raise Refusal(f"no transcript for session {session} under {projects}")
    if len(matches) > 1:
        raise Refusal(f"session {session} has transcripts in {len(matches)} projects; give the path of one")
    return matches[0].absolute()


def read_session(path):
    session = Session()
    with path.open("rb") as stream:
        for line, raw in enumerate(stream, 1):
            read_line(session, line, raw)
    return session


def read_line(session, line, raw):
    if not raw.strip():
        return
    entry = parse_object(raw)
    if entry is None:
        session.skipped += 1
    else:
        session.add_entry(line, entry)


def read_entry(path, wanted):
    with path.open("rb") as stream:
        raw = next((raw for line, raw in enumerate(stream, 1) if line == wanted), None)
    if raw is None:
        raise Refusal(f"{path} has no line {wanted}")
    entry = parse_object(raw)
    if entry is None:
        raise Refusal(f"line {wanted} of {path} is not a JSON object")
    return entry


def format_entry(entry):
    lines = json.dumps(entry, ensure_ascii=False, indent=2).split("\n")
    return "\n".join(map(clean, lines)) + "\n"


def format_measurements(path, session):
    contexts = session.context_sizes()
    input_tokens, output_tokens = session.token_totals()
    elapsed = int((session.ended - session.started).total_seconds()) if session.started else "unknown"
    measurements = {
        "transcript": path,
        "elapsed seconds": elapsed,
        "user turns": session.user_turns,
        "requests": len(session.requests),
        "latest context tokens": contexts[-1] if contexts else "unknown",
        "peak context tokens": max(contexts, default="unknown"),
        "input tokens": input_tokens,
        "output tokens": output_tokens,
        "compactions": session.compactions,
        "failed tool calls": session.failures,
        "gaps of 5 minutes or more": session.gaps,
        "skipped entries": session.skipped,
    }
    return [clean(f"{label}: {value}") for label, value in measurements.items()]


def format_subagents(transcript, budget):
    """List the subagents in path order within `budget` characters. When some do not fit, those with failed tool calls
    stay first, and a final line counts the others."""
    paths = sorted((transcript.with_suffix("") / "subagents").glob("agent-*.jsonl"))
    if not paths:
        return ["none"]

    described = [describe_subagent(path) for path in paths]
    by_failures = sorted(range(len(paths)), key=lambda index: -described[index][0])
    kept = set()
    for index in by_failures:
        budget -= len(described[index][1]) + 1
        if budget < 0:
            break
        kept.add(index)

    lines = [clean(line) for index, (_, line) in enumerate(described) if index in kept]
    if len(kept) < len(paths):
        lines.append(f"omitted: {len(paths) - len(kept)} of {len(paths)} subagents, to stay within --max-chars")
    return lines


def describe_subagent(path):
    """Return the subagent's failed tool call count, which ranks it, and its line."""
    try:
        session = read_session(path)
    except OSError as error:
        return 0, f"{path} | could not be read: {error.strerror}"

    metadata = read_metadata(path.with_suffix(".meta.json"))
    input_tokens, output_tokens = session.token_totals()
    return session.failures, " | ".join([
        str(path),
        f"type: {subagent_field(metadata, 'agentType')}",
        f"description: {subagent_field(metadata, 'description')}",
        f"model: {subagent_field(metadata, 'model')}",
        f"requests: {len(session.requests)}",
        f"input tokens: {input_tokens}",
        f"output tokens: {output_tokens}",
        f"failed tool calls: {session.failures}",
    ])


def subagent_field(metadata, key):
    return shorten(name_or_unknown(metadata.get(key)), SUBAGENT_FIELD_LIMIT)


def read_metadata(path):
    try:
        return parse_object(path.read_bytes()) or {}
    except OSError:
        return {}


def format_digest(path, session, max_chars):
    sections = [
        "## Measurements", *format_measurements(path, session), "",
        "## Subagents", *format_subagents(path, max_chars // SUBAGENT_SHARE), "",
        "## Timeline",
    ]
    header = "\n".join(sections) + "\n"
    return header + format_timeline(session.items, max_chars - len(header))


def format_timeline(items, available):
    length = sum(len(item.text) + 1 for item in items)
    if length <= available:
        return "".join(item.text + "\n" for item in items)

    dropped = set()
    notice = ""
    for index in sorted(range(len(items)), key=lambda index: items[index].drop_order):
        dropped.add(index)
        length -= len(items[index].text) + 1
        notice = f"omitted: {len(dropped)} of {len(items)} items, to stay within --max-chars\n"
        if len(notice) + length <= available:
            break
    return notice + "".join(item.text + "\n" for index, item in enumerate(items) if index not in dropped)


def positive_integer(text):
    value = int(text)
    if value < 1:
        raise ValueError(text)
    return value


def parse_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", metavar="SESSION", help="session ID or transcript path")
    parser.add_argument("--entry", type=int, metavar="N", help="print only the entry at line N, as JSON")
    parser.add_argument("--max-chars", type=positive_integer, default=DEFAULT_MAX_CHARS, metavar="N",
                        help="limit on the length of the output (default: %(default)s)")
    return parser.parse_args()


def build_output(arguments):
    path = find_transcript(arguments.session)
    if arguments.entry is not None:
        return format_entry(read_entry(path, arguments.entry))

    session = read_session(path)
    if not session.conversation_entries:
        raise Refusal(f"{path} has no user or assistant entry")
    return format_digest(path, session, arguments.max_chars)


def main():
    arguments = parse_arguments()
    try:
        output = shorten(build_output(arguments), arguments.max_chars)
    except (Refusal, OSError, RecursionError) as error:
        print(clean(f"session_digest: {error}"), file=sys.stderr)
        return 2
    # Bytes keep the output UTF-8 in any locale and replace unpaired surrogates.
    sys.stdout.buffer.write(output.encode("utf-8", "replace"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
