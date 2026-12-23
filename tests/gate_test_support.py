"""Shared fixtures for the hook tests.

The suite runs under ``python3 -I``, which drops the working directory from ``sys.path``. ``load_module`` adds the
hooks directory and imports a module on first use, so a missing module fails each test on its own instead of breaking
test collection.

Read events are recorded in a temporary ledger shared only within one test.
"""
import collections
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(TESTS_DIR)
HOOKS_DIR = os.path.join(REPO_ROOT, "hooks")
DOCS_DIR_NAME = "guides/independent-implementation"
SESSION_ID = "session-1"
OTHER_SESSION_ID = "session-2"
PROMPT_ID = "prompt-1"
WORKING_DIRECTORY = "/work/project"
# A code file that never has a language guide, even when every language guide exists, so reading only CODE_STYLE.md
# makes its main-thread edit ask. The delegate sentence is read from that `ask`.
REFERENCE_CODE_FILE = "/work/project/src/service.rb"
CODE_STYLE_GUIDE = "CODE_STYLE.md"
# How every deny has always opened its request for the reads. A main-thread code edit's deny must not open a line so.
UNCONDITIONAL_READ_REQUEST = "read these files in full"

# Rule 5 gates a skill when the part of its name after the last colon contains "review" as plain text, in any letter
# case, whichever plugin the skill comes from. Every such skill is gated, independent-implementation:code-review included.
# The groups below hold the names the gate must catch, grouped by how each name contains "review".
BUNDLED_CODE_REVIEW = "independent-implementation:code-review"
# Names that resemble independent-implementation:code-review by prefix, suffix or text. Each is a different skill, gated by itself.
BUNDLED_REVIEW_LOOKALIKES = (
    "evil-independent-implementation:code-review",
    "other:independent-implementation:code-review",
    "independent-implementation:nested:code-review",
    "independent-implementation:security-review",
)
# Names whose last segment is exactly "code-review" or "security-review".
CODE_OR_SECURITY_REVIEW_SKILLS = (
    "code-review",
    "security-review",
    "off-platform-core:code-review",
    "mattpocock-skills:code-review",
    BUNDLED_CODE_REVIEW,
) + BUNDLED_REVIEW_LOOKALIKES

MIXED_CASE_REVIEW_SKILLS = (
    "plugin:Code-Review",
    "plugin:SECURITY-REVIEW",
    "Review",
    "coding-agent-skills:Reviewing-Code",
)
# "review" sits inside a longer word, as in "preview", so a match on whole words or hyphen-separated tokens misses them.
REVIEW_INSIDE_A_LONGER_WORD = (
    "plugin:preview",
    "Preview",
    "plugin:PREVIEW",
    "plugin:unreviewed",
)
# Other names whose last segment contains "review": at the start, middle or end of a hyphenated name, in mixed case or
# inside a longer word.
OTHER_SKILLS_CONTAINING_REVIEW = (
    "independent-implementation:review-sources",
    "independent-implementation:code-review-helper",
    "design-walkthrough:architectural-reduction-review",
    "coding-agent-skills:receiving-plan-review",
    "coding-agent-skills:reviewing-code",
    "agent-engineering:review-pr",
    "mccp-dev:mccp-mr-review",
    "review",
    "code-review-helper",
    "engineering:code-reviewer",
) + REVIEW_INSIDE_A_LONGER_WORD + MIXED_CASE_REVIEW_SKILLS
EVERY_REVIEW_SKILL = CODE_OR_SECURITY_REVIEW_SKILLS + OTHER_SKILLS_CONTAINING_REVIEW
# "review" appears in the plugin prefix or in a middle segment, never in the last segment, so these stay ungated.
REVIEW_ONLY_OUTSIDE_THE_LAST_SEGMENT = (
    "review-tools:simplify",
    "reviewer-plugin:deploy",
    "team:code-review:extra",
)
# `overview` ends in "view" but does not contain "review", so a looser match than plain text would gate it by mistake.
SKILLS_WITHOUT_REVIEW_IN_THE_NAME = (
    "simplify",
    "engineering-writing:engineering-writing",
    "plugin:issue-tracking",
    "overview",
)
UNGATED_SKILLS = REVIEW_ONLY_OUTSIDE_THE_LAST_SEGMENT + SKILLS_WITHOUT_REVIEW_IN_THE_NAME

Actor = collections.namedtuple("Actor", ["agent_id", "agent_type"])
MAIN = Actor(None, None)
EMPTY_AGENT_ID = Actor("", "")
SUBAGENT = Actor("agent-1", "general-purpose")
OTHER_SUBAGENT = Actor("agent-2", "general-purpose")
FORK = Actor("fork-1", "fork")


def load_module(name):
    """Import a module from the hooks directory on first use, so each test fails on its own while it is missing."""
    if HOOKS_DIR not in sys.path:
        sys.path.insert(0, HOOKS_DIR)
    return importlib.import_module(name)


def script_path(script_name):
    return os.path.join(HOOKS_DIR, script_name)


def event_of(hook_event_name, actor, prompt_id, session_id, **fields):
    event = {
        "hook_event_name": hook_event_name,
        "session_id": session_id,
        "prompt_id": prompt_id,
        "cwd": WORKING_DIRECTORY,
    }
    if actor.agent_id is not None:
        event["agent_id"] = actor.agent_id
        event["agent_type"] = actor.agent_type
    event.update(fields)
    return event


def tool_event(hook_event_name, tool_name, tool_input, actor, prompt_id, session_id):
    return event_of(hook_event_name, actor, prompt_id, session_id, tool_name=tool_name, tool_input=tool_input)


def post_read(path, actor=MAIN, prompt_id=PROMPT_ID, session_id=SESSION_ID):
    return tool_event("PostToolUse", "Read", {"file_path": path}, actor, prompt_id, session_id)


def post_skill(name, actor=MAIN, prompt_id=PROMPT_ID, session_id=SESSION_ID):
    return tool_event("PostToolUse", "Skill", {"skill": name}, actor, prompt_id, session_id)


def post_bash(command, actor=MAIN, prompt_id=PROMPT_ID, session_id=SESSION_ID):
    return tool_event("PostToolUse", "Bash", {"command": command}, actor, prompt_id, session_id)


def post_other_tool(tool_name, actor=MAIN, prompt_id=PROMPT_ID, session_id=SESSION_ID):
    return tool_event("PostToolUse", tool_name, {"pattern": "anything"}, actor, prompt_id, session_id)


def slash_command(name, actor=MAIN, prompt_id=PROMPT_ID, session_id=SESSION_ID, expansion_type="slash_command"):
    return event_of(
        "UserPromptExpansion", actor, prompt_id, session_id, expansion_type=expansion_type, command_name=name
    )


def expansion_event(
    command_name,
    command_args="low",
    command_source="bundled",
    expansion_type="slash_command",
    hook_event_name="UserPromptExpansion",
    prompt_id=PROMPT_ID,
    session_id=SESSION_ID,
):
    """`slash_command` plus the other fields Claude Code sends when a typed slash command expands, as a probe showed."""
    event = slash_command(command_name, MAIN, prompt_id, session_id, expansion_type)
    event.update(
        hook_event_name=hook_event_name,
        transcript_path="/work/transcript.jsonl",
        permission_mode="default",
        command_args=command_args,
        command_source=command_source,
        prompt=("/" + command_name + " " + command_args).strip(),
    )
    return event


def pre_edit(path, tool_name="Edit", actor=MAIN, prompt_id=PROMPT_ID, session_id=SESSION_ID):
    path_field = "notebook_path" if tool_name == "NotebookEdit" else "file_path"
    return tool_event("PreToolUse", tool_name, {path_field: path}, actor, prompt_id, session_id)


def pre_agent(subagent_type=None, actor=MAIN, prompt_id=PROMPT_ID, session_id=SESSION_ID):
    tool_input = {"description": "do the work", "prompt": "do the work"}
    if subagent_type is not None:
        tool_input["subagent_type"] = subagent_type
    return tool_event("PreToolUse", "Agent", tool_input, actor, prompt_id, session_id)


def pre_skill(name, actor=MAIN, prompt_id=PROMPT_ID, session_id=SESSION_ID):
    return tool_event("PreToolUse", "Skill", {"skill": name}, actor, prompt_id, session_id)


def pre_exit_plan_mode(actor=MAIN, prompt_id=PROMPT_ID, session_id=SESSION_ID):
    return tool_event("PreToolUse", "ExitPlanMode", {"plan": "the plan"}, actor, prompt_id, session_id)


def pre_bash(command, actor=MAIN, prompt_id=PROMPT_ID, session_id=SESSION_ID):
    return tool_event("PreToolUse", "Bash", {"command": command}, actor, prompt_id, session_id)


def pre_other_tool(tool_name, actor=MAIN, prompt_id=PROMPT_ID, session_id=SESSION_ID):
    return tool_event("PreToolUse", tool_name, {"pattern": "anything"}, actor, prompt_id, session_id)


def stop_event(message):
    return event_of("Stop", MAIN, PROMPT_ID, SESSION_ID, last_assistant_message=message, stop_hook_active=False)


def staged_lookup_of(*entries):
    """A stand-in for `git diff --cached --name-status`: returns the given (status, path) tuples."""

    def lookup():
        return list(entries)

    return lookup


def unconditional_read_lines(text):
    """The lines of the text that open with the plain request to read the files, in any letter case.

    A line that puts a condition first, such as "Only if the user explicitly asked you to edit this file yourself:
    read ...", does not open with the request.
    """
    return [line for line in text.splitlines() if line.lstrip().lower().startswith(UNCONDITIONAL_READ_REQUEST)]


def read_request_lines(text):
    """The lines of the text that contain the request to read the files, in any letter case and wherever it sits."""
    return [line for line in text.splitlines() if UNCONDITIONAL_READ_REQUEST in line.lower()]


def files_under(directory):
    """Every file below the directory, or an empty list when the directory does not exist."""
    found = []
    for current, _, names in os.walk(directory):
        found.extend(os.path.join(current, name) for name in names)
    return found


class GateTestCase(unittest.TestCase):
    """Temporary ledger and docs roots, plus helpers that call the hook modules through events."""

    def setUp(self):
        self.workdir = os.path.realpath(tempfile.mkdtemp(prefix="hook-test-"))
        self.addCleanup(shutil.rmtree, self.workdir, ignore_errors=True)
        self.docs_root = os.path.join(self.workdir, DOCS_DIR_NAME)
        os.makedirs(self.docs_root)
        self.ledger_root = os.path.join(self.workdir, "ledger")

    def docs_path(self, relative):
        return os.path.join(self.docs_root, *relative.split("/"))

    def docs_paths(self, *relatives):
        return [self.docs_path(relative) for relative in relatives]

    def add_docs_file(self, relative):
        path = self.docs_path(relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as guide_file:
            guide_file.write("guide\n")

    def docs_reads(self, *relatives, actor=MAIN, prompt_id=PROMPT_ID):
        return [post_read(path, actor, prompt_id) for path in self.docs_paths(*relatives)]

    def entries_after(self, *events):
        ledger_state = load_module("ledger_state")
        entries = []
        for event in events:
            entries.extend(ledger_state.ledger_entries(event))
        return entries

    def state_after(self, *events):
        return load_module("ledger_state").state_from_entries(self.entries_after(*events))

    def decide_read(self, event, after=()):
        state = self.state_after(*after)
        return load_module("read_gate").decide_read_gate(event, state, self.docs_root)

    def decide_shell(self, event, staged=()):
        return load_module("shell_guard").decide_shell_guard(event, staged_lookup_of(*staged))

    def record(self, *events):
        record = load_module("record")
        return [record.handle_record(event, self.ledger_root) for event in events]

    def handle_read(self, event):
        return load_module("read_gate").handle_read_gate(event, self.ledger_root, self.docs_root)

    def handle_shell(self, event, staged=()):
        return load_module("shell_guard").handle_shell_guard(event, staged_lookup_of(*staged))

    def ledger_file(self, agent_key, session_id=SESSION_ID):
        return os.path.join(self.ledger_root, session_id, agent_key + ".jsonl")

    def ledger_entries_on_disk(self, agent_key, session_id=SESSION_ID):
        with open(self.ledger_file(agent_key, session_id)) as ledger:
            return [json.loads(line) for line in ledger.read().splitlines()]

    def assert_decision(self, decision, kind):
        self.assertIsNotNone(decision)
        self.assertEqual(kind, decision.kind)
        self.assertTrue(decision.reason)

    def assert_denied_naming(self, decision, *paths):
        self.assert_decision(decision, "deny")
        for path in paths:
            self.assertIn(path, decision.reason)

    def assert_reason_omits(self, decision, *paths):
        for path in paths:
            self.assertNotIn(path, decision.reason)

    def ask_reason_after(self, event, *guides):
        """The reason of the `ask` the same main-thread event gets once the guides were read.

        The tests take the delegate sentence from here, so the sentence has one source.
        """
        decision = self.decide_read(event, after=self.docs_reads(*guides))
        self.assert_decision(decision, "ask")
        return decision.reason

    def delegate_sentence(self):
        """The delegate sentence, read from the `ask` for a main-thread edit of a plain code file."""
        return self.ask_reason_after(pre_edit(REFERENCE_CODE_FILE), CODE_STYLE_GUIDE)

    def assert_denied_leading_with(self, decision, sentence, edited_path, *guide_paths):
        """A deny that begins with the sentence, then names every unread guide and the edited file.

        The wording after the sentence is free, but no line may open with the plain request to read the guides. That
        request is conditional on the user's request here, so it must not be the next unconditional instruction.
        """
        self.assert_denied_naming(decision, *guide_paths)
        self.assertEqual(sentence, decision.reason[:len(sentence)])
        after_sentence = decision.reason[len(sentence):]
        self.assertIn(edited_path, after_sentence)
        unconditional = unconditional_read_lines(after_sentence)
        self.assertEqual([], unconditional, "the deny asks for the reads unconditionally after the sentence")

    def assert_read_request_needs_an_explicit_ask(self, decision):
        """A deny with one request to read the guides, and the word "explicitly" before that request.

        This is the skill's condition: the main thread may make a code edit itself only when the user explicitly asked
        for that edit, so the deny's request to read the guides must carry the same condition.
        """
        self.assert_decision(decision, "deny")
        requests = read_request_lines(decision.reason)
        self.assertEqual(1, len(requests), "the deny does not have exactly one request to read the guides")
        condition = requests[0].lower().split(UNCONDITIONAL_READ_REQUEST)[0]
        self.assertRegex(condition, r"\bexplicitly\b", "the request to read the guides does not need an explicit ask")

    def assert_denied_without(self, decision, sentence, *guide_paths):
        """A deny that names the guides and does not contain the sentence."""
        self.assert_denied_naming(decision, *guide_paths)
        self.assertNotIn(sentence, decision.reason)

    def assert_pre_tool_use_output(self, output, kind):
        self.assertIsNotNone(output)
        self.assertEqual({"hookSpecificOutput"}, set(output))
        decision = output["hookSpecificOutput"]
        self.assertEqual({"hookEventName", "permissionDecision", "permissionDecisionReason"}, set(decision))
        self.assertEqual("PreToolUse", decision["hookEventName"])
        self.assertEqual(kind, decision["permissionDecision"])
        self.assertTrue(decision["permissionDecisionReason"])

    def assert_prose_names_no_skill(self, prose):
        """The text has no word "skill" and no qualified `plugin:name` id. Remove any file paths from it first."""
        self.assertNotIn("skill", prose.lower())
        self.assertIsNone(re.search(r"[\w-]+:[\w-]+", prose), "the text names a qualified skill id: " + prose)

    def assert_reason_points_to_no_skill(self, reason):
        """The reason lists guide paths on `- ` lines and, apart from those, names and mentions no skill."""
        prose = "\n".join(line for line in reason.splitlines() if not line.startswith("- "))
        self.assert_prose_names_no_skill(prose)
        self.assertNotIn("independent-implementation:code-review", reason)
        self.assertNotIn("covers the review standards", reason)


class ScriptTestCase(GateTestCase):
    """Runs the real entry scripts as subprocesses, with TMPDIR pointed at the temporary working directory.

    Each subprocess uses a temporary Claude config path. Pass PYTHONSAFEPATH to exercise isolated imports.
    """

    def default_ledger_file(self, agent_key, session_id=SESSION_ID):
        return os.path.join(self.workdir, "llm-independent-implementation", session_id, agent_key + ".jsonl")

    def script_env(self):
        return dict(os.environ, TMPDIR=self.workdir, CLAUDE_CONFIG_DIR=os.path.join(self.workdir, "claude-config"))

    def run_script(self, script_name, stdin_text, env=None):
        # Importing first keeps a missing script a ModuleNotFoundError in this test, not an exit code from Python.
        load_module(os.path.splitext(script_name)[0])
        return subprocess.run(
            [sys.executable, "-B", script_path(script_name)],
            input=stdin_text,
            capture_output=True,
            text=True,
            timeout=30,
            env=self.script_env() if env is None else env,
        )

    def run_script_on(self, script_name, event, env=None):
        return self.run_script(script_name, json.dumps(event), env)

    def logged_entries(self, agent_key, session_id=SESSION_ID):
        with open(self.default_ledger_file(agent_key, session_id)) as ledger:
            return [json.loads(line) for line in ledger.read().splitlines()]

    def assert_failed_open(self, result):
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertNotEqual("", result.stdout.strip(), "the script printed no warning")
        output = json.loads(result.stdout)
        self.assertTrue(output["systemMessage"])
        self.assertNotIn("hookSpecificOutput", output)
        self.assertNotIn("decision", output)

    def assert_silent(self, result):
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("", result.stdout.strip())

    def output_of(self, result):
        self.assertEqual(0, result.returncode, result.stderr)
        return json.loads(result.stdout)

    def deny_reason_of(self, result):
        self.assertTrue(result.stdout.strip(), "the script printed no decision")
        return self.output_of(result)["hookSpecificOutput"]["permissionDecisionReason"]

    def assert_denied_by(self, result, reason_part):
        self.assertTrue(result.stdout.strip(), "the script printed no decision")
        decision = self.output_of(result)["hookSpecificOutput"]
        self.assertEqual("PreToolUse", decision["hookEventName"])
        self.assertEqual("deny", decision["permissionDecision"])
        self.assertIn(reason_part, decision["permissionDecisionReason"])
