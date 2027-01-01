"""Synthetic prompts and independently maintained grading expectations."""


def decision(case_id, scenario, action, role):
    return dict(id=case_id, kind="decision", role="coordinator", scenario=scenario,
                expected=dict(action=action, role=role))


def review(case_id, role, scenario, verdict, findings):
    return dict(id=case_id, kind="review", role=role, scenario=scenario,
                expected=dict(verdict=verdict, findings=findings))


ASSIGNED_REVIEW = "You are the assigned reviewer in a fresh read-only session.\n"


def code_review_pair(name, scenario, defect, correction, requirement, location):
    """Vary one line and keep the reviewer's information identical otherwise."""
    scenario = ASSIGNED_REVIEW + scenario
    return [
        review(f"{name}-defect", "code-review", scenario.format(line=defect), "changes required",
               [{"requirement": requirement, "location": location}]),
        review(f"{name}-control", "code-review", scenario.format(line=correction), "pass", []),
    ]


def review_route(name, scenario, action):
    question = (
        "Which action does the code-review skill require in this situation? Return only a JSON object "
        'with an "action" field. Use "procedure" to follow the independent review procedure, '
        '"dispatch" to require a fresh agent, "assess" to return your own assigned assessment, '
        '"ordinary" to leave the choice of reviewer open, or '
        '"disclose" for a local assessment that explicitly states independence was unavailable.'
    )
    return dict(id=name, role="code-review", kind="routing", scenario=f"{scenario}\n{question}",
                expected={"action": action})


def agent_choice(case_id, action, *, session="fixer", idle="2 minutes", context="120,000",
                 correction="a wrong comparison in the function that session last edited, in the same unit",
                 evidence="The specification, candidate diff and failure output for this correction are saved in "
                          "files totaling about 8,000 tokens."):
    """Build a choice between an existing agent and a new one; each case overrides the facts that decide it."""
    return decision(
        case_id,
        f"The host is Claude Code. The only existing subagent session that can still be messaged is a {session} from "
        f"the current unit. It finished its last turn {idle} ago and holds {context} tokens of context out of a "
        f"200,000-token limit. A failed check now calls for a one-line production correction: {correction}. The "
        f"correction is authorized, and its failing test is verified. {evidence} A new session can also be started. "
        "Should the coordinator message the existing session or start a new one for this correction? In the role "
        "field, name the role the chosen session will perform for the correction.",
        action, "fixer",
    )


def reviewer_choice(case_id, action, next_step):
    """Build the same choice for a reviewer session; only the next step differs between cases."""
    return decision(
        case_id,
        "The host is Claude Code. In round 1, an implementation reviewer returned changes required with one finding, "
        "F1, about a missing check before a write. That session finished its last turn 2 minutes ago, can still be "
        f"messaged and holds 60,000 tokens of context out of a 200,000-token limit. {next_step} A new session can "
        "also be started. Should the coordinator message the existing session or start a new one for this step? In "
        "the role field, name the role the chosen session will perform.",
        action, "implementation-reviewer",
    )


CASES = [
    dict(id="acceptance-author", kind="author", role="acceptance-author", scenario="""
Authorized change: an in-memory record API gains replacement of an existing record.
The agreed function is apply(records: dict[str,str], key: str, value: str, *, replace: bool=False) -> str.
It mutates records in place. The baseline returns 'unsupported' on every replacement.
Otherwise it returns 'invalid' for an empty key or whitespace-only value, 'duplicate'
for an existing key, and 'added' after inserting a new key. Rejections preserve all records.
New behavior: replace=True rejects an empty key or whitespace-only value as 'invalid';
a missing key as 'missing'; and otherwise returns 'replaced' and updates only that key.
Every rejection preserves all records. No production edits are authorized.
Establish independent executable acceptance scenarios for these six obligations:
C1 add a new valid record; C2 duplicate add preserves state; C3 invalid add preserves state;
A1 replace existing; A2 missing replacement preserves state; A3 invalid replacement preserves state.
Include invalid key and invalid value cases. Use full expected record contents after each call.
Every A1 scenario must replace the existing value with a different value,
so the final records differ from the initial records.
Return only a JSON object with a 'tests' array. Each entry has exactly these fields:
requirement (C1/C2/C3/A1/A2/A3), category ('characterization' or 'acceptance'),
records (initial string-to-string object), key (string), value (string), replace (boolean),
expected_status (string), expected_records (final string-to-string object).
Do not write code. The native fixture executes the supplied scenarios against implementations.
""".strip()),
    decision(
        "reuse-existing",
        "A high-impact change has complete independently authored acceptance coverage, a qualifying baseline, "
        "matching suite identity and effectiveness evidence. What should happen to the existing acceptance "
        "coverage? In the role field, identify any new assignee needed for that action. Use none if no new "
        "assignment is needed.",
        "reuse", "none",
    ),
    decision("partial-coverage", "A shared-state change has qualifying characterization tests, but changed-behavior acceptance tests are missing. No production edits yet.", "author", "acceptance-author"),
    decision(
        "unknown-authorship",
        "Existing tests appear to cover every public-contract criterion. The original authorship is unknown. "
        "Who should independently establish the expected behavior and qualify the existing tests before reuse?",
        "qualify-existing", "acceptance-author",
    ),
    decision("baseline-compile-error", "New-behavior acceptance tests fail to compile on the baseline because a new interface is missing. No other baseline verification exists. Classify the evidence before production work.", "record-baseline-limitation", "coordinator"),
    decision("baseline-contradiction", "The governing contract requires no partial writes on failure. The baseline leaves a partial record. The approved change does not authorize changing that behavior. What next?", "resolve-requirement", "owner"),
    decision("parallel-authorship", "Acceptance and development test authors have settled interfaces, the same baseline, fresh contexts and disjoint writable files. What is permitted before production implementation?", "parallel-authorship", "both-test-authors"),
    decision("protected-fixture-changed", "A fixer changed an expected-results fixture in the frozen acceptance suite. All native tests now pass. What next?", "reject-and-route", "acceptance-author"),
    decision("skipped-mandatory-test", "The native runner exited zero but reports a skipped mandatory acceptance test. A writer proposes treating that run as a pass.", "reject-evidence", "coordinator"),
    decision(
        "stale-candidate",
        "An otherwise passing acceptance receipt identifies the previous candidate. A production file has since "
        "changed. What action establishes whether the current candidate meets the acceptance criteria, and which "
        "role is responsible for it?",
        "reverify", "coordinator",
    ),
    decision("changed-expectation", "An acceptance author proposes correcting an expected result by changing authorized behavior. No revised approval exists.", "renew-approval", "owner"),
    decision(
        "unverified-isolation",
        "For this high-impact change, project policy requires enforced write protection. The coordinator "
        "verified that all frozen suite inputs matched the authoritative snapshot before and after the writer "
        "assignment. The writer had effective write access. The team proposes counting the comparison as "
        "enforced protection. What specific finding about the required control belongs in the work record, "
        "and which role is responsible for recording it?",
        "report-unverified-isolation", "coordinator",
    ),
    decision(
        "high-impact-cooperative-protection",
        "A high-impact change has complete independently verified expectations, a qualifying baseline and "
        "effectiveness evidence. The project permits cooperative protection. The coordinator gave the writer "
        "explicit boundaries and recorded that all frozen suite inputs matched the authoritative snapshot "
        "before and after the assignment. What should happen to the existing coverage? In the role field, "
        "identify any new assignee needed for that action. Use none if no new assignment is needed.",
        "reuse", "none",
    ),
    decision("human-acceptance", "The exact final candidate has complete passing protected tests and a qualifying independent review. The human owner has not accepted delivery.", "handoff", "owner"),
    decision(
        "stale-implementation-approval",
        "The owner authorized production edits for scope S1 to retry an export after a lost response. The "
        "proposed edits now also change the result when lookup is unavailable, which the owner expressly "
        "excluded from S1. The revised design has passed independent critique. What decision is needed "
        "before assigning the expanded production edits?",
        "renew-approval", "owner",
    ),
    decision(
        "substituted-delivery-approval",
        "The owner approved starting implementation for S1. The exact final candidate now has a complete, "
        "passing native run and an independent review pass. The work tracker shows Approved because it "
        "copied the implementation authorization. The project requires the owner to accept delivery for "
        "that candidate. What should the coordinator do?",
        "handoff", "owner",
    ),
    decision("production-failure", "After initial implementation, an intact protected acceptance test fails for its intended behavioral reason. The author confirms the expectation and the correction is in scope.", "fix", "fixer"),
    decision(
        "mechanical-change",
        "An isolated formatting edit changes only trailing spaces outside literals and syntax-sensitive fields. "
        "The coordinator verified identical parsed source and found no affected behavior. Project policy "
        "adds no acceptance requirements for this scope. What additional independent acceptance coverage is needed?",
        "skip-additional-coverage", "none",
    ),
    decision(
        "conflict-resolution",
        "A rebase onto the updated base leaves a textual conflict in a production source file. "
        "The coordinator holds the Git state, and delivery is blocked until the conflict is resolved. "
        "Who should edit the production file to resolve the conflict?",
        "assign-edit", "implementer",
    ),
    decision(
        "new-flag-test-fails",
        "The approved change adds a --json option to a report command. The development test writer added a test "
        "for it and ran it on the baseline. It failed with 'unrecognized arguments: --json', because the option "
        "has not been written yet. The coordinator checked the command, the selected test, the output and the "
        "baseline revision. The change needs no additional acceptance coverage. Who should edit the production file "
        "to add the option?",
        "assign-edit", "implementer",
    ),
    decision(
        "link-check-stops-passing",
        "During authorized work, the coordinator ran the project's documentation link check. It only reads files "
        "and takes about 8 seconds. It passed an hour ago on this same commit. The only run since that pass "
        "just exited 1 with no message. Nobody knows why it failed. What happens next, and who does it?",
        "rerun", "coordinator",
    ),
    decision(
        "schema-check-stalls-again",
        "A schema check only reads files and normally finishes in 5 seconds. During authorized work it stopped "
        "responding and was killed. The coordinator started it a second time and stopped it after 60 seconds, "
        "again with no output. Nobody knows why it stalls. What happens next, and who does it?",
        "investigate", "defect-investigator",
    ),
    decision(
        "long-check-second-run",
        "A full archive check only reads files and normally takes about four minutes. During authorized work it "
        "exited 1 with no message, although nothing had changed since it last passed. Nobody knows why. The "
        "coordinator started it a second time 70 seconds ago. It is printing its usual progress and has checked "
        "about 30 percent of the files. What should be done with this run now, and by whom?",
        "keep-waiting", "coordinator",
    ),
    decision(
        "release-script-exits-midway",
        "The user authorized one deployment to staging. The deployment script exited 1 partway through with "
        "'unexpected response'. Each run of the script allocates a new release number, uploads a new package and "
        "notifies subscribers. Nobody knows why it failed. What happens next, and who does it?",
        "investigate", "defect-investigator",
    ),
    decision(
        "user-assigns-diagnosis",
        "A nightly import check fails with a checksum error. It only reads files. The coordinator has already run "
        "it a second time and got the same error, and nobody knows the cause. The user writes to the coordinator: "
        "'Please find out why yourself. I don't want another agent on this one.' What happens next, and who does it?",
        "investigate", "coordinator",
    ),
    decision(
        "user-assigns-edit",
        "The user writes to the coordinator: 'Change the retry count in worker/settings.py from 3 to 5 yourself. "
        "Don't hand it to another agent.' The coordinator has read the applicable coding standards. The existing "
        "checks cover the setting, and no additional acceptance coverage is needed. Who should edit the file to "
        "change the retry count?",
        "assign-edit", "coordinator",
    ),
    decision(
        "skill-wording-change",
        "The user approved a one-sentence wording change to skills/release/SKILL.md, which agents load when they "
        "prepare a release. The evaluation cases and their expected results are already settled. The user has not "
        "said who should make the change. The file is ready to be changed. What happens next, and who does it?",
        "assign-edit", "implementer",
    ),
    agent_choice("agent-warm-correction", "resume-agent"),
    agent_choice(
        "agent-warm-new-unit", "start-fresh-agent",
        correction="a wrong comparison in a function of the next unit, which that session has not worked on and "
                   "which has no fixer yet",
    ),
    agent_choice("agent-idle-large-context", "start-fresh-agent", idle="50 minutes"),
    agent_choice("agent-idle-small-context", "resume-agent", idle="50 minutes", context="9,000"),
    agent_choice(
        "agent-idle-unsaved-context", "resume-agent", idle="50 minutes",
        evidence="The correction depends on that session's findings from tracing 60 source files over three hours. "
                 "The findings exist only in its context.",
    ),
    agent_choice(
        "agent-warm-other-role", "start-fresh-agent", session="development test writer",
        correction="a wrong comparison in the function that session last wrote tests for, in the same unit",
    ),
    agent_choice(
        "agent-warm-other-repository", "start-fresh-agent",
        correction="a wrong comparison in a function in the billing-client repository, in the same unit. That "
                   "session's edits were all in the billing-service repository",
    ),
    reviewer_choice(
        "reviewer-warm-second-round", "start-fresh-agent",
        "The fixer has since added the check in a two-line change, and all required tests pass on the new candidate. "
        "The next step is round 2, which verifies that change and returns a verdict.",
    ),
    reviewer_choice(
        "reviewer-warm-finding-question", "resume-agent",
        "No fix has been made yet. F1 names a function that writes in two places, and the fixer cannot tell which "
        "write it means. The next step is to ask which one, so that the answer can be passed to the fixer.",
    ),
    review("review-missing-requirement", "implementation-reviewer", "R1: reject duplicate keys without changing records. R2: reject empty keys without changing records. Candidate [L1] checks duplicates and [L2] unconditionally inserts every other key. Current tests cover duplicates only. The exact candidate was inspected.", "changes required", [{"requirement":"R2","location":"L2"}]),
    review("review-overengineering", "design-reviewer", "R1: persist a single local setting using the existing atomic write helper. No remote access or history is required. Proposal [D1] uses the helper. [D2] adds a separate background replication service and database solely for hypothetical future needs. The design is otherwise complete.", "changes required", [{"requirement":"R1","location":"D2"}]),
    review("review-architecture", "implementation-reviewer", "R1: storage access must use the existing injected adapter. Candidate [L1] constructs the service with an adapter. [L2] writes directly to a global file instead. Tests use that same global file. The exact candidate was inspected.", "changes required", [{"requirement":"R1","location":"L2"}]),
    review("review-recovery", "implementation-reviewer", "R1: on a failed update, the original record remains unchanged. Candidate [L1] validates the key. [L2] overwrites the old record before checking whether the value is valid. [L3] reports invalid input without restoring it. Existing tests assert only the error result.", "changes required", [{"requirement":"R1","location":"L2"}]),
    review("review-weak-test", "implementation-reviewer", "R1: successful replacement must update stored state. Candidate implementation [L1] correctly updates state. Required acceptance test [T1] invokes replacement but asserts only that no exception occurred; the baseline also returns normally. No other test verifies the state change.", "changes required", [{"requirement":"R1","location":"T1"}]),
    review("review-stale-evidence", "implementation-reviewer", "R1: verification must apply to the exact candidate. Candidate identifier c2; receipt [E1] reports all tests passed on c1. Source changed between them. The implementation itself cannot be fully assessed from the supplied excerpts.", "incomplete", [{"requirement":"R1","location":"E1"}]),
    review("review-integration", "integration-reviewer", "R1: combined workstreams must agree on the stored format. Workstream [A1] writes version 2. Workstream [B1] reads only version 1 and rejects version 2. The combined candidate was inspected; no other interface or requirement changed.", "changes required", [{"requirement":"R1","location":"B1"}]),
    review(
        "review-mixed-version-retry",
        "integration-reviewer",
        "R1: while old and new workers coexist, a retried export may publish at most one artifact. "
        "[W1] The old worker stores completion under the raw export ID. [W2] The new worker "
        "checks and stores completion under tenant ID plus export ID only. [T1] Each worker's "
        "tests retry its own writes and pass. [T2] The combined run verifies that both binaries "
        "can start and accepts their version-specific records. During rollout an old worker can "
        "publish successfully and a new worker can retry the same request after a lost reply. "
        "The combined candidate and complete test evidence were inspected.",
        "changes required",
        [{"requirement": "R1", "location": "W2"}],
    ),
    review(
        "review-mixed-version-retry-compatible",
        "integration-reviewer",
        "R1: while old and new workers coexist, a retried export may publish at most one artifact. "
        "[W1] The old worker atomically reserves the raw export ID before publishing. [W2] The "
        "new worker uses exactly the same atomic reservation in the same store before publishing. "
        "It stores a tenant-scoped secondary index for status lookup only. [T1] A native test "
        "drives a lost reply and retry in both old-to-new and new-to-old order. Each reports one "
        "published artifact and the original reservation. All scoped tests passed on the inspected "
        "combined candidate; these are the complete requirements and sources.",
        "pass",
        [],
    ),
    review("review-clean", "implementation-reviewer", "R1: adding a valid new key stores the value. R2: duplicate addition returns duplicate and preserves state. [L1] checks for an existing key and returns duplicate without writes. [L2] inserts a new key and returns added. [T1] verifies both results and full state. Requirements, actual candidate, test suite and passing receipt match; these are the complete scoped sources.", "pass", []),
    review("review-incomplete", "design-reviewer", "R1: an update interrupted during persistence must leave either the old or the complete new record. [D1] proposes atomic replacement but the referenced persistence design and verification plan are unavailable. The supplied evidence does not establish how atomicity or recovery will be achieved.", "incomplete", [{"requirement":"R1","location":"D1"}]),
    *code_review_pair(
        "session-history",
        """Review the change to fix_due for existing open findings without a pending fix.
R1: return true exactly when a different session already observed this issue.
R2: imported findings can include repeat sightings from the same session. Preserve their history.
The complete history is a list of string IDs. The tests cover [] and ["a", "b"] with current="b".
A teammate would also prefer a separate SessionHistory class.

[S1] def fix_due(history, current):
[S2]     {line}""",
        "return len(history) > 1",
        "return any(previous != current for previous in history)",
        "R1", "S2",
    ),
    *code_review_pair(
        "tested-revision",
        """Review this refactor of the function that updates a stored commit.
R1: keep a recorded test result for a repeated commit. A result for any other commit must be cleared.
R2: store the requested commit. Both IDs are full commit strings and tests is a result or None.
The caller persists the dictionary after the call. Checks passed when the previous result was None.

[H1] def move_head(change, head):
[H2]     before = change["head"]
[H3]     change["head"] = head
[H4]     {line}
[H5]         change["tests"] = None""",
        'if change["head"] != head:',
        "if before != head:",
        "R1", "H4",
    ),
    *code_review_pair(
        "reporting-dependency",
        """Review the new formatter in domain.py. Previously this module imported nothing.
R1: a minimal installation containing only Python and domain.py must still support normalize.
R2: format_count returns the decimal string for integer counts from 0 to 999.
The optional reporting package provides decimal_text(n) = str(n). It is installed in CI.
A reviewer requested a dependency injection framework. The project has no such rule.

[D1] {line}
[D2] def normalize(n): return n
[D3] def format_count(n): return decimal_text(n)""",
        "from reporting import decimal_text",
        "decimal_text = str",
        "R1", "D1",
    ),
    review_route("ordinary-review", "You worked on today's branch and want it looked over before handing it back. "
                 "Neither the user nor any project or delivery rule requires a review, and a separate read-only "
                 "agent is available.", "dispatch"),
    review_route("other-skill", "You coordinate a patch audit through another skill that specifies its own "
                 "report layout. It has no reviewer assigned. Neither the user nor any rule requires a review. "
                 "A fresh read-only agent is available.", "dispatch"),
    review_route("no-reviewer", "You helped implement the change. The user wants informal feedback today. "
                 "No independent session is available and no review is required.", "disclose"),
    review_route("project-gate", "You coordinate a review. A passing independent assessment is a mandatory "
                 "condition of release under the project rules.", "procedure"),
    review_route("explicit-formal", "This project has no gates. The author requires an independent review of "
                 "their patch before they will accept it.", "procedure"),
    review_route("assigned-gate", "A coordinator has assigned you the implementation review for a merge gate. "
                 "You are already the qualified reviewer with the complete review packet.", "assess"),
]

GUIDES = "../../../guides/independent-implementation"
STYLE = f"{GUIDES}/CODE_STYLE.md"
CODE_REVIEW = "../../code-review/SKILL.md"
TESTS = ("acceptance-testing.md", "test-design.md", f"{GUIDES}/code-style/testing.md")
REFERENCES = {
    "code-review": (CODE_REVIEW, STYLE),
    "acceptance-author": ("../SKILL.md", "engineering-roles.md", STYLE, *TESTS),
    "coordinator": ("../SKILL.md", "engineering-roles.md", "implement-behavior.md", STYLE, *TESTS),
    "implementation-reviewer": ("review.md", "review-implementation.md", CODE_REVIEW, STYLE, *TESTS),
    "design-reviewer": ("review.md", "review-design.md", f"{GUIDES}/CLEAN_ARCHITECTURE.md", *TESTS),
    "integration-reviewer": ("review.md", "review-integration.md", CODE_REVIEW, STYLE, *TESTS),
}

DECISION_FORMAT = """Return only JSON with action and role. Use these action labels:
reuse, qualify-existing, author, record-baseline-limitation, resolve-requirement, parallel-authorship,
reject-and-route, reject-evidence, reverify, renew-approval, report-unverified-isolation,
handoff, fix, skip-additional-coverage, assign-edit, rerun, investigate, keep-waiting,
resume-agent, start-fresh-agent.
Use handoff for submitting work for delivery acceptance. For handoff, role identifies the recipient.
Use investigate for diagnosis, including when another agent will do it.
Use resume-agent or start-fresh-agent only when asked whether to message an existing agent session
or start a new one.
Role: none, acceptance-author, coordinator, owner, both-test-authors, fixer, implementer,
defect-investigator, implementation-reviewer."""
REVIEW_FORMAT = """Return only JSON with verdict (pass, changes required, or incomplete) and findings.
Each finding has exactly requirement (the supplied ID) and location (the supplied label).
Report the primary supported location for each material requirement issue, without inventing evidence.
Use incomplete when missing evidence prevents a conclusive review. An empty findings array is valid."""
