"""The review policy resolver layers a committed project file over a user file and names each value's source."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills/code-review/scripts/review_policy.py"
PROJECT_FILE = ".agents/independent-implementation.json"
DEFAULT_USER_FILE = "~/.agents/independent-implementation.json"
EXAMPLE_FILE = Path(__file__).resolve().parents[1] / "docs/examples/independent-implementation.json"
REVIEW_TYPES = ("design", "implementation", "integration", "security")
SOURCES = ("project", "user", "default")
MAXIMUM_BYTES = 65536
RESOLVED_KEYS = {"status", "network", "max_reviews", "project_file", "user_file"}
DEFAULT_NETWORK = {"value": "strict", "source": "default"}
DEFAULT_MAXIMUMS = {review_type: {"value": 2, "source": "default"} for review_type in REVIEW_TYPES}


def policy(network=None, **maximums):
    """Return the text of a valid policy file that sets only the given keys."""
    review = {}
    if network is not None:
        review["network"] = network
    if maximums:
        review["max_reviews"] = maximums
    return json.dumps({"review": review})


def project_file(rev, commit, present):
    return {"path": PROJECT_FILE, "rev": rev, "commit": commit, "present": present}


def padded_policy(size):
    """Return a valid policy file of exactly `size` bytes."""
    text = policy(network="web")
    return text + " " * (size - len(text.encode("utf-8")))


def snapshot(folder):
    return {
        str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None
        for path in folder.rglob("*")
    }


# Each entry is (name, file content, substrings that some reported problem must contain).
INVALID_FILES = (
    ("empty file", b"", ()),
    ("not JSON", b"{review: web}", ()),
    ("truncated JSON", b'{"review": {"network": "web"}', ()),
    ("not UTF-8", b'{"review": {"network": "w\xff\xfeb"}}', ()),
    ("top level array", b"[]", ()),
    ("top level string", b'"strict"', ()),
    ("top level number", b"2", ()),
    ("top level null", b"null", ()),
    ("unknown top-level key", b'{"review": {}, "extra_top": 1}', ("extra_top",)),
    ("review is a string", b'{"review": "web"}', ()),
    ("review is an array", b'{"review": []}', ()),
    ("review is null", b'{"review": null}', ()),
    ("unknown review key", b'{"review": {"reviewers": 3}}', ("reviewers",)),
    ("unknown network value", b'{"review": {"network": "open"}}', ()),
    ("network in another case", b'{"review": {"network": "Web"}}', ()),
    ("network is a number", b'{"review": {"network": 1}}', ()),
    ("network is null", b'{"review": {"network": null}}', ()),
    ("max_reviews is a number", b'{"review": {"max_reviews": 3}}', ()),
    ("max_reviews is an array", b'{"review": {"max_reviews": [3]}}', ()),
    ("unknown review type", b'{"review": {"max_reviews": {"performance": 2}}}', ("performance",)),
    ("maximum of zero", b'{"review": {"max_reviews": {"integration": 0}}}', ("integration",)),
    ("maximum of seven", b'{"review": {"max_reviews": {"design": 7}}}', ("design",)),
    ("negative maximum", b'{"review": {"max_reviews": {"security": -1}}}', ("security",)),
    ("maximum is true", b'{"review": {"max_reviews": {"design": true}}}', ()),
    ("maximum is a float", b'{"review": {"max_reviews": {"design": 2.0}}}', ()),
    ("maximum is a string", b'{"review": {"max_reviews": {"design": "2"}}}', ()),
    ("maximum is null", b'{"review": {"max_reviews": {"design": null}}}', ()),
    ("duplicate top-level key", b'{"review": {}, "review": {}}', ()),
    ("duplicate review key", b'{"review": {"network": "web", "network": "web"}}', ()),
    ("duplicate review type", b'{"review": {"max_reviews": {"design": 3, "design": 3}}}', ()),
    ("one byte over the size limit", padded_policy(MAXIMUM_BYTES + 1).encode("utf-8"), ()),
)


class ReviewPolicyTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.folder = Path(temporary.name).resolve()
        self.home = self.folder / "home"
        self.repo = self.folder / "repo"
        self.elsewhere = self.folder / "elsewhere"
        self.user_file = self.folder / "user" / "policy.json"
        for directory in (self.home, self.repo, self.elsewhere, self.user_file.parent):
            directory.mkdir()

        # Drop inherited Git settings so the developer's configuration and repository cannot affect a run.
        self.environment = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
        self.environment.update(
            HOME=str(self.home), XDG_CONFIG_HOME=str(self.home), GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1", GIT_CEILING_DIRECTORIES=str(self.folder),
            GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid",
        )
        self.git("init", "--quiet", "--initial-branch=main")
        self.commit_all("start")

    def git(self, *arguments):
        completed = subprocess.run(
            ["git", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *arguments], cwd=self.repo,
            env=self.environment, check=True, capture_output=True, text=True, timeout=30,
        )
        return completed.stdout

    def commit_all(self, message):
        self.git("add", "--all")
        self.git("commit", "--quiet", "--allow-empty", f"--message={message}")
        return self.git("rev-parse", "HEAD").strip()

    def write_project_file(self, content):
        path = self.repo / PROJECT_FILE
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))

    def commit_project_file(self, content):
        self.write_project_file(content)
        return self.commit_all("policy")

    def write_user_file(self, content):
        self.user_file.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))

    def run_script(self, *arguments, environment=None, cwd=None):
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *arguments], cwd=cwd or self.elsewhere,
            env=environment or self.environment, capture_output=True, text=True, timeout=30,
        )

    def run_policy(self, rev=None, project_root=None, user_file=None):
        arguments = ["--project-root", str(project_root or self.repo)]
        if rev is not None:
            arguments += ["--rev", rev]
        arguments += ["--user-file", str(user_file or self.user_file)]
        return self.run_script(*arguments)

    def parse(self, completed):
        """Return the one JSON object on stdout, checking the parts of its shape that every outcome shares."""
        try:
            output = json.loads(completed.stdout)
        except json.JSONDecodeError:
            self.fail(f"stdout is not one JSON document: {completed.stdout!r}\nstderr: {completed.stderr}")
        self.assertIsInstance(output, dict)

        self.assertEqual(set(output["network"]), {"value", "source"})
        self.assertIn(output["network"]["value"], ("strict", "web"))
        self.assertIn(output["network"]["source"], SOURCES)
        self.assertEqual(set(output["max_reviews"]), set(REVIEW_TYPES))
        for review_type in REVIEW_TYPES:
            maximum = output["max_reviews"][review_type]
            self.assertEqual(set(maximum), {"value", "source"})
            self.assertIs(type(maximum["value"]), int)
            self.assertIn(maximum["source"], SOURCES)

        self.assertEqual(set(output["project_file"]), {"path", "rev", "commit", "present"})
        self.assertEqual(output["project_file"]["path"], PROJECT_FILE)
        self.assertIs(type(output["project_file"]["present"]), bool)
        self.assertEqual(set(output["user_file"]), {"path", "present"})
        user_path = output["user_file"]["path"]
        self.assertTrue(user_path == DEFAULT_USER_FILE or os.path.isabs(user_path), user_path)
        self.assertIs(type(output["user_file"]["present"]), bool)
        return output

    def resolved(self, completed):
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        output = self.parse(completed)
        # "evals" is checked by test_review_policy_evals.py.
        self.assertEqual(set(output) - {"evals"}, RESOLVED_KEYS)
        self.assertEqual(output["status"], "resolved")
        return output

    def invalid(self, completed):
        """Check that nothing from any file was used, and return the reported issues."""
        self.assertEqual(completed.returncode, 2, completed.stdout + completed.stderr)
        output = self.parse(completed)
        self.assertEqual(set(output) - {"evals"}, RESOLVED_KEYS | {"issues"})
        self.assertEqual(output["status"], "invalid")
        self.assertEqual(output["network"], DEFAULT_NETWORK)
        self.assertEqual(output["max_reviews"], DEFAULT_MAXIMUMS)

        issues = output["issues"]
        self.assertIsInstance(issues, list)
        self.assertTrue(issues)
        for issue in issues:
            self.assertEqual(set(issue), {"file", "problem"})
            self.assertIn(issue["file"], ("project", "user"))
            self.assertIsInstance(issue["problem"], str)
            self.assertTrue(issue["problem"].strip())
        return issues

    def assert_mentions(self, issues, substring):
        problems = [issue["problem"] for issue in issues]
        mentioned = any(substring in problem for problem in problems)
        self.assertTrue(mentioned, f"no problem mentions {substring!r}: {problems}")


class ResolutionTest(ReviewPolicyTestCase):
    def test_no_files_gives_the_defaults(self):
        head = self.git("rev-parse", "HEAD").strip()

        output = self.resolved(self.run_policy(rev="HEAD"))
        output.pop("evals", None)

        self.assertEqual(output, {
            "status": "resolved",
            "network": DEFAULT_NETWORK,
            "max_reviews": DEFAULT_MAXIMUMS,
            "project_file": project_file("HEAD", head, False),
            "user_file": {"path": str(self.user_file), "present": False},
        })

    def test_user_file_alone_sets_its_keys(self):
        self.write_user_file(policy(network="web", design=4))

        output = self.resolved(self.run_policy(rev="HEAD"))

        self.assertEqual(output["network"], {"value": "web", "source": "user"})
        self.assertEqual(output["max_reviews"], {**DEFAULT_MAXIMUMS, "design": {"value": 4, "source": "user"}})
        self.assertEqual(output["user_file"], {"path": str(self.user_file), "present": True})
        self.assertIs(output["project_file"]["present"], False)

    def test_project_file_alone_sets_its_keys(self):
        commit = self.commit_project_file(policy(network="web", integration=3))

        output = self.resolved(self.run_policy(rev="HEAD"))

        self.assertEqual(output["network"], {"value": "web", "source": "project"})
        self.assertEqual(output["max_reviews"], {**DEFAULT_MAXIMUMS, "integration": {"value": 3, "source": "project"}})
        self.assertEqual(output["project_file"], project_file("HEAD", commit, True))
        self.assertEqual(output["user_file"], {"path": str(self.user_file), "present": False})

    def test_each_key_comes_from_the_project_file_before_the_user_file(self):
        self.commit_project_file(policy(network="strict", security=5))
        self.write_user_file(policy(network="web", design=3, security=1))

        output = self.resolved(self.run_policy(rev="HEAD"))

        self.assertEqual(output["network"], {"value": "strict", "source": "project"})
        self.assertEqual(output["max_reviews"], {
            "design": {"value": 3, "source": "user"},
            "implementation": {"value": 2, "source": "default"},
            "integration": {"value": 2, "source": "default"},
            "security": {"value": 5, "source": "project"},
        })
        self.assertIs(output["project_file"]["present"], True)
        self.assertIs(output["user_file"]["present"], True)

    def test_a_file_value_equal_to_the_default_still_names_its_file(self):
        self.write_user_file(policy(network="strict", implementation=2))

        output = self.resolved(self.run_policy(rev="HEAD"))

        self.assertEqual(output["network"], {"value": "strict", "source": "user"})
        self.assertEqual(output["max_reviews"]["implementation"], {"value": 2, "source": "user"})

    def test_files_that_set_nothing_are_valid(self):
        for content in ("{}", '{"review": {}}', '{"review": {"max_reviews": {}}}'):
            with self.subTest(content=content):
                self.commit_project_file(content)
                self.write_user_file(content)

                output = self.resolved(self.run_policy(rev="HEAD"))

                self.assertEqual(output["network"], DEFAULT_NETWORK)
                self.assertEqual(output["max_reviews"], DEFAULT_MAXIMUMS)
                self.assertIs(output["project_file"]["present"], True)
                self.assertIs(output["user_file"]["present"], True)

    def test_maximums_of_one_and_six_are_valid(self):
        self.commit_project_file(policy(design=1, implementation=6))
        self.write_user_file(policy(integration=6, security=1))

        output = self.resolved(self.run_policy(rev="HEAD"))

        self.assertEqual(output["max_reviews"], {
            "design": {"value": 1, "source": "project"},
            "implementation": {"value": 6, "source": "project"},
            "integration": {"value": 6, "source": "user"},
            "security": {"value": 1, "source": "user"},
        })

    def test_a_file_of_exactly_the_size_limit_is_valid(self):
        content = padded_policy(MAXIMUM_BYTES)
        self.assertEqual(len(content.encode("utf-8")), MAXIMUM_BYTES)

        with self.subTest(file="user"):
            self.write_user_file(content)
            self.assertEqual(self.resolved(self.run_policy(rev="HEAD"))["network"], {"value": "web", "source": "user"})

        with self.subTest(file="project"):
            self.user_file.unlink()
            self.commit_project_file(content)
            output = self.resolved(self.run_policy(rev="HEAD"))
            self.assertEqual(output["network"], {"value": "web", "source": "project"})

    def test_the_default_user_file_is_read_from_home_and_reported_unexpanded(self):
        default_path = self.home / ".agents" / "independent-implementation.json"

        with self.subTest("absent"):
            completed = self.run_script("--project-root", str(self.repo))
            output = self.resolved(completed)
            self.assertEqual(output["user_file"], {"path": DEFAULT_USER_FILE, "present": False})
            self.assertNotIn(str(self.home), completed.stdout)

        with self.subTest("present"):
            default_path.parent.mkdir()
            default_path.write_text(policy(network="web"), encoding="utf-8")
            completed = self.run_script("--project-root", str(self.repo))
            output = self.resolved(completed)
            self.assertEqual(output["user_file"], {"path": DEFAULT_USER_FILE, "present": True})
            self.assertEqual(output["network"], {"value": "web", "source": "user"})
            self.assertNotIn(str(self.home), completed.stdout)

    def test_an_invalid_default_user_file_is_reported_without_the_home_directory(self):
        default_path = self.home / ".agents" / "independent-implementation.json"
        default_path.parent.mkdir()

        for name, content in (
            ("not JSON", "{review: web}"),
            ("unknown key and a maximum out of range", '{"review": {"reviewers": 3, "max_reviews": {"design": 9}}}'),
        ):
            with self.subTest(name):
                default_path.write_text(content, encoding="utf-8")

                completed = self.run_script("--project-root", str(self.repo))

                issues = self.invalid(completed)
                self.assertEqual({issue["file"] for issue in issues}, {"user"})
                self.assertEqual(json.loads(completed.stdout)["user_file"]["path"], DEFAULT_USER_FILE)
                self.assertNotIn(str(self.home), completed.stdout)

    def test_a_given_user_file_is_reported_as_its_absolute_path_even_under_home(self):
        given = self.home / "policy.json"
        given.write_text(policy(network="web"), encoding="utf-8")

        output = self.resolved(self.run_policy(user_file=given))

        self.assertEqual(output["user_file"], {"path": str(given), "present": True})

    def test_the_documented_example_is_a_valid_user_file(self):
        review = json.loads(EXAMPLE_FILE.read_text(encoding="utf-8"))["review"]

        output = self.resolved(self.run_policy(user_file=EXAMPLE_FILE))

        self.assertIs(output["user_file"]["present"], True)
        if "network" in review:
            self.assertEqual(output["network"], {"value": review["network"], "source": "user"})
        for review_type, maximum in review.get("max_reviews", {}).items():
            self.assertEqual(output["max_reviews"][review_type], {"value": maximum, "source": "user"})

    def test_a_relative_user_file_is_reported_as_an_absolute_path(self):
        self.write_user_file(policy(network="web"))

        completed = self.run_script(
            "--project-root", str(self.repo), "--user-file", self.user_file.name, cwd=self.user_file.parent,
        )

        output = self.resolved(completed)
        self.assertEqual(Path(output["user_file"]["path"]).resolve(), self.user_file)
        self.assertEqual(output["network"], {"value": "web", "source": "user"})


class RevisionTest(ReviewPolicyTestCase):
    def test_working_tree_and_index_copies_have_no_effect(self):
        commit = self.commit_project_file(policy(network="web", design=3))
        self.write_project_file(policy(network="strict", design=5, security=6))
        self.git("add", "--all")
        self.write_project_file(policy(design=4, integration=4))

        output = self.resolved(self.run_policy(rev="HEAD"))

        self.assertEqual(output["network"], {"value": "web", "source": "project"})
        self.assertEqual(output["max_reviews"], {**DEFAULT_MAXIMUMS, "design": {"value": 3, "source": "project"}})
        self.assertEqual(output["project_file"], project_file("HEAD", commit, True))

    def test_an_invalid_or_missing_working_tree_copy_has_no_effect(self):
        self.commit_project_file(policy(network="web"))

        with self.subTest("invalid and staged"):
            self.write_project_file('{"review": {"reviewers": 9}')
            self.git("add", "--all")
            output = self.resolved(self.run_policy(rev="HEAD"))
            self.assertEqual(output["network"], {"value": "web", "source": "project"})

        with self.subTest("deleted and staged"):
            (self.repo / PROJECT_FILE).unlink()
            self.git("add", "--all")
            output = self.resolved(self.run_policy(rev="HEAD"))
            self.assertEqual(output["network"], {"value": "web", "source": "project"})
            self.assertIs(output["project_file"]["present"], True)

    def test_a_file_only_in_the_working_tree_and_index_is_absent_from_the_revision(self):
        self.write_project_file(policy(network="web"))
        self.git("add", "--all")

        output = self.resolved(self.run_policy(rev="HEAD"))

        self.assertEqual(output["network"], DEFAULT_NETWORK)
        self.assertIs(output["project_file"]["present"], False)

    def test_without_a_revision_the_project_file_is_not_read(self):
        self.commit_project_file(policy(network="web", design=5))
        self.write_user_file(policy(design=3))

        output = self.resolved(self.run_policy())

        self.assertEqual(output["network"], DEFAULT_NETWORK)
        self.assertEqual(output["max_reviews"], {**DEFAULT_MAXIMUMS, "design": {"value": 3, "source": "user"}})
        self.assertEqual(output["project_file"], project_file(None, None, False))

    def test_without_a_revision_an_invalid_project_file_is_not_read(self):
        self.commit_project_file('{"review": {"reviewers": 9}}')

        output = self.resolved(self.run_policy())

        self.assertEqual(output["project_file"], project_file(None, None, False))

    def test_without_a_revision_the_project_root_need_not_be_a_repository(self):
        plain = self.folder / "plain"
        (plain / ".agents").mkdir(parents=True)
        (plain / PROJECT_FILE).write_text(policy(network="web"), encoding="utf-8")

        output = self.resolved(self.run_policy(project_root=plain))

        self.assertEqual(output["network"], DEFAULT_NETWORK)
        self.assertEqual(output["project_file"], project_file(None, None, False))

    def test_revision_may_be_a_branch_a_tag_or_a_full_commit_id(self):
        old_commit = self.commit_project_file(policy(network="web", design=3))
        self.git("branch", "released")
        self.git("tag", "v1")
        new_commit = self.commit_project_file(policy(security=4))
        self.assertRegex(old_commit, r"\A[0-9a-f]{40}\Z")

        for rev in ("released", "v1", old_commit):
            with self.subTest(rev=rev):
                self.assertEqual(self.git("rev-parse", rev).strip(), old_commit)

                output = self.resolved(self.run_policy(rev=rev))

                self.assertEqual(output["project_file"], project_file(rev, old_commit, True))
                self.assertEqual(output["network"], {"value": "web", "source": "project"})
                design = {"value": 3, "source": "project"}
                self.assertEqual(output["max_reviews"], {**DEFAULT_MAXIMUMS, "design": design})

        with self.subTest(rev="main"):
            output = self.resolved(self.run_policy(rev="main"))

            self.assertEqual(output["project_file"], project_file("main", new_commit, True))
            self.assertEqual(output["network"], DEFAULT_NETWORK)
            self.assertEqual(output["max_reviews"], {**DEFAULT_MAXIMUMS, "security": {"value": 4, "source": "project"}})

    def test_a_revision_that_does_not_resolve_is_invalid(self):
        self.commit_project_file(policy(network="web"))
        self.write_user_file(policy(network="web", design=3))
        unborn = self.folder / "unborn"
        unborn.mkdir()
        subprocess.run(
            ["git", "init", "--quiet", "--initial-branch=main"], cwd=unborn, env=self.environment,
            check=True, capture_output=True, timeout=30,
        )

        for name, root, rev in (
            ("unknown name", self.repo, "no-such-branch"),
            ("unknown commit id", self.repo, "0123456789abcdef0123456789abcdef01234567"),
            ("no commits yet", unborn, "HEAD"),
        ):
            with self.subTest(name):
                completed = self.run_policy(rev=rev, project_root=root)

                issues = self.invalid(completed)
                self.assertEqual({issue["file"] for issue in issues}, {"project"})
                project_file = json.loads(completed.stdout)["project_file"]
                self.assertEqual(project_file["rev"], rev)
                self.assertIsNone(project_file["commit"])

    def test_a_project_root_outside_a_repository_is_invalid_with_a_revision(self):
        plain = self.folder / "plain"
        (plain / ".agents").mkdir(parents=True)
        (plain / PROJECT_FILE).write_text(policy(network="web"), encoding="utf-8")
        self.write_user_file(policy(network="web", design=3))

        completed = self.run_policy(rev="HEAD", project_root=plain)

        issues = self.invalid(completed)
        self.assertEqual({issue["file"] for issue in issues}, {"project"})
        self.assertIsNone(json.loads(completed.stdout)["project_file"]["commit"])

    def test_a_symlink_at_the_path_in_the_revision_is_invalid(self):
        (self.repo / ".agents").mkdir()
        (self.repo / ".agents" / "real.json").write_text(policy(network="web"), encoding="utf-8")
        os.symlink("real.json", self.repo / PROJECT_FILE)
        self.commit_all("symlink")
        self.assertTrue(self.git("ls-tree", "HEAD", PROJECT_FILE).startswith("120000 "))
        self.write_user_file(policy(design=3))

        issues = self.invalid(self.run_policy(rev="HEAD"))

        self.assertEqual({issue["file"] for issue in issues}, {"project"})

    def test_a_symlinked_agents_folder_in_the_revision_is_invalid(self):
        (self.repo / "config").mkdir()
        (self.repo / "config" / "independent-implementation.json").write_text(policy(network="web"), encoding="utf-8")
        os.symlink("config", self.repo / ".agents")
        self.commit_all("symlinked folder")
        self.assertTrue(self.git("ls-tree", "HEAD", ".agents").startswith("120000 "))
        self.write_user_file(policy(design=3))

        issues = self.invalid(self.run_policy(rev="HEAD"))

        self.assertEqual({issue["file"] for issue in issues}, {"project"})

    def test_inherited_git_settings_do_not_select_another_repository(self):
        commit = self.commit_project_file(policy(network="strict", security=4))
        other = self.folder / "other"
        (other / ".agents").mkdir(parents=True)
        (other / PROJECT_FILE).write_text(policy(network="web", design=5), encoding="utf-8")
        for arguments in (("init", "--quiet", "--initial-branch=main"), ("add", "--all"),
                          ("-c", "commit.gpgsign=false", "commit", "--quiet", "--message=other")):
            subprocess.run(
                ["git", *arguments], cwd=other, env=self.environment, check=True, capture_output=True, timeout=30,
            )
        inherited = {
            **self.environment,
            "GIT_DIR": str(other / ".git"),
            "GIT_WORK_TREE": str(other),
            "GIT_OBJECT_DIRECTORY": str(other / ".git" / "objects"),
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.worktree",
            "GIT_CONFIG_VALUE_0": str(other),
        }

        for rev in ("HEAD", "main", commit):
            with self.subTest(rev=rev):
                completed = self.run_script(
                    "--project-root", str(self.repo), "--rev", rev, "--user-file", str(self.user_file),
                    environment=inherited,
                )

                output = self.resolved(completed)
                self.assertEqual(output["project_file"], project_file(rev, commit, True))
                self.assertEqual(output["network"], {"value": "strict", "source": "project"})
                security = {"value": 4, "source": "project"}
                self.assertEqual(output["max_reviews"], {**DEFAULT_MAXIMUMS, "security": security})

    def test_a_directory_at_the_path_in_the_revision_is_invalid(self):
        (self.repo / PROJECT_FILE).mkdir(parents=True)
        (self.repo / PROJECT_FILE / "inner.json").write_text(policy(network="web"), encoding="utf-8")
        self.commit_all("directory")
        self.assertTrue(self.git("ls-tree", "HEAD", PROJECT_FILE).startswith("040000 "))
        self.write_user_file(policy(design=3))

        issues = self.invalid(self.run_policy(rev="HEAD"))

        self.assertEqual({issue["file"] for issue in issues}, {"project"})


class ValidationTest(ReviewPolicyTestCase):
    def test_an_invalid_user_file_discards_every_value(self):
        self.commit_project_file(policy(network="web", security=5))

        for name, content, mentions in INVALID_FILES:
            with self.subTest(name):
                self.write_user_file(content)

                issues = self.invalid(self.run_policy(rev="HEAD"))

                self.assertEqual({issue["file"] for issue in issues}, {"user"})
                for substring in mentions:
                    self.assert_mentions(issues, substring)

    def test_an_invalid_project_file_discards_every_value(self):
        self.write_user_file(policy(network="web", security=5))

        for name, content, mentions in INVALID_FILES:
            with self.subTest(name):
                self.commit_project_file(content)

                issues = self.invalid(self.run_policy(rev="HEAD"))

                self.assertEqual({issue["file"] for issue in issues}, {"project"})
                for substring in mentions:
                    self.assert_mentions(issues, substring)

    def test_an_invalid_user_file_is_invalid_without_a_revision(self):
        self.write_user_file(policy(network="open"))

        issues = self.invalid(self.run_policy())

        self.assertEqual({issue["file"] for issue in issues}, {"user"})

    def test_a_user_file_that_cannot_be_read_is_invalid_not_absent(self):
        self.commit_project_file(policy(network="web", security=5))
        missing = self.folder / "missing"

        directory = self.folder / "cases" / "directory.json"
        directory.mkdir(parents=True)
        dangling = self.folder / "cases" / "dangling.json"
        os.symlink(missing / "policy.json", dangling)
        dangling_parent = self.folder / "cases" / "dangling-folder"
        os.symlink(missing, dangling_parent)
        denied = self.folder / "cases" / "denied.json"
        denied.write_text(policy(network="web"), encoding="utf-8")
        denied.chmod(0)
        self.addCleanup(denied.chmod, 0o600)

        for name, path in (
            ("a directory", directory),
            ("a dangling symlink", dangling),
            ("a dangling symlink as the parent folder", dangling_parent / "policy.json"),
            ("permission denied", denied),
        ):
            with self.subTest(name):
                if path == denied and os.access(denied, os.R_OK):
                    self.skipTest("this user can read a file without read permission")

                completed = self.run_policy(rev="HEAD", user_file=path)

                issues = self.invalid(completed)
                self.assertEqual({issue["file"] for issue in issues}, {"user"})

    def test_a_dangling_symlink_as_the_default_agents_folder_is_invalid_not_absent(self):
        self.commit_project_file(policy(network="web", security=5))
        os.symlink(self.folder / "missing", self.home / ".agents")

        completed = self.run_script("--project-root", str(self.repo), "--rev", "HEAD")

        issues = self.invalid(completed)
        self.assertEqual({issue["file"] for issue in issues}, {"user"})
        self.assertEqual(json.loads(completed.stdout)["user_file"]["path"], DEFAULT_USER_FILE)
        self.assertNotIn(str(self.home), completed.stdout)

    def test_a_missing_user_file_is_absent_whether_or_not_its_folder_exists(self):
        self.commit_project_file(policy(network="web"))

        for name, path in (
            ("the folder exists", self.user_file),
            ("the folder is missing", self.folder / "missing" / "deeper" / "policy.json"),
        ):
            with self.subTest(name):
                output = self.resolved(self.run_policy(rev="HEAD", user_file=path))

                self.assertEqual(output["user_file"], {"path": str(path), "present": False})
                self.assertEqual(output["network"], {"value": "web", "source": "project"})

    def test_each_distinct_problem_in_a_file_is_reported(self):
        content = '{"review": {"network": "web", "reviewers": 3, "max_reviews": {"security": 9}}}'

        for kind in ("user", "project"):
            with self.subTest(file=kind):
                if kind == "user":
                    self.write_user_file(content)
                else:
                    self.user_file.unlink()
                    self.commit_project_file(content)

                issues = self.invalid(self.run_policy(rev="HEAD"))

                self.assertEqual([issue["file"] for issue in issues], [kind, kind])
                self.assert_mentions(issues, "reviewers")
                self.assert_mentions(issues, "security")
                self.assertNotEqual(issues[0]["problem"], issues[1]["problem"])

    def test_problems_in_both_files_are_reported_for_each_file(self):
        self.commit_project_file(policy(design=7))
        self.write_user_file('{"review": {"reviewers": 3}}')

        issues = self.invalid(self.run_policy(rev="HEAD"))

        self.assertEqual({issue["file"] for issue in issues}, {"project", "user"})
        self.assert_mentions([issue for issue in issues if issue["file"] == "project"], "design")
        self.assert_mentions([issue for issue in issues if issue["file"] == "user"], "reviewers")


class CommandLineTest(ReviewPolicyTestCase):
    def test_usage_errors_do_not_print_a_resolved_policy(self):
        self.write_user_file(policy(network="web"))
        root, user_file = str(self.repo), str(self.user_file)

        for name, arguments in (
            ("no arguments", []),
            ("missing project root", ["--rev", "HEAD", "--user-file", user_file]),
            ("unknown option", ["--project-root", root, "--user-file", user_file, "--bogus"]),
            ("unexpected positional", ["--project-root", root, "--user-file", user_file, "HEAD"]),
            ("abbreviated project root", ["--project", root, "--user-file", user_file]),
            ("abbreviated user file", ["--project-root", root, "--user", user_file]),
            ("abbreviated revision", ["--project-root", root, "--user-file", user_file, "--re", "HEAD"]),
        ):
            with self.subTest(name):
                completed = self.run_script(*arguments)

                self.assertNotEqual(completed.returncode, 0, completed.stdout)
                try:
                    output = json.loads(completed.stdout)
                except json.JSONDecodeError:
                    continue
                if isinstance(output, dict):
                    self.assertNotEqual(output.get("status"), "resolved")

    def test_a_run_writes_nothing(self):
        self.commit_project_file(policy(network="web"))
        (self.repo / "tracked.txt").write_text("committed\n", encoding="utf-8")
        self.commit_all("tracked")
        (self.repo / "tracked.txt").write_text("modified\n", encoding="utf-8")
        (self.repo / "staged.txt").write_text("staged\n", encoding="utf-8")
        self.git("add", "staged.txt")
        (self.repo / "untracked.txt").write_text("untracked\n", encoding="utf-8")

        for name, user_content, rev, status in (
            ("resolved", policy(design=3), "HEAD", 0),
            ("resolved without a revision", policy(design=3), None, 0),
            ("invalid user file", policy(design=9), "HEAD", 2),
            ("invalid revision", policy(design=3), "no-such-branch", 2),
        ):
            with self.subTest(name):
                self.write_user_file(user_content)
                # Git refreshes its index during status, so take the snapshot after asking for it.
                status_before = self.git("status", "--porcelain")
                self.assertTrue(status_before)
                before = snapshot(self.folder)

                completed = self.run_policy(rev=rev)

                self.assertEqual(completed.returncode, status, completed.stdout + completed.stderr)
                self.assertEqual(snapshot(self.folder), before)
                self.assertEqual(self.git("status", "--porcelain"), status_before)


if __name__ == "__main__":
    unittest.main()
