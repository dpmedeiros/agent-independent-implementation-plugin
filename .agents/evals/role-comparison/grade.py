#!/usr/bin/env python3
"""Grade a finished role-comparison workspace. Model-written code runs only inside bwrap.

Usage: grade.py CASE_DIRECTORY FINISHED_WORKSPACE
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

SKIPPED = shutil.ignore_patterns("__pycache__", ".git")
# Imports unittest before the workspace is importable, so the workspace cannot shadow it.
RUNNER = """import json, sys, unittest
print("STARTED", flush=True)
sys.path.insert(0, "/work")
suite = unittest.defaultTestLoader.discover("/work/tests", pattern=sys.argv[1], top_level_dir="/work")
result = unittest.TextTestRunner(stream=sys.stderr).run(suite)
failed = [test.id() for test, _ in result.failures + result.errors]
failed += [test.id() for test in result.unexpectedSuccesses]
print("RESULT " + json.dumps({"ran": result.testsRun - len(result.skipped), "failed": failed}))
"""
TIMEOUT = 60
INTERPRETER = "/usr/bin/python3"


def sandbox_interpreter():
    """The real path of the interpreter. /usr/bin/python3 may link into /etc/alternatives, which the sandbox lacks."""
    real = os.path.realpath(INTERPRETER)
    if not real.startswith("/usr/"):
        raise RuntimeError(f"{INTERPRETER} resolves to {real}, outside /usr, which is all the sandbox mounts")
    return real


def files_of(root):
    """Relative path to bytes, or to None for a symlink, ignoring caches and git."""
    found = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if {"__pycache__", ".git"} & set(relative.parts):
            continue
        if path.is_symlink():
            found[relative.as_posix()] = None
        elif path.is_file():
            found[relative.as_posix()] = path.read_bytes()
    return found


def run_tests(workspace, overlays, pattern="test*.py"):
    """Run the tests of a throwaway copy of workspace, with overlays copied over it, in a sandbox."""
    with tempfile.TemporaryDirectory(prefix="g-") as temporary:
        work, runner = Path(temporary) / "work", Path(temporary) / "runner.py"
        shutil.copytree(workspace, work, symlinks=True, ignore=SKIPPED)
        for overlay in overlays:
            shutil.copytree(overlay, work, dirs_exist_ok=True, ignore=SKIPPED)
        runner.write_text(RUNNER)
        interpreter = sandbox_interpreter()
        command = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
                   "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
                   "--symlink", "usr/bin", "/bin", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
                   "--bind", str(work), "/work", "--ro-bind", str(runner), "/runner.py", "--chdir", "/work",
                   "--setenv", "PATH", "/usr/bin", interpreter, "-B", "-P", "/runner.py", pattern]
        try:
            done = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            return {"ran": 0, "failed": ["timeout"]}
        if "STARTED" not in done.stdout.splitlines():  # the harness broke, not the model's code
            raise RuntimeError(f"the test sandbox did not start: {done.stderr[-500:]}")
        lines = [line for line in done.stdout.splitlines() if line.startswith("RESULT ")]
        if done.returncode != 0 or not lines:
            return {"ran": 0, "failed": [f"test run broke: {done.stderr[-500:]}"]}
        return json.loads(lines[-1][len("RESULT "):])


def grade(case, finished):
    """Return the list of problems; an empty list passes."""
    case, finished = Path(case).resolve(), Path(finished).resolve()
    config = json.loads((case / "grading/grading.json").read_text())
    before, after = files_of(case / "workspace"), files_of(finished)
    changed = sorted(name for name in set(before) | set(after) if before.get(name, b"") != after.get(name, b"")
                     or (name in before) != (name in after))
    if config["kind"] == "readonly":
        return [f"file changed: {name}" for name in changed]
    issues = [f"protected file changed: {name}" for name in config["protected"]
              if before.get(name) != after.get(name)]
    if None in after.values():
        return issues + ["workspace contains a symlink"]
    if config["kind"] == "code":
        result = run_tests(finished, [case / "grading/hidden"])
        if not result["ran"] and not result["failed"]:
            return issues + ["no tests ran"]
        return issues + [f"test failed: {name}" for name in result["failed"]]

    test_file = config["test_file"]
    if test_file not in after:
        return issues + [f"test file missing: {test_file}"]
    issues += [f"unexpected file change: {name}" for name in changed
               if name != test_file and name not in config["protected"]]
    if issues:
        return issues
    pattern = Path(test_file).name
    reference = run_tests(finished, [case / "grading/implementation"], pattern)
    if reference["failed"] or not reference["ran"]:
        return [f"fails the reference implementation: {reference['failed'] or 'no tests ran'}"]
    if not run_tests(finished, [], pattern)["failed"]:
        issues.append("passes on the scaffold")
    for mutant in sorted((case / "grading/mutants").iterdir()):
        if not run_tests(finished, [mutant], pattern)["failed"]:
            issues.append(f"mutant survived: {mutant.name}")
    return issues


def main():
    issues = grade(*sys.argv[1:3])
    print(json.dumps({"pass": not issues, "issues": issues}, indent=1))
    return 1 if issues else 0


if __name__ == "__main__":
    raise SystemExit(main())
