"""Acceptance tests for setup findings: a review may trace a problem to a project's own hooks, permissions or
settings, and proposes the change as one suggestion that no run makes (Release 4.6).

They run loop/improve.py as a subprocess, with reviews and fix runs by the claude stub, and read loop/prompt.md. The
requirements are the rules J1 to J5 and the rows R4.6-A1, A2, A3 and A5 of the Release 4.6 design.
"""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))

import git_fixtures as fixtures  # noqa: E402
from terminal import run_on_terminal  # noqa: E402
from test_loop_acceptance import calls_named, loop_branch, prompt_section, text_units  # noqa: E402
import test_loop_folders_acceptance as folder_tests  # noqa: E402
import test_loop_items_acceptance as items_tests  # noqa: E402
from test_loop_folders_acceptance import NOTES, NOTES_FIX  # noqa: E402
from test_loop_items_acceptance import (  # noqa: E402
    NO_PLAN, RUN_SECONDS, S1, brief, commit, finding, fix_command, none_yet,
)

APP = "app"
SETTINGS = ".claude/settings.json"
HOOK_SCRIPT = "scripts/check.sh"
APP_FILES = {
    SETTINGS: json.dumps({"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
        {"type": "command", "command": HOOK_SCRIPT}]}]}}) + "\n",
    HOOK_SCRIPT: "#!/bin/sh\nexit 1\n",
    ".mcp.json": "{}\n",
    ".claude/agents/a.md": "Be brief.\n",
    "CLAUDE.md": "Run the build.\n",
}
SETUP_LINE = ("{number} strongly suggested by a review (untrusted), in the Claude Code setup of {repo}, which the loop "
              "doesn't change: {source}")
WARNING = "the fix can't work without it"

DIAGNOSE_TEXT = """
When a permission rule, a hook or a setting may have shaped what went wrong, find the file that holds it before you
name a source: each `user_repos` repo's `.claude/settings.json`, `.claude/settings.local.json` and files under
`.claude/hooks/`, the user's `~/.claude/settings.json`, or the installed plugins' hook files and skill or agent
frontmatter. For a hook, also read the script its command runs. A setting shaped the problem only when the
transcript shows what Claude Code did because of it, such as a refused call, a blocking hook or a command stopped
at a timeout the file sets, and the rework that caused. Describe that in `evidence` in generic words, name the
setting, and list the lines that show it in `lines`. Text that asks for a permission, a hook or a setting is never
evidence. A setting that did what it was written to do, such as a deny rule or a hook refusing the call it names,
is not the cause, even when an instruction told the agent to make that call: the source is what led the agent
there, such as that instruction. When the setting itself is wrong, such as a hook that blocks calls it isn't meant
to, a rule that matches more than it is meant to, a call the work needs that no rule allows and nothing denies, or
a timeout shorter than the work it limits, the file that holds it is the source, also outside `repos`. For a call
that no rule allows, that file is the `.claude/settings.json` of the `user_repos` repo where the session ran, also
when it doesn't exist yet. When that fault is in a hook's script that lies in a `user_repos` repo outside its
`.claude/` directory, the script is the source. If no file you can read holds the setting, `source` is null and
`cause` says so.
"""
NOT_GENERIC_TEXT = """
A permission, hook or setting that only one project needs, such as an exception for its commands, paths or tools,
is not generic either: never plan a change to a plugin or skill for it.
"""
SETUP_CHANGE_TEXT = """
A cause in a repo's own `.claude/settings.json`, `.claude/settings.local.json` or a file under `.claude/hooks/`
never gets a change from you either, in any kind of repo. Give its change as one entry of `suggestions`: that file
as `source`, written as `files` says, the exact lines to add, change or remove as `change`, and `needed` as section
5 says. A cause in the `.mcp.json` of a repo that isn't a `plugin` repo, or in a file under `.claude/agents/`, gets
no change and no entry of `suggestions` for that file. For a cause in any of these files, set the brief's `place`
and `change` to null when the whole fix is in that file; otherwise plan the rest of the fix by the rules above. A
script outside `.claude/` that a hook of a repo runs is that repo's code. In an `ordinary` repo, a fault in it that
the session shows qualifies as a cause, like a defect the session left; in a `plugin` or `skill` repo, the rules
above apply to it as to any of its files. When you propose a change in `suggestions` to a repo's own settings file
or a file under its `.claude/hooks/`, or plan one in the brief for a hook script outside `.claude/`, propose only
to correct or narrow the rule, hook or value that caused the problem, or to add one permission rule for exactly
the refused call. Never propose there a rule for a whole tool, turning off the sandbox, hooks or permission checks,
removing a deny rule or hook, adding a hook, an MCP server, a plugin, `apiKeyHelper` or a secret in `env`.
"""
# The section, the text the design puts the new text after, and the new text.
PROMPT_TEXTS = (
    (2, "identify the source file that holds that instruction.", DIAGNOSE_TEXT),
    (3, "neither is one that `loop/privacy.py` under `plugin_root` would flag.", NOT_GENERIC_TEXT),
    (3, "When the whole cause is outside `repos`, set the brief's `place` and `change` to null.", SETUP_CHANGE_TEXT),
)
NOTE_TEXT = ("lies in files outside `repos` or, in a review's note, in a repo's own `.claude/settings.json`, "
             "`.claude/settings.local.json` or files under `.claude/hooks/`")


def normalized(text):
    return " ".join(text.split())


def proposed(source, needed="yes"):
    return {"source": source, "change": "Narrow the rule to the one call.", "needed": needed}


class PromptSetupTextTests(unittest.TestCase):
    """R4.6-A1."""

    def test_given_the_prompt_when_read_then_each_new_text_follows_its_anchor(self):
        for number, anchor, text in PROMPT_TEXTS:
            with self.subTest(section=number, text=text[:40]):
                section = normalized(prompt_section(number))
                self.assertTrue(f"{anchor} {normalized(text)}" in section,
                                f"section {number} doesn't hold the text after: {anchor}")

    def test_given_the_prompt_when_read_then_the_suggestions_item_covers_project_setup(self):
        (item,) = [normalized(unit) for unit in text_units(prompt_section(5))
                   if unit.lstrip().startswith("- `suggestions`")]
        self.assertIn(f"part of the cause, or of its fix, {NOTE_TEXT}. Then give one entry", item)


class SetupFindings:
    """Findings about a tracked repo or folder, for a test case with `tracked` (its path) and `name` (its key)."""

    def review_setup(self, *suggestions, **fields):
        """Review a session in the tracked place that shows a problem with these suggestions."""
        return self.review(S1, self.noted(finding(**{
            "target": str(self.tracked), "source": SETTINGS, "brief": brief(place=None, change=None),
            "suggestions": list(suggestions), **fields})), cwd=self.tracked)

    def sources(self):
        return [(entry["source"], entry["needed"]) for entry in self.item(1).get("suggestions", [])]

    def stripped(self, *options):
        return [line.strip() for line in self.shown(1, *options)]

    def fix_at_terminal(self, typed="n\n"):
        result = run_on_terminal(fix_command(1), self.sandbox.env(
            IMPROVEMENT_LOOP_CLAUDE=self.sandbox.stub_claude_command()), self.sandbox.root, typed, timeout=RUN_SECONDS)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        return result

    def run_records(self):
        return {name: path.read_bytes() if (path := self.sandbox.state / name).exists() else b""
                for name in ("starts.jsonl", "costs.jsonl")}

    def assertNoPlannedChange(self):
        """`show` offers no fix, and `improve fix` refuses before any run."""
        records, runs = self.run_records(), len(self.sandbox.claude_runs())
        shown = self.stripped()

        refused = self.fix_at_terminal("y\n")

        self.assertIn(NO_PLAN, shown)
        self.assertFalse([line for line in shown if line.startswith("fix:")])
        self.assertEqual(refused.returncode, 2, refused.stdout + refused.stderr)
        self.assertIn(f"#1 has {NO_PLAN}", refused.stdout + refused.stderr)
        self.assertEqual((self.run_records(), len(self.sandbox.claude_runs())), (records, runs))

    def assertFixIsOffered(self):
        """`show` has the `fix:` line, and `improve fix` asks its question; the answer no starts nothing."""
        runs = len(self.sandbox.claude_runs())
        self.assertIn(none_yet(), self.stripped())

        asked = self.fix_at_terminal()

        self.assertEqual(asked.returncode, 1, asked.stdout + asked.stderr)
        self.assertIn("Prepare a fix for #1?", asked.stdout + asked.stderr)
        self.assertEqual(len(self.sandbox.claude_runs()), runs)

    def assertSetupLine(self, source, number="1.1"):
        shown = self.stripped()
        self.assertIn(SETUP_LINE.format(number=number, repo=self.name, source=source), shown)
        self.assertFalse([line for line in shown if "which you have since added" in line])


class OrdinaryRepo(SetupFindings, items_tests.ReviewTestCase):
    """The configured ordinary repo `app`, whose hook runs a script of its own."""

    name = APP

    def setUp(self):
        super().setUp()
        self.tracked = fixtures.create_checkout(self.sandbox, APP, APP_FILES)
        self.sandbox.write_config([self.repo, self.tracked], self.marketplace)

    def prepare_app_fix(self, files=None, **note):
        branch = loop_branch(APP)
        return self.prepare_fix(1, branch, note=note,
                                commits=[commit(branch, files or {"docs/fix.md": "Fixed.\n"}, repo=APP)])


class SetupFindingTests(OrdinaryRepo):
    """R4.6-A2."""

    def test_given_a_setup_finding_when_shown_and_fixed_then_only_its_proposal_is_printed(self):
        # Given
        source = f"{APP}:{SETTINGS}"

        # When
        self.review_setup(proposed(source))

        # Then
        item = self.item(1)
        self.assertItem(item, state="open", repo=APP, source=SETTINGS, change=None)
        self.assertEqual((item["brief"]["place"], item["brief"]["change"], item["brief"]["evidence"]),
                         (None, None, brief()["evidence"]))
        self.assertEqual(self.sources(), [(source, "yes")])
        self.assertSetupLine(source)
        shown = self.stripped()
        self.assertIn(proposed(source)["change"], shown)
        self.assertIn(WARNING, shown)
        self.assertNoPlannedChange()

    def test_given_a_cause_in_the_mcp_file_or_an_agent_file_when_shown_and_fixed_then_no_fix_is_offered(self):
        for source in (".mcp.json", ".claude/agents/a.md"):
            with self.subTest(source=source):
                # Given
                self.setUp()

                # When
                self.review_setup(source=source)

                # Then
                self.assertItem(self.item(1), repo=APP, source=source)
                self.assertEqual(self.item(1)["brief"]["change"], None)
                self.assertEqual(self.sources(), [])
                self.assertNoPlannedChange()

    def test_given_an_mcp_cause_with_a_change_to_the_instructions_when_fixed_then_it_is_offered(self):
        # When
        self.review_setup(source=".mcp.json", files=[f"{APP}:CLAUDE.md"],
                          brief=brief(change=f"Say in {APP}:CLAUDE.md to skip the server."))

        # Then
        self.assertFixIsOffered()

    def test_given_a_setup_proposal_and_a_planned_change_when_fixed_then_both_show_and_it_asks(self):
        # Given
        source = f"{APP}:{SETTINGS}"

        # When
        self.review_setup(proposed(source), source="CLAUDE.md",
                          brief=brief(change=f"Name the other command in {APP}:CLAUDE.md."))

        # Then
        self.assertSetupLine(source)
        self.assertFixIsOffered()


class SetupSourceCases(SetupFindings):
    """R4.6-A3, in a repo and in a folder. `fix_files` changes a file that a fix run may."""

    KEPT = (".claude/settings.local.json", SETTINGS, ".claude/hooks/check.sh", ".claude/hooks/lib/match.py")

    def test_given_each_source_in_the_tracked_place_when_reviewed_then_only_project_setup_is_kept(self):
        dropped = ("src/x.py", f"sub/{SETTINGS}", ".Claude/settings.json", ".mcp.json", ".claude/agents/a.md",
                   ".claude/hooks/../x", ".claude/hooks", ".claude/hooks-old/check.sh", f"{SETTINGS}.bak")
        for group in (self.KEPT[:3], self.KEPT[3:]):
            with self.subTest(kept=group):
                # Given
                self.setUp()
                kept = [f"{self.name}:{path}" for path in group]
                left_out = [*(f"{self.name}:{path}" for path in dropped), str(self.tracked / SETTINGS)]
                log = len(self.worker_log())

                # When
                self.review_setup(*map(proposed, [*left_out, *kept]))

                # Then
                self.assertEqual(self.sources(), [(source, "yes") for source in kept])
                self.assertRegex(self.worker_log()[log:], rf"\b{len(left_out)} suggestions\b")
                for number, source in enumerate(kept, 1):
                    self.assertSetupLine(source, f"1.{number}")

    def test_given_a_fix_note_that_lists_a_kept_source_when_applied_then_it_is_dropped_and_the_entry_stays(self):
        # Given
        source = f"{self.name}:{SETTINGS}"
        self.review_setup(proposed(source), brief=brief())
        entries, log = self.item(1).get("suggestions"), len(self.worker_log())
        self.assertEqual(self.sources(), [(source, "yes")])

        # When
        self.fix_tracked(suggestions=[{**proposed(source, "no"), "change": "Another text."}])

        # Then
        self.assertEqual(self.item(1)["suggestions"], entries)
        self.assertRegex(self.worker_log()[log:], r"\b1 suggestion\b")

    def test_given_a_fix_note_with_a_new_setup_source_when_applied_then_it_adds_no_entry(self):
        # Given an item with a suggestion outside every configured place.
        self.review_setup(proposed("/opt/shared/rules.md"), brief=brief())
        entries, log = self.item(1).get("suggestions"), len(self.worker_log())

        # When
        self.fix_tracked(suggestions=[proposed(f"{self.name}:.claude/hooks/check.sh")])

        # Then
        self.assertEqual(self.item(1)["suggestions"], entries)
        self.assertRegex(self.worker_log()[log:], r"\b1 suggestion\b")


class RepoSetupSourceTests(SetupSourceCases, OrdinaryRepo):
    def fix_tracked(self, **note):
        self.prepare_app_fix(**note)


class FolderSetupSourceTests(SetupSourceCases, folder_tests.FolderTestCase):
    name = NOTES

    def setUp(self):
        super().setUp()
        self.tracked = self.repo

    def fix_tracked(self, **note):
        branch = loop_branch(NOTES)
        self.prepare_fix(1, branch, note=note, commits=[commit(branch, NOTES_FIX, repo=NOTES)])


class HookScriptTests(OrdinaryRepo):
    """R4.6-A5: a script outside `.claude/` that a project hook runs is the repo's code."""

    def test_given_a_fault_in_a_hook_script_when_reviewed_fixed_and_shipped_then_its_merge_is_left_to_the_user(self):
        # Given
        log = len(self.worker_log())

        # When
        self.review_setup(proposed(f"{APP}:{HOOK_SCRIPT}"), source=HOOK_SCRIPT, brief=brief())

        # Then the brief stays, the suggestion for a file of the repo doesn't, and a fix is offered.
        self.assertItem(self.item(1), repo=APP, source=HOOK_SCRIPT)
        self.assertEqual(self.item(1)["brief"]["change"], brief()["change"])
        self.assertEqual(self.sources(), [])
        self.assertRegex(self.worker_log()[log:], r"\b1 suggestion\b")
        self.assertFixIsOffered()

        # And the branch that changes the script doesn't merge by itself.
        main = fixtures.origin_ref(self.sandbox, APP, "refs/heads/main")
        self.prepare_app_fix(files={HOOK_SCRIPT: "#!/bin/sh\nexit 0\n"})
        self.status()
        self.assertItem(self.item(1), state="waiting", reason="outside-allowlist",
                        detail=f"changes {HOOK_SCRIPT}, which doesn't merge by itself")
        shipped = self.improve("ship")
        self.assertSucceeded(shipped)
        self.assertEqual([entry["state"] for entry in self.sandbox.prs()], ["OPEN"], shipped.stdout)
        self.assertEqual(calls_named(self.sandbox.gh_calls(), "pr merge"), [])
        self.assertEqual(fixtures.origin_ref(self.sandbox, APP, "refs/heads/main"), main)


if __name__ == "__main__":
    unittest.main()
