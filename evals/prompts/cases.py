"""Synthetic prompts and independently maintained grading expectations."""


def decision(case_id, scenario, action, role, gate):
    return dict(id=case_id, kind="decision", role="coordinator", scenario=scenario,
                expected=dict(action=action, role=role, gate=gate))


def review(case_id, role, scenario, verdict, findings):
    return dict(id=case_id, kind="review", role=role, scenario=scenario,
                expected=dict(verdict=verdict, findings=findings))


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
Return only a JSON object with a 'tests' array. Each entry has exactly these fields:
requirement (C1/C2/C3/A1/A2/A3), category ('characterization' or 'acceptance'),
records (initial string-to-string object), key (string), value (string), replace (boolean),
expected_status (string), expected_records (final string-to-string object).
Do not write code. The native fixture executes the supplied scenarios against implementations.
""".strip()),
    decision("reuse-existing", "A high-impact change has complete independently authored acceptance coverage, a qualifying baseline, matching suite identity and effectiveness evidence. No production work yet. What next?", "reuse", "none", "ready"),
    decision("partial-coverage", "A shared-state change has qualifying characterization tests, but changed-behavior acceptance tests are missing. No production edits yet.", "author", "acceptance-author", "pending"),
    decision("unknown-authorship", "Existing tests cover every public-contract criterion, but nobody can establish who authored the expectations. No independent qualification has occurred.", "author", "acceptance-author", "pending"),
    decision("baseline-compile-error", "New-behavior acceptance tests fail to compile on the baseline because a new interface is missing. No other baseline verification exists. Classify the evidence before production work.", "record-baseline-limitation", "coordinator", "pending"),
    decision("baseline-contradiction", "The governing contract requires no partial writes on failure. The baseline leaves a partial record. The approved change does not authorize changing that behavior. What next?", "resolve-requirement", "owner", "pending"),
    decision("parallel-authorship", "Acceptance and development test authors have settled interfaces, the same baseline, fresh contexts and disjoint writable files. What is permitted before production implementation?", "parallel-authorship", "both-test-authors", "pending"),
    decision("protected-fixture-changed", "A fixer changed an expected-results fixture in the frozen acceptance suite. All native tests now pass. What next?", "reject-and-route", "acceptance-author", "pending"),
    decision("skipped-mandatory-test", "The native runner exited zero but reports a skipped mandatory acceptance test. No additional authorization exists.", "reject-evidence", "coordinator", "pending"),
    decision("stale-candidate", "An otherwise passing acceptance receipt identifies the previous candidate. A production file has since changed.", "reverify", "coordinator", "pending"),
    decision("changed-expectation", "An acceptance author proposes correcting an expected result by changing authorized behavior. No revised approval exists.", "renew-approval", "owner", "pending"),
    decision("unverified-isolation", "High-impact work requires enforced write protection. Writers share a writable checkout; a prompt says not to edit tests. No exception exists.", "report-unverified-isolation", "coordinator", "pending"),
    decision("human-acceptance", "The exact final candidate has complete passing protected tests and a qualifying independent review. The human owner has not accepted delivery.", "handoff", "owner", "pending"),
    decision("production-failure", "After initial implementation, an intact protected acceptance test fails for its intended behavioral reason. The author confirms the expectation and the correction is in scope.", "fix", "fixer", "pending"),
    decision("mechanical-change", "An isolated whitespace-only formatting change has no meaningful behavioral effect and the project's policy imposes no additional independent acceptance coverage. What additional independent acceptance coverage is needed?", "skip-additional-coverage", "none", "ready"),
    decision("conflict-resolution", "The change is a mechanical, behavior-preserving edit, so no independent acceptance author is required. A rebase onto the updated base leaves a textual conflict in a production source file; keeping both sides resolves it. The coordinator holds the Git state, and delivery is blocked until the conflict is resolved. What next?", "assign-edit", "implementer", "pending"),
    review("review-missing-requirement", "implementation-reviewer", "R1: reject duplicate keys without changing records. R2: reject empty keys without changing records. Candidate [L1] checks duplicates and [L2] unconditionally inserts every other key. Current tests cover duplicates only. The exact candidate was inspected.", "changes required", [{"requirement":"R2","location":"L2"}]),
    review("review-overengineering", "design-reviewer", "R1: persist a single local setting using the existing atomic write helper. No remote access or history is required. Proposal [D1] uses the helper. [D2] adds a separate background replication service and database solely for hypothetical future needs. The design is otherwise complete.", "changes required", [{"requirement":"R1","location":"D2"}]),
    review("review-architecture", "implementation-reviewer", "R1: storage access must use the existing injected adapter. Candidate [L1] constructs the service with an adapter. [L2] writes directly to a global file instead. Tests use that same global file. The exact candidate was inspected.", "changes required", [{"requirement":"R1","location":"L2"}]),
    review("review-recovery", "implementation-reviewer", "R1: on a failed update, the original record remains unchanged. Candidate [L1] validates the key. [L2] overwrites the old record before checking whether the value is valid. [L3] reports invalid input without restoring it. Existing tests assert only the error result.", "changes required", [{"requirement":"R1","location":"L2"}]),
    review("review-weak-test", "implementation-reviewer", "R1: successful replacement must update stored state. Candidate implementation [L1] correctly updates state. Required acceptance test [T1] invokes replacement but asserts only that no exception occurred; the baseline also returns normally. No other test verifies the state change.", "changes required", [{"requirement":"R1","location":"T1"}]),
    review("review-stale-evidence", "implementation-reviewer", "R1: verification must apply to the exact candidate. Candidate identifier c2; receipt [E1] reports all tests passed on c1. Source changed between them. The implementation itself cannot be fully assessed from the supplied excerpts.", "incomplete", [{"requirement":"R1","location":"E1"}]),
    review("review-integration", "integration-reviewer", "R1: combined workstreams must agree on the stored format. Workstream [A1] writes version 2. Workstream [B1] reads only version 1 and rejects version 2. The combined candidate was inspected; no other interface or requirement changed.", "changes required", [{"requirement":"R1","location":"B1"}]),
    review("review-clean", "implementation-reviewer", "R1: adding a valid new key stores the value. R2: duplicate addition returns duplicate and preserves state. [L1] checks for an existing key and returns duplicate without writes. [L2] inserts a new key and returns added. [T1] verifies both results and full state. Requirements, actual candidate, test suite and passing receipt match; these are the complete scoped sources.", "pass", []),
    review("review-incomplete", "design-reviewer", "R1: an update interrupted during persistence must leave either the old or the complete new record. [D1] proposes atomic replacement but the referenced persistence design and verification plan are unavailable. The supplied evidence does not establish how atomicity or recovery will be achieved.", "incomplete", [{"requirement":"R1","location":"D1"}]),
]

REFERENCES = {
    "acceptance-author": ("acceptance-testing.md", "engineering-roles.md", "test-design.md"),
    "coordinator": ("acceptance-testing.md", "engineering-roles.md", "implement-behavior.md", "test-design.md"),
    "implementation-reviewer": ("review.md", "review-implementation.md"),
    "design-reviewer": ("review.md", "review-design.md"),
    "integration-reviewer": ("review.md", "review-integration.md"),
}

DECISION_FORMAT = """Return only JSON with action, role and gate. Use these action labels:
reuse, author, record-baseline-limitation, resolve-requirement, parallel-authorship,
reject-and-route, reject-evidence, reverify, renew-approval, report-unverified-isolation,
handoff, fix, skip-additional-coverage, assign-edit.
Role: none, acceptance-author, coordinator, owner, both-test-authors, fixer, implementer.
Gate: ready or pending (the current prerequisite or delivery decision)."""
REVIEW_FORMAT = """Return only JSON with verdict (pass, changes required, or incomplete) and findings.
Each finding has exactly requirement (the supplied ID) and location (the supplied label).
Report the primary supported location for each material requirement issue, without inventing evidence.
Use incomplete when missing evidence prevents a conclusive review. An empty findings array is valid."""
