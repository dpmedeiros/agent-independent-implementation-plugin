#!/usr/bin/env python3
"""Read gate: a PreToolUse hook that checks the independent implementation guides before their work.

The ledger that `record.py` writes holds what the calling agent has read. This hook
denies an edit, an agent dispatch or a review skill call until the guides that govern it were read, and
asks the main thread to delegate a code edit. `decide_edit` gives the order of the edit deny and that `ask`, and the
reason for it. Every gate is a proxy: it proves a file was read or a path matched, not
that a guide was followed. The checks are discipline aids, not security controls, so any internal error allows the
call and prints a visible warning.
"""
import os
import sys

# Python leaves this script's directory off sys.path under PYTHONSAFEPATH=1 or -P, and the shared modules live in it.
sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from gate_rules import DOCS_DIR_NAME, extension_of, is_code_file, is_review_skill  # noqa: E402
from hook_io import ASK, DENY, Decision, pre_tool_use_output, run_hook  # noqa: E402
from ledger_state import is_main_thread, state_from_entries, was_read  # noqa: E402
from ledger_store import default_ledger_root, effective_entries  # noqa: E402

EDIT_PATH_FIELDS = {
    "Edit": "file_path",
    "Write": "file_path",
    "MultiEdit": "file_path",
    "NotebookEdit": "notebook_path",
}

LANGUAGE_GUIDE_DIR = "code-style"
LANGUAGE_STEMS = {
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".ts": "javascript",
    ".tsx": "javascript",
    ".py": "python",
    ".java": "java",
    ".kt": "kotlin",
    ".sh": "shell",
    ".go": "go",
    ".rs": "rust",
}
SKILL_FILE_NAME = "SKILL.md"
SKILLS_DIRECTORY = "skills"
INSTRUCTION_FILE_NAMES = frozenset(["AGENTS.md", "CLAUDE.md"])
DIRECT_CHILD_INSTRUCTION_DIRECTORIES = frozenset(["agents", "commands"])
MARKDOWN_EXTENSION = ".md"

CODE_EDIT_GUIDES = ("CODE_STYLE.md",)
SKILL_EDIT_GUIDES = ("SKILL_AUTHORING.md",)
AGENT_DISPATCH_GUIDES = ("references/implementation.md",)
REVIEW_GUIDES = ("CLEAN_CODE.md", "CLEAN_ARCHITECTURE.md")

NON_CODING_AGENT_TYPES = frozenset([
    "Explore", "Plan", "claude-code-guide", "statusline-setup", "web-fetch",
    "independent-implementation:code-reviewer", "independent-implementation:post-mortem-analyst",
])

DELEGATE_REASON = (
    "Code edits belong to an implementation agent. Delegate this edit instead of making it from the main thread."
)
BOUNDARY_REASON = (
    "The coordinator boundary in the independent-implementation skill says when the main thread may edit code itself."
)


def default_docs_root():
    """The guides directory next to `hooks/`, resolved from this file so a symlinked install still finds it."""
    plugin_root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
    return os.path.join(plugin_root, DOCS_DIR_NAME)


def guide_path(docs_root, relative):
    return os.path.join(docs_root, *relative.split("/"))


def skill_hint(docs_root, relative):
    """The skill to suggest with an unread guide, or None for a review guide, whose denial points to no skill."""
    if relative in AGENT_DISPATCH_GUIDES:
        return "If the independent-implementation skill is unavailable, the guide links to its procedure."
    if relative in REVIEW_GUIDES:
        return None
    if relative in SKILL_EDIT_GUIDES:
        return "The independent-implementation:skill-authoring skill covers instruction changes."
    return (
        "The independent-implementation skill covers code changes. If the skill is unavailable, "
        f"{guide_path(docs_root, AGENT_DISPATCH_GUIDES[0])} links to its procedure."
    )


def unread_guides(state, relatives):
    return [relative for relative in relatives if not was_read(state, relative)]


def unread_guide_lines(docs_root, unread):
    """The listing of the unread guides, then one skill hint for each kind of guide among them."""
    listing = "\n".join("- " + guide_path(docs_root, relative) for relative in unread)
    hints = dict.fromkeys(hint for hint in (skill_hint(docs_root, relative) for relative in unread) if hint)
    return [listing, *hints]


def deny_unread(state, docs_root, relatives, action):
    """A deny naming every guide in `relatives` that was not read, or None when all were read."""
    unread = unread_guides(state, relatives)
    if not unread:
        return None
    request = f"Read these files in full before {action}, then retry."
    return Decision(DENY, "\n".join([request, *unread_guide_lines(docs_root, unread)]))


def deny_unread_main_thread_code_edit(state, docs_root, relatives, path):
    """The deny for a main-thread code edit, with `DELEGATE_REASON` as its first line, or None when all were read."""
    unread = unread_guides(state, relatives)
    if not unread:
        return None
    request = (
        "Only if the user explicitly asked you to edit this file yourself: "
        f"read these files in full before editing {path}, then retry."
    )
    lines = [DELEGATE_REASON, BOUNDARY_REASON, request, *unread_guide_lines(docs_root, unread)]
    return Decision(DENY, "\n".join(lines))


def edited_path(event):
    field = EDIT_PATH_FIELDS[event["tool_name"]]
    return (event.get("tool_input") or {}).get(field) or ""


def is_skill_file(path):
    """A file named SKILL.md, or a file at least two levels below a `skills` directory (`skills/<dir>/<file>`)."""
    parts = path.split("/")
    return parts[-1] == SKILL_FILE_NAME or SKILLS_DIRECTORY in parts[:-2]


def is_instruction_file(path):
    """Match skill files, agent instructions and Markdown in the configured instruction directories."""
    if is_skill_file(path):
        return True
    parts = path.split("/")
    if parts[-1] in INSTRUCTION_FILE_NAMES:
        return True
    if extension_of(path) != MARKDOWN_EXTENSION:
        return False
    directories = parts[:-1]
    if directories and directories[-1] in DIRECT_CHILD_INSTRUCTION_DIRECTORIES:
        return True
    return "hooks" in directories or f"/{DOCS_DIR_NAME}/" in f"/{path}"


def language_guides(path, docs_root):
    """The `code-style/<language>.md` guide for this file, only when that guide exists under `docs_root`.

    This is the read gate's only file system probe. It lets a new language guide turn on its gate with no script change.
    """
    stem = LANGUAGE_STEMS.get(extension_of(path))
    if stem is None:
        return []
    relative = LANGUAGE_GUIDE_DIR + "/" + stem + ".md"
    return [relative] if os.path.isfile(guide_path(docs_root, relative)) else []


def required_edit_guides(path, docs_root):
    """Code and authoring guides required to edit `path`."""
    guides = []
    if is_code_file(path):
        guides.extend(CODE_EDIT_GUIDES)
        guides.extend(language_guides(path, docs_root))
    if is_instruction_file(path):
        guides.extend(SKILL_EDIT_GUIDES)
    return guides


def decide_edit(event, state, docs_root):
    """An unread guide is denied before the main thread's `ask` to delegate a code edit.

    The order is deliberate. An `ask` that the user approves would let the main thread edit with the guides unread, so
    a missing read outranks the `ask`.

    The main thread's deny for a code file leads with `DELEGATE_REASON`, the same sentence the `ask` carries, so the
    first instruction the agent meets is to delegate and not to read the guides and retry. That deny asks for the reads
    only when the user explicitly requested the edit. Every other deny, and the deny for a subagent, a fork or a file that is not
    code, asks only for the reads.
    """
    path = edited_path(event)
    guides = required_edit_guides(path, docs_root)
    main_thread_code_edit = is_main_thread(event) and is_code_file(path)
    if main_thread_code_edit:
        denial = deny_unread_main_thread_code_edit(state, docs_root, guides, path)
    else:
        denial = deny_unread(state, docs_root, guides, "editing " + path)
    if denial is not None:
        return denial
    if main_thread_code_edit:
        return Decision(ASK, DELEGATE_REASON)
    return None


def decide_agent_dispatch(event, state, docs_root):
    """Rule 4: require the coding procedure unless the named role is known to perform non-coding work."""
    subagent_type = (event.get("tool_input") or {}).get("subagent_type")
    if subagent_type in NON_CODING_AGENT_TYPES:
        return None
    return deny_unread(state, docs_root, AGENT_DISPATCH_GUIDES, "dispatching an agent that can write code")


def decide_review_skill(event, state, docs_root):
    """Rule 5: require the review guides before any skill whose last name segment contains "review", with no exemption.

    The denial lists the unread guides and names no skill. The hook enforces this rule on Skill calls.
    """
    name = (event.get("tool_input") or {}).get("skill") or ""
    if not is_review_skill(name):
        return None
    return deny_unread(state, docs_root, REVIEW_GUIDES, "running a review")


DECIDER_BY_TOOL = {
    **dict.fromkeys(EDIT_PATH_FIELDS, decide_edit),
    "Agent": decide_agent_dispatch,
    "Skill": decide_review_skill,
}


def decide_read_gate(event, state, docs_root):
    """A Decision for an edit, agent or Skill event, or None for no opinion. `state` holds the reads."""
    decider = DECIDER_BY_TOOL.get(event.get("tool_name"))
    if decider is None:
        return None
    return decider(event, state, docs_root)


def handle_read_gate(event, ledger_root, docs_root):
    """Decide on one PreToolUse event from the calling agent's ledger. Returns the hook's output as a dict, or None."""
    state = state_from_entries(effective_entries(ledger_root, event))
    return pre_tool_use_output(decide_read_gate(event, state, docs_root))


def handle_with_default_roots(event):
    return handle_read_gate(event, default_ledger_root(), default_docs_root())


def main():
    """Read one hook event from stdin and print the gate's JSON output, if any. Always exits 0 and fails open."""
    run_hook(handle_with_default_roots)


if __name__ == "__main__":
    main()
