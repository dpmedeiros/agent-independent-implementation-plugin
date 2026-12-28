#!/usr/bin/env python3
"""Review command hook: a UserPromptExpansion hook that tells the review agent to read the review guides.

Typing a slash command produces no Skill tool event, so rule 5 in `read_gate.py` never sees a typed review command.
This hook adds the instruction to read the style guide as context instead. It is an instruction, not a gate: nothing here
denies a review that skips the reads. The review-name rule stays in `gate_rules.is_review_skill`, and the guide list and
paths stay in `read_gate.py`. This script never touches the ledger.
"""
import os
import sys

# Python leaves this script's directory off sys.path under PYTHONSAFEPATH=1 or -P, and the shared modules live in it.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from gate_rules import is_review_skill  # noqa: E402
from hook_io import run_hook  # noqa: E402
from read_gate import REVIEW_GUIDES, default_docs_root, guide_path  # noqa: E402

EXPANSION_EVENT_NAME = "UserPromptExpansion"


def review_instruction(docs_root):
    """The text for the review agent: the required guide and conditional references."""
    paths = " and ".join(guide_path(docs_root, relative) for relative in REVIEW_GUIDES)
    return (
        f"Before reviewing, read {paths} in full and apply it. "
        "Follow its architecture, testing and language references when applicable."
    )


def handle_review_command(event, docs_root):
    """The UserPromptExpansion output for a typed review command, or None for any other event or command."""
    if event.get("hook_event_name") != EXPANSION_EVENT_NAME:
        return None
    if not is_review_skill(event.get("command_name") or ""):
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": EXPANSION_EVENT_NAME,
            "additionalContext": review_instruction(docs_root),
        }
    }


def handle_with_default_docs_root(event):
    return handle_review_command(event, default_docs_root())


def main():
    """Read one hook event from stdin and print the review context, if any. Always exits 0 and fails open."""
    run_hook(handle_with_default_docs_root)


if __name__ == "__main__":
    main()
