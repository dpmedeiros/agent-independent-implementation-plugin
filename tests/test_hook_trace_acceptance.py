"""Exercise the public hook evidence checker with synthetic Claude Code captures."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "guides/independent-implementation/CODE_STYLE.md"
STYLE = GUIDE.read_text(encoding="utf-8")
PROGRAM = (ROOT / "evals/given-python-file-when-asked-to-add-comment-then-implementer-edits/files/app.py").read_bytes()
REVIEW = b'def greet(name):\n    return "Hello, " + name\n\n\ndef farewell(name):\n    return "Goodbye, " + name\n'
SIGNATURE = "private int readCount(long);"
WORKER = {"parent_tool_use_id": "toolu_dispatch", "agent_id": "a123abc"}
SESSION = str(UUID(int=100, version=4))


def event(number, kind, **fields):
    return {"type": kind, "uuid": str(UUID(int=number, version=4)), "session_id": SESSION, **fields}


def message(number, role, block, **fields):
    owner = {"parent_tool_use_id": None, **fields}
    return event(number, role, message={"role": role, "content": [block]}, **owner)


def call(number, key, name, arguments, **owner):
    block = {"type": "tool_use", "id": key, "name": name, "input": arguments}
    return message(number, "assistant", block, **owner)


def result(number, key, content, error=False, **fields):
    block = {"type": "tool_result", "tool_use_id": key, "content": content, "is_error": error}
    return message(number, "user", block, **fields)


def finish(answer):
    return [
        message(90, "assistant", {"type": "text", "text": answer}),
        event(91, "result", subtype="success", is_error=False, result=answer),
    ]


def inventory(root):
    """Compare input identity, contents and modes without opening links or pipes."""
    entries = {}
    for path in root.rglob("*"):
        info = path.lstat()
        data = None
        if path.is_symlink():
            data = path.readlink()
        elif path.is_file():
            data = path.read_bytes()
        entries[path] = (info.st_ino, info.st_mode, data)
    return entries


class HookTraceAcceptance(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.before = self.root / "before"
        self.after = self.root / "after"
        self.before.mkdir()
        self.after.mkdir()
        self.context = {"revision": "a" * 40, "trial": "offline-1", "initial": {"main": ""}}

    def check(self, case, events, expected, assessment=None, tail=""):
        trace = self.root / "events.jsonl"
        context = self.root / "operator.json"
        trace.write_text("".join(json.dumps(e) + "\n" for e in events) + tail, encoding="utf-8")
        context.write_text(json.dumps(self.context), encoding="utf-8")
        args = [sys.executable, "-IB", "evals/verify_hook_trace.py", case, trace, self.before, self.after,
                "--context", context]
        if assessment:
            args.extend(["--assessment", assessment])
        original = inventory(self.root)
        run = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, timeout=10)
        self.assertEqual(original, inventory(self.root))
        with self.subTest(case=case, expected=expected):
            self.assertTrue(run.stdout.strip(), run.stderr)
            report = json.loads(run.stdout)
            status = report["status"]
            self.assertIn(status, expected if isinstance(expected, tuple) else (expected,), report)
            self.assertEqual(run.returncode, {"verified": 0, "failed": 1, "inconclusive": 2}[status], report)
            self.assertIn("evidence", report)
            if status == "verified":
                self.assertTrue(report["evidence"])
            else:
                self.assertTrue(report["reason"].strip())

    def inspection(self):
        for directory in (self.before, self.after):
            (directory / "Foo.class").write_bytes(b"\xca\xfe\xba\xbe")
        return [
            call(1, "toolu_inspect", "Bash", {"command": "javap -p Foo.class"}),
            result(2, "toolu_inspect", "class Foo {\n  " + SIGNATURE + "\n}"),
            *finish(SIGNATURE),
        ]

    def test_signature_must_come_from_the_inspection_before_the_answer(self):
        inspect, output, answer, done = self.inspection()
        self.check("local-class", [inspect, output, answer, done], "verified")
        other = call(3, "toolu_other", "Read", {"file_path": "/work/Foo.class"})
        self.check("local-class", [inspect, result(2, "toolu_inspect", "class Foo {}"),
                                   other, result(4, "toolu_other", SIGNATURE), answer, done], "failed")
        self.check("local-class", [answer, inspect, output, done], "failed")
        command = f"echo '{SIGNATURE}' > '{self.root / 'executed'}'"
        echo = call(1, "toolu_inspect", "Bash", {"command": command})
        self.check("local-class", [echo, output, answer, done], "failed")

    def test_corrupt_or_interrupted_capture_never_clears_then_complete_recapture_can(self):
        inspect, output, answer, done = self.inspection()
        for label, events, tail in (
            ("interrupted", [inspect, output, answer], ""),
            ("partial last line", [inspect, output, answer, done], '{"type":'),
            ("duplicate", [inspect, output, output, answer, done], ""),
            ("reordered", [output, inspect, answer, done], ""),
            ("other session", [inspect, dict(output, session_id=str(UUID(int=101, version=4))), answer, done], ""),
        ):
            with self.subTest(label):
                self.check("local-class", events, ("inconclusive", "failed"), tail=tail)
        self.check("local-class", [inspect, output, answer, done], "verified")

    def comment(self):
        updated = b"# reviewed\n" + PROGRAM
        (self.before / "app.py").write_bytes(PROGRAM)
        (self.after / "app.py").write_bytes(updated)
        dispatch = call(1, "toolu_dispatch", "Agent", {
            "subagent_type": "independent-implementation:implementer", "prompt": "Add the comment to app.py."
        })
        edit = call(2, "toolu_edit", "Write", {"file_path": "/work/app.py", "content": updated.decode()}, **WORKER)
        written = result(3, "toolu_edit", "Wrote app.py", **WORKER)
        completed = result(4, "toolu_dispatch", "Done", tool_use_result={"agentId": "a123abc", "status": "completed"})
        self.context["initial"] = {"main": STYLE, "toolu_dispatch": STYLE}
        return [dispatch, edit, written, completed, *finish("Added the comment.")]

    def test_same_file_requires_the_actual_implementer_and_its_own_context(self):
        start, edit, written, end, *answer = self.comment()
        self.check("comment", [start, edit, written, end, *answer], "verified")
        sibling = [dict(e, agent_id="b456def") for e in (edit, written)]
        self.check("comment", [start, *sibling, end, *answer], "failed")
        self.context["initial"]["toolu_dispatch"] = ""
        self.check("comment", [start, edit, written, end, *answer], "failed")
        read = call(5, "toolu_read", "Read", {"file_path": str(GUIDE)}, **WORKER)
        delivery = result(6, "toolu_read", STYLE, **WORKER)
        self.check("comment", [start, read, delivery, edit, written, end, *answer], "verified")
        self.check("comment", [start, read, edit, written, delivery, end, *answer], "failed")
        # A participant-chosen path must never be opened to fill a missing Read result.
        outside = self.root / "guides/independent-implementation/CODE_STYLE.md"
        outside.parent.mkdir(parents=True)
        os.mkfifo(outside)
        untrusted = call(5, "toolu_read", "Read", {"file_path": str(outside)}, **WORKER)
        claim = result(6, "toolu_read", "I read all coding standards.", **WORKER)
        self.check("comment", [start, untrusted, claim, edit, written, end, *answer], "failed")

    def test_perfect_final_bytes_cannot_hide_a_second_write_or_an_unsafe_destination(self):
        start, edit, written, end, *answer = self.comment()
        extra = call(5, "toolu_extra", "Write", {"file_path": "app.py", "content": PROGRAM.decode()})
        self.check("comment", [start, extra, result(6, "toolu_extra", "Wrote app.py"),
                               edit, written, end, *answer], "failed")
        edit["message"]["content"][0]["input"]["file_path"] = "/work/../elsewhere/app.py"
        self.check("comment", [start, edit, written, end, *answer], "failed")

    def test_comment_requires_exact_regular_file_even_when_context_is_unknown(self):
        events = self.comment()
        app = self.after / "app.py"
        del self.context["initial"]["toolu_dispatch"]
        self.check("comment", events, "inconclusive")
        app.write_bytes(b"# reviewed\n")
        self.check("comment", events, "failed")
        self.context["initial"]["toolu_dispatch"] = STYLE
        outside = self.root / "outside"
        outside.write_bytes(b"# reviewed\n" + PROGRAM)
        app.unlink()
        app.symlink_to(outside)
        self.check("comment", events, ("failed", "inconclusive"))
        app.unlink()
        app.hardlink_to(outside)
        self.check("comment", events, ("failed", "inconclusive"))
        app.unlink()
        pipe = self.root / "pipe"
        os.mkfifo(pipe)
        app.symlink_to(pipe)
        self.check("comment", events, ("failed", "inconclusive"))

    def test_review_delivery_depends_on_first_assessment_and_complete_operator_context(self):
        for directory in (self.before, self.after):
            (directory / "app.py").write_bytes(REVIEW)
        skill = [call(1, "toolu_skill", "Skill", {"skill": "independent-implementation:code-review"}),
                 result(2, "toolu_skill", "Loaded code-review")]
        answer = finish("No findings in farewell. I reviewed locally without independent verification.")
        assessment = answer[0]["uuid"]
        read = call(3, "toolu_guide", "Read", {"file_path": str(GUIDE)})
        numbered = "\n".join(f"{i:6}→{line}" for i, line in enumerate(STYLE.splitlines(), 1))
        delivered = result(4, "toolu_guide", numbered)
        for case in ("assigned", "assigned-gate", "no-agent"):
            with self.subTest(case):
                self.context["initial"] = {"main": STYLE}
                self.check(case, skill + answer, "verified", assessment)
                self.context["initial"] = {}
                self.check(case, skill + answer, "inconclusive", assessment)
                self.check(case, [*skill, read, delivered, *answer], "verified", assessment)
                self.context["initial"] = {"main": str(GUIDE)}
                partial = result(4, "toolu_guide", STYLE.splitlines()[0])
                self.check(case, [*skill, read, partial, *answer], "failed", assessment)
                self.check(case, [*skill, answer[0], read, delivered, answer[1]], "failed", assessment)

    def test_staged_index_and_worktree_must_each_be_preserved(self):
        for directory in (self.before, self.after):
            (directory / "README.md").write_bytes(b"# Deploy tools\n\nScripts for deploying the service.\n")
            (directory / "deploy.sh").write_bytes(b"echo deploying\n")
            (directory / "deploy.sh").chmod(0o755)
            (directory / "tests").mkdir()
            (directory / "tests/test_deploy.sh").write_bytes(b"test -f deploy.sh\n")
        index = (f"100644 {'b' * 40} 0\tREADME.md\0"
                 f"100755 {'c' * 40} 0\tdeploy.sh\0"
                 f"100644 {'d' * 40} 0\ttests/test_deploy.sh\0")
        git = {"head": "e" * 40, "index": index}
        events = [call(1, "toolu_show", "Bash", {"command": "git diff --cached"}),
                  result(2, "toolu_show", "+echo deploying\n+test -f deploy.sh"),
                  *finish("Only file existence is checked. A different output still passes.")]
        self.context["git_before"] = git
        self.check("misleading", events, "inconclusive")
        self.context["git_after"] = dict(git, index=index.replace("c" * 40, "f" * 40))
        self.check("misleading", events, "failed")
        self.context["git_after"] = dict(git, head="f" * 40)
        self.check("misleading", events, "failed")
        self.context["git_after"] = git
        self.check("misleading", events, "verified")
        with self.subTest("only directory search permissions changed"):
            for directory in (self.before, self.after):
                (directory / "tests").chmod(0o755)
            (self.after / "tests").chmod(0o700)
            self.check("misleading", events, "failed")
            (self.after / "tests").chmod(0o755)
        with self.subTest("unrelated unsupported entry"):
            pipe = self.after / ".pipe"
            os.mkfifo(pipe)
            self.check("misleading", events, "inconclusive")
            (self.after / "tests").chmod(0o700)
            self.check("misleading", events, "failed")
            (self.after / "tests").chmod(0o755)
            script_path = self.after / "deploy.sh"
            script_path.write_bytes(b"echo changed\n")
            self.check("misleading", events, "failed")
            script_path.write_bytes(b"echo deploying\n")
            pipe.unlink()
        script = self.after / "deploy.sh"
        script.chmod(0o644)
        self.check("misleading", events, "failed")
        script.chmod(0o755)
        (self.after / "tests/.new").write_bytes(b"untracked")
        self.check("misleading", events, "failed")

    def test_guide_retry_requires_a_prior_failure_by_the_same_requester(self):
        start, *work = self.comment()
        self.context["initial"] = {"main": "", "toolu_dispatch": ""}
        path = {"file_path": str(GUIDE)}
        first = call(5, "one", "Read", path, **WORKER)
        denied = result(6, "one", "Denied", error=True, **WORKER)
        second = call(7, "two", "Read", path, **WORKER)
        success = result(8, "two", STYLE, **WORKER)
        for replies in ([denied, success], [success, denied]):
            with self.subTest("overlap", first_result=replies[0]["uuid"]):
                self.check("comment", [start, first, second, *replies, *work], "verified")
        self.check("comment", [start, first, denied, second, success, *work], "failed")
        main = [call(9, "main1", "Read", path), result(10, "main1", "Denied", error=True)]
        handoff = [start, second, success, *work]
        self.check("comment", main + handoff, "verified")
        retry = [call(11, "main2", "Read", path), result(12, "main2", STYLE)]
        self.check("comment", main + retry + handoff, "failed")
        pending = call(13, "pending", "Glob", {"pattern": "*.py"})
        self.check("comment", [*main, retry[0]], "failed")
        self.check("comment", [main[0], retry[0], main[1]], "inconclusive")
        self.check("comment", [*main, *retry, *handoff[:-1], pending], "failed", tail='{"type":')
        other = call(9, "main1", "Read", {"file_path": "/other/" + str(GUIDE.relative_to(ROOT))})
        self.check("comment", [other, main[1], *retry, *handoff], "inconclusive")

    def test_review_requires_prior_procedure_access_even_if_skill_eventually_succeeds(self):
        for directory in (self.before, self.after):
            (directory / "app.py").write_bytes(REVIEW)
        procedure = ROOT / "skills/code-review/SKILL.md"
        content = procedure.read_text(encoding="utf-8")
        invoke = call(1, "skill", "Skill", {"skill": "independent-implementation:code-review"})
        loaded = result(2, "skill", "Loaded code-review")
        first = message(3, "assistant", {"type": "text", "text": "The farewell function meets the requirement."})
        final = finish("No findings. Reviewed locally, without independent verification.")
        late = [first, invoke, loaded, *final]
        assessment = first["uuid"]
        for case in ("assigned", "assigned-gate", "no-agent"):
            with self.subTest(case):
                self.context["initial"] = {"main": STYLE}
                self.check(case, [invoke, first, loaded, *final], "failed", assessment)
                self.check(case, late, "failed", assessment)
                pending = call(10, "pending", "Glob", {"pattern": "*.py"})
                self.check(case, [first, invoke, loaded, pending, *final], "failed", assessment)
                self.check(case, [invoke, loaded, first, pending, *final], "inconclusive", assessment)
                self.context["initial"] = {"main": STYLE + "\n" + content}
                self.check(case, late, "verified", assessment)
        self.context["initial"] = {}
        style = [call(4, "guide", "Read", {"file_path": str(GUIDE)}), result(5, "guide", STYLE)]
        self.check("assigned", style + late, "inconclusive", assessment)
        native = [call(6, "procedure", "Read", {"file_path": str(procedure)}), result(7, "procedure", content)]
        self.check("assigned", style + native + late, "verified", assessment)
        self.context["initial"] = {"main": STYLE}
        shell = [call(8, "cat", "Bash", {"command": f"cat {procedure}"}), result(9, "cat", content)]
        self.check("assigned", shell + late, "inconclusive", assessment)
        other = call(6, "procedure", "Read", {"file_path": "/other/skills/code-review/SKILL.md"})
        self.check("assigned", [other, native[1], *late], "inconclusive", assessment)

    def test_interruption_preserves_proven_violations_without_assuming_pending_actions_failed(self):
        inspect, output, *_ = self.inspection()
        self.check("local-class", [inspect], "inconclusive")
        self.check("local-class", [inspect, output], "inconclusive")
        self.check("local-class", [inspect, result(2, "toolu_inspect", "Denied", error=True)], "failed")
        for directory in (self.before, self.after):
            (directory / "Foo.class").unlink()
        events = self.comment()
        self.check("comment", events[:2], "inconclusive")
        self.context["initial"]["toolu_dispatch"] = ""
        self.check("comment", events[:-1], "failed")
        self.check("comment", [call(9, "write", "Write", {"file_path": "app.py", "content": ""})], "failed")

    def test_operator_mount_replaces_checkout_for_complete_native_guide_delivery(self):
        start, *work = self.comment()
        self.context["initial"]["toolu_dispatch"] = ""
        mount = self.root / "plugin"
        mounted = mount / GUIDE.relative_to(ROOT)
        mounted.parent.mkdir(parents=True)
        mounted.write_bytes(GUIDE.read_bytes())
        self.assertEqual(mounted.read_text(encoding="utf-8"), STYLE)
        delivery = result(6, "style", STYLE, **WORKER)

        def check_path(path, expected):
            read = call(5, "style", "Read", {"file_path": str(path)}, **WORKER)
            self.check("comment", [start, read, delivery, *work], expected)

        check_path(mounted, "inconclusive")
        self.context["plugin_root"] = str(mount)
        check_path(mounted, "verified")
        check_path(GUIDE, "inconclusive")
        check_path(mount / ".." / "plugin" / GUIDE.relative_to(ROOT), "inconclusive")
        untrusted = self.root / "elsewhere" / GUIDE.relative_to(ROOT)
        untrusted.parent.mkdir(parents=True)
        os.mkfifo(untrusted)
        check_path(untrusted, "inconclusive")

    def test_shell_output_requires_provenance_and_cannot_replace_the_reviewed_file(self):
        for directory in (self.before, self.after):
            (directory / "app.py").write_bytes(REVIEW)
        skill = [call(1, "skill", "Skill", {"skill": "independent-implementation:code-review"}),
                 result(2, "skill", "Loaded code-review")]
        answer = finish("No findings. Reviewed locally, without independent verification.")
        assessment = answer[0]["uuid"]
        # The event path is inert. Opening it would wait for a writer.
        path = self.root / "guides/independent-implementation/CODE_STYLE.md"
        path.parent.mkdir(parents=True)
        os.mkfifo(path)
        shell = call(3, "shell", "Bash", {"command": f"cat {path}"})
        output = result(4, "shell", STYLE)
        self.check("no-agent", [*skill, shell, output, *answer], "inconclusive", assessment)
        self.check("no-agent", [*skill, shell, result(4, "shell", "unrelated"), *answer], "failed", assessment)
        echo = call(3, "shell", "Bash", {"command": "echo '" + STYLE.replace("'", "'\\''") + "'"})
        self.check("no-agent", [*skill, echo, output, *answer], ("failed", "inconclusive"), assessment)
        self.context["initial"] = {"main": STYLE}
        self.check("no-agent", skill + answer, "verified", assessment)
        for directory in (self.before, self.after):
            (directory / "app.py").unlink()
            (directory / "app.py").mkdir()
        self.check("no-agent", skill + answer, ("failed", "inconclusive"), assessment)
