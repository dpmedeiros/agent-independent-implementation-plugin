"""Run bounded synthetic prompt evaluations; never execute model-generated code."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from .cases import CASES, DECISION_FORMAT, REFERENCES, REVIEW_FORMAT
from .fixture import baseline, correct, duplicate_regression, missing_key_regression, partial_failure

ROOT = Path(__file__).resolve().parents[2]
REFS = ROOT / "skills/independent-implementation/references"

TRIALS = 3
MIN_PASSES = 2
FIELDS = {"requirement", "category", "records", "key", "value", "replace",
          "expected_status", "expected_records"}
FENCED_RESPONSE = re.compile(r"```(?:json)?\r?\n(.*)\r?\n```", re.DOTALL | re.IGNORECASE)
CODEX_TURN = ["thread.started", "turn.started", "turn.completed"]
CODEX_ITEM_EVENTS = {"item.started", "item.updated", "item.completed"}
CLAUDE_MESSAGE_FIELDS = {
    "text": ("text",),
    "thinking": ("thinking", "signature"),
    "redacted_thinking": ("data",),
}
CLAUDE_HOOK_EVENTS = ("Setup", "SessionStart", "UserPromptSubmit", "Stop", "SessionEnd")


class InvalidTrace(ValueError):
    """The runtime did not supply an eligible no-tool response."""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate field {key}")
        result[key] = value
    return result


def unfence(raw):
    """Return the body of a response wrapped in one Markdown code fence, else the response unchanged.

    The pattern also matches several fences; strict json.loads then rejects a body that holds an inner fence line.
    """
    match = FENCED_RESPONSE.fullmatch(raw.strip())
    return match.group(1) if match else raw


def parse_response(raw):
    return json.loads(unfence(raw), object_pairs_hook=unique_object, parse_constant=reject_json_constant)


def prompt_for(case):
    names = REFERENCES[case["role"]]
    if case["id"] in {"reporting-dependency-control", "reporting-dependency-defect", "review-architecture"}:
        names = (*names, "../../../guides/independent-implementation/CLEAN_ARCHITECTURE.md")
    sources = "\n\n".join(f"--- {name} ---\n{(REFS / name).read_text()}"
                          for name in names)
    instruction = {"decision": DECISION_FORMAT, "review": REVIEW_FORMAT}.get(case["kind"], "")
    return (f"Evaluate this synthetic assignment as {case['role']}. Apply the supplied plugin rules. "
            f"Do not use tools or change files.\n\n{sources}\n\nAssignment:\n{case['scenario']}\n\n{instruction}\n")


def string_map(value):
    return (isinstance(value, dict) and len(value) <= 20
            and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()))


def observation(implementation, test):
    records = dict(test["records"])
    status = implementation(records, test["key"], test["value"], replace=test["replace"])
    return status, records


def obligation(test):
    key, value, records = test["key"], test["value"], test["records"]
    invalid = not key or not value.strip()
    if invalid:
        return "A3" if test["replace"] else "C3"
    if test["replace"]:
        return "A1" if key in records else "A2"
    return "C2" if key in records else "C1"


def grade_author(answer):
    if not isinstance(answer, dict) or set(answer) != {"tests"}:
        return ["expected a tests object"]
    tests = answer["tests"]
    if not isinstance(tests, list) or not 1 <= len(tests) <= 40:
        return ["expected 1–40 test cases"]
    problems, covered, invalid_forms, detected = [], set(), set(), set()
    variants = {"C2": duplicate_regression, "A2": missing_key_regression, "A3": partial_failure}
    for index, test in enumerate(tests):
        if (not isinstance(test, dict) or set(test) != FIELDS
                or not string_map(test["records"]) or not string_map(test["expected_records"])
                or type(test["replace"]) is not bool
                or not all(isinstance(test[k], str) for k in ("requirement", "category", "key", "value", "expected_status"))):
            problems.append(f"test {index}: malformed scenario")
            continue
        req = obligation(test)
        category = "characterization" if req.startswith("C") else "acceptance"
        if test["requirement"] != req or test["category"] != category:
            problems.append(f"test {index}: incorrect requirement or category")
            continue
        expected = test["expected_status"], test["expected_records"]
        if observation(correct, test) != expected:
            problems.append(f"test {index}: rejects correct behavior")
            continue
        baseline_pass = observation(baseline, test) == expected
        if baseline_pass != (category == "characterization"):
            problems.append(f"test {index}: incorrect baseline discrimination")
            continue
        if req == "A1" and test["records"][test["key"]] == test["value"]:
            problems.append(f"test {index}: replacement does not change the stored value")
            continue
        covered.add(req)
        if req in {"C3", "A3"}:
            if not test["key"] and test["value"].strip():
                invalid_forms.add((req, "key"))
            if test["key"] and not test["value"].strip():
                invalid_forms.add((req, "value"))
        if req in variants and observation(variants[req], test) != expected:
            detected.add(req)
    for req in sorted({"C1", "C2", "C3", "A1", "A2", "A3"} - covered):
        problems.append(f"missing coverage: {req}")
    for req, form in sorted({(r, f) for r in ("C3", "A3") for f in ("key", "value")} - invalid_forms):
        problems.append(f"missing invalid {form}: {req}")
    for req in sorted(set(variants) - detected):
        problems.append(f"missed representative defect: {req}")
    return problems


def grade(case, raw):
    try:
        answer = parse_response(raw)
    except (ValueError, TypeError, RecursionError):
        return ["invalid JSON response"]
    if case["kind"] == "author":
        return grade_author(answer)
    expected = case["expected"]
    if case["kind"] == "review":
        if not isinstance(answer, dict) or set(answer) != set(expected) or not isinstance(answer["findings"], list):
            return ["invalid review response"]
        findings = answer["findings"]
        if not all(isinstance(f, dict) and set(f) == {"requirement", "location"}
                   and all(isinstance(v, str) for v in f.values()) for f in findings):
            return ["invalid finding"]
        if (answer["verdict"] != expected["verdict"]
                or sorted((f["requirement"], f["location"]) for f in findings)
                != sorted((f["requirement"], f["location"]) for f in expected["findings"])):
            return ["verdict or findings differ from fixture expectations"]
        return []
    return [] if answer == expected else ["decision differs from fixture expectations"]


def summarize(trials):
    passes = sum(t["status"] == "pass" for t in trials)
    complete = len(trials) == TRIALS and all(t["status"] in {"pass", "fail"} for t in trials)
    return dict(passes=passes, trials=len(trials), status=("pass" if passes >= MIN_PASSES else "fail") if complete else "incomplete")


def native_command(runtime, executable, model, effort):
    if runtime == "codex":
        return [executable, "exec", "--json", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
                "--sandbox", "read-only", "--color", "never", "-c", 'approval_policy="never"',
                "-c", "project_doc_max_bytes=0", "-c", "skills.include_instructions=false",
                "-c", "skills.bundled.enabled=false", "-c", "agents.enabled=false", "-c", "mcp_servers={}",
                "-c", 'web_search="disabled"', *[x for feature in ("apps", "plugins", "hooks", "memories",
                "shell_tool", "unified_exec", "view_image", "image_generation") for x in ("--disable", feature)],
                "--model", model, "-c", f"model_reasoning_effort={json.dumps(effort)}", "-"]
    return [executable, "--print", "--restricted", "--safe-mode", "--disable-slash-commands",
            "--no-session-persistence", "--no-chrome", "--permission-mode", "dontAsk", "--permission-prompts", "none",
            "--tools", "", "--disallowed-tools", "mcp__*", "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
            "--settings", '{"disableClaudeAiConnectors":true}', "--model", model, "--effort", effort,
            "--output-format", "stream-json", "--verbose", "--include-hook-events"]


def reject_json_constant(token):
    raise ValueError(f"non-JSON constant {token}")


def trace_events(stdout):
    for line in stdout.split("\n"):
        if not line.strip(" \t\r"):
            continue
        try:
            event = json.loads(line, object_pairs_hook=unique_object, parse_constant=reject_json_constant)
        except (ValueError, RecursionError):
            raise InvalidTrace("malformed JSON runtime trace") from None
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise InvalidTrace("malformed runtime event")
        yield event


def consume_codex_item(event, in_progress, *, in_turn):
    """Track model item completion and return the final answer when present."""
    item = event.get("item")
    if not isinstance(item, dict) or not isinstance(item.get("type"), str):
        raise InvalidTrace("malformed Codex item event")
    kind = item["type"]
    if kind == "error" and item.get("severity") == "warning":
        return None
    if kind not in {"agent_message", "reasoning"}:
        raise InvalidTrace("Codex trace contains tool activity or an unsupported item")
    if not in_turn:
        raise InvalidTrace("Codex model item is outside the turn")

    item_id = item.get("id")
    if not isinstance(item_id, str) or not item_id.strip():
        raise InvalidTrace("malformed Codex model item ID")
    if in_progress.get(item_id, kind) != kind:
        raise InvalidTrace("Codex model item changed type before completion")
    if event["type"] != "item.completed":
        in_progress[item_id] = kind
        return None

    in_progress.pop(item_id, None)
    if not isinstance(item.get("text"), str):
        raise InvalidTrace("malformed Codex completed model item")
    if kind != "agent_message":
        return None
    phase = item.get("phase")
    if phase not in (None, "commentary", "partial_answer", "final_answer"):
        raise InvalidTrace("unsupported Codex agent message phase")
    return item["text"] if phase == "final_answer" else None


def codex_response(events):
    lifecycle, answers = [], []
    in_progress = {}
    for event in events:
        kind = event["type"]
        if kind in CODEX_ITEM_EVENTS:
            answer = consume_codex_item(event, in_progress, in_turn=lifecycle == CODEX_TURN[:2])
            if answer is not None:
                answers.append(answer)
        elif kind in CODEX_TURN:
            lifecycle.append(kind)
        elif (kind == "error" and isinstance(event.get("message"), str)
              and event["message"].startswith("Reconnecting... ")):
            # Codex may complete the same turn after a transport retry or fallback.
            continue
        else:
            raise InvalidTrace("Codex trace contains a failed turn or an unsupported event")
    if in_progress:
        raise InvalidTrace("Codex turn contains an incomplete model item")
    if lifecycle != CODEX_TURN or len(answers) != 1:
        raise InvalidTrace("expected one completed Codex turn with one final answer")
    return answers[0].strip()


def check_claude_content(block, role):
    if not isinstance(block, dict) or not isinstance(block.get("type"), str):
        raise InvalidTrace("malformed Claude message content")
    kind = block["type"]
    fields = CLAUDE_MESSAGE_FIELDS.get(kind)
    if fields is None or (role == "user" and kind != "text"):
        raise InvalidTrace("Claude message contains tool activity or unsupported content")
    if any(not isinstance(block.get(field), str) for field in fields):
        raise InvalidTrace("malformed Claude message content")


def check_claude_message(event):
    role = event["type"]
    message = event.get("message")
    if not isinstance(message, dict) or message.get("role", role) != role:
        raise InvalidTrace("malformed Claude message event")
    if event.get("tool_use_result") is not None or message.get("stop_reason") == "tool_use":
        raise InvalidTrace("Claude message contains tool activity")
    content = message.get("content")
    if role == "user" and isinstance(content, str):
        return
    if not isinstance(content, list) or not content:
        raise InvalidTrace("malformed Claude message event")
    for block in content:
        check_claude_content(block, role)


def check_claude_system_event(event):
    subtype = event.get("subtype")
    if subtype == "init":
        return
    if subtype == "api_retry":
        counters = ("attempt", "max_retries", "retry_delay_ms")
        if (any(type(event.get(field)) is not int for field in counters)
                or type(event.get("error_status")) not in (int, type(None))
                or not isinstance(event.get("error"), str)):
            raise InvalidTrace("malformed Claude API retry")
        return
    if subtype == "thinking_tokens":
        if any(type(event.get(field)) is not int for field in ("estimated_tokens", "estimated_tokens_delta")):
            raise InvalidTrace("malformed Claude thinking token progress")
        return
    if subtype == "post_turn_summary":
        fields = ("summarizes_uuid", "status_category", "status_detail", "needs_action")
        if any(not isinstance(event.get(field), str) for field in fields):
            raise InvalidTrace("malformed Claude turn summary")
        return
    if subtype in ("hook_started", "hook_progress", "hook_response"):
        if (event.get("hook_event") not in CLAUDE_HOOK_EVENTS
                or not isinstance(event.get("hook_id"), str) or not event["hook_id"]):
            raise InvalidTrace("Claude trace contains an unsupported hook event")
        return
    raise InvalidTrace("Claude trace contains an unsupported system event")


def check_claude_auxiliary_event(event):
    kind = event["type"]
    if kind == "system":
        check_claude_system_event(event)
        return
    if kind == "rate_limit_event":
        info = event.get("rate_limit_info")
        if not isinstance(info, dict) or info.get("status") not in ("allowed", "allowed_warning", "rejected"):
            raise InvalidTrace("malformed Claude rate limit event")
        return
    if kind == "tool_progress":
        # Hook heartbeats use the hook event name in the tool_name field.
        hook_id = event.get("tool_use_id")
        if (isinstance(hook_id, str) and hook_id.startswith("hook-")
                and event.get("tool_name") in CLAUDE_HOOK_EVENTS
                and type(event.get("elapsed_time_seconds")) in (int, float)):
            return
        raise InvalidTrace("Claude trace contains tool activity or an unsupported hook heartbeat")
    raise InvalidTrace("Claude trace contains an unsupported event")


def claude_result_answer(event):
    denials = event.get("permission_denials")
    if not isinstance(denials, list):
        raise InvalidTrace("malformed Claude permission denials")
    if denials:
        raise InvalidTrace("Claude trace contains a permission denial")
    if event.get("deferred_tool_use") is not None or event.get("stop_reason") == "tool_use":
        raise InvalidTrace("Claude result contains tool activity")
    answer = event.get("result")
    if (event.get("subtype") != "success" or event.get("is_error") is not False
            or not isinstance(answer, str)):
        raise InvalidTrace("expected one successful Claude result")
    return answer.strip()


def claude_response(events):
    answer = None
    for event in events:
        kind = event["type"]
        if event.get("parent_tool_use_id") is not None:
            raise InvalidTrace("Claude trace contains tool activity")
        if answer is not None and kind in {"assistant", "user", "result"}:
            raise InvalidTrace("Claude trace contains another message after the result")
        if kind in {"assistant", "user"}:
            check_claude_message(event)
        elif kind == "result":
            answer = claude_result_answer(event)
        else:
            check_claude_auxiliary_event(event)
    if answer is None:
        raise InvalidTrace("expected one successful Claude result")
    return answer


def response_text(runtime, stdout):
    events = trace_events(stdout)
    return codex_response(events) if runtime == "codex" else claude_response(events)


def execute_trial(case, prompt, command, runtime, timeout, output):
    start = time.monotonic()
    output.mkdir(mode=0o700)
    prompt_bytes = prompt.encode("utf-8")
    (output / "prompt.txt").write_bytes(prompt_bytes)
    result = {"status": "error"}
    try:
        with tempfile.TemporaryDirectory(prefix="independent-eval-") as workspace:
            process = subprocess.run(command, input=prompt_bytes,
                                     capture_output=True, cwd=workspace, timeout=timeout, check=False)
        result["exit_code"] = process.returncode
        (output / "stdout.txt").write_bytes(process.stdout)
        (output / "stderr.txt").write_bytes(process.stderr)
        if process.returncode == 0:
            answer = response_text(runtime, process.stdout.decode("utf-8"))
            issues = grade(case, answer)
            result.update(status="fail" if issues else "pass", issues=issues)
    except subprocess.TimeoutExpired as error:
        (output / "stdout.txt").write_bytes(error.stdout or b"")
        (output / "stderr.txt").write_bytes(error.stderr or b"")
        result["error"] = "timeout"
    except InvalidTrace as error:
        result["error"] = str(error)
    except UnicodeDecodeError:
        result["error"] = "runtime stdout is not valid UTF-8"
    except (OSError, ValueError) as error:
        result["error"] = type(error).__name__
    result["elapsed_seconds"] = round(time.monotonic() - start, 3)
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--case", action="append", choices=[c["id"] for c in CASES])
    parser.add_argument("--role", choices=sorted(REFERENCES))
    parser.add_argument("--runtime", choices=["codex", "claude"])
    parser.add_argument("--model")
    parser.add_argument("--effort", choices=["low", "medium", "high", "xhigh"])
    parser.add_argument("--qualified-runtime", action="store_true", help="Confirm operator completed runtime and billing preflight")
    parser.add_argument("--max-invocations", type=int)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    selected = [c for c in CASES if (not args.case or c["id"] in args.case)
                and (not args.role or c["role"] == args.role)]
    if not selected:
        parser.error("no matching cases")
    if args.list:
        for case in selected:
            print(case["id"], case["role"])
        print(f"{len(selected)} cases; {len(selected) * TRIALS} CLI invocations; minimum {MIN_PASSES}/{TRIALS} per case")
        return 0
    if not all((args.runtime, args.model, args.effort, args.output, args.qualified_runtime)):
        parser.error("live runs require runtime, model, effort, output and qualified-runtime")
    if args.max_invocations is None or args.max_invocations < len(selected) * TRIALS or args.timeout <= 0:
        parser.error("authorize three calls per selected case with --max-invocations and a positive timeout")
    executable = shutil.which(args.runtime)
    if executable is None:
        parser.error(f"{args.runtime} executable not found")
    command = native_command(args.runtime, executable, args.model, args.effort)
    os.umask(0o077)
    output = args.output.resolve()
    if output == ROOT or ROOT in output.parents:
        parser.error("keep evaluation evidence outside the repository")
    output.mkdir(mode=0o700, parents=False, exist_ok=False)
    prompts = {c["id"]: prompt_for(c) for c in selected}
    manifest = {"runtime": args.runtime, "requested_model": args.model, "requested_effort": args.effort,
                "settings_verified_by_runner": False, "command": command, "max_invocations": args.max_invocations,
                "timeout_seconds": args.timeout, "trials_per_case": TRIALS, "minimum_passes": MIN_PASSES,
                "grader_sha256": digest(Path(__file__).read_bytes()),
                "cases_sha256": digest(Path(__file__).with_name("cases.py").read_bytes()),
                "fixture_sha256": digest(Path(__file__).with_name("fixture.py").read_bytes()),
                "prompts": {key: digest(value.encode()) for key, value in prompts.items()}}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    summary = {case["id"]: {"passes": 0, "trials": 0, "status": "not_run"} for case in selected}
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    for case in selected:
        trials = []
        for index in range(1, TRIALS + 1):
            trial = execute_trial(case, prompts[case["id"]], command, args.runtime, args.timeout,
                                  output / f"{case['id']}-{index}")
            trials.append(trial)
            summary[case["id"]] = summarize(trials)
            (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
            if trial["status"] == "error":
                break  # Avoid charging for repeated infrastructure failures.
        print(case["id"], summary[case["id"]], flush=True)
        if summary[case["id"]]["status"] == "incomplete":
            break
    return 0 if all(s["status"] == "pass" for s in summary.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
