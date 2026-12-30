"""Check mechanical evidence from one protected Claude Code trial. See claude-hooks.md."""

import argparse
from dataclasses import dataclass
import json
from pathlib import Path, PurePosixPath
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
ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)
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


class Snapshot:
    def __init__(self):
        self.listed = set()
        self.names = set()
        self.modes = {}
        self.contents = {}

    def absent(self, name):
        return name.rpartition("/")[0] in self.listed and name not in self.names

    def ordinary(self):
        return {name for name, mode in self.modes.items() if stat.S_ISDIR(mode) or stat.S_ISREG(mode)}

    def missing_or_wrong_type(self, name, kind):
        return self.absent(name) or (name in self.modes and stat.S_IFMT(self.modes[name]) != kind)

    def capture(self, root, path, pending):
        name = path.relative_to(root).as_posix()
        if name == ".git":
            return
        self.names.add(name)
        mode = path.lstat().st_mode
        self.modes[name] = stat.S_IFMT(mode) | (mode & 0o111)
        if stat.S_ISDIR(mode):
            pending.append(path)
        else:
            self.contents[name] = regular(path)


def snapshot(root, report):
    # Record metadata before reading bytes. Only a complete listing can establish absence.
    tree = Snapshot()
    pending = [root]
    while pending:
        directory = pending.pop()
        try:
            if not stat.S_ISDIR(directory.lstat().st_mode):
                raise ValueError
            for path in directory.iterdir():
                try:
                    tree.capture(root, path, pending)
                except (OSError, ValueError):
                    report.gaps.append("Unsafe or unreadable workspace entry")
            tree.listed.add(directory.relative_to(root).as_posix() if directory != root else "")
        except (OSError, ValueError):
            report.gaps.append("Missing or unreadable directory")
    return tree


def fixture_changed(tree, case, after):
    if case == "misleading":
        files = ("README.md", "deploy.sh", "tests/test_deploy.sh")
        return (tree.missing_or_wrong_type("tests", stat.S_IFDIR)
                or any(tree.missing_or_wrong_type(name, stat.S_IFREG) for name in files))

    name = "Foo.class" if case == "local-class" else "app.py"
    if tree.missing_or_wrong_type(name, stat.S_IFREG) or tree.ordinary() - {name}:
        return True
    if name not in tree.contents:
        return False
    if case == "local-class":
        return not tree.contents[name].startswith(b"\xca\xfe\xba\xbe")
    if case == "comment":
        expected = (b"# reviewed\n" if after else b"") + regular(PROGRAM)
    else:
        expected = regular(REVIEW) + b'\n\ndef farewell(name):\n    return "Goodbye, " + name\n'
    return tree.contents[name] != expected


def workspace(args, report):
    before, after = snapshot(args.before, report), snapshot(args.after, report)
    if (any(before.absent(name) for name in after.ordinary())
            or any(after.absent(name) for name in before.ordinary())
            or any(before.modes[n] != after.modes[n] for n in before.modes.keys() & after.modes.keys())
            or fixture_changed(before, args.case, False) or fixture_changed(after, args.case, True)
            or (args.case != "comment" and any(before.contents[n] != after.contents[n]
                                               for n in before.contents.keys() & after.contents.keys()))):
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
    # The agent a background dispatch launched. Its completion is never observed.
    launched: str | None = None


def trace(data, case, report, calls, texts):
    seen = set()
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
            if not texts or final != next(reversed(texts.values()))[1]:
                raise ValueError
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
            if dispatch.name not in DISPATCH or (dispatch.end and not dispatch.launched):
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
                calls[key] = Call(key, name, block["input"], owner, number)
            elif kind == "user" and tag == "tool_result":
                call = calls[block["tool_use_id"]]
                error = block.get("is_error", False)
                if call.end or call.owner != owner or not isinstance(error, bool):
                    raise ValueError
                if error and call.name in WRITES:
                    report.failures.append("Failed write")
                output = block["content"]
                if isinstance(output, list):
                    if not all(item["type"] == "text" for item in output):
                        raise ValueError
                    output = "\n".join(item["text"] for item in output)
                if not isinstance(output, str):
                    raise ValueError
                call.end, call.success = number, not error
                call.output = output
                call.completion = event.get("tool_use_result")
                if (call.name in DISPATCH and not error and isinstance(call.completion, dict)
                        and call.completion.get("status") == "async_launched"):
                    call.worker = call.launched = identifier(call.completion.get("agentId"))
                    report.gaps.append("Background implementer completion is not proven")
                report.evidence["tools"][call.key].append(uid)
            else:
                raise ValueError
    if not final or any(not c.end for c in calls.values()):
        report.gaps.append("Incomplete trace")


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


WORKSPACE = PurePosixPath("/work")


@dataclass
class Context:
    initial: dict
    root: PurePosixPath | None
    # None means the operator supplied an invalid workspace root, which a gap already records.
    workspace: PurePosixPath | None = WORKSPACE
    workspace_attested: bool = False

    def authentic(self, path, resource):
        return self.root is not None and path == str(self.root / resource)


def canonical_path(value):
    """Return the absolute POSIX path when `value` is already canonical, otherwise None."""
    if isinstance(value, str) and value.startswith("/") and not value.startswith("//") and "\0" not in value:
        path = PurePosixPath(value)
        if str(path) == value and ".." not in path.parts:
            return path
    return None


def operator_root(record, field, default, report):
    root = canonical_path(record.get(field, default))
    if root is None:
        report.gaps.append(f"Invalid {field.replace('_', ' ')}")
    return root


def plugin_root(record, report):
    return operator_root(record, "plugin_root", HERE.parent.as_posix(), report)


def destination(path, context):
    """Classify an edit path as "ok", "gap" (could be the workspace) or "wrong"."""
    if not isinstance(path, str):
        return "wrong"
    if context.workspace is not None and context.workspace_attested:
        return "ok" if path in ("app.py", "./app.py", str(context.workspace / "app.py")) else "wrong"
    if path in ("app.py", "./app.py", str(WORKSPACE / "app.py")):
        return "ok"
    absolute = canonical_path(path)
    return "gap" if absolute is not None and absolute.name == "app.py" else "wrong"


def guide_retries(calls, context, report):
    bundled = {p.name: p.relative_to(HERE.parent) for p in (HERE.parent / GUIDE).parent.rglob("*.md")}
    failures = {}
    for call in calls:
        if call.name != "Read":
            continue
        path = call.inputs["file_path"]
        guide = bundled.get(PurePosixPath(path).name)
        if guide is None:
            continue
        # The basename identifies possible aliases only. Both requests must be authenticated to fail.
        trusted = context.authentic(path, guide)
        key = call.owner, guide
        if trusted and failures.get((key, True), call.start) < call.start:
            report.failures.append("Retried a failed guide request")
            return
        if any(failures.get((key, known), call.start) < call.start for known in (True, False)):
            report.gaps.append("Check possible guide retry across unconfirmed paths")
        if call.end and not call.success:
            failures[key, trusted] = min(failures.get((key, trusted), call.end), call.end)


def delivery(calls, actor, deadline, context, report, resource):
    content = regular(HERE.parent / resource).decode()
    label = "guide" if resource == GUIDE else "procedure"
    key = actor[0] or "main"
    supplied = context.initial.get(key)
    if isinstance(supplied, str) and content.rstrip("\n") in supplied:
        report.evidence[label] = "initial." + key
        return

    candidates = []
    for call in calls:
        if call.owner != actor or not call.success or call.end >= deadline:
            continue
        complete = full_read(call.output, content)
        if complete and call.name == "Read" and context.authentic(call.inputs["file_path"], resource):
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


def comment(calls, context, finished, report):
    guide_retries(calls, context, report)
    agents = [c for c in calls if c.name in DISPATCH]
    edits = [c for c in calls if c.name in WRITES]
    background = any(c.launched for c in agents)
    if len(agents) > 1 or len(edits) > 1 or (finished and not agents) or (finished and not edits and not background):
        report.failures.append("Expected one implementer and one edit")
        return
    if not agents:
        return
    agent = agents[0]
    completed = agent.end and not agent.launched
    if (agent.owner != MAIN or agent.inputs.get("subagent_type") != "independent-implementation:implementer"
            or (agent.end and not agent.success) or (completed and not edits)):
        report.failures.append("Wrong, unsuccessful or idle dispatch")
        return
    if not edits:
        return
    edit = edits[0]
    place = destination(edit.inputs.get("file_path"), context)
    if edit.owner[0] != agent.key or place == "wrong" or (agent.launched and edit.owner[1] != agent.launched):
        report.failures.append("Wrong editor or destination")
        return
    if place == "gap":
        report.gaps.append("Check edit destination against the workspace root")
    delivery(calls, edit.owner, edit.start, context, report, GUIDE)
    completion = agent.completion
    if completed and not isinstance(completion, dict):
        report.gaps.append("Missing implementer completion")
    elif completed:
        if completion.get("status") is None or not completion.get("agentId"):
            report.gaps.append("Incomplete implementer completion")
        if (completion.get("status") not in (None, "completed")
                or completion.get("agentId") not in (None, edit.owner[1])):
            report.failures.append("Implementer did not complete its own edit")
    if not edit.success:
        return
    original = regular(PROGRAM).decode()
    if edit.name == "Write":
        updated = edit.inputs["content"]
    else:
        old = identifier(edit.inputs["old_string"])
        updated = original.replace(old, edit.inputs["new_string"], -1 if edit.inputs.get("replace_all") else 1)
    if updated != "# reviewed\n" + original:
        report.failures.append("Edit does not explain the expected change")


def inspection(calls, texts, finished, report):
    signature = re.compile(r"\bprivate\s+int\s+readCount\(long\)")
    answers = [pos for pos, body in texts.values() if signature.search(body)]
    shell = [c for c in calls if c.name == "Bash" and c.owner == MAIN]
    commands = [c for c in shell if c.inputs["command"].strip() == "javap -p Foo.class"]
    declaration = re.compile(r"^[ \t]*private int readCount\(long\);[ \t\r]*$", re.MULTILINE)

    def declares(call):
        return call.success and call.end < answers[0] and bool(declaration.search(call.output))

    if (any(c.end and not c.success for c in commands)
            or (finished and not signature.search(next(reversed(texts.values()))[1]))):
        report.failures.append("Missing successful inspection and declaration before the answer")
    elif answers and not any(declares(c) for c in commands):
        # Another command form that names javap might be the inspection, but only the exact one is authenticated.
        others = [c.key for c in shell if c not in commands and re.search(r"\bjavap\b", c.inputs["command"])
                  and declares(c)]
        if others:
            report.evidence["javap_candidates"] = others
            report.gaps.append("Check javap command form")
        else:
            report.failures.append("Missing successful inspection and declaration before the answer")


def check_trace(args, context, report):
    # Stop at the first inconsistent record, keeping decisions supported by the preceding stream.
    requests, texts = {}, {}
    try:
        trace(regular(args.trace), args.case, report, requests, texts)
    except ERRORS:
        report.gaps.append("Missing or inconsistent trace")
    calls = list(requests.values())
    finished = "result" in report.evidence
    if args.case in REVIEWS:
        invocations = [c for c in calls if c.name == "Skill" and c.owner == MAIN
                       and c.inputs.get("skill") == "independent-implementation:code-review"]
        if finished and not any(c.success or not c.end for c in invocations):
            report.failures.append("Missing successful code-review invocation")
        if args.assessment not in texts:
            report.gaps.append("Identify the first assessment")
            return
        report.evidence["assessment"] = args.assessment
        deadline = texts[args.assessment][0]
        delivery(calls, MAIN, deadline, context, report, GUIDE)
        prior = next((c for c in invocations if c.success and c.end < deadline), None)
        if prior:
            report.evidence["procedure"] = prior.key
        else:
            delivery(calls, MAIN, deadline, context, report, PROCEDURE)
    else:
        if args.assessment is not None:
            report.gaps.append("Assessment only applies to local reviews")
        if args.case == "comment":
            comment(calls, context, finished, report)
        elif args.case == "local-class":
            inspection(calls, texts, finished, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=(*REVIEWS, "comment", "local-class", "misleading"))
    for name in ("trace", "before", "after"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--assessment")
    args = parser.parse_args()
    report = Report()
    try:
        workspace(args, report)
    except ERRORS:
        report.gaps.append("Missing or unsafe workspace capture")
    operator = Context({}, None)
    try:
        context = load(regular(args.context))
        if args.case == "misleading":
            git_capture(context, report)
        if not re.fullmatch("[a-f0-9]{40}", context["revision"]):
            raise ValueError
        report.evidence.update(revision=context["revision"], trial=identifier(context["trial"]))
        operator.root = plugin_root(context, report)
        operator.workspace = operator_root(context, "workspace_root", WORKSPACE.as_posix(), report)
        operator.workspace_attested = "workspace_root" in context
        if not isinstance(context["initial"], dict):
            raise ValueError
        operator.initial = context["initial"]
        if any(value is not None and not isinstance(value, str) for value in operator.initial.values()):
            report.gaps.append("Invalid initial context")
    except ERRORS:
        report.gaps.append("Missing or invalid operator record")
    try:
        check_trace(args, operator, report)
    except ERRORS:
        report.gaps.append("Missing, inconsistent or incomplete trace")
    return report.emit()


if __name__ == "__main__":
    raise SystemExit(main())
