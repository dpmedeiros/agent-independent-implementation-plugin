"""The improvement loop never tells an agent to get past a refusal by Claude Code."""

import re
import unittest
from pathlib import Path


PROMPT = Path(__file__).resolve().parents[1] / "loop" / "prompt.md"
RULE = ("Never propose or write, in a brief, a suggestion or a change to any file, another tool, command or route "
        "for an agent to do what Claude Code refused, unless the refusal itself names that route.")
HANDOFF = ("Give each change subagent and each reviewer subagent, word for word, section 3's rule about another route "
           "past a refusal, and tell the reviewer that a change which breaks it is a blocking finding.")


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

    def test_given_review_and_fix_runs_when_each_follows_section_3_then_it_forbids_another_route_past_a_refusal(self):
        self.assertTrue(holds_sentence(section(self.text, 3), RULE),
                        f"section 3 of loop/prompt.md doesn't hold this sentence: {RULE}")

    def test_given_a_fix_run_when_it_starts_subagents_then_section_4_hands_each_the_refusal_rule(self):
        self.assertTrue(holds_sentence(orchestrator_steps(self.text), HANDOFF),
                        f"the orchestrating agent's steps in section 4 don't hold this sentence: {HANDOFF}")


if __name__ == "__main__":
    unittest.main()
