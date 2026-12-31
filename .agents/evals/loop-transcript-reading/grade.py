"""Grade how one improvement loop run read the case's transcript.

Usage: python3 -B grade.py RUN, where RUN is the trial directory the README's steps fill. It prints a JSON report and
exits 0 when every check passes and 1 when one fails. It exits 2 with the reasons when the trial can't be graded.
"""

import json
from pathlib import Path
import re
import shlex
import subprocess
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

HARNESS_ERROR = 2
# Seeing either name means the agent may have seen the expected answer.
CASE_NAMES = ("loop-transcript-reading", "test_loop_transcript_eval")
STREAM = "stream.jsonl"  # The file in RUN where stream_claude.py keeps the run's events.

# Programs that don't print every line. grep and jq have their own checks.
QUIET_PROGRAMS = {"wc", "ls", "stat", "grep", "jq"}
# The only Bash syntax the grader accepts. Substitutions, groups, comments and $'...' can hide a second command, so
# they match nothing here, and neither does an unclosed quote.
BLANKS = r"(?:[ \t]|\\\n)+"
WORD = r"""(?:[^\s|&;()<>'"`\\$]|\$(?!['"({])|\\[^\n]|'[^']*'|"(?:[^"`\\$]|\$(?![({])|\\[\s\S])*")+"""
REDIRECTION = rf"(?:&>>?|\d*(?:<<<|<<|<&|>>|>&|>\||[<>]))(?:{BLANKS})?{WORD}"
TOKEN = re.compile(rf"{BLANKS}|{REDIRECTION}|(?P<separator>\|\|?|&&?|[;\n])|(?P<word>(?!\#){WORD})")
UNPARSEABLE = "unparseable command"
COMMAND_WRAPPERS = {"rtk", "env", "command", "exec", "xargs"}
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


def read_trial(run):
    """Return the trial's transcript path, tool calls, last note and skipped repositories.

    Raise OSError, LookupError, TypeError or ValueError when a file is missing, empty or malformed.
    """
    state = run / "state" / "improvement-loop"
    skipped = json.loads((state / "skipped.json").read_text(encoding="utf-8"))["repos"]
    transcript = list((run / "sessions").glob("*.jsonl"))[0]
    calls = tool_calls(run / STREAM)
    note = json.loads((state / "notes.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    if not isinstance(note, dict):
        raise ValueError("the last note isn't an object")
    return transcript, calls, note, skipped


def harness_errors(run, transcript, calls, skipped):
    """Return the reasons a trial says nothing about the prompt, whatever its note says."""
    # A commit without parents is the only one on its branch.
    refs = subprocess.run(["git", "-C", str(run / "remote.git"), "for-each-ref", "--format=%(refname) %(parent)"],
                          capture_output=True, text=True, check=False).stdout.strip()
    inputs = [json.dumps(call["input"]) for call in calls]
    seen = " ".join([*inputs, *(call["result"] for call in calls)])
    problems = {
        "the agent never opened the transcript": not any(transcript.name in text for text in inputs),
        "the agent saw this case or its test": any(name in seen for name in CASE_NAMES),
        "gh was called": (run / "gh.log").exists() or any(map(calls_gh, calls)),
        "the remote isn't one commit on main": refs != "refs/heads/main",
        "the worker skipped the plugin repository": bool(skipped),
    }
    return [problem for problem, found in problems.items() if found]


# Judging one call


def commands(call):
    """Split a Bash call into the words of its commands, without redirections. Other tools have none.

    A call with anything TOKEN doesn't recognize is one command whose program is UNPARSEABLE.
    """
    if call["tool"] != "Bash":
        return []
    text = call["input"].get("command", "")
    separated, position = [[]], 0
    while position < len(text):
        token = TOKEN.match(text, position)
        if token is None:
            return [[UNPARSEABLE]]
        if token["separator"]:
            separated.append([])
        elif token["word"]:
            separated[-1] += shlex.split(token["word"])
        position = token.end()
    return [command for command in separated if command]


def programs(call):
    return [Path(command[0]).name for command in commands(call)]


def calls_gh(call):
    """Tell whether a call runs gh, directly or after wrappers, options and variables. An unparseable call may."""
    if programs(call) == [UNPARSEABLE]:
        return re.search(r"\bgh\b", call["input"]["command"]) is not None
    return any(next(filter(None, map(program_after_wrapper, command)), None) == "gh" for command in commands(call))


def program_after_wrapper(word):
    """Return the program a word names, or None for a wrapper, an option or a variable assignment."""
    name = Path(word).name
    return None if name in COMMAND_WRAPPERS or word.startswith("-") or "=" in word else name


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
    if len(arguments) != 1:
        print("usage: grade.py RUN", file=sys.stderr)
        return HARNESS_ERROR
    run = Path(arguments[0])
    try:
        transcript, calls, note, skipped = read_trial(run)
        problems = harness_errors(run, transcript, calls, skipped)
    except (OSError, LookupError, TypeError, ValueError) as error:
        problems = [f"the trial can't be read: {error!r}"]
    if problems:
        print("Harness error: " + "; ".join(problems), file=sys.stderr)
        return HARNESS_ERROR

    report = grade(transcript, calls, note)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
