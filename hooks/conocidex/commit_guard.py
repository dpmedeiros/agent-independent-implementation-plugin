"""Ask for approval before a direct local index-based commit adds an uncovered script."""

from pathlib import Path
import re
import shlex
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hook_io import DENY, Decision, run_hook  # noqa: E402
from shell_guard import handle_with_git_lookup  # noqa: E402

# Recognize literal shell words, including line breaks in quoted commit messages. Leave operators, expansions,
# comments and multi-command input to the runtime's ordinary tool policy.
LITERAL = r"""[^ \t\r\n;|&<>()$~*?\[\]{}!#'"`\\]|'[^']*'|"(?:\\[^\r\n]|[^"\\$`])*"|\\[^\r\n]"""
# An unquoted hash at the start of a word opens a comment. Within a word it is literal.
# Accept an interior tilde as in HEAD~2. Exclude positions where assignment values may expand it.
LITERAL_WORD = rf"(?:{LITERAL})(?:{LITERAL}|#|(?<![=:])~)*"
DIRECT_COMMAND = re.compile(rf"[ \t]*git[ \t]+commit(?:[ \t]+{LITERAL_WORD})*[ \t]*")

COMMIT_BOOLEAN_OPTION_NAMES = (
    "amend", "edit", "quiet", "verbose", "signoff", "allow-empty", "allow-empty-message",
    "reset-author", "status", "verify", "post-rewrite", "gpg-sign",
)
COMMIT_FLAGS = frozenset(
    prefix + name
    for name in COMMIT_BOOLEAN_OPTION_NAMES
    for prefix in ("--", "--no-")
)
COMMIT_OPTIONS = frozenset((
    "--message", "--file", "--reuse-message", "--reedit-message", "--template",
    "--author", "--date", "--cleanup", "--trailer", "--fixup", "--squash",
))
SHORT_FLAGS = frozenset("eqvsn")
SHORT_OPTIONS = frozenset("mFCct")
MAX_REASON_BYTES = 1024
INDEX_READ_FAILURE = Decision(DENY, "Could not read the staged Git index. Check Git in this directory and retry.")


def short_commit_option(argument):
    """Return whether the option is supported and whether its value is the next token."""
    for index, flag in enumerate(argument[1:], start=1):
        if flag in SHORT_OPTIONS:
            return True, index == len(argument) - 1
        if flag == "S":  # Git accepts a signing key only when attached to this option.
            return True, False
        if flag not in SHORT_FLAGS:
            return False, False
    return len(argument) > 1, False


def index_based_options(arguments):
    """Accept options that keep the commit's file selection bound to the current index."""
    remaining = iter(arguments)
    for argument in remaining:
        if argument == "--":
            return next(remaining, None) is None
        option, equals, value = argument.partition("=")
        if option in COMMIT_OPTIONS:
            if not equals:
                value = next(remaining, None)
            if value is None or (option == "--fixup" and value.startswith("reword:")):
                return False
            continue
        elif option == "--gpg-sign" or argument in COMMIT_FLAGS:
            supported, needs_value = True, False
        elif argument.startswith("-") and not argument.startswith("--"):
            supported, needs_value = short_commit_option(argument)
        else:
            return False
        if not supported or (needs_value and next(remaining, None) is None):
            return False
    return True


def bounded_approval_reason(reason):
    """Fit the runtime's single-line UTF-8 limit even for unusual Git path names."""
    line = "".join(char if char.isprintable() else ascii(char)[1:-1] for char in reason)
    encoded = line.encode("utf-8")
    if len(encoded) > MAX_REASON_BYTES:
        return encoded[:MAX_REASON_BYTES - 3].decode("utf-8", errors="ignore") + "..."
    return line


def handle_commit_guard(event):
    if event.get("hook_event_name") != "PreToolUse" or event.get("tool_name") != "Bash":
        return None
    if event.get("tool_target_is_remote") or event.get("parent_tool_use_id") is not None or event.get("review_only"):
        return None
    cwd = event.get("cwd")
    tool_input = event.get("tool_input")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute() or not isinstance(tool_input, dict):
        return None
    command = tool_input.get("command")
    if not isinstance(command, str) or not DIRECT_COMMAND.fullmatch(command):
        return None
    if not index_based_options(shlex.split(command)[2:]):
        return None
    output = handle_with_git_lookup(event, index_read_failure=INDEX_READ_FAILURE)
    decision = (output or {}).get("hookSpecificOutput")
    if decision is not None:
        decision["permissionDecisionReason"] = bounded_approval_reason(decision["permissionDecisionReason"])
    return output


if __name__ == "__main__":
    run_hook(handle_commit_guard)
