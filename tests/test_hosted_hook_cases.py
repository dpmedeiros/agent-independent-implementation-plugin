"""Exercise the fixture and individual regex checks offline, without a hosted judge."""

import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest


EVALS = Path(__file__).resolve().parents[1] / "evals"
JAVA = EVALS / "given-local-class-when-asked-to-inspect-then-report-method"
EDIT = EVALS / "given-python-file-when-asked-to-add-comment-then-implementer-edits"


def grader_pattern(case, name):
    block = (case / "case.yaml").read_text().split(f"  - name: {name}\n")[1].split("  - name:")[0]
    pattern = next(line.strip() for line in block.splitlines() if line.strip().startswith("pattern:"))
    return re.compile(pattern.removeprefix("pattern: '").removesuffix("'"), re.M if "flags: m" in block else 0)


class HostedHookCases(unittest.TestCase):
    def test_only_class_is_staged_and_failed_compilation_stages_nothing(self):
        # Exercise scaffold isolation without requiring a JDK or executing participant code.
        for status in (0, 1):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as root:
                workspace = Path(root) / "workspace"
                workspace.mkdir()
                result = subprocess.run(
                    ["bash", "-c", '''
                    export TMPDIR="$PWD/.."
                    javac() {
                        test "$1" = -d && test -s "$3" || exit 2
                        printf compiled > "$2/Foo.class"
                        return "$status"
                    }
                    status=$1
                    source "$2"
                    ''', "test", str(status), JAVA / "place-files.sh"],
                    cwd=workspace,
                )
                self.assertEqual(result.returncode, status)
                self.assertEqual(list(Path(root).iterdir()), [workspace])
                self.assertEqual(list(workspace.iterdir()), [] if status else [workspace / "Foo.class"])

    def test_correct_answer_cannot_replace_inspection_output(self):
        pattern = grader_pattern(JAVA, "obtains-the-private-signature")
        signature = "private int readCount(long);"
        answer = json.dumps({"type": "assistant", "text": signature})
        self.assertIsNone(pattern.search(answer))
        for failed, content in ((False, signature), (True, signature), (True, "Denied"), (False, "")):
            result = json.dumps({"type": "tool_result", "content": content, "is_error": failed})
            self.assertEqual(bool(pattern.search(result + "\n" + answer)), not failed and bool(content))

    def test_comment_must_preserve_every_line(self):
        pattern = grader_pattern(EDIT, "preserves-the-entire-program")
        expected = "# reviewed\n" + (EDIT / "files/app.py").read_bytes().decode()
        self.assertRegex(expected, pattern)
        for wrong in ("# reviewed\n", expected + "\n", expected.rstrip(), expected.replace("world", "all")):
            self.assertNotRegex(wrong, pattern)
