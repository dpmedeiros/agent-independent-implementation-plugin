"""Hook input and output shared by every entry script: the decision type, the output shapes and the fail-open runner.

The checks are discipline aids, not security controls, so any internal error allows the call and prints a visible
warning.
"""
import collections
import json
import sys

DENY = "deny"
ASK = "ask"

Decision = collections.namedtuple("Decision", ["kind", "reason"])


def pre_tool_use_output(decision):
    if decision is None:
        return None
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision.kind,
            "permissionDecisionReason": decision.reason,
        }
    }


def failure_output(error):
    message = "Independent implementation could not check this call (" + type(error).__name__ + ": " + str(error) + ")."
    return {"systemMessage": message + " The call was allowed."}


def read_event():
    """The hook event on stdin. Raises ValueError (JSONDecodeError included) unless stdin holds one JSON object."""
    event = json.loads(sys.stdin.read())
    if not isinstance(event, dict):
        raise ValueError("the hook input is not a JSON object")
    return event


def run_hook(handler):
    """Read one event from stdin, call `handler(event)` and print the dict it returns, if any.

    Always exits 0 and fails open: unusable stdin or any error in the handler prints a `systemMessage` warning and
    allows the call.
    """
    try:
        output = handler(read_event())
    except Exception as error:  # the gate is a discipline aid, so any failure must allow the call and say so
        output = failure_output(error)
    if output is not None:
        print(json.dumps(output))
