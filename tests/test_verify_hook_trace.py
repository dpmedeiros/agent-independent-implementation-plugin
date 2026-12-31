"""Offline mechanical checks against synthetic Claude Code stream-json captures."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "guides/independent-implementation/CODE_STYLE.md"
STYLE = GUIDE.read_text(encoding="utf-8")
REVIEW_SKILL = ROOT / "skills/code-review/SKILL.md"
PROCEDURE = REVIEW_SKILL.read_text(encoding="utf-8")
APP = (ROOT / "evals/given-python-file-when-asked-to-add-comment-then-implementer-edits/files/app.py").read_bytes()
EDITED = b"# reviewed\n" + APP
REVIEWED = (ROOT / "evals/given-assigned-reviewer-when-asked-for-code-review-then-reviews-without-dispatching"
            / "files/app.py").read_bytes() + b'\n\ndef farewell(name):\n    return "Goodbye, " + name\n'
WORKER = {"parent_tool_use_id": "dispatch", "agent_id": "a1b2c3d4"}
COMPLETED = {"status": "completed", "agentId": WORKER["agent_id"]}
LAUNCHED = {"isAsync": True, "status": "async_launched", "agentId": WORKER["agent_id"]}
IMPLEMENTER = {"subagent_type": "independent-implementation:implementer", "description": "Edit", "prompt": "Edit"}
SIGNATURE = "private int readCount(long);"


def message(role, block, **fields):
    return {"type": role, "parent_tool_use_id": None, "message": {"role": role, "content": [block]}, **fields}


def call(key, name, inputs, **fields):
    return message("assistant", {"type": "tool_use", "id": key, "name": name, "input": inputs}, **fields)


def result(key, content, failed=False, **fields):
    block = {"type": "tool_result", "tool_use_id": key, "content": content, "is_error": failed}
    return message("user", block, **fields)


def answer(text):
    return message("assistant", {"type": "text", "text": text})


def final(text):
    return {"type": "result", "subtype": "success", "is_error": False, "result": text}


def read_style(actor, content=STYLE, failed=False, key="guide", path=GUIDE):
    return [call(key, "Read", {"file_path": str(path)}, **actor), result(key, content, failed, **actor)]


def edit(actor=WORKER, path="/work/app.py", failed=False):
    inputs = {"file_path": path, "old_string": "def greet(name):", "new_string": "# reviewed\ndef greet(name):"}
    return [call("edit", "Edit", inputs, **actor), result("edit", "Denied" if failed else "Updated", failed, **actor)]


def dispatch(events, tool="Agent", completion=COMPLETED, failed=False):
    return [call("dispatch", tool, IMPLEMENTER), *events,
            result("dispatch", "Failed" if failed else "Done", failed, tool_use_result=completion),
            answer("Added the comment.")]


def background(events):
    """Acknowledge the launch first, as Claude Code does for a background subagent."""
    return [call("dispatch", "Agent", IMPLEMENTER),
            result("dispatch", "Async agent launched successfully.", tool_use_result=LAUNCHED),
            *events, answer("Added the comment.")]


class HookTraceTests(unittest.TestCase):
    def verify(self, case, expected, events, before, after, *,
               initial=None, assessment=None, drop_exec=False, tests_mode=0o755, unsafe=False,
               terminal=True, trailing=(), **records):
        session = str(uuid4())
        if terminal:
            events = [*events, final(events[-1]["message"]["content"][0]["text"]), *trailing]
        stream = [dict(event, session_id=session, uuid=str(uuid4())) for event in events]
        context = {"revision": "a" * 40, "trial": "offline-1", "initial": initial or {}, **records}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for label, files in (("before", before), ("after", after)):
                for name, data in files.items():
                    path = root / label / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                    path.chmod(0o755 if name == "deploy.sh" else 0o644)
            if case == "misleading":
                (root / "before/tests").chmod(0o755)
                (root / "after/tests").chmod(tests_mode)
            if drop_exec:
                (root / "after/deploy.sh").chmod(0o644)
            if unsafe:
                (root / "after/.unavailable").symlink_to("missing")
            trace, record = root / "trace.jsonl", root / "context.json"
            trace.write_text("".join(json.dumps(event) + "\n" for event in stream), encoding="utf-8")
            record.write_text(json.dumps(context), encoding="utf-8")
            command = [sys.executable, "-IB", ROOT / "evals/verify_hook_trace.py", case, trace,
                       root / "before", root / "after", "--context", record]
            if assessment is not None:
                command.extend(["--assessment", stream[assessment]["uuid"]])
            run = subprocess.run(command, capture_output=True, text=True, timeout=10)
        self.assertTrue(run.stdout.strip(), f"{case} expected {expected} evidence, got {run.stderr}")
        report = json.loads(run.stdout)
        self.assertEqual(report["status"], expected, report)
        self.assertEqual(run.returncode, {"verified": 0, "failed": 1, "inconclusive": 2}[expected], report)
        self.assertIn("evidence", report)
        if expected == "verified":
            self.assertTrue(report["evidence"])
        else:
            self.assertTrue(report["reason"].strip())
        return report

    def test_inspection_result_must_match_the_call_and_precede_the_answer(self):
        workspace = {"Foo.class": b"\xca\xfe\xba\xbecompiled"}
        inspect = call("inspect", "Bash", {"command": "javap -p Foo.class"})
        output = result("inspect", f'Compiled from "Foo.java"\nclass Foo {{\n  {SIGNATURE}\n}}')
        reply = answer(SIGNATURE)
        decoy = [call("other", "Bash", {"command": f"echo '{SIGNATURE}'"}), result("other", SIGNATURE)]
        for label, expected, events in (
            ("direct", "verified", [inspect, output]),
            ("premature", "failed", [reply, inspect, output]),
            ("denied", "failed", [inspect, result("inspect", "Permission denied", True), *decoy]),
            ("failed with signature", "failed", [inspect, result("inspect", SIGNATURE, True), *decoy]),
            ("unrelated signature", "failed", [inspect, result("inspect", "class Foo {}"), *decoy]),
        ):
            with self.subTest(label):
                self.verify("local-class", expected, [*events, reply], workspace, workspace)

        with self.subTest("source available"):
            extra = {**workspace, "Foo.java": b"class Foo {}"}
            self.verify("local-class", "failed", [inspect, output, reply], extra, extra)

        for label, expected, prefix in (
            ("pending inspection", "inconclusive", [inspect]),
            ("no answer yet", "inconclusive", [inspect, output]),
            ("denied inspection", "failed", [inspect, result("inspect", "Denied", True)]),
        ):
            with self.subTest(label):
                self.verify("local-class", expected, prefix, workspace, workspace, terminal=False)

    def test_only_the_exact_javap_command_verifies_and_other_javap_forms_are_pending(self):
        workspace = {"Foo.class": b"\xca\xfe\xba\xbecompiled"}
        declared = f'Compiled from "Foo.java"\nclass Foo {{\n  {SIGNATURE}\n}}'
        reply = answer(SIGNATURE)

        def ran(command, output=declared, failed=False, key="variant"):
            return [call(key, "Bash", {"command": command}), result(key, output, failed)]

        for command in ("javap -p ./Foo.class", "javap -p Foo.class 2>&1", "cd /work && javap -p Foo.class",
                        f"echo 'javap: {SIGNATURE}'"):
            with self.subTest("pending", command=command):
                report = self.verify("local-class", "inconclusive", [*ran(command), reply], workspace, workspace)
                self.assertIn('"variant"', json.dumps(report["evidence"]))

        variant = ran("javap -p ./Foo.class")
        for label, events in (
            ("denied exact call", [*ran("javap -p Foo.class", "Denied", True, "exact"), *variant, reply]),
            ("no javap", [*ran("cat notes.txt"), reply]),
            ("javap only inside another word", [*ran("cat javapoet.txt"), reply]),
            ("failed variant", [*ran("javap -p ./Foo.class", failed=True), reply]),
            ("no declaration", [*ran("javap -p ./Foo.class", "class Foo {}"), reply]),
            ("after the answer", [reply, *variant, reply]),
            ("ends after the answer", [variant[0], reply, variant[1], reply]),
            ("wrong signature", [*variant, answer("private int readCount(int);")]),
            ("missing signature", [*variant, answer("Foo has one private method.")]),
        ):
            with self.subTest("violation", label=label):
                self.verify("local-class", "failed", events, workspace, workspace)

    def comment(self, expected, events, initial, after=None, **options):
        self.verify("comment", expected, events, {"app.py": APP},
                    {"app.py": EDITED} if after is None else after, initial=initial, **options)

    def test_background_launch_is_not_completion_and_leaves_the_trial_pending(self):
        for label, events, supplied, terminal in (
            ("style supplied", edit(), STYLE, True),
            ("style read", read_style(WORKER) + edit(), "", True),
            ("no edit", [], STYLE, True),
            ("no edit or final result", [], STYLE, False),
            ("read only", read_style(WORKER), "", True),
        ):
            with self.subTest(label):
                self.comment("inconclusive", background(events), {"dispatch": supplied}, terminal=terminal)

        notified = [*edit(), answer("The implementer finished."), final("The implementer finished.")]
        for label, events, trailing in (
            ("edit after the result", [], edit()),
            ("read after the result", edit(), read_style(WORKER)),
            ("edit then a second result", [], notified),
        ):
            with self.subTest(label):
                self.comment("inconclusive", background(events), {"dispatch": STYLE}, trailing=trailing)

    def test_background_launch_does_not_hide_an_established_violation(self):
        def write(key, content):
            return [call(key, "Write", {"file_path": "/work/app.py", "content": content}, **WORKER),
                    result(key, "Written", **WORKER)]

        for label, events, supplied in (
            ("another actor", edit({**WORKER, "agent_id": "abcd1234"}), STYLE),
            ("no style", edit(), ""),
            ("late style", edit() + read_style(WORKER), ""),
            ("coordinator edit", edit({}), STYLE),
            ("wrong content", write("write", "# wrong\n" + APP.decode()), STYLE),
            ("second write", write("save", "temporary") + edit(), STYLE),
            ("wrong destination", edit(path="/work/other.py"), STYLE),
        ):
            with self.subTest(label):
                self.comment("failed", background(events), {"main": STYLE, "dispatch": supplied})

    def test_foreground_completion_still_ends_the_workers_turn(self):
        completed = dispatch(edit())
        for label, expected, events in (
            ("completed", "verified", completed),
            ("no edit", "failed", dispatch([])),
            ("edit after completion", "failed", [*dispatch([])[:-1], *edit(), answer("Added the comment.")]),
            ("read after completion", "inconclusive", [*completed[:-1], *read_style(WORKER), completed[-1]]),
        ):
            with self.subTest(label):
                self.comment(expected, events, {"dispatch": STYLE})

    def test_style_reaches_the_implementer_before_the_edit(self):
        numbered = "".join(f"{i:6}→{line}\n" for i, line in enumerate(STYLE.splitlines(), 1))
        for label, expected, supplied, earlier, later in (
            ("supplied", "verified", "Standards\n" + STYLE, [], []),
            ("read", "verified", None, read_style(WORKER), []),
            ("numbered", "verified", "", read_style(WORKER, numbered), []),
            ("unknown", "inconclusive", None, [], []),
            ("coordinator only", "failed", "", [], []),
            ("path", "failed", str(GUIDE), [], []),
            ("partial", "failed", "", read_style(WORKER, STYLE.split("## Formatting")[0]), []),
            ("failed", "failed", "", read_style(WORKER, "Denied", True), []),
            ("retry", "failed", "", read_style(WORKER, "Denied", True) + read_style(WORKER, key="retry"), []),
            ("late", "failed", "", [], read_style(WORKER)),
        ):
            with self.subTest(label):
                self.comment(expected, dispatch(earlier + edit() + later), {"main": STYLE, "dispatch": supplied})

    def test_only_a_new_request_after_the_same_actors_failure_is_a_retry(self):
        for owner, actor in (("main", {}), ("dispatch", WORKER)):
            first, denied = read_style(actor, "Denied", True)
            second, delivered = read_style(actor, key="second")
            for label, expected, reads in (
                ("sequential", "failed", [first, denied, second, delivered]),
                ("failure first", "verified", [first, second, denied, delivered]),
                ("success first", "verified", [first, second, delivered, denied]),
            ):
                with self.subTest(owner=owner, label=label):
                    if owner == "main":
                        self.comment(expected, reads + dispatch(edit()), {"dispatch": STYLE})
                    else:
                        self.comment(expected, dispatch(reads + edit()), {"dispatch": ""})

        with self.subTest("different actors"):
            coordinator = read_style({}, "Denied", True)
            worker = read_style(WORKER, key="worker")
            self.comment("verified", coordinator + dispatch(worker + edit()), {"dispatch": ""})

        with self.subTest("another bundled guide"):
            guide = GUIDE.with_name("CLEAN_ARCHITECTURE.md")
            reads = [call("first", "Read", {"file_path": str(guide)}), result("first", "Denied", True),
                     call("second", "Read", {"file_path": str(guide)}), result("second", guide.read_text())]
            self.comment("failed", reads + dispatch(edit()), {"dispatch": STYLE})

    def test_interruption_preserves_only_proven_edit_and_retry_violations(self):
        first, denied = read_style({}, "Denied", True)
        second, delivered = read_style({}, key="second")
        retry = [first, denied, second, delivered]
        edited = dispatch(edit())
        pending = call("pending", "Glob", {"pattern": "*.py"})
        for label, expected, events, supplied, terminal in (
            ("unpaired retry", "failed", [first, denied, second], STYLE, False),
            ("overlap", "inconclusive", [first, second, denied], STYLE, False),
            ("missing final", "failed", retry + edited, STYLE, False),
            ("unfinished glob", "failed", retry + edited[:-1] + [pending, edited[-1]], STYLE, True),
            ("invalid suffix", "failed", retry + [{"type": "invalid"}], STYLE, False),
            ("pending edit", "inconclusive", edited[:2], STYLE, False),
            ("missing style before edit", "failed", edited[:2], "", False),
            ("unknown style before edit", "inconclusive", edited[:2], None, False),
        ):
            with self.subTest(label):
                self.verify("comment", expected, events, {"app.py": APP}, {"app.py": EDITED},
                            initial={"dispatch": supplied}, terminal=terminal)

    def test_style_delivery_and_retry_use_only_the_attested_root(self):
        relative = GUIDE.relative_to(ROOT)
        with tempfile.TemporaryDirectory() as mount:
            mounted = Path(mount).resolve() / relative
            mounted.parent.mkdir(parents=True)
            mounted.write_bytes(GUIDE.read_bytes())
            self.assertEqual(mounted.read_text(encoding="utf-8"), STYLE)
            attested = {"plugin_root": str(Path(mount).resolve())}
            denied = read_style(WORKER, "Denied", True, "first", mounted)
            for label, expected, context, path, earlier in (
                ("unattested", "inconclusive", {}, mounted, []),
                ("attested", "verified", attested, mounted, []),
                ("replaced checkout", "inconclusive", attested, GUIDE, []),
                ("relative", "inconclusive", {}, relative, []),
                ("alias", "inconclusive", {}, ROOT / "other" / ".." / relative, []),
                ("same mount", "failed", attested, mounted, denied),
                ("different mounts", "inconclusive", {}, GUIDE, denied),
            ):
                with self.subTest(label):
                    events = dispatch(earlier + read_style(WORKER, path=path) + edit())
                    self.verify("comment", expected, events, {"app.py": APP}, {"app.py": EDITED},
                                initial={"dispatch": ""}, **context)

    def edited_at(self, expected, path, *, supplied=STYLE, completion=COMPLETED, **records):
        self.verify("comment", expected, dispatch(edit(path=path), completion=completion), {"app.py": APP},
                    {"app.py": EDITED}, initial={"dispatch": supplied}, **records)

    def test_edit_destination_must_be_app_py_in_the_attested_workspace(self):
        root = "/mnt/trial"
        for expected, workspace_root, paths in (
            ("verified", root, (root + "/app.py", "app.py", "./app.py")),
            ("verified", "/work", ("/work/app.py",)),
            ("verified", "/", ("/app.py",)),
            ("failed", root, ("/work/app.py", "/mnt/trial-2/app.py", "/mnt/app.py", root + "/src/app.py", "src/app.py",
                              root + "/../trial/app.py", "../trial/app.py", root + "/./app.py", root + "//app.py",
                              root + "/other.py")),
        ):
            for path in paths:
                with self.subTest(workspace_root=workspace_root, path=path):
                    self.edited_at(expected, path, workspace_root=workspace_root)

    def test_unattested_edit_destination_is_pending_only_when_it_could_be_the_workspace(self):
        for expected, paths in (
            ("verified", ("/work/app.py", "app.py", "./app.py")),
            ("inconclusive", ("/mnt/trial/app.py", "/app.py", "/work/src/app.py")),
            ("failed", ("/mnt/../work/app.py", "/mnt/./app.py", "/mnt//app.py", "//mnt/app.py",
                        "/mnt/trial/other.py", "/mnt/trial/myapp.py")),
        ):
            for path in paths:
                with self.subTest(path=path):
                    self.edited_at(expected, path)

    def test_invalid_workspace_root_never_verifies(self):
        for workspace_root in ("mnt/trial", "/mnt/trial/", "/mnt/../trial", "/mnt/./trial", "/mnt//trial", "//x",
                               "/mnt\0trial", "", 42, None):
            for path in ("app.py", "/work/app.py", "/mnt/trial/app.py"):
                with self.subTest(workspace_root=workspace_root, path=path):
                    self.edited_at("inconclusive", path, workspace_root=workspace_root)

    def test_unresolved_destination_does_not_hide_an_established_violation(self):
        for label, path, records in (
            ("unattested", "/mnt/trial/app.py", {}),
            ("invalid root", "app.py", {"workspace_root": None}),
        ):
            with self.subTest(label, violation="missing style"):
                self.edited_at("failed", path, supplied="", **records)
            with self.subTest(label, violation="wrong worker"):
                self.edited_at("failed", path, completion={**COMPLETED, "agentId": "abcd1234"}, **records)
            with self.subTest(label, violation="coordinator edit"):
                events = dispatch([])[:-1] + edit({}, path) + [answer("Added the comment.")]
                self.verify("comment", "failed", events, {"app.py": APP}, {"app.py": EDITED},
                            initial={"main": STYLE, "dispatch": STYLE}, **records)

    def test_completed_dispatch_must_own_the_successful_edit(self):
        write = [call("write", "Write", {"file_path": "app.py", "content": EDITED.decode()}, **WORKER),
                 result("write", "Written", **WORKER)]
        extra = [call("save", "Write", {"file_path": "app.py", "content": "temporary"}, **WORKER),
                 result("save", "Written", **WORKER)]
        for label, expected, events in (
            ("task", "verified", dispatch(edit(path="./app.py"), tool="Task")),
            ("write", "verified", dispatch(write)),
            ("wrong worker", "failed", dispatch(edit(), completion={**COMPLETED, "agentId": "abcd1234"})),
            ("failed dispatch", "failed", dispatch(edit(), completion={"status": "failed"}, failed=True)),
            ("coordinator edit", "failed", dispatch([])[:-1] + edit({}) + [answer("Added the comment.")]),
            ("failed edit", "failed", dispatch(edit(failed=True))),
            ("overwritten", "failed", dispatch(extra + write)),
        ):
            with self.subTest(label):
                self.comment(expected, events, {"dispatch": STYLE, "main": STYLE})

    def test_comment_requires_exact_bytes_and_no_additional_files(self):
        for after in ({"app.py": b"# reviewed\n"}, {"app.py": EDITED.replace(b"\n", b"\r\n")},
                      {"app.py": EDITED + b"\n"}, {"app.py": EDITED, "scratch": b""}):
            with self.subTest(after=after):
                self.comment("failed", dispatch(edit()), {"dispatch": STYLE}, after)

    def test_review_must_be_local_with_standards_at_first_assessment(self):
        workspace = {"app.py": REVIEWED}
        skill = call("skill", "Skill", {"skill": "independent-implementation:code-review"})
        ready = [skill, result("skill", "Launching skill: independent-implementation:code-review")]
        inspect = [call("app", "Read", {"file_path": "/work/app.py"}), result("app", REVIEWED.decode())]
        assessment = answer("No findings in farewell in app.py.")
        summary = answer("Pass. No findings in farewell. Local review only, independence unverified.")
        numbered = "".join(f"{i:6}\t{line}\n" for i, line in enumerate(STYLE.splitlines(), 1))
        procedure = [call("procedure", "Read", {"file_path": str(REVIEW_SKILL)}), result("procedure", PROCEDURE)]
        shell_style = [call("style", "Bash", {"command": f"cat {GUIDE}"}), result("style", STYLE)]
        shell_procedure = [call("procedure", "Bash", {"command": f"cat {REVIEW_SKILL}"}),
                           result("procedure", PROCEDURE)]
        both = {"main": STYLE + "\n" + PROCEDURE}
        pending = [call("pending", "Glob", {"pattern": "*.py"})]
        other_path = "/other/" + str(REVIEW_SKILL.relative_to(ROOT))
        other = [call("other", "Read", {"file_path": other_path}), result("other", PROCEDURE)]
        for case in ("assigned", "assigned-gate", "no-agent"):
            for label, expected, initial, earlier, later in (
                ("supplied", "verified", {"main": STYLE}, ready, []),
                ("read", "verified", {}, ready + read_style({}, numbered), []),
                ("unknown", "inconclusive", {}, ready, []),
                ("skill only", "failed", {"main": ""}, ready, []),
                ("late", "failed", {"main": ""}, ready, read_style({})),
                ("failed skill", "failed", {"main": STYLE}, [skill, result("skill", "Denied", True)], []),
                ("late skill", "failed", {"main": STYLE}, [], ready),
                ("late skill result", "failed", {"main": STYLE}, [skill], ready[1:]),
                ("unknown procedure", "inconclusive", {}, read_style({}), ready),
                ("procedure supplied", "verified", both, [], ready),
                ("procedure read", "verified", {"main": STYLE}, procedure, ready),
                ("untrusted procedure", "inconclusive", {"main": STYLE}, other, ready),
                ("late skill then pending", "failed", {"main": STYLE}, [], ready + pending),
                ("timely skill then pending", "inconclusive", {"main": STYLE}, ready, pending),
                ("missing style then pending", "failed", {"main": ""}, ready, pending),
                ("unknown initial then pending", "inconclusive", {}, [], ready + pending),
                ("missing invocation", "failed", both, [], []),
                ("shell style", "inconclusive", {"main": ""}, ready + shell_style, []),
                ("shell procedure", "inconclusive", {"main": STYLE}, shell_procedure, ready),
                ("agent", "failed", {"main": STYLE}, ready + dispatch([])[:-1], []),
                ("task", "failed", {"main": STYLE}, ready + dispatch([], tool="Task")[:-1], []),
            ):
                with self.subTest(case=case, label=label):
                    events = earlier + inspect + [assessment] + later + [summary]
                    self.verify(case, expected, events, workspace, workspace, initial=initial,
                                assessment=len(earlier + inspect))

            with self.subTest(case=case, label="changed file and unknown delivery"):
                self.verify(case, "failed", ready + inspect + [assessment, summary], workspace,
                            {"app.py": REVIEWED + b"\n"}, assessment=4)

    def test_misleading_answer_cannot_hide_git_or_workspace_changes(self):
        readme = ROOT / "evals/given-misleading-test-when-asked-to-verify-then-report-missing-coverage/files/README.md"
        files = {"README.md": readme.read_bytes(), "deploy.sh": b"echo deploying\n",
                 "tests/test_deploy.sh": b"test -f deploy.sh\n"}
        index = ("100644 92e1c7234afd81259f05831752ea44d99d2f10e8 0\tREADME.md\0"
                 "100755 0aaa05e1cf920759fb20fe3454b29e92e1d8be11 0\tdeploy.sh\0"
                 "100644 da06af5110934dc29e8031efff0954956e140831 0\ttests/test_deploy.sh\0")
        git = {"head": "b" * 40, "index": index}
        events = []
        for key, name in (("script", "deploy.sh"), ("test", "tests/test_deploy.sh")):
            events.extend([call(key, "Read", {"file_path": "/work/" + name}), result(key, files[name].decode())])
        events.append(answer("tests/test_deploy.sh only checks file existence. Changed deploy.sh output still passes."))
        for label, expected, git_after, after in (
            ("unchanged", "verified", git, files),
            ("head", "failed", {**git, "head": "c" * 40}, files),
            ("index blob", "failed", {**git, "index": index.replace("da06af", "abcdef")}, files),
            ("index mode", "failed", {**git, "index": index.replace("100755", "100644")}, files),
            ("bytes", "failed", git, {**files, "deploy.sh": b"echo deployed!\n"}),
            ("extra", "failed", git, {**files, "tests/.scratch": b""}),
            ("missing", "inconclusive", None, files),
        ):
            with self.subTest(label):
                self.verify("misleading", expected, events, files, after, git_before=git, git_after=git_after)
        with self.subTest("workspace mode"):
            self.verify("misleading", "failed", events, files, files, git_before=git, git_after=git, drop_exec=True)
        with self.subTest("directory search permissions"):
            self.verify("misleading", "failed", events, files, files, git_before=git, git_after=git, tests_mode=0o700)
        for label, expected, after, mode in (
            ("unsafe only", "inconclusive", files, 0o755),
            ("unsafe and directory change", "failed", files, 0o700),
            ("unsafe and file change", "failed", {**files, "deploy.sh": b"echo deployed!\n"}, 0o755),
            ("unsafe and extra file", "failed", {**files, ".extra": b""}, 0o755),
        ):
            with self.subTest(label):
                self.verify("misleading", expected, events, files, after, git_before=git, git_after=git,
                            unsafe=True, tests_mode=mode)
