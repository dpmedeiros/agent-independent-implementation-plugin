"""Acceptance tests for folders the loop tracks without git (part C of Release 4.3): adding and removing them, what is
read of them, their stores, the sessions they qualify and the paths a fix may change.

They run loop/improve.py and loop/install.py as subprocesses. The requirements are the rules K2 to K5, K10 to K12, K30,
K33, K35 and K36 and the rows R4-A40, R4-A41, R4-A50, R4-A53, R4-A54, R4-A56 and R4-A66 in
docs/design/improvement-loop-release-4.md, and what other rows there say "from part C". `improve apply` and
`improve show --patch` have tests/test_loop_apply_acceptance.py, and suggestions
tests/test_loop_suggestions_acceptance.py.

Most cases start from a store that folder_fixtures.py builds, so only those about reviews run one.
"""

from datetime import timedelta
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tomllib
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import folder_fixtures as folders  # noqa: E402
import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import (  # noqa: E402
    PLUGIN_ROOT, REAL_GIT, SUPPORT, fsmonitor_settings, install_stub_git, read_json_lines,
)
from session_fixtures import set_mtime  # noqa: E402
from terminal import WaitingCommand, run_on_terminal  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    IMPROVE, INSTALL, item_document, loop_branch, private_terms, record_claude_directory, write_state,
)
from test_loop_items_acceptance import (  # noqa: E402
    S1, S2, S3, ReviewTestCase, brief, commit, finding,
)
from test_loop_sessions_acceptance import (  # noqa: E402
    NO_COMMITS, NOT_CONFIGURED, WOULD_REVIEW, SessionsTestCase, commit_counts,
)

KILLED_STEP = SUPPORT / "killed_step"
NOTES = "field-notes"
BASE_FILES = {
    "notes.md": "# Notes\n\nFirst line.\nSecond line.\n", "docs/guide.md": "Read the notes first.\n",
    "docs/old.md": "An old page.\n", "tools/run.sh": (0o755, "#!/bin/sh\necho run\n"), "keep.txt": "Kept.\n",
}
SKILL = fixtures.SKILL_FRONTMATTER + "Prefer the longer form.\n"
NOTES_FIX = {"notes.md": "# Notes\n\nFirst line.\nOne better line.\n"}
CONSENT = (
    "The loop may change {path}, {kind} folder. Each review's model may read any file in it. The loop also copies its "
    "files into a store of its own, leaving out links, files over 1 MiB and the credentials it recognizes, keeps fixes "
    "there and changes the folder only when you run improve apply."
)
GIT_CONSENT = ("Files git ignores aren't copied. The loop never commits there; commit what improve apply writes "
               "yourself.")
SHARED = "{path} and the configured {other} share files"
LOOP_DATA = "{path} holds the loop's data or Claude's sessions"
CLAUDES_OWN = "Claude Code keeps {path}; in {claude}, only skills, agents and commands can be added"
UNUSABLE_NAME = "{path}: the folder name can't be used in git refs; rename the folder"
NOT_A_FOLDER = "{path} isn't a folder"
INSIDE = "{path} is inside the repository {top}; add that instead"
UNAPPLIED = ("{count} fixes for {name} haven't been applied and are deleted with its store; save one first with "
             "improve show <id> --patch.")
PARTLY_APPLIED = ("#1 is only partly applied; finish it with improve apply 1 or restore the folder with "
                  "improve apply 1 --undo first.")
FIX_CONSENT = ("This starts a model run that prepares a fix for #1 in a copy of {name}. Nothing in the folder changes "
               "until you run improve apply.")
LOOP_REFS = "refs/improvement-loop"
READY = ("waiting", "ready-to-apply")
UNSAFE = ("blocked", "unsafe-file")
UNSAFE_TEXT = "changes a path apply won't write"
MOST_STEPS = 40


def joined(text):
    """The text with every run of white space as one space, since the design fixes its words but not where they wrap."""
    return " ".join(text.split())


def credential_line():
    """A line the privacy scan calls a credential, assembled here so that this file holds none."""
    return "".join(["api", "_key", ": "]) + "0a1b2c3d" * 3 + "\n"


class FolderTestCase(ReviewTestCase):
    """One configured folder without git, `field-notes`, which the base cases know as `self.repo`."""

    def build_world(self, sandbox, entries=None, extra_files=None, version=None):
        folder = sandbox.root / "work" / NOTES
        folders.write_folder(folder, BASE_FILES)
        self.sandbox = sandbox
        self.configure(folder)
        record_claude_directory(sandbox)
        return folder, None

    def configure(self, *tracked, repos=(), **settings):
        """Configure these folders and then these git repos, as the loop writes them."""
        paths = [*tracked, *repos]
        lines = ['installed_at = "2026-01-01T00:00:00+00:00"', f"repos = {json.dumps([str(path) for path in paths])}"]
        lines += [f"{name} = {json.dumps(value)}" for name, value in settings.items()]
        for path in paths:
            lines += ["", f"[repo.{json.dumps(str(path))}]", f"key = {json.dumps(path.name)}", 'ship = "prepare"']
            lines += ["folder = true"] if path in tracked else []
        self.sandbox.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        (self.sandbox.state / "config.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def config_bytes(self):
        return self.state_file("config.toml").read_bytes()

    def config(self):
        return tomllib.loads(self.config_bytes().decode("utf-8"))

    def table_of(self, path):
        return self.config().get("repo", {}).get(str(path), {})

    def new_folder(self, name, files=None, parent="work"):
        folder = self.sandbox.root / parent / name
        folder.mkdir(parents=True, exist_ok=True)
        folders.write_folder(folder, {"notes.txt": "Notes.\n"} if files is None else files)
        return folder

    def git(self, folder, *arguments, **env):
        return fixtures.git(self.sandbox, folder, *arguments, extra_env=env)

    def without_origin(self, name="tools", files=None, parent="work"):
        """A git repository with one commit of these files and no origin."""
        folder = self.new_folder(name, files, parent)
        self.git(folder, "init", "-q", "-b", "main")
        fixtures.commit_all(self.sandbox, folder, "Start")
        return folder

    # The store and prepared fixes

    def store(self, name=NOTES):
        return folders.store_path(self.sandbox, name)

    def store_refs(self, name=NOTES, prefix="refs/"):
        return folders.store_refs(self.sandbox, self.store(name), prefix)

    def snapshot(self, name=NOTES):
        return self.store_refs(name).get(folders.SNAPSHOT)

    def take_snapshot(self, files=None, name=NOTES):
        """Commit these files, or the folder's first ones, to its store as a review does (K11)."""
        store = self.store(name)
        if not store.exists():
            folders.create_store(self.sandbox, name)
        return folders.commit_to_store(self.sandbox, store, folders.SNAPSHOT, BASE_FILES if files is None else files)

    def prepare(self, changes, number=1, name=NOTES, files=None, **fields):
        """Leave a fix that makes these changes as a fix run does, and its item. Return the fix's commit."""
        if not self.store(name).exists():
            self.take_snapshot(files, name)
        branch = loop_branch(name, number)
        head = folders.commit_to_store(self.sandbox, self.store(name), fixtures.quarantine_ref(name, branch), changes,
                                       self.snapshot(name))
        self.add_fix_item(number, branch, head, name, **fields)
        return head

    def add_fix_item(self, number, branch, head, name=NOTES, state="waiting", reason="ready-to-apply", **fields):
        change = {"branch": branch, "head": head, "head_date": None, "check": None, "shown": None, "tests": None,
                  "gate": None}
        self.add_items(item_document(number, state, **{"reason": reason, "repo": name, "source": "notes.md",
                                                       "change": change, **fields}))

    def add_items(self, *items):
        path = self.sandbox.state / "state.json"
        known = list(json.loads(path.read_text(encoding="utf-8"))["items"].values()) if path.exists() else []
        write_state(self.sandbox, *known, *items)

    # Commands

    @staticmethod
    def improve_command(*arguments):
        return [sys.executable, str(PLUGIN_ROOT / IMPROVE), *map(str, arguments)]

    def on_terminal(self, *arguments, typed="y\n", stdout_is_terminal=True, cwd=None, command=None, **env):
        """Run improve as a person at a terminal who types this."""
        result = run_on_terminal(command or self.improve_command(*arguments), self.sandbox.env(**env),
                                 cwd or self.sandbox.root, typed, stdout_is_terminal)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def start_and_wait(self, *arguments, **env):
        """Start a command and return it once it waits at its question."""
        command = WaitingCommand(self.improve_command(*arguments), self.sandbox.env(**env), self.sandbox.root)
        self.addCleanup(command.close)
        if not command.wait_for("[y/N]"):
            ended = command.finish(timeout=5)
            self.fail(f"it didn't ask: {ended.stdout}{ended.stderr}")
        return command

    def assertExit(self, result, code):
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stdout + result.stderr)

    def assertNotAsked(self, result):
        self.assertNotIn("[y/N]", result.stdout)

    def install(self, *paths, extra=("--yes",)):
        return self.run_command(INSTALL, ["--repos", *map(str, paths), *extra])

    def killed_at(self, step):
        """The environment in which a run kills itself just before the step, such as `write:1`."""
        script = self.sandbox.root / "kill.py"
        script.write_text("import os, signal\nos.kill(os.getpid(), signal.SIGKILL)\n", encoding="utf-8")
        return self.step_environment(STUB_STEP_SCRIPT=script, STUB_STEP_AT=step)

    def step_environment(self, folder=None, **variables):
        """The environment in which killed_step counts what changes this folder, the refs, the backups and the state."""
        log = self.sandbox.root / "steps.log"
        log.unlink(missing_ok=True)
        return {"PYTHONPATH": str(KILLED_STEP), "STUB_STEP_LOG": str(log), "STUB_STEP_FOLDER": str(folder or self.repo),
                "STUB_STEP_BACKUPS": str(self.sandbox.state / "backups"),
                **{name: str(value) for name, value in variables.items()}}

    def steps(self):
        log = self.sandbox.root / "steps.log"
        return log.read_text(encoding="utf-8").split() if log.exists() else []

    def clean_review(self, session, cwd=None, **env):
        return self.review(session, {"verdict": "clean"}, cwd=cwd, **env)

    def last_run(self):
        return self.sandbox.claude_runs()[-1]

    def clone_files(self, name=NOTES):
        """The top files of the latest run's clone of a folder, and its refs."""
        clones = {Path(path).name: clone for path, clone in self.last_run()["clones"].items()}
        self.assertIn(name, clones)
        return clones[name]


class ReadingTests(FolderTestCase):
    """R4-A40: what is never copied, stored, shown or changed (K10)."""

    NAMES = (".env", ".ENV", ".env.local", "server.PEM", "site.key", "a.p12", "b.pfx", "id_rsa", "ID_ED25519",
             "id_ecdsa.pub", ".netrc", ".npmrc", ".pypirc", ".git-credentials", "credentials", "Credentials.json")

    def add_what_is_left_out(self):
        """Put every kind of file K10 doesn't take in the folder, each with a marker. Return how many are left out."""
        for number, name in enumerate(self.NAMES):
            folders.write_folder(self.repo, {f"secrets/{number}/{name}": f"MARKER{number}\n"})
        folders.write_folder(self.repo, {
            "settings.yml": "MARKERHELD\n" + credential_line(),
            "large.txt": b"MARKERLARGE\n" + b"x" * folders.MIB,
            "nested/.git/config": "MARKERGIT\n", "sub/.GIT/hooks/x": "MARKERGIT\n", "gitfile/.git": "MARKERGIT\n",
            f"docs/{folders.TEMPORARY}": "MARKERTEMPORARY\n"})
        outside = self.new_folder("outside", {"private.txt": "MARKERLINKED\n"}, "elsewhere")
        (self.repo / "link.txt").symlink_to(outside / "private.txt")
        (self.repo / "linked").symlink_to(outside)
        os.mkfifo(self.repo / "pipe")
        return len(self.NAMES) + 2

    def markers_in(self, folder):
        return [str(path) for path in Path(folder).rglob("*") if path.is_file() and b"MARKER" in path.read_bytes()]

    def test_given_files_the_loop_leaves_out_when_a_fix_is_made_and_applied_then_nothing_holds_them(self):
        # Given a folder that also has a file of exactly 1 MiB, which is taken.
        left_out = self.add_what_is_left_out()
        limit = b"y" * folders.MIB
        folders.write_folder(self.repo, {"limit.txt": limit})
        before = folders.entries_of(self.repo)
        self.seed(NOTES)

        # When a fix is prepared, and its clone read while the agent has it
        branch = loop_branch(NOTES)
        running, release = self.start_gated_fix(1, branch, NOTES_FIX)
        clone = Path(self.last_run()["input"]["repos"][0])
        in_clone = folders.entries_of(clone)
        marked = self.markers_in(clone)
        release()
        fixed = self.finish_fix(1, running)
        shown = [self.improve(*arguments) for arguments in (("show", "1"), ("show", "1", "--patch"), (), ("--json",))]
        applied = self.on_terminal("apply", "1")

        # Then
        self.assertEqual(marked, [])
        self.assertEqual(set(in_clone), {*BASE_FILES, "limit.txt"})
        self.assertEqual(in_clone["limit.txt"][1], limit)
        self.assertExit(applied, 0)
        self.assertNotIn(b"MARKER", folders.all_bytes(self.sandbox, self.store()))
        self.assertEqual(self.markers_in(self.sandbox.state), [])
        for result in (fixed, *shown, applied):
            self.assertNotIn("MARKER", result.stdout + result.stderr)

        # And the files themselves are as they were, and the log says only how many there were.
        after = folders.entries_of(self.repo)
        self.assertEqual({**before, "notes.md": after["notes.md"]}, after)
        log = self.worker_log()
        self.assertRegex(log, rf"\b{left_out}\b")
        for name in (*self.NAMES[:4], "settings.yml", "large.txt"):
            self.assertNotIn(name, log)

    def assertUnreadable(self, *said):
        """A run leaves the folder out, says why in the log, and changes nothing in its store."""
        other = self.new_folder("other-notes")
        self.configure(self.repo, other)
        refs = self.store_refs()
        log = len(self.worker_log())
        self.clean_review(S1, cwd=other)
        self.assertEqual(self.last_run()["input"]["user_repos"], [str(other)])
        self.assertEqual(self.store_refs(), refs)
        logged = self.worker_log()[log:]
        self.assertIn(NOTES, logged)
        for text in said:
            self.assertRegex(logged, text)

    def test_given_1000_files_when_reviewed_then_all_are_taken_and_one_more_makes_the_folder_unreadable(self):
        # Given exactly as many files as the reader takes, besides one it leaves out.
        many = {f"many/{number}.txt": "" for number in range(1000 - len(BASE_FILES))}
        folders.write_folder(self.repo, {**many, ".env": "A=1\n"})
        self.take_snapshot()

        # When / Then
        self.clean_review(S2)
        self.assertEqual(len(folders.tree_files(self.sandbox, self.store(), self.snapshot() + ":docs")), 2)
        listed = folders.store_git(self.sandbox, self.store(), "ls-tree", "-r", "--name-only", self.snapshot())
        self.assertEqual(len(listed.splitlines()), 1000)

        # And with one more
        folders.write_folder(self.repo, {"one-more.txt": ""})
        self.assertUnreadable(r"1,?000")

    def test_given_16_mib_when_reviewed_then_all_is_taken_and_one_more_byte_makes_the_folder_unreadable(self):
        # Given 16 MiB in all.
        size = sum(len(data) for _, data in folders.as_entries(BASE_FILES).values())
        large = {f"large/{number}.txt": b"z" * folders.MIB for number in range(15)}
        folders.write_folder(self.repo, {**large, "large/rest.txt": b"z" * (folders.MIB - size)})
        self.take_snapshot()

        # When / Then
        self.clean_review(S2)
        self.assertEqual(set(folders.tree_files(self.sandbox, self.store(), self.snapshot() + ":large")),
                         {"rest.txt", *(f"{number}.txt" for number in range(15))})

        # And with one more byte
        folders.write_folder(self.repo, {"one-more.txt": "1"})
        self.assertUnreadable(r"16")

    @unittest.skipIf(os.geteuid() == 0, "root can read every file")
    def test_given_an_entry_that_cannot_be_read_when_reviewed_then_the_folder_is_unreadable_for_that_run(self):
        for name in ("keep.txt", "docs"):
            with self.subTest(entry=name):
                # Given
                self.setUp()
                self.take_snapshot()
                path = self.repo / name
                mode = path.stat().st_mode
                path.chmod(0)
                self.addCleanup(lambda path=path, mode=mode: path.exists() and path.chmod(mode))

                # When / Then
                self.assertUnreadable()

                # And the next run reads it again.
                path.chmod(mode)
                self.clean_review(S2)
                self.assertIn(str(self.repo), self.last_run()["input"]["user_repos"])


class FolderReviewTests(FolderTestCase):
    """R4-A41, and what R4-A59, R4-A60 and R4-A62 say of a folder: reviews and fix runs (K11, K12, K38 to K42)."""

    def test_given_a_problem_in_a_folder_when_reviewed_and_fixed_then_the_fix_waits_in_the_store(self):
        # Given a review that finds the problem in a clone of the folder's snapshot.
        before = folders.entries_of(self.repo)
        self.review(S1, self.noted(finding(target=str(self.repo), source="notes.md", brief=brief())))
        given, clone = self.last_run()["input"], self.clone_files()
        snapshot = self.snapshot()
        self.assertEqual((given["user_repos"], given["folders"], given["kinds"]),
                         ([str(self.repo)], [str(self.repo)], ["ordinary"]))
        self.assertEqual(clone["refs"]["refs/remotes/origin/main"], snapshot)
        self.assertEqual(clone["files"], {"notes.md": BASE_FILES["notes.md"], "keep.txt": BASE_FILES["keep.txt"]})
        self.assertItem(self.item(1), state="open", repo=NOTES, change=None)
        self.assertEqual(self.item(1)["brief"]["base"], snapshot)

        # When a file outside the allowed kinds changes too.
        branch = loop_branch(NOTES)
        fixed = self.prepare_fix(1, branch, {**NOTES_FIX, "tools/extra.py": "print('x')\n"})

        # Then
        self.assertIn(FIX_CONSENT.format(name=NOTES), joined(fixed.stdout))
        self.assertNotIn("improve ship", fixed.stdout)
        self.assertState(1, *READY)
        head = self.committed(branch)
        self.assertEqual(self.item(1)["change"]["head"], head)
        self.assertEqual(self.store_refs(prefix=LOOP_REFS), {fixtures.quarantine_ref(NOTES, branch): head})
        self.assertIn("ready: run improve apply 1", self.listing_line())
        self.assertRegex(self.item(1)["detail"], r"changes files you merge yourself: \S")
        self.assertIn(self.item(1)["detail"], "\n".join(self.shown()))
        self.assertEqual(folders.entries_of(self.repo), before)

        # And ship leaves it.
        kept, calls = self.item(1), self.sandbox.sandbox_calls()
        shipped = self.improve("ship")
        self.assertExit(shipped, 0)
        self.assertEqual((self.item(1), folders.entries_of(self.repo)), (kept, before))
        self.assertEqual(self.sandbox.gh_calls(), [])
        ran = [call["command"] for call in self.sandbox.sandbox_calls()[len(calls):]]
        self.assertEqual([command for command in ran if "unittest" in command], [], "ship ran a folder's tests")

    def test_given_a_repo_and_a_folder_when_reviewed_then_the_input_names_only_the_folder_as_one(self):
        # Given
        repo = fixtures.create_plugin_repo(self.sandbox, "widget-plugin")
        skill = self.new_folder("one-skill", {"SKILL.md": SKILL})
        self.configure(self.repo, skill, repos=[repo])

        # When
        self.clean_review(S1)

        # Then
        given = self.input_of(S1)
        self.assertEqual(given["user_repos"], [str(self.repo), str(skill), str(repo)])
        self.assertEqual(given["kinds"], ["ordinary", "skill", "plugin"])
        self.assertEqual(given["folders"], [str(self.repo), str(skill)])

    def test_given_a_repo_only_when_reviewed_then_no_folder_is_named_and_no_store_is_made(self):
        # Given
        self.configure(repos=[fixtures.create_plugin_repo(self.sandbox, "widget-plugin")])

        # When
        self.clean_review(S1, cwd=self.sandbox.root / "work" / "widget-plugin")

        # Then
        self.assertEqual(self.input_of(S1)["folders"], [])
        self.assertFalse(self.store("widget-plugin").exists())

    def messages(self):
        return self.status()["warnings"]["messages"]

    def test_given_git_init_in_the_folder_when_loaded_and_reviewed_then_it_is_still_a_folder(self):
        for when in ("before its first review", "after it"):
            with self.subTest(git_init=when):
                # Given
                self.setUp()
                if when == "after it":
                    self.clean_review(S1)
                self.git(self.repo, "init", "-q", "-b", "main")
                self.git(self.repo, "remote", "add", "origin", fixtures.ssh_url(NOTES))

                # When / Then
                self.assertEqual(self.messages(), [])
                self.assertEqual(self.improve("repos").stdout, f"{NOTES}  ordinary folder  {self.repo}\n")
                self.clean_review(S2)
                self.assertEqual(self.clone_files()["refs"]["refs/remotes/origin/main"], self.snapshot())
                self.assertEqual(self.input_of(S2)["folders"], [str(self.repo)])
                self.assertEqual(self.messages(), [])
                self.assertEqual(self.git(self.repo, "for-each-ref"), "")

    def test_given_a_folder_that_cannot_be_copied_when_a_fix_is_asked_for_then_no_run_starts(self):
        # Given
        self.seed(NOTES)
        folders.write_folder(self.repo, {f"many/{number}": "" for number in range(1001)})
        items = self.items()

        # When
        result = self.on_terminal("fix", "1", IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command())

        # Then
        self.assertExit(result, 1)
        self.assertRegex(result.stdout + result.stderr, rf"no fix run: {NOTES} couldn't be copied: .*1,?000")
        self.assertEqual((self.sandbox.claude_runs(), self.items()), ([], items))
        self.assertEqual(read_json_lines(self.sandbox.state / "starts.jsonl"), [])

    def test_given_a_fix_with_each_kind_of_problem_when_listed_then_it_is_blocked_as_a_repos_fix_is(self):
        # Given
        text = private_terms()["jira key"]
        self.prepare({"notes.md": f"{text}\n"}, 1)
        self.prepare({"Jenkinsfile": "pipeline {}\n"}, 2)
        self.prepare({"keep.txt": "Kept, better.\n"}, 3)

        # When
        listed = self.listed()

        # Then
        self.assertEqual({number: (item["state"], item["reason"]) for number, item in listed.items()},
                         {1: ("blocked", "privacy"), 2: ("blocked", "ci-config"), 3: READY})

    def test_given_a_plugin_folder_with_a_bumped_version_when_applied_then_only_apply_names_its_manifests(self):
        # Given
        files = {**fixtures.manifests("tool", "1.0.0"), "SKILL.md": SKILL}
        plugin = self.new_folder("tool", files)
        self.configure(self.repo, plugin)
        self.prepare({**fixtures.manifests("tool", "1.0.1"), "SKILL.md": SKILL + "More.\n"}, name="tool", files=files)
        self.assertEqual([(item["state"], item["reason"]) for item in self.listed().values()], [READY])

        # When
        result = self.on_terminal("apply", "1")

        # Then
        self.assertExit(result, 0)
        for path in ("plugin.json", ".claude-plugin/plugin.json", "SKILL.md"):
            self.assertIn(path, result.stdout.partition("[y/N]")[0])
        self.assertEqual(json.loads((plugin / "plugin.json").read_text(encoding="utf-8"))["version"], "1.0.1")


class AddTests(FolderTestCase):
    """R4-A54: which folders can be added, as what, and how they are removed (K2 to K5, K10, K35)."""

    def add(self, path, typed="y\n", **env):
        return self.on_terminal("repos", "add", path, typed=typed, **env)

    def listed_repos(self):
        result = self.improve("repos")
        self.assertSucceeded(result)
        return result.stdout.splitlines()

    def assertEmptyStore(self, name):
        self.assertTrue(self.store(name).is_dir(), "no store was made")
        self.assertEqual(self.store_refs(name), {})
        self.assertEqual(folders.store_git(self.sandbox, self.store(name), "config", "gc.auto").strip(), b"0")

    def assertAddedAsAFolder(self, path, result, kind, git=False):
        self.assertExit(result, 0)
        shown = joined(result.stdout)
        text = CONSENT.format(path=path, kind=kind) + (f" {GIT_CONSENT}" if git else "")
        self.assertIn(f"{text} Add {path.name}? [y/N]", shown)
        self.assertNotIn("improve ship", shown)
        self.assertItem(self.table_of(path), folder=True, key=path.name)
        self.assertIn(str(path), self.config()["repos"])
        self.assertEmptyStore(path.name)

    def test_given_folders_of_each_kind_when_added_then_each_has_its_text_and_is_listed_by_its_kind(self):
        # Given
        cases = {"plain": ({"notes.txt": "Notes.\n"}, "ordinary", "an ordinary"),
                 "one-skill": ({"SKILL.md": SKILL}, "skill", "a skill"),
                 "tool": ({**fixtures.manifests("tool", "1.0.0"), "SKILL.md": SKILL}, "plugin", "a plugin")}
        lines = [f"{NOTES}  ordinary folder  {self.repo}"]
        before = folders.entries_of(self.sandbox.root / "work")
        for name, (files, kind, article) in cases.items():
            with self.subTest(folder=name):
                folder = self.new_folder(name, files)
                before.update({f"{name}/{path}": entry for path, entry in folders.entries_of(folder).items()})

                # When
                result = self.add(folder)

                # Then
                self.assertAddedAsAFolder(folder, result, article)
                lines.append(f"{name}  {kind} folder  {folder}")
                self.assertEqual(self.listed_repos(), lines)
        self.assertEqual(folders.entries_of(self.sandbox.root / "work"), before)
        self.assertEqual(self.status()["warnings"]["messages"], [])

    def test_given_a_no_or_no_terminal_when_adding_a_folder_then_nothing_changes(self):
        # Given
        folder, before = self.new_folder("plain"), self.config_bytes()
        cases = {"no": (self.add(folder, typed="n\n"), 1), "empty": (self.add(folder, typed="\n"), 1),
                 "agent session": (self.add(folder, CLAUDECODE="1"), 2),
                 "output on a pipe": (self.on_terminal("repos", "add", folder, stdout_is_terminal=False), 2)}
        for label, (result, code) in cases.items():
            with self.subTest(label):
                self.assertExit(result, code)
                if code == 1:
                    self.assertIn(CONSENT.format(path=folder, kind="an ordinary"), joined(result.stdout))
        self.assertEqual(self.config_bytes(), before)
        self.assertFalse(self.store("plain").exists())

    def test_given_an_identity_with_private_text_when_a_folder_is_added_then_it_is_no_reason_to_refuse(self):
        # Given a repository whose commits would publish it, which nothing pushes.
        folder = self.without_origin()
        self.git(folder, "config", "user.email", "dev@" + "".join(["ve", "eva"]) + "-corp.example")

        # When / Then
        self.assertAddedAsAFolder(folder, self.add(folder), "an ordinary", git=True)

    # Git repositories without an origin

    def make_repositories(self):
        """A repository with one commit, one with none and a linked worktree, each with no origin."""
        tools = self.without_origin()
        bare_start = self.new_folder("fresh")
        self.git(bare_start, "init", "-q", "-b", "main")
        linked = self.sandbox.root / "work" / "linked-tools"
        self.git(tools, "worktree", "add", "-q", "-b", "side", str(linked))
        return tools, bare_start, linked

    def test_given_repositories_without_an_origin_when_added_and_reviewed_then_each_is_a_folder_of_its_files(self):
        self.configure()
        repositories = self.make_repositories()
        for session, folder in zip((S1, S2, S3), repositories):
            with self.subTest(repository=folder.name):
                # Given changes git doesn't have yet, and files it ignores by each of its own rules.
                (self.sandbox.home / "ignored").write_text("*.global\n", encoding="utf-8")
                self.git(folder, "config", "core.excludesFile", str(self.sandbox.home / "ignored"))
                exclude = Path(self.git(folder, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude"))
                exclude.parent.mkdir(exist_ok=True)
                exclude.write_text("*.excluded\n", encoding="utf-8")
                taken = {"notes.txt": "Changed since.\n", ".gitignore": "*.log\nbuild/\n",
                         "new/a b\u00e9.txt": "New.\n"}
                folders.write_folder(folder, {**taken, "a.log": "MARKER\n", "build/x": "MARKER\n",
                                              "a.global": "MARKER\n", "a.excluded": "MARKER\n"})
                git_files = folders.entries_of(folder, git=True)

                # When
                self.assertAddedAsAFolder(folder, self.add(folder), "an ordinary", git=True)
                self.clean_review(session, cwd=folder)

                # Then
                self.assertEqual(folders.tree_files(self.sandbox, self.store(folder.name), self.snapshot(folder.name)),
                                 folders.as_entries(taken))
                self.assertNotIn(b"MARKER", folders.all_bytes(self.sandbox, self.store(folder.name)))
                self.assertEqual(folders.entries_of(folder, git=True), git_files, "git's own files changed")

    def test_given_tracked_files_in_odd_states_when_reviewed_then_the_working_tree_decides_what_is_taken(self):
        # Given a tracked file that is ignored too, one that was deleted, a nested repository and a conflict.
        folder = self.without_origin("tools", {"kept.log": "Tracked.\n", "gone.txt": "Gone.\n", "both.txt": "One\n"})
        self.git(folder, "switch", "-q", "-c", "side")
        folders.write_folder(folder, {"both.txt": "Side\n"})
        fixtures.commit_all(self.sandbox, folder, "Side")
        self.git(folder, "switch", "-q", "main")
        folders.write_folder(folder, {"both.txt": "Main\n"})
        fixtures.commit_all(self.sandbox, folder, "Main")
        merged = subprocess.run([REAL_GIT, "-C", str(folder), "merge", "-q", "side"], env=self.sandbox.env(),
                                capture_output=True, check=False)
        self.assertNotEqual(merged.returncode, 0, "the merge has no conflict")
        folders.write_folder(folder, {".gitignore": "*.log\n", "gone.txt": None})
        nested = self.new_folder("tools/nested", {"inner.txt": "MARKER\n"})
        self.git(nested, "init", "-q")
        self.git(folder, "status", "--porcelain")
        conflicted = (folder / "both.txt").read_text(encoding="utf-8")
        self.assertIn("<<<<<<<", conflicted)
        self.configure(folder)

        # When
        self.clean_review(S1, cwd=folder)

        # Then
        taken = folders.tree_files(self.sandbox, self.store("tools"), self.snapshot("tools"))
        self.assertEqual(taken, folders.as_entries({".gitignore": "*.log\n", "kept.log": "Tracked.\n",
                                                    "both.txt": conflicted}))

    def test_given_git_cannot_list_the_files_when_reviewed_then_the_folder_is_left_out_of_that_run_only(self):
        # Given
        folder = self.without_origin()
        self.configure(self.repo, folder)
        log = install_stub_git(self.sandbox.bin, self.sandbox.root, {"words": ["ls-files"], "fail": "fatal: no index"})

        # When
        self.clean_review(S1)

        # Then git was asked as K10 says, and no other way of reading stood in for it.
        asked = [call["argv"] for call in read_json_lines(log) if "ls-files" in call["argv"]]
        self.assertTrue(asked, "git wasn't asked for the files")
        for argv in asked:
            self.assertEqual(argv[argv.index("ls-files") + 1:], ["-z", "-co", "--exclude-standard", "--deduplicate"])
            self.assertIn("core.hooksPath=/dev/null", argv)
            self.assertEqual(fsmonitor_settings(argv), [""])
        self.assertEqual(self.input_of(S1)["user_repos"], [str(self.repo)])

        # And the next run reads it.
        self.sandbox.install_tools(("git",))
        self.clean_review(S2)
        self.assertEqual(self.input_of(S2)["user_repos"], [str(self.repo), str(folder)])

    # A folder stays a folder, and a git repo a git repo

    def test_given_an_origin_that_comes_or_goes_when_listed_then_each_stays_what_it_was_added_as(self):
        # Given
        folder, repo = self.without_origin(), fixtures.create_checkout(self.sandbox, "app", {"a.txt": "A\n"})
        self.configure(folder, repos=[repo])
        self.git(folder, "remote", "add", "origin", fixtures.ssh_url("app"))
        self.git(repo, "remote", "remove", "origin")

        # When
        lines = self.listed_repos()

        # Then
        self.assertEqual(lines[0], f"tools  ordinary folder  {folder}")
        self.assertRegex(lines[1], rf"^app  .*{re.escape(str(repo))}; can't be read: \S")
        self.assertNotIn("folder", lines[1].partition("  /")[0])
        self.assertEqual(self.status()["warnings"]["messages"], ["repo-unreadable"])
        self.assertEqual((self.table_of(folder).get("folder"), self.table_of(repo).get("folder")), (True, None))

    def test_given_a_table_left_by_a_hand_edit_when_the_path_is_added_with_an_origin_then_it_is_a_git_repo(self):
        # Given a folder's path taken out of `repos`, whose table and store stay.
        repo = fixtures.create_checkout(self.sandbox, "app", {"a.txt": "A\n"})
        folders.create_store(self.sandbox, "app")
        self.configure(self.repo, repo)
        config = self.state_file("config.toml")
        config.write_text(config.read_text(encoding="utf-8").replace(f', "{repo}"]', "]"), encoding="utf-8")
        self.assertEqual((self.config()["repos"], self.table_of(repo)["folder"]), ([str(self.repo)], True))

        # When
        result = self.add(repo)

        # Then
        self.assertExit(result, 0)
        self.assertIn(f"The loop may change {repo}, an ordinary repo. Nothing leaves this", joined(result.stdout))
        self.assertNotIn("folder", self.table_of(repo))
        self.assertEqual(self.listed_repos()[1], f"app  ordinary  {repo}")

    def leave_a_store(self, name):
        """Leave the store of a folder of this name, with a snapshot and one fix that no item holds."""
        self.take_snapshot({"a.txt": "A\n"}, name)
        folders.commit_to_store(self.sandbox, self.store(name), fixtures.quarantine_ref(name, loop_branch(name, 7)),
                                {"a.txt": "Better.\n"}, self.snapshot(name))

    def test_given_a_leftover_store_and_a_checkout_that_is_gone_when_removed_then_its_branches_count(self):
        # Given
        repo = fixtures.create_checkout(self.sandbox, "app", {"a.txt": "A\n"})
        self.configure(repos=[repo])
        self.leave_a_store("app")
        self.add_items(item_document(1, repo="app"))
        repo.rename(repo.with_name("moved-away"))

        # When
        declined, kept = self.on_terminal("repos", "remove", repo, typed="n\n"), self.store_refs("app")
        removed = self.on_terminal("repos", "remove", repo)

        # Then
        question = r"delete the loop's 1 items? and 1 branch(es)? for it\? \[y/N\]"
        self.assertExit(declined, 1)
        self.assertEqual(len(kept), 2)
        self.assertExit(removed, 0)
        for result in (declined, removed):
            self.assertRegex(joined(result.stdout), question)
        self.assertEqual((self.items(), self.config()["repos"], self.store("app").exists()), ({}, [], False))

    def test_given_two_folders_of_one_name_when_one_is_removed_then_the_store_stays_for_the_other(self):
        # Given a second one, which only a hand edit can add.
        twin = self.new_folder(NOTES, BASE_FILES, "elsewhere")
        self.configure(self.repo, twin)
        snapshot = self.take_snapshot()
        before = folders.entries_of(self.sandbox.root / "work"), folders.entries_of(twin)

        # When
        result = self.on_terminal("repos", "remove", self.repo)

        # Then
        self.assertExit(result, 0)
        self.assertEqual(self.config()["repos"], [str(twin)])
        self.assertTrue(self.store().is_dir(), "the other folder's store went")
        self.assertEqual(self.snapshot(), snapshot)
        self.assertEqual((folders.entries_of(self.sandbox.root / "work"), folders.entries_of(twin)), before)

        # And it goes with the last of them.
        self.assertExit(self.on_terminal("repos", "remove", twin), 0)
        self.assertFalse(self.store().exists())

    def test_given_a_store_left_by_an_uninstall_when_the_path_is_a_git_repo_then_its_fix_ships_and_both_go(self):
        # Given a store of the folder it was, and a fix prepared in the checkout it is now.
        repo = fixtures.create_plugin_repo(self.sandbox, "widget-plugin")
        self.configure(repos=[repo])
        self.leave_a_store("widget-plugin")
        branch = loop_branch("widget-plugin")
        clone = fixtures.create_clone(self.sandbox, "widget-plugin")
        fixtures.create_branch(self.sandbox, clone, branch, {
            fixtures.SKILL_PATH: SKILL + "More.\n", **fixtures.manifests("widget-plugin", "1.2.4")})
        self.assertEqual(self.listed_repos(), [f"widget-plugin  plugin  {repo}"])
        self.assertEqual([item["reason"] for item in self.listed().values()], ["ready-to-ship"])

        # When
        shipped = self.improve("ship")

        # Then
        self.assertExit(shipped, 0)
        self.assertEqual(self.pull_request()["state"], "MERGED")

        # And removing it deletes the store too, and counts its branches with the checkout's own.
        fixtures.create_branch(self.sandbox, clone, loop_branch("widget-plugin", 1), {"docs/new.md": "New.\n"})
        self.assertSucceeded(self.improve())
        removed = self.on_terminal("repos", "remove", repo)
        self.assertExit(removed, 0)
        self.assertRegex(joined(removed.stdout), r"delete the loop's 2 items and 2 branches for it\? \[y/N\]")
        self.assertFalse(self.store("widget-plugin").exists())

    def test_given_an_install_of_a_checkout_whose_store_was_left_when_listed_then_it_is_a_git_repo(self):
        # Given
        repo = fixtures.create_checkout(self.sandbox, "app", {"a.txt": "A\n"})
        self.take_snapshot({"a.txt": "A\n"}, "app")
        self.state_file("config.toml").unlink()

        # When
        self.assertExit(self.install(repo), 0)

        # Then
        self.assertNotIn("folder", self.table_of(repo))
        self.assertEqual(self.listed_repos(), [f"app  ordinary  {repo}"])

    def test_given_no_store_after_the_configuration_was_written_when_reviewed_then_the_run_makes_it(self):
        for how in ({"kill_parent": True}, {"fail": "fatal: no space left"}):
            with self.subTest(**how):
                # Given an add that is killed, or whose git fails, when it makes the store.
                self.setUp()
                folder = self.new_folder("plain")
                install_stub_git(self.sandbox.bin, self.sandbox.root, {"words": ["init"], **how})
                stopped = self.add(folder)
                self.assertEqual((stopped.returncode == -signal.SIGKILL), "kill_parent" in how, stopped.stderr)
                self.assertTrue(self.table_of(folder).get("folder"), "the store came before config.toml")
                self.assertFalse((self.store("plain") / "HEAD").exists())
                self.sandbox.install_tools(("git",))

                # When
                lines, messages = self.listed_repos(), self.status()["warnings"]["messages"]
                self.clean_review(S1, cwd=folder)

                # Then
                self.assertIn(f"plain  ordinary folder  {folder}", lines)
                self.assertEqual(messages, [])
                self.assertEqual(folders.tree_files(self.sandbox, self.store("plain"), self.snapshot("plain")),
                                 folders.as_entries({"notes.txt": "Notes.\n"}))

    def test_given_a_store_with_fixes_when_the_folder_is_installed_again_then_the_store_keeps_them(self):
        # Given
        self.prepare(NOTES_FIX)
        refs = self.store_refs()

        # When
        result = self.install(self.repo)

        # Then
        self.assertExit(result, 0)
        self.assertEqual(self.store_refs(), refs)
        self.assertTrue(self.table_of(self.repo)["folder"])

    # What can't be added

    def assertRefused(self, path, line, *also, shown=None):
        """Both commands say the line, a regular expression, and neither asks nor changes anything."""
        before, stores = self.config_bytes(), folders.entries_of(self.sandbox.state / "folders")
        added, installed = self.add(path), self.install(path, *also)
        for command, result, code in (("improve repos add", added, 2), ("install.py", installed, 1)):
            with self.subTest(command=command, path=shown or str(path)):
                self.assertExit(result, code)
                self.assertRegex(result.stderr, line)
                self.assertNotAsked(result)
                self.assertEqual(self.config_bytes(), before)
                self.assertEqual(folders.entries_of(self.sandbox.state / "folders"), stores)

    @staticmethod
    def literally(line, **values):
        return re.escape(line.format(**values)) + r"(\n|$)"

    def test_given_paths_that_share_files_with_a_configured_one_when_added_then_each_is_refused(self):
        # Given a configured folder and a configured git repo.
        repo = fixtures.create_checkout(self.sandbox, "app", {"a.txt": "A\n"}, "group")
        self.configure(self.repo, repos=[repo])
        inside = self.without_origin("inner", parent=f"work/{NOTES}")
        checkout = fixtures.create_checkout(self.sandbox, "other", {"a.txt": "A\n"}, f"work/{NOTES}")
        nested = self.without_origin("tools", parent="group/app")
        cases = {
            "a folder that holds a repo": (repo.parent, repo),
            "a folder that holds a folder": (self.repo.parent, self.repo),
            "a folder in a folder": (self.repo / "docs", self.repo), "a repository in a folder": (inside, self.repo),
            "a git checkout in a folder": (checkout, self.repo), "a repository in a git repo": (nested, repo)}
        for label, (path, other) in cases.items():
            self.assertRefused(path, self.literally(SHARED, path=path, other=other), shown=label)

    def test_given_a_repository_in_a_checkout_when_both_are_added_then_the_second_is_refused_in_either_order(self):
        # Given
        outer = fixtures.create_checkout(self.sandbox, "app", {"a.txt": "A\n"})
        inner = self.without_origin("tools", parent="work/app")
        for first, second in ((inner, outer), (outer, inner)):
            with self.subTest(first=first.name):
                self.configure()
                self.assertExit(self.add(first), 0)

                # When / Then
                self.assertRefused(second, self.literally(SHARED, path=second, other=first))

    def test_given_a_submodule_without_an_origin_when_its_repo_is_configured_then_it_is_refused(self):
        # Given
        repo = fixtures.create_checkout(self.sandbox, "app", {"a.txt": "A\n"})
        fixtures.add_submodule(self.sandbox, repo)
        submodule = repo / fixtures.SUBMODULE_PATH
        self.git(submodule, "remote", "remove", "origin")
        self.assertTrue((submodule / ".git").is_file())
        self.configure(repos=[repo])

        # When / Then
        self.assertRefused(submodule, self.literally(SHARED, path=submodule, other=repo))

    def test_given_a_link_when_it_hides_an_overlap_then_it_is_still_refused(self):
        # Given a link to a folder inside a configured one, and one to the state directory.
        links = self.new_folder("links", {}, "elsewhere")
        (links / "guide").symlink_to(self.repo / "docs")
        (links / "loop").symlink_to(self.sandbox.state)

        # When / Then the design doesn't say which of its two paths the line names.
        for name, target, line in (("guide", self.repo / "docs", rf" and the configured {self.repo} share files"),
                                   ("loop", self.sandbox.state, " holds the loop's data or Claude's sessions")):
            named = f"({re.escape(str(links / name))}|{re.escape(str(target))})"
            self.assertRefused(links / name, named + line)

    def test_given_two_overlapping_paths_in_one_install_when_installed_then_nothing_is_written(self):
        # Given
        outer = self.new_folder("outer", {"inner/notes.txt": "Notes.\n"})
        repo = fixtures.create_checkout(self.sandbox, "app", {"a.txt": "A\n"}, "work/outer")
        for paths in ((outer, outer / "inner"), (outer / "inner", outer), (outer, repo), (repo, outer)):
            with self.subTest(paths=[path.name for path in paths]):
                self.state_file("config.toml").unlink(missing_ok=True)

                # When
                result = self.install(*paths)

                # Then
                self.assertExit(result, 1)
                self.assertRegex(result.stderr, r"\S+ and the configured \S+ share files")
                self.assertFalse((self.sandbox.state / "config.toml").exists())
                self.configure()

    def test_given_the_loops_data_and_claudes_own_folders_when_added_then_only_the_users_own_are_taken(self):
        # Given
        claude = self.sandbox.home / ".claude"
        for name in ("projects/-home-user-src", "plugins/cache/tool", "skills/mine", "agents", "commands", "todos"):
            folders.write_folder(claude / name, {"SKILL.md": SKILL})
        state = self.sandbox.state
        folders.write_folder(state / "runs" / "mine", {"notes.txt": "Notes.\n"})
        held = (self.sandbox.home, claude, state, state / "runs" / "mine", self.sandbox.state_home, Path("/"))
        self.configure()

        # When / Then
        for path in held:
            # Refs can't hold the names of `.claude` and `/`, so K1's line may come before K35's.
            line = re.escape(LOOP_DATA.format(path=path))
            if path in (claude, Path("/")):
                line += "|" + re.escape(UNUSABLE_NAME.format(path=path))
            self.assertRefused(path, line)
        for name in ("projects/-home-user-src", "projects", "plugins/cache/tool", "todos"):
            self.assertRefused(claude / name, self.literally(CLAUDES_OWN, path=claude / name, claude=claude))
        for name, kind in (("skills/mine", "a skill"), ("agents", "a skill"), ("commands", "a skill")):
            with self.subTest(added=name):
                self.assertAddedAsAFolder(claude / name, self.add(claude / name), kind)

    def test_given_another_claude_directory_when_a_folder_in_it_is_added_then_the_recorded_one_decides(self):
        # Given
        claude = self.new_folder("claude-home", {"projects/p/notes.txt": "Notes.\n"}, "elsewhere")
        self.configure()
        (self.sandbox.state / "claude_dir").write_text(f"{claude}\n", encoding="utf-8")

        # When
        result = self.add(claude / "projects" / "p")

        # Then
        self.assertExit(result, 2)
        self.assertRegex(result.stderr, self.literally(CLAUDES_OWN, path=claude / "projects" / "p", claude=claude))

    def test_given_folders_past_the_limit_when_added_then_they_are_refused_as_unreadable(self):
        # Given one with 1,001 files, and a repository whose untracked files make 1,001.
        many = self.new_folder("many", {f"{number}.txt": "" for number in range(1001)})
        repository = self.without_origin()
        folders.write_folder(repository, {f"new/{number}.txt": "" for number in range(1000)})

        # When / Then
        for path in (many, repository):
            self.assertRefused(path, re.escape(f"{path} can't be read: ") + r".*1,?000")

        # And with one file fewer each can be added.
        (many / "0.txt").unlink()
        (repository / "new" / "0.txt").unlink()
        self.assertAddedAsAFolder(many, self.add(many), "an ordinary")
        self.assertAddedAsAFolder(repository, self.add(repository), "an ordinary", git=True)

    def test_given_what_is_no_folder_or_no_top_when_added_then_each_is_refused(self):
        # Given
        file, pipe = self.new_folder("plain") / "notes.txt", self.sandbox.root / "work" / "pipe"
        os.mkfifo(pipe)
        repository = self.without_origin("tools", {"docs/a.md": "A\n"})
        missing = self.sandbox.root / "work" / "missing"

        # When / Then
        for path in (file, pipe, missing):
            self.assertRefused(path, self.literally(NOT_A_FOLDER, path=path))
        inside = repository / "docs"
        self.assertRefused(inside, self.literally(INSIDE, path=inside, top=repository))

    def test_given_a_folder_whose_name_refs_cannot_hold_or_that_is_taken_when_added_then_it_is_refused(self):
        spaced, twin = self.new_folder("my notes"), self.new_folder("Field-Notes", parent="elsewhere")
        self.assertRefused(spaced, self.literally(UNUSABLE_NAME, path=spaced))
        self.assertRefused(twin, self.literally("{path}: another configured repo is named {name}", path=twin,
                                                name=NOTES))

    def test_given_folders_when_installed_then_the_text_is_under_each_one_it_lists(self):
        # Given
        plain, repository = self.new_folder("plain"), self.without_origin()
        repo = fixtures.create_checkout(self.sandbox, "app", {"a.txt": "A\n"})
        self.state_file("config.toml").unlink()

        # When
        result = self.install(plain, repository, repo)

        # Then the sentences after the first follow each folder, and the git ones only the repository.
        self.assertExit(result, 0)
        shown = joined(result.stdout)
        text = CONSENT.partition("folder. ")[2]
        listed = shown.partition("Repos the loop may change:")[2]
        self.assertIn(f"{plain} {text}", listed)
        self.assertIn(f"{repository} {text} {GIT_CONSENT}", listed)
        self.assertEqual((listed.count(text), listed.count(GIT_CONSENT)), (2, 1))
        self.assertEqual([self.table_of(path).get("folder") for path in (plain, repository, repo)], [True, True, None])
        self.assertEmptyStore("plain")
        self.assertEmptyStore("tools")
        self.assertFalse(self.store("app").exists())

    # Removing

    def remove(self, typed="y\n", **env):
        return self.on_terminal("repos", "remove", self.repo, typed=typed, **env)

    def test_given_a_folder_with_fixes_when_removed_then_a_warning_comes_first_and_only_the_loops_data_goes(self):
        # Given two fixes that wait, one of them blocked, an applied one and a dismissed one.
        self.prepare(NOTES_FIX, 1)
        self.prepare({"notes.md": private_terms()["jira key"] + "\n"}, 2)
        self.prepare({"keep.txt": "Applied.\n"}, 3, state="done", reason="applied")
        self.add_items(item_document(4, "dismissed", repo=NOTES))
        backup = self.sandbox.state / "backups" / "3-aaaaaaaaaaaa"
        folders.write_folder(backup, {"keep.txt": "Kept.\n"})
        self.status()
        before, data = folders.entries_of(self.repo), (self.items(), self.store_refs(), self.config_bytes())

        # When
        declined = self.remove(typed="n\n")

        # Then
        self.assertNotIn("partly applied", declined.stdout)
        warning = UNAPPLIED.format(count=2, name=NOTES)
        question = f"Remove {NOTES} and delete the loop's 4 items and 3 branches for it? [y/N]"
        self.assertExit(declined, 1)
        self.assertIn(f"{warning} {question}", joined(declined.stdout))
        self.assertEqual((self.items(), self.store_refs(), self.config_bytes()), data)

        # And with a y
        result = self.remove()
        self.assertExit(result, 0)
        self.assertEqual(result.stdout.splitlines()[-1], f"removed {NOTES}; deleted 4 items and 3 branches")
        self.assertEqual((self.items(), self.config()["repos"], self.table_of(self.repo)), ({}, [], {}))
        self.assertFalse(self.store().exists())
        self.assertEqual(folders.entries_of(self.repo), before)
        self.assertTrue((backup / "keep.txt").exists())
        self.assertEqual(self.status()["items"], [])

    def test_given_a_killed_apply_when_the_folder_is_removed_then_the_partly_applied_fix_is_named_first(self):
        # Given a fix that a kill left half written, and one that only waits.
        self.prepare({**NOTES_FIX, "docs/old.md": None}, 1)
        self.prepare({"keep.txt": "Better.\n"}, 2)
        self.assertExit(self.on_terminal("apply", "1", **self.killed_at("write:2")), -signal.SIGKILL)
        before = folders.entries_of(self.repo)
        self.assertNotEqual(before, folders.as_entries(BASE_FILES))

        # When
        result = self.remove(typed="n\n")

        # Then
        self.assertExit(result, 1)
        shown = joined(result.stdout).partition("[y/N]")[0]
        self.assertIn(UNAPPLIED.format(count=2, name=NOTES), shown)
        self.assertIn(PARTLY_APPLIED, shown)
        self.assertEqual(shown.count("partly applied"), 1)
        self.assertEqual(folders.entries_of(self.repo), before)

        # And the restore it names works, after which the line is gone.
        self.assertExit(self.on_terminal("apply", "1", "--undo"), 0)
        self.assertNotIn("partly applied", self.remove(typed="n\n").stdout)

    def test_given_a_folder_without_a_waiting_fix_or_a_store_when_removed_then_there_is_no_warning(self):
        for store in (True, False):
            with self.subTest(store=store):
                # Given
                self.setUp()
                self.add_items(item_document(1, repo=NOTES))
                if store:
                    self.take_snapshot()

                # When
                result = self.remove()

                # Then
                self.assertExit(result, 0)
                self.assertNotIn("haven't been applied", result.stdout)
                self.assertEqual(result.stdout.splitlines()[-1], f"removed {NOTES}; deleted 1 item and 0 branches")
                self.assertFalse(self.store().exists())

    def test_given_a_run_in_progress_when_a_folder_is_removed_then_exit_is_3_and_its_store_stays(self):
        # Given
        self.prepare(NOTES_FIX)
        refs = self.store_refs()

        # When
        with self.held_run_lock():
            result = self.remove()

        # Then
        self.assertExit(result, 3)
        self.assertEqual((self.store_refs(), set(self.items())), (refs, {"1"}))

    def test_given_a_removal_killed_at_any_step_when_run_again_then_it_finishes(self):
        for step in range(1, MOST_STEPS):
            # Given
            self.setUp()
            self.prepare(NOTES_FIX)
            before = folders.entries_of(self.repo)

            # When
            result = self.remove(**self.step_environment(STUB_KILLED_STEP=step))

            # Then the path is the last to go.
            configured = str(self.repo) in self.config()["repos"]
            self.assertTrue(configured or not (self.store().exists() or self.items()), self.steps())
            finished = result.returncode == 0
            if not finished:
                self.assertExit(result, -signal.SIGKILL)
            if configured:
                self.assertExit(self.remove(), 0)
            self.assertEqual((self.items(), self.config()["repos"], self.store().exists()), ({}, [], False))
            self.assertEqual(folders.entries_of(self.repo), before)
            if finished:
                self.assertIn("config.toml", self.steps())
                return
        self.fail("the removal never finished by itself")


class StoreTests(FolderTestCase):
    """R4-A56 and R4-A66: the copies of a folder's files, and what is kept of them (K11, K36)."""

    def has(self, sha):
        return folders.has_object(self.sandbox, self.store(), sha)

    def assertPacked(self):
        counts = folders.store_git(self.sandbox, self.store(), "count-objects", "-v").decode()
        self.assertIn("count: 0\n", counts)
        self.assertIn("garbage: 0\n", counts)

    def change_folder(self, text):
        folders.write_folder(self.repo, {"keep.txt": text})

    def test_given_a_folder_that_changes_when_reviewed_again_then_the_store_keeps_the_latest_and_the_fixes_base(self):
        # Given a fix made from the first snapshot.
        self.seed(NOTES)
        self.prepare_fix(1, loop_branch(NOTES), NOTES_FIX)
        first, fix = self.snapshot(), self.item(1)["change"]["head"]
        snapshots = [first]

        # When two more reviews run after a change each
        for session, text in ((S1, "Second.\n"), (S2, "Third.\n")):
            self.change_folder(text)
            self.clean_review(session)
            snapshots.append(self.snapshot())
            clone = self.clone_files()
            self.assertEqual(clone["refs"]["refs/remotes/origin/main"], snapshots[-1])
            self.assertEqual(clone["files"]["keep.txt"], text)

        # Then each snapshot is a commit of the loop's with no parent, and only what a ref needs is left.
        self.assertEqual(len(set(snapshots)), 3)
        self.assertEqual([self.has(sha) for sha in (*snapshots, fix)], [True, False, True, True])
        shown = folders.store_git(self.sandbox, self.store(), "log", "-1", "--format=%an|%ae|%cn|%ce|%P",
                                  self.snapshot())
        author = f"{folders.LOOP_NAME}|{folders.LOOP_EMAIL}"
        self.assertEqual(shown.decode().strip(), f"{author}|{author}|")
        self.assertPacked()

        # And show and the patch read the fix against the snapshot it was made from.
        diff, patch = self.improve("show", "1"), self.improve("show", "1", "--patch")
        for result in (diff, patch):
            self.assertSucceeded(result)
            self.assertIn("+One better line.", result.stdout)
            self.assertNotIn("Third.", result.stdout)
            self.assertNotIn("keep.txt", result.stdout)

        # And `apply` compares the folder with that snapshot, not with a later one.
        refused = self.on_terminal("apply", "1")
        self.assertExit(refused, 1)
        self.assertIn("keep.txt", refused.stdout + refused.stderr)
        self.change_folder(BASE_FILES["keep.txt"])
        self.assertExit(self.on_terminal("apply", "1"), 0)
        self.assertExit(self.on_terminal("apply", "1", "--undo"), 0)
        self.assertEqual(folders.entries_of(self.repo), folders.as_entries(BASE_FILES))

        # And once the fix's ref is deleted, the next run's pack removes its base.
        self.dismiss(1)
        self.assertEqual(self.store_refs(prefix=LOOP_REFS), {})
        self.change_folder("Fourth.\n")
        self.clean_review(S3)
        self.assertEqual([self.has(sha) for sha in (first, fix)], [False, False])

    def test_given_unchanged_files_when_reviewed_then_no_commit_is_made(self):
        # Given a snapshot of an earlier day, and files whose times changed since.
        snapshot = self.take_snapshot()
        (self.repo / "notes.md").touch()

        # When
        self.clean_review(S1)

        # Then
        self.assertEqual(self.snapshot(), snapshot)

    def test_given_only_an_execute_bit_that_changed_when_reviewed_then_the_snapshot_has_it(self):
        # Given
        self.take_snapshot()
        (self.repo / "tools" / "run.sh").chmod(0o644)
        (self.repo / "keep.txt").chmod(0o700)

        # When
        self.clean_review(S1)

        # Then
        taken = folders.tree_files(self.sandbox, self.store(), self.snapshot())
        self.assertEqual((taken["tools/run.sh"][0], taken["keep.txt"][0]), (0o644, 0o755))

    def test_given_attributes_and_a_filter_when_a_fix_is_made_and_applied_then_no_other_byte_changes(self):
        # Given attributes that would convert each kind of file, with their filter in the user's configuration.
        attributes = ("*.bat text eol=crlf", "*.id ident", "*.bin filter=up", "*.u16 working-tree-encoding=UTF-16")
        files = {".gitattributes": "".join(f"{line}\n" for line in attributes),
                 "a.bat": b"one\r\ntwo\r\n", "mixed.bat": b"one\r\ntwo\n", "b.id": "$Id: mine $\n",
                 "c.bin": b"low\x00er\r\n", "d.txt": b"dos\r\n", "e.u16": "text\n".encode("utf-16"), **BASE_FILES}
        folders.write_folder(self.repo, files)
        with open(self.sandbox.home / ".gitconfig", "a", encoding="utf-8") as config:
            config.write('[core]\n\tautocrlf = input\n[filter "up"]\n\tclean = "tr a-z A-Z"\n\tsmudge = "tr a-z A-Z"\n'
                         "\trequired = true\n")
        self.seed(NOTES)
        added = {name: "added\n" for name in ("a.bat", "mixed.bat", "b.id", "c.bin", "d.txt", "e.u16")}
        path = os.pathsep.join([str(self.sandbox.bin), os.path.dirname(shutil.which("tr"))])

        # When the agent works in a linked worktree of its clone
        branch = loop_branch(NOTES)
        self.prepare_fix(1, branch, commits=[commit(branch, {}, worktree=True, append=added)], PATH=path)
        stored = folders.tree_files(self.sandbox, self.store(), self.snapshot())
        applied = self.on_terminal("apply", "1")

        # Then
        self.assertEqual(stored, folders.as_entries(files))
        self.assertExit(applied, 0)
        expected = folders.as_entries(files)
        expected.update({name: (0o644, expected[name][1] + text.encode()) for name, text in added.items()})
        self.assertEqual(folders.entries_of(self.repo), expected)

    def test_given_a_branch_from_another_first_commit_when_the_fix_run_ends_then_it_is_dropped(self):
        # Given
        self.seed(NOTES)
        branch = loop_branch(NOTES)

        # When
        self.prepare_fix(1, branch, commits=[commit(branch, NOTES_FIX, orphan=True)], code=1)

        # Then
        self.assertLastFix(1, "not kept: the branch was refused")
        self.assertEqual(self.store_refs(prefix=LOOP_REFS), {})

    def test_given_a_store_when_added_and_used_then_it_has_no_reflog_and_never_packs_by_itself(self):
        # Given a user whose configuration asks for both.
        with open(self.sandbox.home / ".gitconfig", "a", encoding="utf-8") as config:
            config.write("[gc]\n\tauto = 1\n")
        self.seed(NOTES)

        # When
        self.prepare_fix(1, loop_branch(NOTES), NOTES_FIX)

        # Then
        self.assertEqual([path for path in (self.store() / "logs").rglob("*") if path.is_file()], [])
        self.assertEqual(folders.store_git(self.sandbox, self.store(), "config", "gc.auto").strip(), b"0")
        self.assertEqual(folders.store_git(self.sandbox, self.store(), "rev-parse", "--is-bare-repository").strip(),
                         b"true")

    def test_given_two_folders_when_any_run_ends_then_each_store_is_packed_once_as_the_rule_says(self):
        # Given
        other = self.new_folder("other-notes")
        self.configure(self.repo, other)
        self.seed(NOTES)
        log = install_stub_git(self.sandbox.bin, self.sandbox.root)
        for label, start in (("review", lambda: self.clean_review(S1)),
                             ("fix run", lambda: self.prepare_fix(1, loop_branch(NOTES), NOTES_FIX))):
            with self.subTest(run=label):
                before = len(read_json_lines(log))

                # When
                start()

                # Then
                packs = [call["argv"] for call in read_json_lines(log)[before:] if "gc" in call["argv"]]
                self.assertEqual(len(packs), 2, packs)
                for argv in packs:
                    self.assertEqual(argv[argv.index("gc"):], ["gc", "--prune=now", "--quiet"])
                    self.assertIn("core.hooksPath=/dev/null", argv)

    def test_given_git_that_cannot_pack_when_a_run_ends_then_only_the_log_says_so(self):
        # Given
        install_stub_git(self.sandbox.bin, self.sandbox.root, {"words": ["gc"], "fail": "fatal: gc is broken"})
        self.seed(NOTES)

        # When
        self.prepare_fix(1, loop_branch(NOTES), NOTES_FIX)
        self.change_folder("Second.\n")
        self.clean_review(S1)

        # Then
        self.assertIn(f"couldn't pack the store of {NOTES}", self.worker_log())
        self.assertState(1, *READY)
        self.assertIn("+One better line.", "\n".join(self.shown()))

        # And the next run packs it.
        self.sandbox.install_tools(("git",))
        self.clean_review(S2)
        self.assertPacked()

    # An applied fix that is dismissed

    def pack(self, session):
        self.clean_review(session)

    def age(self, path, days):
        moment = (path.stat().st_mtime - days * 24 * 3600,) * 2
        for entry in (*path.rglob("*"), path):
            os.utime(entry, moment)

    def test_given_an_applied_fix_that_is_dismissed_when_packed_then_its_backup_keeps_it_restorable(self):
        # Given
        head = self.prepare(NOTES_FIX)
        base = self.snapshot()
        self.assertExit(self.on_terminal("apply", "1"), 0)
        self.dismiss(1)
        backup = f"1-{head[:12]}"

        # When a later review takes a new snapshot and packs
        self.pack(S1)

        # Then
        self.assertEqual(self.store_refs(prefix=LOOP_REFS), {f"{folders.BACKUP_REFS}/{backup}": head})
        self.assertEqual((self.has(head), self.has(base)), (True, True))
        self.assertExit(self.on_terminal("apply", "1", "--undo"), 0)
        self.assertEqual(folders.entries_of(self.repo), folders.as_entries(BASE_FILES))
        self.assertItem(self.item(1), state="dismissed")
        self.assertEqual(self.store_refs(prefix=LOOP_REFS), {})

        # And with the backup its objects go at the next pack.
        self.change_folder("Second.\n")
        self.pack(S2)
        self.assertEqual((self.has(head), self.has(base)), (False, False))

    def test_given_an_old_backup_when_a_run_cleans_up_then_it_its_ref_and_what_a_kill_left_go(self):
        # Given one backup past the 14 days, one within them, and what a kill left under another name.
        old, new = self.prepare(NOTES_FIX, 1), self.prepare({"docs/guide.md": "Read this.\n"}, 2)
        backups = self.sandbox.state / "backups"
        self.assertExit(self.on_terminal("apply", "1"), 0)
        self.assertExit(self.on_terminal("apply", "1", "--undo"), 0)
        self.assertExit(self.on_terminal("apply", "2"), 0)
        first, second = backups / f"1-{old[:12]}", backups / f"2-{new[:12]}"
        self.edit_item(1, state="done", reason="applied")
        folders.write_folder(first, {"notes.md": BASE_FILES["notes.md"]})
        folders.store_git(self.sandbox, self.store(), "update-ref", f"{folders.BACKUP_REFS}/{first.name}", old)
        folders.store_git(self.sandbox, self.store(), "update-ref", f"{folders.BACKUP_REFS}/9-{old[:12]}", old)
        leftover = backups / ".left-by-a-kill"
        folders.write_folder(leftover, {"notes.md": "Half.\n"})
        self.age(first, 15)
        self.age(leftover, 15)
        self.age(second, 13)

        # When
        self.clean_review(S1)

        # Then
        self.assertEqual(sorted(path.name for path in backups.iterdir()), [second.name])
        self.assertEqual(self.store_refs(prefix=folders.BACKUP_REFS), {f"{folders.BACKUP_REFS}/{second.name}": new})
        self.assertExit(self.on_terminal("apply", "2", "--undo"), 0)

    def test_given_a_cleanup_killed_while_it_deletes_a_backup_when_undone_then_no_partial_backup_counts(self):
        """K15: a backup goes by a rename first, so what a kill leaves of it is no backup."""
        for step in ("backup:1", "backup:2", "backup:3"):
            with self.subTest(killed_before=step):
                # Given an applied fix whose 14 days are over.
                self.setUp()
                head = self.prepare({**NOTES_FIX, "docs/old.md": None})
                self.assertExit(self.on_terminal("apply", "1"), 0)
                applied = folders.entries_of(self.repo)
                backup = self.sandbox.state / "backups" / f"1-{head[:12]}"
                kept = folders.entries_of(backup)
                self.age(backup, 15)

                # When
                self.clean_review(S1, code=-signal.SIGKILL, **self.killed_at(step))

                # Then the backup is whole or gone.
                self.assertEqual(self.steps().count("backup"), int(step[-1]), self.steps())
                if backup.exists():
                    self.assertEqual(folders.entries_of(backup), kept)
                else:
                    self.assertExit(self.on_terminal("apply", "1", "--undo"), 1)
                    self.assertEqual(folders.entries_of(self.repo), applied)

    def test_given_an_old_backup_of_a_killed_apply_when_a_run_cleans_up_then_it_stays_while_the_item_waits(self):
        for ending in ("undone", "dismissed", "applied"):
            with self.subTest(then=ending):
                # Given
                self.setUp()
                head = self.prepare({**NOTES_FIX, "docs/old.md": None})
                self.assertExit(self.on_terminal("apply", "1", **self.killed_at("write:2")), -signal.SIGKILL)
                backup = self.sandbox.state / "backups" / f"1-{head[:12]}"
                kept = folders.entries_of(backup)
                self.age(backup, 15)

                # When
                self.clean_review(S1)

                # Then
                self.assertState(1, *READY)
                self.assertEqual(folders.entries_of(backup), kept)
                self.assertEqual(self.store_refs(prefix=folders.BACKUP_REFS),
                                 {f"{folders.BACKUP_REFS}/{backup.name}": head})
                if ending == "undone":
                    self.assertExit(self.on_terminal("apply", "1", "--undo"), 0)
                    self.assertEqual(folders.entries_of(self.repo), folders.as_entries(BASE_FILES))
                    continue

                # And once it no longer waits, the backup's 14 days count: from now when `apply` finished it.
                if ending == "dismissed":
                    self.dismiss(1)
                else:
                    self.assertExit(self.on_terminal("apply", "1"), 0)
                    self.clean_review(S2)
                    self.assertEqual(folders.entries_of(backup), kept)
                    self.age(backup, 15)
                self.clean_review(S3)
                self.assertFalse(backup.exists())
                self.assertEqual(self.store_refs(prefix=folders.BACKUP_REFS), {})

    def test_given_an_old_dismissed_item_when_cleaned_up_then_it_stays_as_long_as_its_backup(self):
        for killed in (False, True):
            with self.subTest(apply_killed=killed):
                # Given a fix that was applied, or whose apply was killed once its backup was there.
                self.setUp()
                head = self.prepare(NOTES_FIX)
                kill = self.killed_at("write:1") if killed else {}
                self.assertExit(self.on_terminal("apply", "1", **kill), -signal.SIGKILL if killed else 0)
                backup = self.sandbox.state / "backups" / f"1-{head[:12]}"
                self.assertTrue(backup.is_dir())
                self.dismiss(1)
                self.edit_item(1, last_seen="2026-01-01", updated="2026-01-01T00:00:00+00:00")

                # When
                self.clean_review(S1)

                # Then
                self.assertItem(self.item(1), state="dismissed")
                self.assertExit(self.on_terminal("apply", "1", "--undo"), 0)
                self.assertEqual(folders.entries_of(self.repo), folders.as_entries(BASE_FILES))

                # And without the backup the next cleanup deletes the item.
                self.assertFalse(backup.exists())
                self.edit_item(1, last_seen="2026-01-01", updated="2026-01-01T00:00:00+00:00")
                self.clean_review(S2)
                self.assertEqual(self.items(), {})

    def test_given_old_items_of_a_folder_when_cleaned_up_then_only_one_that_waits_to_be_applied_stays(self):
        # Given
        self.prepare(NOTES_FIX, 5, last_seen="2026-01-01")
        self.add_items(item_document(6, repo=NOTES, last_seen="2026-01-01"))

        # When
        self.clean_review(S1)

        # Then
        self.assertEqual(set(self.items()), {"5"})
        self.assertEqual(len(self.store_refs(prefix=LOOP_REFS)), 1)

    # The loop's own identity

    def identity_of_store(self, name=NOTES):
        return tuple(folders.store_git(self.sandbox, self.store(name), "config", "--local", key).decode().strip()
                     for key in ("user.name", "user.email"))

    def test_given_no_git_identity_when_a_folder_is_added_and_fixed_then_the_loops_own_is_used(self):
        # Given
        self.sandbox.write_git_identity(identity=False)
        folder = self.new_folder("plain")
        identity = {f"GIT_{part}": "tester@example.com"
                    for part in ("AUTHOR_NAME", "AUTHOR_EMAIL", "COMMITTER_NAME", "COMMITTER_EMAIL")}
        repo = fixtures.create_checkout(self.sandbox, "app", {"a.txt": "A\n"}, extra_env=identity)
        self.assertExit(self.on_terminal("repos", "add", folder), 0)
        self.assertEqual(self.identity_of_store("plain"), (folders.LOOP_NAME, folders.LOOP_EMAIL))
        self.configure(folder, repos=[repo])

        # When
        self.clean_review(S1, cwd=folder)

        # Then the git checkout is left out as before.
        self.assertEqual(self.input_of(S1)["user_repos"], [str(folder)])
        clone = self.clone_files("plain")
        self.assertEqual((clone["user_name"], clone["user_email"]), (folders.LOOP_NAME, folders.LOOP_EMAIL))
        shown = folders.store_git(self.sandbox, self.store("plain"), "log", "-1", "--format=%an <%ae>",
                                  self.snapshot("plain"))
        self.assertEqual(shown.decode().strip(), f"{folders.LOOP_NAME} <{folders.LOOP_EMAIL}>")

    def test_given_a_store_without_an_identity_when_a_run_starts_then_it_gets_the_loops(self):
        # Given
        self.sandbox.write_git_identity(identity=False)
        self.take_snapshot()
        for key in ("user.name", "user.email"):
            folders.store_git(self.sandbox, self.store(), "config", "--unset", key)

        # When
        self.clean_review(S1)

        # Then
        self.assertEqual(self.identity_of_store(), (folders.LOOP_NAME, folders.LOOP_EMAIL))
        self.assertEqual(self.input_of(S1)["user_repos"], [str(self.repo)])


class FolderSelectionTests(SessionsTestCase):
    """R4-A50: which sessions a configured folder qualifies (K30)."""

    def folder(self, name=NOTES, files=None):
        """A folder whose files are older than any session."""
        folder = self.sandbox.root / "src" / name
        folders.write_folder(folder, {"notes.txt": "Notes.\n", "docs/a.md": "A\n"} if files is None else files)
        for path in folder.rglob("*"):
            set_mtime(path, self.ago(days=60))
        return folder

    def configure_folders(self, *tracked, repos=()):
        self.configure(*tracked, *repos)
        text = self.config.read_text(encoding="utf-8")
        for path in tracked:
            text = text.replace(f"key = {json.dumps(path.name)}\n", f"key = {json.dumps(path.name)}\nfolder = true\n")
        self.config.write_text(text, encoding="utf-8")

    def test_given_a_configured_folder_when_a_file_changes_in_the_sessions_window_then_it_qualifies(self):
        # Given sessions in the folder and below it, one of which began after the last change.
        folder = self.folder()
        self.configure_folders(folder)
        set_mtime(folder / "docs" / "a.md", self.ago(hours=4))
        there, below = self.saved_session(folder), self.saved_session(folder / "docs")
        later = self.saved_session(folder, start=self.ago(hours=3, minutes=30))

        # When / Then
        self.assertVerdicts(self.dry_run(), {"in it": (there, WOULD_REVIEW), "below it": (below, WOULD_REVIEW),
                                             "after the change": (later, NO_COMMITS)})

        # And with no file changed in the window, none does.
        set_mtime(folder / "docs" / "a.md", self.ago(hours=6))
        self.assertVerdicts(self.dry_run(), {"in it": (there, NO_COMMITS), "below it": (below, NO_COMMITS),
                                             "after the change": (later, NO_COMMITS)})

    def test_given_only_files_the_reader_leaves_out_when_they_change_then_the_session_does_not_qualify(self):
        # Given
        folder = self.folder(files={"notes.txt": "Notes.\n", ".env": "A=1\n", "large.bin": b"x" * (folders.MIB + 1),
                                    "nested/.git/config": "x\n"})
        for path in (".env", "large.bin", "nested/.git/config"):
            set_mtime(folder / path, self.ago(hours=4))
        self.configure_folders(folder)

        # When / Then
        session = self.saved_session(folder)
        self.assertVerdicts(self.dry_run(), {"left out": (session, NO_COMMITS)})

    def test_given_a_session_elsewhere_when_a_folder_is_configured_then_only_a_plugin_or_skill_qualifies_it(self):
        # Given a session with work in a repo that isn't configured.
        other = self.new_repo("other")
        session = self.saved_session(other)
        self.commit(other, "By hand", self.ago(minutes=40))
        cases = {"ordinary": ({"notes.txt": "Notes.\n"}, NOT_CONFIGURED), "skill": ({"SKILL.md": SKILL}, WOULD_REVIEW),
                 "plugin": (fixtures.manifests("tool", "1.0.0"), WOULD_REVIEW)}
        for kind, (files, verdict) in cases.items():
            with self.subTest(kind=kind):
                self.configure_folders(self.folder(f"{kind}-folder", files))

                # When / Then
                self.assertVerdicts(self.dry_run(), {kind: (session, verdict)})

    def test_given_a_repository_without_an_origin_when_committed_to_then_the_session_qualifies_by_the_commit(self):
        # Given a folder with `.git` whose files are old and whose commit is new.
        folder = self.new_repo("tools", files={"notes.txt": "Notes.\n"})
        session = self.saved_session(folder)
        self.commit(folder, "By hand", self.ago(minutes=40))
        for path in ("README.md", "notes.txt"):
            set_mtime(folder / path, self.ago(days=60))
        self.configure_folders(folder)

        # When
        listing = self.dry_run()

        # Then
        self.assertVerdicts(listing, {"committed": (session, WOULD_REVIEW)})
        self.assertIn(commit_counts("tools", user=1), self.details(listing, session))

    def test_given_changed_files_when_the_session_is_reviewed_then_no_commit_stands_for_them_and_it_runs_once(self):
        # Given
        folder = self.folder()
        self.configure_folders(folder)
        set_mtime(folder / "notes.txt", self.ago(hours=4))
        session = self.saved_session(folder)
        note = json.dumps({session.session_id: [{"session": session.session_id, "verdict": "clean"}]})
        agent = {"IMPROVEMENT_LOOP_CLAUDE": self.sandbox.stub_claude_command(), "STUB_CLAUDE_NOTE": note}

        # When
        first = self.improve("review", **agent)

        # Then
        self.assertSucceeded(first)
        (run,) = self.sandbox.claude_runs()
        self.assertEqual((run["input"]["commits"], run["input"]["folders"]), ([], [str(folder)]))

        # And a later change of a file's time doesn't bring a second review, nor a follow-up.
        set_mtime(folder / "notes.txt", self.now - timedelta(minutes=1))
        self.assertSucceeded(self.improve("review", **agent))
        self.assertEqual(len(self.sandbox.claude_runs()), 1)


class SafePathTests(FolderTestCase):
    """R4-A53: a fix whose tree `apply` won't write is blocked before anything else is judged (K33)."""

    def prepare_tree(self, number, entries, name=NOTES):
        """Leave a fix whose top tree has these entries besides the base's, or in place of those of the same name."""
        store, names = self.store(name), {entry[1] for entry in entries}
        kept = [entry for entry in folders.tree_entries(self.sandbox, store, self.snapshot(name))
                if entry[1] not in names]
        branch = loop_branch(name, number)
        head = folders.commit_tree(self.sandbox, store, fixtures.quarantine_ref(name, branch),
                                   folders.raw_tree(self.sandbox, store, [*kept, *entries]), self.snapshot(name))
        self.add_fix_item(number, branch, head, name)

    def tree(self, *entries):
        return folders.raw_tree(self.sandbox, self.store(), entries)

    def blob(self, content):
        return folders.blob(self.sandbox, self.store(), content)

    def states(self):
        return {number: (item["state"], item["reason"]) for number, item in self.listed().items()}

    def assertRefusedEverywhere(self, number):
        before = folders.entries_of(self.sandbox.root / "work", git=True)
        for arguments in (("apply", number), ("show", number, "--patch")):
            result = self.on_terminal(*arguments)
            self.assertExit(result, 2)
            self.assertIn(UNSAFE_TEXT, result.stdout + result.stderr)
            self.assertNotAsked(result)
        self.assertEqual(folders.entries_of(self.sandbox.root / "work", git=True), before)
        self.assertFalse((self.sandbox.state / "backups").exists() and any((self.sandbox.state / "backups").iterdir()))

    def assertUnsafe(self, cases):
        """Every case's item is blocked for its path, and neither apply nor the patch takes the first or the last."""
        states = self.states()
        for number, label in cases.items():
            with self.subTest(label):
                self.assertEqual(states.get(number), UNSAFE)
        for number in {min(cases), max(cases)}:
            self.assertRefusedEverywhere(number)

    def test_given_trees_with_names_or_modes_no_folder_may_get_when_listed_then_each_fix_is_blocked(self):
        # Given
        self.take_snapshot()
        text, private = self.blob("x\n"), self.blob(private_terms()["jira key"] + "\n")
        file, folder = ("100644", "x", text), "40000"
        trees = {
            "a parent folder": [(folder, "..", self.tree(file))],
            "git's folder": [(folder, ".git", self.tree(("100644", "config", text)))],
            "git's folder in capitals": [(folder, ".GIT", self.tree((folder, "hooks", self.tree(file))))],
            "git's folder by its short name": [(folder, "git~1", self.tree(file))],
            "git's folder with an ignored character": [(folder, ".g\u200cit", self.tree(file))],
            "git's folder beside private text": [(folder, ".git", self.tree(("100644", "config", text))),
                                                 ("100644", "private.md", private)],
            "a link": [("120000", "link", self.blob("/etc/passwd"))],
            "a link in place of a file": [("120000", "notes.md", self.blob("/etc/passwd"))],
            "a submodule": [("160000", "lib", "1" * 40)],
            "one name twice": [("100644", "twice.md", text), ("100644", "twice.md", self.blob("y\n"))],
        }
        for number, entries in enumerate(trees.values(), 1):
            self.prepare_tree(number, entries)

        # When / Then
        self.assertUnsafe(dict(enumerate(trees, 1)))

    def test_given_files_the_reader_leaves_out_when_a_fix_has_one_then_it_is_blocked(self):
        # Given a base that holds a half of a credential, which only the fixed file has whole.
        half, value = credential_line().split(" ")
        base = {**BASE_FILES, "split.txt": f"{half}\n"}
        self.take_snapshot(base)
        folders.write_folder(self.repo, {"split.txt": f"{half}\n"})
        cases = {
            "a credential's name": {".env": "A=1\n"}, "in capitals": {"config/ID_RSA": "x\n"},
            "a large file": {"large.txt": b"x" * (folders.MIB + 1)}, "a credential": {"new.yml": credential_line()},
            "a file of 65 MiB": {"huge.bin": bytes(65 * folders.MIB)},
            "a credential that only the whole file shows": {"split.txt": f"{half}\n{value}"},
            "the temporary file": {f"docs/{folders.TEMPORARY}": "x\n"},
            "more files than the reader takes": {f"many/{number}": "" for number in range(1001 - len(base))},
            "more bytes than the reader takes": {f"large/{number}": b"x" * folders.MIB for number in range(16)},
        }
        for number, changes in enumerate(cases.values(), 1):
            self.prepare(changes, number)

        # When / Then
        self.assertUnsafe(dict(enumerate(cases, 1)))

    def test_given_a_file_and_a_folder_that_change_places_when_listed_then_each_fix_is_blocked(self):
        # Given
        self.prepare({"docs/guide.md": None, "docs/old.md": None, "docs": "A file now.\n"}, 1)
        self.prepare({"keep.txt": None, "keep.txt/inner.md": "A folder now.\n"}, 2)

        # When / Then
        self.assertUnsafe({1: "a file in place of a folder", 2: "a folder in place of a file"})

    def test_given_a_change_to_gits_ignore_rules_when_listed_then_it_is_blocked_with_and_without_git(self):
        rules = {".gitignore": "*.log\n", "docs/.gitignore": "*.tmp\n"}
        changes = {"adds one": {"tools/.gitignore": "x\n"}, "edits the top one": {".gitignore": "*.txt\n"},
                   "edits a deeper one": {"docs/.gitignore": "x\n"}, "deletes one": {"docs/.gitignore": None},
                   "adds one in other letter case": {"tools/.GitIgnore": "x\n"}}
        for with_git in (False, True):
            with self.subTest(git=with_git):
                # Given
                self.setUp()
                folders.write_folder(self.repo, rules)
                if with_git:
                    self.git(self.repo, "init", "-q")
                self.take_snapshot({**BASE_FILES, **rules})
                for number, change in enumerate(changes.values(), 1):
                    self.prepare(change, number)
                self.prepare({"docs/gitignore.md": "About it.\n"}, 9)

                # When / Then
                self.assertUnsafe(dict(enumerate(changes, 1)))
                self.assertEqual(self.states()[9], READY)

    def test_given_ignored_paths_in_a_repository_when_a_fix_changes_them_then_only_an_untracked_one_blocks_it(self):
        # Given
        files = {".gitignore": "*.log\n", "kept.log": "Tracked.\n", "notes.md": "Notes.\n"}
        folder = self.new_folder("tools", {**files, ".gitignore": ""})
        self.git(folder, "init", "-q", "-b", "main")
        fixtures.commit_all(self.sandbox, folder, "Start")
        folders.write_folder(folder, {".gitignore": "*.log\n"})
        self.configure(self.repo, folder)
        self.prepare({"new.log": "New.\n"}, 1, "tools", files)
        self.prepare({"kept.log": "Tracked, better.\n"}, 2, "tools")
        self.prepare({"new.log": "New.\n"}, 3)

        # When / Then
        self.assertEqual(self.states(), {1: UNSAFE, 2: READY, 3: READY})
        self.assertRefusedEverywhere(1)
        self.assertExit(self.on_terminal("apply", "2"), 0)
        self.assertEqual((folder / "kept.log").read_text(encoding="utf-8"), "Tracked, better.\n")

    def test_given_rules_that_come_to_ignore_a_path_when_applied_then_nothing_is_written(self):
        # Given a fix that was ready before git's own rules, outside the files the loop compares, changed.
        folder = self.without_origin("tools", {"notes.md": "Notes.\n"})
        self.configure(folder)
        self.prepare({"new.log": "New.\n", "notes.md": "Better.\n"}, 1, "tools", {"notes.md": "Notes.\n"})
        self.assertEqual(self.states(), {1: READY})
        (folder / ".git" / "info").mkdir(exist_ok=True)
        (folder / ".git" / "info" / "exclude").write_text("*.log\n", encoding="utf-8")
        before = folders.entries_of(folder, git=True)

        # When
        result = self.on_terminal("apply", "1")

        # Then the design doesn't say with which code it refuses.
        self.assertIn(result.returncode, (1, 2), result.stdout + result.stderr)
        self.assertIn("new.log", result.stdout + result.stderr)
        self.assertEqual(folders.entries_of(folder, git=True), before)
        self.assertNotEqual(self.item(1)["state"], "done")

    def test_given_names_that_differ_only_in_letter_case_when_listed_then_the_fix_is_ready_and_applies(self):
        """K33 compares names byte for byte."""
        # Given
        base = {**BASE_FILES, "docs/Guide.md": "Another guide.\n"}
        folders.write_folder(self.repo, {"docs/Guide.md": "Another guide.\n"})
        if len(list((self.repo / "docs").iterdir())) != 3:
            self.skipTest("this file system ignores letter case")
        self.take_snapshot(base)
        self.prepare(NOTES_FIX, 1)
        self.prepare({"docs/GUIDE.md": "A third guide.\n"}, 2)

        # When / Then
        self.assertEqual(self.states(), {1: READY, 2: READY})
        self.assertExit(self.on_terminal("apply", "1"), 0)
        self.assertEqual(folders.entries_of(self.repo), folders.as_entries({**base, **NOTES_FIX}))

    def test_given_ordinary_names_that_only_look_odd_when_listed_then_the_fix_is_ready_and_applies(self):
        # Given
        changes = {".github-notes.md": "x\n", "docs/a b\u00e9\t.md": "x\n", ".gitkeep": "", "environment.env.md": "x\n",
                   "docs/..hidden": "x\n", "-dash.md": "x\n"}
        self.prepare(changes)

        # When / Then
        self.assertEqual(self.states(), {1: READY})
        self.assertExit(self.on_terminal("apply", "1"), 0)
        self.assertEqual(folders.entries_of(self.repo), folders.as_entries({**BASE_FILES, **changes}))


if __name__ == "__main__":
    unittest.main()
