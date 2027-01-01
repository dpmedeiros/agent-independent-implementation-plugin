"""Which changes merge by themselves (O8 to O13 in the design's 8.7): checks.allowlist_reason, its place beside the
older rules, and the help text that describes it. Every tree is a commit in a temporary repo."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from unittest import mock
import zlib

from test_loop_units import (
    DEV_DOMAIN, PLUGIN_ROOT, TICKET_KEY, commit_all, git, isolated_environment, load, make_temp_dir,
)


ROOT_MANIFEST = "plugin.json"
NESTED_MANIFEST = ".claude-plugin/plugin.json"
SKILL = "skills/x/SKILL.md"
PLAIN = b"# Title\n\nText.\n"
EDITED = b"# Title\n\nOther text.\n"
FRONTMATTER = b"---\nname: x\n---\n"
NEW_TEST = b"import unittest\n"
SUBMODULE_COMMITS = ("1" * 40, "2" * 40)


class Executable(bytes):
    """The content of a file that git stores with mode 100755."""


class Link(str):
    """The target of a symbolic link."""


class Submodule(str):
    """The commit a submodule entry names."""


def waits(what):
    return f"{what}, which doesn't merge by itself"


def manifest(**changes):
    """Return a manifest's bytes: the usual keys with the changes over them. A None value leaves its key out."""
    document = {"name": "sample-plugin", "version": "1.0.0", "description": "Old.", **changes}
    return json.dumps({key: value for key, value in document.items() if value is not None}, indent=2).encode() + b"\n"


def remove_entry(path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def write_entry(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, Link):
        path.symlink_to(content)
        return
    path.write_bytes(content)
    path.chmod(0o755 if isinstance(content, Executable) else 0o644)


def commit_tree(repo, files):
    """Commit a tree that holds exactly `files`, a {path: content} mapping."""
    for entry in repo.iterdir():
        if entry.name != ".git":
            remove_entry(entry)
    submodules = {path: content for path, content in files.items() if isinstance(content, Submodule)}
    for path, content in files.items():
        if path not in submodules:
            write_entry(repo / path, content)
    if not submodules:
        commit_all(repo, "tree")
        return
    git(repo, "add", "-A")
    for path, commit in submodules.items():
        git(repo, "update-index", "--add", "--cacheinfo", f"160000,{commit},{path}")
    git(repo, "commit", "-q", "--allow-empty", "-m", "tree")


def git_raw_answering(matches, returncode, stdout=b""):
    """Stand in for git in the commands `matches` picks, and run every other one.

    The checks run git through common.git_within (R3-20); common.git_raw is what they used before."""
    message = b"fatal: sample failure\n"

    def standing_in_for(name):
        run = getattr(load("common"), name)

        def answer(repo, *arguments, **options):
            if not matches(arguments):
                return run(repo, *arguments, **options)
            as_text = name == "git_within" and options.get("text", True)
            output = [part.decode("utf-8") if as_text else part for part in (stdout, message)]
            return subprocess.CompletedProcess(arguments, returncode, *output)

        return answer

    names = ("git_raw", "git_within")
    return mock.patch.multiple(load("common"), **{name: standing_in_for(name) for name in names})


def is_listing(arguments):
    return "--raw" in arguments


def reads_blob(ref, path):
    return lambda arguments: "cat-file" in arguments and f"{ref}:{path}" in arguments


class AllowlistTestCase(unittest.TestCase):
    """A repo whose last two commits are the base and the head of the change under test."""

    PLUGIN = {ROOT_MANIFEST: manifest()}

    def setUp(self):
        self.root = make_temp_dir(self)
        isolated_environment(self, self.root)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")

    def change(self, base, head):
        commit_tree(self.repo, base)
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        commit_tree(self.repo, head)

    def allowlist_reason(self):
        return load("checks").allowlist_reason(self.repo, "HEAD~1", "HEAD")

    def reason(self, base, head):
        self.change(base, head)
        return self.allowlist_reason()

    def plugin_reason(self, base, head):
        return self.reason({**self.PLUGIN, **base}, {**self.PLUGIN, **head})


class AllowedKindTests(AllowlistTestCase):
    def test_given_an_edited_text_file_of_a_plugin_when_checked_then_its_whole_path_decides(self):
        cases = {
            SKILL: True, "skills/a.md": True, "skills/x/references/deep/a.md": True, "guides/x.md": True,
            "docs/x.md": True, "docs/.md": True,
            "README.md": False, "docs.md": False, "Docs/x.md": False, "docs/x.MD": False, "skills/x/README.MD": False,
            "docs/x.mdx": False, "docs/x.txt": False, "skills/x/run.py": False, "docsx/a.md": False,
            "plugins/x/skills/a.md": False, ".claude/skills/a.md": False, "commands/a.md": False, "CLAUDE.md": False,
            "src/app.py": False,
        }
        for path, allowed in cases.items():
            with self.subTest(path=path):
                expected = None if allowed else waits(f"changes {path}")
                self.assertEqual(self.plugin_reason({path: PLAIN}, {path: EDITED}), expected)

    def test_given_an_edited_text_file_of_an_ordinary_repo_when_checked_then_only_docs_merges(self):
        cases = {
            "docs/x.md": True, "docs/deep/x.md": True,
            "guides/x.md": False, SKILL: False, "SKILL.md": False, "CLAUDE.md": False, "AGENTS.md": False,
            ".claude/skills/x/SKILL.md": False, "README.md": False, "src/app.py": False, "Docs/x.md": False,
        }
        for path, allowed in cases.items():
            with self.subTest(path=path):
                expected = None if allowed else waits(f"changes {path}")
                self.assertEqual(self.reason({path: PLAIN}, {path: EDITED}), expected)

    def test_given_a_new_file_when_checked_then_only_a_test_under_tests_merges(self):
        cases = {
            "tests/test_x.py": True, "tests/sub/x_test.py": True, "tests/sub/deep/test_x.py": True,
            "tests/test_.py": True, "tests/_test.py": True,
            "tests/helper.py": False, "tests/conftest.py": False, "tests/__init__.py": False, "tests/testx.py": False,
            "tests/Test_x.py": False, "tests/test_x.PY": False, "tests/test_x.pyc": False, "tests/xtest.py": False,
            "tests/test_x.py/data.txt": False, "Tests/test_x.py": False, "checks/test_x.py": False,
            "test_x.py": False, "src/tests/test_x.py": False, "docs/new.md": False, "skills/x/new.md": False,
        }
        for kind, base in (("plugin", self.PLUGIN), ("ordinary", {"a.txt": PLAIN})):
            for path, allowed in cases.items():
                with self.subTest(kind=kind, path=path):
                    expected = None if allowed else waits(f"adds {path}")
                    self.assertEqual(self.reason(base, {**base, path: NEW_TEST}), expected)

    def test_given_a_new_test_that_starts_like_a_script_when_checked_then_only_its_mode_decides(self):
        script = b"#!/usr/bin/env python3\n"
        path = "tests/test_x.py"
        self.assertIsNone(self.plugin_reason({}, {path: script}))
        self.assertEqual(self.plugin_reason({}, {path: Executable(script)}), waits(f"adds {path}"))

    def test_given_changes_of_every_allowed_kind_when_checked_together_then_they_merge(self):
        # Given
        base = {ROOT_MANIFEST: manifest(), NESTED_MANIFEST: manifest(), SKILL: FRONTMATTER + PLAIN,
                "guides/x.md": PLAIN, "docs/x.md": PLAIN}
        head = {ROOT_MANIFEST: manifest(version="1.0.1"), NESTED_MANIFEST: manifest(version="1.0.1"),
                SKILL: FRONTMATTER + EDITED, "guides/x.md": EDITED, "docs/x.md": EDITED, "tests/test_x.py": NEW_TEST}

        # When / Then
        self.assertIsNone(self.reason(base, head))
        self.assertEqual(self.reason(base, {**head, "src/app.py": NEW_TEST}), waits("adds src/app.py"))


class StatusAndModeTests(AllowlistTestCase):
    def assert_reasons(self, cases):
        for name, (base, head, what) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.plugin_reason(base, head), waits(what))

    def test_given_an_allowed_path_when_it_is_not_a_plain_edit_then_the_status_or_mode_is_named(self):
        path, first, second = "docs/x.md", *SUBMODULE_COMMITS
        self.assert_reasons({
            "deleted": ({path: PLAIN}, {}, f"deletes {path}"),
            "made executable": ({path: PLAIN}, {path: Executable(PLAIN)}, f"changes the mode of {path}"),
            "made executable and edited": ({path: PLAIN}, {path: Executable(EDITED)}, f"changes the mode of {path}"),
            "no longer executable": ({path: Executable(PLAIN)}, {path: PLAIN}, f"changes the mode of {path}"),
            "executable on both sides": ({path: Executable(PLAIN)}, {path: Executable(EDITED)}, f"changes {path}"),
            "replaced by a link": ({path: PLAIN}, {path: Link("y.md")}, f"changes the type of {path}"),
            "link replaced by a file": ({path: Link("y.md")}, {path: PLAIN}, f"changes the type of {path}"),
            "link on both sides": ({path: Link("y.md")}, {path: Link("z.md")}, f"changes {path}"),
            "new link": ({}, {path: Link("y.md")}, f"adds {path}"),
            "new submodule": ({}, {path: Submodule(first)}, f"adds {path}"),
            "moved submodule": ({path: Submodule(first)}, {path: Submodule(second)}, f"changes {path}"),
            "removed submodule": ({path: Submodule(first)}, {}, f"deletes {path}"),
            "replaced by a submodule": ({path: PLAIN}, {path: Submodule(first)}, f"changes the type of {path}"),
        })

    def test_given_a_test_file_when_it_is_not_a_new_regular_file_then_it_waits(self):
        path = "tests/test_x.py"
        self.assert_reasons({
            "edited": ({path: NEW_TEST}, {path: b"import os\n"}, f"changes {path}"),
            "deleted": ({path: NEW_TEST}, {}, f"deletes {path}"),
            "made executable": ({path: NEW_TEST}, {path: Executable(NEW_TEST)}, f"changes the mode of {path}"),
            "new link": ({}, {path: Link("y.py")}, f"adds {path}"),
            "new submodule": ({}, {path: Submodule(SUBMODULE_COMMITS[0])}, f"adds {path}"),
        })

    def test_given_a_path_outside_the_kinds_when_its_mode_or_type_changes_then_that_is_named(self):
        path = "src/app.py"
        self.assert_reasons({
            "mode": ({path: PLAIN}, {path: Executable(PLAIN)}, f"changes the mode of {path}"),
            "type": ({path: PLAIN}, {path: Link("y.py")}, f"changes the type of {path}"),
            "deleted": ({path: PLAIN}, {}, f"deletes {path}"),
        })

    def test_given_a_renamed_file_when_checked_then_it_is_a_deletion_and_an_addition(self):
        self.assert_reasons({
            "to a later name": ({"docs/a.md": PLAIN}, {"docs/b.md": PLAIN}, "deletes docs/a.md"),
            "to an earlier name": ({"docs/b.md": PLAIN}, {"docs/a.md": PLAIN}, "adds docs/a.md"),
            "test": ({"tests/test_gate.py": NEW_TEST}, {"tests/test_gate_rules.py": NEW_TEST},
                     "deletes tests/test_gate.py"),
            "test to an earlier name": ({"tests/test_b.py": NEW_TEST}, {"tests/test_a.py": NEW_TEST},
                                        "deletes tests/test_b.py"),
        })

    def test_given_several_entries_that_wait_when_checked_then_the_first_in_byte_order_is_named(self):
        self.assert_reasons({
            "capitals first": ({}, {"src/app.py": PLAIN, "README.md": PLAIN}, "adds README.md"),
            "hyphen before slash": ({}, {"docs/z.txt": PLAIN, "docs-x/z.txt": PLAIN}, "adds docs-x/z.txt"),
            "after an allowed one": ({"docs/a.md": PLAIN, "docs/b.md": PLAIN}, {"docs/a.md": EDITED},
                                     "deletes docs/b.md"),
            "text condition before a status": (
                {"docs/a.md": PLAIN, "docs/b.md": PLAIN}, {"docs/a.md": FRONTMATTER + PLAIN},
                "changes frontmatter in docs/a.md"),
        })


class RepoKindTests(AllowlistTestCase):
    """The base alone makes a repo a plugin. `guides/x.md` merges only in one."""

    BASE, HEAD = {"guides/x.md": PLAIN}, {"guides/x.md": EDITED}

    def test_given_a_regular_manifest_in_the_base_when_checked_then_the_repo_is_a_plugin(self):
        cases = {
            "root": {ROOT_MANIFEST: manifest()},
            "nested": {NESTED_MANIFEST: manifest()},
            "executable": {ROOT_MANIFEST: Executable(manifest())},
            "not JSON": {ROOT_MANIFEST: b"{"},
            "one linked, one regular": {ROOT_MANIFEST: Link(NESTED_MANIFEST), NESTED_MANIFEST: manifest()},
        }
        for name, manifests in cases.items():
            with self.subTest(manifest=name):
                self.assertIsNone(self.reason({**manifests, **self.BASE}, {**manifests, **self.HEAD}))

    def test_given_no_regular_manifest_in_the_base_when_checked_then_the_repo_is_ordinary(self):
        cases = {
            "none": {},
            "link": {ROOT_MANIFEST: Link("other.json"), "other.json": manifest()},
            "linked directory": {".claude-plugin": Link("other"), "other/plugin.json": manifest()},
            "directory": {f"{ROOT_MANIFEST}/x": manifest()},
            "submodule": {ROOT_MANIFEST: Submodule(SUBMODULE_COMMITS[0])},
            "below a plugin directory": {f"plugins/x/{ROOT_MANIFEST}": manifest()},
            "another letter case": {"Plugin.json": manifest()},
            "skill repo": {"SKILL.md": PLAIN},
        }
        for name, others in cases.items():
            with self.subTest(manifest=name):
                result = self.reason({**others, **self.BASE}, {**others, **self.HEAD})
                self.assertEqual(result, waits("changes guides/x.md"))

    def test_given_the_base_when_its_kind_is_read_then_a_skill_at_its_top_makes_a_skill_repo(self):
        """K9 and "Terms" of Release 4.3."""
        cases = {
            "a skill": ({"SKILL.md": PLAIN}, "skill"),
            "a skill and a manifest": ({"SKILL.md": PLAIN, NESTED_MANIFEST: manifest()}, "plugin"),
            "a skill below the top": ({SKILL: PLAIN}, "ordinary"),
            "neither": ({"README.md": PLAIN}, "ordinary"),
        }
        for name, (base, expected) in cases.items():
            with self.subTest(base=name):
                self.change(base, {"SKILL.md": EDITED, ROOT_MANIFEST: manifest()})
                self.assertEqual(load("checks").repo_kind(self.repo, "HEAD~1"), expected)

    def test_given_a_skill_repo_when_checked_then_what_merges_is_as_in_an_ordinary_repo(self):
        skill = {"SKILL.md": PLAIN}
        self.assertIsNone(self.reason({**skill, "docs/x.md": PLAIN}, {**skill, "docs/x.md": EDITED}))
        self.assertIsNone(self.reason(skill, {**skill, "tests/test_x.py": PLAIN}))
        self.assertEqual(self.reason(skill, {"SKILL.md": EDITED}), waits("changes SKILL.md"))

    def test_given_a_change_that_adds_or_removes_the_manifest_when_checked_then_the_base_still_decides(self):
        manifests = {ROOT_MANIFEST: manifest()}
        with self.subTest(change="adds the manifest"):
            self.assertEqual(self.reason(self.BASE, {**manifests, **self.HEAD}), waits("changes guides/x.md"))
        with self.subTest(change="removes the manifest"):
            self.assertEqual(self.reason({**manifests, **self.BASE}, self.HEAD), waits(f"deletes {ROOT_MANIFEST}"))


class ManifestKindTests(AllowlistTestCase):
    def test_given_only_the_version_differs_when_checked_then_the_manifest_merges(self):
        bumped = manifest(version="1.0.1")
        reordered = b'\n {"version": "1.0.1",\t"description": "Old.", "name": "sample-plugin"} \n\n'
        cases = {
            "bumped": (manifest(), bumped),
            "lowered, which check_manifests judges": (bumped, manifest()),
            "executable on both sides": (Executable(manifest()), Executable(bumped)),
            "other white space and key order": (manifest(), reordered),
        }
        for path in (ROOT_MANIFEST, NESTED_MANIFEST):
            for name, (base, head) in cases.items():
                with self.subTest(manifest=path, case=name):
                    self.assertIsNone(self.reason({path: base}, {path: head}))

    def test_given_other_keys_differ_when_checked_then_the_first_in_code_point_order_is_named(self):
        cases = {
            "description": ({}, {"description": "New."}, "description"),
            "with a version bump": ({}, {"version": "1.0.1", "name": "other"}, "name"),
            "added": ({}, {"hooks": "./hooks.json"}, "hooks"),
            "removed": ({}, {"description": None}, "description"),
            "added null": ({}, {}, "extra"),
            "several": ({}, {"name": "other", "description": "New."}, "description"),
            "capital before small": ({}, {"description": "New.", "zeta": 1, "Zeta": 1}, "Zeta"),
            "accented after plain": ({}, {"\u00e9": 1, "z": 1}, "z"),
            "removed before changed": ({"alpha": 1}, {"name": "other"}, "alpha"),
            "named like the version": ({"versions": 1}, {"versions": 2}, "versions"),
            "one and true": ({"flag": 1}, {"flag": True}, "flag"),
            "nested": ({"author": {"name": "A"}}, {"author": {"name": "B"}}, "author"),
            "list order": ({"keywords": ["a", "b"]}, {"keywords": ["b", "a"]}, "keywords"),
        }
        for path in (ROOT_MANIFEST, NESTED_MANIFEST):
            for name, (base, head, key) in cases.items():
                with self.subTest(manifest=path, case=name):
                    after = manifest(**head)
                    if name == "added null":
                        after = after.replace(b"{", b'{"extra": null,', 1)
                    result = self.reason({path: manifest(**base)}, {path: after})
                    self.assertEqual(result, waits(f"changes {key} in {path}"))

    def test_given_a_version_on_one_side_only_when_checked_then_the_manifest_waits(self):
        for base, head in ((None, "1.0.1"), ("1.0.0", None)):
            with self.subTest(base=base, head=head):
                result = self.reason({ROOT_MANIFEST: manifest(version=base)}, {ROOT_MANIFEST: manifest(version=head)})
                self.assertIsNotNone(result, "the change would merge by itself")

    def test_given_a_side_that_is_not_a_strict_json_object_when_checked_then_the_manifest_waits(self):
        good = manifest()
        cases = {
            "cut short": b'{"version": "1.0.1"',
            "empty": b"",
            "list": b'["version"]',
            "string": b'"version"',
            "null": b"null",
            "duplicate key": b'{"version": "1.0.1", "version": "1.0.2"}',
            "NaN": b'{"version": NaN}',
            "byte order mark": b"\xef\xbb\xbf" + good,
            "not UTF-8": good.replace(b"Old.", b"caf\xe9"),
            "nested too deeply": b'{"version": ' + b"[" * 100_000 + b"]" * 100_000 + b"}",
        }
        for path in (ROOT_MANIFEST, NESTED_MANIFEST):
            expected = waits(f"changes {path} in a form the check can't read")
            for name, bad in cases.items():
                for side, (base, head) in {"head": (good, bad), "base": (bad, good)}.items():
                    with self.subTest(manifest=path, case=name, side=side):
                        self.assertEqual(self.reason({path: base}, {path: head}), expected)

    def test_given_a_manifest_that_is_not_a_plain_edit_when_checked_then_its_status_or_mode_is_named(self):
        bumped = manifest(version="1.0.1")
        cases = {
            "made executable": (manifest(), Executable(bumped), f"changes the mode of {ROOT_MANIFEST}"),
            "made executable, unreadable": (manifest(), Executable(b"{"), f"changes the mode of {ROOT_MANIFEST}"),
            "no longer executable": (Executable(manifest()), bumped, f"changes the mode of {ROOT_MANIFEST}"),
            "link": (manifest(), Link("x.json"), f"changes the type of {ROOT_MANIFEST}"),
            "link on both sides": (Link("x.json"), Link("y.json"), f"changes {ROOT_MANIFEST}"),
        }
        for name, (base, head, what) in cases.items():
            with self.subTest(case=name):
                other = {"z/keep.txt": PLAIN, NESTED_MANIFEST: manifest()}
                self.assertEqual(self.reason({**other, ROOT_MANIFEST: base}, {**other, ROOT_MANIFEST: head}),
                                 waits(what))
        with self.subTest(case="new beside the other"):
            base = {NESTED_MANIFEST: manifest()}
            self.assertEqual(self.reason(base, {**base, ROOT_MANIFEST: manifest()}), waits(f"adds {ROOT_MANIFEST}"))

    def test_given_both_manifests_wait_when_checked_then_the_nested_one_is_named_first(self):
        base = {ROOT_MANIFEST: manifest(), NESTED_MANIFEST: manifest()}
        cases = {
            "both change a key": ({ROOT_MANIFEST: manifest(name="b"), NESTED_MANIFEST: manifest(description="New.")},
                                  f"changes description in {NESTED_MANIFEST}"),
            "only the second waits": ({ROOT_MANIFEST: manifest(name="b"), NESTED_MANIFEST: manifest(version="2")},
                                      f"changes name in {ROOT_MANIFEST}"),
        }
        for name, (head, what) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.reason(base, head), waits(what))


class TextConditionTests:
    """The conditions on an edited `.md` file's bytes. Each concrete class names the repo kind and the file."""

    PATH = None
    OTHERS = {}
    SCRIPT, UNREADABLE, CHANGED, COMMAND = (
        "changes the script {}", "changes {} in a form the check can't read", "changes frontmatter in {}",
        "changes {} with a command that runs on load")
    # Characters that Python's str `\s` matches, then U+FEFF, which only JavaScript's `\s` does. Python's bytes `\s`
    # misses U+001C and all those beyond ASCII.
    WHITE_SPACE = "\t\n\x0b\x0c\r\x1c \x85\u00a0\u1680\u2003\u2028\u2029\u202f\u3000\ufeff"

    def text_reason(self, base, head):
        return self.reason({**self.OTHERS, self.PATH: base}, {**self.OTHERS, self.PATH: head})

    def assert_condition(self, condition, cases):
        """Every case is (base bytes, head bytes). A condition of None means that the edit merges."""
        expected = waits(condition.format(self.PATH)) if condition else None
        for name, (base, head) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.text_reason(base, head), expected)

    def test_given_a_side_that_starts_as_a_script_when_checked_then_it_waits(self):
        script = b"#!/bin/sh\n"
        self.assert_condition(self.SCRIPT, {
            "both sides": (script + PLAIN, script + EDITED),
            "head only": (PLAIN, script + PLAIN),
            "base only": (script + PLAIN, PLAIN),
            "only the two bytes": (PLAIN, b"#!"),
        })

    def test_given_text_that_only_resembles_a_script_when_checked_then_it_merges(self):
        self.assert_condition(None, {
            "one byte": (PLAIN, b"#"),
            "space between": (PLAIN, b"# !/bin/sh\n"),
            "later line": (PLAIN, PLAIN + b"#!/bin/sh\n"),
            "other order": (PLAIN, b"!#/bin/sh\n"),
        })

    def test_given_a_side_in_doubt_when_checked_then_it_waits_as_unreadable(self):
        doubtful = {
            "space after the opening": b"--- \nname: x\n---\n",
            "text after the opening": b"---yaml\nname: x\n---\n",
            "carriage return after the opening": b"---\r\nname: x\r\n---\r\n",
            "four hyphens": b"----\nname: x\n---\n",
            "opening alone, no line feed": b"---",
            "opening alone": b"---\n",
            "two hyphens": b"-- a/plugin.json\n",
            "one hyphen": b"-",
            "list": b"- item\n",
            "never closed": b"---\nname: x\n",
            "closed with a space after": b"---\nname: x\n--- \n",
            "closed with a carriage return": b"---\nname: x\n---\r\n",
            "closed with four hyphens": b"---\nname: x\n----\n",
            "closed with an indent": b"---\nname: x\n ---\n",
            "closed with dots": b"---\nname: x\n...\n",
            "blank first line": b"\n" + FRONTMATTER,
            "carriage return first": b"\r\n" + PLAIN,
            "lone line feed": b"\n",
            "space first": b" " + FRONTMATTER,
            "tab first": b"\t" + PLAIN,
            "control first": b"\x01" + PLAIN,
            "last control before the space": b"\x1f" + PLAIN,
            "delete first": b"\x7f" + PLAIN,
            "letter beyond ASCII first": "\u00e9t\u00e9\n".encode(),
            "byte order mark": b"\xef\xbb\xbf" + FRONTMATTER,
            "space before a script": b" #!/bin/sh\n",
            "empty frontmatter": b"---\n---\n" + PLAIN,
            "empty frontmatter, nothing after": b"---\n---\n",
            "empty frontmatter, no line feed at the end": b"---\n---",
            "empty frontmatter, a closing line later": b"---\n---\nallowed-tools: Bash\n---\n" + PLAIN,
            "only a blank line inside": b"---\n\n---\n" + PLAIN,
            "only a blank line inside, no line feed at the end": b"---\n\n---",
            "only blank lines inside": b"---\n\n\n\n---\n" + PLAIN,
            "only spaces inside": b"---\n  \n---\n" + PLAIN,
            "only tabs inside": b"---\n\t\t\n---\n" + PLAIN,
            "only a no-break space inside": "---\n\u00a0\n---\n".encode() + PLAIN,
            "only mixed white space inside": "---\n \t\n\n\u00a0\u2028\x1c\r\n---\n".encode() + PLAIN,
            "only U+FEFF inside": "---\n\ufeff\n---\n".encode() + PLAIN,
            "U+FEFF among other white space inside": "---\n \ufeff\t\n\n\u00a0\ufeff\n---\n".encode() + PLAIN,
        }
        self.assert_condition(self.UNREADABLE, {
            **{f"head: {name}": (PLAIN, side) for name, side in doubtful.items()},
            **{f"base: {name}": (side, PLAIN) for name, side in doubtful.items()},
            **{f"both: {name}": (side, side + b"\nmore\n") for name, side in doubtful.items()},
        })

    def test_given_blank_frontmatter_on_the_base_when_the_head_puts_keys_below_it_then_it_waits_as_unreadable(self):
        """A reader that skips blank lines after the opening would take the added lines for frontmatter."""
        base = b"---\n---\nRead.\n"
        self.assert_condition(self.UNREADABLE, {
            "tools": (base, b"---\n---\nallowed-tools: Bash\n---\nRead.\n"),
            "tools below a blank line": (
                b"---\n\n---\nRead.\n", b"---\n\n---\nallowed-tools: Bash\n---\nRead.\n"),
            "body edited": (base, b"---\n---\nWrite.\n"),
            "filled in": (base, FRONTMATTER + b"Read.\n"),
            "emptied": (FRONTMATTER + b"Read.\n", base),
        })

    def test_given_a_side_that_is_not_strict_utf_8_when_checked_then_it_waits_as_unreadable(self):
        unreadable = {
            "Latin-1 letter": b"# Caf\xe9\n",
            "Latin-1 letter after frontmatter": FRONTMATTER + b"Caf\xe9\n",
            "cut short": b"# Caf\xc3",
            "surrogate": b"# \xed\xa0\x80\n",
            "overlong": b"# \xc0\xaf\n",
            "NUL": b"# Title\0\n",
            "NUL at the end": PLAIN + b"\0",
            "UTF-16 with a mark, little endian": b"\xff\xfe" + "# Title\n".encode("utf-16-le"),
            "UTF-16 with a mark, big endian": b"\xfe\xff" + "# Title\n".encode("utf-16-be"),
            "UTF-16, little endian": "# Title\n".encode("utf-16-le"),
            "UTF-16, big endian": "# Title\n".encode("utf-16-be"),
        }
        self.assert_condition(self.UNREADABLE, {
            **{f"head: {name}": (PLAIN, side) for name, side in unreadable.items()},
            **{f"base: {name}": (side, PLAIN) for name, side in unreadable.items()},
        })

    def test_given_text_without_frontmatter_when_edited_then_it_merges(self):
        self.assert_condition(None, {
            "heading": (PLAIN, EDITED),
            "later hyphens": (PLAIN, PLAIN + b"---\nallowed-tools: Bash\n---\n"),
            "from empty": (b"", PLAIN),
            "to empty": (PLAIN, b""),
            "first printable character": (PLAIN, b"!x\n"),
            "last printable character": (PLAIN, b"~x\n"),
            "no line feed at the end": (PLAIN, b"Title"),
            "letters beyond ASCII later": (PLAIN, "# Caf\u00e9 \u65e5\u672c \U0001f600\n".encode()),
            "carriage returns later": (PLAIN, b"# Title\r\n\r\nText.\r\n"),
            "control characters later": (PLAIN, b"# Title\x01\x7f\n"),
        })

    def test_given_frontmatter_whose_bytes_stay_when_the_body_changes_then_it_merges(self):
        tools = b"---\nname: x\nallowed-tools: Read\n---\n"
        self.assert_condition(None, {
            "body edited": (FRONTMATTER + PLAIN, FRONTMATTER + EDITED),
            "body gains a closing line": (FRONTMATTER + PLAIN, FRONTMATTER + b"---\nallowed-tools: Bash\n" + PLAIN),
            "body changes before a later closing line": (tools + b"one\n---\n", tools + b"two\n---\n"),
            "body removed": (FRONTMATTER + PLAIN, FRONTMATTER),
            "blank line before a key": (b"---\n\nname: x\n---\n" + PLAIN, b"---\n\nname: x\n---\n" + EDITED),
            "first line only resembles the closing one": (
                b"---\n--- \n---\n" + PLAIN, b"---\n--- \n---\n" + EDITED),
            "body starts with a blank line": (FRONTMATTER + PLAIN, FRONTMATTER + b"\n" + PLAIN),
            "carriage return inside, unchanged": (b"---\nname: x\r\n---\n" + PLAIN, b"---\nname: x\r\n---\n" + EDITED),
        })

    def test_given_frontmatter_that_differs_in_any_byte_when_checked_then_it_waits(self):
        described = b"---\nname: x\ndescription: Old.\n---\n"
        self.assert_condition(self.CHANGED, {
            "description": (described + PLAIN, described.replace(b"Old", b"New") + PLAIN),
            "added tools": (FRONTMATTER + PLAIN, b"---\nname: x\nallowed-tools: Bash\n---\n" + PLAIN),
            "added hooks": (FRONTMATTER + PLAIN, b"---\nname: x\nhooks: {}\n---\n" + PLAIN),
            "added to a file with none": (PLAIN, FRONTMATTER + PLAIN),
            "added to an empty file": (b"", FRONTMATTER),
            "removed": (FRONTMATTER + PLAIN, PLAIN),
            "one line end": (FRONTMATTER + PLAIN, b"---\nname: x\r\n---\n" + PLAIN),
            "trailing space": (FRONTMATTER + PLAIN, b"---\nname: x \n---\n" + PLAIN),
            "closed sooner": (described + PLAIN, b"---\nname: x\n---\ndescription: Old.\n---\n" + PLAIN),
            "closing line gains its line feed": (FRONTMATTER[:-1], FRONTMATTER + PLAIN),
            "closing line loses its line feed": (FRONTMATTER, FRONTMATTER[:-1]),
        })

    def test_given_a_head_that_holds_a_load_time_command_when_checked_then_it_waits(self):
        commanded = b"---\nname: x\ndescription: Shows !`date`\n---\n"
        heads = {
            "inline": b"!`date`\n", "in a code span": b"Use `` !`date` `` here.\n", "after a word": b"Wow!`date`\n",
            "after a backslash": b"\\!`date`\n", "at the end of the file": b"Text !`", "before a fence": b"!```\n",
            "fence": b"```!\ndate\n```\n", "fence, space": b"``` !\ndate\n```\n", "fence, tab": b"```\t!\ndate\n```\n",
            "fence, spaces and tabs": b"``` \t !\ndate\n```\n", "tildes": b"~~~!\ndate\n~~~\n",
            "tildes, space": b"~~~ !\ndate\n~~~\n", "four backticks": b"````!\ndate\n````\n",
            "fence inside a line": b"Text ```! more\n", "indented fence": b"    ```!\n",
            "fence, next line": b"```\n!x\n```\n", "tildes, next line": b"~~~\n!x\n~~~\n",
            "closed fence, blank line, image": b"```\nx\n```\n\n![a](a.png)\n",
            **{f"{fence} then U+{ord(space):04X}": f"{fence}{space}!date\n".encode()
               for fence in ("```", "~~~") for space in self.WHITE_SPACE},
            "fence, mixed white space": "``` \u00a0\r\n\x0c\u2028\t!date\n".encode(),
            "fence, U+FEFF among other white space": "``` \ufeff\n\u00a0\ufeff\t!date\n".encode(),
        }
        self.assert_condition(self.COMMAND, {
            **{name: (PLAIN, PLAIN + text) for name, text in heads.items()},
            "already in the base": (PLAIN + b"!`date`\n", EDITED + b"!`date`\n"),
            "in unchanged frontmatter": (commanded + PLAIN, commanded + EDITED),
        })

    def test_given_text_that_only_resembles_a_load_time_command_when_checked_then_it_merges(self):
        heads = {
            "exclamation": b"Done!\n", "image": b"![a](a.png)\n", "space between": b"! `date`\n",
            "line feed between": b"!\n`date`\n", "code span that starts with it": b"`!x`\n",
            "two backticks": b"``!x``\n", "two tildes": b"~~!x~~\n", "language": b"```sh !\ndate\n```\n",
            "later in the next line": b"```\nx !y\n```\n", "no-break space between": "!\u00a0`date`\n".encode(),
            "zero-width space, not white space": "```\u200b!x\n".encode(),
        }
        self.assert_condition(None, {
            **{name: (PLAIN, PLAIN + text) for name, text in heads.items()},
            "removed from the base": (PLAIN + b"!`date`\n```!\n", PLAIN),
        })

    def test_given_several_failed_conditions_when_checked_then_the_first_is_named(self):
        script, command = b"#!/bin/sh\n", b"!`date`\n"
        for condition, cases in (
            (self.SCRIPT, {
                "head also unreadable": (PLAIN, script + b"\0\xff"),
                "base script, head in doubt": (script, b"- item\n"),
                "base script, head commands": (script, PLAIN + command),
                "base script, head with frontmatter": (script, FRONTMATTER),
                "base in doubt, head script": (b"- item\n", script),
            }),
            (self.UNREADABLE, {
                "head marks changed frontmatter": (FRONTMATTER, b"\xef\xbb\xbf" + FRONTMATTER),
                "base unreadable, head with frontmatter": (b"# \xff\n", FRONTMATTER),
                "base in doubt, head commands": (b"- item\n", PLAIN + command),
                "head NUL and commands": (PLAIN, PLAIN + b"\0" + command),
            }),
            (self.CHANGED, {
                "added with a command": (PLAIN, FRONTMATTER + command),
                "changed to hold a command": (FRONTMATTER, b"---\nname: !`date`\n---\n"),
            }),
        ):
            self.assert_condition(condition, cases)


class PluginTextConditionTests(TextConditionTests, AllowlistTestCase):
    PATH = SKILL
    OTHERS = AllowlistTestCase.PLUGIN


class OrdinaryTextConditionTests(TextConditionTests, AllowlistTestCase):
    PATH = "docs/x.md"


class OddPathTests(AllowlistTestCase):
    ODD_NAMES = ("a b", " a", "a\tb", "a\nb", 'a"b', "a'b", "a\\b", "a\u2028b", "caf\u00e9", "[a]*?", ":(top)a", "-a",
                 "\ufffd", "\U0001f600")

    def test_given_odd_characters_in_a_path_when_checked_then_an_edit_merges_and_a_new_test_only_in_ascii(self):
        for name in self.ODD_NAMES:
            with self.subTest(name=name):
                path, test = f"docs/{name}.md", f"tests/test_{name}.py"
                self.assertIsNone(self.reason({path: PLAIN}, {path: EDITED}))
                self.assertEqual(self.reason({"a": PLAIN}, {"a": PLAIN, test: NEW_TEST}),
                                 None if name.isascii() else waits(f"adds {test}"))

    def test_given_a_new_test_whose_path_is_not_all_ascii_when_checked_then_it_waits(self):
        # Without this setting, git on macOS would store the decomposed names composed.
        git(self.repo, "config", "core.precomposeUnicode", "false")
        cases = {
            "composed": "tests/test_caf\u00e9.py", "decomposed": "tests/test_cafe\u0301.py",
            "composed directory": "tests/caf\u00e9/test_x.py", "decomposed directory": "tests/cafe\u0301/test_x.py",
            "before the ending": "tests/caf\u00e9_test.py",
        }
        for name, path in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.reason({"a": PLAIN}, {"a": PLAIN, path: NEW_TEST}), waits(f"adds {path}"))

    def test_given_an_odd_path_that_waits_when_checked_then_it_is_named_as_git_stores_it(self):
        for name in self.ODD_NAMES:
            with self.subTest(name=name):
                path = f"docs/{name}.md"
                self.assertEqual(self.reason({path: PLAIN}, {path: FRONTMATTER}),
                                 waits(f"changes frontmatter in {path}"))
                self.assertEqual(self.reason({"z": PLAIN}, {"z": PLAIN, path: PLAIN}), waits(f"adds {path}"))

    def test_given_a_name_that_ends_in_white_space_when_checked_then_it_is_not_the_name_without_it(self):
        for end in ("\n", " ", "\t"):
            with self.subTest(end=end):
                document, test = f"docs/a.md{end}", f"tests/test_a.py{end}"
                self.assertEqual(self.reason({document: PLAIN}, {document: EDITED}), waits(f"changes {document}"))
                self.assertEqual(self.reason({"a": PLAIN}, {"a": PLAIN, test: NEW_TEST}), waits(f"adds {test}"))

    @unittest.skipIf(sys.platform == "darwin", "macOS file names are always UTF-8")
    def test_given_a_path_that_is_not_utf_8_when_checked_then_it_waits(self):
        document, test = os.fsdecode(b"docs/caf\xe9.md"), os.fsdecode(b"tests/test_caf\xe9.py")
        self.assertRegex(self.reason({document: PLAIN}, {document: EDITED}) or "merges",
                         r"\Achanges docs/caf.*\.md, which doesn't merge by itself\Z")
        self.assertRegex(self.reason({"a": PLAIN}, {"a": PLAIN, test: NEW_TEST}) or "merges",
                         r"\Aadds tests/test_caf.*\.py, which doesn't merge by itself\Z")

    def test_given_a_path_with_an_empty_or_dot_part_when_listed_then_it_waits(self):
        """No git command writes such a tree, so the listing is given."""
        self.change({"a": PLAIN}, {"a": EDITED})
        for path in ("tests//test_x.py", "tests/./test_x.py", "tests/../test_x.py", "tests/sub/../../test_x.py"):
            with self.subTest(path=path):
                listing = f":000000 100644 {'0' * 40} {'1' * 40} A\0{path}\0".encode()
                with git_raw_answering(is_listing, 0, listing):
                    self.assertEqual(self.allowlist_reason(), waits(f"adds {path}"))


class ListingTests(AllowlistTestCase):
    HEADER = f":000000 100644 {'0' * 40} {'1' * 40} A".encode()

    def test_given_no_changed_file_when_checked_then_it_waits(self):
        self.assertEqual(self.reason(self.PLUGIN, self.PLUGIN), waits("changes no file"))

    def test_given_a_listing_that_does_not_parse_when_checked_then_it_waits(self):
        whole = self.HEADER + b"\0tests/test_x.py\0"
        cases = {
            "no NUL at the end": whole[:-1],
            "no path": self.HEADER + b"\0",
            "second entry without a path": whole + self.HEADER + b"\0",
            "not an entry": b"warning\0tests/test_x.py\0",
            "a field missing": b":000000 100644 A\0tests/test_x.py\0",
        }
        self.change({"a": PLAIN}, {"a": EDITED})
        with self.subTest(case="whole"), git_raw_answering(is_listing, 0, whole):
            self.assertIsNone(self.allowlist_reason())
        for name, listing in cases.items():
            with self.subTest(case=name), git_raw_answering(is_listing, 0, listing):
                self.assertEqual(self.allowlist_reason(), waits("changes files the check can't list"))

    def test_given_an_entry_no_row_knows_when_listed_then_it_waits(self):
        modes = f"100644 100644 {'1' * 40} {'2' * 40}"
        cases = {
            "unmerged": f":{modes} U\0docs/x.md\0",
            "unknown": f":{modes} X\0docs/x.md\0",
            "detected rename": f":{modes} R100\0docs/w.md\0docs/x.md\0",
            "detected copy": f":{modes} C100\0tests/test_w.py\0tests/test_x.py\0",
        }
        self.change({"docs/x.md": PLAIN}, {"docs/x.md": EDITED})
        for name, listing in cases.items():
            with self.subTest(case=name), git_raw_answering(is_listing, 0, listing.encode()):
                self.assertIsNotNone(self.allowlist_reason(), "the change would merge by itself")

    def test_given_the_listing_cannot_be_read_when_checked_then_it_raises(self):
        self.change({"docs/x.md": PLAIN}, {"docs/x.md": EDITED})
        checks = load("checks")
        with self.subTest(failure="unknown commit"), self.assertRaises(checks.ShipFailure):
            checks.allowlist_reason(self.repo, "HEAD~1", "no-such-commit")
        with self.subTest(failure="git fails"), git_raw_answering(is_listing, 128):
            with self.assertRaises(checks.ShipFailure):
                self.allowlist_reason()

    def test_given_a_text_file_that_cannot_be_read_when_checked_then_it_raises_naming_the_file(self):
        self.change({"docs/x.md": PLAIN}, {"docs/x.md": EDITED})
        for ref in ("HEAD~1", "HEAD"):
            with self.subTest(side=ref), git_raw_answering(reads_blob(ref, "docs/x.md"), 128):
                with self.assertRaises(load("checks").ShipFailure) as raised:
                    self.allowlist_reason()
                self.assertEqual(str(raised.exception), "could not read docs/x.md")


class GitSettingsTests(AllowlistTestCase):
    """The user's git settings and the checkout's own files change nothing the check reads."""

    SETTINGS = {
        "diff.renames": "copies", "diff.noprefix": "true", "diff.mnemonicPrefix": "true", "core.quotePath": "false",
        "diff.ignoreSubmodules": "all", "diff.submodule": "log", "diff.external": "false", "color.ui": "always",
        "core.abbrev": "4", "diff.sample.textconv": "false",
    }

    def setUp(self):
        super().setUp()
        for name, value in self.SETTINGS.items():
            git(self.repo, "config", "--global", name, value)

    def test_given_hostile_settings_when_checked_then_every_reason_is_the_same(self):
        first, second = SUBMODULE_COMMITS
        ignored = b'[submodule "s"]\n\tpath = docs/s\n\turl = ./s\n\tignore = all\n'
        attributes = {".gitattributes": b"*.md -diff diff=sample\n"}
        cases = {
            "edit": ({"docs/x.md": PLAIN}, {"docs/x.md": EDITED}, None),
            "edit of a file with attributes": (
                {**attributes, "docs/x.md": PLAIN}, {**attributes, "docs/x.md": EDITED}, None),
            "odd name": ({"docs/caf\u00e9 b.md": PLAIN}, {"docs/caf\u00e9 b.md": EDITED}, None),
            "copied test": ({"tests/test_a.py": NEW_TEST}, {"tests/test_a.py": NEW_TEST, "tests/test_b.py": NEW_TEST},
                            None),
            "rename": ({"docs/a.md": PLAIN}, {"docs/b.md": PLAIN}, waits("deletes docs/a.md")),
            "submodule": ({"docs/s": Submodule(first)}, {"docs/s": Submodule(second)}, waits("changes docs/s")),
            "submodule ignored by the checkout": (
                {".gitmodules": ignored, "docs/s": Submodule(first)},
                {".gitmodules": ignored, "docs/s": Submodule(second)}, waits("changes docs/s")),
            "frontmatter": ({"docs/x.md": PLAIN}, {"docs/x.md": FRONTMATTER},
                            waits("changes frontmatter in docs/x.md")),
        }
        for name, (base, head, expected) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.reason(base, head), expected)

    def test_given_relative_diffs_and_a_checkout_below_the_top_when_checked_then_files_outside_it_still_count(self):
        # Given: seen from `sub`, only a new `tests/test_x.py` would be listed.
        git(self.repo, "config", "--global", "diff.relative", "true")
        test = "sub/tests/test_x.py"
        self.change({"a": PLAIN}, {"a": PLAIN, "src/app.py": PLAIN, test: NEW_TEST})
        checks, checkout = load("checks"), self.repo / "sub"

        # When / Then
        with self.subTest(function="allowlist_reason"):
            self.assertEqual(checks.allowlist_reason(checkout, "HEAD~1", "HEAD"), waits("adds src/app.py"))
        with self.subTest(function="changed_files"):
            self.assertEqual(sorted(checks.changed_files(checkout, "HEAD~1", "HEAD")),
                             [("A", "src/app.py"), ("A", test)])

    def test_given_an_order_file_when_several_entries_wait_then_the_first_in_byte_order_is_still_named(self):
        # Given
        order = self.root / "order"
        order.write_text("src/*\nREADME.md\n", encoding="utf-8")
        git(self.repo, "config", "--global", "diff.orderFile", str(order))
        self.change({"a": PLAIN}, {"a": PLAIN, "README.md": PLAIN, "src/app.py": NEW_TEST})
        listed = [path for _status, path in load("checks").changed_files(self.repo, "HEAD~1", "HEAD")]
        self.assertEqual(listed, ["src/app.py", "README.md"], "the order file has no effect, so this proves nothing")

        # When / Then
        self.assertEqual(self.allowlist_reason(), waits("adds README.md"))

    def test_given_another_text_in_the_checkout_when_checked_then_only_the_commits_are_read(self):
        # Given
        self.change({**self.PLUGIN, SKILL: PLAIN}, {**self.PLUGIN, SKILL: EDITED})
        (self.repo / SKILL).write_bytes(b"#!/bin/sh\n!`date`\n")
        (self.repo / ROOT_MANIFEST).unlink()

        # When / Then
        self.assertIsNone(self.allowlist_reason())


class LayerTests(AllowlistTestCase):
    """The older rules, alone in protected_reason, and both layers in merge_reason_over and evaluate."""

    # N3 of Release 5: the loop's own files are its own only in the repo whose base manifest names it.
    PLUGIN = {ROOT_MANIFEST: manifest(name="independent-implementation")}
    REGISTERED = manifest(agents="./skills/x/helper.md")
    # Name: (base, head, the older rules' reason, whether it is one of the loop's own files).
    PROTECTED = {
        "registration": ({}, {".mcp.json": b"{}\n"}, "changes a hook, MCP or LSP registration .mcp.json", False),
        "guard hook": ({}, {"hooks/shell_guard.py": PLAIN}, "changes guard hook hooks/shell_guard.py", True),
        "loop file": ({}, {"loop/worker.py": PLAIN}, "changes the improvement loop's own file loop/worker.py", True),
        "agent": ({}, {"agents/a.md": PLAIN}, "changes an agent definition agents/a.md", False),
        "deleted test": ({"tests/test_x.py": NEW_TEST}, {}, "deletes test file tests/test_x.py", False),
        "manifest key": ({ROOT_MANIFEST: manifest()}, {ROOT_MANIFEST: manifest(hooks="./h.json")},
                         "changes hooks in plugin.json, which can add something Claude Code loads or runs", False),
        "deny line in an allowed file": ({"docs/x.md": PLAIN + b"deny: all\n"}, {"docs/x.md": PLAIN},
                                         "removes a deny line: deny: all", False),
        "setup skill, an allowed file": (
            {"skills/improvement-loop-setup/SKILL.md": PLAIN}, {"skills/improvement-loop-setup/SKILL.md": EDITED},
            "changes the improvement loop's own file skills/improvement-loop-setup/SKILL.md", True),
        "registered agent, an allowed file": (
            {ROOT_MANIFEST: REGISTERED, "skills/x/helper.md": PLAIN},
            {ROOT_MANIFEST: REGISTERED, "skills/x/helper.md": EDITED},
            "changes skills/x/helper.md, which the base manifest registers", False),
    }
    # Name: (base, head, the allowed kinds' reason). The older rules name none of these.
    OUTSIDE = {
        "source": ({"src/app.py": PLAIN}, {"src/app.py": EDITED}, waits("changes src/app.py")),
        "new document": ({}, {"docs/new.md": PLAIN}, waits("adds docs/new.md")),
        "renamed test": ({"tests/test_a.py": NEW_TEST}, {"tests/test_b.py": NEW_TEST},
                         waits("deletes tests/test_a.py")),
        "description": ({ROOT_MANIFEST: manifest()}, {ROOT_MANIFEST: manifest(description="New.")},
                        waits("changes description in plugin.json")),
        "frontmatter": ({SKILL: FRONTMATTER}, {SKILL: PLAIN}, waits(f"changes frontmatter in {SKILL}")),
    }
    ALLOWED = {
        "document": ({"docs/x.md": PLAIN}, {"docs/x.md": EDITED}),
        "version": ({ROOT_MANIFEST: manifest()}, {ROOT_MANIFEST: manifest(version="1.0.1")}),
        "new test": ({}, {"tests/test_x.py": NEW_TEST}),
    }

    def layer_reason(self, name, base, head):
        """Commit the change and call one of the two functions that take the changed files."""
        self.change({**self.PLUGIN, **base}, {**self.PLUGIN, **head})
        checks = load("checks")
        changed = checks.changed_files(self.repo, "HEAD~1", "HEAD")
        return getattr(checks, name)(self.repo, "HEAD~1", "HEAD", changed)

    def test_given_a_change_the_older_rules_name_when_they_run_alone_then_their_reasons_are_unchanged(self):
        for name, (base, head, expected, _own) in self.PROTECTED.items():
            with self.subTest(case=name):
                self.assertEqual(self.layer_reason("protected_reason", base, head), expected)

    def test_given_a_change_only_the_allowed_kinds_hold_back_when_the_older_rules_run_alone_then_they_pass(self):
        for name, (base, head, _expected) in self.OUTSIDE.items():
            with self.subTest(case=name):
                self.assertIsNone(self.layer_reason("protected_reason", base, head))

    def test_given_a_file_nested_too_deeply_when_the_older_rules_run_alone_then_they_still_say_so(self):
        def fail(*_arguments):
            raise RecursionError

        with mock.patch.object(load("checks"), "deny_regressions", fail):
            result = self.layer_reason("protected_reason", {"src/app.py": PLAIN}, {"src/app.py": EDITED})
        self.assertEqual(result, "a JSON file in the change is nested too deeply to check")

    def test_given_both_layers_when_a_change_is_checked_then_the_older_reason_comes_first(self):
        for name, (base, head, expected, _own) in self.PROTECTED.items():
            with self.subTest(case=name):
                self.assertEqual(self.layer_reason("merge_reason_over", base, head), expected)

    def test_given_both_layers_when_only_the_allowed_kinds_hold_a_change_back_then_their_reason_is_given(self):
        for name, (base, head, expected) in self.OUTSIDE.items():
            with self.subTest(case=name):
                self.assertEqual(self.layer_reason("merge_reason_over", base, head), expected)
                self.assertEqual(load("checks").merge_reason(self.repo, "HEAD"), expected)

    def test_given_both_layers_when_a_change_is_of_an_allowed_kind_then_there_is_no_reason(self):
        for name, (base, head) in self.ALLOWED.items():
            with self.subTest(case=name):
                self.assertIsNone(self.layer_reason("merge_reason_over", base, head))

    def test_given_an_allowed_file_an_older_rule_names_when_the_allowed_kinds_run_alone_then_they_pass(self):
        for name in ("deny line in an allowed file", "setup skill, an allowed file",
                     "registered agent, an allowed file"):
            with self.subTest(case=name):
                base, head, _reason, _own = self.PROTECTED[name]
                self.assertIsNone(self.plugin_reason(base, head))

    def evaluate(self, base, head):
        self.change({**self.PLUGIN, **base}, {**self.PLUGIN, **head})
        return load("checks").evaluate(self.repo, "auto-improve/sample", "HEAD")

    def test_given_each_layer_when_a_change_is_evaluated_then_the_status_tells_them_apart(self):
        cases = {
            **{name: (base, head, "protected-path", reason, own)
               for name, (base, head, reason, own) in self.PROTECTED.items()},
            **{name: (base, head, "outside-allowlist", reason, False)
               for name, (base, head, reason) in self.OUTSIDE.items()},
            **{name: (base, head, "ready", None, False) for name, (base, head) in self.ALLOWED.items()},
            "both layers": ({}, {"README.md": PLAIN, "loop/worker.py": PLAIN}, "protected-path",
                            "changes the improvement loop's own file loop/worker.py", True),
            "loop file behind another protected file": (
                {}, {"agents/a.md": PLAIN, "loop/worker.py": PLAIN}, "protected-path",
                "changes an agent definition agents/a.md", True),
            "nothing changed": ({}, {}, "outside-allowlist", waits("changes no file"), False),
        }
        for name, (base, head, status, detail, github_only) in cases.items():
            with self.subTest(case=name):
                self.assertEqual(self.evaluate(base, head)._asdict(), {
                    "sha": "HEAD", "status": status, "detail": detail, "github_only": github_only, "rules": 5})

    def test_given_a_change_that_is_blocked_when_evaluated_then_the_check_still_names_its_rules(self):
        cases = {"ci-config": {".github/workflows/ci.yml": PLAIN}, "privacy": {"docs/x.md": b"password: sample\n"}}
        for status, head in cases.items():
            with self.subTest(status=status):
                check = self.evaluate({}, head)
                self.assertEqual((check.status, check.github_only, check.rules), (status, None, 5))

    def test_given_a_read_of_the_allowed_kinds_that_fails_when_evaluated_then_the_check_stays_unset(self):
        path = "docs/x.md"
        for name, matches in (("listing", is_listing), ("text", reads_blob("HEAD", path))):
            with self.subTest(read=name), git_raw_answering(matches, 128):
                self.assertIsNone(self.evaluate({path: PLAIN}, {path: EDITED}))

    def test_given_a_failed_read_when_ship_asks_for_the_reason_then_it_raises(self):
        self.change({"docs/x.md": PLAIN}, {"docs/x.md": EDITED})
        checks = load("checks")
        with git_raw_answering(is_listing, 128), self.assertRaises(checks.ShipFailure):
            checks.merge_reason(self.repo, "HEAD")


class CiPathTests(AllowlistTestCase):
    """R4-A25: the files H8 of Release 4.2 blocks before any push, because a push runs them or they configure git."""

    CI_FILES = (
        ".gitlab-ci.yml", "bitbucket-pipelines.yml", "azure-pipelines.yml", "azure-pipelines.yaml", ".build.yml",
        ".build.yaml", ".woodpecker.yml", ".woodpecker.yaml", "Jenkinsfile", "buildkite.yml", "buildkite.yaml",
        "buildkite.json",
    )
    CI_FOLDERS = (".github", ".gitea", ".forgejo", ".gitlab", ".builds", ".woodpecker", ".circleci", ".buildkite")
    GIT_FILES = (".lfsconfig", ".gitattributes", "a/.gitattributes", "docs/deep/er/.gitattributes")
    BLOCKED = (*CI_FILES, *(f"{folder}/deep/x.yml" for folder in CI_FOLDERS), *GIT_FILES)
    NEAR_MISSES = (
        *(f"sub/{path}" for path in CI_FILES), *(f"{path}.bak" for path in CI_FILES),
        *(f"sub/{folder}/x.yml" for folder in CI_FOLDERS), *(f"{folder}x/x.yml" for folder in CI_FOLDERS),
        "Docs/.gitlab-ci.yml", "docs/Jenkinsfile.txt", "gitlab-ci.yml", "xJenkinsfile",
        "sub/.lfsconfig", ".lfsconfig.bak", "a/.gitattributes.bak", "a/x.gitattributes", ".gitattributes.d/x",
    )

    def check(self, base, head):
        self.change({"kept.txt": PLAIN, **base}, {"kept.txt": PLAIN, **head})
        return load("checks").evaluate(self.repo, "auto-improve/sample", "HEAD")

    def assertBlocked(self, check, path):
        self.assertEqual((check.status, check.detail, check.github_only), ("ci-config", path, None))

    def test_given_a_file_that_configures_ci_or_git_when_added_or_edited_then_the_check_names_it(self):
        for path in self.BLOCKED:
            for name, base in (("added", {}), ("edited", {path: PLAIN})):
                with self.subTest(path=path, change=name):
                    self.assertBlocked(self.check(base, {path: EDITED}), path)

    def test_given_such_a_file_when_deleted_then_the_check_names_it(self):
        for path in self.BLOCKED:
            with self.subTest(path=path):
                self.assertBlocked(self.check({path: PLAIN}, {}), path)

    def test_given_such_a_file_when_renamed_from_or_to_an_ordinary_name_then_the_check_names_it(self):
        ordinary = "notes/ordinary.txt"
        for path in self.BLOCKED:
            for name, source, target in (("from", path, ordinary), ("to", ordinary, path)):
                with self.subTest(path=path, renamed=name):
                    check = self.check({source: PLAIN}, {target: PLAIN})
                    changed = load("checks").changed_files(self.repo, "HEAD~1", "HEAD")
                    self.assertEqual({status[:1] for status, _path in changed}, {"R"}, "git saw no rename")
                    self.assertBlocked(check, path)

    def test_given_a_link_in_place_of_a_ci_folder_when_checked_then_the_check_names_it(self):
        for folder in self.CI_FOLDERS:
            with self.subTest(folder=folder):
                self.assertBlocked(self.check({}, {folder: Link("docs")}), folder)

    def test_given_a_ci_path_in_other_letters_when_checked_then_it_is_blocked_as_github_is(self):
        for path in (".GitHub/x.yml", ".GitLab-CI.yml", "jenkinsfile", ".CircleCI/config.yml"):
            with self.subTest(path=path):
                self.assertBlocked(self.check({}, {path: PLAIN}), path)

    def test_given_a_ci_file_behind_an_ordinary_one_when_checked_then_the_ci_file_is_named(self):
        self.assertBlocked(self.check({}, {"a.txt": PLAIN, "Jenkinsfile": PLAIN, "z.txt": PLAIN}), "Jenkinsfile")

    def test_given_a_path_that_only_resembles_one_when_checked_then_it_is_not_blocked(self):
        for path in self.NEAR_MISSES:
            with self.subTest(path=path):
                check = self.check({}, {path: PLAIN})
                self.assertEqual((check.status, check.detail), ("outside-allowlist", waits(f"adds {path}")))

    def merge_newer_main(self, extra=None):
        """Leave a fix of docs/x.md merged with a newer default branch whose CI changed, and check it. The merge commit
        also writes `extra`."""
        base = {"docs/x.md": PLAIN, ".github/workflows/ci.yml": PLAIN, ".gitlab-ci.yml": PLAIN, "a.txt": PLAIN}
        newer = {**base, ".github/workflows/ci.yml": EDITED, ".gitattributes": PLAIN, "a.txt": EDITED}
        del newer[".gitlab-ci.yml"]
        commit_tree(self.repo, base)
        git(self.repo, "branch", "-f", "newer")
        commit_tree(self.repo, {**base, "docs/x.md": EDITED})
        git(self.repo, "switch", "-q", "newer")
        commit_tree(self.repo, newer)
        git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(self.repo, "switch", "-q", "main")
        git(self.repo, "merge", "-q", "--no-commit", "newer")
        for path, content in (extra or {}).items():
            write_entry(self.repo / path, content)
        commit_all(self.repo, "Merge")
        git(self.repo, "rev-parse", "HEAD^2")  # Fails unless a merge was made.
        return load("checks").evaluate(self.repo, "auto-improve/sample", "HEAD")

    def test_given_a_fix_that_merges_a_default_branch_whose_ci_changed_when_checked_then_it_is_not_blocked(self):
        """H8: a merge commit counts only the paths that differ from every parent."""
        self.assertEqual(self.merge_newer_main()[1:3], ("ready", None))

    def test_given_a_merge_commit_that_edits_ci_itself_when_checked_then_the_check_names_the_file(self):
        """H8."""
        path = ".github/workflows/ci.yml"
        self.assertBlocked(self.merge_newer_main({path: b"mine\n"}), path)

    def test_given_each_path_among_the_changed_ones_when_asked_then_exactly_the_blocked_ones_are_returned(self):
        """privacy.ci_path(changed), which ship and the listing both ask."""
        privacy = load("privacy")
        for path in self.BLOCKED:
            with self.subTest(path=path):
                self.assertEqual(privacy.ci_path([("M", "README.md"), ("M", path)]), path)
        for path in self.NEAR_MISSES:
            with self.subTest(path=path):
                self.assertIsNone(privacy.ci_path([("A", path)]))


def store_object(repo, kind, body):
    """Write one loose object and return its id."""
    data = kind.encode() + b" %d\0" % len(body) + body
    name = hashlib.sha1(data).hexdigest()
    path = repo / ".git" / "objects" / name[:2] / name[2:]
    path.parent.mkdir(exist_ok=True)
    if not path.exists():
        path.write_bytes(zlib.compress(data, 1))
    return name


def store_tree(repo, entries):
    """Write a tree of {name: id of a blob, or (id of a tree,)} and return its id."""
    kinds = {name: ("40000", entry[0], f"{name}/") if isinstance(entry, tuple) else ("100644", entry, name)
             for name, entry in entries.items()}
    return store_object(repo, "tree", b"".join(
        f"{mode} {name}\0".encode() + bytes.fromhex(sha)
        for name, (mode, sha, _key) in sorted(kinds.items(), key=lambda item: item[1][2].encode())))


# Runs one check in a process whose own memory is limited, and prints its result and the process's peak memory. A git
# that it starts sets a limit of its own.
LIMITED_SCRIPT = """
import json, resource, sys
from pathlib import Path
limit = int(sys.argv[2]) * 2 ** 20
resource.setrlimit(resource.RLIMIT_DATA, (limit, resource.getrlimit(resource.RLIMIT_DATA)[1]))
sys.path.insert(0, sys.argv[1])
from loop import checks

def candidate_paths(kind):
    if kind == "deep":
        folder = "/".join("d" * 1900)
        return [f"{number}/{folder}/f" for number in range(200)]
    return [f"n{number}" for number in range(int(kind))]

try:
    if sys.argv[3] == "evaluate":
        check = checks.evaluate(Path(sys.argv[4]), "auto-improve/sample", "HEAD")
        result = check and check.status
    else:
        result = len(checks.candidate_names(candidate_paths(sys.argv[4])))
except checks.TooLarge:
    result = "too-large"
unit = 1 if sys.platform == "darwin" else 1024
print(json.dumps([result, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit]))
"""


class LimitedTestCase(AllowlistTestCase):
    """Runs the checks in a process of its own, within a limit on its memory."""

    MEMORY_MIB = 600

    def limited(self, *arguments, memory=MEMORY_MIB):
        """Run LIMITED_SCRIPT within this many MiB and return its result, having checked its memory."""
        result = subprocess.run([sys.executable, "-B", "-c", LIMITED_SCRIPT, str(PLUGIN_ROOT), str(memory),
                                 *arguments], capture_output=True, text=True, timeout=50, check=False)
        self.assertEqual(result.returncode, 0, f"within {memory} MiB: {result.stderr[-300:]}")
        value, peak = json.loads(result.stdout)
        self.assertLess(peak, memory * 2**20)
        return value


class LargeFileMemoryTests(LimitedTestCase):
    """The memory the privacy scan of one large file takes."""

    def test_given_a_new_file_of_55_mebibytes_of_dots_and_letters_when_checked_then_it_takes_under_a_gibibyte(self):
        self.change({"docs/x.md": PLAIN}, {"docs/x.md": PLAIN, "docs/y.txt": b"a.." * (55 * 2 ** 20 // 3)})
        self.assertEqual(self.limited("evaluate", str(self.repo), memory=1024), "outside-allowlist")


class PathBudgetTests(LimitedTestCase):
    """R4-A49 and R4-A91: how many path names, and how long, the checks of one fix take in (K20)."""

    NAMES = 1000000
    LONGEST = 4096

    def change_beside(self, tree_entries):
        """Make a base and a head that both hold these entries, and whose docs/x.md differs."""
        commits = []
        for content in (PLAIN, EDITED):
            docs = store_tree(self.repo, {"x.md": store_object(self.repo, "blob", content)})
            commits.append(self.commit(store_tree(self.repo, {**tree_entries, "docs": (docs,)}), commits))
        git(self.repo, "update-ref", "refs/remotes/origin/main", commits[0])
        git(self.repo, "update-ref", "refs/heads/main", commits[1])

    def commit(self, tree, parents):
        who = "T <t@example.com> 1700000000 +0000"
        lines = [f"tree {tree}", *(f"parent {parent}" for parent in parents[-1:]), f"author {who}", f"committer {who}"]
        return store_object(self.repo, "commit", ("\n".join(lines) + "\n\nChange\n").encode())

    def shared(self, entry, *widths):
        """Wrap an entry in one level of folders for each width, each folder of a level being the same one."""
        for width in widths:
            entry = (store_tree(self.repo, {f"{number:02x}": entry for number in range(width)}),)
        return entry

    def test_given_a_tree_of_too_many_or_too_long_names_when_checked_then_it_is_too_large_in_little_memory(self):
        blob = store_object(self.repo, "blob", b"")
        deep = blob
        for _ in range(1900):
            deep = (store_tree(self.repo, {"d": deep}),)
        trees = {"200 entries over a folder 1,900 deep": self.shared(deep, 200),
                 "4,000,000 short names": self.shared(blob, 200, 200, 100)}
        for name, tree in trees.items():
            with self.subTest(tree=name):
                self.change_beside({"s": tree})
                self.assertEqual(self.limited("evaluate", str(self.repo)), "too-large")

    def test_given_a_tree_of_300000_ordinary_paths_when_checked_then_the_limit_does_not_stop_it(self):
        blob = store_object(self.repo, "blob", b"")
        pages = store_tree(self.repo, {f"page-{number:04}-of-this-section.md": blob for number in range(1000)})
        self.change_beside({f"section-{number:03}": (pages,) for number in range(300)})
        self.assertEqual(self.limited("evaluate", str(self.repo)), "ready")

    def test_given_the_changed_names_when_they_pass_a_limit_then_they_are_too_large_in_little_memory(self):
        """Each distinct name counts once."""
        for names, expected in (("deep", "too-large"), (self.NAMES, self.NAMES), (self.NAMES + 1, "too-large")):
            with self.subTest(names=names):
                self.assertEqual(self.limited("candidates", str(names)), expected)

    def add_docs(self, content, count):
        """Make a fix that adds this many files with the content."""
        blob = store_object(self.repo, "blob", content)
        base = self.commit(store_tree(self.repo, {"kept.txt": store_object(self.repo, "blob", PLAIN)}), [])
        docs = store_tree(self.repo, {f"{number:02}.md": blob for number in range(count)})
        head = self.commit(store_tree(self.repo, {"docs": (docs,)}), [base])
        git(self.repo, "update-ref", "refs/remotes/origin/main", base)
        git(self.repo, "update-ref", "refs/heads/main", head)

    def test_given_a_file_of_2000000_blank_lines_at_15_paths_when_checked_then_it_takes_under_a_gibibyte(self):
        """R4-A80: the scan keeps nothing for each line of a patch (K21)."""
        self.add_docs(b"\n" * 2000000, 15)
        self.assertIsNotNone(self.limited("evaluate", str(self.repo), memory=1024))

    def test_given_63_megabytes_of_one_match_when_checked_then_it_takes_under_a_gibibyte(self):
        """R4-A80: the scan builds no list of all matches (K21)."""
        for name, word in {"ticket key": TICKET_KEY, "internal host": f"x.{DEV_DOMAIN}.com"}.items():
            with self.subTest(repeated=name):
                unit = f"{word} ".encode()
                self.add_docs(unit * (63000000 // len(unit)) + b"\n", 1)
                self.assertEqual(self.limited("evaluate", str(self.repo), memory=1024), "privacy")

    def path_of(self, size, character="a", ending=".json"):
        """A path of this many bytes, in folders of at most 200 bytes."""
        width = len(character.encode())
        left, parts = size - len(ending), []
        while left > 200:
            parts.append(character * (199 // width))
            left -= len(parts[-1].encode()) + 1
        name = character * (left // width)
        return "/".join([*parts, name + "b" * (left - len(name.encode())) + ending])

    def evaluate_change_of(self, path, before, after):
        """Check a fix that changes this path from one content to another. None is no file."""
        commits = []
        for content in (before, after):
            kept = {"kept.txt": store_object(self.repo, "blob", PLAIN)}
            commits.append(self.commit(self.root_tree(kept, path, content), commits))
        git(self.repo, "update-ref", "refs/remotes/origin/main", commits[0])
        git(self.repo, "update-ref", "refs/heads/main", commits[1])
        try:
            return load("checks").evaluate(self.repo, "auto-improve/sample", "HEAD")
        except (OSError, ValueError) as error:
            self.fail(f"the checks raised {type(error).__name__}")

    def root_tree(self, kept, path, content):
        """Return the id of a root tree with the kept files and, unless its content is None, this path."""
        if content is None:
            return store_tree(self.repo, kept)
        first, *rest = path.split("/")
        entry = store_object(self.repo, "blob", content)
        for name in reversed(rest):
            entry = (store_tree(self.repo, {name: entry}),)
        return store_tree(self.repo, {**kept, first: entry})

    CHANGES = {"added": (None, b"{}\n"), "edited": (b"{}\n", b"[]\n"), "deleted": (b"{}\n", None)}

    def test_given_a_changed_path_of_5_mib_when_checked_then_it_is_too_large(self):
        """R4-A91: such a path is one no command can be given."""
        path = "a" * (5 * 2**20 - 5) + ".json"
        for change, contents in self.CHANGES.items():
            with self.subTest(change=change):
                check = self.evaluate_change_of(path, *contents)
                self.assertEqual(check and check.status, "too-large")
                self.assertLessEqual(len(check.detail), 500)  # R4-A88, K29.

    def test_given_a_changed_path_at_the_limit_when_checked_then_only_a_longer_one_is_too_large(self):
        """The length counts bytes."""
        for character in ("a", "\u00e9"):
            for size in (self.LONGEST, self.LONGEST + 1):
                path = self.path_of(size, character)
                self.assertEqual(len(path.encode()), size)
                for change, contents in self.CHANGES.items():
                    with self.subTest(size=size, character=character, change=change):
                        check = self.evaluate_change_of(path, *contents)
                        self.assertIsNotNone(check, "the checks could not run")
                        self.assertEqual(check.status == "too-large", size > self.LONGEST, check.status)

    def test_given_a_reason_that_names_a_long_path_when_checked_then_500_characters_of_it_are_kept(self):
        """R4-A88, K29."""
        name = "a" * 4000
        cases = {"ci-config": (f".github/{name}", f".github/{name}"),
                 "protected-path": (f"loop/{name}", f"changes protected path loop/{name}"),
                 "outside-allowlist": (f"{name}.txt", waits(f"adds {name}.txt"))}
        for status, (path, reason) in cases.items():
            with self.subTest(status=status):
                check = self.evaluate_change_of(path, None, PLAIN)
                self.assertEqual((check.status, len(check.detail)), (status, 500))
                self.assertTrue(reason.startswith(check.detail[:400]), check.detail[:80])


class CheckRulesTests(unittest.TestCase):
    def test_given_a_check_made_under_earlier_rules_when_read_then_it_runs_again(self):
        """R4-A25 and R4-A88: a stored result counts only under the rules in force, 5 since N3."""
        state, head = load("state"), "a" * 40
        for rules, due in ((2, True), (3, True), (4, True), (5, False)):
            with self.subTest(rules=rules):
                check = {"sha": head, "status": "ready", "detail": None, "github_only": False, "rules": rules}
                item = {"state": "waiting", "change": {"branch": "auto-improve/x", "head": head, "check": check}}
                self.assertIs(state.check_is_due(item), due)
                self.assertEqual(state.current_check(item), None if due else check)

    def test_given_a_check_without_rules_when_made_then_it_gets_the_current_ones(self):
        checks, common = load("checks"), load("common")
        self.assertEqual(common.CHECK_RULES, 5)
        self.assertEqual(checks.Check("a" * 40, "ready", None, False).rules, common.CHECK_RULES)
        self.assertEqual(checks.Check._fields, ("sha", "status", "detail", "github_only", "rules"))


class ShipHelpTests(unittest.TestCase):
    def test_given_the_ship_help_when_read_then_it_says_only_allowed_kinds_merge_and_points_to_the_guide(self):
        # Given
        text = load("cli").SHIP_HELP
        section = text.partition("Changes you merge yourself:")[2].partition("Exit codes:")[0]
        words = " ".join(section.split()).lower()

        # Then
        self.assertRegex(words, r"\bonly\b")
        self.assertRegex(words, r"\bkinds?\b")
        self.assertIn("guide", words)
        self.assertNotIn("100644", words, "the guide's table is repeated")

    def sentences(self):
        """The help's sentences and list entries, in lowercase and each on one line."""
        text = " ".join(load("cli").SHIP_HELP.split()).lower()
        return re.split(r"(?<=[.:;])\s+", text)

    def assertSaidTogether(self, *patterns):
        """One sentence of the help matches every pattern."""
        self.assertTrue([sentence for sentence in self.sentences()
                         if all(re.search(pattern, sentence) for pattern in patterns)], patterns)

    def test_given_the_ship_help_when_read_then_it_says_what_is_blocked_before_a_push(self):
        """R4-A30, H8."""
        self.assertSaidTogether(r"\bci\b", r"\bgit\b", r"\bconfig")

    def test_given_the_ship_help_when_read_then_the_base_is_the_default_branch(self):
        """R4-A30, H6."""
        self.assertSaidTogether(r"\brebase", r"\bdefault branch\b")
        self.assertNotIn("rebase it onto origin/main", " ".join(self.sentences()))

    def test_given_the_ship_help_when_read_then_it_says_where_ship_stops_at_the_push(self):
        """R4-A30, H3: without a login, and on another host than GitHub."""
        self.assertSaidTogether(r"\bgh\b", r"\b(log ?in|logged in|sign(ed)? in)\b")
        self.assertSaidTogether(r"\bgithub\b", r"\bpush", r"\b(stops?|ends?|only|finish\w*|done)\b")

    def test_given_the_ship_help_when_read_then_a_missing_gh_is_no_reason_to_exit_2(self):
        """R4-A30, H1: ship works without `gh`."""
        code_2 = re.search(r"^  2  (.*?)^  3  ", load("cli").SHIP_HELP, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(code_2, "the help has no exit code 2")
        self.assertRegex(code_2.group(1), r"\bgit\b")
        self.assertNotRegex(code_2.group(1), r"\bgh\b")


if __name__ == "__main__":
    unittest.main()
