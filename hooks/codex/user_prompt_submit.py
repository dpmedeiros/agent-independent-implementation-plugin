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
    r"(?P<verb>add|change|correct|edit|fix|implement|make|modify|patch|refactor|remove|repair|replace|rewrite|update)\s+",
    re.IGNORECASE,
)
OBJECT_END = re.compile(
    r"[!?;,\n]|\.(?=\s|$)|(?<=\s)(?:about|and|because|by|if|so|that|then|to|using|when|which|with)\b",
    re.IGNORECASE,
)
CHANGE_TARGET = re.compile(
    rf"{TARGET}(?:(?P<possessive>['’]s\b)|[./\\-]|(?:\s+(?:behavior|callbacks?|code|config(?:uration)?|handlers?|scripts?))?"
    r"`?(?=\s*$|\s+(?:for|in|now|please)\b))",
    re.IGNORECASE,
)
NON_CODE_NOUN = (
    r"\b(?:diagram|docs?|documentation|lyrics|readme|report|song|summary|tutorial)\b"
    r"(?:\.[\w.-]+)?(?:\s+(?:files?|pages?))?`?"
)
NON_CODE_OBJECT = re.compile(rf"{NON_CODE_NOUN}\s+(?:for|in|of|on|covering|describing)\b", re.IGNORECASE)
DOCUMENTATION_PATH = re.compile(
    r"(?:[\w.-]+[/\\])*(?:[\w.-]+\.(?:adoc|markdown|md|mdx|rst)|readme(?:\.txt)?)`?(?=\s|$)",
    re.IGNORECASE,
)
POSSESSIVE_QUALIFIER = r"\b(?:for|in|now|on|please)\b"
POSSESSIVE_NON_CODE_OBJECT = re.compile(
    rf"\s+`?(?:(?!{POSSESSIVE_QUALIFIER})[\w.-]+\s+)*`?{NON_CODE_NOUN}(?=\s*$|\s+{POSSESSIVE_QUALIFIER})",
    re.IGNORECASE,
)
PROFILE_DESTINATION = re.compile(
    r"\bto\s+(?:(?:(?:a|an|the|my|our|your|this|that|[\w.-]+['’]s)\s+(?:(?!to\b)[\w.'’`-]+\s+)*"
    r"|(?:codex|conocidex|claude\s+code)\s+)(?:profiles?|settings)|profiles|settings)\b"
    r"(?=\s*(?:[.!?;,\n]|$)|\s+(?:and|because|for|if|in|now|please|so|to|when|with)\b)",
    re.IGNORECASE,
)
READ_ONLY_REQUEST = re.compile(
    r"(?:^|[.!?;\n])\s*(?:please\s+)?"
    r"(?:keep\s+(?:this|it|(?:the|this)\s+(?:analysis|diagnosis|investigation|review|turn))\s+read[- ]only"
    r"|(?:do\s+not|don['’]t)\s+(?:make|apply)\s+(?:any\s+)?(?:changes|edits))"
    r"(?=\s*(?:[.!?;,\n]|$)|\s+and\b)",
    re.IGNORECASE,
)
HOOK_SUBJECT = re.compile(rf"(?:(?:the|this|that|our|my|your)\s+(?:[\w.-]+\s+){{0,5}})?{TARGET}", re.IGNORECASE)
DESIRED_BEHAVIOR = re.compile(r"^([^.!?;\n]+?)\s+(?:should|must|needs?\s+to)\b", re.IGNORECASE)


def changes_target(verb: str, text: str) -> bool:
    """Check the direct object and distinguish adding to a profile from editing the target."""
    change_object = OBJECT_END.split(text, maxsplit=1)[0]
    target = CHANGE_TARGET.search(change_object)
    if target is None or NON_CODE_OBJECT.search(change_object, 0, target.start()):
        return False
    if DOCUMENTATION_PATH.match(change_object, target.start()):
        return False
    if target.group("possessive") and POSSESSIVE_NON_CODE_OBJECT.match(change_object, target.end()):
        return False

    return verb.lower() != "add" or PROFILE_DESTINATION.match(text, len(change_object)) is None


def requests_plugin_or_hook_change(prompt: str) -> bool:
    """Recognize direct edits and behavior requirements stated in the current prompt."""
    prompt = prompt.strip()
    if READ_ONLY_REQUEST.search(prompt):
        return False

    request = CHANGE_REQUEST.match(prompt)
    if request:
        return changes_target(request.group("verb"), prompt[request.end():])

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
