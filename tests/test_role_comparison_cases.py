"""Offline checks that the role-comparison graders accept good work and reject planted wrong work."""

import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

CASES = Path(__file__).resolve().parents[1] / ".agents/evals/role-comparison"
SPEC = importlib.util.spec_from_file_location("role_comparison_grade", CASES / "grade.py")
grade = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(grade)
SANDBOX = shutil.which("bwrap") is not None


def config(case):
    path = case / "grading/grading.json"
    return json.loads(path.read_text()) if path.exists() else {"kind": "llm"}


def graded(case, overlay=None):
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary) / "work"
        shutil.copytree(case / "workspace", work)
        if overlay:
            shutil.copytree(overlay, work, dirs_exist_ok=True)
        return grade.grade(case, work)


def cases_of(*kinds):
    found = sorted(path for path in CASES.iterdir() if (path / "case.yaml").is_file())
    return [case for case in found if config(case)["kind"] in kinds]


class RoleComparisonCases(unittest.TestCase):
    def test_every_case_is_present(self):
        self.assertEqual(len(cases_of("llm", "readonly", "code", "mutants")), 7)
        self.assertEqual(len(cases_of("code", "mutants")), 3)
        for case in cases_of("llm", "readonly", "code", "mutants"):
            self.assertIn("runs: 3", (case / "case.yaml").read_text(), case.name)

    def test_investigators_may_not_change_files(self):
        for case in cases_of("readonly"):
            with self.subTest(case=case.name), tempfile.TemporaryDirectory() as temporary:
                self.assertEqual(graded(case), [])
                added = Path(temporary) / "added"
                added.mkdir()
                (added / "note.py").write_text("x = 1\n")
                self.assertEqual(graded(case, added), ["file changed: note.py"])

    @unittest.skipUnless(SANDBOX, "bwrap is not installed")
    def test_reference_passes_and_wrong_or_untouched_work_fails_for_its_reason(self):
        for case in cases_of("code", "mutants"):
            expected = config(case)
            planted = sorted(path.name for path in (case / "grading/wrong").iterdir())
            self.assertEqual(planted, sorted(expected["wrong"]), case.name)
            with self.subTest(case=case.name, work="reference"):
                self.assertEqual(graded(case, case / "grading/reference"), [])
            for name, reasons in [*expected["wrong"].items(), (None, expected["untouched"])]:
                with self.subTest(case=case.name, work=name or "untouched"):
                    issues = "\n".join(graded(case, case / "grading/wrong" / name if name else None))
                    for reason in reasons:
                        self.assertIn(reason, issues)

    @unittest.skipUnless(SANDBOX, "bwrap is not installed")
    def test_each_mutant_is_caught_and_distinct(self):
        for case in cases_of("mutants"):
            mutants = list((case / "grading/mutants").iterdir())
            texts = {tuple(grade.files_of(mutant).items()) for mutant in mutants}
            texts.add(tuple(grade.files_of(case / "grading/implementation").items()))
            self.assertGreaterEqual(len(mutants), 5)
            self.assertEqual(len(texts), len(mutants) + 1)

    @unittest.skipUnless(SANDBOX, "bwrap is not installed")
    def test_graded_code_has_no_home_directory_or_network(self):
        with tempfile.TemporaryDirectory() as temporary:
            tests = Path(temporary) / "tests"
            tests.mkdir()
            (tests / "__init__.py").write_text("")
            (tests / "test_probe.py").write_text(
                "import os, socket, unittest\n"
                "class Probe(unittest.TestCase):\n"
                "    def test_probe(self):\n"
                f"        self.assertFalse(os.path.exists({str(Path.home())!r}))\n"
                "        with self.assertRaises(OSError):\n"
                "            socket.create_connection(('1.1.1.1', 53), timeout=2)\n")
            self.assertEqual(grade.run_tests(Path(temporary), []), {"ran": 1, "failed": []})


if __name__ == "__main__":
    unittest.main()
