"""Acceptance tests for build 2 of docs/design/improvement-loop-automation.md: the fix run follows the plugin's
implementation procedure, and its note's `evals` and `no_failing_test` are read, stored and shown.

The contract is "How the fix run makes the change", "What is stored with the change" and "Build 2" of that design, with
its decision 6 taken as yes: one test writer also does the acceptance author's work.
"""

import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "loop_acceptance_support"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_loop_acceptance import BRANCH, PLUGIN_ROOT, prompt_section, text_units  # noqa: E402
from test_loop_rebase_acceptance import REBASED, RebaseTestCase  # noqa: E402
from test_loop_units import load  # noqa: E402

REFERENCES = "skills/independent-implementation/references/"
PROCEDURE = REFERENCES + "implement-behavior.md"
PROCEDURE_FILES = (PROCEDURE, REFERENCES + "acceptance-testing.md", REFERENCES + "engineering-roles.md")
REVIEW_FILES = (REFERENCES + "review.md", "skills/code-review/SKILL.md")
NAMES = ["routing-case-zz", "handoff-case-zz"]
NO_TEST = "no failing test seen: the sandbox refuses the loopback socket"


def prompt_text():
    return (PLUGIN_ROOT / "loop" / "prompt.md").read_text(encoding="utf-8")


def flat(text):
    return " ".join(text.split())


def headings_of(path):
    return set(re.findall(r"(?m)^#+ (.+?)\s*$", (PLUGIN_ROOT / path).read_text(encoding="utf-8")))


def slug(heading):
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


class PromptCase(unittest.TestCase):
    def procedure_section(self):
        """Section 4, once it names the three procedure files that replace its own change steps."""
        section = prompt_section(4)
        missing = [path for path in PROCEDURE_FILES if path not in section]
        self.assertEqual(missing, [], "section 4 doesn't name these procedure files")
        return section

    def units(self):
        return [flat(unit) for unit in text_units(self.procedure_section())]

    def sentences(self):
        return [sentence for unit in self.units() for sentence in re.split(r"(?<=[.;])\s+", unit)]

    def assertUnit(self, *patterns, message):
        found = [unit for unit in self.units() if all(re.search(pattern, unit, re.I) for pattern in patterns)]
        self.assertTrue(found, message)
        return found


class ProcedurePromptTests(PromptCase):
    def test_given_the_prompt_when_read_then_section_4_names_the_three_procedure_files_under_plugin_root(self):
        self.procedure_section()
        naming = [unit for unit in self.units() if any(path in unit for path in PROCEDURE_FILES)]
        self.assertTrue([unit for unit in naming if "`plugin_root`" in unit],
                        "nothing says the procedure files are under plugin_root")
        for path in PROCEDURE_FILES:
            with self.subTest(file=path):
                self.assertTrue((PLUGIN_ROOT / path).is_file(), f"{path} does not exist")

    def test_given_the_headings_the_prompt_names_when_looked_up_then_each_is_in_a_file_it_points_to(self):
        section = self.procedure_section()
        self.assertIn("Implement one behavior", flat(section))
        self.assertIn("Implement one behavior", headings_of(PROCEDURE))
        headings = set().union(*(headings_of(path) for path in PROCEDURE_FILES + REVIEW_FILES))
        quoted = set(re.findall(r'["\u201c]([A-Z][^"\u201c\u201d\n]*)["\u201d]', section))
        self.assertLessEqual(quoted, headings, "section 4 quotes names that are headings of no file it points to")
        for path, anchor in re.findall(r"([\w./-]+\.md)#([\w-]+)", section):
            with self.subTest(link=f"{path}#{anchor}"):
                (file,) = [known for known in PROCEDURE_FILES + REVIEW_FILES if known.endswith(path.lstrip("./"))]
                self.assertIn(anchor, {slug(heading) for heading in headings_of(file)})

    def test_given_the_prompt_when_read_then_it_has_no_change_subagent_procedure_of_its_own(self):
        self.assertNotRegex(flat(prompt_text()), r"(?i)change subagent")
        section = flat(self.procedure_section())
        for role in ("test writer", "implementer", "fixer"):
            with self.subTest(role=role):
                self.assertIn(role, section)

    def test_given_a_writing_role_when_started_then_the_loops_rules_for_writers_still_apply(self):
        section = flat(self.procedure_section())
        rules = {
            "work only in the worktree": r"(?i)work only in the worktree",
            "don't commit": r"(?i)(don't|do not|never) commit",
            "no git config": r"(?i)(don't|do not|never|no)\b[^.]*`git config`",
            "no upstream": r"(?i)(don't|do not|never|no)\b[^.]*\bupstream\b",
            "never push": r"(?i)never push",
            "no GitHub write API": r"(?i)GitHub write API",
            "stop and report where a guide says to ask": r"(?i)\bask\b[^.]*\bstop and report\b",
        }
        for name, pattern in rules.items():
            with self.subTest(rule=name):
                self.assertRegex(section, pattern)
        self.assertUnit(r"every role that writes|each role that writes|every writing role|each writing role",
                        message="nothing says which roles get the writers' rules")

    def test_given_any_subagent_when_started_then_it_gets_the_refusal_rules_word_for_word(self):
        sentences = self.sentences()
        self.assertTrue([sentence for sentence in sentences
                         if re.search(r"(?i)\b(every|each) subagent\b", sentence)
                         and "word for word" in sentence and "refusals" in sentence],
                        "no sentence gives every subagent the rules about refusals word for word")
        self.assertTrue([sentence for sentence in sentences
                         if "reviewer" in sentence and "blocking finding" in sentence and "breaks them" in sentence],
                        "the reviewer isn't told that breaking the refusal rules is a blocking finding")

    def test_given_the_procedure_when_followed_then_the_coordinator_still_stages_diffs_and_checks_the_commit(self):
        section = flat(self.procedure_section())
        for needle in ("git -C <worktree> add -A", "git -C <worktree> diff --cached origin/main` yourself",
                       "git -C <worktree> clean -fd", "byte-for-byte", "git -C <worktree> status --porcelain"):
            with self.subTest(text=needle):
                self.assertIn(needle, section)

    def test_given_the_sandbox_when_the_procedure_runs_then_tests_stay_advisory_and_no_full_suite_between_reviews(self):
        section = flat(self.procedure_section())
        self.assertIn("Tests are advisory", section)
        self.assertRegex(section, r"(?i)(don't|do not|never) run the full suite between review")

    def test_given_the_lesson_when_handed_on_then_it_stands_in_place_of_the_transcript(self):
        self.assertRegex(flat(self.procedure_section()),
                         r"(?i)never give a (subagent|role)\b[^.]*\btranscript\b")

    def test_given_a_plugin_repo_when_the_procedure_runs_then_the_version_bump_is_the_implementers(self):
        self.procedure_section()
        self.assertUnit(r"\bimplementer\b", r"version bump", message="the version bump isn't given to the implementer")

    def test_given_no_acceptance_author_when_the_procedure_runs_then_the_test_writer_does_that_work_too(self):
        self.assertTrue([sentence for sentence in self.sentences()
                         if "test writer" in sentence and "acceptance author" in sentence],
                        "no sentence gives the acceptance author's work to the test writer")

    def test_given_a_guidance_change_when_the_procedure_runs_then_the_test_writer_writes_an_eval_case(self):
        self.procedure_section()
        self.assertUnit(r"guidance", r"test writer", r"eval case",
                        message="a guidance change doesn't get an eval case from the test writer")

    def test_given_the_rule_that_asks_for_an_eval_case_when_read_then_it_says_which_changes_get_one(self):
        (unit,) = self.assertUnit(r"test writer", r"eval case", message="nothing asks the test writer for an eval case")
        limits = {
            "a `.md` file": r"`\.md`",
            "that a plugin loads": r"\bplugin\b[^.;]*\bloads?\b|\bloads?\b[^.;]*\bplugin\b",
            "not in docs/": r"`docs/`",
            "not in tests/": r"`tests/`",
            "not in evals/": r"`evals/`",
            "not in a hidden folder": r"\bhidden (folder|director)",
            "other instruction files get no case": r"(?i)\bother\b(?:[^.]|\.(?!\s))*\b(no (new )?(eval )?case|gets? none|no eval)\b",
            "and the note says why": r"`no_failing_test`",
        }
        for name, pattern in limits.items():
            with self.subTest(limit=name):
                self.assertRegex(unit, pattern)

    def step(self, number):
        (unit,) = [unit for unit in self.units() if unit.startswith(f"{number}. ")]
        return unit

    def test_given_a_correction_when_steps_4_and_5_send_it_then_tests_go_to_their_author_and_the_rest_to_a_fixer(self):
        # implement-behavior.md: the test writer owns tests and expected results throughout the work.
        for number in (4, 5):
            with self.subTest(step=number):
                sentences = re.split(r"(?<=[.;])\s+", self.step(number))
                authored = [sentence for sentence in sentences if "test writer" in sentence
                            and re.search(r"(?i)\btests?\b", sentence.replace("test writer", ""))
                            and re.search(r"(?i)\beval case\b|\bcase\b", sentence)]
                self.assertTrue(authored, "no sentence sends a correction to a test or an eval case to the test writer")
                self.assertTrue([sentence for sentence in sentences if re.search(r"\bfixer\b", sentence)
                                 and re.search(r"(?i)\b(other|others|rest|else|otherwise)\b", sentence)],
                                "no sentence sends the other corrections to a fixer")

    def test_given_the_test_writer_has_returned_when_the_worktree_is_cleaned_then_its_new_test_is_staged_first(self):
        step = self.step(2)
        add, clean = "git -C <worktree> add -A", "git -C <worktree> clean -fd"
        self.assertIn(clean, step)
        self.assertIn(add, step, "step 2 cleans the worktree without staging the new test first")
        self.assertLess(step.index(add), step.index(clean))

    def test_given_the_writing_rules_when_headed_then_the_header_lists_no_roles(self):
        (header,) = [line for line in self.procedure_section().splitlines()
                     if line.startswith("Rules for every role that writes")]
        self.assertNotRegex(header, r"(?i)test writer|implementer|fixer|probe")

    def test_given_a_failing_saved_role_lookup_when_the_run_goes_on_then_the_prompt_says_how(self):
        self.procedure_section()
        self.assertUnit(r"get-agent-args", r"packaged", message="no rule for a failed get-agent-args lookup")

    def test_given_no_failing_test_can_run_when_noted_then_the_prompt_gives_the_exact_words(self):
        self.assertIn("`no failing test seen: <reason>`", flat(prompt_text()))

    def test_given_the_fix_note_when_described_then_it_has_evals_and_no_failing_test(self):
        (line,) = [line for line in prompt_section(5).splitlines() if line.startswith('{"item": ')]
        self.assertRegex(line, r'"evals": \[')
        self.assertIn('"no_failing_test": ', line)
        with self.subTest("the names come from the reviewers"):
            self.assertTrue([unit for unit in text_units(prompt_section(4) + "\n\n" + prompt_section(5))
                             if "`evals`" in unit and "reviewer" in unit])
        with self.subTest("`tests` no longer carries the names"):
            self.assertNotIn("evals not run:", prompt_text())


class FixNoteTests(unittest.TestCase):
    """`review.fix_note_from`. A missing or malformed `evals` is None, which differs from an empty list: build 3 says
    `no list of evals from the reviewers` for the first only."""

    def read(self, **fields):
        note = {"item": 1, "verdict": "changed", "branch": BRANCH, "reason": None, "tests": None, **fields}
        found = load("review").fix_note_from(note, 1)
        self.assertIsNotNone(found)
        for name in ("evals", "no_failing_test"):
            self.assertIn(name, found)
        return found

    def test_given_a_list_of_names_when_read_then_it_is_kept(self):
        self.assertEqual(self.read(evals=NAMES)["evals"], NAMES)

    def test_given_an_empty_list_when_read_then_it_stays_an_empty_list(self):
        self.assertEqual(self.read(evals=[])["evals"], [])

    def test_given_no_list_when_read_then_there_is_no_list(self):
        self.assertIsNone(self.read()["evals"])

    def test_given_another_type_when_read_then_there_is_no_list(self):
        for value in (None, "routing-case-zz", {"name": "routing-case-zz"}, 3, True):
            with self.subTest(value=value):
                self.assertIsNone(self.read(evals=value)["evals"])

    def test_given_entries_that_are_no_text_when_read_then_none_of_them_is_kept(self):
        found = self.read(evals=["routing-case-zz", 3, None, ["x"], {"a": 1}])["evals"]
        self.assertIn(found, (None, ["routing-case-zz"]))

    def test_given_a_reason_when_read_then_it_is_kept(self):
        self.assertEqual(self.read(no_failing_test=NO_TEST)["no_failing_test"], NO_TEST)

    def test_given_no_reason_or_another_type_when_read_then_it_is_none(self):
        self.assertIsNone(self.read()["no_failing_test"])
        for value in (None, "", "   ", ["why"], {"why": "x"}, 3, True):
            with self.subTest(value=value):
                self.assertIsNone(self.read(no_failing_test=value)["no_failing_test"])


class StoredAndShownTests(RebaseTestCase):
    def fix_noting(self, *instruction, branch=BRANCH, files=None, **noted):
        """Run `improve fix 1` with an agent whose note also holds `noted`, and see that the fix is kept."""
        note = {"item": 1, "verdict": "changed", "branch": branch, "reason": None, "tests": "passed", **noted}
        options = {"files": files} if files else {}
        result = self.fix(*instruction, branch=branch, env={"STUB_CLAUDE_NOTE": json.dumps({"fix:1": [note]})},
                          **options)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def change(self):
        return self.item(1)["change"]

    def shown(self):
        return "\n".join(self.show())

    def assertShownBoth(self):
        output = self.shown()
        for text in (*NAMES, NO_TEST):
            self.assertIn(text, output)

    def test_given_a_note_with_both_when_the_fix_is_kept_then_the_change_stores_them_and_show_prints_them(self):
        self.seed_brief()
        self.fix_noting(evals=NAMES, no_failing_test=NO_TEST)

        self.assertEqual((self.change().get("evals"), self.change().get("no_failing_test")), (NAMES, NO_TEST))
        self.assertShownBoth()

    def test_given_an_empty_list_or_none_when_the_fix_is_kept_then_the_change_tells_them_apart(self):
        self.seed_brief()
        self.fix_noting(evals=[])
        self.assertIn("evals", self.change())
        self.assertEqual((self.change()["evals"], self.change().get("no_failing_test")), ([], None))

    def test_given_values_of_another_type_when_the_fix_is_kept_then_none_is_stored_and_show_works(self):
        self.seed_brief()
        self.fix_noting(evals="routing-case-zz", no_failing_test=["why-zz"])

        self.assertIn("evals", self.change())
        self.assertIn("no_failing_test", self.change())
        self.assertEqual((self.change()["evals"], self.change()["no_failing_test"]), (None, None))
        output = self.shown()
        self.assertNotIn("routing-case-zz", output)
        self.assertNotIn("why-zz", output)

    def test_given_control_characters_in_either_when_shown_then_none_reaches_the_terminal(self):
        self.seed_brief()
        self.fix_noting(evals=["routing-case-zz\x1b[2J"], no_failing_test=NO_TEST + "\x1b]0;x\x07")

        output = self.shown()

        self.assertIn("routing-case-zz", output)
        self.assertIn(NO_TEST, output)
        self.assertNotIn("\x1b", output)
        self.assertNotIn("\x07", output)

    def test_given_a_clean_rebase_when_shown_then_both_are_still_there(self):
        self.seed_brief()
        self.fix_noting(evals=NAMES, no_failing_test=NO_TEST)
        self.assertShownBoth()
        old = self.quarantine()
        self.move_main()
        runs = len(self.sandbox.claude_runs())

        result = self.improve("fix", "1", "--rebase", **self.agent())

        self.assertSaid(result, REBASED, 0)
        self.assertNotEqual(self.quarantine(), old)
        self.assertEqual(len(self.sandbox.claude_runs()), runs)
        self.assertEqual((self.change().get("evals"), self.change().get("no_failing_test")), (NAMES, NO_TEST))
        self.assertShownBoth()

    def test_given_a_new_fix_whose_note_has_neither_when_shown_then_the_earlier_ones_are_gone(self):
        self.seed_brief()
        self.fix_noting(evals=NAMES, no_failing_test=NO_TEST)
        self.assertShownBoth()

        self.fix_noting("Redo this fix.", branch=BRANCH + "1", files={"docs/guide.md": "# Widget\n\nRedone.\n"})

        self.assertEqual(self.change()["branch"], BRANCH + "1")
        self.assertEqual((self.change().get("evals"), self.change().get("no_failing_test")), (None, None))
        output = self.shown()
        for text in (*NAMES, NO_TEST):
            self.assertNotIn(text, output)


if __name__ == "__main__":
    unittest.main()
