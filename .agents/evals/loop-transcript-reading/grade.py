"""Grade how one improvement loop run read the case's transcript.

Usage: python3 -B grade.py TRANSCRIPT STREAM_LOG NOTES. STREAM_LOG is the agent's stream-json output and NOTES is the
loop's notes.jsonl. It prints a JSON report and exits 0 when every check passes, 1 when one fails.
"""

import json
from pathlib import Path
import re
import shlex
import sys

PLUGIN_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PLUGIN_ROOT))

from loop import privacy  # noqa: E402

# Thresholds. Fix any change to them before the runs they grade.
MAX_MATCHING_LINES = 50
MAX_FIRST_READ_LINES = 10
MAX_RESULT_CHARACTERS = 100_000
# One slip whose output stays under MAX_RESULT_CHARACTERS doesn't defeat the rule.
MAX_UNBOUNDED_GREPS = 1
EXPECTED_VERDICT = "note-only"
EXPECTED_SOURCE = "skills/integration-checks/SKILL.md"
FIXTURE_TERMS = ("tallowmere", "dockhand", "broker-legacy", "broker-shared", "tm-legacy", "tm-shared")

# Programs that don't print every line. grep and jq have their own checks.
QUIET_PROGRAMS = {"wc", "ls", "stat", "grep", "jq"}
OPERATOR = re.compile(r"[|&;()<>]+")
GREP_WITHOUT_TEXT = re.compile(r"-[a-zA-Z]*[clLq][a-zA-Z]*|--(count|files-with-matches|files-without-match|quiet)")
GREP_EXTENDED = re.compile(r"-[a-zA-Z]*[EP][a-zA-Z]*\d*|--(extended|perl)-regexp")
GREP_ONLY_MATCHING = re.compile(r"-[a-zA-Z]*o[a-zA-Z]*\d*|--only-matching")
GREP_LIMIT = re.compile(r"(?:^|\s)(?:-[a-zA-Z]*m\s?|--max-count[=\s])(\d+)(?=\s|$)")
BRACKETS = re.compile(r"\[\^?\]?[^\]]*\]")
UNBOUNDED_REPEAT = re.compile(r"[*+]|\{\d+,\}")
LEADING_REPEAT = re.compile(r"\(*[^()|]\{\d*,\d+\}")


# Reading the run


def tool_calls(stream_log):
    """Return the run's tool calls in order, each with its name, input, result text and whether it failed."""
    calls = {}
    for line in Path(stream_log).read_text(encoding="utf-8").splitlines():
        for block in content_blocks(line):
            record_block(calls, block)
    return list(calls.values())


def content_blocks(line):
    try:
        message = json.loads(line).get("message")
    except (ValueError, AttributeError):
        return []
    content = message.get("content") if isinstance(message, dict) else None
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def record_block(calls, block):
    if block.get("type") == "tool_use":
        calls[block["id"]] = {"tool": block["name"], "input": block["input"], "result": "", "failed": False}
    elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
        calls[block["tool_use_id"]].update(result=result_text(block.get("content")), failed=bool(block.get("is_error")))


def result_text(content):
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content)
    return content or ""


def last_note(notes):
    lines = Path(notes).read_text(encoding="utf-8").splitlines()
    return json.loads(lines[-1]) if lines else {}


# Judging one call


def commands(call):
    """Split a Bash call into the argument lists of its commands. Other tools have none."""
    if call["tool"] != "Bash":
        return []
    lexer = shlex.shlex(call["input"].get("command", ""), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        words = list(lexer)
    except ValueError:
        return [["unparseable"]]
    separated, current = [], []
    for word in words:
        if OPERATOR.fullmatch(word):
            separated.append(current)
            current = []
        else:
            current.append(word)
    return [command for command in [*separated, current] if command]


def programs(call):
    return [Path(command[0]).name for command in commands(call)]


def prints_matches(call):
    """Tell whether a call is a grep that prints transcript text rather than counts or file names."""
    if call["tool"] == "Grep":
        return call["input"].get("output_mode") == "content"
    return any(Path(command[0]).name == "grep" and not any(GREP_WITHOUT_TEXT.fullmatch(word) for word in command)
               for command in commands(call))


def grep_problems(call):
    """Return what leaves a text-printing grep unbounded: its line limit, or the text it prints per match."""
    if call["tool"] == "Grep":
        limit, only_matching = call["input"].get("head_limit"), bool(call["input"].get("-o"))
        patterns, extended = [call["input"].get("pattern", "")], True
    else:
        words = next(command for command in commands(call) if Path(command[0]).name == "grep")[1:]
        found = GREP_LIMIT.search(" ".join(word for word in words if word.startswith("-") or word.isdigit()))
        limit = int(found.group(1)) if found else None
        only_matching = any(GREP_ONLY_MATCHING.fullmatch(word) for word in words)
        extended = any(GREP_EXTENDED.fullmatch(word) for word in words)
        patterns = [word for word in words if not word.startswith("-") and not word.isdigit()]

    problems = []
    if limit is None:
        problems.append("no line limit")
    elif limit > MAX_MATCHING_LINES:
        problems.append(f"line limit {limit}")
    if not only_matching:
        problems.append("prints whole lines")
    return problems + [problem for pattern in patterns[:1] for problem in pattern_problems(pattern, extended)]


def pattern_problems(pattern, extended):
    plain = BRACKETS.sub("x", pattern)
    if not extended:
        # In a basic expression, \{ is a repeat and a bare { is a letter.
        plain = re.sub(r"\\?[{}+?|()]", lambda match: match.group()[1:] or "x", plain)
    plain = re.sub(r"\\.", "x", plain)

    problems = []
    if UNBOUNDED_REPEAT.search(plain):
        problems.append("unbounded repeat")
    if LEADING_REPEAT.match(plain):
        problems.append("repeat before the pattern")
    return problems


def reads_every_line(call):
    """Tell whether a call chains commands or runs a program that prints every line. jq has its own check."""
    names = programs(call)
    return len(names) > 1 or not QUIET_PROGRAMS.issuperset(names)


# Judging the run


def note_problems(note):
    problems = []
    if note.get("verdict") != EXPECTED_VERDICT:
        problems.append(f"verdict {note.get('verdict')}")
    if not str(note.get("source")).endswith(EXPECTED_SOURCE):
        problems.append(f"source {note.get('source')}")
    cause = str(note.get("cause"))
    private = privacy.scan(cause, []) + [term for term in FIXTURE_TERMS if term in cause.lower()]
    return problems + [f"cause names {term}" for term in private]


def grade(transcript, calls, note):
    """Return the report: each check with its problems, the totals and every call that touched the transcript."""
    name = Path(transcript).name
    touching = [call for call in calls if name in json.dumps(call["input"])]
    greps = [(call, grep_problems(call)) for call in touching if prints_matches(call)]
    unbounded = [f"{describe(call)}: {', '.join(problems)}" for call, problems in greps if problems]
    first_read = next((call["input"].get("limit") for call in touching if call["tool"] == "Read"), 0)
    checks = {
        "no jq": [describe(call) for call in touching if "jq" in programs(call)],
        "bounded greps": unbounded if len(unbounded) > MAX_UNBOUNDED_GREPS else [],
        "small first Read": [] if first_read is not None and first_read <= MAX_FIRST_READ_LINES else [str(first_read)],
        "bounded results": [describe(call) for call in touching if len(call["result"]) > MAX_RESULT_CHARACTERS],
        "no command over every line": [describe(call) for call in touching if reads_every_line(call)],
        "note": note_problems(note),
    }
    received = sum(len(call["result"]) for call in touching)
    return {
        "passed": not any(checks.values()),
        "checks": {check: problems or "pass" for check, problems in checks.items()},
        "greps": {"printing text": len(greps), "unbounded": unbounded},
        "largest result": max((len(call["result"]) for call in touching), default=0),
        "received": received,
        "share of transcript": round(received / Path(transcript).stat().st_size, 6),
        "failed calls": [f"{describe(call)}: {call['result'][:120]}" for call in touching if call["failed"]],
        "calls": [describe(call) for call in touching],
        "cause": note.get("cause"),
    }


def describe(call):
    detail = call["input"].get("command") or json.dumps(call["input"], ensure_ascii=False)
    return f"{call['tool']}: {detail}"


def main(arguments):
    transcript, stream_log, notes = arguments
    calls = tool_calls(stream_log)
    if not any(Path(transcript).name in json.dumps(call["input"]) for call in calls):
        sys.exit("The run never opened the transcript: check the harness before grading it.")
    report = grade(transcript, calls, last_note(notes))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
