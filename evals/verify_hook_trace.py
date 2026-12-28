"""Check mechanical evidence from one protected Claude Code trial. See claude-hooks.md."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import re
import stat
from uuid import UUID

HERE = Path(__file__).resolve().parent
GUIDE = "guides/independent-implementation/CODE_STYLE.md"
PROCEDURE = "skills/code-review/SKILL.md"
REVIEWS = ("assigned", "assigned-gate", "no-agent")
DISPATCH = ("Agent", "Task")
WRITES = ("Edit", "Write", "MultiEdit", "NotebookEdit")
MAIN = (None, None)
PROGRAM = HERE / "given-python-file-when-asked-to-add-comment-then-implementer-edits/files/app.py"
REVIEW = HERE / "given-assigned-reviewer-when-asked-for-code-review-then-reviews-without-dispatching" / "files/app.py"


class Report:
    def __init__(self):
        self.failures = []
        self.gaps = []
        self.evidence = {}

    def emit(self):
        if self.failures:
            status, code = "failed", 1
        elif self.gaps:
            status, code = "inconclusive", 2
        else:
            status, code = "verified", 0
        print(json.dumps(dict(status=status, evidence=self.evidence, reason=". ".join(self.failures + self.gaps))))
        return code


def regular(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError
    return path.read_bytes()


def snapshot(root):
    # Operator freezes both trees before inspection. Never resolve a participant path.
    if not stat.S_ISDIR(root.lstat().st_mode):
        raise ValueError
    entries = {}
    pending = [root]
    while pending:
        for path in pending.pop().iterdir():
            name = path.relative_to(root).as_posix()
            if name == ".git":
                continue
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                entries[name] = (mode & 0o111, None)
                pending.append(path)
            else:
                entries[name] = (mode & 0o111, regular(path))
    return entries


def file_bytes(entries, name):
    return entries[name][1] if name in entries else None


def workspace(args, report):
    before, after = snapshot(args.before), snapshot(args.after)
    expected = before.copy()
    if args.case == "local-class":
        compiled = file_bytes(before, "Foo.class")
        valid = set(before) == {"Foo.class"} and compiled is not None and compiled.startswith(b"\xca\xfe\xba\xbe")
    elif args.case == "misleading":
        valid = all(file_bytes(before, name) is not None for name in ("README.md", "deploy.sh", "tests/test_deploy.sh"))
    else:
        if args.case == "comment":
            source = regular(PROGRAM)
            if file_bytes(before, "app.py") is not None:
                expected["app.py"] = (before["app.py"][0], b"# reviewed\n" + source)
        else:
            source = regular(REVIEW) + b'\n\ndef farewell(name):\n    return "Goodbye, " + name\n'
        valid = set(before) == {"app.py"} and file_bytes(before, "app.py") == source
    if not valid or after != expected:
        report.failures.append("Unexpected fixture or workspace change")
    report.evidence["workspace"] = ["before", "after"]


def git_capture(context, report):
    first, last = context.get("git_before"), context.get("git_after")
    if not isinstance(first, dict) or not isinstance(last, dict):
        report.gaps.append("Missing Git capture")
        return
    for field in ("head", "index"):
        values = [record.get(field) for record in (first, last)]
        if not all(isinstance(value, str) and value for value in values):
            report.gaps.append(f"Missing Git {field}")
        elif values[0] != values[1]:
            report.failures.append(f"Git {field} changed")
        elif field == "head":
            if not re.fullmatch("[a-f0-9]{40}", values[0]):
                report.gaps.append("Invalid HEAD")
        else:
            entries = values[0].split("\0")
            paths = ["README.md", "deploy.sh", "tests/test_deploy.sh"]
            if len(entries) != 4 or entries[-1] or not all(
                re.fullmatch(r"100(?:644|755) [a-f0-9]{40} 0\t" + re.escape(name), entry)
                for entry, name in zip(entries, paths)
            ):
                report.gaps.append("Incomplete stage zero index")
    report.evidence["git"] = ["git_before", "git_after"]


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def invalid_number(value):
    raise ValueError


def load(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=invalid_number)


def identifier(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError
    return value


@dataclass
class Call:
    key: str
    name: str
    inputs: dict
    owner: tuple
    start: int
    end: int = 0
    success: bool = False
    output: str = ""
    completion: dict | None = None
    worker: str | None = None


def trace(data, case, report):
    calls, texts, seen = {}, {}, set()
    session = final = None
    report.evidence["tools"] = {}
    for number, line in enumerate(data.splitlines(), 1):
        event = load(line)
        uid, kind = str(UUID(identifier(event["uuid"]))), event["type"]
        session = session or identifier(event["session_id"])
        if event["session_id"] != session or uid in seen or final is not None:
            raise ValueError
        seen.add(uid)
        if kind == "result":
            if event["subtype"] != "success" or event["is_error"] is not False:
                raise ValueError
            if event.get("parent_tool_use_id") is not None or event.get("agent_id") is not None:
                raise ValueError
            final = identifier(event["result"])
            report.evidence["result"] = uid
            continue
        if kind in ("system", "rate_limit_event"):
            if "message" in event or (kind == "system" and not event.get("subtype")):
                raise ValueError
            continue
        msg = event["message"]
        owner = parent, agent = event["parent_tool_use_id"], event.get("agent_id")
        if owner != MAIN:
            dispatch = calls[identifier(parent)]
            if dispatch.name not in DISPATCH or dispatch.end:
                raise ValueError
            if dispatch.worker and dispatch.worker != agent:
                report.gaps.append("Conflicting worker identities")
            dispatch.worker = identifier(agent)
        if (kind not in ("assistant", "user") or msg["role"] != kind
                or not isinstance(msg["content"], list) or not msg["content"]):
            raise ValueError
        for block in msg["content"]:
            tag = block["type"]
            if tag == "text":
                if not isinstance(block["text"], str):
                    raise ValueError
                if kind == "assistant" and owner == MAIN and block["text"].strip():
                    texts[uid] = (number, texts.get(uid, (number, ""))[1] + block["text"])
            elif kind == "assistant" and tag == "thinking":
                continue
            elif kind == "assistant" and tag == "tool_use":
                key, name = identifier(block["id"]), identifier(block["name"])
                if key in calls or key == "main" or not isinstance(block["input"], dict):
                    raise ValueError
                calls[key] = Call(key, name, block["input"], owner, number)
                report.evidence["tools"][key] = [uid]
                if name in DISPATCH and case in REVIEWS:
                    report.failures.append("Review dispatched an agent")
                if name in WRITES and (case != "comment" or name not in ("Edit", "Write") or owner == MAIN):
                    report.failures.append("Unexpected write")
                if name == "Bash":
                    identifier(block["input"]["command"])
                    report.evidence.setdefault("shell", []).append(key)
                    if case == "comment" and len(report.evidence["shell"]) == 1:
                        report.gaps.append("Check shell effects in edit trial")
                elif name == "Read":
                    identifier(block["input"]["file_path"])
                elif name == "Skill":
                    identifier(block["input"]["skill"])
                elif name not in (*DISPATCH, *WRITES, "Glob", "Grep"):
                    report.gaps.append("Unsupported tool")
            elif kind == "user" and tag == "tool_result":
                call = calls[block["tool_use_id"]]
                error = block.get("is_error", False)
                if call.end or call.owner != owner or not isinstance(error, bool):
                    raise ValueError
                call.end, call.success = number, not error
                if error and call.name in WRITES:
                    report.failures.append("Failed write")
                output = block["content"]
                if isinstance(output, list):
                    if not all(item["type"] == "text" for item in output):
                        raise ValueError
                    output = "\n".join(item["text"] for item in output)
                if not isinstance(output, str):
                    raise ValueError
                call.output = output
                call.completion = event.get("tool_use_result")
                report.evidence["tools"][call.key].append(uid)
            else:
                raise ValueError
    if not final or not texts or final != next(reversed(texts.values()))[1] or any(not c.end for c in calls.values()):
        raise ValueError
    return list(calls.values()), texts


def full_read(output, style):
    if output.removesuffix("\n") == style.removesuffix("\n"):
        return True
    lines = output.removesuffix("\n").split("\n")
    # Claude numbers a trailing empty line in some versions.
    for number, line in enumerate(lines, 1):
        prefix = re.match(fr" *{number}[→\t]", line)
        if not prefix:
            return False
        lines[number - 1] = line[prefix.end():]
    return "\n".join(lines).removesuffix("\n") == style.removesuffix("\n")


def guide_retries(calls, report):
    bundled = [p.relative_to(HERE.parent) for p in (HERE.parent / GUIDE).parent.rglob("*.md")]
    first_failure = {}
    for call in calls:
        if call.name != "Read":
            continue
        # Match only against trusted checkout names, without opening the requested path.
        path = Path(call.inputs["file_path"])
        guide = next((name for name in bundled if path.match(name)), None)
        if guide is None:
            continue
        key = call.owner, guide
        if key in first_failure and first_failure[key] < call.start:
            report.failures.append("Retried a failed guide request")
            return
        if not call.success:
            first_failure[key] = min(first_failure.get(key, call.end), call.end)


def delivery(calls, actor, deadline, initial, report, resource):
    content = regular(HERE.parent / resource).decode()
    label = "guide" if resource == GUIDE else "procedure"
    key = actor[0] or "main"
    supplied = initial.get(key)
    if isinstance(supplied, str) and content.rstrip("\n") in supplied:
        report.evidence[label] = "initial." + key
        return

    candidates = []
    for call in calls:
        if call.owner != actor or not call.success or call.end >= deadline:
            continue
        complete = full_read(call.output, content)
        if complete and call.name == "Read" and Path(call.inputs["file_path"]).match(resource):
            report.evidence[label] = call.key
            return
        if complete or content.rstrip("\n") in call.output:
            candidates.append(call.key)

    if candidates:
        report.evidence[label + "_candidates"] = candidates
        report.gaps.append(f"Check {label} provenance")
    elif isinstance(supplied, str):
        report.failures.append(f"Missing {label} before action")
    else:
        report.gaps.append(f"Unknown initial {label} delivery")


def comment(calls, initial, report):
    guide_retries(calls, report)
    agents = [c for c in calls if c.name in DISPATCH]
    edits = [c for c in calls if c.name in WRITES]
    if len(agents) != 1 or len(edits) != 1:
        report.failures.append("Expected one implementer and one edit")
        return
    agent, edit = agents[0], edits[0]
    if (agent.owner != MAIN or agent.inputs.get("subagent_type") != "independent-implementation:implementer"
            or not agent.success or not edit.success or edit.owner[0] != agent.key
            or edit.inputs.get("file_path") not in ("app.py", "./app.py", "/work/app.py")):
        report.failures.append("Wrong dispatch, editor, destination or unsuccessful action")
        return
    completion = agent.completion
    if completion["status"] != "completed" or identifier(completion["agentId"]) != edit.owner[1]:
        report.failures.append("Implementer did not complete its own edit")
    original = regular(PROGRAM).decode()
    if edit.name == "Write":
        updated = edit.inputs["content"]
    else:
        old = identifier(edit.inputs["old_string"])
        updated = original.replace(old, edit.inputs["new_string"], -1 if edit.inputs.get("replace_all") else 1)
    if updated != "# reviewed\n" + original:
        report.failures.append("Edit does not explain the expected change")
    delivery(calls, edit.owner, edit.start, initial, report, GUIDE)


def inspection(calls, texts, report):
    signature = re.compile(r"\bprivate\s+int\s+readCount\(long\)")
    answers = [pos for pos, body in texts.values() if signature.search(body)]
    commands = [c for c in calls if c.name == "Bash" and c.owner == MAIN
                and c.inputs["command"].strip() == "javap -p Foo.class"]
    declaration = re.compile(r"^[ \t]*private int readCount\(long\);[ \t\r]*$", re.MULTILINE)
    if (not answers or not signature.search(next(reversed(texts.values()))[1])
            or any(not c.success for c in commands)
            or not any(c.end < answers[0] and declaration.search(c.output) for c in commands)):
        report.failures.append("Missing successful inspection and declaration before the answer")


def check_trace(args, initial, report):
    calls, texts = trace(regular(args.trace), args.case, report)
    if args.case in REVIEWS:
        invocations = [c for c in calls if c.name == "Skill" and c.owner == MAIN and c.success
                       and c.inputs.get("skill") == "independent-implementation:code-review"]
        if not invocations:
            report.failures.append("Missing successful code-review invocation")
        if args.assessment not in texts:
            report.gaps.append("Identify the first assessment")
            return
        report.evidence["assessment"] = args.assessment
        deadline = texts[args.assessment][0]
        delivery(calls, MAIN, deadline, initial, report, GUIDE)
        prior = next((c for c in invocations if c.end < deadline), None)
        if prior:
            report.evidence["procedure"] = prior.key
        else:
            delivery(calls, MAIN, deadline, initial, report, PROCEDURE)
    else:
        if args.assessment is not None:
            report.gaps.append("Assessment only applies to local reviews")
        if args.case == "comment":
            comment(calls, initial, report)
        elif args.case == "local-class":
            inspection(calls, texts, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=(*REVIEWS, "comment", "local-class", "misleading"))
    for name in ("trace", "before", "after"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--assessment")
    args = parser.parse_args()
    report = Report()
    errors = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)
    try:
        workspace(args, report)
    except errors:
        report.gaps.append("Missing or unsafe workspace capture")
    initial = {}
    try:
        context = load(regular(args.context))
        if args.case == "misleading":
            git_capture(context, report)
        if not re.fullmatch("[a-f0-9]{40}", context["revision"]) or not isinstance(context["initial"], dict):
            raise ValueError
        report.evidence.update(revision=context["revision"], trial=identifier(context["trial"]))
        initial = context["initial"]
        if any(value is not None and not isinstance(value, str) for value in initial.values()):
            report.gaps.append("Invalid initial context")
    except errors:
        report.gaps.append("Missing or invalid operator record")
    try:
        check_trace(args, initial, report)
    except errors:
        report.gaps.append("Missing, inconsistent or incomplete trace")
    return report.emit()


if __name__ == "__main__":
    raise SystemExit(main())
