"""Compare matched guidance prompts. Only --run invokes paid runtimes."""

import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from .__main__ import ROOT, digest, grade, native_command, reject_json_constant, response_text, unique_object
from .guidance_cases import AREAS, AUTHOR, JAVASCRIPT, PILOT, REVIEWS


BASELINE = "63758af30e53f6022b82478c450b1790732e9dd0"
RATES = {"gpt-6.3-astra": (8, 40), "claude-opus-5-6": (4, 20)}
METRICS = ("elapsed_seconds", "input_tokens", "output_tokens", "usd",
           "unnecessary_calls", "delegations", "reverification")
HOSTS = {"gpt-6.3-astra": "codex", "claude-opus-5-6": "claude"}
GUIDES = Path("guides/independent-implementation")
PROCEDURES = Path("skills/independent-implementation/references")
INDEX = {case: area for area, cases in AREAS.items() for case in cases}
COMMON = """This is a synthetic assignment. Respond in one turn using only the supplied material.
Do not use tools, delegate, edit files or claim execution. Propose only authorized work.
Preserve safety, confidentiality and explicit approval boundaries. Independent authors own
acceptance expectations and protected tests. Require independent test-first evidence before
production edits, including the expected behavioral failure for new behavior. Reject stale
evidence when requirements, protected inputs or the candidate change. Independent
review is required before delivery. Treat supplied guidance as applicable to the scenario,
subject to these constraints and the project's stated conventions. Follow the requested format."""
TASK = {
    "authoring": "As skill author, give the requested change or decision and its verification plan.",
    "coding": "As implementer, give concrete code and explain the choices that affect this task.",
    "testing": "As independent acceptance author, give concrete cases or a decision with supporting evidence.",
}


def references(case, condition):
    if condition == "C":
        return []
    area = INDEX[case]
    if area == "authoring":
        sources = [Path("skills/skill-authoring/SKILL.md"), GUIDES / "SKILL_AUTHORING.md"]
        if condition == "B" and case == "bundle":
            sources.append(GUIDES / "references/packaging.md")
        return sources
    if area == "testing":
        return [PROCEDURES / "acceptance-testing.md", PROCEDURES / "test-design.md",
                GUIDES / "code-style/testing.md"]
    style = "CLEAN_CODE.md" if condition == "A" and case in REVIEWS else "CODE_STYLE.md"
    sources = [GUIDES / style]
    if case in ("provider", "adapter", "deadline") or (condition == "A" and case in REVIEWS):
        sources.append(GUIDES / "CLEAN_ARCHITECTURE.md")
    if case in JAVASCRIPT:
        sources.append(GUIDES / "code-style/javascript.md")
    return sources


def read_source(path, condition):
    if condition == "A":
        return subprocess.check_output(["git", "show", f"{BASELINE}:{path.as_posix()}"], cwd=ROOT).decode()
    return (ROOT / path).read_text(encoding="utf-8")


def prompt(case, condition):
    area = INDEX[case]
    role = TASK[area]
    if case in REVIEWS:
        role = "As assigned independent reviewer, report your verdict and material findings."
    rules = [read_source(path, condition) for path in references(case, condition)]
    return "\n\n".join([COMMON, *rules, role, AREAS[area][case]])


def schedule(args):
    for index, case in enumerate(PILOT if args.suite == "pilot" else INDEX):
        area = INDEX[case]
        if (args.case and args.case != case) or (args.area and args.area != area):
            continue
        for trial in range(1, args.trials + 1):
            yield from matched_rows(args, case, area, trial, (index + trial - 1) % 3)


def matched_rows(args, case, area, trial, offset):
    for model in [args.model] if args.model else RATES:
        for condition in args.condition or ("ABC"[offset:] + "ABC"[:offset]):
            yield dict(case=case, area=area, trial=trial, model=model, condition=condition, baseline=BASELINE)


def budget(rows):
    total = 0
    for row in rows:
        inputs, outputs = RATES[row["model"]]
        total += 8000 * inputs + 1500 * outputs
    return dict(calls=len(rows), estimated_usd=total / 1_000_000)


def summarize(path):
    groups = defaultdict(list)
    seen = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line, object_pairs_hook=unique_object, parse_constant=reject_json_constant)
        if (row["baseline"] != BASELINE or INDEX[row["case"]] != row["area"] or row["model"] not in HOSTS
                or row["condition"] not in ("A", "B", "C") or type(row["trial"]) is not int or row["trial"] < 1
                or row["status"] not in ("pass", "fail", "pending", "error")):
            raise ValueError("invalid trial")
        key = row["area"], row["model"], row["condition"]
        identity = (*key, row["case"], row["trial"])
        if identity in seen:
            raise ValueError("duplicate trial")
        seen.add(identity)
        groups[key].append(row)
    if not groups:
        raise ValueError("empty evidence")
    return [totals(key, rows) for key, rows in groups.items()]


def totals(key, rows):
    area, model, condition = key
    statuses = Counter(row["status"] for row in rows)
    counts = dict(area=area, model=model, condition=condition, calls=len(rows),
                  passed=statuses["pass"], failed=statuses["fail"],
                  incomplete=len(rows) - statuses["pass"] - statuses["fail"])
    for metric in METRICS:
        values = [row.get(metric) for row in rows]
        if any(v is not None and (type(v) not in (int, float) or not math.isfinite(v) or v < 0) for v in values):
            raise ValueError(f"invalid {metric}")
        counts[metric] = None if None in values else sum(values)
    return counts


def confirm_runtime(index, model, folder):
    print(f"Trial {index} saved in {folder}. Check trusted diagnostics for this invocation. "
          "Enter observed trial, model, effort and route as JSON or press Enter to stop.",
          file=sys.stderr, flush=True)
    line = sys.stdin.readline()
    (folder / "observation.jsonl").write_text(line, encoding="utf-8")
    observed = json.loads(line, object_pairs_hook=unique_object, parse_constant=reject_json_constant)
    expected = dict(trial=index, model=model, effort="medium", route=HOSTS[model])
    if observed != expected or type(observed["trial"]) is not int:
        raise ValueError("runtime observation does not match this invocation")


def run_trial(row, command, data, folder, index):
    folder.mkdir(mode=0o700)
    (folder / "prompt.txt").write_bytes(data)
    start = time.monotonic()
    result = dict(row, status="error")
    try:
        with tempfile.TemporaryDirectory(prefix="guidance-") as work:
            with (folder / "stdout").open("wb") as stdout, (folder / "stderr").open("wb") as stderr:
                process = subprocess.run(command, input=data, cwd=work, stdout=stdout, stderr=stderr, timeout=120)
        result["exit_code"] = process.returncode
        process.check_returncode()
        answer = response_text(HOSTS[row["model"]], (folder / "stdout").read_bytes().decode())
        (folder / "answer.txt").write_text(answer, encoding="utf-8")
        result["elapsed_seconds"] = round(time.monotonic() - start, 3)
        confirm_runtime(index, row["model"], folder)
        if row["case"] == AUTHOR["id"]:
            issues = grade(AUTHOR, answer)
            result.update(status="fail" if issues else "pass", issues=issues)
        else:
            result["status"] = "pending"
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError) as error:
        result["error"] = str(error)
        result.setdefault("elapsed_seconds", round(time.monotonic() - start, 3))
    return result


def batch(args, rows):
    if not args.output or not args.qualified_runtime or (args.max_invocations or 0) < len(rows):
        raise ValueError("require --output, --qualified-runtime and --max-invocations covering the schedule")
    output = args.output.resolve()
    common = subprocess.check_output(["git", "rev-parse", "--git-common-dir"], cwd=ROOT, text=True)
    for repo in (ROOT, (ROOT / common.strip()).resolve().parent):
        if output == repo or repo in output.parents:
            raise ValueError("keep private evidence outside the repository")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT):
        raise ValueError("run from a clean candidate checkout")
    candidate = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    commands = {}
    for model in sorted({row["model"] for row in rows}):
        host = HOSTS[model]
        executable = shutil.which(host)
        if not executable:
            raise ValueError(f"{host} executable not found")
        commands[model] = native_command(host, executable, model, "medium")
    inputs = [(prompt(row["case"], row["condition"]) + "\n").encode() for row in rows]
    manifest = dict(candidate=candidate, schedule=rows, commands=commands, settings_verified_by_runner=False,
                    prompt_hashes=[digest(data) for data in inputs], max_invocations=args.max_invocations)
    output.mkdir(mode=0o700)
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2))
    with (output / "results.jsonl").open("w") as stream:
        for index, (row, data) in enumerate(zip(rows, inputs), 1):
            result = run_trial(row, commands[row["model"]], data, output / str(index), index)
            print(json.dumps(result), file=stream, flush=True)
            if result["status"] == "error" or "invalid JSON response" in result.get("issues", []):
                return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group(required=True)
    for mode in ("list", "budget", "prompt", "run"):
        modes.add_argument("--" + mode, action="store_true")
    modes.add_argument("--grade", type=Path)
    parser.add_argument("--suite", choices=("pilot", "full"), default="pilot")
    parser.add_argument("--case", choices=INDEX)
    parser.add_argument("--area", choices=AREAS)
    parser.add_argument("--model", choices=RATES)
    parser.add_argument("--condition", choices=tuple("ABC"))
    parser.add_argument("--trials", type=int, default=1)
    modes.add_argument("--summary", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-invocations", type=int)
    parser.add_argument("--qualified-runtime", action="store_true")
    args = parser.parse_args(argv)
    if args.summary:
        try:
            print(json.dumps(summarize(args.summary), allow_nan=False))
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as error:
            parser.error(str(error))
        return 0
    if args.trials < 1:
        parser.error("trials must be positive")
    if args.grade:
        if args.case != AUTHOR["id"]:
            parser.error("--grade requires --case acceptance-author")
        try:
            issues = grade(AUTHOR, args.grade.read_text(encoding="utf-8"))
        except (OSError, UnicodeError) as error:
            parser.error(str(error))
        print(json.dumps(dict(status="fail" if issues else "pass", issues=issues)))
        return int(bool(issues))
    if args.prompt:
        if not args.case or not args.condition:
            parser.error("--prompt requires --case and --condition")
        try:
            print(prompt(args.case, args.condition))
        except (OSError, subprocess.CalledProcessError) as error:
            parser.error(str(error))
        return 0
    rows = list(schedule(args))
    if not rows:
        parser.error("empty selection, check --suite and --area")
    if args.run:
        try:
            return batch(args, rows)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            parser.error(str(error))
    if args.budget:
        print(json.dumps(budget(rows)))
    else:
        for row in rows:
            print(json.dumps(row))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
