"""Check the current request's guide delivery evidence before applying a direct patch."""

import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guide_evidence import GUIDES_ROOT, guide_id, guide_revision  # noqa: E402
from hook_io import DENY, Decision, pre_tool_use_output, read_event  # noqa: E402
from read_gate import required_edit_guides  # noqa: E402

PATH_OPERATIONS = ("add", "update", "delete", "move_from", "move_to")


def nonempty_string(value):
    return isinstance(value, str) and bool(value.strip())


def patch_paths(event):
    cwd = event.get("cwd")
    operations = event.get("paths")
    if not nonempty_string(cwd) or not os.path.isabs(cwd) or not isinstance(operations, list) or not operations:
        raise ValueError("missing patch paths or working directory")
    for operation in operations:
        if not isinstance(operation, dict) or operation.get("op") not in PATH_OPERATIONS:
            raise ValueError("unrecognized patch path operation")
        path = operation.get("path")
        if not nonempty_string(path) or "\0" in path or os.path.basename(path) in ("", ".", ".."):
            raise ValueError("invalid patch path")
        absolute = os.path.join(cwd, path)
        yield os.path.normpath(absolute)
        yield str(Path(absolute).resolve())


def attributable_request(event):
    if event.get("tool_target_is_remote") is not False or event.get("review_only"):
        return False
    if any(event.get(field) is not None for field in ("parent_tool_use_id", "agent_id", "agent_type", "tool_input")):
        return False
    caller, request = event.get("caller"), event.get("input_ref")
    if not isinstance(caller, dict) or not isinstance(request, dict):
        return False
    attempt = request.get("attempt")
    return (
        caller.get("kind") == "root" and nonempty_string(caller.get("agent_id"))
        and nonempty_string(request.get("request_id")) and nonempty_string(request.get("send_id"))
        and type(attempt) is int and attempt > 0
    )


def confirmed_guide(relative_path, guides):
    identifier = guide_id(relative_path)
    entries = [guide for guide in guides if isinstance(guide, dict) and guide.get("id") == identifier]
    if len(entries) != 1 or entries[0].get("delivery") != "confirmed":
        return False
    revision = guide_revision((GUIDES_ROOT / relative_path).read_bytes())
    return entries[0].get("revision") == revision


def deny(reason):
    return pre_tool_use_output(Decision(DENY, reason))


def handle_patch_gate(event):
    if event.get("hook_event_name") != "PreToolUse" or event.get("tool_name") != "apply_patch":
        return None
    try:
        required = sorted({guide for path in patch_paths(event) for guide in required_edit_guides(path, GUIDES_ROOT)})
    except (ValueError, OSError, RuntimeError):
        return deny("Conocidex could not verify the patch paths. Use a direct local apply_patch with valid paths.")
    if not required:
        return None
    if not attributable_request(event):
        return deny("This patch needs guide delivery evidence from the current local root request for "
                    + ", ".join(required) + ".")
    guides = event.get("guides")
    if not isinstance(guides, list):
        guides = []
    missing = [relative for relative in required if not confirmed_guide(relative, guides)]
    if missing:
        return deny("Supply the complete current guides in developer instructions and retry: " + ", ".join(missing))
    return None


if __name__ == "__main__":
    output = handle_patch_gate(read_event())
    if output is not None:
        print(json.dumps(output))
