"""Supply the installed coordinator skill for a plugin or software hook change request."""
from __future__ import annotations

from pathlib import Path
import re
import sys

HOOKS_DIR = Path(__file__).resolve().parent.parent
SKILL_PATH = HOOKS_DIR.parent / "skills" / "independent-implementation" / "SKILL.md"
sys.path.insert(0, str(HOOKS_DIR))

from hook_io import run_hook  # noqa: E402

TARGET = r"\b(?:plugins?|hooks?)\b"
CHANGE_REQUEST = re.compile(
    r"^(?:(?:now|please|(?:can|could|would|will) you|(?:i|we) (?:want|need) you to)[, ]+)*"
    r"(?:add|change|correct|edit|fix|implement|make|modify|patch|refactor|remove|repair|replace|rewrite|update)\s+",
    re.IGNORECASE,
)
OBJECT_END = re.compile(
    r"[!?;,\n]|\.(?=\s|$)|\b(?:about|and|because|by|so|then|to|using|with)\b|(?<=\s)(?:that|which)\b",
    re.IGNORECASE,
)
CHANGE_TARGET = re.compile(
    rf"{TARGET}(?:['’]s\b|[./\\-]|(?:\s+(?:behavior|callbacks?|code|config(?:uration)?|handlers?|scripts?))?"
    r"`?(?=\s*$|\s+(?:for|in|now|please)\b))",
    re.IGNORECASE,
)
NON_CODE_OBJECT = re.compile(
    r"\b(?:diagram|docs?|documentation|lyrics|readme|report|song|summary|tutorial)\b",
    re.IGNORECASE,
)
HOOK_SUBJECT = re.compile(rf"(?:(?:the|this|that|our|my|your)\s+(?:[\w.-]+\s+){{0,5}})?{TARGET}", re.IGNORECASE)
DESIRED_BEHAVIOR = re.compile(r"^([^.!?;\n]+?)\s+(?:should|must|needs?\s+to)\b", re.IGNORECASE)


def requests_plugin_or_hook_change(prompt: str) -> bool:
    """Recognize direct edits and behavior requirements stated in the current prompt."""
    prompt = prompt.strip()
    request = CHANGE_REQUEST.match(prompt)
    if request:
        change_object = OBJECT_END.split(prompt[request.end():], maxsplit=1)[0]
        target = CHANGE_TARGET.search(change_object)
        return target is not None and NON_CODE_OBJECT.search(change_object, 0, target.start()) is None

    behavior = DESIRED_BEHAVIOR.match(prompt)
    if behavior is None or prompt.endswith("?"):
        return False

    subject = behavior.group(1)
    if HOOK_SUBJECT.fullmatch(subject):
        return True

    if not subject.lower().startswith(("if ", "when ")):
        return False

    condition, comma, clause_subject = subject.rpartition(",")
    if comma and HOOK_SUBJECT.fullmatch(clause_subject.strip()):
        return True

    return subject.lower().endswith(" it") and re.search(TARGET, condition or subject, re.IGNORECASE) is not None


def handle_user_prompt_submit(event: dict) -> dict | None:
    """Read the installed skill only for a matching prompt."""
    prompt = event.get("prompt")
    if not isinstance(prompt, str) or not requests_plugin_or_hook_change(prompt):
        return None

    skill_text = SKILL_PATH.read_bytes().decode("utf-8")
    context = f"Installed Independent Implementation skill: {SKILL_PATH}\n"
    context += "Resolve relative links from this skill file's directory.\n\n" + skill_text
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": context,
        }
    }


if __name__ == "__main__":
    run_hook(handle_user_prompt_submit)
