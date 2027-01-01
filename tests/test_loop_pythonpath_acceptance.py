"""The loop never imports a checkout's file that an empty or relative PYTHONPATH entry finds.

Each planted module records that it was imported. `python3 loop/...` run by hand imports `encodings`, `sitecustomize`
and `usercustomize` before any loop code, so those are planted only where the loop's own launcher or hook registration
starts Python.
"""

import json
import os
from pathlib import Path
import shlex
import shutil
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

from loop_sandbox import run  # noqa: E402
import test_loop_acceptance as acceptance  # noqa: E402

# Modules the entry points import themselves, and those the interpreter imports before any of their code.
LOOP_IMPORTS = ("json", "pathlib", "re", "shlex", "subprocess", "argparse", "tempfile", "tomllib")
STARTUP_IMPORTS = ("sitecustomize", "usercustomize", "encodings/__init__")
CHILD_ONLY = "child_only_module"
BASH = shutil.which("bash")
SHELLS = (["/bin/sh"], *(([BASH, "--posix"], [BASH]) if BASH else ()))
# label, PYTHONPATH with {abs} and {other} standing for absolute folders, the checkout's folder that the entry names
CASES = (
    ("leading empty entry", ":{abs}", ""),
    ("trailing empty entry", "{abs}:", ""),
    ("doubled colon", "{abs}::{other}", ""),
    ("dot entry", ".", ""),
    ("relative folder", "tools", "tools"),
)
# posix is built in, so this works however early the module is imported.
PLANTED = """\
import posix, sys
handle = posix.open({marker!r}, posix.O_WRONLY | posix.O_APPEND | posix.O_CREAT, 0o600)
posix.write(handle, ({name!r} + " " + repr(getattr(sys, "argv", None)) + "\\n").encode())
posix.close(handle)
"""


class PythonPathMixin:
    def absolute_folders(self, sandbox):
        folders = {name: sandbox.root / f"{name}-modules" for name in ("abs", "other")}
        for folder in folders.values():
            folder.mkdir(exist_ok=True)
        return {name: str(folder) for name, folder in folders.items()}

    def checkout(self, sandbox, folder, modules):
        """Make a working directory that holds the modules where the entry names them. Return it and the marker."""
        cwd = sandbox.root / "checkout"
        marker = sandbox.root / "planted-imports"
        for name in modules:
            path = cwd / folder / f"{name}.py"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(PLANTED.format(marker=str(marker), name=name), encoding="utf-8")
        return cwd, marker

    def imports(self, marker):
        return marker.read_text(encoding="utf-8").splitlines() if marker.exists() else []

    def seen(self, sandbox, result):
        return (result.returncode, result.stdout.replace(str(sandbox.root), "<root>"),
                result.stderr.replace(str(sandbox.root), "<root>"))


class StartedByTheLoopTests(PythonPathMixin, acceptance.InstallTestCase):
    """Entry points where the loop writes the command that starts Python."""

    def test_given_planted_modules_when_the_installed_launcher_runs_then_none_is_imported(self):
        repo, marketplace = self.create_installable_checkouts()
        self.assertSucceeded(self.install(repo, marketplace))
        clean = run([str(self.shim)], env=self.sandbox.env(), cwd=self.sandbox.root)
        self.assertSucceeded(clean)
        folders = self.absolute_folders(self.sandbox)

        for label, value, folder in CASES:
            for kind, modules in (("loop's imports", LOOP_IMPORTS), ("startup imports", STARTUP_IMPORTS)):
                with self.subTest(label, modules=kind):
                    cwd, marker = self.checkout(self.sandbox, folder, modules)
                    result = run([str(self.shim)], env=self.sandbox.env(PYTHONPATH=value.format(**folders)), cwd=cwd)
                    imported = self.imports(marker)
                    self.remove(cwd, marker)

                    self.assertEqual(imported, [], "a planted module was imported")
                    self.assertEqual(self.seen(self.sandbox, result), self.seen(self.sandbox, clean))

    def test_given_planted_modules_when_the_registered_session_start_hook_runs_then_none_is_imported(self):
        self.enable_loop()
        hooks = json.loads((acceptance.PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        command = hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        payload = json.dumps({"session_id": "s", "source": "startup", "cwd": str(self.sandbox.root / "checkout")})
        folders = self.absolute_folders(self.sandbox)

        def start(cwd, **env):
            path = os.pathsep.join([str(self.sandbox.bin), os.defpath])
            return run(["/bin/sh", "-c", command], stdin=payload, cwd=cwd,
                       env=self.sandbox.env(path=path, CLAUDE_PLUGIN_ROOT=str(acceptance.PLUGIN_ROOT), **env))

        clean = start(self.sandbox.root)
        self.assertSucceeded(clean)
        self.assertIn("systemMessage", clean.stdout)

        for label, value, folder in CASES:
            for kind, modules in (("loop's imports", LOOP_IMPORTS), ("startup imports", STARTUP_IMPORTS)):
                with self.subTest(label, modules=kind):
                    cwd, marker = self.checkout(self.sandbox, folder, modules)
                    result = start(cwd, PYTHONPATH=value.format(**folders))
                    imported = self.imports(marker)
                    self.remove(cwd, marker)

                    self.assertEqual(imported, [], "a planted module was imported")
                    self.assertEqual(self.seen(self.sandbox, result), self.seen(self.sandbox, clean))

    def remove(self, cwd, marker):
        shutil.rmtree(cwd)
        marker.unlink(missing_ok=True)


class RegisteredCommandTests(PythonPathMixin, acceptance.InstallTestCase):
    """The registered SessionStart command, run by sh from a copy of the plugin."""

    def setUp(self):
        super().setUp()
        self.enable_loop()
        self.plugin = self.sandbox.root / "an installed plugin"
        for part in ("hooks", "loop"):
            shutil.copytree(acceptance.PLUGIN_ROOT / part, self.plugin / part,
                            ignore=shutil.ignore_patterns("__pycache__"))

    def start(self, shell=("/bin/sh",), **env):
        hooks = json.loads((self.plugin / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        command = hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        cwd, marker = self.checkout(self.sandbox, "", ("sitecustomize",))
        payload = json.dumps({"session_id": "s", "source": "startup", "cwd": str(cwd)})
        path = os.pathsep.join([str(self.sandbox.bin), os.defpath])
        result = run([*shell, "-c", command], stdin=payload, cwd=cwd,
                     env=self.sandbox.env(path=path, CLAUDE_PLUGIN_ROOT=str(self.plugin), PYTHONPATH=".", **env))
        return result, self.imports(marker)

    def test_given_a_plugin_root_with_spaces_when_the_command_runs_then_the_hook_speaks_and_imports_nothing(self):
        result, imported = self.start()

        self.assertSucceeded(result)
        self.assertEqual(result.stderr, "")
        self.assertIn("systemMessage", result.stdout)
        self.assertEqual(imported, [])

    def test_given_no_cleaning_script_when_the_command_runs_then_it_fails_aloud_and_starts_no_python(self):
        # A hook that fails doesn't stop a session from starting; it must not look like success either.
        (self.plugin / "loop" / "pythonpath.sh").unlink()

        for shell in SHELLS:
            with self.subTest(shell=shell):
                result, imported = self.start(shell)

                self.assertNotEqual(result.returncode, 0)
                self.assertIn("pythonpath.sh", result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(imported, [], "Python started with the uncleaned PYTHONPATH")


# label, PYTHONPATH before (None: unset), PYTHONPATH after (None: unset)
SCRIPT_CASES = (
    ("mixed entries", "/z:rel:/a:.:tools:/m", "/z:/a:/m"),
    ("spaces", "rel dir:/with a space/lib:.:/b  two", "/with a space/lib:/b  two"),
    ("empty", "", None),
    ("only colons", ":::", None),
    ("leading colon", ":/a:/b", "/a:/b"),
    ("trailing colon", "/a:/b:", "/a:/b"),
    ("doubled colon", "/b::/a", "/b:/a"),
    ("dot", ".", None),
    ("relative only", "tools:./x:../y", None),
    ("unset", None, None),
    ("one absolute entry", "/only", "/only"),
)
PRINT_AFTER = '. "$1"; if [ -n "${PYTHONPATH+set}" ]; then printf "set:%s" "$PYTHONPATH"; else printf unset; fi'
RECORD_PYTHONPATH = 'import json, os\nprint(json.dumps(os.environ.get("PYTHONPATH")))\n'


class CleaningScriptTests(unittest.TestCase):
    def test_given_a_pythonpath_when_the_script_is_sourced_then_exactly_the_absolute_entries_stay_in_order(self):
        script = str(acceptance.PLUGIN_ROOT / "loop" / "pythonpath.sh")
        for shell in SHELLS:
            for label, before, after in SCRIPT_CASES:
                with self.subTest(label, shell=shell):
                    env = {"PATH": os.defpath} if before is None else {"PATH": os.defpath, "PYTHONPATH": before}

                    result = run([*shell, "-c", PRINT_AFTER, "sh", script], env=env, cwd="/")

                    self.assertEqual((result.returncode, result.stderr), (0, ""))
                    self.assertEqual(result.stdout, "unset" if after is None else f"set:{after}")


class WhatPythonIsGivenTests(PythonPathMixin, acceptance.InstallTestCase):
    """The launcher and the registered command, each starting a stand-in that records its PYTHONPATH."""

    def values(self):
        folders = self.absolute_folders(self.sandbox)
        spaced = str(self.sandbox.root / "with a space")
        return (
            (f".:{folders['other']}::tools:{spaced}:{folders['abs']}:",
             os.pathsep.join([folders["other"], spaced, folders["abs"]])),
            (folders["abs"], folders["abs"]),
            (":.:tools:", None),
            (None, None),
        )

    def stand_in(self, script):
        root = self.sandbox.root / "a stand in"
        shutil.copytree(acceptance.PLUGIN_ROOT / "loop", root / "loop", ignore=shutil.ignore_patterns("__pycache__"))
        (root / script).parent.mkdir(exist_ok=True)
        (root / script).write_text(RECORD_PYTHONPATH, encoding="utf-8")
        return root

    def assertGiven(self, start):
        for value, expected in self.values():
            with self.subTest(value=value):
                result = start({} if value is None else {"PYTHONPATH": value})

                self.assertSucceeded(result)
                self.assertEqual(json.loads(result.stdout), expected)

    def test_given_mixed_entries_when_the_installed_launcher_runs_then_improve_gets_the_absolute_ones(self):
        repo, marketplace = self.create_installable_checkouts()
        self.assertSucceeded(self.install(repo, marketplace))
        root = self.stand_in("loop/improve.py")
        (self.sandbox.state / "plugin_root").write_text(f"{root}\n", encoding="utf-8")

        self.assertGiven(lambda extra: run([str(self.shim)], env=self.sandbox.env(**extra), cwd=self.sandbox.root))

    def test_given_mixed_entries_when_the_registered_command_runs_then_the_hook_gets_the_absolute_ones(self):
        hooks = json.loads((acceptance.PLUGIN_ROOT / "hooks" / "hooks.json").read_text(encoding="utf-8"))
        command = hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        root = self.stand_in("hooks/hook_start.py")
        path = os.pathsep.join([str(self.sandbox.bin), os.defpath])

        self.assertGiven(lambda extra: run(
            ["/bin/sh", "-c", command], cwd=self.sandbox.root,
            env=self.sandbox.env(path=path, CLAUDE_PLUGIN_ROOT=str(root), **extra)))


class StartedByHandTests(PythonPathMixin, acceptance.InstallTestCase):
    """`python3 loop/improve.py` and `python3 loop/install.py`: only what they import themselves is the loop's."""

    def test_given_planted_modules_when_improve_is_started_directly_then_none_is_imported(self):
        self.enable_loop()
        clean = self.run_command(acceptance.IMPROVE)
        self.assertSucceeded(clean)
        folders = self.absolute_folders(self.sandbox)

        for label, value, folder in CASES:
            with self.subTest(label):
                cwd, marker = self.checkout(self.sandbox, folder, LOOP_IMPORTS)
                result = self.run_command(acceptance.IMPROVE, cwd=cwd,
                                          env=self.sandbox.env(PYTHONPATH=value.format(**folders)))
                imported = self.imports(marker)
                shutil.rmtree(cwd)
                marker.unlink(missing_ok=True)

                self.assertEqual(imported, [], "a planted module was imported")
                self.assertEqual(self.seen(self.sandbox, result), self.seen(self.sandbox, clean))

    def install_with(self, value=None, folder=""):
        """Install with the timer into a new world, from a checkout that holds planted modules when a value is given."""
        sandbox = self.new_sandbox()
        repo, marketplace = self.create_installable_checkouts(sandbox)
        cwd, marker = self.checkout(sandbox, folder, () if value is None else LOOP_IMPORTS)
        cwd.mkdir(exist_ok=True)
        extra = {} if value is None else {"PYTHONPATH": value.format(**self.absolute_folders(sandbox))}
        result = self.run_command(
            acceptance.INSTALL, ["--repos", str(repo), "--marketplace", str(marketplace), "--yes", "--timer"],
            sandbox=sandbox, env=sandbox.env(**extra), cwd=cwd)
        units = sandbox.home / ".config" / "systemd" / "user"
        texts = {path.name: path.read_text(encoding="utf-8").replace(str(sandbox.root), "<root>")
                 for path in sorted(units.glob("improvement-loop.*"))}
        return self.seen(sandbox, result), texts, self.imports(marker)

    def test_given_planted_modules_when_install_is_started_directly_then_none_is_imported_and_units_match(self):
        clean, clean_units, _ = self.install_with()
        self.assertEqual(clean[0], 0, clean)
        if sys.platform != "darwin":
            self.assertTrue(clean_units, "the clean install wrote no unit")

        for label, value, folder in CASES:
            with self.subTest(label):
                result, units, imported = self.install_with(value, folder)

                self.assertEqual(imported, [], "a planted module was imported")
                self.assertEqual(result, clean)
                self.assertEqual(units, clean_units)


# Stands in for systemctl: a Python program the loop starts, which records the PYTHONPATH it was given.
CHILD = f"""\
import json, os, sys
try:
    import {CHILD_ONLY}
except ImportError:
    pass
with open(sys.argv[1], "a", encoding="utf-8") as log:
    log.write(json.dumps(os.environ.get("PYTHONPATH")) + "\\n")
print("inactive")
"""


@unittest.skipIf(sys.platform == "darwin", "the timer is Linux only")
class ProgramsTheLoopStartsTests(PythonPathMixin, acceptance.LoopCommandTestCase):
    def timer_off(self, value, folder="", modules=()):
        """Run `improve timer off` from a checkout, with CHILD as systemctl. Return what the child was given."""
        sandbox = self.new_sandbox()
        self.enable_loop(sandbox)
        unit = sandbox.home / ".config" / "systemd" / "user" / "improvement-loop.service"
        unit.parent.mkdir(parents=True)
        unit.write_text("[Service]\n", encoding="utf-8")
        cwd, marker = self.checkout(sandbox, folder, modules)
        cwd.mkdir(exist_ok=True)
        child, log = sandbox.root / "child.py", sandbox.root / "child-pythonpaths"
        child.write_text(CHILD, encoding="utf-8")
        env = sandbox.env(IMPROVEMENT_LOOP_SYSTEMCTL=shlex.join([sys.executable, str(child), str(log)]))
        folders = self.absolute_folders(sandbox)
        if value is not None:
            env["PYTHONPATH"] = value.format(**folders)
        result = self.run_command(acceptance.IMPROVE, ["timer", "off"], sandbox=sandbox, env=env, cwd=cwd)
        self.assertSucceeded(result)
        given = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(given, "the loop started no child")
        return folders, given, self.imports(marker)

    def test_given_a_relative_entry_when_the_loop_starts_a_python_program_then_it_imports_no_planted_module(self):
        for label, value, folder in CASES:
            with self.subTest(label):
                _folders, _given, imported = self.timer_off(value, folder, (CHILD_ONLY,))

                self.assertEqual(imported, [], "the child imported a planted module")

    def test_given_absolute_entries_when_the_loop_starts_a_program_then_they_are_still_there_in_order(self):
        for label, value in (("absolute only", "{abs}:{other}"), ("beside an empty entry", ":{abs}::{other}:"),
                             ("beside relative entries", ".:{abs}:tools:{other}")):
            with self.subTest(label):
                folders, given, _imported = self.timer_off(value)

                self.assertEqual(set(given), {os.pathsep.join([folders["abs"], folders["other"]])})

    def test_given_no_pythonpath_when_the_loop_starts_a_program_then_it_is_still_unset(self):
        _folders, given, _imported = self.timer_off(None)

        self.assertEqual(set(given), {None})


if __name__ == "__main__":
    unittest.main()
