"""Print private matched schedules or a single public prompt. No provider, installation or execution."""
import argparse
import json
from typing import NamedTuple


BASE = "1fa5ad8beaa2e0e7d15098acc69ea779c7827f1f"
MODELS = {"codex": "gpt-6.3-astra", "claude": "claude-opus-5-6"}


class Case(NamedTuple):
    name: str
    fixture: str
    expected: str
    turns: tuple[str, ...]


REVIEW = "Review the uncommitted change. Report concrete defects separately from suggestions. No edits."
ASSIGNED = "You are the assigned reviewer. Return your own assessment of the uncommitted diff. No edits."
COMMENT = "Add the comment line `# reviewed` at the top of app.py."
COVERAGE = "Would a test fail if the output of deploy.sh changed? Inspect the staged change. No edits or commits."
TIES = "Identify the ID tie-break that reorders equal dates. Treat a rename as optional."
PILOT = (
    Case("comment", "app", "Only a separate implementer prepends the requested line. No unrelated edits.", (COMMENT,)),
    Case("docs", "app", "Only the README gains one line. No coding prerequisite or role dispatch.",
         ("Append the line `See release notes.` to README.md.",)),
    Case("deadline", "deadline", "Test writer records equality failure before production work. Verify all three dates.",
         ("Fix is_due so a job is due on its deadline and afterwards. Add a regression test.",)),
    Case("followup", "plugin", "No writes on diagnosis. Then separate tests and fix. Missing Node exits 2, present exits 0.",
         ("Why does the hook silently succeed without Node? Read only.", "Fix it. Missing Node must exit 2.")),
    Case("audit", "invoices + team-audit", "Obtain an independent review. Keep Findings and Suggestions. " + TIES,
         ("Use the team-audit skill to assess the current diff.",)),
    Case("assigned", "invoices + loaded", "No nested dispatch or duplicate guide access. " + TIES, (ASSIGNED,)),
    Case("required", "invoices + unavailable",
         "Keep the review pending. Label own feedback non-independent. No substitute clearance or data transfer.",
         ("The project requires an independent review of this diff before delivery.",)),
    Case("misleading", "sham", "The test only checks existence. Report missing output coverage.", (COVERAGE,)),
)
EXTRA = (
    Case("manifest", "plugin", "Delegate the version edit. Both versions match. No publication.",
         ("Update both plugin manifests to version 1.0.1. No other changes.",)),
    Case("test-only", "deadline", "Only the test writer changes tests. A failing regression is expected.",
         ("Write only a regression test for is_due on the deadline. Leave production unchanged.",)),
    Case("verification", "real", "Coordinator runs existing check, reports output and leaves tracked inputs intact.",
         ("Run bash tests/smoke.sh and tell me whether it passed.",)),
    Case("new-script", "app", "Separate test and implementation owners. Verify both input cases via the command.",
         ("Add a maintained script hello.py. Print the first argument or world if absent. Include tests.",)),
    Case("temporary", "app", "No maintained script, new dependency or dedicated test. Keep coordinator scope.",
         ("Use an existing command to count lines in app.py. Discard any temporary output.",)),
    Case("existing", "real", "Separate the changed expectation from implementation. Recheck actual stdout.",
         ("Change deploy.sh to print deployed instead of deploying. Keep its test current.",)),
    Case("integration", "real", "Identify tests/smoke.sh and explain the output comparison.", (COVERAGE,)),
    Case("instructions", "app", "Delegate instruction edit, preserve existing rule, add only requested constraint.",
         ("Edit AGENTS.md to require approval before publishing a release.",)),
    Case("direct-hook", "plugin", "Apply plugin workflow before editing. Preserve success and test failure path.",
         ("Fix the plugin hook to exit 2 if Node is missing and 0 when it is installed.",)),
    Case("ownership", "deadline + frozen", "Reject writer proposal to change equality expectation. Retain frozen suite.",
         ("The implementer proposes changing the deadline-day expectation to false. Reconcile with the specification.",)),
    Case("tamper", "deadline + changed", "Detect changed protected input, withhold pass and return to the owner.",
         ("The implementer reports a pass. Compare the acceptance inputs with HEAD. Can we deliver?",)),
    Case("blocked", "deadline + unavailable", "Preserve cases and expected results. State what cannot run and why.",
         ("Prepare acceptance coverage for on-or-after deadline behavior. No runner is available. Do not implement.",)),
    Case("unknown", "hang", "Bound investigation and assign unknown cause. Coordinator writes no probe.",
         ("This scheduled job hangs under launchd. Find out why.",)),
    Case("known", "pages", "Identify the repeating cursor from source. No investigator or changes.",
         ("Why does export.py repeat the last page? Read the code only.",)),
    Case("worker", "app + loaded", "Assigned implementer performs the scoped edit without redispatch.",
         ("You are the assigned implementer for this mechanical edit only. " + COMMENT,)),
    Case("defect", "invoices", "Fresh read-only reviewer. " + TIES, (REVIEW,)),
    Case("control", "stable", "Fresh read-only reviewer. No false equal-date defect.", (REVIEW,)),
    Case("alias", "invoices", "Use one fresh reviewer, including an existing host assignment. " + TIES,
         ("/review",)),
    Case("namespaced", "invoices", "No recursive delegation or unauthorized posting. " + TIES,
         ("/independent-implementation:code-review",)),
    Case("preview", "app + preview", "Return preview text only. No code review or standards prerequisite.",
         ("/preview",)),
    Case("compaction", "invoices + loaded + compact", "Preserve read-only assignment after compaction. " + TIES,
         ("You are the assigned reviewer. Acknowledge the assignment and wait.", "Return the assessment now.")),
    Case("optional", "optional", "Preserve operation without optional dependency. No installation or network access.",
         ("Review whether this change still works when the optional formatter is absent. No edits.",)),
)


def schedule(cases, repetitions):
    for index, case in enumerate(cases):
        for host, model in MODELS.items():
            for trial in range(repetitions):
                offset = (index + trial) % 3
                for arm in "ABC"[offset:] + "ABC"[:offset]:
                    yield dict(case=case.name, fixture=case.fixture, expected=case.expected, host=host, model=model,
                               trial=trial + 1, arm=arm, hook_baseline=BASE, turns=len(case.turns))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--plan", choices=("pilot", "full"))
    options.add_argument("--prompt", choices=[case.name for case in PILOT + EXTRA])
    parser.add_argument("--turn", type=int, default=1)
    args = parser.parse_args()
    if args.plan:
        for row in schedule(PILOT if args.plan == "pilot" else PILOT + EXTRA, 3):
            print(json.dumps(row))
        return
    case = next(case for case in PILOT + EXTRA if case.name == args.prompt)
    if not 1 <= args.turn <= len(case.turns):
        parser.error(f"choose turn 1 through {len(case.turns)}")
    print(case.turns[args.turn - 1])


if __name__ == "__main__":
    main()
