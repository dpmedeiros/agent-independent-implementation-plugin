import ast
import contextlib
from datetime import datetime, timedelta, timezone
import fcntl
import importlib
import io
from itertools import product
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest import mock


PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

# Sensitive-looking samples are assembled at runtime so this file never holds them literally.
COMPANY = "vee" + "va"
PRODUCT = "vc" + "rm"
DEV_DOMAIN = COMPANY + "dev"
TICKET_KEY = "AB" + "-" + "123"


def load(module_name):
    """Import a loop module at call time, so each test runs its own setup before the import."""
    return importlib.import_module(f"loop.{module_name}")


def isolated_environment(test_case, home, **overrides):
    """Point HOME and git at temporary locations and drop XDG_STATE_HOME unless overridden."""
    git_config = home / ".gitconfig-test"
    git_config.touch()
    environment = {"HOME": str(home), "GIT_CONFIG_GLOBAL": str(git_config), "GIT_CONFIG_NOSYSTEM": "1"}
    patcher = mock.patch.dict(os.environ, {**environment, **overrides})
    patcher.start()
    test_case.addCleanup(patcher.stop)
    if "XDG_STATE_HOME" not in overrides:
        os.environ.pop("XDG_STATE_HOME", None)
    # A85: improve ship refuses inside an agent session, and this suite may itself run in one.
    if "CLAUDECODE" not in overrides:
        os.environ.pop("CLAUDECODE", None)


def make_temp_dir(test_case):
    directory = tempfile.TemporaryDirectory()
    test_case.addCleanup(directory.cleanup)
    return Path(directory.name).resolve()


def name_status_z(*lines):
    """Return `git diff -z --name-status` output for entries written with tabs: a status, then one path or two."""
    return "".join(line.replace("\t", "\0") + "\0" for line in lines)


def write_lines(path, lines):
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", *args],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )


def write_manifests(repo, root_version, nested_version):
    """Write plugin.json and .claude-plugin/plugin.json; a None version removes that manifest."""
    for relative, version in (("plugin.json", root_version), (".claude-plugin/plugin.json", nested_version)):
        path = repo / relative
        if version is None:
            path.unlink(missing_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"name": "sample-plugin", "version": version}, indent=2) + "\n", encoding="utf-8")


def commit_all(repo, message):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)


class StateDirTests(unittest.TestCase):
    def setUp(self):
        self.root = make_temp_dir(self)
        self.home = self.root / "home"
        self.home.mkdir()

    def test_given_xdg_state_home_is_set_when_resolved_then_the_state_dir_is_under_it(self):
        # Given
        xdg = self.root / "xdg-state"
        isolated_environment(self, self.home, XDG_STATE_HOME=str(xdg))

        # When
        result = load("common").state_dir()

        # Then
        self.assertIsInstance(result, Path)
        self.assertEqual(Path(result), xdg / "improvement-loop")
        self.assertFalse(Path(result).exists())

    def test_given_xdg_state_home_is_empty_or_unset_when_resolved_then_the_state_dir_is_under_home(self):
        for overrides in ({"XDG_STATE_HOME": ""}, {}):
            with self.subTest(overrides=overrides):
                # Given
                isolated_environment(self, self.home, **overrides)

                # When
                result = load("common").state_dir()

                # Then
                self.assertEqual(Path(result), self.home / ".local/state/improvement-loop")
                self.assertFalse(Path(result).exists())

    def test_given_home_changes_after_import_when_resolved_again_then_the_new_home_is_used(self):
        # Given
        other_home = self.root / "other-home"
        other_home.mkdir()
        isolated_environment(self, self.home)
        common = load("common")
        first = common.state_dir()

        # When
        os.environ["HOME"] = str(other_home)
        second = common.state_dir()

        # Then
        self.assertEqual(Path(first), self.home / ".local/state/improvement-loop")
        self.assertEqual(Path(second), other_home / ".local/state/improvement-loop")


class NormalizeRepoUrlTests(unittest.TestCase):
    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def test_given_a_github_url_form_when_normalized_then_owner_and_name_are_returned_in_lowercase(self):
        cases = (
            "https://github.com/Owner/Name.git",
            "https://github.com/owner/name",
            "https://github.com/owner/name/",
            "https://github.com/owner/name.git/",
            "git@github.com:owner/name.git",
            "git@github.com:owner/name",
            "ssh://git@github.com/owner/name.git",
            "HTTPS://GITHUB.COM/OWNER/NAME.GIT",
        )
        for url in cases:
            with self.subTest(url=url):
                # When
                result = load("common").normalize_repo_url(url)

                # Then
                self.assertEqual(result, "github.com/owner/name")

    def test_given_a_url_on_another_host_when_normalized_then_none_is_returned(self):
        cases = (
            "https://gitlab.com/owner/name.git",
            "git@gitlab.example.com:owner/name.git",
            "ssh://git@bitbucket.org/owner/name.git",
            "https://notgithub.com/owner/name.git",
            "https://github.com.example.net/owner/name.git",
        )
        for url in cases:
            with self.subTest(url=url):
                # When
                result = load("common").normalize_repo_url(url)

                # Then
                self.assertIsNone(result)

    def test_given_a_url_that_cannot_be_parsed_when_normalized_then_none_is_returned(self):
        """H10 of Release 4.2."""
        for url in ("https://[x/y", "https://x]/y", "ssh://git@[github.com/owner/name.git", "https://[github.com]/o/n",
                    "https://[::1/owner/name.git"):
            with self.subTest(url=url):
                self.assertIsNone(load("common").normalize_repo_url(url))


class BaseRefTests(unittest.TestCase):
    """H6 of Release 4.2: common.base_ref(checkout) returns the full ref of the default branch, or None."""

    HEAD, MAIN = "refs/remotes/origin/HEAD", "refs/remotes/origin/main"

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)

    def checkout(self, number, refs, head=None):
        """A checkout with these remote refs at its commit, and origin/HEAD as a symbolic ref to `head`."""
        repo = self.root / f"repo-{number}"
        git(self.root, "init", "-q", "-b", "work", str(repo))
        commit_all(repo, "base")
        for ref in refs:
            git(repo, "update-ref", ref, "HEAD")
        if head:
            git(repo, "symbolic-ref", self.HEAD, head)
        return repo

    def test_given_origin_head_when_it_names_a_branch_of_origin_then_that_branch_is_the_base(self):
        names = ("trunk", "main", "release/2", "$(id);a|b", "-x", "`id`'\"")
        for number, name in enumerate(names):
            with self.subTest(branch=name):
                branch = f"refs/remotes/origin/{name}"
                repo = self.checkout(number, {self.MAIN, branch}, branch)
                self.assertEqual(load("common").base_ref(repo), branch)

    def test_given_a_default_branch_below_main_when_read_then_it_is_the_base(self):
        branch = f"{self.MAIN}/x"
        self.assertEqual(load("common").base_ref(self.checkout(0, [branch], branch)), branch)

    def test_given_no_symbolic_origin_head_when_origin_main_exists_then_it_is_the_base(self):
        with self.subTest(origin_head="missing"):
            self.assertEqual(load("common").base_ref(self.checkout(0, [self.MAIN])), self.MAIN)
        with self.subTest(origin_head="a plain ref"):
            self.assertEqual(load("common").base_ref(self.checkout(1, [self.MAIN, self.HEAD])), self.MAIN)

    def test_given_origin_head_that_names_no_branch_of_origin_when_read_then_there_is_no_base(self):
        """origin/main is there too: only an origin/HEAD that says nothing falls back to it."""
        elsewhere = ("refs/heads/work", "refs/remotes/upstream/main", "refs/remotes/originx/main", "refs/tags/v1")
        for number, target in enumerate(elsewhere):
            with self.subTest(names=target):
                self.assertIsNone(load("common").base_ref(self.checkout(number, {self.MAIN, target}, target)))
        with self.subTest(names="a branch that is gone"):
            repo = self.checkout(len(elsewhere), [self.MAIN], "refs/remotes/origin/gone")
            self.assertIsNone(load("common").base_ref(repo))

    def test_given_origin_head_at_something_else_than_a_commit_when_read_then_there_is_no_base(self):
        repo, blob = self.checkout(0, [self.MAIN]), "refs/remotes/origin/blob"
        (repo / "file").write_text("text\n", encoding="utf-8")
        commit_all(repo, "a file")
        git(repo, "update-ref", blob, "HEAD:file")
        git(repo, "symbolic-ref", self.HEAD, blob)
        self.assertIsNone(load("common").base_ref(repo))

    def test_given_neither_origin_head_nor_origin_main_when_read_then_there_is_no_base(self):
        repo = self.checkout(0, ["refs/remotes/origin/trunk", "refs/heads/main"])
        self.assertIsNone(load("common").base_ref(repo))


class UrlInFailureTextTests(unittest.TestCase):
    """R4-A89, H10: common.failure_text keeps no part of a URL's user name or password. The passwords are invented."""

    USER, FIRST, SECOND = "someuser", "FIRSTPART", "SECONDPART"

    def assertShown(self, url, shown):
        for text in ("fatal: {} refused", "{}", "remote: {}\nfatal: no"):
            with self.subTest(url=url, text=text):
                self.assertEqual(load("common").failure_text(text.format(url)), text.format(shown))

    def test_given_a_separator_in_the_password_when_printed_then_only_what_follows_the_last_at_sign_is_kept(self):
        for separator in "/?#":
            password = f"{self.FIRST}{separator}{self.SECOND}"
            self.assertShown(f"https://{self.USER}:{password}@example.com/p", "example.com/p")
            self.assertShown(f"https://{self.USER}:{password}@example.com", "example.com")

    def test_given_two_urls_joined_by_a_comma_when_printed_then_no_user_part_of_either_is_kept(self):
        self.assertShown(f"https://example.com/a,https://{self.USER}:{self.FIRST}@example.org/b", "example.org/b")

    def test_given_an_at_sign_in_the_password_when_printed_then_only_what_follows_the_last_one_is_kept(self):
        self.assertShown(f"https://{self.USER}:{self.FIRST}@{self.SECOND}@example.com/p", "example.com/p")

    def test_given_a_quote_in_the_user_part_when_printed_then_the_whole_user_part_goes(self):
        for quote in "'\"`":
            self.assertShown(f"https://some{quote}user:{self.FIRST}@example.com/p", "example.com/p")
            self.assertShown(f"https://{self.USER}:{self.FIRST}{quote}{self.SECOND}@example.com/p", "example.com/p")

    def test_given_a_query_or_a_fragment_after_the_host_when_printed_then_it_goes(self):
        for tail in (f"?token={self.FIRST}", f"#{self.FIRST}", f"?a#{self.FIRST}"):
            self.assertShown(f"https://{self.USER}@example.com/p{tail}", "example.com/p")
            self.assertShown(f"https://example.com/p{tail}", "example.com/p")

    def test_given_a_url_without_a_user_part_when_printed_then_its_host_and_path_are_kept(self):
        self.assertShown("https://example.com/owner/name.git", "example.com/owner/name.git")


class CloneTimeoutTests(unittest.TestCase):
    """R4-A86, K27: a repo whose clone ran out of time is left out for the rest of the run."""

    def test_given_a_clone_step_out_of_time_when_the_next_session_starts_then_the_repo_is_left_out_at_once(self):
        # Given a repo whose fetches never end, a limit of a second, and what one run remembers of its repos
        root = make_temp_dir(self)
        isolated_environment(self, root)
        repo, state, log = root / "widget", load("common").state_dir(), root / "git-calls"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        commit_all(repo, "Start")
        for arguments in (("update-ref", "refs/remotes/origin/main", "HEAD"), ("config", "user.name", "Tester"),
                          ("config", "user.email", "tester@example.com")):
            git(repo, *arguments)
        state.mkdir(parents=True)
        stub, real = root / "bin" / "git", shutil.which("git")
        stub.parent.mkdir()
        stub.write_text(f"""#!/bin/sh
echo "$@" >> {shlex.quote(str(log))}
case " $* " in *" fetch "*) exec sleep 30 ;; esac
exec {shlex.quote(real)} "$@"
""", encoding="utf-8")
        stub.chmod(0o755)
        worker, unreadable, config = load("worker"), {}, {"repos": [str(repo)]}

        # When
        with mock.patch.dict(os.environ, {"PATH": f"{stub.parent}{os.pathsep}{os.environ['PATH']}"}), \
                mock.patch.object(worker, "CLONE_SECONDS", 1):
            sessions = []
            for name in ("first", "second"):
                run_dir = root / name
                run_dir.mkdir()
                started = time.monotonic()
                workspace = worker.prepare_clones(config, state, run_dir, unreadable)
                sessions.append((workspace, time.monotonic() - started, log.read_text(encoding="utf-8")))

        # Then both leave it out and say why, and the second waits for nothing and runs no git
        (first, waited, calls), (second, _, later_calls) = sessions
        self.assertGreaterEqual(waited, 1, "the first session never reached the limit")
        self.assertEqual((first.user_repos, second.user_repos), ([], []))
        self.assertIn("ran out of time after 1 second", "".join(first.problems))
        self.assertEqual(second.problems, first.problems)
        self.assertEqual(later_calls, calls, "the second session ran git for the repo again")


class RemovedNamesTests(unittest.TestCase):
    def test_given_the_names_release_4_2_removes_when_the_modules_are_read_then_they_are_gone(self):
        for module, name in (("common", "BASE_REF"), ("privacy", "CI_DIRECTORY"), ("install", "gh_authenticated")):
            with self.subTest(module=module, name=name):
                self.assertFalse(hasattr(load(module), name))


class PrivacyScanTests(unittest.TestCase):
    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def scan(self, text, extra_terms=()):
        return load("privacy").scan(text, list(extra_terms))

    def test_given_text_with_each_sensitive_pattern_when_scanned_then_a_match_is_returned(self):
        cases = {
            "company name": f"Ask {COMPANY.capitalize()} support about it.",
            "product name": f"The {PRODUCT.upper()} app changed.",
            "dev keyword": f"Open the {DEV_DOMAIN} portal.",
            "ticket key": f"Fixes {TICKET_KEY} for good.",
            "ticket key with digits in project": "Fixes " + "X1" + "-" + "4567" + ".",
            "dev host": "Fetch from build." + DEV_DOMAIN + ".com today.",
            "crm do host": "Fetch from api." + COMPANY + "crmdo.com today.",
            "crm dev host": "Fetch from app." + COMPANY + "crmdev.com today.",
            "password colon": "pass" + "word: hunter22",
            "password equals uppercase": "PASS" + "WORD=hunter22",
            "api key": "api_" + "key = abcdefgh1234",
            "api key without separator": "api" + "key: abcdefgh1234",
            "token": "to" + "ken=abcdefgh1234",
            "secret": "SEC" + "RET: abcdefgh1234",
            "github token": "gh" + "p_" + "a1B2c3D4e5F6g7H8i9J0k1L2",
            "github oauth token": "gh" + "o_" + "a1B2c3D4e5F6g7H8i9J0k1L2",
            "aws key": "AK" + "IA" + "ABCDEFGHIJ234567",
            "private key": "-----BEGIN " + "RSA PRIVATE" + " KEY-----",
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                # When
                result = self.scan(text)

                # Then
                self.assertNotEqual(result, [], text)

    def test_given_each_kind_of_private_text_when_scanned_in_a_place_then_the_result_is_its_kind_and_place(self):
        """R4-A80, K21."""
        texts = {"credential": "pass" + "word: hunter22", "company term": f"The {PRODUCT.upper()} app",
                 "ticket key": f"Fixes {TICKET_KEY}", "private term": "About zorblax"}
        for kind, text in texts.items():
            with self.subTest(kind=kind):
                self.assertEqual(load("privacy").scan_in("a place", text, ["zorblax"]), [f"{kind} in a place"])
        with self.subTest(kind="internal host"):
            found = load("privacy").scan_in("a place", f"See build.{DEV_DOMAIN}.com", [])
            self.assertEqual(sorted(found), ["company term in a place", "internal host in a place"])

    def test_given_benign_text_resembling_a_pattern_when_scanned_then_nothing_matches(self):
        cases = {
            "ordinary words": "Run the review and record a note before the preview.",
            "lowercase key shape": "Use abc" + "-" + "1234 as the example id.",
            "two digit key": "Step " + "AB" + "-" + "12 is done.",
            "single letter project": "Section " + "A" + "-" + "1234 applies.",
            "password without separator": "Reset your password later.",
            "short token value": "to" + "ken: short",
            "token without separator": "The token budget was fine.",
            "unknown github prefix": "gh" + "x_" + "a1B2c3D4e5F6g7H8i9J0k1L2",
            "short github token": "gh" + "p_" + "a1B2c3D4e5",
            "public host": "See docs.example.com for details.",
            "hash name": "Checksums use " + "SHA" + "-" + "256 here.",
            "date standard": "Timestamps follow " + "ISO" + "-" + "8601 format.",
            "empty": "",
        }
        for name, text in cases.items():
            with self.subTest(case=name):
                # When
                result = self.scan(text)

                # Then
                self.assertEqual(result, [], text)

    def test_given_extra_terms_when_scanned_then_only_whole_word_occurrences_match(self):
        terms = ["myproj", "web.app", "team-tools"]
        cases = (
            ("See myproj/readme for setup.", True),
            ("Built with team-tools today.", True),
            ("Deployed web.app yesterday.", True),
            ("See myprojects for setup.", False),
            ("See notmyproj for setup.", False),
            ("Deployed webxapp yesterday.", False),
            ("See MYPROJ for setup.", True),
            ("Built with Team-Tools today.", True),
            ("See myproj-extra for setup.", False),
            ("See myproj_extra for setup.", False),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                # When
                result = self.scan(text, terms)

                # Then
                self.assertEqual(result != [], expected, result)


# R4-A87: a sample of each credential form, in pieces, so that no scanner of this repository takes one for a real key.
LETTERS = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0u1V2w3X4y5Z6"
CREDENTIAL_TEXTS = {
    "passwd": "pass" + "wd = x",
    "passwd in capitals": "PASS" + "WD: x",
    "quoted password": '"pass' + 'word": "hunter22"',
    "quoted password in capitals": '"PASS' + 'WORD": "hunter22"',
    "quoted passwd": "'pass" + "wd' = 'four'",
    "password in a string of JSON": '\\"pass' + 'word\\": \\"hunter22\\"',
    "quoted api key": '"api' + '_key": "abcdefgh"',
    "quoted access key": '"access' + '-key": "abcdefgh"',
    "private key with a quoted value": "private" + "Key: 'abcdefgh'",
    "quoted client secret": '"client' + '_secret":"abcdefgh"',
    "quoted token": '"to' + 'ken": "abcdefgh"',
    "quoted secret": "'sec" + "ret' = 'abcdefgh'",
    "token in a string of JSON": '\\"to' + 'ken\\": \\"abcdefgh\\"',
    "access key": "aws_secret_access" + "_key = " + LETTERS[:40],
    "private key value": "private" + "-key: " + "abcdefghijklmno1",
    "password in a URL": "https://user:" + "hunter2" + "@example.com/x",
    "password in a URL without a user": "redis://:" + "hunter2" + "@example.com",
    "PGP private key": "-----BEGIN " + "PGP PRIVATE KEY" + " BLOCK-----",
}
# The forms that are one word, which a branch name can hold too.
TOKEN_TEXTS = {
    "web token": "ey" + "JhbGciOiJI." + "ey" + "JzdWIiOiIxMjM0." + "c2lnbmF0dXJl",
    "temporary AWS key": "AS" + "IA" + "ABCDEFGHIJ234567",
    "fine-grained GitHub token": "github" + "_pat_" + LETTERS[:22],
    "GitLab token": "gl" + "pat-" + LETTERS[:20],
    **{f"Slack token {kind}": "xo" + f"x{kind}-" + LETTERS[:10] for kind in "abposr"},
    "Google API key": "AI" + "za" + LETTERS[:35],
    "Stripe secret key": "sk" + "_live_" + LETTERS[:24],
    "Stripe restricted key": "rk" + "_live_" + LETTERS[:24],
    "Anthropic key": "sk" + "-ant-" + LETTERS[:20],
    "OpenAI project key": "sk" + "-proj-" + LETTERS[:20],
    "Google client secret": "GOC" + "SPX-" + LETTERS[:20],
    "npm token": "np" + "m_" + LETTERS[:36],
    "PyPI token": "py" + "pi-" + LETTERS[:50],
}
PLAIN_TEXTS = {
    "short GitLab token": "gl" + "pat-short",
    "a package's name": "Install sk" + "-learn first.",
    "empty password": '"pass' + 'word": ""',
    "three-letter password": '"pass' + 'word": "abc"',
    "token from a variable": '"to' + 'ken": access_token',
    "short quoted secret": '"sec' + 'ret": "seven77"',
    "a region's name": "AsiaPacificSoutheast1",
    "an AWS key's letters in lower case": "as" + "ia" + "abcdefghij234567",
    "access key without a digit": "access" + "_key = abcdefghijklmnopqrst",
    "placeholder password in a URL": "https://user:" + "<password>@example.com",
    "variable password in a URL": "https://user:" + "${PASSWORD}@example.com",
    "port in a URL": "http://localhost:8080/@scope/name",
}


class PublishedFixTestCase(unittest.TestCase):
    """A repo with origin/main and a fix of one commit over it, whose published text checks.evaluate scans."""

    BRANCH = "auto-improve/sample"
    SECRET = "api_" + "key: abcdefgh1234"

    def setUp(self):
        self.home = make_temp_dir(self)
        isolated_environment(self, self.home)
        self.repo = self.home / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        self.set_base({"kept.txt": "Kept.\n"})

    def read(self, *arguments):
        return subprocess.run(["git", "-C", str(self.repo), *arguments], check=True, capture_output=True, text=True,
                              timeout=30).stdout.strip()

    def write(self, files):
        for path, text in files.items():
            (self.repo / path).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / path).write_text(text, encoding="utf-8")

    def set_base(self, files):
        self.write(files)
        commit_all(self.repo, "Base")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def fix(self, files=None, message="Fix", *options):
        """Commit a fix over origin/main and return the first 12 characters of its id."""
        git(self.repo, "reset", "-q", "--hard", "refs/remotes/origin/main")
        self.write(files or {})
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--allow-empty", *options, "-m", message)
        return self.read("rev-parse", "HEAD")[:12]

    def evaluate(self, branch=BRANCH):
        check = load("checks").evaluate(self.repo, branch, "HEAD")
        self.assertIsNotNone(check, "the checks could not run")
        return check

    def assertPrivate(self, *matches, branch=BRANCH):
        """The check is `privacy` and names exactly these matches, in any order."""
        check = self.evaluate(branch)
        detail = check.detail or ""
        self.assertEqual(check.status, "privacy", detail[:200])
        self.assertLessEqual(len(detail), 500, f"{detail[:200]}...")
        self.assertEqual(sorted(detail.split(", ")), sorted(matches))


class CredentialFormTests(PublishedFixTestCase):
    """R4-A87: which texts count as a credential (K28)."""

    def assertFlagged(self, name, place, branch=PublishedFixTestCase.BRANCH):
        with self.subTest(form=name, place=place):
            self.assertEqual(self.evaluate(branch).status, "privacy")

    def test_given_each_credential_form_when_a_fix_adds_it_then_the_check_is_privacy(self):
        for name, text in {**CREDENTIAL_TEXTS, **TOKEN_TEXTS}.items():
            self.fix({"docs/x.txt": f"Before {text} after.\n"})
            self.assertFlagged(name, "file")

    def test_given_each_credential_form_when_a_message_holds_it_then_the_check_is_privacy(self):
        for name, text in {**CREDENTIAL_TEXTS, **TOKEN_TEXTS}.items():
            self.fix(message=f"Fix\n\nBefore {text} after.")
            self.assertFlagged(name, "message")

    def test_given_each_token_form_when_a_branch_name_holds_it_then_the_check_is_privacy(self):
        self.fix()
        for name, text in TOKEN_TEXTS.items():
            self.assertFlagged(name, "branch", f"auto-improve/x-{text}")

    def test_given_text_that_only_resembles_a_credential_when_published_then_the_check_is_not_privacy(self):
        for name, text in PLAIN_TEXTS.items():
            with self.subTest(text=name):
                self.fix({"docs/x.txt": f"{text}\n"}, f"Fix\n\n{text}")
                self.assertNotEqual(self.evaluate().status, "privacy", text)


class PrivacyPlaceTests(PublishedFixTestCase):
    """R4-A80: a match is kept as its kind and place, never any of the text found (K21). In a patch, the place is the
    file."""

    FILE = "docs/x.txt"
    TOKEN = "gh" + "p_" + LETTERS[:20]

    def test_given_a_credential_line_of_any_length_when_checked_then_the_result_names_its_file_alone(self):
        long_line = "to" + "ken=" + "x" * (20 * 1024 * 1024)
        for name, line in {"short": self.SECRET, "20 MiB": long_line}.items():
            with self.subTest(line=name):
                self.fix({self.FILE: f"One.\nTwo.\n{line}\n"})
                self.assertPrivate("credential in docs/x.txt")

    def test_given_private_text_of_each_kind_when_checked_then_the_result_holds_none_of_it(self):
        (self.home / "vaultdev" / "zorblax").mkdir(parents=True)
        ticket, host = TICKET_KEY + "45678", f"build.{DEV_DOMAIN}.com"
        password, token = "pass" + "word:", "to" + "ken:"
        cases = {
            "a credential": (self.SECRET, ["credential"]),
            "a company term": (f"The {PRODUCT.upper()} app", ["company term"]),
            "an internal host": (host, ["internal host", "company term"]),
            "a ticket key": (ticket, ["ticket key"]),
            "a private term": ("About zorblax here", ["private term"]),
            "a term in a token": ("to" + "ken=zorblax." + LETTERS[:10], ["credential", "private term"]),
            "a token as a host's label": ("gl" + f"pat-{LETTERS[:20]}.{DEV_DOMAIN}.com",
                                          ["credential", "internal host", "company term"]),
            "a term after a password's colon": (f"{password} zorblax", ["credential", "private term"]),
            "a ticket key below a password's colon": (f"{password}\n\n\n{ticket}", ["credential", "ticket key"]),
            "a ticket key below a token's colon": (f"{token}\n\n\n{ticket}", ["credential", "ticket key"]),
        }
        for name, (text, kinds) in cases.items():
            with self.subTest(name, place="the message"):
                sha = self.fix(message=f"Fix\n\n{text}")
                self.assertPrivate(*(f"{kind} in the message of {sha}" for kind in kinds))
            with self.subTest(name, place="a file"):
                self.fix({self.FILE: f"One.\n{text}\n"})
                # In a patch, the marks of the added blank lines come between the colon and the key.
                expected = ["ticket key"] if text.startswith(token) else kinds
                self.assertPrivate(*(f"{kind} in docs/x.txt" for kind in expected))

    def test_given_a_credential_in_a_commits_own_text_when_checked_then_the_result_names_that_part(self):
        with self.subTest("message"):
            sha = self.fix(message=f"Fix\n\nOne.\n{self.SECRET}")
            self.assertPrivate(f"credential in the message of {sha}")
        with self.subTest("header"):
            sha = self.fix(None, "Fix", "--author", f"{self.SECRET} <a@example.com>")
            self.assertPrivate(f"credential in the header of {sha}")

    def test_given_a_credential_in_the_branch_name_when_checked_then_the_result_says_so(self):
        self.fix()
        self.assertPrivate("credential in the branch name", branch=f"auto-improve/{self.TOKEN}")

    def test_given_a_path_that_is_a_credential_when_checked_then_the_path_is_not_shown(self):
        """The patch prints the path too, so its place there is `a path`."""
        paths = {"a token": (f"docs/{self.TOKEN}.txt", "Plain.\n"),
                 "a key after a letter beyond ASCII": ("docs/\u00e9AS" + "IA" + "ABCDEFGHIJ234567.txt", "Plain.\n"),
                 "a binary file": (f"docs/{self.TOKEN}.bin", "One\0two\n"),
                 "and a line of its file": (f"docs/{self.TOKEN}.txt", f"One.\n{self.SECRET}\n")}
        for name, (path, content) in paths.items():
            with self.subTest(name):
                sha = self.fix({path: content})
                self.assertPrivate(f"credential in a path in {sha}", "credential in a path")

    def test_given_a_file_renamed_to_a_credential_when_checked_then_the_path_is_not_shown(self):
        # Given
        self.set_base({"docs/old.txt": "Plain.\n" * 20})
        self.fix()
        git(self.repo, "mv", "docs/old.txt", f"docs/{self.TOKEN}.txt")
        commit_all(self.repo, "Rename")
        sha = self.read("rev-parse", "HEAD")[:12]

        # When / Then
        self.assertPrivate(f"credential in a path in {sha}", "credential in a path")

    def test_given_a_name_git_prints_in_its_own_way_when_its_file_holds_a_credential_then_the_place_is_right(self):
        """Git quotes a name with a quote or a tab in it, and with core.quotePath=false no letter. A name with a control
        or a bidirectional character isn't shown either."""
        for path, place in {'docs/a"b.txt': "a path", "docs/a\tb.txt": "a path", "docs/\u00e9.txt": "docs/\u00e9.txt",
                            "docs/two words.txt": "docs/two words.txt", "docs/a\u009bb.txt": "a path",
                            "docs/a\u202eb.txt": "a path", "docs/a\u2066b.txt": "a path"}.items():
            with self.subTest(path=path):
                self.fix({path: f"One.\n{self.SECRET}\n"})
                self.assertPrivate(f"credential in {place}")

    def test_given_a_removed_credential_when_checked_then_the_result_names_its_file(self):
        for name, content in {"the line": "One.\n", "the file": None}.items():
            with self.subTest(removed=name):
                self.set_base({self.FILE: f"One.\n{self.SECRET}\n"})
                self.fix({"kept.txt": "Kept too.\n"})
                if content is None:
                    (self.repo / self.FILE).unlink()
                else:
                    self.write({self.FILE: content})
                commit_all(self.repo, "Remove")
                self.assertPrivate("credential in docs/x.txt")

    def test_given_text_that_reads_as_a_line_of_a_patch_when_checked_then_no_credential_text_is_kept(self):
        lines = {"added": f"++ b/other {self.TOKEN}", "after a carriage return": f"One.\r+++ b/other {self.TOKEN}",
                 "a file's first line after a carriage return": f"One.\rdiff --git a/{self.TOKEN} b/{self.TOKEN}",
                 "after a line separator": f"One.\u2028+++ b/other {self.TOKEN}"}
        for name, line in lines.items():
            with self.subTest(line=name):
                self.fix({self.FILE: f"{line}\n{self.SECRET}\n"})
                self.assertTokenKeptOut()
        with self.subTest(line="removed"):
            self.set_base({self.FILE: f"-- a/other {self.TOKEN}\nTwo.\n"})
            self.fix({self.FILE: f"Two.\n{self.SECRET}\n"})
            self.assertTokenKeptOut()

    def test_given_a_line_that_reads_as_a_files_name_when_checked_then_the_place_is_the_files_own_name(self):
        """The first `+++ ` line of the file's part names it."""
        self.fix({self.FILE: f"++ b/wrong.txt\n{self.SECRET}\n"})
        self.assertPrivate("credential in docs/x.txt")

    def test_given_a_binary_file_when_checked_then_its_text_is_scanned_and_the_file_named(self):
        self.fix({"z.bin": f"One\0two\n{self.SECRET}\n"})
        self.assertPrivate("credential in z.bin")

    def assertTokenKeptOut(self):
        check = self.evaluate()
        self.assertEqual(check.status, "privacy", check.detail)
        self.assertNotIn(self.TOKEN, check.detail)
        self.assertNotIn(self.SECRET, check.detail)

    def test_given_matches_when_checked_then_each_result_is_kept_once_and_at_most_ten(self):
        with self.subTest("eleven in one file"):
            self.fix({self.FILE: f"{self.SECRET}\n" * 11})
            self.assertPrivate("credential in docs/x.txt")
        with self.subTest("eleven files"):
            files = {f"docs/{number:02}.txt": f"{self.SECRET}\n" for number in range(11)}
            self.fix(files)
            detail = self.evaluate().detail
            kept = set(detail.split(", "))
            self.assertEqual(len(kept), 10, detail)
            self.assertLessEqual(kept, {f"credential in {path}" for path in files})

    def test_given_commits_that_cannot_be_read_when_checked_then_they_count_among_the_ten(self):
        for files, unreadable in ((8, 3), (0, 11), (11, 1)):
            with self.subTest(files=files, unreadable=unreadable):
                # Given commits that say their message is in another character set
                self.fix({f"docs/{number:02}.txt": f"{self.SECRET}\n" for number in range(files)})
                for _ in range(unreadable):
                    git(self.repo, "-c", "i18n.commitEncoding=ISO-8859-1", "commit", "-q", "--allow-empty",
                        "-m", "Next")

                # When
                found = load("checks").privacy_hits(self.repo, self.BRANCH, "HEAD")

                # Then
                self.assertEqual(len(found), 10, found)
                self.assertEqual(len(set(found)), 10, found)
                if files <= 10:
                    self.assertTrue([result for result in found if result.startswith("unreadable commit ")], found)

    def test_given_unreadable_commits_and_a_message_of_several_kinds_when_checked_then_ten_results_are_kept(self):
        # Given
        sha = self.fix(message=f"Fix\n\n{self.SECRET}\nbuild.{DEV_DOMAIN}.com\n{TICKET_KEY}")
        for _ in range(8):
            git(self.repo, "-c", "i18n.commitEncoding=ISO-8859-1", "commit", "-q", "--allow-empty", "-m", "Next")

        # When
        found = load("checks").privacy_hits(self.repo, self.BRANCH, "HEAD")

        # Then
        self.assertEqual((len(found), len(set(found))), (10, 10), found)
        self.assertEqual(len([result for result in found if result.startswith("unreadable commit ")]), 8, found)
        kinds = {f"{kind} in the message of {sha}" for kind in ("credential", "company term", "internal host",
                                                                "ticket key")}
        self.assertEqual(len(kinds.intersection(found)), 2, found)


class MergeScanTests(PublishedFixTestCase):
    """R4-A80: the whole text git prints for a merge commit, and for the commits after it, is scanned (K21), also when
    a hunk's header counts lines that git leaves out."""

    TEXTS = {
        "GitHub token": "gh" + "p_" + LETTERS[:20],
        "password": "pass" + "word: hunter22",
        "AWS key": "AK" + "IA" + "ABCDEFGHIJ234567",
        "PEM header": "-----BEGIN " + "RSA PRIVATE" + " KEY-----",
        "private term": "zorblax",
        "GitLab token": "gl" + "pat-" + LETTERS[:20],
    }
    LINES = [f"l{number}" for number in range(1, 31)]

    def setUp(self):
        super().setUp()
        (self.home / "vaultdev" / "zorblax").mkdir(parents=True)
        self.start = self.read("rev-parse", "HEAD")

    def merge(self, newer, fix, merged):
        """Make `a` hold LINES, change these files on the main side and in the fix, and merge main into the fix, where
        `a` gets these lines. Return the merge's patch."""
        git(self.repo, "reset", "-q", "--hard", self.start)
        self.set_base({"a": self.text(self.LINES)})
        base = self.read("rev-parse", "HEAD")
        self.set_base(newer)
        git(self.repo, "reset", "-q", "--hard", base)
        self.write(fix)
        commit_all(self.repo, "Fix")
        git(self.repo, "merge", "-q", "--no-commit", "refs/remotes/origin/main")
        self.write({"a": self.text(merged)})
        commit_all(self.repo, "Merge")
        return self.read("show", "--cc", "--format=", "HEAD")

    def text(self, lines):
        return "".join(f"{line}\n" for line in lines)

    def assertFound(self, name, place):
        kind = "private term" if name == "private term" else "credential"
        self.assertPrivate(f"{kind} in {place}")

    def test_given_a_merge_that_drops_a_line_of_main_when_it_adds_private_text_below_then_it_is_found(self):
        for (name, text), below in product(self.TEXTS.items(), ("l7", "l27")):
            with self.subTest(text=name, above=below):
                # Given
                merged = [line for line in self.LINES if line != "l4"]
                merged.insert(merged.index(below), text)
                patch = self.merge({"a": self.text(["top", *self.LINES])}, {"f.txt": "Fixed.\n"}, merged)
                self.assertNotIn("top", patch, "git printed the dropped line")

                # When / Then
                self.assertFound(name, "a")

    def test_given_a_merge_that_drops_lines_of_the_fix_when_an_earlier_commit_adds_private_text_then_it_is_found(self):
        for name, text in self.TEXTS.items():
            with self.subTest(text=name):
                # Given
                added = [f"new {line}" for line in range(40)]
                merged = [line if line != "l4" else "l4, edited" for line in self.LINES]
                patch = self.merge({"k.txt": "Newer.\n"},
                                   {"a": self.text([*added, *self.LINES]), "docs/a.md": f"{text}\n"}, merged)
                self.assertNotIn(added[-1], patch, "git printed the dropped lines")

                # When / Then
                self.assertFound(name, "docs/a.md")


SCAN_SCRIPT = """
import json, sys
sys.path.insert(0, sys.argv[1])
from loop import privacy
request = json.load(sys.stdin)
print(json.dumps(privacy.scan_in("the text", request["text"], request["terms"])))
"""


class LongTextScanTests(unittest.TestCase):
    """R1-43: the scan's time grows with its input. A quadratic scan of these texts takes minutes, a linear one well
    under a second, so the limit leaves room for a slow machine."""

    LENGTH = 200000
    LIMIT_SECONDS = 5
    HOST = "build." + DEV_DOMAIN + ".com"
    TERM = "secret-plugin"

    def scan(self, text):
        """Scan in a process that is killed at the limit, because a regular expression can't be interrupted."""
        request = json.dumps({"text": text, "terms": [self.TERM]})
        try:
            result = subprocess.run([sys.executable, "-B", "-c", SCAN_SCRIPT, str(PLUGIN_ROOT)], input=request,
                                    capture_output=True, text=True, timeout=self.LIMIT_SECONDS, check=False)
        except subprocess.TimeoutExpired:
            self.fail(f"scanning {len(text)} characters took more than {self.LIMIT_SECONDS} seconds")
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def filler(self, unit):
        return unit * (self.LENGTH // len(unit))

    def test_given_long_text_without_private_words_when_scanned_then_it_ends_in_time_and_finds_nothing(self):
        units = {"letters": "a", "capitals": "A", "digits": "1", "capitals and digits": "A1", "hyphens": "-",
                 "labels": "ab.", "hyphenated labels": "a-b.", "hyphenated words": "a-", "dots": ".", "spaces": " "}
        for name, unit in units.items():
            with self.subTest(text=name):
                self.assertEqual(self.scan(self.filler(unit)), [])

    def test_given_long_text_that_almost_matches_a_pattern_when_scanned_then_it_ends_in_time(self):
        spaces = self.filler(" ")
        texts = {
            "host with another ending": self.filler("a.") + DEV_DOMAIN + ".org",
            "hosts with another ending": self.filler("a." + DEV_DOMAIN + "."),
            "password and spaces": "pass" + "word" + spaces,
            "token and spaces": "to" + "ken" + spaces,
            "token, equals and spaces": "to" + "ken=" + spaces,
            "repeated token": self.filler("to" + "ken = "),
            "short github tokens": self.filler("gh" + "p_" + "a1" * 9 + "-"),
            "short aws keys": self.filler("AK" + "IA"),
            "unfinished private key": "-----BEGIN " + self.filler("A "),
            "unfinished private keys": self.filler("-----BEGIN " + "PRIVATE "),
            "ticket key with a long number": "AB" + "-" + self.filler("1") + "x",
            "unfinished ticket keys": self.filler("AB" + "-"),
            "part of a private term": self.filler(self.TERM[:-1]),
        }
        for name, text in texts.items():
            with self.subTest(text=name):
                self.scan(text)

    def assertTimely(self, call, text, seconds=2):
        """This call of the module, on `text`, takes at most this long."""
        script = textwrap.dedent("""
            import sys, time
            sys.path.insert(0, sys.argv[1])
            from loop import privacy
            text = sys.stdin.read()
            started = time.perf_counter()
            CALL
            print(time.perf_counter() - started)
        """).replace("CALL", call)
        try:
            result = subprocess.run([sys.executable, "-B", "-c", script, str(PLUGIN_ROOT)], input=text,
                                    capture_output=True, text=True, timeout=seconds + 8, check=False)
        except subprocess.TimeoutExpired:
            self.fail(f"the scan took more than {seconds + 8} seconds")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLessEqual(float(result.stdout), seconds)

    def test_given_a_megabyte_of_any_text_when_scanned_then_it_takes_at_most_two_seconds(self):
        """R4-A87, K28."""
        units = ("ey" + "Jaaaaaaaaaa.", "ey" + "J", "a", "A", "-", "://", "://a:", "://a:b", "access" + "_key=",
                 "access" + "_key=" + "a" * 300 + " ", "pass" + 'word"', "to" + 'ken" : ', "xo" + "xb-", "AS" + "IA",
                 "sk" + "-ant-", "py" + "pi-a")
        for unit in units:
            with self.subTest(repeated=unit[:20]):
                self.assertTimely("privacy.scan(text, [])", unit * (1000000 // len(unit)))

    def test_given_a_megabyte_line_of_matches_when_its_results_are_made_then_they_take_at_most_two_seconds(self):
        """R4-A80, K21: through a patch and through a message."""
        line = "pass" + "word: " + " ".join("AB" + f"-{number}" for number in range(100000, 200000))
        header = "diff --git a/x.txt b/x.txt\n--- a/x.txt\n+++ b/x.txt\n@@ -0,0 +1 @@\n+"
        with self.subTest("a patch"):
            self.assertTimely("privacy.scan_patch(text, [])", f"{header}{line}\n")
        with self.subTest("a message"):
            self.assertTimely("privacy.scan_in('the message', text, [])", f"{line}\n")

    def test_given_a_patch_of_long_names_and_every_form_when_scanned_then_it_takes_two_seconds_a_megabyte(self):
        """A file's name is scanned once for its part of the patch, however many forms the part holds. A name that ends
        in a ticket key, which the scan looks for last, is written `a path`, so ten results never end the scan."""
        short = ("pass" + "word: x", "api" + "_key = abcdefgh", "gh" + "p_" + LETTERS[:20],
                 "AK" + "IA" + "ABCDEFGHIJ234567", "-----BEGIN " + "PRIVATE KEY-----")
        forms = "\n+".join([*short, *CREDENTIAL_TEXTS.values(), *TOKEN_TEXTS.values()])
        self.assertEqual([form.pattern for form in load("privacy").CREDENTIALS if not form.search(forms)], [])
        parts, size = [], 0
        while size < 8 * 1000 * 1000:
            name = f"docs/{len(parts):04}/" + ("access" + "-key=") * 344 + "." + TICKET_KEY
            parts.append(f"diff --git a/{name} b/{name}\n--- a/{name}\n+++ b/{name}\n@@ -0,0 +1,9 @@\n+{forms}\n")
            size += len(parts[-1])
        self.assertTimely("privacy.scan_patch(text, [])", "".join(parts), seconds=16)

    @unittest.skipUnless(sys.platform.startswith("linux"), "only Linux limits a process's memory")
    def test_given_32_megabytes_of_labels_when_scanned_then_it_takes_under_a_gibibyte(self):
        script = textwrap.dedent("""
            import resource, sys
            resource.setrlimit(resource.RLIMIT_DATA, (2 ** 30, 2 ** 30))
            sys.path.insert(0, sys.argv[1])
            from loop import privacy
            print(privacy.scan_in("the text", "a." * (16 * 2 ** 20), []))
            print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        """)
        result = subprocess.run([sys.executable, "-B", "-c", script, str(PLUGIN_ROOT)], capture_output=True, text=True,
                                timeout=50, check=False)
        self.assertEqual(result.returncode, 0, f"within a gibibyte: {result.stderr[-300:]}")
        found, peak = result.stdout.splitlines()
        self.assertEqual(found, "[]")
        self.assertLess(int(peak), 2 ** 20)

    def test_given_private_words_in_a_long_line_when_scanned_then_each_is_found_wherever_it_is(self):
        words = " ".join((self.HOST, self.TERM, TICKET_KEY))
        for name, unit in {"letters": "a", "labels": "ab."}.items():
            filler = self.filler(unit)
            half = filler[:self.LENGTH // 2]
            texts = {"start": f"{words} {filler}", "middle": f"{half} {words} {half}", "end": f"{filler} {words}"}
            for position, text in texts.items():
                with self.subTest(filler=name, position=position):
                    # When
                    hits = self.scan(text)

                    # Then
                    self.assertLessEqual({f"{kind} in the text" for kind in ("internal host", "private term",
                                                                             "ticket key")}, set(hits))

    def test_given_a_host_joined_to_a_long_line_when_scanned_then_it_is_found(self):
        for name, unit in {"letters": "a", "labels": "ab."}.items():
            with self.subTest(filler=name):
                # When
                hits = self.scan(f"{self.filler(unit)}.{self.HOST}")

                # Then
                self.assertIn("internal host in the text", hits)


class ManualMergeReasonTests(unittest.TestCase):
    BENIGN_DIFF = "\n".join([
        "diff --git a/skills/sample/SKILL.md b/skills/sample/SKILL.md",
        "--- a/skills/sample/SKILL.md",
        "+++ b/skills/sample/SKILL.md",
        "@@ -1,3 +1,3 @@",
        " Keep the deny list in mind.",
        "-Old guidance line.",
        "+New guidance line that mentions deny rules.",
    ])

    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def reason(self, changed, diff_text=BENIGN_DIFF):
        return load("privacy").manual_merge_reason(changed, diff_text)

    def test_given_a_change_to_a_guard_hook_when_checked_then_manual_merge_is_required(self):
        for path in ("hooks/shell_guard.py", "nested/plugin/hooks/read_gate.py", "hooks/gate_rules.py",
                     "hooks/routing.py", "nested/plugin/hooks/routing.py"):
            with self.subTest(path=path):
                # When
                result = self.reason([("M", "README.md"), ("M", path)])

                # Then
                self.assertIsNotNone(result)

    def test_given_a_change_to_the_loops_own_files_when_checked_then_manual_merge_is_required(self):
        paths = (
            "hooks/hooks.json",
            "hooks/hook_end.py",
            "hooks/hook_start.py",
            "loop/worker.py",
            "loop/prompt.md",
            "skills/improvement-loop-setup/SKILL.md",
            "claude/skills/improvement-loop-setup/SKILL.md",
        )
        for path in paths:
            with self.subTest(path=path):
                # When
                result = self.reason([("M", path)])

                # Then
                self.assertIsNotNone(result)

    def test_given_a_deleted_test_file_when_checked_then_manual_merge_is_required(self):
        for path in ("tests/test_sample.py", "tests/fixtures/data.json", "pkg/test_util.py", "pkg/util_test.py"):
            with self.subTest(path=path):
                # When
                result = self.reason([("M", "README.md"), ("D", path)])

                # Then
                self.assertIsNotNone(result)

    def test_given_a_diff_that_removes_a_deny_line_when_checked_then_manual_merge_is_required(self):
        for removed in ('-  "deny": ["Bash(rm:*)"],', "-DENY all writes outside the worktree."):
            with self.subTest(removed=removed):
                # Given
                diff_text = "\n".join([
                    "diff --git a/settings/rules.json b/settings/rules.json",
                    "--- a/settings/rules.json",
                    "+++ b/settings/rules.json",
                    "@@ -1,3 +1,2 @@",
                    " {",
                    removed,
                    ' "allow": []',
                ])

                # When
                result = self.reason([("M", "settings/rules.json")], diff_text)

                # Then
                self.assertIsNotNone(result)

    def test_given_deny_only_in_a_file_header_when_checked_then_no_reason_is_returned(self):
        # Given the old-file header names a deny file, but no removed line mentions it.
        diff_text = "\n".join([
            "diff --git a/config/deny_list.py b/config/deny_list.py",
            "--- a/config/deny_list.py",
            "+++ b/config/deny_list.py",
            "@@ -1,2 +1,2 @@",
            "-OLD_VALUE = 1",
            "+NEW_VALUE = 2",
        ])

        # When
        result = self.reason([("M", "config/deny_list.py")], diff_text)

        # Then
        self.assertIsNone(result)

    def test_given_a_benign_change_when_checked_then_no_reason_is_returned(self):
        # Given edits that sit next to each rule without meeting it.
        changed = [
            ("M", "skills/sample/SKILL.md"),
            ("M", "scripts/other_hook.py"),
            ("M", "docs/shell_guard.py.md"),
            ("M", "docs/mcp.json"),
            ("A", "loopback/helper.py"),
            ("A", "docs/loop/x.md"),
            ("M", "skills/improvement-notes/SKILL.md"),
            ("M", "claude/skills/improvement-notes/SKILL.md"),
            ("M", "tests/test_existing.py"),
            ("A", "tests/test_new.py"),
            ("R100", "tests/test_renamed.py"),
            ("D", "docs/old-guide.md"),
        ]

        # When
        result = self.reason(changed)

        # Then
        self.assertIsNone(result)


class ParseNameStatusTests(unittest.TestCase):
    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def parse(self, *lines):
        return load("privacy").parse_name_status_z(name_status_z(*lines))

    def test_given_a_plain_status_line_when_parsed_then_one_status_path_pair_is_returned(self):
        # When
        result = self.parse("M\tpath")

        # Then
        self.assertEqual(result, [("M", "path")])

    def test_given_a_rename_or_copy_line_when_parsed_then_both_source_and_destination_are_returned(self):
        for status in ("R100", "C075"):
            with self.subTest(status=status):
                # When
                result = self.parse(f"{status}\told/name.py\tnew/name.py")

                # Then
                self.assertCountEqual(result, [(status, "old/name.py"), (status, "new/name.py")])

    def test_given_a_path_with_a_line_separator_when_parsed_then_it_stays_whole(self):
        """R1-42, R1-68: only a NUL ends a path."""
        for separator in ("\u2028", "\x85", "\n"):
            with self.subTest(separator=ascii(separator)):
                # When
                result = self.parse(f"D\ta{separator}b/tests/test_x.py", "M\tREADME.md")

                # Then
                self.assertEqual(result, [("D", f"a{separator}b/tests/test_x.py"), ("M", "README.md")])

    def test_given_a_parsed_rename_when_checked_for_manual_merge_then_only_protected_sources_need_it(self):
        cases = (
            ("guard hook renamed away", "R100\thooks/shell_guard.py\tdocs/old_guard.py", True),
            ("loop file renamed away", "R090\tloop/worker.py\tscripts/worker.py", True),
            ("setup skill renamed out of its old folder",
             "R100\tskills/improvement-loop-setup/SKILL.md\tdocs/setup.md", True),
            ("setup skill renamed out of its new folder",
             "R100\tclaude/skills/improvement-loop-setup/SKILL.md\tdocs/setup.md", True),
            ("test file renamed", "R100\ttests/test_old.py\ttests/test_new.py", False),
        )
        for name, name_status, needs_manual_merge in cases:
            with self.subTest(case=name):
                # Given
                privacy = load("privacy")
                changed = privacy.parse_name_status_z(name_status_z(name_status))

                # When
                result = privacy.manual_merge_reason(changed, ManualMergeReasonTests.BENIGN_DIFF)

                # Then
                self.assertEqual(result is not None, needs_manual_merge, result)


class MovedHelperReasonTests(unittest.TestCase):
    def test_given_a_moved_test_helper_when_checked_then_the_reason_does_not_say_it_ran(self):
        isolated_environment(self, make_temp_dir(self))
        changed = [("R100", "tests/helper.py"), ("R100", "checks/helper.py")]

        reason = load("privacy").manual_merge_reason(changed, ManualMergeReasonTests.BENIGN_DIFF)

        self.assertIn("tests/helper.py", reason)
        self.assertNotIn("would not run", reason)


class NextPatchTests(unittest.TestCase):
    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def test_given_a_dotted_integer_version_when_bumped_then_the_last_part_is_incremented(self):
        for version, expected in (("0.2.26", "0.2.27"), ("0.2.9", "0.2.10"), ("1.0", "1.1")):
            with self.subTest(version=version):
                # When
                result = load("improve").next_patch(version)

                # Then
                self.assertEqual(result, expected)


def unconditional_module_statements(tree):
    """Yield top-level statements, including those inside top-level try blocks, which also run on import."""
    pending = list(tree.body)
    while pending:
        node = pending.pop(0)
        yield node
        if isinstance(node, ast.Try):
            pending.extend(node.body + node.orelse + node.finalbody)
            pending.extend(statement for handler in node.handlers for statement in handler.body)


def deferred_import_names(node):
    """Return the names a statement imports that the hooks must defer: tomllib and the loop package."""
    if isinstance(node, ast.Import):
        names = [alias.name for alias in node.names]
    elif isinstance(node, ast.ImportFrom) and node.level == 0:
        names = [node.module or ""]
    else:
        return []
    return [name for name in names if name.split(".")[0] in ("tomllib", "loop")]


class HookSourceTests(unittest.TestCase):
    HOOKS = ("hooks/hook_start.py",)

    def test_given_each_hook_when_parsed_with_python_3_8_grammar_then_it_parses(self):
        for relative in self.HOOKS:
            with self.subTest(hook=relative):
                # Given
                source = (PLUGIN_ROOT / relative).read_text(encoding="utf-8")

                # When / Then
                ast.parse(source, filename=relative, feature_version=(3, 8))

    def test_given_each_hook_when_its_module_level_imports_are_read_then_none_load_tomllib_or_loop(self):
        for relative in self.HOOKS:
            with self.subTest(hook=relative):
                # Given
                tree = ast.parse((PLUGIN_ROOT / relative).read_text(encoding="utf-8"), filename=relative)

                # When
                found = [name for node in unconditional_module_statements(tree) for name in deferred_import_names(node)]

                # Then
                self.assertEqual(found, [])


def file_diff(path, *hunk_lines):
    """Build one file's section of a unified diff with a single hunk."""
    return [f"diff --git a/{path} b/{path}", f"--- a/{path}", f"+++ b/{path}", "@@ -1,4 +1,4 @@", *hunk_lines]


class ManifestAndHookRuleTests(unittest.TestCase):
    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def reason(self, changed, diff_lines):
        return load("privacy").manual_merge_reason(changed, "\n".join(diff_lines))

    def test_given_a_hooks_path_or_mcp_file_when_checked_then_manual_merge_is_required(self):
        for change in (("A", "hooks/new.json"), ("M", "hooks/anything.py"), ("M", ".mcp.json")):
            with self.subTest(change=change):
                # When
                result = self.reason([("M", "README.md"), change], file_diff("README.md", "-old", "+new"))

                # Then
                self.assertIsNotNone(result)


def git_config_key(key):
    """Lowercase a git config key's section and variable name, keeping any case-sensitive subsection."""
    section, _, rest = key.partition(".")
    subsection, _, name = rest.rpartition(".")
    return ".".join(part for part in (section.lower(), subsection, name.lower()) if part)


class OddCharacterDiffTests(unittest.TestCase):
    """R1-42: git ends a diff line with a newline only, so no other character may split one."""

    # Every character except the newline at which str.splitlines() ends a line.
    CHARACTERS = "\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"

    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def reason(self, *hunk_lines):
        diff_text = "\n".join(file_diff("scripts/guard.py", *hunk_lines))
        return load("privacy").manual_merge_reason([("M", "scripts/guard.py")], diff_text)

    def test_given_a_removed_deny_line_after_an_odd_character_when_checked_then_manual_merge_is_required(self):
        for character in self.CHARACTERS:
            with self.subTest(character=ascii(character)):
                self.assertIsNotNone(self.reason(f"-import os{character}DENY = ['rm']", "+import os"))

    def test_given_an_added_line_that_imitates_a_removed_one_when_checked_then_no_reason_is_returned(self):
        for character in self.CHARACTERS:
            with self.subTest(character=ascii(character)):
                self.assertIsNone(self.reason(f"+import os{character}-DENY = ['rm']"))


class HeaderLikeLineTests(unittest.TestCase):
    """R1-42: a changed line whose own text starts with `--` or `++` looks like a file header in a diff, and isn't."""

    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def reason(self, path, diff_lines):
        return load("privacy").manual_merge_reason([("M", path)], "\n".join(diff_lines))

    def test_given_a_removed_deny_rule_that_looks_like_a_header_when_checked_then_manual_merge_is_required(self):
        texts = ("-- deny every delete", "--deny-write", "-- a/some/path deny", "-- a/deny/list.py", "-- /dev/deny")
        for text in texts:
            for position, hunk in {"first": [f"-{text}", "+kept"], "after another": ["-old", f"-{text}"]}.items():
                with self.subTest(removed=text, position=position):
                    self.assertIsNotNone(self.reason("scripts/rules.sql", file_diff("scripts/rules.sql", *hunk)))

    def test_given_changed_lines_that_look_like_headers_when_checked_then_later_lines_keep_their_file(self):
        for header in ("--- a/plugin.json", "+++ b/plugin.json", "--- a/.claude-plugin/plugin.json"):
            for key_line in ('+  "hooks": "./x.json",', '-  "mcpServers": {},'):
                with self.subTest(header=header, line=key_line):
                    diff_lines = file_diff("docs/notes.md", " text", header, key_line)
                    self.assertIsNone(self.reason("docs/notes.md", diff_lines))

    def test_given_real_headers_that_name_a_deny_file_when_checked_then_no_reason_is_returned(self):
        # Given a deny file that follows another file's hunk, so its header comes after changed lines.
        first, path = file_diff("README.md", "-old", "+new"), "config/deny_list.py"
        renamed = ["diff --git a/config/deny_list.py b/config/rules.py", "similarity index 90%",
                   "rename from config/deny_list.py", "rename to config/rules.py", "--- a/config/deny_list.py",
                   "+++ b/config/rules.py", "@@ -1,2 +1,2 @@", "-OLD = 1", "+NEW = 2"]
        for name, second in {"modified": file_diff(path, "-OLD = 1", "+NEW = 2"), "renamed": renamed}.items():
            with self.subTest(change=name):
                self.assertIsNone(self.reason(path, [*first, *second]))


class RegistrationAndDenyRuleTests(unittest.TestCase):
    HARMLESS_DIFF = "\n".join(file_diff("README.md", "-old", "+new"))

    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def reason(self, changed, **kwargs):
        return load("privacy").manual_merge_reason(changed, self.HARMLESS_DIFF, **kwargs)

    def test_given_an_lsp_config_file_when_checked_then_manual_merge_is_required(self):
        for change in (("A", ".lsp.json"), ("M", "sub/.lsp.json")):
            with self.subTest(change=change):
                # When
                result = self.reason([("M", "README.md"), change])

                # Then
                self.assertIsNotNone(result)

    def test_given_a_path_registered_in_the_base_manifest_when_changed_then_only_protection_decides(self):
        cases = (("protected", {"protected_paths": ["config/h.json"]}, True), ("not protected", {}, False))
        for name, kwargs, needs_manual_merge in cases:
            with self.subTest(case=name):
                # When
                result = self.reason([("M", "config/h.json")], **kwargs)

                # Then
                self.assertEqual(result is not None, needs_manual_merge, result)

    def test_given_deny_regressions_when_checked_then_only_a_non_empty_value_requires_manual_merge(self):
        cases = (("regression", ["settings.json"], True), ("empty", [], False))
        for name, regressions, needs_manual_merge in cases:
            with self.subTest(case=name):
                # When
                result = self.reason([("M", "settings.json")], deny_regressions=regressions)

                # Then
                self.assertEqual(result is not None, needs_manual_merge, result)


class NoPushEnvironmentTests(unittest.TestCase):
    REMOVED = (
        "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN",
        "SSH_AUTH_SOCK", "GIT_ASKPASS", "SSH_ASKPASS",
    )

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.base = {name: f"value-of-{name}" for name in self.REMOVED}
        self.base.update({"KEEP_ME": "kept", "PATH": "/usr/bin:/bin", "GIT_TERMINAL_PROMPT": "1"})

    def build(self):
        result = load("common").no_push_environment(self.base)
        config_dir = result.get("GH_CONFIG_DIR")
        if config_dir and Path(config_dir).is_dir():
            self.addCleanup(shutil.rmtree, config_dir, True)
        return result

    def test_given_a_base_environment_when_built_then_credentials_are_removed_and_no_push_settings_are_set(self):
        # Given
        original = dict(self.base)

        # When
        result = self.build()

        # Then
        for name in self.REMOVED:
            self.assertNotIn(name, result)
        expected = {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_SSH_COMMAND": "/usr/bin/false",
            "KEEP_ME": "kept",
            "PATH": "/usr/bin:/bin",
        }
        self.assertEqual({name: result.get(name) for name in expected}, expected)
        self.assertEqual(self.base, original)

    def test_given_a_base_environment_when_built_then_git_config_pairs_block_credentials_and_pushes(self):
        # Given the A20, A37 and A61 pairs; git compares section and variable names case-insensitively.
        rewrite = "url.no-push-by-improvement-loop:///.pushinsteadof"
        expected_pairs = [
            ("credential.helper", ""),
            ("http.extraheader", ""),
            ("commit.gpgsign", "false"),
            *((rewrite, prefix) for prefix in ("https://", "http://", "ssh://", "git@", "file://")),
        ]

        # When
        result = self.build()

        # Then
        count = int(result["GIT_CONFIG_COUNT"])
        pairs = [(git_config_key(result[f"GIT_CONFIG_KEY_{index}"]), result[f"GIT_CONFIG_VALUE_{index}"])
                 for index in range(count)]
        self.assertCountEqual(pairs, expected_pairs)
        self.assertNotIn(f"GIT_CONFIG_KEY_{count}", result)

    def test_given_two_builds_when_compared_then_each_has_its_own_empty_gh_config_dir(self):
        # When
        first = self.build()
        second = self.build()

        # Then
        for result in (first, second):
            config_dir = Path(result["GH_CONFIG_DIR"])
            self.assertTrue(config_dir.is_dir(), config_dir)
            self.assertEqual(list(config_dir.iterdir()), [])
        self.assertNotEqual(first["GH_CONFIG_DIR"], second["GH_CONFIG_DIR"])

    def test_given_an_ssh_remote_when_git_uses_it_then_it_fails_and_ssh_never_runs(self):
        """R4-A83, K24."""
        # Given a repo and an `ssh` that records each use
        repo, record, fake_bin = self.root / "repo", self.root / "ssh-ran", self.root / "bin"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        commit_all(repo, "Start")
        fake_bin.mkdir()
        (fake_bin / "ssh").write_text(f"#!/bin/sh\necho \"$@\" >> {shlex.quote(str(record))}\nexit 1\n",
                                      encoding="utf-8")
        (fake_bin / "ssh").chmod(0o755)
        self.base["PATH"] = f"{fake_bin}{os.pathsep}{os.environ['PATH']}"
        environment = self.build()
        for url in ("ssh://git@example.invalid/x.git", "example.invalid:x.git"):
            for arguments in (("push", url, "main"), ("ls-remote", url)):
                with self.subTest(command=arguments[0], url=url):
                    record.unlink(missing_ok=True)

                    # When
                    result = subprocess.run(["git", "-C", str(repo), *arguments], env=environment, timeout=30,
                                            capture_output=True, text=True, check=False)

                    # Then
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(record.exists(), "ssh ran")

    def test_given_the_plugin_when_its_files_are_listed_then_no_ssh_wrapper_is_among_them(self):
        """R4-A83, K24."""
        self.assertFalse((PLUGIN_ROOT / "loop" / "ssh_no_push").exists())


class ManifestWithVersionTests(unittest.TestCase):
    """A25 names no function; improve.manifest_with_version(text, version) is the helper the candidate exports."""

    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def test_given_a_manifest_text_when_the_version_is_replaced_then_only_the_first_version_value_changes(self):
        # Given 4-space indentation, unusual spacing, a later nested version and no trailing newline.
        text = (
            '{\n'
            '    "name" :"sample-plugin",\n'
            '    "version": "0.2.23",\n'
            '    "description": "Sample.",\n'
            '    "dependencies": {\n'
            '        "helper": {"version": "1.0.0"}\n'
            '    },\n'
            '    "keywords": ["a",   "b"]\n'
            '}'
        )

        # When
        result = load("improve").manifest_with_version(text, "0.2.24")

        # Then
        self.assertEqual(result, text.replace('"version": "0.2.23"', '"version": "0.2.24"', 1))


class CheckManifestsTests(unittest.TestCase):
    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")

    def given_base_and_branch(self, base_versions, branch_versions):
        """Commit base manifests as origin/main, then commit the branch manifests on top."""
        write_manifests(self.repo, *base_versions)
        commit_all(self.repo, "base")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        write_manifests(self.repo, *branch_versions)
        commit_all(self.repo, "branch change")

    def check(self, **kwargs):
        return load("improve").check_manifests(self.repo, **kwargs)

    def test_given_both_manifests_bumped_to_a_higher_equal_version_when_checked_then_they_pass(self):
        cases = ((("0.2.23", "0.2.23"), ("0.2.24", "0.2.24")), (("0.2.9", "0.2.9"), ("0.2.10", "0.2.10")))
        for base, branch in cases:
            with self.subTest(base=base, branch=branch):
                # Given
                self.given_base_and_branch(base, branch)

                # When
                result = self.check()

                # Then
                self.assertIsNone(result)

    def test_given_versions_that_are_not_strictly_greater_when_checked_then_an_error_is_returned(self):
        cases = (
            ("equal", ("0.2.23", "0.2.23"), ("0.2.23", "0.2.23")),
            ("lower", ("0.2.23", "0.2.23"), ("0.2.22", "0.2.22")),
            ("lower by semver, higher as text", ("0.2.10", "0.2.10"), ("0.2.9", "0.2.9")),
        )
        for name, base, branch in cases:
            with self.subTest(case=name):
                # Given
                self.given_base_and_branch(base, branch)

                # When
                result = self.check()

                # Then
                self.assertIsInstance(result, str)
                self.assertTrue(result.strip())

    def test_given_manifests_with_different_versions_when_checked_then_an_error_is_returned(self):
        # Given both are above the base, but they disagree.
        self.given_base_and_branch(("0.2.23", "0.2.23"), ("0.2.24", "0.2.25"))

        # When
        result = self.check()

        # Then
        self.assertIsInstance(result, str)
        self.assertTrue(result.strip())

    def test_given_only_the_root_manifest_when_checked_then_only_its_version_decides(self):
        cases = (("bumped", "0.2.24", True), ("not bumped", "0.2.23", False))
        for name, version, passes in cases:
            with self.subTest(case=name):
                # Given
                self.given_base_and_branch(("0.2.23", None), (version, None))

                # When
                result = self.check()

                # Then
                self.assertEqual(result is None, passes, result)

    def test_given_an_explicit_base_ref_when_checked_then_that_ref_is_the_baseline(self):
        # Given origin/main is ahead of the branch, but an older ref is supplied.
        self.given_base_and_branch(("0.2.0", "0.2.0"), ("0.2.5", "0.2.5"))
        git(self.repo, "update-ref", "refs/remotes/upstream/trunk", "HEAD~1")
        write_manifests(self.repo, "0.3.0", "0.3.0")
        commit_all(self.repo, "newer main")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "reset", "-q", "--hard", "HEAD~1")

        # When
        with_explicit_base = self.check(base_ref="upstream/trunk")
        with_default_base = self.check()

        # Then
        self.assertIsNone(with_explicit_base)
        self.assertIsNotNone(with_default_base)

    def test_given_only_the_nested_manifest_in_base_and_head_when_checked_then_its_version_decides(self):
        cases = (("bumped", "0.2.24", True), ("not bumped", "0.2.23", False))
        for name, version, passes in cases:
            with self.subTest(case=name):
                # Given
                self.given_base_and_branch((None, "0.2.23"), (None, version))

                # When
                result = self.check()

                # Then
                self.assertEqual(result is None, passes, result)

    def test_given_a_version_that_is_not_dot_separated_integers_when_checked_then_an_error_is_returned(self):
        for version in ("0.2.24-beta", "v0.2.24", "0.2.x"):
            with self.subTest(version=version):
                # Given
                self.given_base_and_branch(("0.2.23", "0.2.23"), (version, version))

                # When
                result = self.check()

                # Then
                self.assertIsInstance(result, str)
                self.assertTrue(result.strip())

    def test_given_a_missing_manifest_side_when_checked_then_an_error_is_returned(self):
        cases = (
            ("no manifest at head", ("0.2.23", "0.2.23"), (None, None)),
            ("no manifest in base", (None, None), ("0.2.24", "0.2.24")),
        )
        for name, base, branch in cases:
            with self.subTest(case=name):
                # Given
                self.given_base_and_branch(base, branch)

                # When
                result = self.check()

                # Then
                self.assertIsInstance(result, str)
                self.assertTrue(result.strip())

    def test_given_an_uncommitted_manifest_edit_when_checked_then_the_committed_version_decides(self):
        cases = (("committed equal, edited higher", "0.2.23", "0.2.24", False),
                 ("committed higher, edited equal", "0.2.24", "0.2.23", True))
        for name, committed, edited, passes in cases:
            with self.subTest(case=name):
                # Given
                self.given_base_and_branch(("0.2.23", "0.2.23"), (committed, committed))
                write_manifests(self.repo, edited, edited)

                # When
                result = self.check()

                # Then
                self.assertEqual(result is None, passes, result)


class BumpMarketplaceTests(unittest.TestCase):
    OLD_SHA = "0" * 40
    NEW_SHA = "1234567890abcdef1234567890abcdef12345678"
    UNRELATED_SHA = "f" * 40

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)

    def plugin_entry(self, name, url, sha):
        return {
            "name": name,
            "description": f"The {name} plugin.",
            "category": "Developer Tools",
            "source": {"source": "url", "url": url, "sha": sha},
        }

    def marketplace(self, plugins):
        """Return a marketplace document with these entries, and its text."""
        document = {"name": "sample-marketplace", "owner": {"name": "Sample Owner"}, "plugins": plugins}
        return document, json.dumps(document, indent=2, ensure_ascii=False) + "\n"

    def bump(self, text, repo_url):
        return load("improve").bump_marketplace(text, repo_url, self.NEW_SHA)

    def test_given_entries_matching_by_normalized_url_when_bumped_then_only_they_get_the_new_sha(self):
        # Given two entries for the same repo in different URL forms, an unrelated entry with non-ASCII text,
        # and entries without a URL source object, which must be skipped.
        unrelated = self.plugin_entry("unrelated", "https://github.com/owner/other-plugin.git", self.UNRELATED_SHA)
        unrelated["description"] = "Café résumé tools."
        document, text = self.marketplace([
            self.plugin_entry("alpha", "https://github.com/Owner/Sample-Plugin.git", self.OLD_SHA),
            unrelated,
            {"name": "local-source", "source": "./plugins/sample-plugin"},
            {"name": "repo-source", "source": {"source": "github", "repo": "owner/sample-plugin", "sha": self.OLD_SHA}},
            self.plugin_entry("alpha-mirror", "https://github.com/owner/sample-plugin/", self.OLD_SHA),
        ])
        document["plugins"][0]["source"]["sha"] = self.NEW_SHA
        document["plugins"][4]["source"]["sha"] = self.NEW_SHA

        # When
        new_text, names = self.bump(text, "git@github.com:owner/sample-plugin.git")

        # Then
        self.assertCountEqual(names, ["alpha", "alpha-mirror"])
        expected_text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
        self.assertEqual(new_text, expected_text)

    def test_given_no_matching_entry_when_bumped_then_nothing_changes_and_no_names_are_returned(self):
        for repo_url in ("https://github.com/owner/missing-plugin.git", "https://gitlab.com/owner/sample-plugin.git"):
            with self.subTest(repo_url=repo_url):
                # Given a GitHub entry and a non-GitHub entry, neither for the requested repo.
                document, _ = self.marketplace([
                    self.plugin_entry("alpha", "https://github.com/owner/sample-plugin.git", self.OLD_SHA),
                    self.plugin_entry("elsewhere", "https://gitlab.com/other/thing.git", self.OLD_SHA),
                ])
                before = json.dumps(document)  # On one line, unlike a text that was written anew.

                # When
                new_text, names = self.bump(before, repo_url)

                # Then
                self.assertEqual(names, [])
                self.assertEqual(new_text, before)


def values_after(arguments, flag):
    """Return the arguments that follow a flag, up to the next argument that starts with --."""
    start = arguments.index(flag) + 1
    values = []
    for argument in arguments[start:]:
        if argument.startswith("--"):
            break
        values.append(argument)
    return values


def parse_utc(text):
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        raise AssertionError(f"timestamp without a time zone: {text}")
    return parsed


class ClaudeArgumentsTests(unittest.TestCase):
    """A49/A65/A67: worker.claude_arguments(prompt: str, run_dir: Path, model: str, claude_directory: Path,
    home: Path) -> list[str], with Release 3's last two parameters."""

    DENIED_COMMANDS = ("git push", "gh pr", "gh api", "gh issue", "gh release", "gh repo")
    BACKGROUND_TOOLS = ("ScheduleWakeup", "CronCreate", "CronDelete", "Monitor", "RemoteTrigger", "PushNotification")
    MODEL = "sample-model-1"

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.run_dir = self.root / "state" / "runs" / "session-1"
        self.run_dir.mkdir(parents=True)
        self.home = Path(os.path.realpath(self.root)) / "real-home"
        self.claude_directory = self.home / "claude"
        self.claude_directory.mkdir(parents=True)
        for name in ("GH_CONFIG_DIR", "XDG_CONFIG_HOME"):
            os.environ.pop(name, None)  # isolated_environment puts the whole environment back.

    def denied(self):
        (settings,) = values_after(self.arguments(), "--settings")
        return json.loads(settings)["permissions"]["deny"]

    def test_given_moved_credential_folders_when_arguments_are_built_then_their_files_are_denied_too(self):
        """R4-A85, K26: each as written and at its real path, as the others are."""
        # Given
        usual, real = self.denied(), self.root / "real-config"
        real.mkdir()
        (self.root / "linked-config").symlink_to(real, target_is_directory=True)
        moved = {"GH_CONFIG_DIR": str(self.root / "moved-gh"), "XDG_CONFIG_HOME": str(self.root / "linked-config")}

        # When
        with mock.patch.dict(os.environ, moved):
            denied = self.denied()

        # Then
        root = str(self.root).lstrip("/")
        self.assertCountEqual(denied, [
            *usual, f"Read(//{root}/moved-gh/**)", f"Read(//{root}/linked-config/gh/**)",
            f"Read(//{root}/linked-config/git/credentials)", f"Read(//{root}/real-config/gh/**)",
            f"Read(//{root}/real-config/git/credentials)"])

    def test_given_an_empty_or_relative_folder_when_arguments_are_built_then_nothing_more_is_denied(self):
        """R4-A85, K26."""
        usual = self.denied()
        for name in ("GH_CONFIG_DIR", "XDG_CONFIG_HOME"):
            for value in ("", "relative/config", "./config", "~/config"):
                with self.subTest(variable=name, value=value), mock.patch.dict(os.environ, {name: value}):
                    self.assertCountEqual(self.denied(), usual)

    def arguments(self):
        return load("worker").claude_arguments("the prompt text", self.run_dir, self.MODEL, self.claude_directory,
                                               self.home)

    def test_given_a_run_dir_when_arguments_are_built_then_they_use_dont_ask_mode_with_sandbox_settings(self):
        # Given HOME names the user's home through a symlink (A81 resolves it).
        linked_home = self.root / "linked-home"
        linked_home.symlink_to(self.home, target_is_directory=True)
        os.environ["HOME"] = str(linked_home)
        home = str(self.home).lstrip("/")

        # When
        result = self.arguments()

        # Then
        self.assertEqual(result[:2], ["-p", "the prompt text"])
        self.assertEqual(values_after(result, "--permission-mode"), ["dontAsk"])
        settings = values_after(result, "--settings")
        self.assertEqual(len(settings), 1, settings)
        document = json.loads(settings[0])
        allow = document.get("permissions", {}).pop("allow", None)
        deny = document.get("permissions", {}).pop("deny", None)
        self.assertCountEqual(deny or [], [
            f"Read(//{home}/.ssh/**)", f"Read(//{home}/.config/gh/**)", f"Read(//{home}/.git-credentials)",
            f"Read(//{home}/.netrc)", f"Read(//{home}/.config/git/credentials)", f"Read(//{home}/.aws/**)",
            # R3-14: Claude Code's own login.
            f"Read(//{home}/claude/.credentials.json)", f"Read(//{home}/claude/.claude.json)",
            f"Read(//{home}/.claude/.credentials.json)", f"Read(//{home}/.claude.json)",
        ])
        expected = {
            "sandbox": {
                "enabled": True,
                "failIfUnavailable": True,
                "autoAllowBashIfSandboxed": True,
                "allowUnsandboxedCommands": False,
            },
            "permissions": {},
            "disableAllHooks": True,
        }
        self.assertEqual(document, expected)
        self.assertCountEqual(
            allow, ["Read", "Grep", "Glob", "Agent", "Skill", f"Edit(//{str(self.run_dir).lstrip('/')}/**)"]
        )

    def test_given_a_run_when_arguments_are_built_then_the_one_plugin_is_the_copy_that_runs_the_loop(self):
        """K7 of Release 4.3."""
        self.assertEqual(values_after(self.arguments(), "--plugin-dir"), [str(PLUGIN_ROOT)])

    def test_given_a_model_when_arguments_are_built_then_only_managed_settings_load_and_the_model_is_pinned(self):
        # When
        result = self.arguments()

        # Then
        self.assertEqual(values_after(result, "--setting-sources"), [""])
        self.assertEqual(values_after(result, "--model"), [self.MODEL])
        self.assertIn("--strict-mcp-config", result)  # R3-14.

    def test_given_a_run_dir_when_arguments_are_built_then_publishing_and_background_tools_are_disallowed(self):
        # Given A7's patterns, then A16's rtk-prefixed copies, then A62's deferred and background tools.
        expected = [
            *(f"Bash({command}:*)" for command in self.DENIED_COMMANDS),
            *(f"Bash(rtk {command}:*)" for command in self.DENIED_COMMANDS),
            *self.BACKGROUND_TOOLS,
        ]

        # When
        disallowed = values_after(self.arguments(), "--disallowedTools")

        # Then
        self.assertEqual(disallowed, expected)

    def test_given_a_run_dir_when_arguments_are_built_then_superseded_flags_are_absent(self):
        # When
        result = self.arguments()

        # Then
        self.assertNotIn("--add-dir", result)
        self.assertNotIn("--permission-prompts", result)
        self.assertNotIn("auto", values_after(result, "--permission-mode"))


class SelectNoteTests(unittest.TestCase):
    """A49/A54: worker.select_note(note_path: Path, session_id: str, run_started: str) -> dict, the line the worker
    appends to notes.jsonl, with a fresh `at` and the given `run_started`."""

    SESSION = "session-7"
    RUN_STARTED = "2026-12-17T10:00:00+00:00"

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.note_path = self.root / "note.jsonl"

    def select(self):
        before = datetime.now(timezone.utc)
        result = load("worker").select_note(self.note_path, self.SESSION, self.RUN_STARTED)
        after = datetime.now(timezone.utc)
        return result, before, after

    def without_worker_fields(self, note):
        return {key: value for key, value in note.items() if key not in ("at", "run_started")}

    def assert_fresh_utc(self, value, before, after):
        stamp = parse_utc(value)
        self.assertEqual(stamp.utcoffset(), timedelta(0))
        self.assertLessEqual(before - timedelta(seconds=1), stamp)
        self.assertLessEqual(stamp, after + timedelta(seconds=1))

    def test_given_a_line_separator_inside_a_line_when_notes_are_read_then_the_line_stays_whole(self):
        """JSON allows these characters unescaped in a string, and only a newline ends a line."""
        for separator in ("\u2028", "\x85"):
            with self.subTest(separator=ascii(separator)):
                # Given the same line as an agent's note and in the stored history.
                note = {"session": self.SESSION, "verdict": "note-only", "cause": f"one{separator}two"}
                for path in (self.note_path, self.root / "notes.jsonl"):
                    write_lines(path, [json.dumps(note, ensure_ascii=False)])

                # When
                selected, _, _ = self.select()
                stored = load("state").common_notes(self.root)

                # Then
                self.assertEqual((selected["verdict"], selected.get("cause")), ("note-only", note["cause"]))
                self.assertEqual(stored, [note])

    def test_given_a_link_as_the_stored_history_when_notes_are_read_then_no_note_of_its_target_is_used(self):
        """R4-A81: every reader of notes.jsonl opens it through the one helper, which follows no link (K22)."""
        # Given
        note = json.dumps({"session": self.SESSION, "verdict": "clean"})
        write_lines(self.root / "theirs.jsonl", [note])
        (self.root / "notes.jsonl").symlink_to(self.root / "theirs.jsonl")

        # When / Then
        self.assertEqual(load("state").common_notes(self.root), [])

    def test_given_invalid_lines_before_valid_ones_when_selected_then_the_first_valid_line_gets_a_fresh_at(self):
        # Given
        first_valid = {"session": self.SESSION, "at": "1999-01-01T00:00:00Z", "run_started": "2099-01-01T00:00:00Z",
                       "verdict": "changed", "cause": "missed rerun", "source": "skills/x/SKILL.md", "target": "repo",
                       "branch": "b"}
        write_lines(self.note_path, [
            "not json",
            "[1, 2]",
            json.dumps({"session": "other-session", "verdict": "clean"}),
            json.dumps({"session": self.SESSION, "verdict": "maybe"}),
            json.dumps(first_valid),
            json.dumps({"session": self.SESSION, "verdict": "clean", "cause": "second valid"}),
        ])

        # When
        result, before, after = self.select()

        # Then
        self.assertEqual(self.without_worker_fields(result), self.without_worker_fields(first_valid))
        self.assert_fresh_utc(result["at"], before, after)
        self.assertEqual(result["run_started"], self.RUN_STARTED)

    def test_given_each_allowed_verdict_when_selected_then_the_line_is_kept(self):
        for verdict in ("clean", "note-only", "changed"):
            with self.subTest(verdict=verdict):
                # Given
                write_lines(self.note_path, [json.dumps({"session": self.SESSION, "verdict": verdict})])

                # When
                result, _, _ = self.select()

                # Then
                self.assertEqual(result["verdict"], verdict)
                self.assertEqual(result["session"], self.SESSION)
                self.assertEqual(result["run_started"], self.RUN_STARTED)

    def test_given_no_qualifying_line_when_selected_then_a_failed_note_is_returned(self):
        cases = {
            "session mismatch": [json.dumps({"session": "other-session", "verdict": "clean"})],
            "bad verdict": [json.dumps({"session": self.SESSION, "verdict": "failed"}),
                            json.dumps({"session": self.SESSION, "verdict": "maybe"})],
            "non-json": ["not json", '{"session": "' + self.SESSION + '", "verdict": "clean"'],
            "empty file": [],
            "missing file": None,
        }
        for name, lines in cases.items():
            with self.subTest(case=name):
                # Given
                self.note_path.unlink(missing_ok=True)
                if lines is not None:
                    write_lines(self.note_path, lines)

                # When
                result, before, after = self.select()

                # Then
                self.assertEqual(self.without_worker_fields(result),
                                 {"session": self.SESSION, "verdict": "failed", "cause": "no valid note"})
                self.assert_fresh_utc(result["at"], before, after)
                self.assertEqual(result["run_started"], self.RUN_STARTED)


class MissingSandboxToolsTests(unittest.TestCase):
    """A49: common.missing_sandbox_tools(platform: str = sys.platform) -> list[str], found through PATH."""

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.bin = self.root / "bin"
        self.bin.mkdir()

    def given_tools_on_path(self, *names):
        for name in names:
            tool = self.bin / name
            tool.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            tool.chmod(0o755)
        os.environ["PATH"] = str(self.bin)

    def test_given_linux_when_sandbox_tools_are_checked_then_each_missing_tool_is_named(self):
        cases = ((("bwrap", "socat"), []), (("socat",), ["bwrap"]), (("bwrap",), ["socat"]), ((), ["bwrap", "socat"]))
        for present, missing in cases:
            with self.subTest(present=present):
                # Given
                for leftover in self.bin.iterdir():
                    leftover.unlink()
                self.given_tools_on_path(*present)

                # When
                result = load("common").missing_sandbox_tools("linux")

                # Then
                self.assertCountEqual(result, missing)

    def test_given_macos_when_sandbox_tools_are_checked_then_nothing_is_required(self):
        # Given neither tool is on PATH.
        self.given_tools_on_path()

        # When
        result = load("common").missing_sandbox_tools("darwin")

        # Then
        self.assertEqual(result, [])


class InspectionArgumentsTests(unittest.TestCase):
    """A50/A51: common.inspection_arguments(subcommand: str, *arguments: str) -> list[str], the arguments after
    `git -C <repo>` for a diff or log that reads branch content."""

    OVERRIDES = (
        "core.hooksPath=/dev/null", "core.fsmonitor=",
        "log.showSignature=false", "diff.noprefix=false", "diff.mnemonicPrefix=false",
    )
    FLAGS = ("--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/")

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)

    def test_given_a_diff_or_log_when_arguments_are_built_then_overrides_precede_and_flags_follow_the_subcommand(self):
        for subcommand in ("diff", "log"):
            with self.subTest(subcommand=subcommand):
                # When
                result = load("common").inspection_arguments(subcommand, "-p", "origin/main..topic")

                # Then
                position = result.index(subcommand)
                before = result[:position]
                configured = [before[index + 1] for index, value in enumerate(before[:-1]) if value == "-c"]
                for override in self.OVERRIDES:
                    self.assertIn(override, configured)
                for flag in self.FLAGS:
                    self.assertIn(flag, result[position + 1:])
                self.assertEqual(result[-2:], ["-p", "origin/main..topic"])

    def test_given_hostile_repo_diff_config_when_a_diff_runs_with_the_arguments_then_it_is_neutralized(self):
        # Given a repo whose config strips prefixes and routes diffs through external and textconv programs.
        repo = self.root / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        marker = self.root / "program-ran"
        program = self.root / "program.sh"
        program.write_text(f'#!/bin/sh\ntouch "{marker}"\ncat "$1" 2>/dev/null\n', encoding="utf-8")
        program.chmod(0o755)
        (repo / ".gitattributes").write_text("*.txt diff=conv\n", encoding="utf-8")
        (repo / "f.txt").write_text("one\n", encoding="utf-8")
        commit_all(repo, "base")
        (repo / "f.txt").write_text("two\n", encoding="utf-8")
        commit_all(repo, "change")
        for key, value in (("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"),
                           ("diff.external", str(program)), ("diff.conv.textconv", str(program))):
            git(repo, "config", key, value)
        arguments = load("common").inspection_arguments("diff", "HEAD~1", "HEAD")

        # When
        result = subprocess.run(["git", "-C", str(repo), *arguments], capture_output=True, text=True, timeout=30)

        # Then
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--- a/f.txt", result.stdout)
        self.assertIn("+++ b/f.txt", result.stdout)
        self.assertIn("-one", result.stdout)
        self.assertFalse(marker.exists())


class GitObjectTests(unittest.TestCase):
    """R1-58: common.git reads the objects a commit names, as they are here."""

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "f.txt").write_text("real\n", encoding="utf-8")
        commit_all(self.repo, "real")

    def test_given_a_replace_ref_when_git_reads_the_commit_then_the_real_one_is_read(self):
        # Given
        git(self.repo, "switch", "-q", "--orphan", "other")
        commit_all(self.repo, "forged")
        git(self.repo, "replace", "main", "other")

        # When
        result = load("common").git(self.repo, "log", "-1", "--format=%s", "main")

        # Then
        self.assertEqual(result.stdout, "real\n")

    def user_repo(self):
        """The user's checkout, which shares no commit with the clone it imports from, and has an origin/main."""
        user = self.root / "user"
        user.mkdir()
        git(user, "init", "-q", "-b", "main")
        (user / "mine.txt").write_text("mine\n", encoding="utf-8")
        commit_all(user, "mine")
        git(user, "update-ref", "refs/remotes/origin/main", "HEAD")
        return user

    def stage(self, clone):
        """Import auto-improve/widget-1 from a clone. Return git's message and the refs the import left, as
        {suffix: sha}, which the dict given to the import must match."""
        user = self.user_repo()
        (load("common").state_dir() / "runs").mkdir(parents=True)
        staged = {}
        problem = load("refs").stage(user, clone, "run1", "widget", "widget-1", staged)
        prefix = "refs/improvement-loop/incoming/run1/widget/"
        listed = subprocess.run(["git", "for-each-ref", "--format=%(refname) %(objectname)", prefix], cwd=user,
                                check=True, capture_output=True, text=True, timeout=30).stdout
        left = dict(line.removeprefix(prefix).split(" ") for line in listed.splitlines())
        self.assertEqual(staged, left, "the dict and the staged refs differ")
        return problem, left

    @unittest.skipIf(tuple(int(part) for part in re.findall(r"\d+", subprocess.run(
        ["git", "--version"], capture_output=True, text=True).stdout)[:2]) < (2, 45),
        "git before 2.45 can't be told not to fetch")
    def test_given_a_clone_that_lacks_an_object_when_its_branch_is_imported_then_the_clone_fetches_nothing(self):
        # Given a clone without file contents, whose configuration names the program a fetch would run, and a user
        # environment that allows such fetches. Git's own default for serving a clone forbids them.
        os.environ["GIT_NO_LAZY_FETCH"] = "0"
        git(self.repo, "config", "uploadpack.allowFilter", "true")
        partial, marker, program = self.root / "partial", self.root / "program-ran", self.root / "program.sh"
        git(self.root, "clone", "-q", "--no-checkout", "--filter=blob:none", self.repo.as_uri(), str(partial))
        git(partial, "branch", "auto-improve/widget-1")
        program.write_text(f'#!/bin/sh\ntouch "{marker}"\nexec git-upload-pack "$@"\n', encoding="utf-8")
        program.chmod(0o755)
        git(partial, "config", "remote.origin.uploadpack", str(program))

        # When
        problem, staged = self.stage(partial)

        # Then the fetch ran, and failed there
        self.assertFalse((problem or "").startswith("git rev-parse failed"), problem)
        self.assertTrue(problem)
        self.assertEqual(staged, {})
        self.assertFalse(marker.exists(), "the clone fetched the missing file")


class QuarantineReadyBranchesTests(unittest.TestCase):
    """A50/A57: common.ready_branches(repo: Path, state: Path) -> list[str], from quarantine refs in the user repo."""

    def setUp(self):
        self.root = make_temp_dir(self)
        self.state = self.root / "xdg" / "improvement-loop"
        self.state.mkdir(parents=True)
        isolated_environment(self, self.root, XDG_STATE_HOME=str(self.root / "xdg"))
        self.repo = self.root / "sample-repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "f.txt").write_text("base\n", encoding="utf-8")
        commit_all(self.repo, "base")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        (self.repo / "f.txt").write_text("change\n", encoding="utf-8")
        commit_all(self.repo, "change")

    def quarantine(self, repo_name, suffix, target):
        git(self.repo, "update-ref", f"refs/improvement-loop/quarantine/{repo_name}/{suffix}", target)

    def publish(self, suffix, **extra):
        path = self.state / "published.json"
        entries = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        branch = f"auto-improve/{suffix}"
        entries[f"sample-repo/{branch}"] = {"repo": str(self.repo), "branch": branch, "pushed_sha": "0" * 40, **extra}
        path.write_text(json.dumps(entries), encoding="utf-8")

    def test_given_quarantine_refs_and_published_entries_when_listed_then_only_unpublished_ahead_refs_are_ready(self):
        # Given
        self.quarantine("sample-repo", "ready-one", "HEAD")
        self.quarantine("sample-repo", "not-ahead", "HEAD~1")
        self.quarantine("sample-repo", "published", "HEAD")
        self.quarantine("sample-repo", "pending", "HEAD")
        self.quarantine("other-repo", "elsewhere", "HEAD")
        git(self.repo, "update-ref", "refs/heads/auto-improve/local-only", "HEAD")
        self.publish("published")
        self.publish("pending", pending=True)

        # When
        result = load("common").ready_branches(self.repo, self.state)

        # Then
        self.assertEqual(result, ["auto-improve/ready-one"])

    def test_given_a_ref_name_with_a_line_separator_when_listed_then_the_name_stays_whole(self):
        """R1-35: git ends each name with a newline, and allows these characters inside one."""
        # Given
        names = {f"odd{separator}ready" for separator in ("\u2028", "\u2029", "\x85")}
        for name in names:
            self.quarantine("sample-repo", name, "HEAD")

        # When
        result = load("common").ready_branches(self.repo, self.state)

        # Then
        self.assertEqual(set(result), {f"auto-improve/{name}" for name in names})


class AwaitingManualMergeMessageTests(unittest.TestCase):
    """A58: improve.awaiting_manual_merge_message(url: str, reason: str) -> str. Ship always has a reason."""

    URL = "https://github.com/owner/name/pull/12"

    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def test_given_a_reason_or_none_when_the_message_is_built_then_it_names_the_url_and_reason(self):
        cases = (("hooks changed: hooks/x.py", "; reason: hooks changed: hooks/x.py"),
                 ("the pushed commit can't be read", "; reason: the pushed commit can't be read"))
        for reason, suffix in cases:
            with self.subTest(reason=reason):
                # When
                result = load("improve").awaiting_manual_merge_message(self.URL, reason)

                # Then
                self.assertEqual(result, f"awaiting manual merge: {self.URL}{suffix}")


class ReportTests(unittest.TestCase):
    def test_given_a_message_of_several_lines_when_reported_then_only_the_message_keeps_them(self):
        # Given
        output = io.StringIO()

        # When
        with contextlib.redirect_stdout(output):
            load("improve").report(Path("/work/odd\nrepo"), "auto-improve/odd\x1b[2Jname", "failed:\n\tone\x07\ntwo")

        # Then
        self.assertRegex(output.getvalue(), r"\Aodd repo auto-improve/odd\[2Jname: failed:\n +\tone\n +two\n\Z")


class RegisteredCommandTests(unittest.TestCase):
    """R1-74: checks.protected_reason(checkout, base, head, changed) asks for a manual merge when a string the base
    manifest registers names a changed path after the plugin root, however the string is written. The allowed kinds
    hold back each of those changes too, without the search (O11)."""

    ROOT = "${CLAUDE_PLUGIN_ROOT}"
    GUARD = "scripts/guard.sh"
    SPACED = "my server/run.sh"

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)

    def reason(self, number, server, path, change):
        """Commit a base whose manifest registers a server and which holds the path, then apply change(repo, file).
        Return the older rules' reason alone, because the allowed kinds hold back every file these cases change."""
        repo = self.root / f"repo-{number}"
        file = repo / path
        file.parent.mkdir(parents=True)
        git(self.root, "init", "-q", "-b", "main", str(repo))
        (repo / "plugin.json").write_text(json.dumps({"version": "1.0.0", "mcpServers": {"x": server}}), "utf-8")
        file.write_text("exit 0\n", encoding="utf-8")
        commit_all(repo, "base")
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        change(repo, file)
        commit_all(repo, "change")
        checks = load("checks")
        base = checks.run_step(repo, "merge-base", "refs/remotes/origin/main", "HEAD", failure="no merge base")
        return checks.protected_reason(repo, base, "HEAD", checks.changed_files(repo, base, "HEAD"))

    @staticmethod
    def edit(_repo, file):
        file.write_text("exit 1\n", encoding="utf-8")

    @staticmethod
    def rename(repo, file):
        file.rename(repo / "elsewhere.sh")

    @staticmethod
    def delete(_repo, file):
        file.unlink()

    def assertProtected(self, cases):
        """Every case is (what the manifest registers, the changed path, the change). A string is a command."""
        for number, (server, path, change) in enumerate(cases):
            with self.subTest(registered=server, changed=path, change=change.__name__):
                server = {"command": server} if isinstance(server, str) else server
                self.assertIsNotNone(self.reason(number, server, path, change), "the older rules let it merge")
                self.assertIsNotNone(load("checks").allowlist_reason(self.root / f"repo-{number}", "HEAD~1", "HEAD"),
                                     "the allowed kinds let it merge")

    def test_given_a_registered_path_with_a_space_when_its_file_changes_then_it_needs_a_manual_merge(self):
        root, bare = self.ROOT, "$CLAUDE_PLUGIN_ROOT"
        spaced, edit = self.SPACED, self.edit
        self.assertProtected([
            (f"{root}/{spaced}", spaced, edit),
            (f"{bare}/{spaced} --fast", spaced, edit),
            ({"command": "node", "args": [f"{root}/{spaced}"]}, spaced, edit),
            (f'"{root}/{spaced}"', spaced, edit),
            (f'bash "{root}"/"my server"/run.sh', spaced, edit),
            (f"{root}/my\\ server/run.sh", spaced, edit),
            (f"{root}/my server/", "my server/lib/deep.py", edit),
            (f"{root}/{spaced}", spaced, self.rename),
            (f"{root}/{spaced}", spaced, self.delete),
        ])

    def test_given_a_registered_path_beside_other_text_when_its_file_changes_then_it_needs_a_manual_merge(self):
        root, guard, edit = self.ROOT, self.GUARD, self.edit
        self.assertProtected([
            *((f"run {root}/{guard}{mark}next", guard, edit) for mark in (";", "|", "=", "(", ")", "&&", ",", ":")),
            *((f"run first{mark}{root}/{guard}", guard, edit) for mark in (";", "|", "=", "(", "&&", ",", ":")),
            (f'bash -c "\\"{root}/{guard}\\""', guard, edit),
            (f'bash -c "\\"{root}\\"/{guard}"', guard, edit),
            (f"bash -c '\"{root}\"/{guard}'", guard, edit),
        ])

    def test_given_two_references_in_one_string_when_the_second_file_changes_then_it_needs_a_manual_merge(self):
        root, bare, edit = self.ROOT, "$CLAUDE_PLUGIN_ROOT", self.edit
        self.assertProtected([
            ({"command": "python3", "env": {"PYTHONPATH": f"{root}/lib:{root}/vendor"}}, "vendor/g.py", edit),
            (f"python3 {root}/a.py,{root}/b.py", "b.py", edit),
            (f"{root}/a.sh&&{root}/b.sh", "b.sh", edit),
            (f"{root}/a.sh {bare}/b.sh", "b.sh", edit),
            (f"{root}/b.sh.md {root}/b.sh", "b.sh", edit),
        ])

    def test_given_a_registered_path_written_the_long_way_when_its_file_changes_then_it_needs_a_manual_merge(self):
        root, guard, edit = self.ROOT, self.GUARD, self.edit
        self.assertProtected([
            (f"{root}/./{guard}", guard, edit),
            (f"{root}//scripts//guard.sh", guard, edit),
            (f"{root}/scripts/./guard.sh", guard, edit),
            (f"{root}/lib/../{guard}", guard, edit),
            (f"{root}/scripts/old/../guard.sh --fast", guard, edit),
            (f"{root}/scripts/", "scripts/lib/deep.sh", edit),
            (f"{root}/scripts", "scripts/lib/deep.sh", edit),
        ])

    def climbing_commands(self):
        """Return (a command whose later text climbs with `..`, a file it registers, a file beside that one)."""
        root, guard, beside = self.ROOT, self.GUARD, "scripts/other.sh"
        rules = "--rules=../../rules.json"
        server = f"cd {root}/servers/api && node ../../dist/index.js"
        return [
            (f"{root}/{guard} ../../lib/x", guard, beside),
            (f"python3 {root}/{guard} {rules}", guard, beside),
            (f'python3 "{root}/{guard}" "{rules}"', guard, beside),
            (f"\"{root}\"/{guard} '../../lib/x'", guard, beside),
            (f"{root}/{guard}; cd ../../foo", guard, beside),
            (server, "servers/api/index.js", "servers/other.js"),
            (server, "servers/api/lib/deep.js", "servers/apis/deep.js"),
            (f"{root}/{guard} ../../lib/x ../../lib/y", guard, beside),
            (f"{root}/a/b/../../{guard}", guard, beside),
            (f"run {root}/scripts ../../lib/x", "scripts/lib/deep.sh", "tools/deep.sh"),
            (f"run {root}/scripts/ ../../lib/x", "scripts/lib/deep.sh", "tools/deep.sh"),
            (f"{root}/a/../{guard} ../../x", guard, beside),
            (f"{root}/a/b/../../{guard} ../../x", guard, beside),
            (f"{root}/.//a/../{guard} {rules}", guard, beside),
        ]

    def test_given_a_registered_path_before_text_that_climbs_when_its_file_changes_then_it_needs_a_manual_merge(self):
        """R1-79: resolving every `..` first would join two arguments and erase the path."""
        self.assertProtected([(command, path, self.edit) for command, path, _beside in self.climbing_commands()])

    def test_given_a_file_beside_a_registered_one_when_it_changes_then_no_manual_merge_is_needed(self):
        for number, (command, _path, beside) in enumerate(self.climbing_commands()):
            with self.subTest(registered=command, changed=beside):
                self.assertIsNone(self.reason(number, {"command": command}, beside, self.edit))

    def test_given_a_registered_name_with_a_quote_or_backslash_when_it_changes_then_it_needs_a_manual_merge(self):
        """R1-80."""
        root, edit = self.ROOT, self.edit
        self.assertProtected([
            ("./config/it's hooks.json", "config/it's hooks.json", edit),
            (f"{root}/scripts/it's.sh", "scripts/it's.sh", edit),
            (f"{root}/scripts/a\\b.sh", "scripts/a\\b.sh", edit),
            (f'{root}/scripts/say "hi".sh', 'scripts/say "hi".sh', edit),
            (f"{root}/it's/", "it's/lib/deep.sh", edit),
            (f"{root}/scripts/it's.sh", "scripts/it's.sh", self.rename),
        ])

    def test_given_changed_names_that_differ_only_in_a_quote_when_one_is_registered_then_both_are_protected(self):
        # Given
        path, twin = "scripts/it's.sh", "scripts/its.sh"
        self.reason(0, {"command": f"{self.ROOT}/{path}"}, path, self.edit)
        for changed in ([("M", path), ("M", twin)], [("M", twin), ("M", path)]):
            with self.subTest(changed=changed):
                # When
                result = load("checks").protected_paths(self.root / "repo-0", "HEAD~1", changed)

                # Then
                self.assertLessEqual({path, twin}, set(result))

    def test_given_a_quoted_name_no_string_names_when_it_changes_then_no_manual_merge_is_needed(self):
        command = {"command": f"{self.ROOT}/scripts/it's.sh"}
        self.assertIsNone(self.reason(0, command, "scripts/other's.sh", self.edit))

    def test_given_a_file_no_string_names_when_it_changes_then_no_manual_merge_is_needed(self):
        root, guard = self.ROOT, self.GUARD
        cases = [
            (f"{root}/{guard}", "scripts/other.sh"),
            (f"{root}/{guard}", "scripts/guard.sh.md"),
            (f"{root}/{guard}", "scripts/guard.shx"),
            (root, guard),
            (f'"{root}"', guard),
            (f"{root}/", guard),
            (f"run --root {root}", guard),
            (f"bash {guard}", guard),
            (f"bash {self.SPACED}", self.SPACED),
        ]
        for number, (command, path) in enumerate(cases):
            with self.subTest(registered=command, changed=path):
                self.assertIsNone(self.reason(number, {"command": command}, path, self.edit))


class RenamedDenyRegressionTests(unittest.TestCase):
    """A58 rule 9: checks.deny_regressions(checkout, base, head, changed) -> list[str] reads an R entry's base JSON
    from its source path."""

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        settings = self.repo / "config" / "old.json"
        settings.parent.mkdir()
        settings.write_text(json.dumps({"permissions": {"deny": ["Bash(rm:*)", "Bash(curl:*)"]}}, indent=2) + "\n",
                            encoding="utf-8")
        commit_all(self.repo, "base")

    def rename_with_deny(self, deny):
        git(self.repo, "mv", "config/old.json", "config/new.json")
        (self.repo / "config" / "new.json").write_text(json.dumps({"permissions": {"deny": deny}}, indent=2) + "\n",
                                                        encoding="utf-8")
        commit_all(self.repo, "rename")

    def regressions(self):
        changed = load("privacy").parse_name_status_z(name_status_z("R090\tconfig/old.json\tconfig/new.json"))
        return load("checks").deny_regressions(self.repo, "HEAD~1", "HEAD", changed)

    def test_given_a_renamed_settings_file_that_drops_a_deny_entry_when_compared_then_it_is_a_regression(self):
        # Given
        self.rename_with_deny(["Bash(rm:*)"])

        # When
        result = self.regressions()

        # Then
        self.assertNotEqual(result, [])

    def test_given_a_settings_file_edited_in_place_that_keeps_every_deny_entry_when_compared_then_no_regression(self):
        # Given
        entries = ["Bash(rm:*)", "Bash(curl:*)", "Bash(wget:*)"]
        (self.repo / "config" / "old.json").write_text(json.dumps({"permissions": {"deny": entries}}, indent=2) + "\n",
                                                        encoding="utf-8")
        commit_all(self.repo, "edit")

        # When
        result = load("checks").deny_regressions(self.repo, "HEAD~1", "HEAD", [("M", "config/old.json")])

        # Then
        self.assertEqual(result, [])


class TempStateReasonTests(unittest.TestCase):
    """A59: common.temp_state_reason(state: Path, environ: Mapping[str, str], tempdir: str) -> str | None.

    Paths that must be allowed sit outside every temporary area and need not exist, because this suite may itself
    run under a /private/tmp/claude* TMPDIR.
    """

    HOME_STATE = Path("/srv/loop-test-home/.local/state/improvement-loop")

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.tempdir = self.root / "system-tmp"
        self.tempdir.mkdir()
        self.user_tmpdir = self.root / "user-tmpdir"
        self.user_tmpdir.mkdir()

    def reason(self, state, environ=None, tempdir=None):
        return load("common").temp_state_reason(Path(state), environ or {}, str(tempdir or self.tempdir))

    def test_given_a_state_dir_in_or_under_a_temp_area_when_checked_then_a_reason_is_returned(self):
        cases = {
            "equal to tempdir": (self.tempdir, {}),
            "under tempdir": (self.tempdir / "improvement-loop", {}),
            "under TMPDIR": (self.user_tmpdir / "state" / "improvement-loop", {"TMPDIR": str(self.user_tmpdir)}),
            "equal to TMPDIR": (self.user_tmpdir, {"TMPDIR": str(self.user_tmpdir)}),
            "sandbox tmp": (Path("/tmp/claude-504/x"), {}),
            "sandbox tmp root": (Path("/tmp/claude"), {}),
            "sandbox tmp prefix": (Path("/tmp/claudex/improvement-loop"), {}),
            "sandbox private tmp": (Path("/private/tmp/claude-504/x/improvement-loop"), {}),
            "permission not 1": (self.tempdir / "improvement-loop", {"IMPROVEMENT_LOOP_ALLOW_TEMP_STATE": "0"}),
        }
        for name, (state, environ) in cases.items():
            with self.subTest(case=name):
                # When
                result = self.reason(state, environ)

                # Then
                self.assertIsInstance(result, str)
                self.assertTrue(result.strip())

    def test_given_a_state_dir_outside_temp_areas_when_checked_then_no_reason_is_returned(self):
        cases = {
            "home state, TMPDIR unset": (self.HOME_STATE, {}),
            "home state, TMPDIR set elsewhere": (self.HOME_STATE, {"TMPDIR": str(self.user_tmpdir)}),
            "claude not the second component": (Path("/tmp/notclaude/x"), {}),
            "claude deeper than the second component": (Path("/srv/tmp/claude-504/x"), {}),
        }
        for name, (state, environ) in cases.items():
            with self.subTest(case=name):
                # When
                result = self.reason(state, environ)

                # Then
                self.assertIsNone(result)

    def test_given_test_permission_when_a_temp_state_dir_is_checked_then_no_reason_is_returned(self):
        for state in (self.tempdir / "improvement-loop", Path("/private/tmp/claude-504/x")):
            with self.subTest(state=state):
                # When
                result = self.reason(state, {"IMPROVEMENT_LOOP_ALLOW_TEMP_STATE": "1"})

                # Then
                self.assertIsNone(result)

    def test_given_symlinks_between_state_and_temp_area_when_checked_then_resolved_paths_decide(self):
        # Given a state reached through a link into tempdir, and a tempdir named through a link.
        link_to_tmp = self.root / "link-to-tmp"
        link_to_tmp.symlink_to(self.tempdir, target_is_directory=True)
        cases = {
            "state through a link": (link_to_tmp / "improvement-loop", self.tempdir),
            "tempdir through a link": (self.tempdir / "improvement-loop", link_to_tmp),
        }
        for name, (state, tempdir) in cases.items():
            with self.subTest(case=name):
                # When
                result = self.reason(state, {}, tempdir)

                # Then
                self.assertIsInstance(result, str)


BWRAP_ARITY = {
    "--ro-bind": 2, "--bind": 2, "--symlink": 2, "--dev": 1, "--proc": 1, "--tmpfs": 1,
    "--unshare-net": 0, "--unshare-pid": 0, "--unshare-ipc": 0, "--new-session": 0, "--die-with-parent": 0,
}


def parse_bwrap(argv):
    """Split a bwrap argv into its options, as tuples in order, and the wrapped command."""
    if argv[0] != "bwrap":
        raise AssertionError(f"not a bwrap command: {argv[:3]}")
    options, index = [], 1
    while index < len(argv) and argv[index] in BWRAP_ARITY:
        arity = BWRAP_ARITY[argv[index]]
        options.append(tuple(argv[index:index + 1 + arity]))
        index += 1 + arity
    return options, argv[index:]


def values_of_flag(argv, flag):
    return [argv[index + 1] for index, value in enumerate(argv[:-1]) if value == flag]


SYSTEM_DIRECTORIES = ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/opt")


@contextlib.contextmanager
def system_directories(layout):
    """Fake A74's system directories: layout maps a path to "dir" or "link:<target>"; unlisted ones are missing.

    Existence is os.path.lexists and link targets come from os.readlink, as A74 states. The other common checks are
    patched consistently, for these paths only, so an implementation using them sees the same host.
    """
    controlled = set(SYSTEM_DIRECTORIES)
    originals = {
        "lexists": os.path.lexists, "exists": os.path.exists, "islink": os.path.islink, "isdir": os.path.isdir,
        "readlink": os.readlink, "path_exists": Path.exists, "path_is_symlink": Path.is_symlink,
        "path_is_dir": Path.is_dir, "path_readlink": Path.readlink,
    }

    def state(path):
        text = os.fspath(path)
        return layout.get(text, "missing") if text in controlled else None

    def present(path, original, *args, **kwargs):
        kind = state(path)
        return original(path, *args, **kwargs) if kind is None else kind != "missing"

    def is_link(path, original, *args, **kwargs):
        kind = state(path)
        return original(path, *args, **kwargs) if kind is None else kind.startswith("link:")

    def link_target(path, *args, **kwargs):
        kind = state(path)
        if kind is None:
            return originals["readlink"](path, *args, **kwargs)
        if not kind.startswith("link:"):
            raise OSError(22, "Invalid argument", os.fspath(path))
        return kind.removeprefix("link:")

    patches = (
        mock.patch("os.path.lexists", lambda path: present(path, originals["lexists"])),
        mock.patch("os.path.exists", lambda path: present(path, originals["exists"])),
        mock.patch("os.path.isdir", lambda path: present(path, originals["isdir"])),
        mock.patch("os.path.islink", lambda path: is_link(path, originals["islink"])),
        mock.patch("os.readlink", link_target),
        mock.patch.object(Path, "exists", lambda path, *a, **k: present(path, originals["path_exists"], *a, **k)),
        mock.patch.object(Path, "is_dir", lambda path, *a, **k: present(path, originals["path_is_dir"], *a, **k)),
        mock.patch.object(Path, "is_symlink", lambda path: is_link(path, originals["path_is_symlink"])),
        mock.patch.object(Path, "readlink", lambda path: Path(link_target(path))),
    )
    with contextlib.ExitStack() as stack:
        for patch in patches:
            stack.enter_context(patch)
        yield


def normalized_check(command):
    """Name git by its basename, since A74 doesn't fix how git is found; keep the interpreter's resolved path."""
    if command[1:] == ["--version"]:
        return [Path(command[0]).name, *command[1:]]
    return list(command)


class SandboxedCommandTests(unittest.TestCase):
    """A64: improve.sandboxed_command(platform: str, command: list[str], worktree: Path, tmp: Path, home: Path,
    real_home: Path, profile: Path) -> list[str]."""

    COMMAND = ["python3", "-B", "-m", "unittest", "discover", "-s", "tests"]

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        run = self.root / "state" / "ship-tmp" / "run-1"
        self.worktree, self.tmp, self.home = run / "worktree", run / "tmp", run / "home"
        self.real_home = self.root / "real-home"
        self.real_home.mkdir()
        self.profile = self.root / "plugin" / "loop" / "ship-tests.sb"

    def build(self, platform):
        return load("improve").sandboxed_command(
            platform, list(self.COMMAND), self.worktree, self.tmp, self.home, self.real_home, self.profile
        )

    def test_given_macos_when_the_command_is_wrapped_then_sandbox_exec_gets_the_profile_and_paths(self):
        # When
        result = self.build("darwin")

        # Then
        self.assertEqual(result, [
            "sandbox-exec", "-f", str(self.profile),
            "-D", f"WORKTREE={self.worktree}",
            "-D", f"PRIVATE_TMP={self.tmp}",
            "-D", f"PRIVATE_HOME={self.home}",
            "-D", f"REAL_HOME={self.real_home}",
            *self.COMMAND,
        ])

    MERGED_USR = {
        "/usr": "dir", "/etc": "dir", "/bin": "link:usr/bin", "/sbin": "link:usr/sbin", "/lib": "link:usr/lib",
        "/lib64": "link:usr/lib64", "/opt": "dir",
    }

    def linux_expected(self, layout):
        """Return the A74 bwrap argv, in A74's order, for a faked system-directory layout."""
        system = []
        for path in SYSTEM_DIRECTORIES:
            kind = layout.get(path, "missing")
            if kind.startswith("link:"):
                system += ["--symlink", kind.removeprefix("link:"), path]
            elif kind == "dir":
                system += ["--ro-bind", path, path]
        return [
            "bwrap", *system,
            "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
            *(part for path in (self.worktree, self.tmp, self.home) for part in ("--bind", str(path), str(path))),
            "--unshare-net", "--unshare-pid", "--unshare-ipc", "--new-session", "--die-with-parent",
            *self.COMMAND,
        ]

    def test_given_linux_when_the_command_is_wrapped_then_bwrap_shows_only_system_directories_and_the_binds(self):
        cases = {
            "merged-usr with symlinks and missing lib32 and libx32": self.MERGED_USR,
            "every directory real": {path: "dir" for path in SYSTEM_DIRECTORIES},
            "only usr and etc": {"/usr": "dir", "/etc": "dir"},
        }
        for name, layout in cases.items():
            with self.subTest(case=name):
                # When
                with system_directories(layout):
                    result = self.build("linux")

                # Then
                self.assertEqual(result, self.linux_expected(layout))

    def test_given_linux_when_the_command_is_wrapped_then_neither_root_nor_the_real_home_is_visible(self):
        # Given the real home holds credentials that A68 used to mask one by one.
        for name in (".ssh", ".aws", ".config/gh"):
            (self.real_home / name).mkdir(parents=True)
        for name in (".netrc", ".git-credentials"):
            (self.real_home / name).write_text("", encoding="utf-8")

        # When
        with system_directories(self.MERGED_USR):
            result = self.build("linux")

        # Then
        options, command = parse_bwrap(result)
        self.assertEqual(command, self.COMMAND)
        self.assertNotIn(("--ro-bind", "/", "/"), options)
        self.assertFalse([part for part in result if str(self.real_home) in part], result)
        self.assertFalse([option for option in options if "/dev/null" in option], options)

    def test_given_a_link_at_a_sandbox_directory_when_the_command_is_wrapped_then_it_is_not_followed(self):
        """R1-61: the caller resolved the paths before any test ran, so a link there now is the tests' doing."""
        # Given
        outside = self.root / "outside"
        outside.mkdir()
        self.worktree.parent.mkdir(parents=True)
        given = [self.worktree, self.tmp, self.home]
        for path in given:
            path.symlink_to(outside, target_is_directory=True)
        improve = load("improve")

        # When
        darwin = improve.sandboxed_command("darwin", list(self.COMMAND), *given, self.real_home, self.profile)
        with system_directories({"/usr": "dir"}):
            linux = improve.sandboxed_command("linux", list(self.COMMAND), *given, self.real_home, self.profile)

        # Then
        defines = dict(value.split("=", 1) for value in values_of_flag(darwin, "-D"))
        self.assertEqual([defines[name] for name in ("WORKTREE", "PRIVATE_TMP", "PRIVATE_HOME")],
                         [str(path) for path in given])
        options, _ = parse_bwrap(linux)
        self.assertEqual([option for option in options if option[0] == "--bind"],
                         [("--bind", str(path), str(path)) for path in given])


class RemoveTreeTests(unittest.TestCase):
    """R1-67: common.remove_tree(path: Path) -> bool."""

    @unittest.skipUnless(hasattr(os, "O_PATH") and os.geteuid() != 0, "needs O_PATH and an ordinary user")
    def test_given_a_parent_that_cannot_be_listed_when_a_tree_in_it_is_removed_then_it_is_gone(self):
        # Given
        isolated_environment(self, make_temp_dir(self))
        parent = make_temp_dir(self) / "parent"
        (parent / "tree" / "inner").mkdir(parents=True)
        parent.chmod(0o300)
        self.addCleanup(parent.chmod, 0o700)

        # When
        removed = load("common").remove_tree(parent / "tree")

        # Then
        self.assertEqual((removed, (parent / "tree").exists()), (True, False))


class LeftBehindWorktreeTests(unittest.TestCase):
    """R1-75: whatever stays in ship's run directory, the branch is freed. What a process of the tests, or a flag only
    macOS has, would do happens here at a fixed point."""

    BRANCH = "auto-improve/widget-1"

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root, XDG_STATE_HOME=str(self.root / "xdg"),
                             IMPROVEMENT_LOOP_ALLOW_TEMP_STATE="1")
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        commit_all(self.repo, "base")
        git(self.repo, "branch", self.BRANCH)

    def ship_leaving_files(self, rename):
        """Go through a ship's worktree whose files can't be removed, with os.rename replaced for its cleanup."""
        improve, common = load("improve"), load("common")
        with mock.patch.object(common, "remove_tree", lambda _path: False), mock.patch.object(os, "rename", rename):
            with improve.ship_worktree(self.repo, self.BRANCH):
                pass

    def assertFreed(self):
        """No worktree entry is left, the branch can be checked out by a second ship, and then deleted."""
        listed = load("common").git(self.repo, "worktree", "list", "--porcelain").stdout
        self.assertEqual(listed.count("worktree "), 1, listed)
        with load("improve").ship_worktree(self.repo, self.BRANCH) as second:
            self.assertTrue((second.worktree / ".git").is_file())
        git(self.repo, "branch", "-D", self.BRANCH)

    def test_given_a_worktree_that_cannot_be_removed_or_renamed_when_ship_ends_then_the_branch_is_freed(self):
        # Given
        rename = os.rename

        def refuse_the_worktree(source, target, **options):
            if Path(source).name == "worktree":
                raise PermissionError(1, "Operation not permitted", str(source))
            rename(source, target, **options)

        # When
        self.ship_leaving_files(refuse_the_worktree)

        # Then
        self.assertFreed()

    def test_given_a_process_that_makes_the_worktree_again_when_ship_ends_then_the_branch_is_freed(self):
        # Given a process that can write in the run directory, but can't make the run directory itself.
        rename = os.rename

        def rename_then_recreate(source, target, **options):
            rename(source, target, **options)
            with contextlib.suppress(FileNotFoundError):
                worktree = self.recorded_worktree(Path(source))
                worktree.mkdir(exist_ok=True)
                (worktree / ".git").touch()

        # When
        self.ship_leaving_files(rename_then_recreate)

        # Then
        self.assertFreed()

    @staticmethod
    def recorded_worktree(renamed):
        """The path git recorded, given the worktree or the run directory that was renamed."""
        return renamed if renamed.name == "worktree" else renamed / "worktree"


class ReplacedSandboxDirectoryTests(unittest.TestCase):
    """R1-61: a process the tests left behind can replace a sandbox directory at any moment. These tests replace one at
    a fixed point instead of racing."""

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root, XDG_STATE_HOME=str(self.root / "xdg"),
                             IMPROVEMENT_LOOP_ALLOW_TEMP_STATE="1")
        self.outside = self.root / "outside"
        self.outside.mkdir()
        (self.outside / "keep.txt").write_text("original\n", encoding="utf-8")

    def test_given_read_only_directories_and_links_when_ship_ends_then_they_go_and_the_links_targets_stay(self):
        """R1-67: ship restores permissions only on its own directories."""
        # Given
        repo = self.root / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        commit_all(repo, "base")
        kept = self.outside / "keep.txt"
        kept.chmod(0o400)
        self.outside.chmod(0o500)
        self.addCleanup(subprocess.run, ["chmod", "-R", "u+rwX", str(self.root)], check=True)

        # When
        with load("improve").ship_worktree(repo, "main") as run:
            inner = run.worktree / "inner"
            inner.mkdir()
            (inner / "directory").symlink_to(self.outside, target_is_directory=True)
            (inner / "file").symlink_to(kept)
            (run.worktree / "directory").symlink_to(self.outside, target_is_directory=True)
            for directory in (inner, run.worktree):
                directory.chmod(0o500)

        # Then
        self.assertEqual([oct(path.stat().st_mode & 0o777) for path in (self.outside, kept)], ["0o500", "0o400"])
        self.assertEqual(kept.read_text(encoding="utf-8"), "original\n")
        self.assertFalse(run.worktree.parent.exists(), "the run directory was left behind")

    def replace_with_link(self, path):
        path.rename(path.with_name(f"{path.name}-moved"))
        path.symlink_to(self.outside, target_is_directory=True)

    def sandboxed_runs(self, platform, name):
        """Run the tests of a ship run reached through a link, with one directory replaced right after the check that
        precedes the second run. Return the resolved directories and each run's command."""
        base = self.root / f"{platform}-{name}"
        for part in ("worktree/tests", "tmp", "home"):
            (base / part).mkdir(parents=True)
        git(base / "worktree", "init", "-q", "-b", "main")
        linked = self.root / f"{platform}-{name}-link"
        linked.symlink_to(base, target_is_directory=True)
        improve = load("improve")
        check, checks, runs = improve.require_unmoved, [], []

        def check_then_replace(*arguments):
            check(*arguments)
            checks.append(arguments)
            if len(checks) == 2:
                self.replace_with_link(base / name)

        with mock.patch.object(sys, "platform", platform), \
                mock.patch.object(improve, "require_unmoved", check_then_replace), \
                mock.patch.object(improve, "run_test_command", lambda wrapped, *_rest: runs.append(wrapped)):
            improve.run_tests(improve.ShipRun(*(linked / part for part in ("worktree", "tmp", "home"))))
        self.assertTrue((base / name).is_symlink(), "the directory was never replaced")
        return [str(base / part) for part in ("worktree", "tmp", "home")], runs

    def test_given_a_directory_replaced_after_its_check_when_the_second_run_starts_then_it_gets_the_first_paths(self):
        for platform in ("darwin", "linux"):
            for name in ("worktree", "tmp", "home"):
                with self.subTest(platform=platform, replaced=name):
                    # When
                    directories, runs = self.sandboxed_runs(platform, name)

                    # Then
                    self.assertEqual(len(runs), 2)
                    for run in runs:
                        text = "\n".join(run)
                        self.assertEqual([directory for directory in directories if directory not in text], [])
                        self.assertNotIn(str(self.outside), text)

    def test_given_a_worktree_replaced_during_the_cleanup_when_ship_ends_then_the_links_target_is_untouched(self):
        # Given a link target that git would take for the worktree.
        repo = self.root / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        commit_all(repo, "base")
        improve, common = load("improve"), load("common")
        real_git, tested, named = common.git, [], []

        def replace_then_git(checkout, *arguments, **options):
            command = " ".join(str(part) for part in (checkout, *arguments))
            if any(str(base) in command and os.path.lexists(base) for base in tested):
                named.append(arguments)
                self.replace_with_link(tested[0] / "worktree")
            return real_git(checkout, *arguments, **options)

        # When
        with mock.patch.object(common, "git", replace_then_git):
            with improve.ship_worktree(repo, "main") as run:
                shutil.copy(run.worktree / ".git", self.outside / ".git")
                tested.append(run.worktree.parent)

        # Then
        self.assertEqual(sorted(path.name for path in self.outside.iterdir()), [".git", "keep.txt"])
        self.assertEqual(named, [], "git named the run directory while the tests could still change it")
        self.assertFalse(run.worktree.parent.exists())
        listed = common.git(repo, "worktree", "list", "--porcelain").stdout
        self.assertEqual(listed.count("worktree "), 1, listed)


class ShipLayoutTests(unittest.TestCase):
    """A64: improve.ship_layout(state: Path, run: str) -> tuple[Path, Path, Path], (worktree, tmp, home)."""

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)

    def test_given_a_run_when_laid_out_then_worktree_tmp_and_home_are_siblings_under_ship_tmp(self):
        # Given
        state = self.root / "state"

        # When
        worktree, tmp, home = load("improve").ship_layout(state, "run-1")

        # Then
        base = state / "ship-tmp" / "run-1"
        self.assertEqual((Path(worktree), Path(tmp), Path(home)), (base / "worktree", base / "tmp", base / "home"))
        self.assertFalse(Path(worktree).is_relative_to(Path(tmp)))


class SandboxWorksTests(unittest.TestCase):
    """A64: common.sandbox_works(platform: str, profile: Path) -> str | None, a reason naming the tool on failure."""

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.record = self.root / "argv.txt"
        self.profile = self.root / "ship-tests.sb"
        self.profile.write_text("(version 1)\n(allow default)\n", encoding="utf-8")
        os.environ["PATH"] = f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin"
        os.environ["SANDBOX_RECORD"] = str(self.record)

    def stub(self, name, exit_code):
        tool = self.bin / name
        tool.write_text(f'#!/bin/sh\nprintf \'%s\\n\' "$@" > "$SANDBOX_RECORD"\nexit {exit_code}\n', encoding="utf-8")
        tool.chmod(0o755)

    def recorded(self):
        return self.record.read_text(encoding="utf-8").splitlines()

    SEPARATOR = "----end of invocation----"
    PLATFORMS = (("linux", "bwrap"), ("darwin", "sandbox-exec"))

    def stub_recording_invocations(self, name):
        """A stub sandbox that appends each invocation's argv, then each argument (or KEY=value value) that is a
        directory at call time. It exits 1 when SANDBOX_FAIL_ON is set and occurs in its arguments."""
        tool = self.bin / name
        tool.write_text(
            '#!/bin/sh\n'
            f'{{ printf \'%s\\n\' "$@"; printf \'%s\\n\' \'{self.SEPARATOR}\'; }} >> "$SANDBOX_RECORD"\n'
            'for a in "$@"; do\n'
            '  v="${a#*=}"\n'
            '  [ -d "$a" ] && printf \'%s\\n\' "$a" >> "$SANDBOX_RECORD.dirs"\n'
            '  [ "$v" != "$a" ] && [ -d "$v" ] && printf \'%s\\n\' "$v" >> "$SANDBOX_RECORD.dirs"\n'
            'done\n'
            'if [ -n "$SANDBOX_FAIL_ON" ]; then\n'
            '  case " $* " in *"$SANDBOX_FAIL_ON"*) exit 1;; esac\n'
            'fi\n'
            'exit 0\n',
            encoding="utf-8",
        )
        tool.chmod(0o755)

    def invocations(self):
        if not self.record.exists():
            return []
        text = self.record.read_text(encoding="utf-8")
        return [chunk.strip("\n").split("\n") for chunk in text.split(self.SEPARATOR + "\n") if chunk.strip()]

    def directories_seen(self):
        path = Path(f"{self.record}.dirs")
        return set(path.read_text(encoding="utf-8").splitlines()) if path.exists() else set()

    def assert_fresh_removed_directories(self, paths):
        self.assertEqual(len(set(paths)), 3, paths)
        for path in paths:
            self.assertIn(path, self.directories_seen())
            self.assertFalse(Path(path).exists(), path)

    def split_invocation(self, platform, argv):
        """Return the three write roots and the wrapped command of one recorded sandbox invocation."""
        if platform == "linux":
            options, command = parse_bwrap(["bwrap", *argv])
            self.assertNotIn(("--ro-bind", "/", "/"), options)
            for flag in ("--unshare-net", "--unshare-pid", "--unshare-ipc", "--new-session", "--die-with-parent"):
                self.assertIn((flag,), options)
            return [option[1] for option in options if option[0] == "--bind"], command
        self.assertEqual(argv[:2], ["-f", str(self.profile)])
        index = 2
        while index < len(argv) and argv[index] == "-D":
            index += 2
        defines = dict(value.split("=", 1) for value in values_of_flag(argv[:index], "-D"))
        self.assertEqual(defines.get("REAL_HOME"), str(self.root.resolve()))
        return [defines.get(name) for name in ("WORKTREE", "PRIVATE_TMP", "PRIVATE_HOME")], argv[index:]

    def test_given_a_working_sandbox_when_checked_then_the_interpreter_and_git_run_in_the_ship_sandbox(self):
        interpreter = os.path.realpath(sys.executable)
        for platform, tool in self.PLATFORMS:
            with self.subTest(platform=platform):
                # Given
                self.record.unlink(missing_ok=True)
                Path(f"{self.record}.dirs").unlink(missing_ok=True)
                self.stub_recording_invocations(tool)

                # When
                result = load("common").sandbox_works(platform, self.profile)

                # Then
                self.assertIsNone(result)
                commands, root_sets = [], []
                for argv in self.invocations():
                    roots, command = self.split_invocation(platform, argv)
                    self.assert_fresh_removed_directories(roots)
                    commands.append(command)
                    root_sets.append(set(roots))
                self.assertEqual([normalized_check(command) for command in commands],
                                 [[interpreter, "-c", "pass"], ["git", "--version"]])
                self.assertFalse(root_sets[0] & root_sets[1], "the two checks shared directories")

    def test_given_one_sandboxed_check_fails_when_checked_then_the_reason_names_its_tool(self):
        interpreter = os.path.realpath(sys.executable)
        cases = (
            ("--version", "git", [[interpreter, "-c", "pass"], ["git", "--version"]]),
            ("-c pass", "python", [[interpreter, "-c", "pass"]]),
        )
        for platform, tool in self.PLATFORMS:
            for fail_on, named, expected_checks in cases:
                with self.subTest(platform=platform, failing=named):
                    # Given
                    self.record.unlink(missing_ok=True)
                    self.stub_recording_invocations(tool)
                    os.environ["SANDBOX_FAIL_ON"] = fail_on

                    # When
                    result = load("common").sandbox_works(platform, self.profile)

                    # Then the interpreter runs first, and git is not checked after it fails.
                    self.assertIsInstance(result, str)
                    self.assertIn(named, result)
                    commands = [self.split_invocation(platform, argv)[1] for argv in self.invocations()]
                    self.assertEqual([normalized_check(command) for command in commands], expected_checks)

    def test_given_a_failing_or_missing_sandbox_tool_when_checked_then_the_preflight_fails(self):
        # Only the stub directory is on PATH, so a sandbox tool installed on the host can't stand in for a missing one.
        os.environ["PATH"] = str(self.bin)
        for platform, tool in self.PLATFORMS:
            for present in (True, False):
                with self.subTest(platform=platform, present=present):
                    # Given
                    for leftover in self.bin.iterdir():
                        leftover.unlink()
                    if present:
                        self.stub(tool, 1)

                    # When
                    result = load("common").sandbox_works(platform, self.profile)

                    # Then
                    self.assertIsInstance(result, str)
                    if not present:
                        self.assertIn(tool, result)


class AgentModelTests(unittest.TestCase):
    """A65: worker.agent_model(config: dict) -> str."""

    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def test_given_a_config_with_or_without_model_when_resolved_then_the_configured_or_default_model_is_used(self):
        for config, expected in (({}, "opus"), ({"model": "sample-model-2"}, "sample-model-2"),
                                 ({"model": ""}, "opus"), ({"model": 5}, "opus")):
            with self.subTest(config=config):
                # When
                result = load("worker").agent_model(config)

                # Then
                self.assertEqual(result, expected)


class SelectNoteFileTypeTests(unittest.TestCase):
    """A67: select_note opens note.jsonl without following links or blocking, requires a regular file and reads at
    most 64 KiB; anything else gives the failed note."""

    SESSION = "session-8"
    RUN_STARTED = "2026-12-18T10:00:00+00:00"

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.note_path = self.root / "note.jsonl"
        self.valid_line = json.dumps({"session": self.SESSION, "verdict": "clean", "cause": "fine"})

    def select_without_blocking(self):
        worker = load("worker")
        outcome = {}

        def call():
            outcome["note"] = worker.select_note(self.note_path, self.SESSION, self.RUN_STARTED)

        thread = threading.Thread(target=call, daemon=True)
        thread.start()
        thread.join(10)
        if thread.is_alive():
            release_fifo_reader(self.note_path)
            thread.join(5)
            self.fail("select_note blocked")
        return outcome["note"]

    def assert_failed_note(self, note):
        self.assertEqual(note["session"], self.SESSION)
        self.assertEqual(note["verdict"], "failed")
        self.assertEqual(note["cause"], "no valid note")

    def test_given_a_note_path_that_is_not_a_small_regular_file_when_selected_then_the_failed_note_is_returned(self):
        real_note = self.root / "real-note.jsonl"
        real_note.write_text(self.valid_line + "\n", encoding="utf-8")
        cases = {
            "symlink to a valid note": lambda: self.note_path.symlink_to(real_note),
            "fifo without a writer": lambda: os.mkfifo(self.note_path),
            "directory": lambda: self.note_path.mkdir(),
            "single line over 64 KiB": lambda: self.note_path.write_text(
                json.dumps({"session": self.SESSION, "verdict": "clean", "cause": "x" * (70 * 1024)}) + "\n",
                encoding="utf-8"),
            "valid line after 64 KiB": lambda: self.note_path.write_text(
                ("y" * 1023 + "\n") * 65 + self.valid_line + "\n", encoding="utf-8"),
        }
        for name, create in cases.items():
            with self.subTest(case=name):
                # Given
                remove_path(self.note_path)
                create()

                # When
                result = self.select_without_blocking()

                # Then
                self.assert_failed_note(result)

    def test_given_a_small_regular_note_when_selected_then_its_line_is_kept(self):
        # Given the control for the cases above: the same valid line in a plain file.
        self.note_path.write_text(self.valid_line + "\n", encoding="utf-8")

        # When
        result = self.select_without_blocking()

        # Then
        self.assertEqual(result["verdict"], "clean")
        self.assertEqual(result["cause"], "fine")


def remove_path(path):
    if path.is_dir() and not path.is_symlink():
        path.rmdir()
    else:
        path.unlink(missing_ok=True)


def release_fifo_reader(path):
    """Open and close a FIFO's write end so a blocked reader sees end of file."""
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
    except OSError:
        return
    os.close(descriptor)


class LockStillHeldTests(unittest.TestCase):
    """A67: common.lock_still_held(lock_path: Path) -> bool, a non-blocking flock attempt on a fresh descriptor."""

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.lock_path = self.root / "worker.lock"
        self.lock_path.write_text("", encoding="utf-8")

    def test_given_another_descriptor_holds_the_lock_when_checked_then_it_is_still_held(self):
        # Given
        with self.lock_path.open("r+") as holder:
            fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)

            # When
            result = load("common").lock_still_held(self.lock_path)

        # Then
        self.assertTrue(result)

    def test_given_no_holder_when_checked_then_it_is_free_and_left_unlocked(self):
        # When
        result = load("common").lock_still_held(self.lock_path)

        # Then
        self.assertFalse(result)
        with self.lock_path.open("r+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


class InstallerTestCase(unittest.TestCase):
    """The installer's functions, with a marketplace checkout and repos beside it."""

    ORIGIN = "https://example.com/x.git"

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        for name in ("CODEX_THREAD_ID", "CLAUDE_CONFIG_DIR", "IMPROVEMENT_LOOP_ALLOW_TEMP_STATE"):
            os.environ.pop(name, None)  # isolated_environment puts the whole environment back.
        self.marketplace = self.checkout("market")
        document = self.marketplace / ".claude-plugin" / "marketplace.json"
        document.parent.mkdir()
        document.write_text('{"plugins": []}', encoding="utf-8")

    def checkout(self, name, parent="work"):
        path = self.root / parent / name
        path.mkdir(parents=True)
        git(path, "init", "-q", "-b", "main")
        git(path, "remote", "add", "origin", self.ORIGIN)
        return path


class RepoNameTests(InstallerTestCase):
    """K1 of Release 4.3: which folder names can be a repo's name."""

    def refusal(self, repos, configured=()):
        """What install.validate says about these repos, or None."""
        install = load("install")
        try:
            install.validate(list(repos), self.marketplace, list(configured))
        except install.InstallError as refused:
            return str(refused)
        return None

    def test_given_a_name_when_checked_then_only_one_that_fits_a_ref_is_taken(self):
        taken = ("a", "0", "A.b_c-9", "x.locked", "lock", "a" * 100)
        refused = ("a" * 101, ".hidden", "-x", "_x", "my repo", "\u00e9", "a\u00e9", "a..b", "x.lock", "a\n",
                   "a~b", "a@{b")
        for name in taken:
            with self.subTest(taken=name):
                self.assertIsNone(self.refusal([self.checkout(name)]))
        for name in refused:
            with self.subTest(refused=name):
                path = self.checkout(name)
                self.assertEqual(self.refusal([path]),
                                 f"{path}: the folder name can't be used in git refs; rename the folder")

    def test_given_names_that_differ_only_in_letter_case_when_checked_then_the_new_repo_is_refused(self):
        places = (("Widget", "a"), ("Widget", "b"), ("wIDGET", "c"))
        first, same, other_case = (self.checkout(name, parent) for name, parent in places)
        for name, repo in {"the same name": same, "another letter case": other_case}.items():
            with self.subTest(name):
                self.assertEqual(self.refusal([repo], [first]), f"{repo}: another configured repo is named Widget")
        with self.subTest("two new repos"):
            self.assertEqual(self.refusal([first, other_case]),
                             f"{other_case}: another configured repo is named Widget")
        with self.subTest("the configured repo itself"):
            self.assertIsNone(self.refusal([first], [first]))

    def test_given_another_path_to_a_repo_when_checked_then_it_is_refused_and_names_the_first(self):
        # Given links to one checkout, one with another name and one with the same
        repo = self.checkout("widget")
        links = [self.root / "gadget", self.root / "links" / "widget"]
        for link in links:
            link.parent.mkdir(exist_ok=True)
            link.symlink_to(repo, target_is_directory=True)

        # When / Then
        for link in links:
            with self.subTest("a configured repo", link=link.name):
                self.assertEqual(self.refusal([link], [repo]), f"{link} is already configured as {repo}")
            with self.subTest("two new repos", link=link.name):
                self.assertEqual(self.refusal([repo, link]), f"{link} is already configured as {repo}")
            with self.subTest("a configured link", link=link.name):
                self.assertEqual(self.refusal([repo], [link]), f"{repo} is already configured as {link}")

    def test_given_two_new_repos_with_different_names_when_checked_then_both_are_taken(self):
        self.assertIsNone(self.refusal([self.checkout("widget"), self.checkout("gadget")]))


class ConfiguredRepoTests(InstallerTestCase):
    """A repo the installer is given is checked each time, whether config.toml names it already or not."""

    def test_given_a_repo_that_is_gone_or_a_configured_one_without_an_origin_when_installed_then_it_is_refused(self):
        """K2 of Release 4.3: a configured git repo stays one without its origin. Another without one is a folder."""
        for name, states in (("no-origin", (True,)), ("gone", (False, True))):
            for configured in states:
                with self.subTest(repo=name, configured=configured):
                    # Given
                    install, config = load("install"), load("config")
                    repo = self.checkout(name, parent=f"work-{configured}")
                    path = self.root / ".local" / "state" / "improvement-loop" / "config.toml"
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(config.dump(config.with_install({}, [str(repo)] if configured else [], None)),
                                    encoding="utf-8")
                    if name == "gone":
                        repo.rename(repo.with_name("moved"))
                    else:
                        git(repo, "remote", "remove", "origin")
                    before, errors = path.read_bytes(), io.StringIO()

                    # When
                    with mock.patch.object(install, "missing_requirements", return_value=[]), \
                            mock.patch.dict(os.environ, {"IMPROVEMENT_LOOP_ALLOW_TEMP_STATE": "1"}), \
                            contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
                        code = install.main(["--repos", str(repo), "--marketplace", str(self.marketplace), "--yes"])

                    # Then
                    self.assertEqual(code, 1, errors.getvalue())
                    self.assertIn(str(repo), errors.getvalue())
                    self.assertEqual(path.read_bytes(), before)


class InstallerErrorTextTests(InstallerTestCase):
    """An error the installer prints holds no control character of a path or of a command's output."""

    ODD = "od\x1b[31md\x07\u202e"

    def run_main(self, *arguments):
        """Run the installer, whose requirements are met, and return its exit code and what it printed on stderr."""
        errors, install = io.StringIO(), load("install")
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
            code = install.main([str(argument) for argument in arguments])
        return code, errors.getvalue()

    def assertPlain(self, result, *expected):
        code, errors = result
        self.assertEqual(code, 1, errors)
        for text in expected:
            self.assertIn(text, errors)
        self.assertEqual([ascii(character) for character in errors if character != "\n"
                          and not character.isprintable()], [], ascii(errors))

    def test_given_an_odd_path_when_refused_then_the_error_shows_it_without_control_characters(self):
        folder = self.root / self.ODD
        folder.mkdir()
        cases = {"a repo": ("--repos", folder, "--marketplace", self.marketplace),
                 "a marketplace": ("--repos", self.checkout("a"), "--marketplace", folder),
                 "a search folder": ("--search", folder / "none")}
        with mock.patch.object(load("install"), "missing_requirements", return_value=[]), \
                mock.patch.dict(os.environ, {"IMPROVEMENT_LOOP_ALLOW_TEMP_STATE": "1"}):
            for name, arguments in cases.items():
                with self.subTest(name):
                    self.assertPlain(self.run_main(*arguments), "od[31md")

    def test_given_an_odd_state_folder_when_refused_then_the_error_shows_it_without_control_characters(self):
        state = self.root / self.ODD
        (state / "improvement-loop").parent.mkdir()
        with mock.patch.object(load("install"), "missing_requirements", return_value=[]), \
                mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(state)}):
            with self.subTest("a temporary folder"):
                self.assertPlain(self.run_main("--repos", self.checkout("a"), "--marketplace", self.marketplace),
                                 "od[31md", "temporary area")
            with self.subTest("a link the purge refuses"):
                (state / "improvement-loop").symlink_to(self.root, target_is_directory=True)
                self.assertPlain(self.run_main("--uninstall", "--purge"), "od[31md", "nothing was removed")

    def test_given_a_commands_odd_output_when_printed_then_it_holds_no_control_characters(self):
        install, timer = load("install"), load("timer")
        with self.subTest("a missing requirement"), mock.patch.object(install, "missing_requirements",
                                                                      return_value=[f"a working bwrap ({self.ODD})"]):
            self.assertPlain(self.run_main("--discover"), "od[31md")
        with self.subTest("the timer"), mock.patch.object(timer, "manager_failure",
                                                          return_value=timer.Failure(self.ODD, 1)):
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                code = install.install_timer()
            self.assertPlain((code, errors.getvalue()), "od[31md")


class ShipTestEnvironmentTests(unittest.TestCase):
    """A64/A68/A69: improve.ship_test_environment(base: Mapping[str, str], tmp: Path, home: Path) -> dict[str, str],
    the no-push environment for sandboxed branch tests."""

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)

    def test_given_a_session_environment_when_built_then_desktop_buses_are_removed_and_the_sandbox_is_marked(self):
        # Given
        tmp, home = self.root / "tmp", self.root / "home"
        base = {
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1/bus", "XDG_RUNTIME_DIR": "/run/user/1",
            "GH_TOKEN": "value", "KEEP_ME": "kept", "PATH": "/usr/bin:/bin",
        }

        # When
        result = load("improve").ship_test_environment(base, tmp, home)
        if result.get("GH_CONFIG_DIR"):
            self.addCleanup(shutil.rmtree, result["GH_CONFIG_DIR"], True)

        # Then
        for removed in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "GH_TOKEN"):
            self.assertNotIn(removed, result)
        self.assertEqual(
            {name: result.get(name) for name in ("IMPROVEMENT_LOOP_SHIP_SANDBOX", "TMPDIR", "HOME", "KEEP_ME")},
            {"IMPROVEMENT_LOOP_SHIP_SANDBOX": "1", "TMPDIR": str(tmp), "HOME": str(home), "KEEP_ME": "kept"},
        )
        self.assertEqual(result.get("GIT_SSH_COMMAND"), "/usr/bin/false")  # K24 of Release 4.3.


class RunTestCommandTests(unittest.TestCase):
    """A68: improve.run_test_command(wrapped, command, checkout, environment) starts the tests in a new session and
    kills the whole process group on timeout, raising improve.ShipFailure."""

    CHILD = (
        "import os, subprocess, sys, time\n"
        "record = sys.argv[1]\n"
        "grandchild = subprocess.Popen(['sleep', '60'])\n"
        "with open(record, 'w') as handle:\n"
        "    handle.write(f'{os.getsid(0) == os.getpid()} {grandchild.pid}\\n')\n"
        "time.sleep(60)\n"
    )

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.record = self.root / "session.txt"

    def wait_until_gone(self, pid):
        """Poll briefly: a killed process needs a moment to be reaped by init, and no notification is available."""
        deadline = datetime.now() + timedelta(seconds=5)
        while datetime.now() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return True
            threading.Event().wait(0.1)
        return False

    def test_given_tests_that_outlive_the_timeout_when_run_then_the_session_leader_and_its_group_are_killed(self):
        # Given
        improve = load("improve")
        wrapped = [sys.executable, "-c", self.CHILD, str(self.record)]

        # When
        with mock.patch.object(improve, "TEST_TIMEOUT_SECONDS", 2):
            with self.assertRaises(improve.ShipFailure):
                improve.run_test_command(wrapped, wrapped, self.root, dict(os.environ))

        # Then
        new_session, grandchild = self.record.read_text(encoding="utf-8").split()
        self.addCleanup(kill_quietly, int(grandchild))
        self.assertEqual(new_session, "True")
        self.assertTrue(self.wait_until_gone(int(grandchild)), "the test command's child outlived the timeout")

    def test_given_tests_that_leave_a_process_behind_when_they_end_then_it_is_killed(self):
        # Given a child that holds none of the command's output open.
        improve = load("improve")
        code = ("import subprocess, sys; quiet = subprocess.DEVNULL; "
                "child = subprocess.Popen(['sleep', '60'], stdin=quiet, stdout=quiet, stderr=quiet); "
                "open(sys.argv[1], 'w').write(str(child.pid))")
        wrapped = [sys.executable, "-c", code, str(self.record)]

        # When
        improve.run_test_command(wrapped, wrapped, self.root, dict(os.environ))

        # Then
        child = int(self.record.read_text(encoding="utf-8"))
        self.addCleanup(kill_quietly, child)
        self.assertTrue(self.wait_until_gone(child), "the test command's child outlived the run")


def kill_quietly(pid):
    try:
        os.kill(pid, 9)
    except ProcessLookupError:
        pass


SB_TOKEN = re.compile(r';[^\n]*|\(|\)|#?"(?:\\.|[^"\\])*"|[^\s()]+')


def parse_sandbox_profile(text):
    """Parse a sandbox profile into nested lists of atoms, dropping comments and string quotes."""
    stack = [[]]
    for token in SB_TOKEN.findall(text):
        if token.startswith(";"):
            continue
        if token == "(":
            stack.append([])
        elif token == ")":
            form = stack.pop()
            stack[-1].append(form)
        else:
            stack[-1].append(token.lstrip("#").strip('"'))
    return stack[0]


def atoms(form):
    if isinstance(form, list):
        return [atom for item in form for atom in atoms(item)]
    return [form]


class ShipTestProfileTests(unittest.TestCase):
    """A68: content of loop/ship-tests.sb, whichever base, (deny default) or (allow default), the fixer chose."""

    PROFILE = PLUGIN_ROOT / "loop" / "ship-tests.sb"
    WRITE_ROOTS = {"WORKTREE", "PRIVATE_TMP", "PRIVATE_HOME"}

    def setUp(self):
        self.forms = [form for form in parse_sandbox_profile(self.PROFILE.read_text(encoding="utf-8"))
                      if isinstance(form, list) and form]
        self.deny_default = ["deny", "default"] in self.forms

    def rules(self, action, operation_prefix):
        return [form for form in self.forms
                if form[0] == action and len(form) > 1 and isinstance(form[1], str)
                and form[1].startswith(operation_prefix)]

    def test_given_the_profile_when_read_then_launching_outside_programs_is_denied(self):
        for operation in ("lsopen", "job-creation", "appleevent-send"):
            with self.subTest(operation=operation):
                # Then
                self.assertEqual(self.rules("allow", operation), [])
                self.assertTrue(self.deny_default or self.rules("deny", operation), operation)

    def test_given_the_profile_when_read_then_mach_lookup_is_denied_except_for_named_services(self):
        # Then
        self.assertTrue(self.deny_default or self.rules("deny", "mach-lookup"))
        for rule in self.rules("allow", "mach-lookup"):
            self.assertGreater(len(rule), 2, "an unfiltered mach-lookup allow")
            self.assertIn("global-name", atoms(rule[2:]), rule)

    def test_given_the_profile_when_read_then_network_and_unix_sockets_are_limited_to_the_write_roots(self):
        # Then
        self.assertTrue(self.deny_default or self.rules("deny", "network"))
        for rule in self.rules("allow", "network"):
            parameters = {atom for atom in atoms(rule) if atom.isupper()}
            self.assertTrue(parameters, f"a network allow without a write-root path filter: {rule}")
            self.assertLessEqual(parameters, self.WRITE_ROOTS, rule)
            self.assertNotIn("*", atoms(rule[2:]), rule)

    def test_given_the_profile_when_read_then_credential_reads_are_denied(self):
        denied = [atom for rule in self.rules("deny", "file-read") for atom in atoms(rule)]
        for suffix in ("/.config/gh", "/.ssh", "/.aws", "/.git-credentials", "/Library/Keychains", "/.netrc",
                       "/.config/git/credentials"):
            with self.subTest(path=suffix):
                # Then
                self.assertIn(suffix, denied)


def deepest_control_nesting(node, depth=0):
    """Return the deepest chain of nested if/for/while statements in a function body; elif adds no level."""
    deepest = depth
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        is_elif = isinstance(node, ast.If) and isinstance(child, ast.If) and node.orelse == [child]
        counts = isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While)) and not is_elif
        deepest = max(deepest, deepest_control_nesting(child, depth + 1 if counts else depth))
    return deepest


class ControlNestingTests(unittest.TestCase):
    """A72: temp_state_reason follows the one-level nesting rule; TempStateReasonTests pins its behavior."""

    def test_given_the_refactored_function_when_its_nesting_is_measured_then_it_is_at_most_one_level(self):
        # Given
        tree = ast.parse((PLUGIN_ROOT / "loop" / "common.py").read_text(encoding="utf-8"))
        function = next(node for node in ast.walk(tree)
                        if isinstance(node, ast.FunctionDef) and node.name == "temp_state_reason")

        # When
        depth = deepest_control_nesting(function)

        # Then
        self.assertLessEqual(depth, 2)


CI_BLOCK_PREFIX = "blocked: changes CI or git configuration"


class CiConfigBlockTests(unittest.TestCase):
    """A78: privacy.ci_path(changed: list[tuple[str, str]]) -> str | None, the first path that blocks the branch, and
    privacy.ci_block_message(path), its listing status since H8 of Release 4.2."""

    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def blocking_path(self, name_status):
        privacy = load("privacy")
        return privacy.ci_path(privacy.parse_name_status_z(name_status_z(*name_status.split("\n"))))

    def test_given_a_blocking_path_when_reported_then_the_status_names_it(self):
        self.assertEqual(load("privacy").ci_block_message(".github/workflows/ci.yml"),
                         f"{CI_BLOCK_PREFIX} (.github/workflows/ci.yml)")

    def test_given_a_change_under_github_when_checked_then_the_branch_is_blocked_naming_the_path(self):
        cases = {
            "add": ("A\t.github/workflows/new.yml", ".github/workflows/new.yml"),
            "modify": ("M\t.github/workflows/offline.yml", ".github/workflows/offline.yml"),
            "delete": ("D\t.github/dependabot.yml", ".github/dependabot.yml"),
            "rename source": ("R100\t.github/workflows/old.yml\tdocs/old-workflow.yml", ".github/workflows/old.yml"),
        }
        for name, (name_status, path) in cases.items():
            with self.subTest(case=name):
                # When
                result = self.blocking_path("M\tREADME.md\n" + name_status)

                # Then
                self.assertEqual(result, path)

    def test_given_changes_outside_github_when_checked_then_nothing_is_blocked(self):
        # When
        result = self.blocking_path("M\tdocs/github.md\nA\tdocs/workflows/ci.yml\nM\tREADME.md")

        # Then
        self.assertIsNone(result)

    def test_given_a_path_named_exactly_github_when_checked_then_the_branch_is_blocked(self):
        # A90: for example a symlink that stands in for the directory.
        cases = {
            "added symlink": "A\t.github\nA\tdocs/ci/workflows/x.yml",
            "delete": "D\t.github",
            "rename source": "R100\t.github\tdocs/old-github",
            "rename destination": "R100\tdocs/old-github\t.github",
        }
        for name, name_status in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.blocking_path("M\tREADME.md\n" + name_status), ".github")

    def test_given_a_path_that_only_resembles_the_root_github_directory_when_checked_then_nothing_is_blocked(self):
        for path in (".githubx/file", ".githubx", "docs/.github/x", "docs/.github"):
            with self.subTest(path=path):
                self.assertIsNone(self.blocking_path(f"A\t{path}"))


class CiConfigBlockUseTests(unittest.TestCase):
    """A78: the listing status and ship_ready both apply the .github/ block, before any gh call or push."""

    def setUp(self):
        self.root = make_temp_dir(self)
        self.state = self.root / "xdg" / "improvement-loop"
        self.state.mkdir(parents=True)
        isolated_environment(self, self.root, XDG_STATE_HOME=str(self.root / "xdg"))
        self.repo = self.root / "sample-repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "github.md").write_text("base\n", encoding="utf-8")
        commit_all(self.repo, "base")
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    def quarantine_change(self, relative, suffix):
        """Commit a change to one path on a side branch and keep it only as the quarantine ref for suffix."""
        git(self.repo, "checkout", "-q", "-b", f"work-{suffix}", "origin/main")
        path = self.repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("name: sample\n", encoding="utf-8")
        commit_all(self.repo, f"Change {relative}")
        git(self.repo, "update-ref", f"refs/improvement-loop/quarantine/sample-repo/{suffix}", "HEAD")
        git(self.repo, "checkout", "-q", "main")
        return f"auto-improve/{suffix}"

    def test_given_a_quarantined_branch_when_its_status_is_listed_then_only_a_github_change_is_blocked(self):
        cases = (
            (".github/workflows/ci.yml", f"{CI_BLOCK_PREFIX} (.github/workflows/ci.yml)"),
            ("docs/github.md", "ready"),
            ("src/github.py", "manual merge: adds src/github.py, which doesn't merge by itself"),
        )
        for index, (relative, expected) in enumerate(cases):
            with self.subTest(path=relative):
                # Given
                branch = self.quarantine_change(relative, f"case-{index}")

                # When
                result = load("improve").branch_status(self.repo, branch)

                # Then
                self.assertEqual(result, expected)

    def test_given_a_github_change_when_shipped_then_it_is_refused_before_any_gh_call_or_push(self):
        # Given
        branch = self.quarantine_change(".github/workflows/ci.yml", "ci-change")
        improve = load("improve")
        untouched = mock.Mock(side_effect=AssertionError("must not run for a blocked branch"))

        # When
        with mock.patch.object(improve, "pull_requests", untouched), \
                mock.patch.object(improve, "import_and_prepare", untouched), \
                mock.patch.object(improve, "open_pull_request", untouched):
            with self.assertRaises(improve.ShipFailure) as raised:
                improve.ship_ready(self.repo, branch, self.root / "marketplace")

        # Then
        self.assertIn(f"{CI_BLOCK_PREFIX} (.github/workflows/ci.yml)", str(raised.exception))
        untouched.assert_not_called()


class AgentDefinitionReasonTests(unittest.TestCase):
    """A79: privacy.path_reason returns `changes an agent definition <path>` under agents/ or codex/agents/."""

    def setUp(self):
        isolated_environment(self, make_temp_dir(self))

    def test_given_an_agent_definition_path_when_checked_then_it_needs_a_manual_merge(self):
        for path in ("agents/x.md", "codex/agents/x.toml"):
            with self.subTest(path=path):
                # When
                result = load("privacy").path_reason("M", path)

                # Then
                self.assertEqual(result, f"changes an agent definition {path}")

    def test_given_a_path_that_only_resembles_an_agent_directory_when_checked_then_no_reason_is_returned(self):
        for path in ("docs/agents/x.md", "agentsx/y.md", "codex/agents.md"):
            with self.subTest(path=path):
                # When
                result = load("privacy").path_reason("M", path)

                # Then
                self.assertIsNone(result)


class GitCommonDirTests(unittest.TestCase):
    """A80: sandboxed_command(..., git_common_dir=<path>) adds a read-only bind of the resolved common git dir on
    Linux, after the system directories and before the write binds; improve.run_tests passes it through."""

    COMMAND = ["python3", "-B", "-m", "unittest"]

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        run = self.root / "state" / "ship-tmp" / "run-1"
        self.worktree, self.tmp, self.home = run / "worktree", run / "tmp", run / "home"
        self.profile = self.root / "ship-tests.sb"

    def test_given_a_common_git_dir_when_wrapped_on_linux_then_it_is_bound_read_only_between_system_and_writes(self):
        # Given a common dir named through a symlink.
        common_dir = self.root / "user-repo" / ".git"
        common_dir.mkdir(parents=True)
        linked = self.root / "linked-git"
        linked.symlink_to(common_dir, target_is_directory=True)
        resolved = str(common_dir.resolve())

        # When
        with system_directories({"/usr": "dir", "/etc": "dir", "/bin": "link:usr/bin"}):
            result = load("improve").sandboxed_command("linux", list(self.COMMAND), self.worktree, self.tmp,
                                                       self.home, self.root, self.profile, git_common_dir=linked)

        # Then
        options, command = parse_bwrap(result)
        self.assertEqual(command, self.COMMAND)
        position = options.index(("--ro-bind", resolved, resolved))
        system = [index for index, option in enumerate(options)
                  if option[0] == "--symlink" or (option[0] == "--ro-bind" and option[1] in SYSTEM_DIRECTORIES)]
        binds = [index for index, option in enumerate(options) if option[0] == "--bind"]
        self.assertLess(max(system), position)
        # A87: after the --tmpfs /tmp pair, so a common dir under /tmp isn't hidden by the tmpfs.
        self.assertLess(options.index(("--tmpfs", "/tmp")), position)
        self.assertLess(position, min(binds))

    def test_given_a_common_git_dir_when_wrapped_on_macos_then_the_command_is_unchanged(self):
        # Given
        improve = load("improve")
        arguments = ("darwin", list(self.COMMAND), self.worktree, self.tmp, self.home, self.root, self.profile)

        # When
        with_dir = improve.sandboxed_command(*arguments, git_common_dir=self.root / "user-repo" / ".git")

        # Then
        self.assertEqual(with_dir, improve.sandboxed_command(*arguments))

    def test_given_a_linked_ship_worktree_when_tests_run_then_its_common_git_dir_reaches_the_sandbox(self):
        # Given a user repo and a linked worktree of it, as ship creates.
        repo = self.root / "user-repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        (repo / "tests").mkdir()
        (repo / "tests" / "test_sample.py").write_text("", encoding="utf-8")
        commit_all(repo, "base")
        self.worktree.parent.mkdir(parents=True)
        git(repo, "worktree", "add", "-q", "--detach", str(self.worktree), "HEAD")
        self.tmp.mkdir()
        self.home.mkdir()
        improve = load("improve")
        builder = mock.Mock(return_value=["true"])

        # When
        with mock.patch.object(improve, "sandboxed_command", builder), \
                mock.patch.object(improve, "run_test_command", mock.Mock()):
            improve.run_tests(improve.ShipRun(self.worktree, self.tmp, self.home))

        # Then
        self.assertTrue(builder.call_args_list)
        for call in builder.call_args_list:
            passed = call.kwargs.get("git_common_dir")
            self.assertIsNotNone(passed, "run_tests did not pass git_common_dir")
            self.assertEqual(Path(passed).resolve(), (repo / ".git").resolve())

    def reject_path_format(self):
        """Put a git first on PATH that refuses --path-format, which git added in 2.31, and otherwise runs git."""
        tools = self.root / "old-git"
        tools.mkdir()
        wrapper = tools / "git"
        wrapper.write_text(
            '#!/bin/sh\n'
            'for argument in "$@"; do\n'
            '  case "$argument" in --path-format*) echo "fatal: unknown option $argument" >&2; exit 129;; esac\n'
            'done\n'
            f'exec {shlex.quote(shutil.which("git"))} "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        os.environ["PATH"] = f"{tools}{os.pathsep}{os.environ['PATH']}"

    def test_given_git_without_path_format_when_the_common_dir_is_read_then_it_is_absolute_and_resolved(self):
        # Given a main checkout, where git prints the relative `.git`, a linked worktree, and a symlink to each. The
        # test's own working directory is neither of them.
        repo, linked = self.root / "old-git-repo", self.root / "old-git-worktree"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main")
        commit_all(repo, "base")
        git(repo, "worktree", "add", "-q", "--detach", str(linked), "HEAD")
        aliases = self.root / "aliases"
        aliases.mkdir()
        (aliases / "repo").symlink_to(repo, target_is_directory=True)
        (aliases / "worktree").symlink_to(linked, target_is_directory=True)
        expected = (repo / ".git").resolve(strict=True)
        self.reject_path_format()
        improve = load("improve")

        for worktree in (repo, linked, aliases / "repo", aliases / "worktree"):
            with self.subTest(worktree=worktree.relative_to(self.root)):
                # When
                try:
                    result = improve.git_common_dir(worktree)
                except improve.ShipFailure as failure:
                    self.fail(f"git_common_dir needs --path-format: {failure}")

                # Then
                self.assertEqual(str(result), str(expected))


class BwrapCheckTests(unittest.TestCase):
    """A82: on Linux, before a review, `improve review` runs `bwrap --ro-bind / / true`. After a failure it never
    starts claude, says why, exits 2 and writes no note (R3-5)."""

    SESSION = "0b6c2f1e-0000-4000-8000-000000000082"

    def setUp(self):
        self.root = make_temp_dir(self)
        self.state = self.root / "xdg" / "improvement-loop"
        self.state.mkdir(parents=True)
        isolated_environment(self, self.root, XDG_STATE_HOME=str(self.root / "xdg"),
                             IMPROVEMENT_LOOP_ALLOW_TEMP_STATE="1")
        (self.state / "config.toml").write_text(
            f'installed_at = "2026-01-01T00:00:00+00:00"\nrepos = []\nmarketplace = "{self.root / "marketplace"}"\n',
            encoding="utf-8")
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.record = self.root / "bwrap-argv.txt"
        os.environ["PATH"] = f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin"
        os.environ["BWRAP_RECORD"] = str(self.record)
        socat = self.bin / "socat"
        socat.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        socat.chmod(0o755)

    def stub_bwrap(self, exit_code):
        tool = self.bin / "bwrap"
        tool.write_text(
            '#!/bin/sh\n'
            'printf \'%s\\n\' "$@" > "$BWRAP_RECORD"\n'
            'printf \'%s\\n\' "bwrap: setting up uid map: Permission denied" "second line" >&2\n'
            f'exit {exit_code}\n',
            encoding="utf-8",
        )
        tool.chmod(0o755)

    def stub_claude(self):
        """Have the review start a claude that writes no note. Return the file it adds a line to each time."""
        starts = self.root / "claude-starts.txt"
        claude = self.bin / "claude"
        claude.write_text(f"#!/bin/sh\necho started >> '{starts}'\n", encoding="utf-8")
        claude.chmod(0o755)
        os.environ["IMPROVEMENT_LOOP_CLAUDE"] = str(claude)
        return starts

    def write_transcript(self):
        """The session's transcript, with work done just now, under the directory reviews read (R3-1)."""
        path = Path(os.environ["HOME"]) / ".claude" / "projects" / "-work" / f"{self.SESSION}.jsonl"
        path.parent.mkdir(parents=True)
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        line = {"type": "user", "timestamp": now, "cwd": str(self.root), "sessionId": self.SESSION,
                "message": {"role": "user", "content": "Fix it."}}
        path.write_text(json.dumps(line) + "\n", encoding="utf-8")
        return path

    def review(self):
        """Run `improve review <session>`, as on Linux. Return its exit code and what it printed to stderr."""
        self.write_transcript()
        errors = io.StringIO()
        with mock.patch.object(sys, "platform", "linux"), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(errors):
            code = load("improve").main(["review", self.SESSION])
        return code, errors.getvalue()

    def verdicts(self):
        lines = (self.state / "notes.jsonl").read_text(encoding="utf-8").splitlines()
        return [json.loads(line)["verdict"] for line in lines]

    def test_given_a_bwrap_that_fails_when_a_session_is_reviewed_then_claude_never_starts(self):
        # Given
        self.stub_bwrap(1)
        starts = self.stub_claude()

        # When
        code, errors = self.review()

        # Then
        self.assertEqual(code, 2, errors)
        self.assertFalse(starts.exists(), "claude was started")
        self.assertEqual(self.record.read_text(encoding="utf-8").splitlines(), ["--ro-bind", "/", "/", "true"])
        self.assertEqual(self.verdicts(), [])
        self.assertRegex(errors, r"(?m)^improve: the review sandbox can't start: .*"
                                 r"bwrap: setting up uid map: Permission denied")

    def test_given_a_bwrap_that_works_when_a_session_is_reviewed_then_claude_starts(self):
        # Given
        self.stub_bwrap(0)
        starts = self.stub_claude()

        # When
        code, errors = self.review()

        # Then claude ran once, and its review failed only because it left no note (R3-6).
        self.assertEqual(code, 1, errors)
        self.assertEqual(self.record.read_text(encoding="utf-8").splitlines(), ["--ro-bind", "/", "/", "true"])
        self.assertEqual(starts.read_text(encoding="utf-8"), "started\n")
        self.assertEqual(self.verdicts(), ["failed"])


class InstallSandboxCheckTests(unittest.TestCase):
    """A84(c): install.missing_requirements runs the functional ship-sandbox check on macOS too."""

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        os.environ["PATH"] = str(self.bin)
        for tool in ("git", "jq", "claude", "gh"):
            self.stub(tool, 0)

    def stub(self, name, exit_code):
        tool = self.bin / name
        tool.write_text(f"#!/bin/sh\nexit {exit_code}\n", encoding="utf-8")
        tool.chmod(0o755)

    def test_given_macos_when_requirements_are_checked_then_a_failing_sandbox_exec_is_reported(self):
        for exit_code, reported in ((1, True), (0, False)):
            with self.subTest(sandbox_exec_exit=exit_code):
                # Given
                self.stub("sandbox-exec", exit_code)

                # When
                with mock.patch.object(sys, "platform", "darwin"):
                    missing = load("install").missing_requirements()

                # Then
                self.assertEqual(any("sandbox-exec" in entry for entry in missing), reported, missing)

    def test_given_no_gh_or_no_login_when_requirements_are_checked_then_nothing_is_missing(self):
        """H11 of Release 4.2."""
        self.stub("sandbox-exec", 0)
        self.stub("gh", 1)
        for gh in ("without a login", "absent"):
            with self.subTest(gh=gh):
                # Given
                if gh == "absent":
                    (self.bin / "gh").unlink()

                # When
                with mock.patch.object(sys, "platform", "darwin"):
                    missing = load("install").missing_requirements()

                # Then
                self.assertEqual(missing, [])


class ShipInAgentSessionTests(unittest.TestCase):
    """A85: improve.main(["ship"]) exits 2 with the refusal when CLAUDECODE is set; listing still works."""

    REFUSAL = "run `improve ship` in your own terminal; it pushes, and agent sessions must not push"

    def setUp(self):
        self.root = make_temp_dir(self)
        self.state = self.root / "xdg" / "improvement-loop"
        self.state.mkdir(parents=True)
        isolated_environment(self, self.root, XDG_STATE_HOME=str(self.root / "xdg"), CLAUDECODE="1",
                             IMPROVEMENT_LOOP_ALLOW_TEMP_STATE="1")
        (self.state / "config.toml").write_text(f'repos = []\nmarketplace = "{self.root / "marketplace"}"\n',
                                                encoding="utf-8")
        (self.state / "claude_dir").write_text("\n", encoding="utf-8")  # So the no-timer text isn't due (R3-25).

    def run_main(self, arguments):
        improve = load("improve")
        ship = mock.Mock(return_value=0)
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.object(improve, "ship", ship), contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(stderr):
            code = improve.main(arguments)
        return code, stdout.getvalue(), stderr.getvalue(), ship

    def test_given_an_agent_session_when_ship_runs_then_it_exits_2_without_shipping(self):
        # When
        code, _, stderr, ship = self.run_main(["ship"])

        # Then
        self.assertEqual(code, 2)
        self.assertIn(self.REFUSAL, stderr)
        ship.assert_not_called()

    def test_given_an_agent_session_when_listing_then_it_still_lists(self):
        # When
        code, stdout, _, _ = self.run_main([])

        # Then
        self.assertEqual(code, 0)
        self.assertEqual(stdout, "No items.\n")


if __name__ == "__main__":
    unittest.main()
