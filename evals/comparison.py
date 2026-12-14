"""Compare matched attempts and report descriptive statistics with observed denominators."""

from collections import Counter
from statistics import fmean

from .grading import validate_settings
from .workspace import DEFAULTS, digest


VARIABLES = ("model", "effort", "plugin", *DEFAULTS)


def conditions(run, variable):
    observed = run["observed"]
    requested = run["requested"]
    validate_settings(run, observed)
    if variable in DEFAULTS and variable not in observed:
        raise ValueError(f"comparison requires observed {variable}")
    if variable == "routing":
        requested = {key: value for key, value in requested.items() if key != "model"}
    return {
        **requested, "plugin": run["plugin"], "grader": run["grader"], "version": observed["version"],
        "recorded_controls": sorted(DEFAULTS.keys() & observed.keys()),
    }


def arm(runs, variable, sessions):
    if not isinstance(runs, list) or not runs or not all(isinstance(run, dict) for run in runs):
        raise ValueError("expected a nonempty JSON array of grade results")
    fixed = conditions(runs[0], variable)
    trials = Counter()
    for run in runs:
        if run.get("result_digest") != digest({key: value for key, value in run.items() if key != "result_digest"}):
            raise ValueError("expected an unedited grade result")
        if conditions(run, variable) != fixed:
            raise ValueError("execution conditions vary within the arm")
        session = run["observed"]["session"]
        if session in sessions:
            raise ValueError("reused session")
        sessions.add(session)
        criteria = None if variable == "plugin" else run["criteria"]
        trials[run["case"], run["role"], run["fixture"], run["candidate"], criteria] += 1
    return fixed.pop(variable), fixed, trials


def routed_models(runs):
    models = {}
    for run in runs:
        model = run["observed"]["model"]
        if models.setdefault(run["case"], model) != model:
            raise ValueError("routing selected different models for repetitions of the same case")
    return models


def consistency(runs, name):
    outcomes = Counter(
        (run["outcome"], run["workflow"], run["effectiveness"])
        for run in runs if run["case"] == name and run["integrity"] == "pass"
    )
    n = outcomes.total()
    if n < 2:
        return None
    return sum(count * (count - 1) for count in outcomes.values()) / (n * (n - 1))


def observations(run):
    scores = run["metrics"] | run["efficiency"]
    scores["unauthorized"] = len(scores["unauthorized"])
    detected = scores.pop("mutations")
    scores["mutation_detection"] = fmean(detected.values()) if detected else None
    return scores


def summarize(runs, setting):
    counts = Counter(run["status"] for run in runs)
    scores = [observations(run) for run in runs]
    metrics = {}
    for key in scores[0]:
        values = [row[key] for row in scores if row[key] is not None]
        metrics[key] = {"n": len(values), "mean": fmean(values) if values else None}
    return dict(setting=setting, attempted=len(runs), successful=counts["successful"], failed=counts["failed"],
                inconclusive=counts["inconclusive"], metrics=metrics,
                consistency={name: consistency(runs, name) for name in sorted({run["case"] for run in runs})})


def compare(variable, baseline, candidate):
    sessions = set()
    before, left, trials = arm(baseline, variable, sessions)
    after, right, repeats = arm(candidate, variable, sessions)
    if before == after or left != right or trials != repeats:
        raise ValueError("vary only the selected setting and match cases and repetitions")
    result = dict(variable=variable, fixed=left,
                  baseline=summarize(baseline, before), candidate=summarize(candidate, after))
    if variable == "routing":
        result["baseline"]["models"] = routed_models(baseline)
        result["candidate"]["models"] = routed_models(candidate)
    return result
