"""Suggest a trusted procedure before work begins. Never decide tool permissions."""
import json
from pathlib import Path
import re
import sys

SKILLS = Path(__file__).resolve().parents[1] / "skills"
REVIEW_COMMANDS = {"review", "code-review", "independent-implementation:code-review"}
MAX_CONTEXT = 768

# Keep discovery conservative. An ambiguous follow-up belongs to the model that has the conversation.
CHANGE = re.compile(
    r"(?:^|[.!?;\n]\s*)(?:please\s+)?(?:add|change|edit|fix|implement|modify|patch|refactor|remove|replace|update)\s+"
    r"(?:(?:a |the |this |my )?hooks?\b|[^.!?;\n]{0,160}?"
    r"(?:\b(?:plugins?|pre-commit hooks?|UserPromptSubmit hooks?|tests?|scripts?)\b|\.(?:py|js|ts|rs|go|java|sh)\b))",
    re.I,
)
BEHAVIOR = re.compile(
    r"^(?:when |if )?(?:the |this )?(?:hook|plugin)\b[^.!?;\n]{0,120}\b(?:must|should|needs to)\b", re.I
)
OTHER_TASK = re.compile(
    r"\bread[- ]only\b|\b(?:do not|don['’]t) (?:make|apply) (?:any )?(?:changes|edits)\b|"
    r"\b(?:readme|documentation)\b|\.(?:md|mdx|rst)\b|"
    r"\bto (?:(?:my|the|our|your|codex|claude code) ){0,2}(?:profile|settings)\b", re.I
)


def route(event):
    name = event.get("hook_event_name")
    if name == "UserPromptExpansion":
        if event.get("expansion_type") == "slash_command" and event.get("command_name") in REVIEW_COMMANDS:
            return "code-review", (
                "Use an independent reviewer by default. If already assigned, return your own assessment. "
                "Keep the requested format and leave formal verification pending without required evidence."
            )
    if name == "UserPromptSubmit":
        prompt = event.get("prompt")
        if isinstance(prompt, str):
            prompt = prompt.strip()
            if prompt.endswith("?") or OTHER_TASK.search(prompt):
                return None
            if CHANGE.search(prompt) or BEHAVIOR.match(prompt):
                return "independent-implementation", (
                    "For authorized coding work, follow your assigned role. If unassigned, act as coordinator and "
                    "delegate tests and production edits separately unless explicitly asked to edit personally."
                )
    return None


def reminder(event):
    target = route(event)
    if not target:
        return None
    skill, advice = target
    path = SKILLS / skill / "SKILL.md"
    if not path.is_file():
        raise FileNotFoundError
    message = f"{advice} Use the pinned procedure or this installed skill unless already loaded: {path}"
    if len(message) > MAX_CONTEXT:
        message = f"{advice} Use the project-selected or installed independent-implementation:{skill} skill."
    return {"hookSpecificOutput": {"hookEventName": event["hook_event_name"], "additionalContext": message}}


def main():
    try:
        event = json.load(sys.stdin)
        if not isinstance(event, dict):
            raise ValueError
        output = reminder(event)
    except (OSError, ValueError, TypeError, RecursionError):
        output = {"systemMessage": "Independent Implementation could not supply its workflow reminder. "
                  "Check the plugin installation and hook input."}
    if output:
        print(json.dumps(output))


if __name__ == "__main__":
    main()
