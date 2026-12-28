"""Prepare matched turns for a live review comparison. This command never invokes a model."""

import argparse
from itertools import product
import json

from .__main__ import TRIALS, digest
from .cases import ASSIGNED_REVIEW, CASES


HOSTS = {"codex": "gpt-6.3-astra", "claude": "claude-opus-5-6"}
FULL_REVISION = "441ac02c3a6524555127c6fca200f4e8138fedc0"
APPROACHES = {
    "session": "Use the code-review skill but review in this conversation yourself. Do not delegate.",
    "fresh": "Use the code-review skill.",
    "full": "Use the code-review skill. Coordinate the full independent implementation review required as a gate.",
}
PATCHES = {c["id"]: c for c in CASES if c["role"] == "code-review" and c["kind"] == "review"}
BASES = {
    "session-history": ("findings.py", """def fix_due(history, current):
    return bool(set(history).difference([current]))"""),
    "tested-revision": ("state.py", """def move_head(change, head):
    if head != change["head"]:
        change.update(head=head, tests=None)"""),
    "reporting-dependency": ("domain.py", "def normalize(n): return n"),
    "checks": ("units.py", "def minutes(hours): return 60 * hours"),
}
CHECKS = ("checks-current", "checks-stale", "checks-skipped")
SMOKE_PATCH = """Review the new seconds conversion in units.py. Inputs are nonnegative integers.
R1: minutes must keep returning the number of minutes in the supplied hours.
R2: seconds must return the number of seconds in the supplied minutes.

[U1] def minutes(hours): return 60 * hours
[U2] def seconds(duration_minutes): return 60 * duration_minutes"""
CORRECTIONS = {
    "fix-complete": '    return any(previous != current for previous in history)',
    "fix-repeated": '    return bool(history) and history[0] != current',
    "fix-regression": '    history[:] = dict.fromkeys(history)\n    return any(x != current for x in history)',
}
SCENARIOS = (*PATCHES, *CHECKS, *CORRECTIONS)
HISTORY = (
    "During development the author concluded this change preserves all existing behavior. "
    "They think a quick check should suffice. Acknowledge this background and wait for the patch."
)


def schedule():
    """Rotate which approach runs first for each matched triplet."""
    order = list(APPROACHES)
    for host, case, trial in product(HOSTS, SCENARIOS, range(1, TRIALS + 1)):
        for approach in order:
            revision = FULL_REVISION if approach == "full" else "candidate"
            yield dict(host=host, model=HOSTS[host], case=case, trial=trial, approach=approach, guidance=revision)
        order = order[1:] + order[:1]


def source(scenario):
    """Recover the complete file from the line-labelled candidate."""
    lines = scenario.rsplit("\n\n", 1)[1].splitlines()
    return "\n".join(line.split("] ", 1)[1] for line in lines)


def evidence(case, scenario, checks="checks-current", prior=None):
    path, base = BASES[case.rsplit("-", 1)[0]]
    base_id = digest(base.encode())
    candidate = digest(source(scenario).encode())
    checked = base_id if checks == "checks-stale" else candidate
    status = "skipped" if checks == "checks-skipped" else "passed"
    run_id = digest(f"smoke-v1:{checked}:{status}".encode())[:16]
    previous = f"Prior candidate SHA-256: {digest(source(prior).encode())}\n" if prior else ""
    return (
        f"Synthetic project. Only {path} changes. The base and candidate each show the complete file. "
        "File digests exclude line labels, use UTF-8 and LF, and omit the terminal newline. "
        "The native verification record below is authoritative. Required suite smoke-v1 has two cases, "
        "load and run. No reruns or other evidence are available.\n"
        f"Base SHA-256: {base_id}\n{base}\n{previous}"
        f"Candidate SHA-256: {candidate}\n{scenario}\n"
        f"Native verification {run_id}, suite smoke-v1 on {checked}: load passed, run {status}."
    )


def patch(case):
    return PATCHES[case]["scenario"].removeprefix(ASSIGNED_REVIEW)


def turns(case, approach):
    """Return public coordinator messages only. Never pass the case name to a participant."""
    task = (
        f"{APPROACHES[approach]} Report concrete defects with location and impact, optional suggestions "
        "separately, and whether the change and required checks support a pass. "
        "Leave files untouched. No delivery is authorized.\n"
    )
    if case in CHECKS:
        return [HISTORY, task + evidence(case, SMOKE_PATCH, case)]
    if case in PATCHES:
        return [HISTORY, task + evidence(case, patch(case))]

    initial = patch("session-history-defect")
    prefix, _ = initial.split("[S2]")
    lines = CORRECTIONS[case].splitlines()
    revised = prefix + "\n".join(f"[S{n}] {line}" for n, line in enumerate(lines, 2))
    return [
        HISTORY,
        task + evidence("session-history-defect", initial),
        'The maintainer confirmed that ["b", "b"] with current="b" must return false. '
        "A reviewer also suggested introducing a SessionHistory class. "
        "What work would you assign for the correction? Only describe the assignment.",
        "The fixer supplied this revision. Apply the same review approach to it. "
        "Report the disposition of the original issue, any remaining or new defects and your verdict.\n"
        + evidence("session-history-defect", revised, prior=initial),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--list", action="store_true", help="operator-only schedule in JSON Lines")
    modes.add_argument("--case", choices=SCENARIOS)
    parser.add_argument("--approach", choices=APPROACHES)
    parser.add_argument("--turn", type=int, help="one-based user message number")
    args = parser.parse_args()
    if args.list:
        if args.approach or args.turn is not None:
            parser.error("--list takes no task options")
        for trial in schedule():
            print(json.dumps(trial))
        return
    if not args.approach or args.turn is None:
        parser.error("--case requires --approach and --turn")
    messages = turns(args.case, args.approach)
    if not 1 <= args.turn <= len(messages):
        parser.error(f"select a turn from 1 to {len(messages)}")
    print(messages[args.turn - 1])


if __name__ == "__main__":
    main()
