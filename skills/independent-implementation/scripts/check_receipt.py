"""Compare a review receipt with the coordinator's recorded observations."""

import argparse
import json
from pathlib import Path
import re
import sys


RUNNER_FIELDS = ("executable", "version", "policy_digest", "tools_digest", "access_scope")
REQUEST_FIELDS = ("provider", "auth_route", "model", "effort")
CONTEXT_BINDINGS = ("role", "scope", "session", "request")
VERIFICATION_REFERENCES = ("baseline", "authorship", "suite", "inventory", "run", "effectiveness")
REPORT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


class InvalidEvidence(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


def unique_fields(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"duplicate JSON field {key!r}")
        record[key] = value
    return record


def reject_constant(value):
    raise ValueError(f"invalid JSON constant {value}")


def read_record(path):
    try:
        with path.open(encoding="utf-8") as source:
            record = json.load(source, object_pairs_hook=unique_fields, parse_constant=reject_constant)
    except (OSError, ValueError) as error:
        raise ValueError(f"{path}: {error}") from error
    if not isinstance(record, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return record


def require_text(record, key):
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"expected nonblank text for {key!r}")
    return value


def required_request_fields(args, *records):
    """Optional effort can be absent everywhere. Any declaration still requires full agreement."""
    if args.effort_optional and all("effort" not in record for record in records):
        return tuple(key for key in REQUEST_FIELDS if key != "effort")
    return REQUEST_FIELDS


def check_receipt(qualified, observed, receipt, candidate, criteria, request_fields=REQUEST_FIELDS):
    for key in (*RUNNER_FIELDS, *request_fields):
        if require_text(qualified, key) != observed.get(key):
            raise ValueError(f"observed {key!r} differs from qualification")

    expected = {key: observed[key] for key in request_fields}
    expected.update(candidate=candidate, criteria=criteria)
    for key, value in expected.items():
        if require_text(receipt, key) != value:
            raise ValueError(f"receipt {key!r} differs from the expected identity")

    require_text(receipt, "session")
    require_text(receipt, "scope")
    exit_code = receipt.get("exit_code")
    if type(exit_code) is not int or exit_code != 0:
        raise ValueError("receipt requires an integer exit_code of zero")
    if receipt.get("verdict") != "pass" or receipt.get("findings") != []:
        raise ValueError("receipt requires a pass verdict and an empty findings array")


def formal_text(record, key, section):
    try:
        return require_text(record, key)
    except ValueError as error:
        raise InvalidEvidence(f"{section}.{key}", "Expected nonblank text.") from error


def formal_object(record, key, section):
    value = record.get(key)
    if not isinstance(value, dict):
        raise InvalidEvidence(f"{section}.{key}", "Expected a JSON object.")
    return value


def match_fields(record, section, expected, *, required=None):
    """Check every required identity and any optional identity declared by this source."""
    for key, value in expected.items():
        if required is not None and key not in required and key not in record:
            continue
        if formal_text(record, key, section) != value:
            raise InvalidEvidence(f"{section}.{key}", "Does not match the expected identity.")


def check_review_identities(qualified, observed, receipt, context, candidate, criteria, request_fields):
    config = {key: formal_text(qualified, key, "qualified") for key in (*RUNNER_FIELDS, *request_fields)}
    bindings = {key: formal_text(context, key, "context") for key in CONTEXT_BINDINGS}
    bindings.update(candidate=candidate, criteria=criteria)
    expected = {**config, **bindings}
    if any("reviewer" in record for record in (qualified, observed, receipt, context)):
        expected["reviewer"] = formal_text(observed, "reviewer", "observed")

    match_fields(context, "context", expected, required=CONTEXT_BINDINGS)
    match_fields(qualified, "qualified", expected, required=bindings)
    match_fields(observed, "observed", expected)
    receipt_fields = (*request_fields, "candidate", "criteria", "scope", "session")
    match_fields(receipt, "receipt", expected, required=receipt_fields)


def check_formal_review(qualified, observed, receipt, context, candidate, criteria, request_fields=REQUEST_FIELDS):
    if type(context.get("v")) is not int or context["v"] != 1:
        raise InvalidEvidence("context.v", "Expected formal context version 1.")

    check_review_identities(qualified, observed, receipt, context, candidate, criteria, request_fields)
    exit_code = receipt.get("exit_code")
    if type(exit_code) is not int:
        raise InvalidEvidence("receipt.exit_code", "Expected an integer process outcome.")
    verdict = receipt.get("verdict")
    if verdict not in ("pass", "changes required", "incomplete"):
        raise InvalidEvidence("receipt.verdict", "Expected a supported review verdict.")
    check_findings(receipt.get("findings"), verdict)

    issues = []
    if exit_code != 0:
        issues.append({"field": "receipt.exit_code", "message": "The review process did not complete successfully."})
    if verdict != "pass":
        issues.append({"field": "receipt.verdict", "message": "The review requires follow-up."})
    return issues


def check_findings(findings, verdict):
    fields = ("severity", "location", "description")
    if not isinstance(findings, list) or not all(
        isinstance(finding, dict) and all(
            isinstance(finding.get(key), str) and finding[key].strip() for key in fields
        )
        for finding in findings
    ):
        raise InvalidEvidence("receipt.findings", "Expected structured review findings.")
    if (verdict == "pass" and findings) or (verdict == "changes required" and not findings):
        raise InvalidEvidence("receipt.findings", "The findings are inconsistent with the verdict.")


def check_protection(protection):
    for key in ("mode", "required"):
        if protection.get(key) not in ("cooperative", "enforced"):
            raise InvalidEvidence(f"verification.protection.{key}", "Expected cooperative or enforced protection.")
    formal_text(protection, "source", "verification.protection")
    if protection["mode"] == "cooperative" and protection["required"] == "enforced":
        return [{"field": "verification.protection", "message": "Enforced protection is required."}]
    return []


def unique_ids(record, key, section):
    values = record.get(key)
    if not isinstance(values, list) or not all(isinstance(value, str) and value.strip() for value in values):
        raise InvalidEvidence(f"{section}.{key}", "Expected an array of nonblank identifiers.")
    identifiers = set(values)
    if len(values) != len(identifiers):
        raise InvalidEvidence(f"{section}.{key}", "Duplicate identifiers.")
    return identifiers


def check_requirement(requirement, record, frozen):
    section = f"verification.requirements.{requirement}"
    if not isinstance(record, dict):
        raise InvalidEvidence(section, "Expected a JSON object.")
    expected = unique_ids(record, "expected", section)
    if not expected or expected != frozen:
        raise InvalidEvidence(f"{section}.expected", "Expected cases must match the nonempty frozen selection.")
    passed = unique_ids(record, "passed", section)
    if not passed <= expected:
        raise InvalidEvidence(f"{section}.passed", "Passed cases must belong to the expected selection.")
    if passed != expected:
        return {"field": f"{section}.passed", "requirement": requirement, "message": "Mandatory cases remain unpassed."}
    return None


def check_requirements(verification):
    frozen = formal_object(verification, "frozen_cases", "verification")
    requirements = formal_object(verification, "requirements", "verification")
    if not requirements or requirements.keys() != frozen.keys():
        raise InvalidEvidence("verification.requirements", "Expected the complete frozen requirement selection.")
    issues = []
    for requirement, record in requirements.items():
        if not REPORT_ID.fullmatch(requirement):
            raise InvalidEvidence("verification.requirements", "Expected a safe requirement identifier.")
        cases = unique_ids(frozen, requirement, "verification.frozen_cases")
        issue = check_requirement(requirement, record, cases)
        if issue:
            issues.append(issue)
    return issues


def check_correction(correction, candidate, section, remaining):
    if not isinstance(correction, dict):
        raise InvalidEvidence(section, "Expected a JSON object.")
    match_fields(correction, section, {"candidate": candidate})
    finding = formal_text(correction, "finding", section)
    if finding not in remaining:
        raise InvalidEvidence(f"{section}.finding", "Unexpected or duplicate finding.")
    remaining.remove(finding)
    formal_text(correction, "check", section)
    status = correction.get("status")
    if status not in ("open", "closed"):
        raise InvalidEvidence(f"{section}.status", "Expected an open or closed correction.")
    if status == "open":
        return [{"field": section, "message": "An earlier finding remains open."}]
    return []


def check_corrections(verification, candidate):
    remaining = unique_ids(verification, "required_findings", "verification")
    if not all(REPORT_ID.fullmatch(finding) for finding in remaining):
        raise InvalidEvidence("verification.required_findings", "Expected safe finding identifiers.")
    corrections = verification.get("corrections")
    if not isinstance(corrections, list) or "correction" in verification:
        raise InvalidEvidence("verification.corrections", "Supply all dispositions in one corrections array.")
    issues = []
    for index, correction in enumerate(corrections):
        issues.extend(check_correction(correction, candidate, f"verification.corrections.{index}", remaining))
    for finding in sorted(remaining):
        issues.append({"field": "verification.corrections", "finding": finding, "message": "Missing disposition."})
    return issues


def check_corrective_binding(qualified, observed, receipt, context, verification):
    corrective = qualified.get("corrective")
    if type(corrective) is not bool:
        raise InvalidEvidence("qualified.corrective", "Expected a JSON boolean.")

    coverage = formal_object(verification, "review_coverage", "verification")
    for section, record in (
        ("observed", observed),
        ("receipt", receipt),
        ("context", context),
        ("verification", verification),
        ("verification.review_coverage", coverage),
    ):
        if "corrective" in record and record["corrective"] is not corrective:
            raise InvalidEvidence(f"{section}.corrective", "Expected the boolean from the qualified request.")


def check_review_coverage(verification, qualified, observed):
    section = "verification.review_coverage"
    coverage = formal_object(verification, "review_coverage", "verification")
    mode = formal_text(qualified, "review_mode", "qualified")
    whole_scope = formal_text(qualified, "whole_scope", "qualified")
    if mode not in ("full", "focused"):
        raise InvalidEvidence("qualified.review_mode", "Expected full or focused review.")
    match_fields(coverage, section, {"mode": mode, "scope": observed["scope"]})
    if mode == "full":
        match_fields(observed, "observed", {"scope": whole_scope})
    if mode == "focused" or "criteria" in coverage:
        match_fields(coverage, section, {"criteria": observed["criteria"]})

    issues = []
    needs_fresh_reviewer = (
        qualified["corrective"] or "prior_reviewer" in coverage
        or mode == "focused" or bool(verification["required_findings"])
    )
    if needs_fresh_reviewer or "reviewer" in coverage:
        match_fields(coverage, section, {"reviewer": formal_text(observed, "reviewer", "observed")})
    if needs_fresh_reviewer:
        prior = coverage.get("prior_reviewer")
        if not isinstance(prior, str) or not prior.strip() or prior == observed["reviewer"]:
            issues.append({"field": f"{section}.prior_reviewer", "message": "A fresh reviewer must review in full."})
    if mode == "full":
        return issues

    for key in ("prior_scope", "unchanged_dependencies", "comparison"):
        value = coverage.get(key)
        if not isinstance(value, str) or not value.strip():
            issues.append({"field": f"{section}.{key}", "message": "Missing reuse evidence. Reuse is not confirmed."})
    if coverage.get("prior_criteria") != observed["criteria"]:
        issues.append({"field": f"{section}.prior_criteria", "message": "Criteria unconfirmed. Reuse is not confirmed."})
    return issues


def check_verification(verification, qualified, observed):
    candidate = observed["candidate"]
    for key in VERIFICATION_REFERENCES:
        formal_text(verification, key, "verification")
    match_fields(verification, "verification", {
        "candidate": candidate,
        "run_candidate": candidate,
        "run_suite": verification["suite"],
    })

    issues = check_protection(formal_object(verification, "protection", "verification"))
    issues.extend(check_requirements(verification))
    issues.extend(check_corrections(verification, candidate))
    issues.extend(check_review_coverage(verification, qualified, observed))
    return issues


def read_formal_record(path, section):
    try:
        return read_record(path)
    except (ValueError, RecursionError) as error:
        # Parser and filesystem exceptions can contain private values and paths.
        raise InvalidEvidence(section, "Expected a readable, unambiguous JSON object.") from error


def run_formal_check(args):
    try:
        qualified = read_formal_record(args.qualified, "qualified")
        observed = read_formal_record(args.observed, "observed")
        receipt = read_formal_record(args.receipt, "receipt")
        context = read_formal_record(args.formal_context, "context")
        fields = required_request_fields(args, qualified, observed, receipt, context)
        issues = check_formal_review(qualified, observed, receipt, context, args.candidate, args.criteria, fields)
        verification = formal_object(context, "verification", "context")
        check_corrective_binding(qualified, observed, receipt, context, verification)
        issues.extend(check_verification(verification, qualified, observed))
    except InvalidEvidence as error:
        print(json.dumps({"status": "invalid", "issues": [{"field": error.field, "message": str(error)}]}))
        return 2

    status = "nonpassing" if issues else "pass"
    print(json.dumps({"status": status, "issues": issues}))
    return 1 if issues else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("qualified", type=Path)
    parser.add_argument("observed", type=Path)
    parser.add_argument("receipt", type=Path)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--criteria", required=True)
    parser.add_argument("--effort-optional", action="store_true",
                        help="allow effort to be absent from every record when policy permits")
    parser.add_argument("--formal-context", type=Path, help="check a trusted version 1 formal context")
    args = parser.parse_args()

    if args.formal_context is not None:
        return run_formal_check(args)

    try:
        qualified = read_record(args.qualified)
        observed = read_record(args.observed)
        receipt = read_record(args.receipt)
        fields = required_request_fields(args, qualified, observed, receipt)
        check_receipt(qualified, observed, receipt, args.candidate, args.criteria, fields)
    except ValueError as error:
        print(f"Review pending: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
