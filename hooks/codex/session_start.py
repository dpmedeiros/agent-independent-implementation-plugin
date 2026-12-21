"""Supply the installed coordinator skill as Codex SessionStart developer context."""
from pathlib import Path
import sys

HOOKS_DIR = Path(__file__).resolve().parent.parent
SKILL_PATH = HOOKS_DIR.parent / "skills" / "independent-implementation" / "SKILL.md"
sys.path.insert(0, str(HOOKS_DIR))

from hook_io import run_hook  # noqa: E402


def handle_session_start(_event: dict) -> dict:
    """Read the current skill and provide the path needed to follow its references."""
    skill_text = SKILL_PATH.read_bytes().decode("utf-8")
    context = f"Installed Independent Implementation skill: {SKILL_PATH}\n"
    context += f"Resolve relative links from this skill file's directory.\n\n{skill_text}"
    return {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": context,
        }
    }


if __name__ == "__main__":
    run_hook(handle_session_start)
