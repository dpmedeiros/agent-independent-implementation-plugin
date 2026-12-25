"""Tests of Release 4.3's rules on any git repo (K3, K5 and K8 in docs/design/improvement-loop-release-4.md) beyond the
acceptance rows R4-A33 to R4-A37: what `improve repos` and `repos remove` do when something can't be read or deleted,
and how ship prepares a fix by the kind of its repo.
"""

import os
from pathlib import Path
import subprocess
import sys
import tomllib
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT  # noqa: E402
from terminal import run_on_terminal  # noqa: E402
from test_loop_acceptance import BRANCH, IMPROVE, PLUGIN  # noqa: E402
from test_loop_items_acceptance import OTHER_PLUGIN, ItemsTestCase  # noqa: E402
from test_loop_units import commit_all, git, isolated_environment, load, make_temp_dir, write_manifests  # noqa: E402

SKILL_FILE = {"SKILL.md": "---\nname: s\n---\n"}


class ReposTestCase(ItemsTestCase):
    def repos_lines(self, **env):
        """The lines `improve repos` prints, by the name each starts with."""
        result = self.improve("repos", **env)
        self.assertNotIn("Traceback", result.stderr)
        self.assertNotIn("unknown argument", result.stderr)
        return {line.split("  ")[0]: line for line in result.stdout.splitlines()}

    def remove(self, repo, typed="y\n", **env):
        """Run `improve repos remove` as a person at a terminal does."""
        command = [sys.executable, str(PLUGIN_ROOT / IMPROVE), "repos", "remove", str(repo)]
        result = run_on_terminal(command, self.sandbox.env(**env), self.sandbox.root, typed)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertNotIn("unknown argument", result.stderr)
        return result

    def settings(self):
        return tomllib.loads((self.sandbox.state / "config.toml").read_text(encoding="utf-8"))

    def configured(self):
        return [Path(path) for path in self.settings()["repos"]]


class ReposListTests(ReposTestCase):
    """K3."""

    def test_given_repos_of_each_kind_when_listed_in_an_agent_session_then_each_has_its_line(self):
        # Given
        ordinary = fixtures.create_checkout(self.sandbox, "notes", {"README.md": "Notes.\n"})
        skill = fixtures.create_checkout(self.sandbox, "a-skill", SKILL_FILE)
        self.sandbox.write_config([self.repo, ordinary, skill], self.marketplace)

        # When / Then
        self.assertEqual(list(self.repos_lines(CLAUDECODE="1").values()), [
            f"{PLUGIN}  plugin  {self.repo}", f"notes  ordinary  {ordinary}", f"a-skill  skill  {skill}"])

    def test_given_a_repo_that_cannot_be_read_when_listed_then_its_line_says_so_and_the_others_stay(self):
        # Given
        gone = fixtures.create_checkout(self.sandbox, "gone", {"README.md": "Gone.\n"})
        self.sandbox.write_config([gone, self.repo], self.marketplace)
        gone.rename(gone.with_name("moved"))

        # When
        lines = self.repos_lines()

        # Then
        self.assertEqual(sorted(lines), ["gone", PLUGIN])
        self.assertRegex(lines["gone"], rf"{gone}; can't be read: \S")
        self.assertEqual(lines[PLUGIN], f"{PLUGIN}  plugin  {self.repo}")


class ReposRemoveTests(ReposTestCase):
    """K5."""

    def setUp(self):
        super().setUp()
        self.prepared_branch()
        self.assertEqual(len(self.listed()), 1)

    def test_given_an_agent_session_or_no_terminal_when_a_removal_is_asked_for_then_it_exits_2(self):
        before = (self.settings(), self.items(), self.quarantined())
        with self.subTest("an agent session"):
            self.assertEqual(self.remove(self.repo, CLAUDECODE="1").returncode, 2)
        with self.subTest("no terminal"):
            result = self.improve("repos", "remove", str(self.repo))
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("unknown argument", result.stderr)
        self.assertEqual((self.settings(), self.items(), self.quarantined()), before)

    def test_given_another_repo_when_one_is_removed_then_everything_of_the_other_stays(self):
        # Given
        other = self.add_other_plugin()
        self.prepare_other_branch()
        self.sandbox.write_config([self.repo, other], self.marketplace, model="a-model")
        for repo in (self.repo, other):
            fixtures.write_published_entry(self.sandbox, repo, f"auto-improve/{repo.name}-pushed", "a" * 40)
        self.assertGreaterEqual(len(self.listed()), 2)
        kept_refs = self.quarantined(OTHER_PLUGIN)
        kept_items = {number: item for number, item in self.items().items() if item["repo"] == OTHER_PLUGIN}

        # When
        result = self.remove(self.repo)

        # Then
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.items(), kept_items)
        self.assertEqual((self.quarantined(), self.quarantined(OTHER_PLUGIN)), ({}, kept_refs))
        self.assertEqual([entry["repo"] for entry in fixtures.read_published(self.sandbox).values()], [str(other)])
        settings = self.settings()
        self.assertEqual((settings["repos"], list(settings["repo"])), ([str(other)], [str(other)]))
        self.assertEqual((settings["marketplace"], settings["model"]), (str(self.marketplace), "a-model"))

    def test_given_no_default_branch_when_removed_then_its_branches_are_counted_and_deleted(self):
        # Given a checkout whose refs can be listed and whose default branch is missing
        fixtures.git(self.sandbox, self.repo, "update-ref", "-d", "refs/remotes/origin/main")

        # When
        result = self.remove(self.repo)

        # Then
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, rf"Remove {PLUGIN} and delete the loop's 1 items? and 1 branch(es)? for it\?")
        self.assertRegex(result.stdout, rf"(?m)^removed {PLUGIN}; deleted 1 items? and 1 branch(es)?$")
        self.assertEqual((self.quarantined(), self.items(), self.configured()), ({}, {}, []))

    def assertStopsThenFinishes(self, repair):
        """The removal exits 1 with the repo still configured and its item kept, and the next one finishes."""
        # When
        result = self.remove(self.repo)

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertNotIn(f"removed {PLUGIN};", result.stdout)
        self.assertEqual(self.configured(), [self.repo])
        self.assertEqual(len(self.items()), 1)

        # When what stopped it is gone
        repair()
        result = self.remove(self.repo)

        # Then
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.quarantined(), self.items(), self.configured()), ({}, {}, []))

    def test_given_a_published_file_that_does_not_parse_when_removed_then_the_repo_stays_until_it_does(self):
        path = self.sandbox.state / "published.json"
        path.write_text("{", encoding="utf-8")
        self.assertStopsThenFinishes(path.unlink)
        self.assertFalse(path.exists())

    def test_given_a_ref_git_does_not_delete_when_removed_then_the_repo_stays_until_it_does(self):
        lock = self.repo / ".git" / f"{fixtures.quarantine_ref(PLUGIN, BRANCH)}.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.touch()
        self.assertStopsThenFinishes(lock.unlink)


class PrepareByKindTests(unittest.TestCase):
    """K8: improve.prepare_branch(repo, branch, commit) judges the kind at the base."""

    BRANCH = "auto-improve/sample-1"

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        for name in ("GIT_AUTHOR", "GIT_COMMITTER"):
            os.environ.update({f"{name}_NAME": "Test", f"{name}_EMAIL": "test@example.com"})

    def make_repo(self, name, files):
        """A checkout of a local origin whose main holds these files. Return it and the base's id."""
        repo, origin = self.root / name, self.root / f"{name}.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, timeout=30)
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        fixtures.write_files(repo, files)
        commit_all(repo, "Base")
        git(repo, "remote", "add", "origin", str(origin))
        git(repo, "push", "-q", "-u", "origin", "main")
        return repo

    def read(self, repo, *arguments):
        return subprocess.run(["git", "-C", str(repo), *arguments], check=True, capture_output=True, text=True,
                              timeout=30).stdout.strip()

    def prepared(self, repo):
        """Prepare the checkout's HEAD as ship does, and return the commit, or the reason ship gives."""
        head = self.read(repo, "rev-parse", "HEAD")
        try:
            return load("improve").prepare_branch(repo, self.BRANCH, head)
        except load("checks").ShipFailure as refused:
            return f"refused: {refused}"

    def test_given_a_repo_without_a_manifest_when_prepared_then_the_fix_is_pushed_as_it_is(self):
        fixes = {"an edit": {"README.md": "Fixed.\n"}, "a new manifest without a version": {"plugin.json": "{}\n"},
                 "a new manifest that is not JSON": {".claude-plugin/plugin.json": "none\n"}}
        for kind, base in {"ordinary": {}, "skill": SKILL_FILE}.items():
            for name, files in fixes.items():
                with self.subTest(kind=kind, fix=name):
                    repo = self.make_repo(f"{kind}-{name.replace(' ', '-')}", {"README.md": "Base.\n", **base})
                    fixtures.write_files(repo, files)
                    commit_all(repo, "Fix")
                    self.assertEqual(self.prepared(repo), self.read(repo, "rev-parse", "HEAD"))

    def test_given_a_plugin_whose_fix_deletes_its_manifests_when_prepared_then_the_manifest_check_still_runs(self):
        repo = self.make_repo("plugin", {"README.md": "Base.\n", **fixtures.manifests("sample", "1.0.0")})
        write_manifests(repo, None, None)
        commit_all(repo, "Fix")
        self.assertIn("refused: manifest check failed: ", self.prepared(repo))


if __name__ == "__main__":
    unittest.main()
