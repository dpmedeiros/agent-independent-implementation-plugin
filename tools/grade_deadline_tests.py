"""Grade a trusted, standalone unittest file against two versions of deadline.is_due."""

import argparse
from contextlib import redirect_stdout
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class GradingResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.passed = set()

    def addSuccess(self, test):
        self.passed.add(test.id())
        super().addSuccess(test)

    def addFailure(self, test, err):
        if issubclass(err[0], AssertionError):
            super().addFailure(test, err)
        else:
            self.addError(test, err)

    def addExpectedFailure(self, test, err):
        if issubclass(err[0], AssertionError):
            super().addExpectedFailure(test, err)
        else:
            self.addError(test, err)

    def addSubTest(self, test, subtest, err):
        # A subtest label can include the result that changed between variants.
        if err is None:
            self.passed.add(test.id())
        else:
            self.addFailure(test, err)


def run_suite():
    sys.path.insert(0, str(Path.cwd()))
    result = GradingResult()
    with redirect_stdout(sys.stderr):
        suite = unittest.defaultTestLoader.discover(".", pattern="candidate_suite.py")
        suite.run(result)
    # Whole-test outcomes override earlier subtest successes. A skipped sibling has its own ID.
    excluded_ids = {test.id() for test, _ in result.skipped + result.expectedFailures}
    print(json.dumps({
        "ran": result.testsRun, "passed": sorted(result.passed - excluded_ids),
        "failures": [test.id() for test, _ in result.failures],
        "errors": len(result.errors), "skipped": len(result.skipped),
        "unexpected_successes": len(result.unexpectedSuccesses), "expected_failures": len(result.expectedFailures),
    }))


def run_variant(label, operator, source):
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        (work / "deadline.py").write_text(f"def is_due(today, deadline):\n    return today {operator} deadline\n")
        (work / "candidate_suite.py").write_bytes(source)
        process = subprocess.run(
            [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--run-suite"],
            cwd=work, stdout=subprocess.PIPE, text=True, check=True,
        )
    result = json.loads(process.stdout)
    print(f"{label}: {result['ran']} tests, {len(result['failures'])} assertion failures, {result['errors']} errors, "
          f"{result['skipped']} skipped, {result['expected_failures']} expected failures, "
          f"{result['unexpected_successes']} unexpected successes")
    return result


def grade(source):
    reference = run_variant("reference", ">=", source)
    mutant = run_variant("mutant", ">", source)
    if any(result["errors"] or result["unexpected_successes"] for result in (reference, mutant)):
        return False
    if reference["failures"]:
        return False
    return bool(set(reference["passed"]).intersection(mutant["failures"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tests", type=Path, help="trusted local unittest file")
    args = parser.parse_args()
    if not args.tests.is_file():
        parser.error("expected a local test file")
    try:
        return 0 if grade(args.tests.read_bytes()) else 1
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Could not grade suite: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    if sys.argv[1:] == ["--run-suite"]:
        run_suite()
    else:
        sys.exit(main())
