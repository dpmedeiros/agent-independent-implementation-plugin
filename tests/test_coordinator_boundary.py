"""Offline checks for the coordinator boundary in the independent-implementation skill text.

The checks read the skill, its references and the manifests as they are on disk. They assert structure (headings,
links, key terms, sizes) instead of exact sentences, so the wording can change without touching them.
"""

import json
import os
from pathlib import Path
import re
import tempfile
import unittest

from evals import workspace
from evals.prompts import __main__ as runner
from evals.prompts.cases import CASES


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/independent-implementation/SKILL.md"
REFERENCES = SKILL.parent / "references"
IMPLEMENT_BEHAVIOR = REFERENCES / "implement-behavior.md"
ENGINEERING_ROLES = REFERENCES / "engineering-roles.md"
INVESTIGATE_DEFECT = REFERENCES / "investigate-defect.md"
BOUNDARY_TITLE = "Coordinator boundary"
BOUNDARY_ANCHOR = "coordinator-boundary"
ROLE_RULE_TITLE = "Keep the coding roles independent"
ROLE_RULE_ANCHOR = "keep-the-coding-roles-independent"
SKILL_SECTIONS = ["Choose the task", BOUNDARY_TITLE, "Coordinate assignments", "Close out the implementation"]
SKILL_LINE_LIMIT = 50
DESCRIPTION_LIMIT = 1024
POINTER_REFERENCES = frozenset({IMPLEMENT_BEHAVIOR.name, ENGINEERING_ROLES.name})

FENCE = re.compile(r"^\s*(?:```|~~~)")
HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
CODE_SPAN = re.compile(r"`[^`]*`")
LINK = re.compile(r"\]\(([^)\s]+)\)")
EXTERNAL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")

ALLOWED_WORK = {
    "reads files": r"\breads?\b[^.;]{0,30}\bfiles?\b",
    "runs existing commands and tests": r"\bexisting\b",
    "compares results with frozen evidence": r"\bfrozen\b",
    "relays reports": r"\brelay",
}
NO_WRITE = (
    r"\b(?:writes?|creates?|edits?|authors?) no\b"
    r"|\b(?:(?:does|do|must|may|should|shall) not|never|cannot|can't) (?:write|create|edit|author)"
)
FILE_CATEGORIES = {
    "code": r"\bcode\b",
    "tests": r"\btests?\b",
    "scripts": r"\bscripts?\b",
    "hooks": r"\bhooks?\b",
    "configuration": r"\bconfig(?:uration)?\b",
    "scheduler and service definitions": r"\bscheduler and service definitions\b",
    "probes": r"\bprobes?\b",
    "experiment": r"\bexperiments?\b",
    "harnesses": r"\bharness(?:es)?\b",
}
STOP_SIGNAL_SENTENCE = r"\bstop[- ]signal\b"
# The part of the stop-signal paragraph that is not its scope: the description of a message that asks someone to
# delegate. The coordinator must be named outside it.
DELEGATION_REQUEST = re.compile(r"\basks?\b[^.,;]{0,40}\bdelegat\w*", re.IGNORECASE)
# A sentence that states the user's request as a condition names the user and either says "explicit" or an ask verb.
# The noun "request" does not count, so a sentence may refer to "the user-request exception" without restating it.
USER_ASKED = r"\bexplicit\w*|\b(?:asks?|asked|requested|instructs?|instructed|told|tells?)\b"
# How the stop-signal paragraph points back to the exception that the first paragraph states.
BACK_REFERENCE = r"\b(?:above|earlier|preceding|previous\w*|first paragraph|paragraph (?:1|one)|except\w*)\b"
USER_REQUEST_TERMS = {
    "condition": r"\b(?:unless|except|only if|only when|if)\b",
    "explicit": r"\bexplicit\w*\b",
    "request": r"\b(?:ask|request|instruct|tell|told)\w*\b",
    "edit": r"\b(?:edit|write|change)\w*\b",
    "investigate": r"\binvestigat\w*\b",
}
STOP_SIGNAL = {
    "hook message": r"\bhooks?\b",
    "delegation request": r"\bdelegat",
    "reread": r"\bre-?read",
    "precondition": r"\bprecondition",
    "retry": r"\bretr(?:y|ies|ying)\b",
}
UNKNOWN = r"\bunknown\b|\bunidentified\b|\bnot (?:yet )?(?:known|identified)\b|\bunclear\b"
ROUTE_TRIGGER = {"failing": r"\bfail", "unknown cause": UNKNOWN}
BOUNDARY_STEPS = r"\bre-?run|\bbounded\b|\bhypothes|\bobserved\b"
DISPATCH_INVESTIGATOR = r"\b(?:dispatch|delegat|assign|hand|send|route)\w*\b[^.]{0,60}\bdefect[- ]investigator\b"
# The assigned investigator's reader is named in the prose of its route, outside the link.
INVESTIGATOR_READER = r"\binvestigators?\b"
# Ruling out another rerun once the investigator is dispatched. "no further experiment variants" does not count.
NO_FURTHER_RERUN = r"\b(?:without|no)\b[^.]{0,20}\bfurther\b[^.]{0,10}\bre-?runs?\b"
FOLLOW_INVESTIGATION = (
    r"\b(?:use|follow|apply|run)\b[^.]{0,40}\binvestigat\w*\s+(?:procedure|reference)\b"
    r"|investigate-defect"
)
# Every routing item is a bullet that starts with a bold label ending in a full stop.
BOLD_LABEL_BULLET = re.compile(r"^- \*\*[^*]+\.\*\* \S")
# The three routing items the change leaves byte-identical, and the one it replaces, as they are on main.
UNCHANGED_ROUTES = [
    "- **Coding.** Follow the [implementation and fix procedure](references/implement-behavior.md). "
    "Each writer reads the [coding standards](references/implement-behavior.md#coding-standards) before editing. "
    "Assess [independent acceptance coverage](references/acceptance-testing.md#determine-applicability) "
    "before production implementation.",
    "- **Delegated design.** Follow the [design procedure](references/delegate-design.md).",
    "- **Independent review.** When the project or user requires it, "
    "[select the reviewer, qualify the runner and verify the verdict](references/review.md).",
]
REPLACED_ROUTE = (
    "- **Delegated defect investigation.** Follow the [investigation procedure](references/investigate-defect.md)."
)
DIAGNOSING = r"\bdiagnos\w*\b"
DIAGNOSING_TERMS = {
    "job": r"\bjobs?\b",
    "test": r"\btests?\b",
    "deployment": r"\bdeployments?\b",
    "running system": r"\brunning systems?\b",
    "fails": r"\bfail",
    "hangs": r"\bhang",
}
CODING_TASK_LIST = r"\brefactors?\b"
DESCRIPTION_SEPARATE_AGENTS = (
    "Also use when a project or user requires separate agents for design, defect investigation or independent review."
)
COORDINATOR_ROUTINE = {
    "verification commands": r"verification commands",
    "publication commands": r"publication commands",
    "coordinator": r"\bcoordinator\b",
}
GENERATED_CHANGE = re.compile(r"version bumps?|regenerat\w*", re.IGNORECASE)
# A coding role is named by name: "a coding role", "someone" and the #coordinator-boundary link target do not count.
NAMED_CODING_ROLE = re.compile(r"\b(?:implementers?|fixers?|test[- ]writers?)\b", re.IGNORECASE)
LINK_TARGET = re.compile(r"\]\([^)]*\)")
MARKDOWN_LINK = re.compile(r"\[[^\]]*\]\([^)]*\)")
# A sentence that lets the coordinator dispatch past a gate: it names dispatch, says the message is not a stop signal
# and meets the precondition. It must not be the sentence that names the user's explicit request.
DISPATCH_EXEMPTION = {
    "dispatch": r"\bdispatch\w*\b",
    "not a stop signal": r"(?:\bnot\b|n't\b|\bno\b|\bnever\b)[^.]{0,40}\bstop[- ]signal\b",
    "meets the precondition": (
        r"\b(?:meet\w*|satisf\w*|follow\w*|complet\w*|do|does|doing)\b[^.]{0,40}"
        r"\b(?:preconditions?|prerequisites?|requirements?|what (?:it|the message|the hook) (?:asks|requires|says))"
    ),
}
# What makes a message a stop signal: a request to delegate, or a message that names the coordinator boundary (this
# section). Naming the skill is no trigger: the denial of an instruction-file edit on the main thread names the
# skill-authoring skill, and it is not a stop signal.
BOUNDARY_NAME = re.compile(r"\bcoordinator[- ]boundary\b", re.IGNORECASE)
MESSAGE_NAMES_BOUNDARY = r"\bmessages?\b[^.]*\bcoordinator[- ]boundary\b"
NAMES_A_SKILL = r"\bnames?\s+(?:this|the|that|a|an|any)\s+(?:[\w-]+\s+){0,2}skills?\b"
DENIES_STOP_SIGNAL = DISPATCH_EXEMPTION["not a stop signal"]
# The write rule covers a file made through any tool or command, not only the Edit tool.
ANY_TOOL_OR_COMMAND = r"\bany (?:tool|command)s?\b"
WRITE_VERB = r"\b(?:creat(?:e|es|ed|ing)|edit(?:s|ed|ing)?|writ(?:e|es|ing|ten)|wrote)\b"
FILE_NOUN = r"\bfiles?\b"
# The coordinator keeps the routine commands even when they write files.
ROUTINE_MOVES = r"\broutine git moves\b"
ROUTINE_COMMANDS = {
    "routine Git moves": ROUTINE_MOVES,
    "verification commands": r"\bverification commands\b",
    "publication commands": r"\bpublication commands\b",
    "run": r"\bruns?\b",
    "write": r"\bwrit(?:e|es|ing|ten)\b",
    "files": FILE_NOUN,
    "build outputs": r"\bbuild\b[^.]{0,30}\boutputs?\b|\boutputs?\b[^.]{0,30}\bbuild\b",
}
INSTRUCTION_FILES = r"\binstruction files?\b"
# The rerun of a failing command: conditions, a time bound and the alternative when the conditions do not hold.
SAFE_RERUN = (
    r"\bread-only\b|\bidempotent\b|\bside[- ]effect[- ]free\b|\b(?:no|without) side[- ]effects?\b"
    r"|\bsafe to (?:repeat|re-?run|run again)\b"
)
AUTHORIZATION = r"\bauthori[sz]\w*"
CONDITION_WORD = r"\b(?:only|if|unless|provided|as long as|when|where)\b"
RERUN_TIME_BOUND = (
    r"\btime[- ]?limit\w*|\btimeouts?\b|\btime[- ]?box\w*|\btime[- ]?bound\w*|\bdeadline\b"
    r"|\bwithin\b[^.]{0,25}\b(?:seconds?|minutes?|hours?)\b"
    r"|\b(?:at most|up to|no more than|maximum of|capped at)\b[^.]{0,25}\b(?:seconds?|minutes?|hours?)\b"
    r"|\b\d+[- ]?(?:seconds?|minutes?|hours?|s|min)\b"
)
RERUN_LIMIT = {
    "60 seconds": r"\b60[- ]seconds?\b",
    "the command's normal run time": r"\b(?:normal|usual|typical)\b[^.]{0,20}\b(?:run[- ]?time|duration|time)\b",
    "if longer": r"\blonger\b",
}
# The rerun reached its limit: "reaches the limit", "times out" or "timeout". "time limit" alone only names the limit.
LIMIT_REACHED = r"\b(?:reach|hit|exceed)\w*\b[^.]{0,30}\blimit\b|\btim(?:e|es|ed|ing)[- ]?outs?\b"
FACT = r"\bfacts?\b"
# Reading the files or the one rerun settled the cause, and what the coordinator then does with it.
CAUSE_SETTLED = (
    r"\b(?:settl|establish|reveal|show|explain|identif|determin|find|found)\w*\b[^.]{0,40}\bcauses?\b"
    r"|\bcause\b[^.]{0,40}\b(?:settled|established|revealed|shown|explained|identified|determined|found|clear|known)\b"
)
SETTLED_CAUSE = {
    "reading the files": r"\bread(?:ing)?\b[^.]{0,30}\bfiles?\b|\bfiles?\b[^.]{0,30}\bread\b",
    "the rerun": r"\bre-?run",
    "report the cause": r"\breport\w*\b",
    # Names the investigator, because a cause found during authorized coding work still goes to the fixer.
    "no dispatch of the investigator": (
        r"(?:\b(?:not|no|never|without|instead of|rather than)\b|n['’]t\b)[^.]{0,30}\bdispatch\w*\b"
        r"[^.]{0,30}\binvestigator\b"
    ),
}
# The failure the single rerun is for, stated in one sentence.
RERUN_TRIGGER = {"unexpected": r"\bunexpected", "failure": r"\bfail", "unknown cause": UNKNOWN}
# The failures that stay in the fix procedure. A word boundary keeps "unexpected" and "unknown" from counting.
FIX_PROCEDURE_ANCHOR = "implement-one-behavior"
FIX_PROCEDURE_FAILURES = {
    "expected": r"\bexpected\b", "test-first": r"\btest[- ]first\b", "known cause": r"\bknown\b",
}
RERUN_OTHERWISE = (
    r"\botherwise\b|\bif not\b|\bwhen not\b"
    r"|\b(?:if|when) (?:it|that|this|the command|the check)\b[^.]{0,30}(?:n't|\bnot\b)"
)
# The assigned-investigator route lives in "Choose the task". The substitute-assignment rule lives in
# engineering-roles.md under "Select the configured role".
CHOOSE_TITLE = "Choose the task"
ROLE_SELECTION_TITLE = "Select the configured role"
# The coordinator taking a substituted assignment on itself: "taking it on yourself" in the paragraph today.
SELF_ASSIGNMENT = r"\bon (?:your|my|it)self\b"
# The sentence that holds a substitute until the user approves it, and what it must still cover.
WAIT_FOR_APPROVAL = r"\bwait\b[^.]*\bapproval\b"
WAIT_TERMS = {"launching": r"\blaunch\w*", "handing to an existing worker": r"\bhand\w*\b[^.]*\bexisting worker\b"}
# An agent that was not assigned a role is the coordinator. The sentence that says so negates or conditions the
# assignment of any role: "not assigned a role", "unless assigned a role", "no role was assigned" or "if you were
# assigned a role, follow it; otherwise ...". "If you were assigned the investigator role" says nothing of the kind.
NOT_ASSIGNED_A_ROLE = (
    r"(?:\b(?:unless|not|never|without)\b|n['’]t\b)[^.]{0,40}"
    r"(?:\bassign\w*\b[^.]{0,30}\brole\b|\brole\b[^.]{0,30}\bassign\w*\b)"
    r"|\bno\s+(?:assigned\s+role\b|role\s+(?:was\s+|is\s+|has been\s+)?assign\w*)"
    r"|\bassign\w*\b[^.;]{0,30}\brole\b[^.]{0,60}\botherwise\b"
)
# What the sentence needs, checked on its text with the link targets removed. The word "coordinator" may be the text
# of a link ("you are the [coordinator](#coordinator-boundary)"), but the sentence has to claim it of the reader: "see
# the [coordinator boundary]" does not, and "you are not the coordinator" denies it. One word may follow the article
# ("the engineering coordinator"), and "you're" counts.
COORDINATOR_BY_DEFAULT = {
    "the word you": r"\byou\b",
    "a statement that you are the coordinator": (
        r"(?:\b(?:are|is|as|be|become|becomes|take|takes|hold|holds)\b|['’]re\b)[\s\[*_]*"
        r"(?:(?:the|a|an)\b[\s\[*_]*(?:\w+[\s\[*_]+)?)?coordinator\b"
    ),
    "the condition that you were not assigned a role": NOT_ASSIGNED_A_ROLE,
}
# The statement covers any role. A sentence about one named role ("not assigned the investigator role") would make an
# assigned implementer or test writer the coordinator.
SPECIFIC_ROLE = r"\b(?:investigators?|implementers?|fixers?|test[- ]writers?|designers?|reviewers?)\b"
# Paragraph 1 of the boundary section must keep both words out: the rerun and stop-signal tests take the first
# paragraph that holds them, so either word in paragraph 1 would retarget those tests.
RERUN_OR_STOP_SIGNAL = re.compile(r"\bre-?run|\bstop[- ]signal", re.IGNORECASE)


def read(path):
    return Path(path).read_text(encoding="utf-8")


def prose_lines(text):
    """Yield the lines of a markdown document that sit outside fenced code blocks."""
    inside = False
    for line in text.splitlines():
        if FENCE.match(line):
            inside = not inside
        elif not inside:
            yield line


def heading_positions(lines):
    """Return (line index, level, title) for each heading outside fenced code blocks."""
    positions, inside = [], False
    for index, line in enumerate(lines):
        match = HEADING.match(line)
        if FENCE.match(line):
            inside = not inside
        elif match and not inside:
            positions.append((index, len(match.group(1)), match.group(2)))
    return positions


def titles(text, level):
    return [title for _, found, title in heading_positions(text.splitlines()) if found == level]


def slug(title):
    """GitHub's anchor for a heading: lowercase, punctuation dropped, spaces turned into hyphens."""
    plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title).replace("`", "")
    return re.sub(r"[^\w\- ]", "", plain.lower()).replace(" ", "-")


def anchors(text):
    """Every anchor a document offers; a repeated heading gets -1, -2 and so on."""
    seen, found = {}, set()
    for _, _, title in heading_positions(text.splitlines()):
        base = slug(title)
        found.add(base if base not in seen else f"{base}-{seen[base]}")
        seen[base] = seen.get(base, 0) + 1
    return found


def section_lines(text, title, level=2):
    """Body lines under the first heading with this title, up to the next heading of the same or a higher level."""
    lines = text.splitlines()
    positions = heading_positions(lines)
    starts = [at for at, (_, found, name) in enumerate(positions) if found == level and name == title]
    if not starts:
        return []
    start = positions[starts[0]][0]
    end = next((index for index, found, _ in positions[starts[0] + 1:] if found <= level), len(lines))
    return lines[start + 1:end]


def first_paragraph(lines):
    paragraph = []
    for line in lines:
        if line.strip():
            paragraph.append(line.strip())
        elif paragraph:
            break
    return " ".join(paragraph)


def bullets(lines):
    """Group a list into its items, joining wrapped continuation lines onto their item."""
    items = []
    for line in lines:
        if line.startswith("- "):
            items.append(line)
        elif items and line.startswith("  ") and line.strip():
            items[-1] += " " + line.strip()
    return items


def sentences(text):
    """Split markdown prose into sentences within each blank-line separated block."""
    found = []
    for block in re.split(r"\n\s*\n", text):
        found.extend(re.split(r"(?<=[.!?])\s+(?=[A-Z\[`*(])", " ".join(block.split())))
    return found


def sentences_from(text, pattern, following=0):
    """The first sentence that matches `pattern` and the `following` sentences after it; empty when none matches.

    A term must be found in the sentence that carries the requirement, because the same word can occur elsewhere
    in a section for another purpose ("tests" among the checks the coordinator may run).
    """
    found = sentences(text)
    hits = [at for at, sentence in enumerate(found) if re.search(pattern, sentence, re.IGNORECASE)]
    return " ".join(found[hits[0]:hits[0] + 1 + following]) if hits else ""


def paragraphs(text):
    """The non-empty blank-line separated blocks of `text`, whitespace flattened."""
    return [" ".join(block.split()) for block in re.split(r"\n\s*\n", text) if block.strip()]


def paragraph_containing(text, pattern):
    """The first paragraph that matches `pattern`; empty when none does."""
    return next((block for block in paragraphs(text) if re.search(pattern, block, re.IGNORECASE)), "")


def sentences_around(text, pattern, following=0):
    """Every sentence that matches `pattern`, each with the `following` sentences after it, in order."""
    found = sentences(text)
    keep = {at + step for at, sentence in enumerate(found) if re.search(pattern, sentence, re.IGNORECASE)
            for step in range(following + 1)}
    return " ".join(found[at] for at in sorted(keep) if at < len(found))


def is_dispatch_exemption(sentence):
    """True for a sentence that dispatches past a gate without naming the user (the user has their own sentence)."""
    matches = all(re.search(pattern, sentence, re.IGNORECASE) for pattern in DISPATCH_EXEMPTION.values())
    return matches and not re.search(r"\buser\b", sentence, re.IGNORECASE)


def names_a_coding_role(sentence):
    """True when the sentence names the implementer, fixer or test writer; a generic role or a link target does not."""
    return bool(NAMED_CODING_ROLE.search(LINK_TARGET.sub("]", sentence)))


def without_link_text(text):
    """`text` with every inline markdown link removed, its text and its target alike: the prose outside the links."""
    return MARKDOWN_LINK.sub("", text)


def names_the_coordinator(text):
    """True when the prose outside the links says "coordinator"; the text of a link such as "[coordinator boundary]" is
    not prose."""
    return bool(re.search(r"\bcoordinator\b", without_link_text(text), re.IGNORECASE))


def blocks(lines):
    """The bullets and the plain paragraphs of a markdown body, in order, each with its wrapped lines joined.

    A blank line ends a block and a line that starts with "- " starts one. `sentences` cannot tell the bullets of a list
    apart, because it splits only inside a blank-line separated block, so a check on one item reads these blocks.
    """
    found, current = [], None
    for line in lines:
        if not line.strip():
            current = None
        elif line.startswith("- ") or current is None:
            found.append(line.strip())
            current = len(found) - 1
        else:
            found[current] += " " + line.strip()
    return found


def addresses_the_investigator(block):
    """True when the prose outside the block's links names the investigator as its reader and never the coordinator."""
    prose = without_link_text(block)
    return bool(re.search(INVESTIGATOR_READER, prose, re.IGNORECASE)) and not names_the_coordinator(block)


def links_the_investigation_reference(text):
    return INVESTIGATE_DEFECT in linked_files(text, SKILL)


def is_investigator_route(text):
    """True for a bullet, paragraph or sentence that sends the assigned investigator to the investigation reference."""
    return links_the_investigation_reference(text) and addresses_the_investigator(text)


def linking_sentences(lines):
    """The sentences, taken block by block, in a section body that link the investigation reference."""
    return [sentence for block in blocks(lines) for sentence in sentences(block)
            if links_the_investigation_reference(sentence)]


def route_sentences(lines):
    """The sentences in a section body that send the assigned investigator to the investigation reference."""
    return [sentence for sentence in linking_sentences(lines) if is_investigator_route(sentence)]


def without_route_sentences(item):
    """A routing item without the sentences that route the assigned investigator: the coordinator's part of it."""
    return " ".join(sentence for sentence in sentences(item) if not is_investigator_route(sentence))


def states_the_user_request_exception(sentence):
    """True for a sentence that makes the user's request a condition: it names the user and what they asked."""
    return bool(re.search(r"\buser\b", sentence, re.IGNORECASE) and re.search(USER_ASKED, sentence, re.IGNORECASE))


def exception_homes(text):
    """The 1-based number of the paragraph of each sentence in `text` that states the user's request exception."""
    return [number for number, paragraph in enumerate(paragraphs(text), 1)
            for sentence in sentences(paragraph) if states_the_user_request_exception(sentence)]


def no_write_rule_and_exception(paragraph):
    """The sentence positions in `paragraph` of the no-write rule and of the statements of the user's request."""
    found = sentences(paragraph)
    return ([at for at, text in enumerate(found) if re.search(NO_WRITE, text, re.IGNORECASE)],
            [at for at, text in enumerate(found) if states_the_user_request_exception(text)])


def stop_signal_triggers(paragraph):
    """The sentences of a stop-signal paragraph that make a message a stop signal; a sentence that denies one is not."""
    return [text for text in sentences(paragraph)
            if re.search(STOP_SIGNAL_SENTENCE, text, re.IGNORECASE) and not re.search(DENIES_STOP_SIGNAL, text, re.I)]


def outside_the_trigger(paragraph):
    """The stop-signal paragraph without the two kinds of message it names: the one that asks to delegate and the
    one that names the coordinator boundary. The coordinator must still be named in what is left."""
    return BOUNDARY_NAME.sub("", DELEGATION_REQUEST.sub("", paragraph))


def extends_the_write_rule_to_any_tool_or_command(sentence):
    """True for a sentence that says a file the coordinator creates or edits is covered through any tool or command."""
    return all(re.search(pattern, sentence, re.IGNORECASE) for pattern in (ANY_TOOL_OR_COMMAND, WRITE_VERB, FILE_NOUN))


def paragraph_numbers(text, matches):
    """The 1-based number of the paragraph of each sentence in `text` for which `matches(sentence)` holds."""
    return [number for number, paragraph in enumerate(paragraphs(text), 1)
            for sentence in sentences(paragraph) if matches(sentence)]


def mentions_routine_git_moves(sentence):
    return bool(re.search(ROUTINE_MOVES, sentence, re.IGNORECASE))


def forbids_a_further_rerun(paragraph):
    """True when the sentence that dispatches the defect investigator, or the one after it, rules out another rerun."""
    return bool(re.search(NO_FURTHER_RERUN, sentences_around(paragraph, DISPATCH_INVESTIGATOR, following=1), re.I))


def section_sentences(lines):
    """The sentences of a section body, taken block by block so that the bullets of a list stay apart."""
    return [sentence for block in blocks(lines) for sentence in sentences(block)]


def unassigned_agent_problems(sentence):
    """What a sentence lacks, or gets wrong, as the statement that an agent that was not assigned a role is the
    coordinator and that "you" are that agent. An empty list means the sentence makes the statement."""
    text = LINK_TARGET.sub("]", sentence)
    problems = [f"lacks {label}" for label, pattern in COORDINATOR_BY_DEFAULT.items()
                if not re.search(pattern, text, re.IGNORECASE)]
    if re.search(SPECIFIC_ROLE, text, re.IGNORECASE):
        problems.append("names a specific role, so it does not cover any role")
    return problems


def links_the_coordinator_boundary(sentence):
    return (SKILL, BOUNDARY_ANCHOR) in relative_links(sentence, SKILL)


def links_the_fix_procedure(sentence):
    return (IMPLEMENT_BEHAVIOR, FIX_PROCEDURE_ANCHOR) in relative_links(sentence, SKILL)


def sentences_with(text, *patterns):
    """The sentences of `text` that match every pattern."""
    return [sentence for sentence in sentences(text)
            if all(re.search(pattern, sentence, re.IGNORECASE) for pattern in patterns)]


def link_targets(text):
    """Inline link targets outside fenced code blocks and inline code spans."""
    targets = []
    for line in prose_lines(text):
        targets.extend(LINK.findall(CODE_SPAN.sub("", line)))
    return targets


def resolve(source, target):
    """Return (normalized path, anchor) for a relative link written in the markdown file `source`."""
    path, _, anchor = target.partition("#")
    destination = Path(source).parent / path if path else Path(source)
    return Path(os.path.normpath(destination)), anchor


def relative_links(text, source):
    """Resolved (path, anchor) pairs for the links in `text` that do not leave the repository."""
    return [resolve(source, target) for target in link_targets(text) if not EXTERNAL.match(target)]


def linked_files(text, source):
    return {path for path, _ in relative_links(text, source)}


def link_problem(source, target):
    """Describe why a relative link is broken, or return None when its file and heading exist."""
    if EXTERNAL.match(target):
        return None
    path, anchor = resolve(source, target)
    if not path.exists():
        return f"{Path(source).name}: {target} points to a file that does not exist"
    if anchor and path.suffix == ".md" and anchor not in anchors(read(path)):
        return f"{Path(source).name}: {target} points to a heading that does not exist"
    return None


def broken_links(source):
    problems = (link_problem(source, target) for target in link_targets(read(source)))
    return [problem for problem in problems if problem]


def plugin_markdown():
    """The plugin's own documents: the README, every skill file and the agent prompts."""
    return [ROOT / "README.md", *sorted((ROOT / "skills").rglob("*.md")), *sorted((ROOT / "agents").glob("*.md"))]


def frontmatter(text):
    """Top-level `key: value` pairs of the leading YAML block; wrapped plain values are joined with spaces."""
    lines = text.splitlines()
    fields, key = {}, None
    for line in lines[1:lines.index("---", 1)]:
        match = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
        if match:
            key = match.group(1)
            fields[key] = match.group(2)
        elif key:
            fields[key] += " " + line.strip()
    return {name: unquote(value.strip()) for name, value in fields.items()}


def unquote(value):
    value = re.sub(r"^[>|][+-]?\s*", "", value)
    return value[1:-1] if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'" else value


def routing_items():
    return bullets(section_lines(read(SKILL), "Choose the task"))


def skill_anchors(text):
    """The anchors of the links in `text` that point at ../SKILL.md (an empty string for a link without one)."""
    return [target.partition("#")[2] for target in link_targets(text) if target.partition("#")[0] == "../SKILL.md"]


def skill_input_problems(files):
    """Why a role input cannot resolve its own ../SKILL.md pointers; `files` maps file name to text."""
    pointers = {name: skill_anchors(text) for name, text in files.items() if skill_anchors(text)}
    if not pointers:
        return []
    if "SKILL.md" not in files:
        return [f"{', '.join(sorted(pointers))} link ../SKILL.md but the input does not include SKILL.md"]
    wanted = {anchor for found in pointers.values() for anchor in found if anchor}
    return [f"SKILL.md has no heading for #{anchor}" for anchor in sorted(wanted - anchors(files["SKILL.md"]))]


def roles_missing_skill_md(inputs):
    """The roles whose input includes a reference that points at the Coordinator boundary but not SKILL.md itself."""
    return sorted(role for role, files in inputs.items() if POINTER_REFERENCES & set(files) and "SKILL.md" not in files)


def prompt_files(prompt):
    """Name and text of each file a prompt-eval prompt loads, read from its `--- name ---` sections."""
    sources = prompt.split("\n\nAssignment:\n", 1)[0]
    parts = re.split(r"^--- (.+?) ---$", sources, flags=re.MULTILINE)
    return {Path(name).name: text.strip() for name, text in zip(parts[1::2], parts[2::2])}


def engineering_eval_inputs():
    """Per role and host, the files the engineering evaluation hands to a role, from the evaluator's own code."""
    return {f"{role} on {host}": {name: data.decode("utf-8") for name, data in
                                  workspace.instructions(ROOT, role, host).items()}
            for role in workspace.REFERENCES for host in ("codex", "claude")}


def prompt_eval_inputs():
    """Per role, the files the prompt evaluation loads into a prompt, from the evaluator's own loader."""
    first_case = {}
    for case in CASES:
        first_case.setdefault(case["role"], case)
    return {role: prompt_files(runner.prompt_for(case)) for role, case in first_case.items()}


def generated_change_sentences():
    """(file name, sentence) for every sentence in the plugin text that mentions a version bump or regenerated file."""
    found = []
    for path in plugin_markdown():
        text = "\n".join(prose_lines(read(path)))
        found.extend((path.name, sentence) for sentence in sentences(text) if GENERATED_CHANGE.search(sentence))
    return found


class TextAssertions(unittest.TestCase):
    def assert_terms(self, text, terms):
        for label, pattern in terms.items():
            with self.subTest(term=label):
                self.assertRegex(text, re.compile(pattern, re.IGNORECASE))


class CoordinatorBoundarySectionTests(TextAssertions):
    def boundary(self):
        self.assertIn(BOUNDARY_TITLE, titles(read(SKILL), 2), "SKILL.md has no '## Coordinator boundary' section")
        return "\n".join(section_lines(read(SKILL), BOUNDARY_TITLE))

    def test_section_sits_between_choose_the_task_and_coordinate_assignments_with_no_other_new_section(self):
        self.assertEqual(titles(read(SKILL), 2), SKILL_SECTIONS)

    def test_section_is_three_paragraphs(self):
        self.assertEqual(len(paragraphs(self.boundary())), 3)

    def test_section_says_what_the_coordinator_does_instead_of_writing(self):
        self.assert_terms(self.boundary(), {"coordinator": r"\bcoordinator\b", **ALLOWED_WORK})

    def test_section_forbids_the_coordinator_from_writing_any_file_however_small_or_temporary(self):
        rule = sentences_from(self.boundary(), NO_WRITE)
        self.assertTrue(rule, "no sentence in the section says the coordinator writes no file")
        self.assert_terms(rule, {
            "however small": r"\bsmall\b", "or temporary": r"\b(?:temporary|throwaway|short-lived)\b",
        })

    def test_section_names_each_category_of_file_the_coordinator_must_not_write(self):
        # Anchored on the no-write sentence, so "tests" among the checks the coordinator may run or "experiment" in the
        # variants sentence cannot stand in for a forbidden category.
        listing = sentences_from(self.boundary(), NO_WRITE)
        self.assertTrue(listing, "no sentence in the section says the coordinator writes no file")
        self.assert_terms(listing, FILE_CATEGORIES)
        self.assertNotRegex(listing, re.compile(r"\blaunchd\b|\bplists?\b", re.IGNORECASE),
                            "the listing still names one host's scheduler files")

    def test_section_assigns_those_files_to_a_role_through_the_role_independence_rule(self):
        links = relative_links(self.boundary(), SKILL)
        self.assertIn((IMPLEMENT_BEHAVIOR, ROLE_RULE_ANCHOR), links)

    def test_section_reruns_the_failing_command_once_before_dispatching_the_defect_investigator(self):
        text = self.boundary()
        # Any rerun sentence may carry "once": the conditions and the alternative can sit in sentences of their own.
        rerun = sentences_around(text, r"\bre-?run")
        self.assertTrue(rerun, "the section never tells the coordinator to rerun the failing command")
        self.assertRegex(rerun, re.compile(r"\bonce\b", re.IGNORECASE))
        first_rerun = re.search(r"\bre-?run", text, re.IGNORECASE)
        first_dispatch = re.search(r"\bdefect[- ]investigator\b", text, re.IGNORECASE)
        self.assertTrue(first_dispatch, "the section never dispatches the defect investigator")
        self.assertLess(first_rerun.start(), first_dispatch.start(), "the rerun must come before the dispatch")
        self.assert_terms(text, {"cause": r"\bcause\b", "unknown": UNKNOWN})

    def test_section_hands_the_investigator_observed_facts_without_hypotheses_and_links_the_procedure(self):
        text = self.boundary()
        handoff = sentences_around(text, r"\bdefect[- ]investigator\b", following=1)
        self.assertTrue(handoff, "the section never dispatches the defect investigator")
        self.assertIn(INVESTIGATE_DEFECT, linked_files(text, SKILL))
        self.assert_terms(handoff, {
            "bounded handoff": r"\bbounded\b",
            "observed facts": r"\bobserved\b[^.]{0,20}\bfacts?\b|\bfacts?\b[^.]{0,20}\bobserved\b",
            "no hypotheses": r"\b(?:no|without|never|not|nor|omit\w*|exclud\w*)\b[^.]{0,40}\bhypothes[ie]s\b",
        })

    def test_section_stops_the_coordinator_from_running_further_diagnostic_commands_or_experiment_variants(self):
        variants = sentences_from(self.boundary(), r"\bvariants?\b")
        self.assertTrue(variants, "no sentence in the section mentions experiment variants")
        self.assert_terms(variants, {
            "further": r"\bfurther\b", "experiment": r"\bexperiments?\b",
            "diagnostic commands": r"\bdiagnostic commands?\b",
        })

    def rerun_paragraph(self):
        paragraph = paragraph_containing(self.boundary(), r"\bre-?run")
        self.assertTrue(paragraph, "no paragraph in the section tells the coordinator to rerun the failing command")
        return paragraph

    def assert_rerun_is_conditional_on(self, term, what):
        mentions = [text for text in sentences(self.rerun_paragraph()) if re.search(term, text, re.IGNORECASE)]
        self.assertTrue(mentions, f"the rerun paragraph never mentions {what}")
        condition = re.compile(CONDITION_WORD + r"[^.]*(?:" + term + ")", re.IGNORECASE)
        self.assertTrue([text for text in mentions if condition.search(text)],
                        f"no sentence in the rerun paragraph makes the rerun conditional on {what}")

    def test_rerun_paragraph_is_addressed_to_the_coordinator(self):
        self.assertRegex(self.rerun_paragraph(), re.compile(r"\bcoordinator\b", re.IGNORECASE),
                         "the rerun paragraph never says the coordinator")

    def test_rerun_is_conditional_on_a_read_only_or_idempotent_check(self):
        self.assert_rerun_is_conditional_on(SAFE_RERUN, "the command being a read-only or idempotent check")

    def test_rerun_is_conditional_on_authorization(self):
        self.assert_rerun_is_conditional_on(AUTHORIZATION, "authorization")

    def test_rerun_applies_only_to_an_unexpected_failure_of_unknown_cause(self):
        self.assertTrue(sentences_with(self.rerun_paragraph(), *RERUN_TRIGGER.values()),
                        "no sentence in the rerun paragraph limits it to an unexpected failure of unknown cause")

    def test_expected_test_first_and_known_cause_failures_stay_in_the_linked_fix_procedure(self):
        linking = [text for text in sentences(self.boundary()) if links_the_fix_procedure(text)]
        self.assertEqual(len(linking), 1, "expected one sentence in the section that links "
                                          f"references/implement-behavior.md#{FIX_PROCEDURE_ANCHOR}")
        self.assert_terms(LINK_TARGET.sub("]", linking[0]), FIX_PROCEDURE_FAILURES)

    def test_rerun_is_bounded_by_60_seconds_or_the_commands_longer_normal_run_time(self):
        self.assertRegex(self.rerun_paragraph(), re.compile(RERUN_TIME_BOUND, re.IGNORECASE),
                         "the rerun paragraph sets no time limit on the rerun")
        self.assertTrue(sentences_with(self.rerun_paragraph(), *RERUN_LIMIT.values()),
                        "no sentence in the rerun paragraph sets the limit at 60 seconds or the command's normal run "
                        "time if longer")

    def test_a_rerun_that_reaches_its_limit_leads_to_dispatching_the_investigator(self):
        self.assertTrue(sentences_with(self.rerun_paragraph(), LIMIT_REACHED, r"\bdispatch\w*\b"),
                        "no sentence in the rerun paragraph says to dispatch when the rerun reaches its limit")

    def test_a_cause_settled_by_reading_the_files_or_the_rerun_is_reported_instead_of_dispatched(self):
        settled = sentences_around(self.rerun_paragraph(), CAUSE_SETTLED, following=1)
        self.assertTrue(settled, "no sentence in the rerun paragraph says that reading the files or the rerun can "
                                 "settle the cause")
        self.assert_terms(settled, SETTLED_CAUSE)

    def test_the_timeout_is_handed_over_as_an_observed_fact(self):
        self.assertTrue(sentences_with(self.rerun_paragraph(), LIMIT_REACHED, FACT),
                        "no sentence in the rerun paragraph hands the timeout over as a fact")

    def test_rerun_paragraph_says_to_dispatch_the_investigator_without_rerunning_otherwise(self):
        otherwise = [text for text in sentences(self.rerun_paragraph())
                     if re.search(RERUN_OTHERWISE, text, re.I) and re.search(r"\bdispatch\w*\b", text, re.I)]
        self.assertTrue(otherwise, "no sentence in the rerun paragraph says to dispatch when the rerun is not allowed")

    def test_rerun_paragraph_rules_out_a_further_rerun_once_it_dispatches_the_investigator(self):
        self.assertTrue(forbids_a_further_rerun(self.rerun_paragraph()),
                        "the rerun paragraph does not rule out a further rerun when it dispatches the investigator")

    def stop_paragraph(self):
        paragraph = paragraph_containing(self.boundary(), STOP_SIGNAL_SENTENCE)
        self.assertTrue(paragraph, "no paragraph in the section calls a hook or tool message a stop signal")
        return paragraph

    def test_section_treats_a_hook_or_tool_message_as_a_stop_signal_and_says_to_reread_instead_of_retrying(self):
        self.assert_terms(self.stop_paragraph(), STOP_SIGNAL)

    def trigger_sentences(self):
        triggers = stop_signal_triggers(self.stop_paragraph())
        self.assertTrue(triggers, "no sentence in the stop-signal paragraph makes a message a stop signal")
        return triggers

    def test_stop_signal_trigger_includes_a_message_that_names_the_coordinator_boundary(self):
        named = [text for text in self.trigger_sentences() if re.search(MESSAGE_NAMES_BOUNDARY, text, re.I)]
        self.assertTrue(named, "no stop-signal sentence makes a message that names the coordinator boundary a "
                               "stop signal")

    def test_stop_signal_trigger_keeps_a_message_that_asks_you_to_delegate(self):
        asked = [text for text in self.trigger_sentences() if DELEGATION_REQUEST.search(text)]
        self.assertTrue(asked, "no stop-signal sentence makes a message that asks you to delegate a stop signal")

    def test_stop_signal_trigger_no_longer_includes_a_message_that_names_a_skill(self):
        # The denial of an instruction-file edit on the main thread names the skill-authoring skill. It is not a stop
        # signal, so naming a skill cannot be what makes a message one.
        named = [text for text in self.trigger_sentences() if re.search(NAMES_A_SKILL, text, re.IGNORECASE)]
        self.assertEqual(named, [], "a stop-signal sentence still makes a message that names a skill a stop signal")

    def test_stop_signal_paragraph_is_addressed_to_the_coordinator_outside_its_trigger(self):
        # An assigned test writer or implementer that loaded the skill reads its routine "read the guide, then retry"
        # denial as a stop signal unless the paragraph says whom it addresses. The coordinator boundary in the trigger
        # names the coordinator too, so it does not count as the address.
        self.assertRegex(outside_the_trigger(self.stop_paragraph()), re.compile(r"\bcoordinator\b", re.IGNORECASE))

    def test_stop_signal_paragraph_exempts_a_message_that_only_gates_a_dispatch_and_says_to_dispatch(self):
        exemptions = [text for text in sentences(self.stop_paragraph()) if is_dispatch_exemption(text)]
        self.assertEqual(len(exemptions), 1, "expected one sentence that exempts a dispatch gate from the stop signal")

    def boundary_paragraph(self, number):
        found = paragraphs(self.boundary())
        self.assertGreaterEqual(len(found), number, f"the section has no paragraph {number}")
        return found[number - 1]

    def test_first_paragraph_states_the_explicit_user_request_exception_once_beside_the_no_write_rule(self):
        rule, exception = no_write_rule_and_exception(self.boundary_paragraph(1))
        self.assertTrue(rule, "the first paragraph has no sentence that says the coordinator writes no file")
        self.assertEqual(len(exception), 1, "expected one sentence in the first paragraph that states the user's "
                                            f"request, found {len(exception)}")
        self.assert_terms(sentences(self.boundary_paragraph(1))[exception[0]], USER_REQUEST_TERMS)
        self.assertLessEqual(abs(exception[0] - rule[0]), 2, "the exception is not beside the no-write rule")

    def test_the_explicit_user_request_exception_has_one_home_in_the_first_paragraph(self):
        homes = exception_homes(self.boundary())
        self.assertEqual(homes, [1], f"expected the user's request once, in paragraph 1; found paragraphs {homes}")

    def test_stop_signal_paragraph_refers_back_to_the_exception_stated_above(self):
        # Proxy for "refers back": the paragraph says "above", "exception" or the like. It must not restate the user's
        # request itself, which the previous test pins for every paragraph after the first.
        self.assertRegex(self.stop_paragraph(), re.compile(BACK_REFERENCE, re.IGNORECASE),
                         "the stop-signal paragraph does not refer back to the exception stated in the first paragraph")

    def test_write_rule_covers_a_file_made_through_any_tool_or_command_and_says_so_once_in_paragraph_1_or_2(self):
        homes = paragraph_numbers(self.boundary(), extends_the_write_rule_to_any_tool_or_command)
        self.assertEqual(len(homes), 1, "expected one sentence in the section that covers a file the coordinator "
                                        f"creates or edits through any tool or command, found {len(homes)}")
        self.assertIn(homes[0], (1, 2), f"the any-tool-or-command rule sits in paragraph {homes[0]}")

    def test_routine_git_moves_verification_and_publication_commands_are_kept_once_in_paragraph_1_or_2(self):
        homes = paragraph_numbers(self.boundary(), mentions_routine_git_moves)
        self.assertEqual(len(homes), 1,
                         f"expected one sentence in the section about routine Git moves, found {len(homes)}")
        self.assertIn(homes[0], (1, 2), f"the routine commands sentence sits in paragraph {homes[0]}")

    def test_routine_commands_sentence_names_the_three_kinds_and_the_files_they_write(self):
        sentence = sentences_from(self.boundary(), ROUTINE_MOVES)
        self.assertTrue(sentence, "no sentence in the section names routine Git moves")
        self.assert_terms(sentence, ROUTINE_COMMANDS)

    def test_the_any_tool_or_command_rule_and_the_routine_commands_share_one_paragraph(self):
        rule = paragraph_numbers(self.boundary(), extends_the_write_rule_to_any_tool_or_command)
        routine = paragraph_numbers(self.boundary(), mentions_routine_git_moves)
        self.assertTrue(rule and routine, "the section lacks the any-tool-or-command rule or the routine commands")
        self.assertEqual(set(rule), set(routine),
                         f"the rule is in paragraph {rule} and the routine commands in paragraph {routine}")

    def test_section_lists_instruction_files_among_the_files_the_coordinator_must_not_write(self):
        # The same sentence the categories test anchors on, so the new category sits in the list that the first
        # paragraph's exception follows.
        listing = sentences_from(self.boundary(), NO_WRITE)
        self.assertTrue(listing, "no sentence in the section says the coordinator writes no file")
        self.assertRegex(listing, re.compile(INSTRUCTION_FILES, re.IGNORECASE),
                         "the sentence that lists the files the coordinator writes none of omits instruction files")

    def test_the_user_request_exception_covers_instruction_files_without_a_second_statement_of_it(self):
        paragraph = self.boundary_paragraph(1)
        named = [at for at, text in enumerate(sentences(paragraph)) if re.search(INSTRUCTION_FILES, text, re.I)]
        self.assertTrue(named, "the first paragraph never names instruction files")
        _, exception = no_write_rule_and_exception(paragraph)
        self.assertEqual(len(exception), 1,
                         f"expected the user's request once in the first paragraph, found {len(exception)}")
        self.assertLessEqual(named[0], exception[0], "instruction files are named after the exception, so it does "
                                                     "not cover them")
        self.assertEqual(exception_homes(self.boundary()), [1])


class UnassignedAgentTests(TextAssertions):
    """An agent that was not assigned a role is the coordinator, and SKILL.md says so to the agent that reads it.

    Two places say it, each in a sentence of its own: "Choose the task", which links the Coordinator boundary, and the
    first sentence of the boundary section's first paragraph, which makes the section address the reader. Existing
    tests already keep the section at three paragraphs, SKILL.md within its line limit and the user's request stated
    once. Those that name "guard" below hold on the starting text and must keep holding.

    The "Choose the task" sentence cannot be a new routing bullet: the routing tests count four items besides the
    investigator's route and pin three of them byte for byte.
    """

    def choose_lines(self):
        lines = section_lines(read(SKILL), CHOOSE_TITLE)
        self.assertTrue(lines, "SKILL.md has no '## Choose the task' section")
        return lines

    def unassigned_sentences(self):
        """The sentences of 'Choose the task' that tell you that you are the coordinator when you were not assigned."""
        return [text for text in section_sentences(self.choose_lines()) if not unassigned_agent_problems(text)]

    def boundary_paragraphs(self):
        found = paragraphs("\n".join(section_lines(read(SKILL), BOUNDARY_TITLE)))
        self.assertTrue(found, "SKILL.md has no '## Coordinator boundary' section")
        return found

    def opening_sentence(self):
        return sentences(self.boundary_paragraphs()[0])[0]

    def test_choose_the_task_tells_an_unassigned_agent_that_it_is_the_coordinator(self):
        self.assertTrue(self.unassigned_sentences(),
                        "no sentence in 'Choose the task' tells you that you are the coordinator when you were not "
                        "assigned a role: it needs the word you, a statement that you are the coordinator and the "
                        "condition that you were not assigned a role, and it must name no specific role")

    def test_choose_the_task_links_the_coordinator_boundary_from_the_unassigned_agent_sentence(self):
        linked = [text for text in self.unassigned_sentences() if links_the_coordinator_boundary(text)]
        self.assertTrue(linked, "no sentence in 'Choose the task' that tells an unassigned agent it is the "
                                f"coordinator links #{BOUNDARY_ANCHOR}")

    def test_the_boundary_section_opens_by_telling_an_unassigned_reader_that_you_are_the_coordinator(self):
        opening = self.opening_sentence()
        self.assertEqual(unassigned_agent_problems(opening), [],
                         f"the first sentence of the Coordinator boundary section is not the statement that you are "
                         f"the coordinator unless you were assigned a role: {opening!r}")

    def test_guard_unassigned_sentences_do_not_restate_the_user_request_exception(self):
        # The exception has one home, in paragraph 1 after the no-write rule. exception_homes scans only the boundary
        # section, so the other places the role statement can go need their own check.
        restated = [text for text in section_sentences(self.choose_lines()) if states_the_user_request_exception(text)]
        self.assertEqual(restated, [], "'Choose the task' states the user's request exception")
        self.assertFalse(states_the_user_request_exception(self.opening_sentence()),
                         "the opening sentence of the boundary section states the user's request exception; "
                         "paragraph 1 states it once, beside the no-write rule")

    def test_guard_unassigned_opening_paragraph_has_no_rerun_or_stop_signal(self):
        found = RERUN_OR_STOP_SIGNAL.search(self.boundary_paragraphs()[0])
        self.assertIsNone(found, "paragraph 1 of the boundary section contains "
                                 f"{found and found.group()!r}, which belongs to paragraph 2 or 3")


class RoutingTests(TextAssertions):
    """The routing item for a failure of unknown cause hands the coordinator to the dispatch, not to the procedure.

    investigate-defect.md is written for the investigator. Two places link it: the Coordinator boundary section, as the
    procedure the dispatched investigator follows, and one sentence in "Choose the task" that is addressed to the
    assigned investigator. The coordinator's part of its routing item links neither, so it cannot send the coordinator
    there to investigate. The investigator's sentence may sit in the coordinator's bullet, in a bullet of its own or in
    a plain paragraph of the section, but it must be a sentence of its own that does not name the coordinator.
    """

    def trigger_item(self):
        """The coordinator's routing item, without any sentence that routes the assigned investigator."""
        others = [item for item in routing_items() if item not in UNCHANGED_ROUTES and not is_investigator_route(item)]
        self.assertEqual(len(others), 1, "expected exactly one routing item for the coordinator besides the three "
                                         "unchanged ones and a bullet that only routes the assigned investigator")
        return without_route_sentences(others[0])

    def test_routing_list_has_four_items_and_at_most_one_more_for_the_assigned_investigator(self):
        items = routing_items()
        routes = [item for item in items if is_investigator_route(item)]
        self.assertLessEqual(len(routes), 1, "expected at most one routing item for the assigned investigator")
        self.assertEqual(len(items) - len(routes), 4)

    def test_the_coding_design_and_review_routing_items_are_unchanged(self):
        self.assertEqual([item for item in routing_items() if item in UNCHANGED_ROUTES], UNCHANGED_ROUTES)

    def test_routing_list_no_longer_has_the_item_that_sends_the_coordinator_to_the_investigation_procedure(self):
        self.assertNotIn(REPLACED_ROUTE, routing_items())

    def test_routing_item_for_a_failure_of_unknown_cause_is_a_bold_label_bullet_like_the_other_items(self):
        self.assertRegex(self.trigger_item(), BOLD_LABEL_BULLET)

    def test_routing_item_for_a_failure_of_unknown_cause_addresses_the_coordinator(self):
        # The item names its reader in its own prose. The words of a link do not count, so "[coordinator boundary]"
        # alone cannot stand in for it: SKILL.md says "Assigned agents perform only their role", and an item that
        # names no role could be read by any assigned agent.
        self.assertTrue(names_the_coordinator(self.trigger_item()),
                        "the item never says the coordinator outside the text of its links")

    def test_routing_item_for_a_failure_of_unknown_cause_states_only_the_short_trigger(self):
        item = self.trigger_item()
        self.assert_terms(item, ROUTE_TRIGGER)
        self.assertNotRegex(item, re.compile(BOUNDARY_STEPS, re.IGNORECASE), "the full trigger belongs to the boundary")

    def test_routing_item_sends_the_coordinator_to_the_dispatch_of_the_defect_investigator(self):
        item = self.trigger_item()
        self.assertRegex(item, re.compile(DISPATCH_INVESTIGATOR, re.IGNORECASE),
                         "the item does not name dispatching the defect investigator")
        self.assertIn((SKILL, BOUNDARY_ANCHOR), relative_links(item, SKILL),
                      f"the item does not link #{BOUNDARY_ANCHOR}")

    def test_routing_item_does_not_link_the_investigation_reference(self):
        self.assertNotIn(INVESTIGATE_DEFECT, linked_files(self.trigger_item(), SKILL))

    def test_routing_item_does_not_tell_the_coordinator_to_follow_the_investigation_procedure_itself(self):
        self.assertNotRegex(self.trigger_item(), re.compile(FOLLOW_INVESTIGATION, re.IGNORECASE))

    def test_skill_md_links_the_investigation_reference_only_from_the_boundary_section_and_the_investigator_route(self):
        text = read(SKILL)

        def links_in(body):
            return [path for path, _ in relative_links(body, SKILL)].count(INVESTIGATE_DEFECT)

        in_boundary = links_in("\n".join(section_lines(text, BOUNDARY_TITLE)))
        in_route = sum(links_in(sentence) for sentence in route_sentences(section_lines(text, CHOOSE_TITLE)))
        self.assertEqual(links_in(text), in_boundary + in_route,
                         "SKILL.md links investigate-defect.md from outside the Coordinator boundary section "
                         "and the assigned investigator's route in 'Choose the task'")
        self.assertEqual(in_boundary, 1, "the Coordinator boundary section must link investigate-defect.md once")
        self.assertEqual(in_route, 1, "'Choose the task' must link investigate-defect.md once, in the text for the "
                                      "assigned defect investigator")

    def test_choose_the_task_routes_the_assigned_defect_investigator_to_the_investigation_reference(self):
        linking = linking_sentences(section_lines(read(SKILL), CHOOSE_TITLE))
        self.assertTrue(linking, "no text in 'Choose the task' links investigate-defect.md for the assigned "
                                 "investigator")
        for sentence in linking:
            self.assertRegex(without_link_text(sentence), re.compile(INVESTIGATOR_READER, re.IGNORECASE),
                             "a sentence that links investigate-defect.md does not name the investigator outside "
                             "its links")
            self.assertFalse(names_the_coordinator(sentence),
                             "a sentence that links investigate-defect.md names the coordinator, so it is not "
                             "addressed to the assigned investigator alone")


class DescriptionTests(unittest.TestCase):
    def description(self):
        description = frontmatter(read(SKILL)).get("description", "")
        self.assertTrue(description, "SKILL.md has no frontmatter description")
        return description

    def test_description_triggers_on_diagnosing_a_job_test_deployment_or_running_system_that_fails_or_hangs(self):
        self.assertTrue(sentences_with(self.description(), DIAGNOSING, *DIAGNOSING_TERMS.values()),
                        "no sentence in the description covers diagnosing a job, test, deployment or running system "
                        "that fails or hangs")

    def test_description_lists_the_coding_tasks_in_a_sentence_without_the_diagnosing_clause(self):
        listing = sentences_from(self.description(), CODING_TASK_LIST)
        self.assertTrue(listing, "no sentence in the description lists the coding tasks")
        self.assertNotRegex(listing, re.compile(DIAGNOSING, re.IGNORECASE),
                            "the list of coding tasks still contains the diagnosing clause")

    def test_description_keeps_the_sentence_for_projects_that_require_separate_agents(self):
        self.assertTrue(" ".join(self.description().split()).endswith(DESCRIPTION_SEPARATE_AGENTS))

    def test_description_stays_within_the_skill_description_limit(self):
        self.assertLessEqual(len(self.description()), DESCRIPTION_LIMIT)

    def test_frontmatter_keeps_the_skill_name_and_its_existing_trigger(self):
        fields = frontmatter(read(SKILL))
        self.assertEqual(fields["name"], "independent-implementation")
        self.assertIn("any coding task", fields["description"])


class RoleIndependenceReferenceTests(TextAssertions):
    def opening(self):
        paragraph = first_paragraph(section_lines(read(IMPLEMENT_BEHAVIOR), ROLE_RULE_TITLE))
        self.assertTrue(paragraph, "implement-behavior.md has no text under '## Keep the coding roles independent'")
        return paragraph

    def test_opening_paragraph_points_to_the_coordinator_boundary_with_a_working_link(self):
        self.assertIn((SKILL, BOUNDARY_ANCHOR), relative_links(self.opening(), IMPLEMENT_BEHAVIOR))
        self.assertIn(BOUNDARY_ANCHOR, anchors(read(SKILL)))

    def test_opening_paragraph_no_longer_restates_the_coordinator_exception_to_the_no_write_rule(self):
        # Proxy for "no longer restates the rule in full". The exception clause ("Except for the coordinator steps
        # in Prepare a handoff") is the part of the base text that says what the coordinator may write; the
        # assignment of files to a coding role stays here as the rule the boundary section links to. A paraphrase
        # that drops the clause and the link cannot be told from a deliberate rewrite, so it needs a review.
        opening = self.opening()
        self.assertNotIn("except for the coordinator steps", " ".join(opening.lower().split()))
        self.assertNotIn((ENGINEERING_ROLES, "prepare-a-handoff"), relative_links(opening, IMPLEMENT_BEHAVIOR))

    def test_section_keeps_which_role_receives_which_kind_of_file(self):
        text = " ".join(" ".join(section_lines(read(IMPLEMENT_BEHAVIOR), ROLE_RULE_TITLE)).lower().split())
        self.assertRegex(text, r"harness[^.]*\btest writer\b")
        self.assertRegex(text, r"\bprobe[^.]*\b(?:implementer|fixer)\b")


class RuleHomeTests(TextAssertions):
    def test_no_plugin_text_leaves_version_bumps_or_regenerated_files_with_the_coordinator(self):
        orphans = [f"{name}: {text}" for name, text in generated_change_sentences() if not names_a_coding_role(text)]
        self.assertEqual(orphans, [])

    def test_plugin_text_assigns_version_bumps_and_regenerated_files_to_a_named_coding_role(self):
        assigned = " ".join(text for _, text in generated_change_sentences() if names_a_coding_role(text))
        for label, pattern in {"version bumps": r"version bumps?", "regenerated files": r"regenerated files?"}.items():
            with self.subTest(item=label):
                self.assertRegex(assigned, re.compile(pattern, re.IGNORECASE))

    def test_coordinator_keeps_routine_git_moves_verification_and_publication_commands(self):
        moves = [text for text in sentences("\n".join(prose_lines(read(ENGINEERING_ROLES))))
                 if "routine git moves" in text.lower()]
        self.assertEqual(len(moves), 1, "expected one sentence about routine Git moves in engineering-roles.md")
        self.assert_terms(moves[0], COORDINATOR_ROUTINE)

    def test_plugin_text_uses_publication_commands_as_the_one_term(self):
        other = [path.name for path in plugin_markdown() if re.search(r"\bpublication steps?\b", read(path), re.I)]
        self.assertEqual(other, [], "these files call publication commands 'publication steps'")


class SubstituteAssignmentTests(TextAssertions):
    """A substitute for a configured role needs the user's approval, and the coordinator cannot take the work itself."""

    def substitute_paragraph(self):
        paragraph = paragraph_containing("\n".join(section_lines(read(ENGINEERING_ROLES), ROLE_SELECTION_TITLE)),
                                         r"\bsubstitute\b")
        self.assertTrue(paragraph, "no paragraph under 'Select the configured role' covers a substitute assignment")
        return paragraph

    def test_substitute_paragraph_still_waits_for_approval_before_launching_or_handing_to_an_existing_worker(self):
        waiting = sentences_from(self.substitute_paragraph(), WAIT_FOR_APPROVAL)
        self.assertTrue(waiting, "no sentence in the paragraph waits for approval")
        self.assert_terms(waiting, WAIT_TERMS)

    def test_substitute_paragraph_does_not_let_the_coordinator_take_the_assignment_on_itself(self):
        self.assertNotRegex(self.substitute_paragraph(), re.compile(SELF_ASSIGNMENT, re.IGNORECASE),
                            "the paragraph still lets the coordinator take a substituted assignment on itself")


class SkillSizeTests(unittest.TestCase):
    def test_skill_md_stays_within_the_line_budget_for_a_file_loaded_on_every_invocation(self):
        self.assertLessEqual(len(read(SKILL).splitlines()), SKILL_LINE_LIMIT)


class ManifestTests(unittest.TestCase):
    def version(self, relative):
        return json.loads(read(ROOT / relative))["version"]

    def test_both_manifests_declare_the_same_version(self):
        self.assertEqual(self.version("plugin.json"), self.version(".claude-plugin/plugin.json"))


class PluginLinkTests(unittest.TestCase):
    def test_every_relative_link_in_the_plugin_markdown_resolves_to_a_file_and_heading(self):
        files = plugin_markdown()
        links = [target for path in files for target in link_targets(read(path))]
        self.assertIn(SKILL, files)
        self.assertGreater(len(links), 40, "the link scan found too few links to be trusted")
        self.assertIn("references/engineering-roles.md#prepare-a-handoff", link_targets(read(SKILL)))
        self.assertEqual([problem for path in files for problem in broken_links(path)], [])


class EvaluationInputTests(unittest.TestCase):
    """A role input that includes a reference with a ../SKILL.md pointer must include the SKILL.md it points to.

    Both evaluation consumers are asked through their own code, so the check follows whatever they load.
    """

    def assert_inputs_resolve_skill_pointers(self, inputs):
        self.assertTrue(inputs, "the consumer produced no role inputs")
        for role, files in inputs.items():
            with self.subTest(role=role):
                self.assertEqual(skill_input_problems(files), [])

    def test_the_references_the_consumers_load_point_to_the_coordinator_boundary(self):
        for path in (IMPLEMENT_BEHAVIOR, ENGINEERING_ROLES):
            with self.subTest(reference=path.name):
                self.assertIn(BOUNDARY_ANCHOR, skill_anchors(read(path)))

    def test_every_engineering_eval_role_input_with_a_skill_pointer_also_includes_skill_md(self):
        self.assert_inputs_resolve_skill_pointers(engineering_eval_inputs())

    def test_every_prompt_eval_role_input_with_a_skill_pointer_also_includes_skill_md(self):
        self.assert_inputs_resolve_skill_pointers(prompt_eval_inputs())

    def test_every_engineering_eval_role_input_with_a_boundary_pointer_reference_includes_skill_md(self):
        self.assertEqual(roles_missing_skill_md(engineering_eval_inputs()), [])

    def test_every_prompt_eval_role_input_with_a_boundary_pointer_reference_includes_skill_md(self):
        self.assertEqual(roles_missing_skill_md(prompt_eval_inputs()), [])


class HelperTests(unittest.TestCase):
    """The helpers behind the checks must be able to fail: they report what is missing and ignore what is not text."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def document(self, name, text):
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_a_link_to_a_missing_file_is_reported(self):
        source = self.document("a.md", "# A\n\nSee [b](b.md).\n")
        self.assertEqual(broken_links(source), ["a.md: b.md points to a file that does not exist"])

    def test_a_link_to_a_heading_that_is_not_in_the_target_is_reported(self):
        self.document("b.md", "# B\n\n## Real heading\n")
        source = self.document("a.md", "See [x](b.md#real-heading) and [y](b.md#renamed-heading).\n")
        self.assertEqual(broken_links(source), ["a.md: b.md#renamed-heading points to a heading that does not exist"])

    def test_a_same_file_anchor_with_no_heading_is_reported(self):
        source = self.document("a.md", "## Present\n\n[here](#present) and [gone](#absent)\n")
        self.assertEqual(broken_links(source), ["a.md: #absent points to a heading that does not exist"])

    def test_links_to_existing_files_headings_directories_and_external_urls_pass(self):
        (self.folder / "sub").mkdir()
        self.document("sub/c.py", "pass\n")
        self.document("b.md", "## Prepare a handoff\n")
        source = self.document("a.md", "[1](b.md#prepare-a-handoff) [2](sub/c.py) [3](sub/) [4](https://x.org/y#z)\n")
        self.assertEqual(broken_links(source), [])

    def test_links_and_headings_inside_code_are_ignored(self):
        self.document("b.md", "# B\n\n```sh\n# a shell comment\n```\n")
        text = "`[no](missing.md)`\n\n```\n[no](missing.md)\n```\n\n[a](b.md#b) [c](b.md#a-shell-comment)\n"
        source = self.document("a.md", text)
        self.assertEqual(broken_links(source), ["a.md: b.md#a-shell-comment points to a heading that does not exist"])

    def test_a_repeated_heading_gets_numbered_anchors(self):
        self.assertEqual(anchors("## Notes\n\n## Notes\n\n## Notes\n"), {"notes", "notes-1", "notes-2"})

    def test_anchors_follow_the_github_slug_rules(self):
        self.assertEqual(slug("Keep the coding roles independent"), "keep-the-coding-roles-independent")
        self.assertEqual(slug("Don't `use` this, [really](x.md) (ok)?"), "dont-use-this-really-ok")

    def test_wrapped_and_quoted_frontmatter_values_are_read_whole(self):
        text = "---\nname: x\ndescription: first part\n  second part\nother: 'quoted'\n---\n\n# Body\n"
        self.assertEqual(frontmatter(text), {"name": "x", "description": "first part second part", "other": "quoted"})

    def test_a_role_input_that_links_skill_md_without_including_it_is_reported(self):
        files = {"engineering-roles.md": "See [x](../SKILL.md#coordinator-boundary).", "review.md": "No pointer."}
        self.assertEqual(skill_input_problems(files), [
            "engineering-roles.md link ../SKILL.md but the input does not include SKILL.md",
        ])

    def test_a_role_input_is_accepted_when_it_includes_skill_md_with_the_linked_heading(self):
        files = {"engineering-roles.md": "See [x](../SKILL.md#coordinator-boundary).", "SKILL.md": "## Boundary\n"}
        self.assertEqual(skill_input_problems(files), ["SKILL.md has no heading for #coordinator-boundary"])
        files["SKILL.md"] = "---\nname: x\n---\n\n## Coordinator boundary\n"
        self.assertEqual(skill_input_problems(files), [])
        self.assertEqual(skill_input_problems({"review.md": "No pointer."}), [])

    def test_a_role_with_a_pointer_reference_and_no_skill_md_is_reported_by_role(self):
        inputs = {
            "coordinator": {"implement-behavior.md": "text", "review.md": "text"},
            "acceptance-author": {"engineering-roles.md": "text"},
            "designer": {"engineering-roles.md": "text", "SKILL.md": "text"},
            "reviewer": {"review.md": "text"},
        }
        self.assertEqual(roles_missing_skill_md(inputs), ["acceptance-author", "coordinator"])

    def test_prompt_sections_are_read_back_by_their_file_headers(self):
        prompt = ("Evaluate.\n\n--- a.md ---\nA text\n\n"
                  "--- ../SKILL.md ---\n---\nname: x\n---\nS text\n\nAssignment:\nB\n")
        self.assertEqual(prompt_files(prompt), {"a.md": "A text", "SKILL.md": "---\nname: x\n---\nS text"})

    def test_a_coding_role_must_be_named_and_a_boundary_link_does_not_name_one(self):
        link = "under the [coordinator boundary](../SKILL.md#coordinator-boundary)"
        self.assertFalse(names_a_coding_role(f"Assign version bumps to someone {link}."))
        self.assertFalse(names_a_coding_role(f"Assign version bumps to a coding role {link}."))
        self.assertTrue(names_a_coding_role(f"Assign version bumps to the implementer or fixer {link}."))
        self.assertTrue(names_a_coding_role("Give the file to the test writer."))

    def test_the_coordinator_is_named_by_the_prose_and_not_by_the_text_or_target_of_a_link(self):
        self.assertTrue(names_the_coordinator("- **Failure.** The coordinator dispatches the investigator."))
        self.assertTrue(names_the_coordinator(
            "- **Failure.** The coordinator dispatches it under the [boundary](#coordinator-boundary)."))
        self.assertFalse(names_the_coordinator("- **Failure.** See the [coordinator boundary](#boundary)."))
        self.assertFalse(names_the_coordinator("- **Failure.** See the [boundary](#coordinator-boundary)."))
        self.assertFalse(names_the_coordinator("- **Failure.** Dispatch it under the [coordinator boundary](#a)."))

    def test_link_text_and_target_are_removed_together_and_the_words_around_the_link_stay(self):
        self.assertEqual(without_link_text("See [the boundary](#b) and [more](x.md#y), then stop."),
                         "See  and , then stop.")
        self.assertEqual(without_link_text("A [bracket] and (paren), no link."), "A [bracket] and (paren), no link.")

    def test_blocks_are_bullets_and_plain_paragraphs_with_wrapped_lines_joined(self):
        lines = ["Intro line one", "wraps.", "", "- **A.** First", "  wraps on.", "- **B.** Second.", "", "Closing."]
        self.assertEqual(blocks(lines),
                         ["Intro line one wraps.", "- **A.** First wraps on.", "- **B.** Second.", "Closing."])
        self.assertEqual(blocks(["", "  "]), [])

    def test_an_investigator_route_links_the_reference_and_names_the_investigator_but_not_the_coordinator(self):
        link = "[investigation procedure](references/investigate-defect.md)"
        routes = [
            f"If you are the assigned defect investigator, follow the {link}.",
            f"- **Assigned defect investigator.** Follow the {link}.",
        ]
        not_routes = {
            "no link": "If you are the assigned defect investigator, investigate it.",
            "another link": "If you are the assigned defect investigator, follow the [design](delegate-design.md).",
            "no reader": f"- **Assigned defect investigation.** Follow the {link}.",
            "reader only in link text": "Assigned agents follow the "
                                        "[defect investigator procedure](references/investigate-defect.md).",
            "names the coordinator": f"The coordinator hands the defect investigator the {link}.",
            "the trigger with a link": "- **Delegated defect investigation.** The coordinator dispatches the defect "
                                       f"investigator, who follows the {link}.",
        }
        for text in routes:
            with self.subTest(route=text):
                self.assertTrue(is_investigator_route(text))
        for name, text in not_routes.items():
            with self.subTest(not_a_route=name):
                self.assertFalse(is_investigator_route(text))

    def test_the_route_sentences_of_a_section_are_told_from_the_coordinators_part_of_a_bullet(self):
        link = "[procedure](references/investigate-defect.md)"
        trigger = ("- **Delegated.** The coordinator dispatches the defect investigator under the "
                   "[coordinator boundary](#coordinator-boundary).")
        route = f"An assigned defect investigator follows the {link}."
        lines = ["Read the request.", "", "- **Coding.** Follow the [procedure](references/implement-behavior.md).",
                 f"{trigger} {route}", "", f"An aside: `{link}` is code."]
        self.assertEqual(linking_sentences(lines), [route])
        self.assertEqual(route_sentences(lines), [route])
        self.assertEqual(without_route_sentences(f"{trigger} {route}"), trigger)
        self.assertEqual(linking_sentences(["Nothing here."]), [])
        # One sentence that gives the coordinator the link is not a route, and it stays in the coordinator's part.
        mixed = f"- **Delegated.** The coordinator dispatches the defect investigator, who follows the {link}."
        self.assertEqual(linking_sentences([mixed]), [mixed])
        self.assertEqual(route_sentences([mixed]), [])
        self.assertEqual(without_route_sentences(mixed), mixed)

    def test_a_sentence_states_the_user_request_exception_when_it_names_the_user_and_what_they_asked(self):
        for text in ("Unless the user explicitly asked you to make that edit yourself.",
                     "Make the edit only if the user asked for it.",
                     "Edit it when the user instructs you to."):
            with self.subTest(states=text):
                self.assertTrue(states_the_user_request_exception(text))
        for text in ("Reread this section, unless the exception above applies.",
                     "Reread this section, unless the user-request exception above applies.",
                     "Treat a message that asks you to delegate as a stop signal.",
                     "The user reviews the result."):
            with self.subTest(does_not_state=text):
                self.assertFalse(states_the_user_request_exception(text))

    def test_the_user_request_exception_is_located_by_paragraph_and_by_sentence_in_the_section(self):
        rule = "It writes no file that runs anything, however small."
        inline = ("It writes no file that runs anything, unless the user explicitly asked it to make that edit or "
                  "investigate itself.")
        after = " Edit it yourself only if the user explicitly asked you to."
        restated = "As coordinator, treat a hook message as a stop signal. Reread this section, unless the user asked."
        back = ("As coordinator, treat a hook message as a stop signal. "
                "Reread this section, unless the exception above applies.")
        self.assertEqual(no_write_rule_and_exception(f"Reads files. {inline} Assign each to a role."), ([1], [1]))
        self.assertEqual(no_write_rule_and_exception(f"Reads files. {rule} Assign each to a role.{after}"), ([1], [3]))
        self.assertEqual(no_write_rule_and_exception(f"Reads files. {rule} Assign each to a role."), ([1], []))
        self.assertEqual(exception_homes(f"Reads files. {inline}\n\nRerun it once.\n\n{back}"), [1])
        self.assertEqual(exception_homes(f"Reads files. {rule}\n\nRerun it once.\n\n{restated}"), [3])
        self.assertEqual(exception_homes(f"Reads files. {inline}\n\nRerun it once.\n\n{restated}"), [1, 3])
        missing = [label for label, pattern in USER_REQUEST_TERMS.items() if not re.search(pattern, inline, re.I)]
        self.assertEqual(missing, [])

    def test_a_reference_back_to_the_exception_is_told_from_the_old_restatement_of_it(self):
        for text in ("Reread this section, unless the exception above applies.",
                     "Reread this section, unless the first paragraph allows the edit.",
                     "Reread this section, unless paragraph 1 allows the edit.",
                     "Reread this section, unless the previous paragraph's exception applies.",
                     "Reread this section, except as an earlier paragraph allows."):
            with self.subTest(refers_back=text):
                self.assertRegex(text, re.compile(BACK_REFERENCE, re.IGNORECASE))
        restated = "Reread this section, unless the user explicitly asked you to make that edit yourself."
        self.assertNotRegex(restated, re.compile(BACK_REFERENCE, re.IGNORECASE))

    def test_a_substitute_rule_that_hands_the_work_to_the_coordinator_is_told_from_one_that_does_not(self):
        waits = "Wait for approval before launching a substitute or handing the assignment to an existing worker."
        loophole = ("Wait for approval before launching, handing the assignment to an existing worker or taking it "
                    "on yourself.")
        for text in (loophole, "The coordinator takes it on itself.", "Take it on myself."):
            with self.subTest(self_assignment=text):
                self.assertRegex(text, re.compile(SELF_ASSIGNMENT, re.IGNORECASE))
        for text in (waits, "Observe the same rule when resuming an assignment or delegating it again."):
            with self.subTest(no_self_assignment=text):
                self.assertNotRegex(text, re.compile(SELF_ASSIGNMENT, re.IGNORECASE))

        def covers_both(text):
            sentence = sentences_from(text, WAIT_FOR_APPROVAL)
            return bool(sentence) and all(re.search(term, sentence, re.I) for term in WAIT_TERMS.values())

        self.assertTrue(covers_both(waits))
        self.assertTrue(covers_both(loophole))
        for text in ("Wait for approval before launching a substitute.",
                     "Wait for approval before handing the assignment to an existing worker.",
                     "Launch a substitute or hand the assignment to an existing worker."):
            with self.subTest(leaves_something_out=text):
                self.assertFalse(covers_both(text))

    def test_a_dispatch_that_rules_out_a_further_rerun_is_told_from_one_that_does_not(self):
        paragraph = ("Rerun the failing command once. Otherwise, dispatch the defect investigator{ruling} with a "
                     "bounded handoff of observed facts.{after} Run no further experiment variants yourself.")
        in_the_sentence = paragraph.format(ruling=" without a further rerun,", after="")
        in_the_next_sentence = paragraph.format(ruling="", after=" Do no further reruns.")
        self.assertTrue(forbids_a_further_rerun(in_the_sentence))
        self.assertTrue(forbids_a_further_rerun(in_the_next_sentence))
        # "no further experiment variants" is another rule, and a ban that comes before the dispatch is not tied to it.
        self.assertFalse(forbids_a_further_rerun(paragraph.format(ruling="", after="")))
        self.assertFalse(forbids_a_further_rerun("Rerun it without a further delay. Dispatch the defect investigator."))
        self.assertFalse(forbids_a_further_rerun("Take no further rerun now. Read the output. Skim it. Dispatch the "
                                                 "defect investigator. Write the handoff."))

    def test_a_dispatch_exemption_names_dispatch_denies_the_stop_signal_and_meets_the_precondition(self):
        gate = "A message that only gates dispatch is not a stop signal, so meet its precondition and dispatch."
        self.assertTrue(is_dispatch_exemption(gate))
        self.assertFalse(is_dispatch_exemption("Treat a hook message as a stop signal and do not dispatch."))
        self.assertFalse(is_dispatch_exemption("Reread this section instead of meeting the message's precondition."))
        self.assertFalse(is_dispatch_exemption(gate.replace("dispatch", "send")))
        self.assertFalse(is_dispatch_exemption(gate + " The user asked for it."))

    def test_a_stop_signal_trigger_is_a_sentence_that_makes_a_message_a_stop_signal_and_not_one_that_denies_it(self):
        paragraph = ("As coordinator, treat a hook or tool message that asks you to delegate or names the "
                     "[coordinator boundary](#coordinator-boundary) as a stop signal. Reread this section instead of "
                     "retrying. A message that only gates dispatching an agent is not a stop signal, so dispatch.")
        self.assertEqual(stop_signal_triggers(paragraph), [paragraph.split(". ")[0] + "."])
        denial = "Reread this section. A message that names a skill is not a stop signal."
        self.assertEqual(stop_signal_triggers(denial), [])

    def test_a_trigger_names_the_coordinator_boundary_or_a_skill_and_the_old_trigger_names_only_the_skill(self):
        old = ("As coordinator, treat a hook or tool message that names this skill or asks you to delegate as a "
               "stop signal.")
        new = ("As coordinator, treat a hook or tool message that asks you to delegate or names the coordinator "
               "boundary as a stop signal.")
        linked = ("As coordinator, treat a message that names the [coordinator boundary](#coordinator-boundary) as a "
                  "stop signal.")
        for text in (new, linked):
            with self.subTest(names_the_boundary=text):
                self.assertRegex(text, re.compile(MESSAGE_NAMES_BOUNDARY, re.IGNORECASE))
                self.assertNotRegex(text, re.compile(NAMES_A_SKILL, re.IGNORECASE))
        self.assertNotRegex(old, re.compile(MESSAGE_NAMES_BOUNDARY, re.IGNORECASE))
        for text in (old, "A message that names the skill-authoring skill is a stop signal.",
                     "Treat a message that names a skill as a stop signal."):
            with self.subTest(names_a_skill=text):
                self.assertRegex(text, re.compile(NAMES_A_SKILL, re.IGNORECASE))
        # Saying where the coordinator boundary sits, as a hook message does, does not name a skill as the trigger.
        for text in ("A message that names the coordinator boundary in this skill is a stop signal.",
                     "The coordinator boundary in the independent-implementation skill says when to delegate."):
            with self.subTest(does_not_name_a_skill=text):
                self.assertNotRegex(text, re.compile(NAMES_A_SKILL, re.IGNORECASE))

    def test_the_coordinator_is_addressed_outside_the_trigger_and_not_by_a_trigger_that_names_the_boundary(self):
        trigger = "Treat a hook message that asks you to delegate or names the coordinator boundary as a stop signal."
        self.assertNotRegex(outside_the_trigger(trigger), re.compile(r"\bcoordinator\b", re.IGNORECASE))
        self.assertRegex(outside_the_trigger("As coordinator, " + trigger[0].lower() + trigger[1:]),
                         re.compile(r"\bcoordinator\b", re.IGNORECASE))

    def test_the_write_rule_for_any_tool_or_command_is_told_from_one_that_names_only_the_edit_tool(self):
        for text in ("It writes no file through any tool or command, however small.",
                     "The boundary covers every file the coordinator creates or edits with any command.",
                     "A file you write with any tool is covered."):
            with self.subTest(covers=text):
                self.assertTrue(extends_the_write_rule_to_any_tool_or_command(text))
        for text in ("It writes no file with the Edit tool.",
                     "As coordinator, treat a hook or tool message that asks you to delegate as a stop signal.",
                     "It runs any command that reads a file.",
                     "It creates nothing through any tool."):
            with self.subTest(does_not_cover=text):
                self.assertFalse(extends_the_write_rule_to_any_tool_or_command(text))

    def test_paragraph_numbers_locate_each_matching_sentence_and_the_routine_moves_are_told_from_other_commands(self):
        text = "One. Two routine Git moves.\n\nThree.\n\nFour. Five routine Git moves."
        self.assertEqual(paragraph_numbers(text, mentions_routine_git_moves), [1, 3])
        self.assertEqual(paragraph_numbers("Nothing here.", mentions_routine_git_moves), [])
        good = ("It may still run routine Git moves, verification commands and publication commands, even when those "
                "write files such as the build outputs they produce.")
        cases = {
            "good": good,
            "steps": good.replace("publication commands", "publication steps"),
            "no files": "It may still run routine Git moves, verification commands and publication commands.",
            "no builds": good.replace("the build outputs they produce", "what they produce"),
        }
        missing = {label: [name for name, pattern in ROUTINE_COMMANDS.items() if not re.search(pattern, sentence, re.I)]
                   for label, sentence in cases.items()}
        self.assertEqual(missing["good"], [])
        self.assertEqual(missing["steps"], ["publication commands"])
        self.assertEqual(missing["no files"], ["write", "files", "build outputs"])
        self.assertEqual(missing["no builds"], ["build outputs"])

    def test_instruction_files_are_named_as_a_category_of_file_and_not_as_any_file(self):
        for text in ("code, tests, probes and instruction files.", "Skills and other Instruction file text."):
            with self.subTest(names=text):
                self.assertRegex(text, re.compile(INSTRUCTION_FILES, re.IGNORECASE))
        for text in ("code, tests and configuration.", "Read the instruction before editing the files."):
            with self.subTest(does_not_name=text):
                self.assertNotRegex(text, re.compile(INSTRUCTION_FILES, re.IGNORECASE))

    def test_a_failure_kept_in_the_fix_procedure_is_told_from_an_unexpected_failure_of_unknown_cause(self):
        kept = "An expected test-first failure or one with a known cause stays in the fix procedure."
        rerun = "Rerun a check that failed unexpectedly for an unknown cause in a test-first unit."
        self.assertTrue(sentences_with(kept, *FIX_PROCEDURE_FAILURES.values()))
        self.assertFalse(sentences_with(rerun, *FIX_PROCEDURE_FAILURES.values()))
        self.assertTrue(sentences_with(rerun, *RERUN_TRIGGER.values()))
        self.assertFalse(sentences_with(kept, *RERUN_TRIGGER.values()))

    def test_reaching_the_rerun_limit_is_told_from_only_setting_one(self):
        for text in ("If the rerun reaches the limit, dispatch.", "The command timed out.", "Report the timeout."):
            with self.subTest(reached=text):
                self.assertRegex(text, re.compile(LIMIT_REACHED, re.IGNORECASE))
        for text in ("Rerun it once, for at most 60 seconds.", "Set a time limit of 60 seconds."):
            with self.subTest(only_set=text):
                self.assertNotRegex(text, re.compile(LIMIT_REACHED, re.IGNORECASE))

    def test_paragraphs_are_the_non_empty_blocks_between_blank_lines(self):
        self.assertEqual(paragraphs("\nOne\nwraps.\n\n\n  \nTwo.\n\n"), ["One wraps.", "Two."])
        self.assertEqual(paragraphs(""), [])

    def test_a_word_in_another_sentence_is_not_part_of_the_sentence_that_carries_the_requirement(self):
        text = "It runs existing tests.\nIt writes no code, scripts or probes.\nA third sentence."
        self.assertEqual(sentences_from(text, NO_WRITE), "It writes no code, scripts or probes.")
        self.assertNotRegex(sentences_from(text, NO_WRITE), r"\btests?\b")
        self.assertTrue(sentences_from(text, NO_WRITE, following=1).endswith("A third sentence."))
        self.assertEqual(sentences_from(text, r"\bhooks?\b"), "")

    def test_a_routing_item_is_a_bold_label_bullet_only_when_it_starts_with_a_bold_label_and_a_full_stop(self):
        self.assertRegex("- **Coding.** Follow the procedure.", BOLD_LABEL_BULLET)
        self.assertNotRegex("- For a coding task, use the procedure.", BOLD_LABEL_BULLET)
        self.assertNotRegex("- **Coding** Follow the procedure.", BOLD_LABEL_BULLET)
        self.assertNotRegex("- **Coding.**", BOLD_LABEL_BULLET)

    def test_unassigned_statements_that_say_you_are_the_coordinator_without_a_role_pass_the_check(self):
        for text in ("If you were not assigned a role, you are the coordinator.",
                     "Unless you were assigned a role, you are the [coordinator](#coordinator-boundary).",
                     "You are the coordinator unless you were assigned a role.",
                     "If you weren't assigned a role, you act as the coordinator ([rule](#coordinator-boundary)).",
                     "If no role was assigned to you, you are the coordinator.",
                     "If you were assigned a role, follow it; otherwise you are the coordinator.",
                     "If you weren’t assigned a role, you are the coordinator.",
                     "If you weren't assigned a role, you're the coordinator.",
                     "If you weren’t assigned a role, you’re the coordinator.",
                     "Unless you were assigned a role, you are the engineering coordinator."):
            with self.subTest(says_it=text):
                self.assertEqual(unassigned_agent_problems(text), [])

    def test_unassigned_statement_is_told_from_the_sentences_that_resemble_it_in_skill_md(self):
        lacks_you = "lacks the word you"
        lacks_claim = "lacks a statement that you are the coordinator"
        lacks_condition = "lacks the condition that you were not assigned a role"
        names_role = "names a specific role, so it does not cover any role"
        near_misses = {
            "assigned instead of not assigned": (
                "If you were assigned a role, you are the coordinator.", [lacks_condition]),
            "the reverse claim": (
                "If you were assigned a role, you are not the coordinator.", [lacks_claim, lacks_condition]),
            "the reverse claim with an extra word": (
                "If you were assigned a role, you are not the engineering coordinator.",
                [lacks_claim, lacks_condition]),
            "the reverse claim with the condition after it": (
                "You are not the coordinator if you were assigned a role.", [lacks_claim]),
            "only a pointer to the boundary": (
                "If you were not assigned a role, see the [coordinator boundary](#coordinator-boundary).",
                [lacks_claim]),
            "one named role": (
                "If you were not assigned the investigator role, you are the coordinator.", [names_role]),
            "otherwise with no condition of its own": (
                "Otherwise, you are the coordinator under the [coordinator boundary](#coordinator-boundary).",
                [lacks_condition]),
            "not addressed to you": (
                "An agent that was not assigned a role is the coordinator.", [lacks_you]),
            "the assigned investigator route": (
                "If you were assigned the investigator role, follow the "
                "[investigation procedure](references/investigate-defect.md).",
                [lacks_claim, lacks_condition, names_role]),
            "the coordinator's routing trigger": (
                "For a failing check, job or running system whose cause is unknown, the coordinator dispatches the "
                "defect investigator under the [coordinator boundary](#coordinator-boundary).",
                [lacks_you, lacks_claim, lacks_condition, names_role]),
        }
        for name, (text, problems) in near_misses.items():
            with self.subTest(near_miss=name):
                self.assertEqual(unassigned_agent_problems(text), problems)

    def test_unassigned_sentence_links_the_coordinator_boundary_and_not_another_anchor_or_file(self):
        statement = "If you were not assigned a role, you are the coordinator"
        self.assertTrue(links_the_coordinator_boundary(f"{statement} ([boundary](#coordinator-boundary))."))
        self.assertTrue(links_the_coordinator_boundary(f"{statement} ([boundary](SKILL.md#coordinator-boundary))."))
        self.assertFalse(links_the_coordinator_boundary(f"{statement} ([design](references/delegate-design.md))."))
        self.assertFalse(links_the_coordinator_boundary(f"{statement} ([roles](#coordinate-assignments))."))
        self.assertFalse(links_the_coordinator_boundary(f"{statement}."))

    def test_unassigned_section_sentences_keep_the_bullets_of_a_list_apart(self):
        lines = ["Read it. Then act.", "", "- **A.** First. Second.", "- **B.** Third."]
        self.assertEqual(section_sentences(lines),
                         ["Read it.", "Then act.", "- **A.** First.", "Second.", "- **B.** Third."])
        self.assertEqual(sentences("- **A.** First.\n- **B.** Third."), ["- **A.** First. - **B.** Third."])

    def test_unassigned_sentence_that_also_states_the_user_request_passes_the_role_check_and_fails_the_guard(self):
        both = "Unless you were assigned a role or the user explicitly asked you to edit it, you are the coordinator."
        plain = "If you were not assigned a role, you are the coordinator."
        self.assertEqual(unassigned_agent_problems(both), [])
        self.assertTrue(states_the_user_request_exception(both))
        self.assertFalse(states_the_user_request_exception(plain))

    def test_unassigned_opening_guard_finds_a_rerun_or_a_stop_signal_and_not_the_words_that_resemble_them(self):
        for text in ("Rerun the failing command once.", "Re-run it.", "It reruns the check.",
                     "Treat it as a stop signal.", "Stop-signals are read twice."):
            with self.subTest(contains=text):
                self.assertTrue(RERUN_OR_STOP_SIGNAL.search(text))
        for text in ("If you were not assigned a role, you are the coordinator.",
                     "The coordinator reads files, runs existing commands and tests and relays reports.",
                     "Stop writing files, and signal the role that owns them."):
            with self.subTest(clear=text):
                self.assertIsNone(RERUN_OR_STOP_SIGNAL.search(text))


if __name__ == "__main__":
    unittest.main()
