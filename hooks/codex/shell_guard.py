"""Codex Bash PreToolUse hook for the shared `javap` rule."""
import os
import sys

# Put the shared hooks directory first so shell_guard resolves to the shared module.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

from hook_io import pre_tool_use_output, run_hook  # noqa: E402
from shell_commands import bash_segments  # noqa: E402
from shell_guard import decide_javap  # noqa: E402


def handle_shell_guard(event):
    """Return the deny response for `javap`, or no decision for other commands."""
    command = event["tool_input"]["command"]
    if not isinstance(command, str):
        raise ValueError("the Bash command is not a string")
    return pre_tool_use_output(decide_javap(bash_segments(command)))


if __name__ == "__main__":
    run_hook(handle_shell_guard)
