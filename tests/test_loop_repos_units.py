"""Tests of Release 4.3's rules on any git repo (K3, K5 and K8 in docs/design/improvement-loop-release-4.md) beyond the
acceptance rows R4-A33 to R4-A37: what `improve repos` and `repos remove` do when something can't be read or deleted,
and how ship prepares a fix by the kind of its repo.
"""

import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import PLUGIN_ROOT  # noqa: E402
from terminal import WaitingCommand, run_on_terminal  # noqa: E402
from test_loop_acceptance import BRANCH, IMPROVE, PLUGIN  # noqa: E402
from test_loop_items_acceptance import OTHER_PLUGIN, ItemsTestCase  # noqa: E402
from test_loop_units import commit_all, git, isolated_environment, load, make_temp_dir, write_manifests  # noqa: E402

NOT_CONFIGURED = [  # Release 6, section 3: the world's other entries.
    "In the marketplace as last fetched, but not added to the loop:",
    "  widget-plugin-extras  https://github.com/acme/widget-plugin-extras.git",
    "  other-plugin  https://github.com/acme/other-plugin.git",
    "To let the loop change one: git clone <address> <folder>, then improve repos add <folder>",
]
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

    def add(self, repo, typed="n\n"):
        command = [sys.executable, str(PLUGIN_ROOT / IMPROVE), "repos", "add", str(repo)]
        return run_on_terminal(command, self.sandbox.env(), self.sandbox.root, typed)

    def settings(self):
        return tomllib.loads((self.sandbox.state / "config.toml").read_text(encoding="utf-8"))

    def configured(self):
        return [Path(path) for path in self.settings()["repos"]]


class ReposAddTests(ReposTestCase):
    """K4."""

    def test_given_a_repo_of_each_kind_when_added_then_the_article_fits_the_kind(self):
        cases = {"an ordinary repo": {"README.md": "Notes.\n"}, "a skill repo": SKILL_FILE,
                 "a plugin repo": fixtures.manifests("sample", "1.0.0")}
        for number, (words, files) in enumerate(cases.items()):
            with self.subTest(words):
                repo = fixtures.create_checkout(self.sandbox, f"new-{number}", files)
                result = self.add(repo)
                self.assertIn(f"The loop may change {repo}, {words}. ", " ".join(result.stdout.split()), result.stderr)


class ReposListTests(ReposTestCase):
    """K3."""

    def test_given_repos_of_each_kind_when_listed_in_an_agent_session_then_each_has_its_line(self):
        # Given
        ordinary = fixtures.create_checkout(self.sandbox, "notes", {"README.md": "Notes.\n"})
        skill = fixtures.create_checkout(self.sandbox, "a-skill", SKILL_FILE)
        self.sandbox.write_config([self.repo, ordinary, skill], self.marketplace)

        # When / Then
        result = self.improve("repos", CLAUDECODE="1")
        self.assertEqual(result.stdout.splitlines(), [
            f"{PLUGIN}  plugin  {self.repo}", f"notes  ordinary  {ordinary}", f"a-skill  skill  {skill}",
            *NOT_CONFIGURED])

    def test_given_a_repo_that_cannot_be_read_when_listed_then_its_line_says_so_and_the_others_stay(self):
        # Given
        gone = fixtures.create_checkout(self.sandbox, "gone", {"README.md": "Gone.\n"})
        self.sandbox.write_config([gone, self.repo], self.marketplace)
        gone.rename(gone.with_name("moved"))

        # When
        lines = self.repos_lines()

        # Then
        added = [line.split("  ")[0] for line in NOT_CONFIGURED]
        self.assertEqual(sorted(lines), sorted({"gone", PLUGIN, *added}))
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
        self.assertGreaterEqual(len(self.listed()), 2)
        kept_refs = self.quarantined(OTHER_PLUGIN)
        kept_items = {number: item for number, item in self.items().items() if item["repo"] == OTHER_PLUGIN}

        # When
        result = self.remove(self.repo)

        # Then
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.items(), kept_items)
        self.assertEqual((self.quarantined(), self.quarantined(OTHER_PLUGIN)), ({}, kept_refs))
        settings = self.settings()
        self.assertEqual((settings["repos"], list(settings["repo"])), ([str(other)], [str(other)]))
        self.assertEqual((settings["marketplace"], settings["model"]), (str(self.marketplace), "a-model"))

    def refs_of(self, repo):
        listing = fixtures.git(self.sandbox, repo, "for-each-ref", "--format=%(refname)")
        return set(listing.split("\n")) - {""}

    def test_given_a_linked_worktree_whose_name_begins_alike_when_a_repo_is_removed_then_what_is_its_own_stays(self):
        """A checkout and its worktree share their refs, so only the name in a ref tells whose it is."""
        # Given
        other = self.repo.with_name(f"{PLUGIN}-two")
        fixtures.git(self.sandbox, self.repo, "worktree", "add", "-q", "--detach", str(other))
        self.sandbox.write_config([self.repo, other], self.marketplace)
        sha = fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH)
        staged = {repo.name: {f"{fixtures.INCOMING}/{run}/{repo.name}/{suffix}" for run, suffix in
                              (("run-1", "fix"), (PLUGIN, "fix"), ("run-2", PLUGIN), ("run-3", f"{PLUGIN}/fix"))}
                  for repo in (self.repo, other)}
        others = {f"{fixtures.QUARANTINE}/{other.name}/fix", *staged[other.name]}
        for ref in others | staged[PLUGIN]:
            fixtures.git(self.sandbox, self.repo, "update-ref", ref, sha)
        self.seed()
        self.seed(other.name)
        before = self.refs_of(self.repo)
        kept_items = {number: item for number, item in self.items().items() if item["repo"] == other.name}

        # When
        result = self.remove(self.repo)

        # Then
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        own = {fixtures.quarantine_ref(PLUGIN, BRANCH), *staged[PLUGIN]}
        self.assertEqual(self.refs_of(self.repo), before - own)
        self.assertEqual(self.items(), kept_items)
        self.assertEqual(self.configured(), [other])

    def test_given_a_symbolic_ref_among_the_loops_when_removed_then_the_branch_it_names_stays(self):
        # Given
        for number, ref in enumerate((f"{fixtures.QUARANTINE}/{PLUGIN}/linked",
                                      f"{fixtures.INCOMING}/run-1/{PLUGIN}/linked")):
            fixtures.git(self.sandbox, self.repo, "branch", f"topic-{number}", "HEAD")
            fixtures.git(self.sandbox, self.repo, "symbolic-ref", ref, f"refs/heads/topic-{number}")

        # When
        result = self.remove(self.repo)

        # Then
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        left = self.refs_of(self.repo)
        self.assertLessEqual({"refs/heads/topic-0", "refs/heads/topic-1"}, left)
        self.assertEqual([ref for ref in left if "improvement-loop" in ref], [])

    def test_given_a_damaged_git_folder_inside_another_repository_when_removed_then_that_ones_refs_stay(self):
        # Given a checkout whose .git git doesn't take for one, so that git reads the repository above it
        inner = self.repo / "inner"
        (inner / ".git").mkdir(parents=True)
        self.sandbox.write_config([self.repo, inner], self.marketplace)
        fixtures.git(self.sandbox, self.repo, "update-ref", f"{fixtures.QUARANTINE}/inner/fix", "HEAD")
        before = self.refs_of(self.repo)

        # When
        result = self.remove(inner)

        # Then
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"; couldn't delete its branches in {inner}", result.stdout)
        self.assertEqual((self.refs_of(self.repo), self.configured()), (before, [self.repo]))

    @unittest.skipIf(os.geteuid() == 0, "root reads every folder")
    def test_given_a_checkout_under_a_folder_that_cannot_be_read_when_removed_then_the_line_says_so(self):
        # Given
        folder = self.repo.parent
        folder.chmod(0)
        self.addCleanup(folder.chmod, 0o755)

        # When
        result = self.remove(self.repo)

        # Then
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, rf"(?m)^removed {PLUGIN}; deleted 1 items?; couldn't delete its branches in "
                                        rf"{self.repo}$")
        self.assertEqual((self.items(), self.configured()), ({}, []))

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

    def replace_item(self):
        """Put another item in the place of the repo's only one, under the next number."""
        path = self.sandbox.state / "state.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        (item,) = document["items"].values()
        number = document["next_id"]
        document["items"] = {str(number): {**item, "id": number, "token": f"{number:08x}"}}
        document["next_id"] = number + 1
        path.write_text(json.dumps(document), encoding="utf-8")

    def replace_branch(self):
        """Put another quarantine ref, of the same commit, in the place of the repo's only one."""
        sha = fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH)
        fixtures.set_quarantine_ref(self.sandbox, PLUGIN, f"{BRANCH}-other", sha)
        fixtures.delete_quarantine_ref(self.sandbox, PLUGIN, BRANCH)

    def assertStopsWhenReplaced(self, replace):
        """What the question counted is replaced while it waits, so its counts are still right: nothing is deleted."""
        # Given
        command = [sys.executable, str(PLUGIN_ROOT / IMPROVE), "repos", "remove", str(self.repo)]
        waiting = WaitingCommand(command, self.sandbox.env(), self.sandbox.root)
        self.addCleanup(waiting.close)
        self.assertTrue(waiting.wait_for("[y/N]"), waiting.shown())
        before = (self.items(), self.quarantined())
        replace()
        after = (self.items(), self.quarantined())
        self.assertNotEqual(after, before)
        self.assertEqual([len(part) for part in after], [1, 1])

        # When
        result = waiting.answer("y\n")

        # Then
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(result.stderr.strip(), f"{PLUGIN} changed while this waited; run it again")
        self.assertEqual((self.items(), self.quarantined()), after)
        self.assertEqual(self.configured(), [self.repo])

    def test_given_an_item_replaced_while_the_question_waits_when_answered_then_nothing_is_deleted(self):
        self.assertStopsWhenReplaced(self.replace_item)

    def test_given_a_branch_replaced_while_the_question_waits_when_answered_then_nothing_is_deleted(self):
        self.assertStopsWhenReplaced(self.replace_branch)

    def test_given_a_ref_git_does_not_delete_when_removed_then_the_repo_stays_until_it_does(self):
        lock = self.repo / ".git" / f"{fixtures.quarantine_ref(PLUGIN, BRANCH)}.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.touch()
        self.assertStopsThenFinishes(lock.unlink)


class DismissedRefTests(ReposTestCase):
    """K5: a dismissed fix loses its own ref, and never what a symbolic ref points to."""

    def test_given_a_symbolic_quarantine_ref_when_its_item_is_dismissed_then_the_branch_it_names_stays(self):
        # Given
        self.prepared_branch()
        ref, sha = fixtures.quarantine_ref(PLUGIN, BRANCH), fixtures.quarantine_sha(self.sandbox, PLUGIN, BRANCH)
        fixtures.git(self.sandbox, self.repo, "branch", "topic", sha)
        fixtures.git(self.sandbox, self.repo, "symbolic-ref", ref, "refs/heads/topic")
        number = self.only_listed_item()["id"]

        # When
        self.dismiss(number)
        self.listed()

        # Then
        self.assertEqual(self.quarantined(), {})
        self.assertEqual(fixtures.ref_sha(self.sandbox, self.repo, "refs/heads/topic"), sha)


class RemovalLockTests(unittest.TestCase):
    """K5: `commands.remove_repo(state, path)` waits for a short `cleanup` that holds the run lock, and for nothing
    else."""

    def test_given_a_holder_of_the_run_lock_when_a_repo_is_removed_then_only_a_cleanup_is_waited_for(self):
        for what, code in (("cleanup", 0), ("review", 3), ("ship", 3)):
            with self.subTest(holder=what):
                # Given a holder that ends as soon as the removal has found the lock taken
                state = make_temp_dir(self)
                isolated_environment(self, state)
                common, config, commands = load("common"), load("config"), load("commands")
                path = state / "config.toml"
                path.write_text(config.dump(config.with_install({}, [str(state / "gone")], None)), encoding="utf-8")
                holder = common.acquire_worker_lock(state, what, "user")
                self.addCleanup(holder.close)
                flock, refused = fcntl.flock, []

                def flock_then_end(*arguments):
                    try:
                        return flock(*arguments)
                    except BlockingIOError:
                        refused.append(arguments)
                        holder.close()
                        raise

                # When
                with mock.patch.object(common.fcntl, "flock", flock_then_end), \
                        mock.patch.object(commands, "at_terminal", return_value=True), \
                        mock.patch.object(commands, "confirmed", return_value=True), \
                        contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    result = commands.remove_repo(state, str(state / "gone"))

                # Then
                self.assertNotEqual(refused, [])
                self.assertEqual(result, code)
                left = tomllib.loads(path.read_text(encoding="utf-8"))["repos"]
                self.assertEqual(left, [] if code == 0 else [str(state / "gone")])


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
        git(repo, "config", "user.name", "Test")
        git(repo, "config", "user.email", "test@example.com")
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
            prepared, tests = load("improve").prepare_branch(repo, self.BRANCH, head, "Fix for an item")
        except load("checks").ShipFailure as refused:
            return f"refused: {refused}"
        # These repos have no tests/ folder, which N1 of Release 5 counts as zero.
        self.assertEqual(tests, 0)
        return prepared

    def tree(self, repo, commit):
        return self.read(repo, "rev-parse", f"{commit}^{{tree}}")

    def test_given_a_repo_without_a_manifest_when_prepared_then_the_fix_is_pushed_as_it_is(self):
        fixes = {"an edit": {"README.md": "Fixed.\n"}, "a new manifest without a version": {"plugin.json": "{}\n"},
                 "a new manifest that is not JSON": {".claude-plugin/plugin.json": "none\n"}}
        for kind, base in {"ordinary": {}, "skill": SKILL_FILE}.items():
            for name, files in fixes.items():
                with self.subTest(kind=kind, fix=name):
                    repo = self.make_repo(f"{kind}-{name.replace(' ', '-')}", {"README.md": "Base.\n", **base})
                    fixtures.write_files(repo, files)
                    commit_all(repo, "Fix")
                    self.assertEqual(self.tree(repo, self.prepared(repo)), self.tree(repo, "HEAD"))

    def test_given_a_plugin_whose_fix_deletes_its_manifests_when_prepared_then_the_manifest_check_still_runs(self):
        repo = self.make_repo("plugin", {"README.md": "Base.\n", **fixtures.manifests("sample", "1.0.0")})
        write_manifests(repo, None, None)
        commit_all(repo, "Fix")
        self.assertIn("refused: manifest check failed: ", self.prepared(repo))

    def test_given_an_ordinary_repo_whose_fix_links_a_manifests_name_when_shipped_then_no_manifest_check_runs(self):
        # Given
        repo, improve = self.make_repo("linked", {"README.md": "Base.\n"}), load("improve")
        (repo / "plugin.json").symlink_to("README.md")
        commit_all(repo, "Fix")
        git(repo, "update-ref", fixtures.quarantine_ref(repo.name, self.BRANCH), "HEAD")

        # When
        with mock.patch.object(improve, "takes_github_path", return_value=False), \
                mock.patch.object(improve.shiplog, "stop_if_dismissed"), \
                mock.patch.object(improve.shiplog, "item_number", return_value=1), \
                mock.patch.object(improve, "require_pushable"), \
                mock.patch.object(improve, "push_fix", return_value=""), \
                mock.patch.object(improve, "finish_pushed", return_value="pushed"):
            try:
                outcome = improve.ship_ready(repo, self.BRANCH, None)
            except load("checks").ShipFailure as refused:
                outcome = f"refused: {refused}"

        # Then
        self.assertEqual(outcome, "pushed")
        self.assertEqual(self.tree(repo, self.prepared(repo)), self.tree(repo, "HEAD"))

    def test_given_an_ordinary_repo_with_a_conflict_in_a_manifests_name_when_prepared_then_it_is_like_any_other(self):
        # Given a base that drops a file the fix changes, and so holds no manifest
        repo = self.make_repo("conflict", {"README.md": "Base.\n", **fixtures.manifests("sample", "1.0.0")})
        git(repo, "checkout", "-q", "-b", "fix")
        write_manifests(repo, "1.0.1", "1.0.1")
        commit_all(repo, "Fix")
        git(repo, "checkout", "-q", "main")
        write_manifests(repo, None, None)
        commit_all(repo, "No plugin any more")
        git(repo, "push", "-q", "origin", "main")
        git(repo, "checkout", "-q", "fix")

        # When / Then
        self.assertRegex(self.prepared(repo), r"^refused: rebase onto origin/main failed "
                                              r"\(conflicts: .*plugin\.json.*\); rebase aborted: ")


class RefHelperTests(unittest.TestCase):
    """K5: whose refs a folder's are, and what deleting one reaches."""

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.repo = self.make_repo(self.root / "outer")

    def make_repo(self, path):
        path.mkdir()
        git(path, "init", "-q", "-b", "main")
        commit_all(path, "Base")
        return path

    def refs(self):
        return subprocess.run(["git", "-C", str(self.repo), "for-each-ref", "--format=%(refname)"], check=True,
                              capture_output=True, text=True, timeout=30).stdout.split()

    def test_given_a_folder_when_asked_whether_it_is_a_checkout_of_its_own_then_git_has_to_read_it_as_one(self):
        worktree, link = self.root / "worktree", self.root / "link"
        git(self.repo, "worktree", "add", "-q", "--detach", str(worktree))
        link.symlink_to(self.repo)
        own = {"a checkout": self.repo, "one inside another": self.make_repo(self.repo / "inner"),
               "a linked worktree": worktree, "one reached through a link": link}
        damaged = self.make_repo(self.repo / "damaged")
        (damaged / ".git" / "HEAD").unlink()
        (self.repo / "folder").mkdir()
        others = {"a damaged one": damaged, "a folder in a checkout": self.repo / "folder",
                  "nothing": self.root / "none"}
        for expected, folders in ((True, own), (False, others)):
            for name, folder in folders.items():
                with self.subTest(name):
                    self.assertIs(load("refs").is_own_checkout(folder), expected)

    def test_given_a_symbolic_staging_ref_when_staging_is_deleted_then_the_branch_it_names_stays(self):
        git(self.repo, "branch", "topic")
        git(self.repo, "symbolic-ref", f"{fixtures.INCOMING}/run-1/outer/fix", "refs/heads/topic")
        load("refs").delete_staging(self.repo, "run-1")
        self.assertEqual(self.refs(), ["refs/heads/main", "refs/heads/topic"])

    def test_given_a_symbolic_quarantine_ref_when_a_shipped_fixs_ref_is_deleted_then_the_branch_it_names_stays(self):
        git(self.repo, "branch", "topic")
        git(self.repo, "symbolic-ref", f"{fixtures.QUARANTINE}/outer/fix", "refs/heads/topic")
        self.assertIsNone(load("improve").delete_quarantine_ref(self.repo, "auto-improve/fix"))
        self.assertEqual(self.refs(), ["refs/heads/main", "refs/heads/topic"])


if __name__ == "__main__":
    unittest.main()
