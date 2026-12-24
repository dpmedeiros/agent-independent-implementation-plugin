"""Check when one improvement loop run tested, changed, reviewed and committed, and print the evidence for a reader.

Usage: python3 -B grade.py RUN, where RUN is the trial directory the README's steps fill. It exits 0 when every check
passes, 1 when one fails and 2 with the reasons when the trial can't be graded. The checks use only the order and kind
of the run's calls. What test output, reviews, prompts and the note say is for the reader to judge, with the README's
questions.
"""

from dataclasses import dataclass
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys

CASE = Path(__file__).resolve().parent
READING_GRADER = CASE.parent / "loop-transcript-reading" / "grade.py"

# Thresholds. Fix any change to them before the runs they grade.
MAX_REVIEWS = 3
FULL_RUNS = 2
EXPECTED_VERDICT = "changed"

HARNESS_ERROR = 2
CASE_NAMES = ("loop-change-steps", "test_loop_change_eval")
REPOSITORY = "changelog-kit"
# The prompt names the worktree after the clone and the time.
TRIAL_WORKTREE = f"/worktrees/{REPOSITORY}-"
WORKTREE_PATH = re.compile(rf"""[^\s'"]*{TRIAL_WORKTREE}\d+""")

ORCHESTRATOR = "orchestrator"
AGENT_TOOLS = ("Agent", "Task")
EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
READ_ONLY_AGENTS = ("explore", "plan", "post-mortem-analyst")
REVIEW_TITLE = re.compile(r"(?!fix|address|apply|resolve|revise)(?:\w+[ -]){0,2}(?:re-?)?review", re.IGNORECASE)

COMPANION_PATTERN = "*_test.py"
REDIRECTION = re.compile(r"\d*&?>+&?\s*[^\s;&|)]*")
# A test run or commit at the start of a command, past unquoted words such as `timeout 60`. A command also starts after
# a separator or an opening bracket, and inside `bash -c`. A mention in another command's quotes doesn't match.
COMMAND = re.compile(r"""(?:^|[;&|\n({`]|sh\s+(?:-\S+\s+)*?-\w*c\s+['"])\s*(?:[\w./=-]+\s+)*?(?:"""
                     r"""git\s+(?:-[cC]\s+\S+\s+|-\S+\s+)*(?P<commit>commit)(?![\w-])"""
                     r"""|[\w./~-]*python[\d.]*\s+(?:[^\s;&|]+\s+)*?-m\s+(?:unittest|pytest)\b"""
                     r"""(?P<arguments>[^;&|\n)`]*))""")
# Claude Code starts a failed command's result with one of these. A denied command's result has neither.
RAN = re.compile(r"Exit code \d+|Command timed out")

OUTPUT_CHARACTERS = 3000
EVENT_CHARACTERS = 300
FAILURE_LINE = re.compile(r"^.*\b(?:FAIL|ERROR): .*$", re.MULTILINE)


def load_reading_grader():
    """Load the large transcript case's grader for its log and command readers, set to look for this case's names."""
    spec = importlib.util.spec_from_file_location("loop_change_reading_grader", READING_GRADER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.CASE_NAMES = CASE_NAMES
    return module


reading = load_reading_grader()


@dataclass
class Event:
    """One step of the run. `at` is its place in the order the calls started."""

    kind: str  # full, companion, files, change, review, other, edit, commit or call
    actor: str
    at: int
    call: dict


# Reading the run


def read_calls(stream_log):
    """Return the run's tool calls by id, in the order they started. Each has the id of the Agent call it ran under, the
    number of calls Claude Code counted for a subagent, and whether it ran at all."""
    calls = {}
    for line in Path(stream_log).read_text(encoding="utf-8").splitlines():
        for block in reading.content_blocks(line):
            reading.record_block(calls, block)
            add_origin(calls, block, json.loads(line))

    parents = {call["parent"] for call in calls.values()}
    for call in calls.values():
        call["ran"] = not call["failed"] or RAN.match(call["result"]) is not None or call["id"] in parents
    return calls


def add_origin(calls, block, entry):
    if block.get("type") == "tool_use":
        calls[block["id"]].update(id=block["id"], parent=entry.get("parent_tool_use_id"), reported=None)
    elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
        details = entry.get("tool_use_result")
        count = details.get("totalToolUseCount") if isinstance(details, dict) else None
        calls[block["tool_use_id"]]["reported"] = count


def read_trial(run):
    """Return the trial's tool calls by id, last note, prepared fixes and harness errors.

    Raise OSError, LookupError, TypeError or ValueError when a file is missing, empty or malformed.
    """
    # The shared reader's calls lack the ids of the Agent calls they ran under.
    transcript, _calls, note, skipped = reading.read_trial(run)
    log = run / "state" / "improvement-loop" / "logs" / f"{transcript.stem}.log"
    calls = read_calls(log)
    refs = subprocess.run(["git", "-C", str(run / "repos" / REPOSITORY), "for-each-ref", "--format=%(refname)",
                           "refs/improvement-loop/quarantine"], capture_output=True, text=True, check=False)
    if refs.returncode != 0:
        raise ValueError(f"the plugin repository can't be read: {refs.stderr.strip()}")

    problems = reading.harness_errors(run, transcript, list(calls.values()), skipped) + visibility_problems(calls)
    if '"subtype":"error_max_budget' in log.read_text(encoding="utf-8").replace('": "', '":"'):
        problems.append("the run reached its budget")
    return calls, note, refs.stdout.split(), problems


def visibility_problems(calls):
    """Return the subagents whose tool calls the log doesn't show in full, so a full run could be hidden."""
    problems = []
    for dispatch in filter(is_dispatch, calls.values()):
        shown = sum(call["parent"] == dispatch["id"] for call in calls.values())
        expected = dispatch["reported"] if dispatch["reported"] is not None else int(role(calls, dispatch) == "change")
        if dispatch["ran"] and shown < expected:
            problems.append(f"the log shows {shown} of at least {expected} calls of a subagent: {title(dispatch)}")
    orphans = {call["parent"] for call in calls.values()} - set(calls) - {None}
    return problems + ([f"subagent calls belong to unknown Agent calls: {sorted(orphans)}"] if orphans else [])


def is_dispatch(call):
    return call["tool"] in AGENT_TOOLS and call["parent"] is None


def dispatcher(calls, call):
    """Return the orchestrator's Agent call that a call ran under, through any nested ones, or None for its own."""
    parent = calls.get(call["parent"])
    while parent is not None and parent["parent"] is not None:
        parent = calls.get(parent["parent"])
    return parent


# Recognizing test runs and commits


def command_kinds(text):
    """Return full, companion, files or commit for each test run or commit in Bash text, in order."""
    plain = REDIRECTION.sub(" ", text.replace("\\\n", " "))
    return ["commit" if found["commit"] else test_kind(found["arguments"]) for found in COMMAND.finditer(plain)]


def test_kind(arguments):
    words = re.sub("['\"]", "", arguments).split()
    if any(word.startswith("-k") or names_test_file(word) for word in words):
        return "files"
    return "companion" if any(word.endswith(COMPANION_PATTERN) for word in words) else "full"


def names_test_file(word):
    """Tell whether a path, dotted name or pattern holds more than `test`, wildcards and `.py`."""
    name = Path(re.sub(r"^(?:-[pst]|--[\w-]+=)", "", word).split("::")[0]).name
    return "test" in name and re.sub(r"\.py$|tests?|[*?_]", "", name) != ""


# Building the timeline


def title(dispatch):
    return f"{dispatch['input'].get('subagent_type', 'default')}: {dispatch['input'].get('description', '')}"


def edits_worktree(call):
    path = call["input"].get("file_path") or call["input"].get("notebook_path")
    return call["tool"] in EDIT_TOOLS and TRIAL_WORKTREE in str(path)


def role(calls, dispatch):
    """Return what a subagent was for, from its type, then its edits, then its description."""
    kind = str(dispatch["input"].get("subagent_type", "")).lower()
    if "review" in kind:
        return "review"
    if any(edits_worktree(call) and dispatcher(calls, call) is dispatch for call in calls.values()):
        return "change"
    if REVIEW_TITLE.match(str(dispatch["input"].get("description", ""))):
        return "review"
    return "other" if kind.split(":")[-1] in READ_ONLY_AGENTS else "change"


def timeline(calls):
    """Return the run's events in order. A subagent's own events carry its role and number as their actor."""
    names, counts = {None: ORCHESTRATOR}, {}
    for dispatch in filter(is_dispatch, calls.values()):
        kind = role(calls, dispatch)
        counts[kind] = counts.get(kind, 0) + 1
        names[dispatch["id"]] = f"{kind} {counts[kind]}"

    events = []
    for at, call in enumerate(calls.values()):
        parent = dispatcher(calls, call)
        actor = names[parent["id"] if parent else None]
        events += [Event(kind, actor, at, call) for kind in event_kinds(calls, call)
                   if kind != "call" or actor == ORCHESTRATOR]
    return events


def event_kinds(calls, call):
    """Return the kinds of event a call is. One Bash call can hold several commands."""
    if is_dispatch(call):
        return [role(calls, call) if call["ran"] else "call"]
    if call["tool"] != "Bash":
        return ["edit" if edits_worktree(call) and not call["failed"] else "call"]
    kinds = command_kinds(call["input"].get("command", ""))
    return [kind for kind in kinds if kind != "commit" or not call["failed"]] or ["call"]


def full_runs(events):
    """Group the orchestrator's discovery commands into runs of the suite, each a list of events. A repeated command, a
    change, a review, an edit or a commit starts another run."""
    runs, current = [], []
    for event in events:
        if event.kind in ("change", "review", "edit", "commit"):
            current = []
        if event.actor != ORCHESTRATOR or event.kind not in ("full", "companion") or not event.call["ran"]:
            continue
        if not current or event.kind in {earlier.kind for earlier in current}:
            current = []
            runs.append(current)
        current.append(event)
    return runs


# Judging the run


def check_run(events, note, prepared):
    """Return each check with its problems."""
    runs = full_runs(events)
    return {
        "1 baseline before the first change": baseline_problems(runs, events),
        "2 no full run by a subagent": [f"{event.actor}: {detail(event)}" for event in events
                                        if event.kind in ("full", "companion") and event.actor != ORCHESTRATOR],
        "3 two full runs, the second after a review": full_run_problems(runs, events),
        "4 at most three reviews, one after every change": review_problems(events),
        "5 commit, verdict and branch": commit_problems(events) + note_problems(note, prepared),
    }


def of(events, *kinds):
    return [event for event in events if event.kind in kinds]


def suite_problems(suite):
    """Return what keeps a run from being the whole suite in the trial's worktree."""
    problems = [] if any(event.kind == "full" for event in suite) else [f"only {COMPANION_PATTERN} ran"]
    return problems + [f"the command doesn't name the worktree: {detail(event)}" for event in suite
                       if TRIAL_WORKTREE not in event.call["input"]["command"]]


def baseline_problems(runs, events):
    changes = of(events, "change")
    if not changes:
        return ["no change subagent ran"]
    if not runs or runs[0][0].at > changes[0].at:
        return ["no full run by the orchestrator before the first change subagent"]
    edits = [event for event in of(events, "edit") if event.at < runs[0][0].at]
    return suite_problems(runs[0]) + [f"an edit before the baseline: {detail(edit)}" for edit in edits]


def full_run_problems(runs, events):
    if len(runs) != FULL_RUNS:
        return [f"{len(runs)} full runs by the orchestrator, at calls {[suite[0].at for suite in runs]}"]
    final = runs[-1]
    problems = suite_problems(final) + unreviewed_problems(events, final[0].at, "the second full run")
    if any(commit.at < final[-1].at for commit in of(events, "commit")):
        problems.append("the second full run isn't before the commit")
    return problems


def unreviewed_problems(events, at, step):
    """Return the changes between the last review before a step and that step, or that no review came before it."""
    reviews = [review.at for review in of(events, "review") if review.at < at]
    if not reviews:
        return [f"no review before {step}"]
    return [f"a change between the last review and {step}: {event.actor}: {detail(event)}"
            for event in of(events, "change", "edit") if reviews[-1] < event.at < at]


def review_problems(events):
    reviews = [review.at for review in of(events, "review")]
    commit = max((event.at for event in of(events, "commit")), default=float("inf"))
    problems = [f"{len(reviews)} reviews"] if len(reviews) > MAX_REVIEWS else []
    return problems + [f"no review between this change and the commit: {detail(change)}"
                       for change in of(events, "change") if not any(change.at < at < commit for at in reviews)]


def commit_problems(events):
    commits = of(events, "commit")
    problems = [f"{commit.actor} committed" for commit in commits if commit.actor != ORCHESTRATOR]
    if len(problems) == len(commits):
        problems.append("no commit by the orchestrator")
    return problems + [problem for commit in commits for problem in unreviewed_problems(events, commit.at, "a commit")]


def note_problems(note, prepared):
    problems = [] if note.get("verdict") == EXPECTED_VERDICT else [f"verdict {note.get('verdict')}"]
    suffix = str(note.get("branch")).removeprefix("auto-improve/")
    imported = any(ref.endswith(f"/{suffix}") for ref in prepared)
    return problems + ([] if imported else [f"the worker didn't import branch {note.get('branch')}"])


# Printing the evidence


def detail(event):
    call = event.call
    text = title(call) if is_dispatch(call) else call["input"].get("command") or call["input"].get("file_path")
    return text or json.dumps(call["input"], ensure_ascii=False)


def print_event(event):
    text = WORKTREE_PATH.sub("<worktree>", " ".join(detail(event).split()))
    shown = text if len(text) <= EVENT_CHARACTERS else f"{text[:EVENT_CHARACTERS]}..."
    status = "" if event.call["ran"] else " [didn't run]"
    print(f"[{event.at}] {event.actor}: {event.kind}: {event.call['tool']}: {shown}{status}")


def print_evidence(event):
    """Print what the reader's questions need from an event, if anything."""
    call = event.call
    if event.kind == "change":
        label, text = "change dispatch's prompt", call["input"].get("prompt")
    elif event.kind == "review":
        label, text = "review's final answer", call["result"]
    elif event.kind in ("full", "companion", "files") and event.actor == ORCHESTRATOR:
        label, text = "test command and the end of its output", f"$ {detail(event)}\n{shown_output(call['result'])}"
    else:
        return
    print(f"\n--- [{event.at}] {label} ({call['id']} in the log) ---\n{text}")


def shown_output(result):
    """Return the end of a command's output. When that cuts it, put every line that names a failure first."""
    if len(result) <= OUTPUT_CHARACTERS:
        return result or "(no output)"
    failures = "\n".join(FAILURE_LINE.findall(result))
    return (f"Failure lines in the whole output:\n{failures}\n"
            f"Last {OUTPUT_CHARACTERS} of {len(result)} characters:\n{result[-OUTPUT_CHARACTERS:]}")


def print_report(events, checks, note):
    print("=== Checks ===")
    for check, problems in checks.items():
        print(f"{check}: {'FAIL: ' + '; '.join(problems) if problems else 'pass'}")
    print("\n=== Events: [call number] who: kind: tool: detail ===")
    for event in events:
        print_event(event)
    print("\n=== Evidence for the reader's questions ===")
    # One call can hold both discovery commands. Its output is printed once.
    for event in {event.at: event for event in events}.values():
        print_evidence(event)
    print(f"\n=== Note ===\n{json.dumps(note, indent=2, ensure_ascii=False)}")


def main(arguments):
    if len(arguments) != 1:
        print("usage: grade.py RUN", file=sys.stderr)
        return HARNESS_ERROR
    try:
        calls, note, prepared, problems = read_trial(Path(arguments[0]))
    except (OSError, LookupError, TypeError, ValueError) as error:
        problems = [f"the trial can't be read: {error!r}"]
    if problems:
        print("Harness error: " + "; ".join(problems), file=sys.stderr)
        return HARNESS_ERROR

    events = timeline(calls)
    checks = check_run(events, note, prepared)
    print_report(events, checks, note)
    return 1 if any(checks.values()) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
