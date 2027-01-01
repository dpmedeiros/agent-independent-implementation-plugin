"""Suggest the review procedure for typed review commands. Never decide tool permissions."""
import json
from pathlib import Path
import sys

SKILLS = Path(__file__).resolve().parents[1] / "skills"
REVIEW_COMMANDS = {"review", "code-review", "independent-implementation:code-review"}
MAX_CONTEXT = 768


def route(event):
    name = event.get("hook_event_name")
    if name == "UserPromptExpansion":
        if event.get("expansion_type") == "slash_command" and event.get("command_name") in REVIEW_COMMANDS:
            return "code-review", (
                "Use an independent reviewer by default. If already assigned, return your own assessment. "
                "Keep the requested format and keep a required review pending until its requirements are met."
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
    prefix = (
        f"{advice} Use the project-pinned revision. Report a missing or stale pinned source without substituting. "
        "Only if the project has no pin, use the installed skill unless already loaded: "
    )
    pointer = str(path)
    if not pointer.isprintable() or len(prefix) + len(pointer) > MAX_CONTEXT:
        pointer = f"independent-implementation:{skill}"
    message = prefix + pointer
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
