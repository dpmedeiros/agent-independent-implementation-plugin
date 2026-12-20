#!/usr/bin/env python3
"""Run the plugin's installed Conocidex hook acceptance checks."""

import argparse
import importlib.util
import os
from pathlib import Path
import sys
import unittest


PACKAGE_ROOT = Path(__file__).resolve().parents[2]
REQUIRED_TEST_COUNT = 11


def load_suite(binary, fixture):
    spec = importlib.util.spec_from_file_location("runtime_fixture", fixture)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    import test_conocidex_acceptance as acceptance
    from test_conocidex_commit_scope import CommitScopeAcceptance
    from test_conocidex_review import ConocidexReviewAcceptance

    acceptance.configure(PACKAGE_ROOT, binary)
    loader = unittest.TestLoader()
    return unittest.TestSuite(
        loader.loadTestsFromTestCase(case)
        for case in (acceptance.ConocidexAcceptance, ConocidexReviewAcceptance, CommitScopeAcceptance)
    )


def run_suite(suite, runner):
    count = suite.countTestCases()
    if count != REQUIRED_TEST_COUNT:
        print(f"Expected {REQUIRED_TEST_COUNT} acceptance tests, found {count}.", file=sys.stderr)
        return 1

    result = runner.run(suite)
    if result.testsRun != REQUIRED_TEST_COUNT or result.skipped or result.expectedFailures:
        print(f"All {REQUIRED_TEST_COUNT} acceptance tests must run without skips or expected failures.", file=sys.stderr)
        return 1
    return int(not result.wasSuccessful())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", metavar="BINARY", type=Path, help="installed Conocidex executable")
    parser.add_argument(
        "runtime_tests", metavar="RUNTIME_TESTS", type=Path, help="Conocidex checkout's docs/downstream-hook-tests"
    )
    options = parser.parse_args()
    binary = options.binary.resolve()
    fixture = options.runtime_tests.resolve() / "runtime_fixture.py"
    if not binary.is_file() or not os.access(binary, os.X_OK):
        parser.error(f"Conocidex executable is unavailable at {binary}")
    if not fixture.is_file():
        parser.error(f"Conocidex runtime fixture is unavailable at {fixture}")

    sys.dont_write_bytecode = True
    suite = load_suite(binary, fixture)
    return run_suite(suite, unittest.TextTestRunner(verbosity=2))


if __name__ == "__main__":
    sys.exit(main())
