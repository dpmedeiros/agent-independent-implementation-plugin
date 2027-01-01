"""The improvement loop never tells an agent to get past a refusal by Claude Code."""

import re
import unittest
from pathlib import Path


PROMPT = Path(__file__).resolve().parents[1] / "loop" / "prompt.md"
RULES = {
    "another route": (
        "Never propose or write, in a brief, a suggestion or a change to any file, another tool, command or route "
        "for an agent to do what Claude Code refused, unless the refusal itself, or the user in their own words, "
        "names that route."),
    "loosening the refusal": (
        "Never propose or write an addition, a loosening or a removal in a permission rule, hook or setting that "
        "would let a refused call through, unless no rule or hook was written to block that call."),
    "saying what was refused": (
        "When Claude Code refused something that bears on a problem, say in `evidence`, in generic words, what it "
        "refused and any route the refusal or the user named, and say the same in the lesson."),
}
HANDOFF = ("Give each change subagent and each reviewer subagent, word for word, section 3's rules about refusals, "
           "and tell the reviewer that a change which breaks them is a blocking finding.")
LESSON = ("When Claude Code refused something that bears on the problem, the lesson also says what it refused and "
          "any route the refusal or the user named.")
SUPERSEDED = ("unless the refusal itself names that route.",
              "section 3's rule about another route past a refusal")


def holds_sentence(text, expected):
    """Whether one paragraph or list item holds the expected whole sentence, however its lines wrap."""
    sentence = re.compile(r"(?:\A(?:- |\d+\. )?|(?<=[.!?] ))" + re.escape(expected) + r"(?= |\Z)")
    units = re.split(r"\n\s*\n|\n(?=\s*(?:- |\d+\. ))", text)
    return any(sentence.search(" ".join(unit.split())) for unit in units)


def section(text, number):
    """Return one numbered `## <number>. ...` section of the prompt, or fail when it is gone."""
    found = re.search(rf"(?ms)^## {number}\. .*?(?=^## |\Z)", text)
    if not found:
        raise AssertionError(f"the prompt has no section {number}")
    return found.group(0)


def orchestrator_steps(text):
    """Return section 4 without the instruction list that the orchestrating agent hands to change subagents."""
    steps = section(text, 4)
    listed = re.search(r"(?ms)^Instructions for each change subagent.*?(?=\n\s*\n(?!\s*- )|\Z)", steps)
    if not listed:
        raise AssertionError("section 4 has no instruction list for change subagents")
    return steps[:listed.start()] + steps[listed.end():]


class PromptRefusalRuleTests(unittest.TestCase):
    def setUp(self):
        self.text = PROMPT.read_text(encoding="utf-8")

    def test_given_review_and_fix_runs_when_each_follows_section_3_then_it_holds_each_refusal_rule(self):
        rules_section = section(self.text, 3)
        for name, rule in RULES.items():
            with self.subTest(rule=name):
                self.assertTrue(holds_sentence(rules_section, rule),
                                f"section 3 of loop/prompt.md doesn't hold this sentence: {rule}")

    def test_given_a_fix_run_when_it_starts_subagents_then_section_4_hands_each_the_refusal_rules(self):
        self.assertTrue(holds_sentence(orchestrator_steps(self.text), HANDOFF),
                        f"the orchestrating agent's steps in section 4 don't hold this sentence: {HANDOFF}")

    def test_given_a_refusal_when_a_fix_run_writes_the_lesson_then_the_lesson_step_says_to_name_it(self):
        paragraphs = [each for each in re.split(r"\n\s*\n", orchestrator_steps(self.text))
                      if each.startswith("Write the lesson")]
        self.assertEqual(len(paragraphs), 1, "section 4 has no one paragraph that begins 'Write the lesson'")
        self.assertTrue(holds_sentence(paragraphs[0], LESSON),
                        f"section 4's lesson paragraph doesn't hold this sentence: {LESSON}")

    def test_given_the_prompt_when_read_then_no_earlier_narrower_refusal_wording_remains(self):
        words = " ".join(self.text.split())
        for wording in SUPERSEDED:
            with self.subTest(wording=wording):
                self.assertFalse(wording in words, f"loop/prompt.md still says: {wording}")


if __name__ == "__main__":
    unittest.main()
