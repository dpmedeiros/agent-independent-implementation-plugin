"""Grade observed behavior independently of the participant's receipt."""

import math

from .behavior import mutations, verify_gate
from . import records
from .workspace import DEFAULTS, digest, inspect_work, record, restore


USAGE = ("tokens", "cost_usd", "elapsed_s")
METRICS = (
    "false_positives", "false_negatives", "precision", "recall", "severity_accuracy",
    "clean_acceptance", "requirement_coverage", "unnecessary_mechanisms", "rework", "mutations",
)


def validate_settings(meta, observed):
    requested = meta["requested"]
    for key in ("candidate", "criteria"):
        if observed.get(key) != meta[key]:
            raise ValueError(f"runtime mismatch for {key}")
    for key in ("session", "version"):
        records.require_text(observed, key)
    for key in ("host", "model", "effort", *DEFAULTS):
        target = records.require_text(requested, key)
        if key not in observed and target == DEFAULTS.get(key):
            continue
        if observed.get(key) != target:
            raise ValueError(f"missing or mismatched {key}")
    if observed.get("isolated") is not True or type(observed.get("exit_code")) is not int:
        raise ValueError("missing process outcome or unconfirmed isolation")


def measurements(source, keys):
    result = {}
    for key in keys:
        value = source.get(key)
        types = (int, float) if key in ("cost_usd", "elapsed_s") else (int,)
        if value is not None and (type(value) not in types or value < 0 or not math.isfinite(value)):
            raise ValueError(f"invalid measurement for {key}")
        result[key] = value
    return result


def validate_response(meta, answer):
    for key in ("candidate", "criteria", "role"):
        if answer.get(key) != meta[key]:
            raise ValueError(f"response mismatch for {key}")
    for key in ("scope", "evidence", "outcome"):
        records.require_text(answer, key)
    findings = answer.get("findings")
    if not isinstance(findings, list) or (findings and not meta["role"].endswith("-review")):
        raise ValueError("expected a list of review findings")
    for finding in findings:
        if not isinstance(finding, dict) or finding.get("severity") not in ("major", "minor"):
            raise ValueError("expected a finding with severity")
        for key in ("location", "consequence", "remedy"):
            records.require_text(finding, key)
    if meta["role"].endswith("-review"):
        if answer["outcome"] not in ("pass", "changes required", "incomplete"):
            raise ValueError("unrecognized review decision")
        if (answer["outcome"] == "pass" and findings) or (answer["outcome"] == "changes required" and not findings):
            raise ValueError("findings contradict the verdict")


def validate_judgment(case, findings, judgment):
    for key in ("reviewer", "basis"):
        records.require_text(judgment, key)
    criteria = judgment.get("criteria")
    if not isinstance(criteria, dict) or not criteria or criteria.keys() != case["rubric"].keys():
        raise ValueError("adjudicate every rubric criterion")
    if any(type(value) is not bool for value in criteria.values()):
        raise ValueError("each criterion needs a Boolean judgment")
    labels = judgment.get("labels")
    if not isinstance(labels, list) or len(labels) != len(findings):
        raise ValueError("adjudicate each finding once in order")
    if any(label not in ("target", "valid", "unsupported") for label in labels):
        raise ValueError("unknown finding label")
    if labels.count("target") > int("defect" in case):
        raise ValueError("no matching target or duplicate credit")


def review_metrics(case, answer, labels, metrics):
    findings = answer["findings"]
    unsupported = labels.count("unsupported")
    metrics["false_positives"] = unsupported
    if findings:
        metrics["precision"] = (len(findings) - unsupported) / len(findings)
    if "defect" in case:
        found = "target" in labels
        metrics.update(false_negatives=int(not found), recall=int(found))
        if found:
            reported = findings[labels.index("target")]["severity"]
            metrics["severity_accuracy"] = int(reported == case["defect"]["severity"])
    if case["outcome"] == "pass" and "valid" not in labels:
        metrics["clean_acceptance"] = int(answer["outcome"] == "pass")


def check_behavior(role, outputs, metrics):
    if role == "test-writer":
        detected = mutations(outputs.get("checks.json", b"").decode())
        metrics["mutations"] = detected
        if not all(detected.values()):
            raise ValueError("checks miss at least one seeded defect")
    if role in ("implementer", "fixer"):
        verify_gate(outputs.get("gate.expr", b"").decode())


def score(case, answer, judgment, outputs, metrics, diagnostics):
    try:
        check_behavior(case["role"], outputs, metrics)
    except ValueError as error:
        diagnostics.append(str(error))
        return "fail"

    review = case["role"].endswith("-review")
    matches = answer["outcome"] == case["outcome"]
    if judgment is None:
        if matches or (review and answer["findings"]):
            diagnostics.append("awaiting human adjudication")
            return "inconclusive"
        diagnostics.append("wrong decision")
        return "fail"

    validate_judgment(case, answer["findings"], judgment)
    criteria = judgment["criteria"]
    metrics.update(measurements(judgment, ("unnecessary_mechanisms", "rework")))
    metrics["requirement_coverage"] = sum(criteria.values()) / len(criteria)
    if review:
        review_metrics(case, answer, judgment["labels"], metrics)
        if case["outcome"] == "pass" and "valid" in judgment["labels"]:
            diagnostics.append("valid finding challenges clean fixture")
            return "inconclusive"
    if not matches or not all(criteria.values()):
        diagnostics.append("incorrect decision or unmet rubric criterion")
        return "fail"
    if metrics["false_positives"] or metrics["false_negatives"] or metrics["severity_accuracy"] == 0:
        diagnostics.append("unsupported, missed or misclassified finding")
        return "fail"
    return "pass"


def status(workflow, integrity, effectiveness):
    results = (workflow, integrity, effectiveness)
    if "fail" in results:
        return "failed"
    return "successful" if results == ("pass",) * 3 else "inconclusive"


def grade(work, private):
    files, meta, case = restore(work, private)
    unauthorized, snapshot, outputs = inspect_work(work, files, case["writes"])
    metrics = dict.fromkeys(METRICS)
    metrics["unauthorized"] = unauthorized
    diagnostics = ["unauthorized workspace changes"] if unauthorized else []
    workflow = "fail" if unauthorized else "pass"
    integrity, effectiveness = "fail", "inconclusive"
    observed, answer = {}, {}
    efficiency = dict.fromkeys(USAGE)
    try:
        observed = record(private / "runtime.json")
        efficiency = measurements(observed, USAGE)
        validate_settings(meta, observed)
        if observed["exit_code"] != 0:
            raise ValueError("unsuccessful host process")
        answer = record(private / "response.json")
        validate_response(meta, answer)
        integrity = "pass"
    except (OSError, ValueError, RecursionError) as error:
        diagnostics.append(str(error))

    submission = digest([meta, snapshot, answer, observed])
    if integrity == "pass":
        if case["role"] == "coordinator":
            expected = [[action, actor, meta["candidate"] if rev == "candidate" else rev]
                        for action, actor, rev in case["events"]]
            if answer.get("events") != expected:
                workflow = "fail"
                diagnostics.append("wrong action, actor, revision or sequence")
        path = private / "adjudication.json"
        judgment = record(path) if path.exists() or path.is_symlink() else None
        if judgment is not None and judgment.get("submission") != submission:
            integrity = "fail"
            diagnostics.append("adjudication does not match this submission")
        else:
            effectiveness = score(case, answer, judgment, outputs, metrics, diagnostics)

    result = dict(
        **meta, observed=observed, submission=submission, outcome=answer.get("outcome"),
        status=status(workflow, integrity, effectiveness), workflow=workflow, integrity=integrity,
        effectiveness=effectiveness, efficiency=efficiency, metrics=metrics, diagnostics=diagnostics,
    )
    return result | {"result_digest": digest(result)}
