"""Acceptance tests for the kinds of change that `improve ship` may merge without a person (Release 1.1).

A fix merges by itself only when every changed file is of a kind in the allowed-kinds table of section 8.7 of
docs/design/improvement-loop-redesign.md and no older rule names it. Most cases run the loop's commands as subprocesses,
like tests/test_loop_hostile_input_acceptance.py. An ordinary repo can't ship before Release 4, so its cases call
`checks.allowlist_reason(checkout, base, head)`, as do those that show the allowed kinds need no older rule. O-n names a
decision in section 16.2 and R1-n a choice in section 14.
"""

import json
import os
from pathlib import Path
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from loop_sandbox import REAL_GIT, write_executable  # noqa: E402
from loop import checks, state as loop_state  # noqa: E402
# Imported as a module: a test class named here would run a second time.
import test_loop_hostile_input_acceptance as hostile  # noqa: E402
from test_loop_acceptance import (  # noqa: E402
    BRANCH, PLUGIN, calls_named, item_document, listed_rows,
)
from test_loop_items_acceptance import AGENT_CHANGE  # noqa: E402

ROOT_MANIFEST, NESTED_MANIFEST = hostile.ROOT_MANIFEST, hostile.NESTED_MANIFEST
OUTSIDE = "outside-allowlist"
OUTSIDE_TEXT = "changes files you merge yourself"
APP = "src/app.py"
NOT_BY_ITSELF = ", which doesn't merge by itself"

FRONTMATTER = b"---\nname: x\ndescription: Use it.\n---\n"
SKILL = FRONTMATTER + b"Read the guide.\n"
PLAIN = b"# Title\n\nRead the guide.\n"
NEW_DESCRIPTION = SKILL.replace(b"Use it.", b"Always use it.")
LATIN_1 = "Caf\u00e9.\n".encode("latin-1")
COMMAND = b"Today is !`date`.\n"
# Each case is an edit of one .md file: its bytes on the base and at the head.
SCRIPTS = {
    "on both sides": (b"#!/bin/sh\necho one\n", b"#!/bin/sh\necho two\n"),
    "on the head only": (PLAIN, b"#!/bin/sh\n" + PLAIN),
    "on the base only": (b"#!/bin/sh\n" + PLAIN, PLAIN),
    "that is not UTF-8 either": (PLAIN, b"#!/bin/sh\n" + LATIN_1),
}
UNREADABLE = {
    "Latin-1": (SKILL, SKILL + LATIN_1),
    "a NUL": (SKILL, SKILL + b"\0\n"),
    "UTF-16 with a byte order mark": (SKILL, b"\xff\xfe" + SKILL.decode().encode("utf-16-le")),
    "UTF-16 without a byte order mark": (SKILL, SKILL.decode().encode("utf-16-le")),
    "UTF-8 byte order mark": (SKILL, b"\xef\xbb\xbf" + SKILL),
    "blank line first": (SKILL, b"\n" + SKILL),
    "space first": (SKILL, b" " + SKILL),
    "space after the opening line": (SKILL, SKILL.replace(b"---\n", b"--- \n", 1)),
    "text after the opening hyphens": (SKILL, SKILL.replace(b"---\n", b"---yaml\n", 1)),
    "carriage return after the opening line": (SKILL, SKILL.replace(b"---\n", b"---\r\n", 1)),
    "frontmatter never closed": (SKILL, b"---\nname: x\nRead the guide.\n"),
    "keys below empty frontmatter": (b"---\n---\nRead.\n", b"---\n---\nallowed-tools: Bash\n---\nRead.\n"),
    "only the base in doubt": (b"-- a/plugin.json\nIntro.\n", b"# Notes\nIntro.\n"),
    "a new description too": (SKILL, NEW_DESCRIPTION + LATIN_1),
}
FRONTMATTERS = {
    "new description": (SKILL, NEW_DESCRIPTION),
    "allowed-tools added": (SKILL, SKILL.replace(b"name: x\n", b"name: x\nallowed-tools: Bash\n")),
    "hooks added": (SKILL, SKILL.replace(b"name: x\n", b"name: x\nhooks: {}\n")),
    "added": (PLAIN, FRONTMATTER + PLAIN),
    "removed": (FRONTMATTER + PLAIN, PLAIN),
    "one line end": (SKILL, SKILL.replace(b"name: x\n", b"name: x\r\n")),
    "a load-time command too": (SKILL, NEW_DESCRIPTION + COMMAND),
}
COMMANDS = {
    "inline": (SKILL, SKILL + COMMAND),
    "backtick fence": (SKILL, SKILL + b"```!\ndate\n```\n"),
    "tilde fence after a space": (SKILL, SKILL + b"~~~ !\ndate\n~~~\n"),
    "backtick fence after a no-break space": (SKILL, SKILL + "```\u00a0!\ndate\n```\n".encode()),
    "in a code span": (SKILL, SKILL + b"Write `` !`date` `` to run it.\n"),
    "already on the base": (SKILL + COMMAND, SKILL + COMMAND + b"More text.\n"),
    "in the unchanged frontmatter": (SKILL.replace(b"Use it.", b"Run !`date`."),
                                     SKILL.replace(b"Use it.", b"Run !`date`.") + b"More text.\n"),
}
# The whole detail of an .md file that fails a text condition, by its cases.
TEXT_CONDITIONS = {
    "script": (SCRIPTS, "changes the script {path}, which doesn't merge by itself"),
    "readable": (UNREADABLE, "changes {path} in a form the check can't read, which doesn't merge by itself"),
    "frontmatter": (FRONTMATTERS, "changes frontmatter in {path}, which doesn't merge by itself"),
    "command": (COMMANDS, "changes {path} with a command that runs on load, which doesn't merge by itself"),
}
ALLOWED_TEXTS = {
    "body below its frontmatter": (
        SKILL, SKILL + b"---\nallowed-tools: Bash\nDone!\n![a](a.png)\n"),
    "no frontmatter and a later rule": (PLAIN, PLAIN + b"More.\n---\nThe end.\n"),
    "a load-time command removed": (SKILL + COMMAND, SKILL),
}


def put(path, data, mode=0o644):
    """Return a change that writes these bytes at a path, as a file with this mode."""
    def make(clone):
        target = clone / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data.encode() if isinstance(data, str) else data)
        target.chmod(mode)
    return make


def all_of(*changes):
    def make(clone):
        for change in changes:
            change(clone)
    return make


def remove(path):
    return lambda clone: (clone / path).unlink()


def link(path, target):
    """Return a change that makes a path a link, in place of any file there."""
    def make(clone):
        place = clone / path
        place.parent.mkdir(parents=True, exist_ok=True)
        place.unlink(missing_ok=True)
        place.symlink_to(target)
    return make


def set_mode(mode, *paths):
    def make(clone):
        for path in paths:
            (clone / path).chmod(mode)
    return make


class AllowedKindsTestCase(hostile.ManualMergeTestCase):
    def reason_between(self, checkout, base, head):
        """What the allowed kinds alone say about a change. The older rules fail the test if they are asked."""
        older_rules = mock.patch.object(checks, "protected_reason", side_effect=AssertionError("an older rule ran"))
        with mock.patch.dict(os.environ, self.sandbox.env(), clear=True), older_rules:
            return checks.allowlist_reason(checkout, base, head)

    def reason_of(self, make, checkout=None):
        """What the allowed kinds alone say about whatever make(checkout) changes on top of origin main."""
        checkout = checkout or self.clone
        base = fixtures.ref_sha(self.sandbox, checkout, "refs/remotes/origin/main")
        fixtures.git(self.sandbox, checkout, "switch", "-q", "--detach", base)
        make(checkout)
        head = fixtures.commit_all(self.sandbox, checkout, "Improve the guidance")
        fixtures.git(self.sandbox, checkout, "switch", "-q", "main")
        return self.reason_between(checkout, base, head)

    def assertReasons(self, cases, checkout=None):
        """Each named case, a change and the reason expected for it, gets exactly that reason."""
        for name, (make, expected) in cases.items():
            with self.subTest(change=name):
                self.assertEqual(self.reason_of(make, checkout), expected)

    def skip_without_letter_case(self):
        (self.sandbox.root / "case-probe").touch()
        if (self.sandbox.root / "CASE-PROBE").exists():
            self.skipTest("the file system can't hold both spellings")

    def assertHeldBack(self, cases):
        """Each named case, a change and its detail, lists as outside the allowed kinds, and ship opens its pull
        request, says why and merges nothing."""
        branches = self.prepare_cases({name: make for name, (make, _detail) in cases.items()})
        before = self.origin_main(), self.pinned_sha()

        self.assertAllProtected(branches, reason=OUTSIDE, label="approval", github_only=False)
        details = {item["change"]["branch"]: item["detail"] for item in self.items().values()}
        self.assertEqual({name: details[branch] for name, branch in branches.items()},
                         {name: detail for name, (_make, detail) in cases.items()})
        result = self.improve("ship")

        self.assertSucceeded(result)
        pull_requests = {entry["head"]: entry for entry in self.sandbox.prs()}
        self.assertEqual(set(pull_requests), set(branches.values()))
        for name, (_make, detail) in cases.items():
            with self.subTest(shipped=name):
                pull_request = pull_requests[branches[name]]
                self.assertEqual(pull_request["state"], "OPEN")
                self.assertIn(f"awaiting manual merge: {pull_request['url']}; reason: {detail}; the change needs a "
                              "manual merge", result.stdout)
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [])
        self.assertEqual((self.origin_main(), self.pinned_sha()), before)

    def assertEachMerges(self, cases):
        """Each named change lists as ready, and one ship merges them all."""
        branches = self.prepare_cases(cases)
        listed = self.listed_by_branch()
        for name, branch in branches.items():
            with self.subTest(change=name):
                self.assertItem(listed[branch], state="waiting", reason="ready-to-ship", protected=False)
        result = self.improve("ship")
        self.assertSucceeded(result)
        self.assertEqual({entry["head"]: entry["state"] for entry in self.sandbox.prs()},
                         {branch: "MERGED" for branch in branches.values()}, result.stdout)

    def main_versions(self):
        return [json.loads(fixtures.origin_file(self.sandbox, PLUGIN, path))["version"]
                for path in (ROOT_MANIFEST, NESTED_MANIFEST)]


class AllowedKindTests(AllowedKindsTestCase):
    """O8 and O10: what merges by itself in a plugin repo."""

    def test_given_a_fix_of_each_allowed_kind_when_shipped_then_every_one_merges_with_ships_version_bump(self):
        # Given fixes that leave the version to ship.
        self.add_to_main({"skills/x/SKILL.md": SKILL.decode(), "guides/x.md": "Before.\n", "docs/x.md": "Before.\n"})
        cases = {
            "skill body": put("skills/x/SKILL.md", SKILL + b"Then write the test.\n"),
            "guide": put("guides/x.md", "After.\n"),
            "docs": put("docs/x.md", "After.\n"),
            "new test": put("tests/test_x.py", fixtures.PASSING_TEST),
            "new test below a directory": put("tests/sub/x_test.py", fixtures.PASSING_TEST),
        }

        # When / Then
        self.assertEachMerges(cases)
        self.assertEqual(self.main_versions(), ["1.2.8", "1.2.8"])

    def test_given_a_fix_that_only_bumps_both_manifests_when_shipped_then_it_merges(self):
        # Given
        self.prepared_branch(files=fixtures.manifests(PLUGIN, "1.2.4"))

        # When / Then
        self.assertMergesByItself()
        self.assertEqual(self.main_versions(), ["1.2.4", "1.2.4"])

    def test_given_executable_manifests_when_only_their_version_changes_then_the_fix_merges(self):
        # Given
        self.change_main(set_mode(0o755, ROOT_MANIFEST, NESTED_MANIFEST))
        self.prepared_branch(files=fixtures.manifests(PLUGIN, "1.2.4"))

        # When / Then
        self.assertMergesByItself()

    def test_given_text_that_only_resembles_a_held_back_form_when_shipped_then_every_fix_merges(self):
        """D11: hyphens, keys and exclamation marks below the frontmatter are ordinary text."""
        # Given
        paths = {name: f"skills/case-{number}/SKILL.md" for number, name in enumerate(ALLOWED_TEXTS)}
        paths["no frontmatter and a later rule"] = "docs/x.md"
        self.change_main(all_of(*(put(paths[name], base) for name, (base, _head) in ALLOWED_TEXTS.items())))

        # When / Then
        self.assertEachMerges({name: put(paths[name], head) for name, (_base, head) in ALLOWED_TEXTS.items()})

    def test_given_a_new_test_that_starts_like_a_script_when_checked_then_it_is_allowed(self):
        """O10: only an executable new test counts as a script."""
        self.assertIsNone(self.reason_of(put("tests/test_x.py", "#!/usr/bin/env python3\n" + fixtures.PASSING_TEST)))


class NearMissTests(AllowedKindsTestCase):
    """O8 and O10: a change close to an allowed kind waits, and says what doesn't merge by itself."""

    def test_given_an_edit_outside_the_allowed_paths_when_shipped_then_it_is_left_for_a_manual_merge(self):
        # Given files main holds already.
        edited = (APP, "README.md", "skills/x/run.sh", "plugins/x/skills/a.md", "docs/data.txt")
        self.add_to_main({path: "before\n" for path in edited})
        cases = {path: (put(path, "after\n"), f"changes {path}{NOT_BY_ITSELF}") for path in edited}
        cases["existing test"] = (put("tests/test_ok.py", fixtures.PASSING_TEST + "\n# Still passes.\n"),
                                  f"changes tests/test_ok.py{NOT_BY_ITSELF}")
        cases["manifest description"] = (
            hostile.add_files({ROOT_MANIFEST: hostile.manifest("1.2.4", description="Clearer"),
                               NESTED_MANIFEST: hostile.manifest("1.2.4")}),
            f"changes description in plugin.json{NOT_BY_ITSELF}")

        # When / Then
        self.assertHeldBack(cases)

    def test_given_a_new_moved_or_deleted_file_when_shipped_then_it_is_left_for_a_manual_merge(self):
        # Given
        added = ("docs/added.md", "skills/new/SKILL.md", "tests/helper.py", "tests/conftest.py", "checks/test_x.py")
        cases = {path: (put(path, "VALUE = 1\n"), f"adds {path}{NOT_BY_ITSELF}") for path in added}
        cases["renamed"] = (hostile.move("docs/notes.md", "docs/renamed.md"), f"deletes docs/notes.md{NOT_BY_ITSELF}")
        cases["deleted"] = (remove("docs/second.md"), f"deletes docs/second.md{NOT_BY_ITSELF}")

        # When / Then
        self.assertHeldBack(cases)

    def test_given_a_link_a_submodule_or_an_executable_file_when_shipped_then_it_is_left_for_a_manual_merge(self):
        # Given
        self.change_main(put("docs/y.md", "before\n", 0o755))
        cases = {
            "new link": (link("docs/link.md", "guide.md"), f"adds docs/link.md{NOT_BY_ITSELF}"),
            "file made a link": (link("docs/new.md", "guide.md"), f"changes the type of docs/new.md{NOT_BY_ITSELF}"),
            "submodule": (self.add_submodule("docs/module"), f"adds docs/module{NOT_BY_ITSELF}"),
            "file made executable": (set_mode(0o755, "docs/guide.md"),
                                     f"changes the mode of docs/guide.md{NOT_BY_ITSELF}"),
            "executable on both sides": (put("docs/y.md", "after\n", 0o755), f"changes docs/y.md{NOT_BY_ITSELF}"),
            "new test that is a link": (link("tests/test_x.py", "test_ok.py"), f"adds tests/test_x.py{NOT_BY_ITSELF}"),
            "new executable test": (put("tests/test_x.py", fixtures.PASSING_TEST, 0o755),
                                    f"adds tests/test_x.py{NOT_BY_ITSELF}"),
        }

        # When / Then
        self.assertHeldBack(cases)

    def test_given_an_allowed_path_in_another_letter_case_when_shipped_then_it_is_left_for_a_manual_merge(self):
        # Given a main with no other spelling of either path, so no letter-case twin (R1-64) holds them back.
        self.skip_without_letter_case()
        edited = ("Docs/x.md", "docs/y.MD")
        self.add_to_main({path: "before\n" for path in edited})
        cases = {path: (put(path, "after\n"), f"changes {path}{NOT_BY_ITSELF}") for path in edited}

        # When / Then
        self.assertHeldBack(cases)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the file system may refuse a name that isn't UTF-8")
    def test_given_an_allowed_path_that_is_not_text_when_listed_then_it_needs_a_manual_merge(self):
        # Given a name holding the byte ff, on a file main holds already.
        path = "docs/\udcff.md"
        self.change_main(put(path, "before\n"))
        self.prepare_change(put(path, "after\n"))

        # When / Then
        self.assertAllProtected({"byte ff": BRANCH}, reason=OUTSIDE)


class TextConditionTests(AllowedKindsTestCase):
    """D11 and O12: an .md file whose edit may add a hook, a script or a permission waits."""

    def assertConditionHoldsBack(self, condition):
        """Ship each edit of the condition as an edit of a skill that main holds already."""
        texts, detail = TEXT_CONDITIONS[condition]
        paths = {name: f"skills/case-{number}/SKILL.md" for number, name in enumerate(texts)}
        self.change_main(all_of(*(put(paths[name], base) for name, (base, _head) in texts.items())))
        self.assertHeldBack({name: (put(paths[name], head), detail.format(path=paths[name]))
                             for name, (_base, head) in texts.items()})

    def test_given_a_skill_that_is_a_script_on_either_side_when_shipped_then_it_waits(self):
        self.assertConditionHoldsBack("script")

    def test_given_a_skill_in_a_form_the_check_cannot_read_when_shipped_then_it_waits(self):
        self.assertConditionHoldsBack("readable")

    def test_given_a_skill_whose_frontmatter_changes_when_shipped_then_it_waits(self):
        self.assertConditionHoldsBack("frontmatter")

    def test_given_a_skill_that_holds_a_load_time_command_when_shipped_then_it_waits(self):
        self.assertConditionHoldsBack("command")

    def test_given_the_same_edits_in_an_ordinary_repos_docs_when_checked_then_each_gives_the_same_reason(self):
        # Given one docs/ file for each edit.
        cases = {f"{condition}: {name}": (sides, detail) for condition, (texts, detail) in TEXT_CONDITIONS.items()
                 for name, sides in texts.items()}
        paths = {name: f"docs/case-{number}.md" for number, name in enumerate(cases)}
        checkout = fixtures.create_checkout(self.sandbox, "notes-app", {"README.md": "Notes.\n"})
        all_of(*(put(paths[name], base) for name, ((base, _head), _detail) in cases.items()))(checkout)
        fixtures.commit_all(self.sandbox, checkout, "Add the documents")
        fixtures.git(self.sandbox, checkout, "push", "-q", "origin", "main")

        # When / Then
        self.assertReasons({name: (put(paths[name], head), detail.format(path=paths[name]))
                            for name, ((_base, head), detail) in cases.items()}, checkout)


class RepoKindTests(AllowedKindsTestCase):
    """O8, O9 and O13: the base commit alone decides whether a repo is a plugin."""

    FILES = (APP, "guides/x.md", "CLAUDE.md", "AGENTS.md", ".claude/skills/x/SKILL.md", "skills/x/SKILL.md")

    def create_repo(self, name, *extra):
        """A checkout with the files an ordinary fix may touch, and whatever the extra changes add to its base."""
        checkout = fixtures.create_checkout(self.sandbox, name, {
            **{path: "before\n" for path in (*self.FILES, "docs/x.md")}, "tests/test_ok.py": fixtures.PASSING_TEST})
        if extra:
            all_of(*extra)(checkout)
            fixtures.commit_all(self.sandbox, checkout, "Add the manifests")
            fixtures.git(self.sandbox, checkout, "push", "-q", "origin", "main")
        return checkout

    def assertOrdinary(self, checkout):
        """Only its docs and new tests are allowed; its instruction files and its code are not."""
        self.assertReasons({
            "docs": (put("docs/x.md", "after\n"), None),
            "new test": (put("tests/test_x.py", fixtures.PASSING_TEST), None),
            **{path: (put(path, "after\n"), f"changes {path}{NOT_BY_ITSELF}") for path in self.FILES},
        }, checkout)

    def test_given_an_ordinary_repo_when_checked_then_only_docs_and_new_tests_are_allowed(self):
        self.assertOrdinary(self.create_repo("notes-app"))

    def test_given_a_skill_repo_when_checked_then_it_is_judged_as_an_ordinary_one(self):
        # Given
        checkout = self.create_repo("one-skill", put("SKILL.md", SKILL))

        # When / Then
        self.assertOrdinary(checkout)
        self.assertReasons({"skill": (put("SKILL.md", SKILL + b"More.\n"), f"changes SKILL.md{NOT_BY_ITSELF}")},
                           checkout)

    def test_given_an_ordinary_repo_when_a_fix_adds_a_manifest_then_it_stays_ordinary(self):
        # Given a guide, which git lists before plugin.json, and a skill, which it lists after.
        checkout = self.create_repo("notes-app")
        manifest = put(ROOT_MANIFEST, hostile.manifest("1.0.0"))

        # When / Then
        self.assertReasons({
            "guide": (all_of(manifest, put("guides/x.md", "after\n")), f"changes guides/x.md{NOT_BY_ITSELF}"),
            "skill": (all_of(manifest, put("skills/x/SKILL.md", "after\n")), f"adds plugin.json{NOT_BY_ITSELF}"),
        }, checkout)

    def test_given_a_base_whose_only_manifest_is_a_link_when_checked_then_the_repo_is_ordinary(self):
        # Given
        checkout = self.create_repo("linked-app", put("config/real.json", hostile.manifest("1.0.0")),
                                    link(ROOT_MANIFEST, "config/real.json"))

        # When / Then
        self.assertOrdinary(checkout)

    def test_given_a_base_with_only_the_nested_manifest_when_checked_then_the_repo_is_a_plugin(self):
        # Given
        checkout = self.create_repo("nested-app", put(NESTED_MANIFEST, hostile.manifest("1.0.0")))

        # When / Then
        self.assertReasons({path: (put(path, "after\n"), None) for path in ("skills/x/SKILL.md", "guides/x.md")},
                           checkout)


class VersionBumpTests(AllowedKindsTestCase):
    """O8: a manifest change is allowed only when nothing but the value of `version` differs."""

    @staticmethod
    def nested(text):
        return put(NESTED_MANIFEST, text)

    def test_given_only_the_version_or_the_layout_differs_when_checked_then_the_change_is_allowed(self):
        # Given
        reordered = json.dumps(dict(reversed(json.loads(hostile.manifest("1.2.4")).items())))

        # When / Then
        self.assertReasons({"one manifest": (self.nested(hostile.manifest("1.2.4")), None),
                            "keys in another order and no line breaks": (self.nested(reordered), None)})

    def test_given_another_difference_when_checked_then_the_reason_names_the_first_key_or_the_file(self):
        # Given
        unreadable = f"changes {NESTED_MANIFEST} in a form the check can't read{NOT_BY_ITSELF}"
        name_only = json.dumps({"name": PLUGIN, "version": "1.2.4"})
        cases = {
            "changed key": (self.nested(hostile.manifest("1.2.4", description="Clearer")),
                            f"changes description in {NESTED_MANIFEST}{NOT_BY_ITSELF}"),
            "removed key": (self.nested(name_only), f"changes description in {NESTED_MANIFEST}{NOT_BY_ITSELF}"),
            "first of two keys": (self.nested(hostile.manifest("1.2.4", description="Clearer", author="Me")),
                                  f"changes author in {NESTED_MANIFEST}{NOT_BY_ITSELF}"),
            "first of two manifests": (
                hostile.add_files({ROOT_MANIFEST: hostile.manifest("1.2.4", author="Me"),
                                   NESTED_MANIFEST: hostile.manifest("1.2.4", description="Clearer")}),
                f"changes description in {NESTED_MANIFEST}{NOT_BY_ITSELF}"),
            "cut short": (self.nested(hostile.manifest("1.2.4").rstrip().removesuffix("}")), unreadable),
            "not an object": (self.nested("[]\n"), unreadable),
            "a key twice": (self.nested('{"version": "1.2.3", "version": "1.2.4"}\n'), unreadable),
            "made executable": (set_mode(0o755, NESTED_MANIFEST),
                                f"changes the mode of {NESTED_MANIFEST}{NOT_BY_ITSELF}"),
            "deleted": (remove(NESTED_MANIFEST), f"deletes {NESTED_MANIFEST}{NOT_BY_ITSELF}"),
        }

        # When / Then
        self.assertReasons(cases)

    def test_given_a_base_manifest_that_does_not_parse_when_a_fix_repairs_it_then_it_waits(self):
        # Given
        self.add_to_main({NESTED_MANIFEST: "{broken\n"})

        # When / Then
        self.assertReasons({"repaired": (
            self.nested(hostile.manifest("1.2.4")),
            f"changes {NESTED_MANIFEST} in a form the check can't read{NOT_BY_ITSELF}")})


class FailedInputTests(AllowedKindsTestCase):
    """What the check can't read never merges: a failed git read leaves it unset, and any other odd input waits."""

    def assertStoppedWhileGitFails(self, words, *messages):
        """While git refuses commands with these words, the check stays unset and ship stops the fix; later it runs."""
        # Given
        self.prepared_branch()
        before = self.origin_main(), self.pinned_sha()
        flag = self.sandbox.root / "git-fails"
        fixtures.fail_git_while(self.sandbox, flag, words)
        flag.touch()

        # When
        listed = self.only_listed_item()
        stored = self.item(1)["change"]["check"]
        result = self.improve("ship")

        # Then
        self.assertItem(listed, state="waiting", reason="ready-to-ship", protected=None, github_only=None)
        self.assertIsNone(stored)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        for message in messages:
            self.assertIn(message, result.stdout + result.stderr)
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [])
        self.assertEqual((self.origin_main(), self.pinned_sha()), before)
        flag.unlink()
        self.assertItem(self.only_listed_item(), reason="ready-to-ship", protected=False)

    def test_given_the_listing_of_changed_files_fails_when_shipped_then_nothing_merges(self):
        self.assertStoppedWhileGitFails("--raw")

    def test_given_a_read_of_an_md_file_fails_when_shipped_then_nothing_merges(self):
        self.assertStoppedWhileGitFails("cat-file blob", f"could not read {fixtures.SKILL_PATH}")

    def test_given_a_listing_that_does_not_parse_when_listed_then_the_fix_waits(self):
        # Given a git whose listing of tree entries is something else.
        self.prepared_branch()
        write_executable(self.sandbox.bin / "git", f"""#!/bin/sh
case " $* " in
    *" --raw "*) echo "not a listing"; exit 0 ;;
esac
exec {REAL_GIT} "$@"
""")

        # When / Then
        self.assertAllProtected({"fix": BRANCH}, reason=OUTSIDE)
        self.assertEqual(self.item(1)["detail"], f"changes files the check can't list{NOT_BY_ITSELF}")

    def test_given_a_change_of_no_file_when_checked_then_it_waits(self):
        main = fixtures.ref_sha(self.sandbox, self.repo, "refs/remotes/origin/main")
        self.assertEqual(self.reason_between(self.repo, main, main), f"changes no file{NOT_BY_ITSELF}")


class OlderRulesOff(AllowedKindsTestCase):
    """Reruns a hostile-input test class and asks only the allowed kinds about each change it says must wait (O11)."""

    def assertAllProtected(self, branches, **_expected):
        for name, branch in branches.items():
            with self.subTest(change=name):
                head = fixtures.quarantine_sha(self.sandbox, PLUGIN, branch)
                base = fixtures.git(self.sandbox, self.repo, "merge-base", "refs/remotes/origin/main", head)
                reason = self.reason_between(self.repo, base, head)
                self.assertRegex(reason or "allowed", f"{re.escape(NOT_BY_ITSELF)}$")

    def assertLeftForManualMerge(self, *branches, **_expected):
        self.assertAllProtected(dict(zip(branches, branches)))

    def assertRefusedUntouched(self, branches, _before):
        self.assertLeftForManualMerge(*branches)


# A test set to None below holds no change that waits for a merge rule, so there is nothing to replay.


class LinkedManifestReplayTests(OlderRulesOff, hostile.LinkedManifestTests):
    pass


class ProtectedChangeReplayTests(OlderRulesOff, hostile.ProtectedChangeTests):
    test_given_extension_keys_named_outside_a_manifest_change_when_listed_then_no_manual_merge_is_needed = None
    test_given_a_version_bump_and_a_skill_edit_when_shipped_then_the_change_merges_by_itself = None


class WeakenedDenyRuleReplayTests(OlderRulesOff, hostile.WeakenedDenyRuleTests):
    pass


class StrictJsonReplayTests(OlderRulesOff, hostile.StrictJsonTests):
    test_given_json_white_space_around_the_manifests_when_shipped_then_the_change_merges_by_itself = None


class ManifestNameReplayTests(OlderRulesOff, hostile.ManifestNameTests):
    pass


class ProtectedNameReplayTests(OlderRulesOff, hostile.ProtectedNameTests):
    test_given_ci_files_written_another_way_when_shipped_then_none_is_pushed = None


class LostTestReplayTests(OlderRulesOff, hostile.LostTestTests):
    pass


class GitOptionReplayTests(OlderRulesOff, hostile.GitOptionTests):
    test_given_a_mailmap_that_hides_a_private_address_when_listed_then_the_fix_is_blocked = None


class LetterCaseTwinReplayTests(OlderRulesOff, hostile.LetterCaseTwinTests):
    test_given_directory_twins_on_main_when_a_file_below_one_is_edited_then_the_change_merges_by_itself = None
    test_given_twins_already_on_main_when_another_file_changes_then_the_change_merges_by_itself = None


class OlderRuleTests(AllowedKindsTestCase):
    """O11: changes of allowed kinds that only an older rule holds back, and which layer names a change of both."""

    SETUP_SKILL = "skills/improvement-loop-setup/SKILL.md"

    def setUp(self):
        super().setUp()
        self.skip_without_letter_case()
        self.add_to_main({
            NESTED_MANIFEST: hostile.manifest("1.2.3", name="independent-implementation",
                                              agents=["./skills/x/helper.md"]), self.SETUP_SKILL: "Before.\n",
            "skills/x/helper.md": "Before.\n", "docs/x.md": "Intro.\nAlways deny deletes.\n",
            "docs/a.md": "Before.\n", "docs/A.md": "Before.\n"})
        self.cases = {
            "deny line removed": put("docs/x.md", "Intro.\n"),
            "registered agent": put("skills/x/helper.md", "After.\n"),
            "letter-case twin": put("docs/a.md", "After.\n"),
            "setup skill": put(self.SETUP_SKILL, "After.\n"),
        }

    def test_given_an_allowed_edit_an_older_rule_names_when_shipped_then_it_is_left_for_a_manual_merge(self):
        # Given
        branches = self.prepare_cases(self.cases)

        # When
        github_only = {name: self.listed_by_branch()[branch]["github_only"] for name, branch in branches.items()}

        # Then
        self.assertEqual(github_only, {name: name == "setup skill" for name in self.cases})
        self.assertLeftForManualMerge(*branches.values())

    def test_given_an_allowed_edit_an_older_rule_names_when_the_older_rules_are_off_then_it_is_allowed(self):
        self.assertReasons({name: (make, None) for name, make in self.cases.items()})

    def test_given_a_change_both_layers_name_when_listed_then_the_older_rule_gives_the_reason(self):
        # Given
        self.prepared_branch(files={**AGENT_CHANGE, "a.py": "VALUE = 1\n"})

        # When / Then
        self.assertAllProtected({"both": BRANCH}, reason="protected-path")
        self.assertIn("agents/helper.md", self.item(1)["detail"])


class TransitionTests(unittest.TestCase):
    """R1-4: how a check moves an item's reason. The cells are those of 8.7's transition table."""

    CHECKS = {"ready": ("ready-to-ship", None), "protected-path": ("protected-path", "changes agents/x.md"),
              OUTSIDE: (OUTSIDE, f"changes {APP}{NOT_BY_ITSELF}")}

    def checked(self, status, state, reason):
        """The item left when a check with this status is applied to one in this state."""
        head = "5" * 40
        item = item_document(1, state, reason=reason, change={
            "branch": BRANCH, "head": head, "check": None, "shown": None, "tests": None, "gate": None})
        loop_state.apply_check(item, {"sha": head, "status": status, "detail": self.CHECKS[status][1],
                                      "github_only": False, "rules": 4}, published=False)
        return item["state"], item["reason"], item["detail"]

    def test_given_an_item_a_check_may_move_when_checked_then_it_waits_for_the_checks_reason(self):
        before = (("waiting", "ready-to-ship"), ("waiting", "protected-path"), ("waiting", OUTSIDE),
                  ("blocked", "privacy"), ("blocked", "ci-config"))
        for state, reason in before:
            for status, (expected, detail) in self.CHECKS.items():
                with self.subTest(before=reason, check=status):
                    self.assertEqual(self.checked(status, state, reason), ("waiting", expected, detail))

    def test_given_an_item_with_any_other_reason_when_checked_then_its_reason_stays(self):
        for state, reason in (("waiting", "pull-request-open"), ("waiting", "commit-changed"), ("approved", "held")):
            for status in self.CHECKS:
                with self.subTest(before=reason, check=status):
                    self.assertEqual(self.checked(status, state, reason), (state, reason, None))


class StaleResultTests(AllowedKindsTestCase):
    """A check made under other rules counts as absent, and ship never relies on a stored one."""

    DETAIL = f"changes {APP}{NOT_BY_ITSELF}"

    def setUp(self):
        super().setUp()
        self.add_to_main({APP: "VALUE = 1\n"})
        self.head = self.prepared_branch(files={APP: "VALUE = 2\n"})

    def store_ready_check(self, **fields):
        """Leave the state 0.3.0 left: the fix is ready, by a check at its current head without `rules`."""
        change = self.item(1)["change"]
        self.edit_item(1, reason="ready-to-ship", detail=None, change={
            **change, "check": {"sha": self.head, "status": "ready", "detail": None, "github_only": False, **fields}})

    def assertOnlyPullRequestIsOpen(self):
        self.assertEqual([(entry["head"], entry["state"]) for entry in self.sandbox.prs()], [(BRANCH, "OPEN")])
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [])

    def test_given_a_ready_check_of_other_rules_when_listed_then_the_fix_is_checked_again(self):
        self.status()
        for name, fields in {"no rules": {}, "earlier rules": {"rules": 3}, "later rules": {"rules": 6}}.items():
            with self.subTest(check=name):
                # Given
                self.store_ready_check(**fields)

                # When
                listed = self.only_listed_item()

                # Then
                self.assertItem(listed, state="waiting", reason=OUTSIDE, protected=True, github_only=False)
                self.assertItem(self.item(1), detail=self.DETAIL)
                self.assertItem(self.item(1)["change"]["check"], sha=self.head, status=OUTSIDE, detail=self.DETAIL,
                                rules=5)

    def test_given_a_stale_ready_check_when_the_new_one_cannot_run_then_protected_is_unknown(self):
        # Given the privacy scan's log fails.
        self.status()
        self.store_ready_check()
        flag = self.sandbox.root / "no-log"
        flag.touch()
        fixtures.fail_git_while(self.sandbox, flag, "log")

        # When / Then
        self.assertItem(self.only_listed_item(), protected=None, github_only=None)

    def test_given_a_stale_ready_check_when_shipped_then_the_pull_request_opens_and_nothing_merges(self):
        # Given
        self.status()
        self.store_ready_check()
        before = self.origin_main(), self.pinned_sha()

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertOnlyPullRequestIsOpen()
        self.assertIn(f"; reason: {self.DETAIL}", result.stdout)
        self.assertEqual((self.origin_main(), self.pinned_sha()), before)

    def test_given_an_open_pull_request_and_a_stale_check_when_shipped_then_it_stays_open_and_says_why(self):
        # Given
        self.status()
        self.sandbox.seed_pr(BRANCH, "OPEN", head_oid=fixtures.publish_branch(self.sandbox, self.repo, BRANCH))
        self.store_ready_check()

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertOnlyPullRequestIsOpen()
        self.assertIn(f"; reason: {self.DETAIL}", result.stdout)
        self.assertItem(self.only_listed_item(), state="waiting", reason="pull-request-open", protected=True)

    def test_given_a_pushed_fix_without_a_pull_request_when_shipped_then_its_pull_request_opens_unmerged(self):
        # Given the origin branch at the pushed_sha of its published.json entry.
        fixtures.publish_branch(self.sandbox, self.repo, BRANCH)
        before = self.origin_main(), self.pinned_sha()

        # When
        result = self.improve("ship")

        # Then
        self.assertSucceeded(result)
        self.assertOnlyPullRequestIsOpen()
        self.assertIn(f"; reason: {self.DETAIL}; the change needs a manual merge", result.stdout)
        self.assertEqual((self.origin_main(), self.pinned_sha()), before)


class OutputTests(AllowedKindsTestCase):
    def setUp(self):
        super().setUp()
        self.add_to_main({APP: "VALUE = 1\n"})

    def test_given_a_fix_outside_the_allowed_kinds_when_listed_and_shown_then_each_output_says_so(self):
        # Given
        self.prepared_branch(files={APP: "VALUE = 2\n"})

        # When
        listing, shown = self.improve(), self.show()

        # Then
        self.assertSucceeded(listing)
        self.assertEqual([row[:2] for row in listed_rows(listing.stdout).values()],
                         [["approval", f"waiting: {OUTSIDE_TEXT}"]])
        self.assertTrue(shown.startswith(f"#1 approval - waiting: {OUTSIDE_TEXT}\n"), shown)
        self.assertIn(f"check: {OUTSIDE} (changes {APP}{NOT_BY_ITSELF})\n", shown)
        (item,) = json.loads(self.state_file("status.json").read_text(encoding="utf-8"))["items"]
        self.assertItem(item, state="waiting", reason=OUTSIDE, protected=True, github_only=False)

    def test_given_a_loop_file_and_a_file_outside_the_allowed_kinds_when_listed_then_github_only_stays_set(self):
        # Given the repo that holds the loop (N3 of Release 5).
        self.add_to_main(fixtures.manifests("independent-implementation", "1.2.3"))
        self.prepared_branch(files={APP: "VALUE = 2\n", "loop/extra.py": "VALUE = 1\n"})

        # When / Then
        self.assertItem(self.only_listed_item(), reason="protected-path", protected=True, github_only=True)

    def test_given_a_fix_run_that_prepares_such_a_fix_when_it_ends_then_the_worker_stores_the_reason(self):
        # Given
        self.seed()

        # When
        self.prepare_fix(1, files={APP: "VALUE = 2\n"})

        # Then
        self.assertState(1, "waiting", OUTSIDE)


if __name__ == "__main__":
    unittest.main()
