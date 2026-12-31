"""The cost record (U1 to U8): what each model run cost, kept in costs.jsonl, and `improve report`, which sums it.

A model run's standard output goes to a private file that is unlinked once open, so no path names it, and its standard
error goes to the run log. When the process has ended and its group is dead, `Recording.finish` reads at most 1 MiB of
that file, appends the result text to the log and appends one line to costs.jsonl. Claude Code reports `total_cost_usd`
and `modelUsage` in the one JSON object it prints; the loop keeps no price table, and a cost it can't use is `None`,
never 0. A failure to read or write the record is logged and never changes the run.
"""

from datetime import datetime
import json
import os
from pathlib import Path
import tempfile
import time
from typing import NamedTuple

from loop import common, state as loop_state, transcripts

FILE_NAME = "costs.jsonl"
OUTPUT_LIMIT = 1 << 20
LOG_LIMIT = 64 * 1024
REPORT_DAYS = 90
DAY_SECONDS = 24 * 3600
# No number above this is a count or an amount, which keeps every sum finite.
LARGEST = 10 ** 15
RUN_KINDS = ("review", "follow-up", "fix")
COUNT_KEYS = ("input", "output", "cache_read", "cache_write")
# The keys of a model's entry in a line, each with the field of Claude Code's `modelUsage` it comes from.
CLAUDE_FIELDS = {"input": "inputTokens", "output": "outputTokens", "cache_read": "cacheReadInputTokens",
                 "cache_write": "cacheCreationInputTokens", "cost_usd": "costUSD"}
STORED_FIELDS = {key: key for key in CLAUDE_FIELDS}
FIX_REASONS = ("shipped", "pushed", "applied")


class Reading(NamedTuple):
    """What a run's output gave: the text for the log, the total cost and the costs by model, None when unusable."""

    text: str
    cost_usd: float | None
    models: dict | None


class Line(NamedTuple):
    """A line of costs.jsonl as the report uses it."""

    at: float
    run: str
    seconds: int
    cost_usd: float | None
    models: dict | None


# Reading a run's output


def amount(value: object) -> float | None:
    """Return a number that is at least 0 and at most LARGEST, else None: a boolean, text, NaN and infinity aren't."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if 0 <= value <= LARGEST else None


def is_count(value: object) -> bool:
    return isinstance(value, int) and amount(value) is not None


def model_usage(entry: object, fields: dict[str, str]) -> dict | None:
    """Return a model's four counts and its cost, read from the entry's `fields`, or None when one can't be used."""
    if not isinstance(entry, dict):
        return None
    found = {key: entry.get(field) for key, field in fields.items()}
    if not all(is_count(found[key]) for key in COUNT_KEYS) or amount(found["cost_usd"]) is None:
        return None
    return found


def usable_costs(total: object, usage: object, fields: dict[str, str]) -> tuple[float | None, dict | None]:
    """Return the total cost and the models of a run, or (None, None) when either can't be used. A total of 0 is
    unknown too, since a session that crashed reports zeros."""
    if not amount(total) or not isinstance(usage, dict) or not usage:
        return None, None
    models = {name: model_usage(entry, fields) for name, entry in usage.items()}
    return (total, models) if all(models.values()) else (None, None)


def read_result(data: bytes) -> Reading:
    """Read the bytes a run printed. More than 1 MiB, or not one JSON object, gives no cost and the log its first 64
    KiB. An object keeps its costs, and gives the log its `result` text when it has one, else the first 64 KiB."""
    shown = data[:LOG_LIMIT].decode("utf-8", errors="replace")
    if len(data) > OUTPUT_LIMIT:
        return Reading(shown, None, None)
    try:
        document = json.loads(data.decode("utf-8"))
    except common.JSON_ERRORS:
        return Reading(shown, None, None)
    if not isinstance(document, dict):
        return Reading(shown, None, None)
    result = document.get("result")
    return Reading(result if isinstance(result, str) and result else shown,
                   *usable_costs(document.get("total_cost_usd"), document.get("modelUsage"), CLAUDE_FIELDS))


def read_output(output) -> bytes:
    """Return at most OUTPUT_LIMIT + 1 bytes from the start of the open file, which tell whether it holds more."""
    data = b""
    while len(data) <= OUTPUT_LIMIT:
        chunk = os.pread(output.fileno(), OUTPUT_LIMIT + 1 - len(data), len(data))
        if not chunk:
            break
        data += chunk
    return data


# Recording a run


def log_problem(state: Path, text: str) -> None:
    try:
        common.log_line(state, text)
    except OSError:
        pass


class Recording:
    """The record of one model run. `output` is the private file for its standard output, or None when none could be
    made. `who` names the run: {"run": "review" or "follow-up", "session": id} or {"run": "fix", "item": number}."""

    def __init__(self, state: Path, who: dict, log) -> None:
        self.state, self.who, self.log = state, who, log
        self.started = time.monotonic()
        try:
            self.output = tempfile.TemporaryFile(dir=state)
        except OSError as error:
            self.output = None
            log_problem(state, f"couldn't keep the output of a run for {FILE_NAME}: {error}")

    def finish(self, code: int | None) -> None:
        """Read the output of the run that ended with `code` (None when the loop stopped it), put its result text in the
        log and append its line. The run's process group is dead. Nothing here changes the run: a failure is logged."""
        seconds = int(time.monotonic() - self.started)
        reading = Reading("", None, None)
        try:
            if self.output is not None:
                reading = read_result(read_output(self.output))
            if reading.text:
                # The log's own buffer would keep the text after a failed write and fail its close. Flush what the
                # loop wrote before, then write straight to the file: a failure leaves nothing pending.
                self.log.flush()
                data = (reading.text.rstrip("\n") + "\n").encode("utf-8", errors="backslashreplace")
                while data:
                    data = data[os.write(self.log.fileno(), data):]
        except OSError as error:
            log_problem(self.state, f"couldn't read the output of a run for {FILE_NAME}: {error}")
        line = {"at": loop_state.now_text(), **self.who, "seconds": seconds, "exit": code,
                "cost_usd": reading.cost_usd, "models": reading.models}
        try:
            common.append_to_note_file(self.state / FILE_NAME, "\n" + json.dumps(line))
        except OSError as error:
            log_problem(self.state, f"couldn't append to {self.state / FILE_NAME}: {error}")

    def close(self) -> None:
        if self.output is not None:
            self.output.close()


# improve report (U6)


def stored_line(entry: object) -> Line | None:
    """Return a line of costs.jsonl, or None when it isn't one. A cost that can't be used makes the line unknown."""
    if not isinstance(entry, dict) or entry.get("run") not in RUN_KINDS:
        return None
    at = transcripts.parse_time(entry.get("at"))
    if at is None:
        return None
    seconds = entry.get("seconds")
    cost, models = usable_costs(entry.get("cost_usd"), entry.get("models"), STORED_FIELDS)
    return Line(at, entry["run"], seconds if is_count(seconds) else 0, cost, models)


def read_record(state: Path) -> list[Line]:
    """Return the lines of costs.jsonl, skipping and logging the damaged ones. Raises NotRegularFile for a link or a
    file of another kind."""
    try:
        descriptor = common.open_note_file(state / FILE_NAME, os.O_RDONLY)
    except FileNotFoundError:
        return []
    with os.fdopen(descriptor, "rb") as file:
        raw = [each for each in file.read().split(b"\n") if each.strip()]
    lines = [stored_line(loop_state.parse_line(each.decode("utf-8", errors="replace"))) for each in raw]
    if None in lines:
        log_problem(state, f"{FILE_NAME} has {lines.count(None)} damaged lines, which the report skips")
    return [line for line in lines if line is not None]


def money(value: float) -> str:
    return f"${value:,.2f}"


def duration(seconds: int) -> str:
    minutes = seconds // 60
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def model_lines(runs: list[Line]) -> list[str]:
    """One line for each model, highest cost first, summing the runs whose cost is known."""
    totals: dict[str, dict] = {}
    for run in runs:
        for name, usage in run.models.items():
            total = totals.setdefault(name, dict.fromkeys(STORED_FIELDS, 0))
            for key in STORED_FIELDS:
                total[key] += usage[key]
    ordered = sorted(totals.items(), key=lambda entry: (-entry[1]["cost_usd"], entry[0]))
    return [f"  {loop_state.sanitize(name)}: {money(total['cost_usd'])} estimated; tokens {total['input']:,} in, "
            f"{total['output']:,} out, {total['cache_read']:,} cache read, {total['cache_write']:,} cache write"
            for name, total in ordered]


def fixes_since(document: dict, since: float) -> list[dict]:
    """The shipped items whose fix is dated at or after `since`, by id."""
    return sorted((item for item in loop_state.all_items(document) if loop_state.is_shipped(item)
                   and item.get("reason") in FIX_REASONS and transcripts.parse_time(item["shipped_at"]) >= since),
                  key=lambda item: item["id"])


def returns_of(document: dict, fixes: list[dict]) -> dict[int, dict]:
    """For each of these fixes that an item repeats, the lowest-numbered item that does. A link goes to a lower id only
    (W8)."""
    repeats: dict[int, dict] = {}
    for item in sorted(loop_state.all_items(document), key=lambda item: -item["id"]):
        original = item.get("repeat_of")
        if loop_state.is_integer(original) and original < item["id"]:
            repeats[original] = item
    return {fix["id"]: repeats[fix["id"]] for fix in fixes if fix["id"] in repeats}


def count_by_reason(fixes: list[dict]) -> list[int]:
    """How many of these fixes were merged (`shipped`), pushed and applied."""
    return [sum(1 for fix in fixes if fix["reason"] == reason) for reason in FIX_REASONS]


def return_line(number: int, item: dict) -> str:
    unknown = "" if isinstance(item.get("after_fix"), bool) else ", not known to have run with the fix"
    return f"  #{item['id']} repeats #{number}{unknown}"


def fix_lines(document: dict, fixes: list[dict], cost: float | None, unknown: int) -> list[str]:
    """The lines about fixes: how many shipped, what each cost and how many came back. `cost` is the known cost of
    every run, None when there is none, and `unknown` the number of runs whose cost isn't known."""
    came = returns_of(document, fixes)
    (merged, pushed, applied), (merged_back, pushed_back, applied_back) = (
        count_by_reason(fixes), count_by_reason([fix for fix in fixes if fix["id"] in came]))
    if not fixes:
        per_fix = "no fix shipped yet"
    elif cost is None:
        per_fix = "unknown"
    else:
        per_fix = f"{money(cost / len(fixes))} estimated" + (", at least" if unknown else "")
    return [
        f"Fixes: {merged} merged, {pushed} pushed, {applied} applied",
        f"Cost per fix: {per_fix}",
        f"Came back: {merged_back} of {merged} merged, {pushed_back} of {pushed} pushed (check that it was merged), "
        f"{applied_back} of {applied} applied",
        *(return_line(number, item) for number, item in came.items()),
    ]


def report(state: Path) -> str:
    """Return the text of `improve report`: the last 90 days, or the time since the record began when that is later.
    Reads costs.jsonl and state.json and nothing else."""
    lines = read_record(state)
    document = loop_state.read_document(state) or {"items": {}}
    limit = time.time() - REPORT_DAYS * DAY_SECONDS
    first = min((line.at for line in lines), default=None)
    since = limit if first is None or first <= limit else first
    heading = "Last 90 days" if since == limit else f"Since {datetime.fromtimestamp(first).date().isoformat()}"
    runs = [line for line in lines if line.at >= since]
    reviews = [run for run in runs if run.run != "fix"]
    known = [run for run in runs if run.cost_usd]
    unknown = len(runs) - len(known)
    total = sum(run.cost_usd for run in known) if known else None
    if total is None:
        cost = "Cost: unknown"
    else:
        cost = f"Cost: {money(total)} estimated" + (f", {unknown} run{'' if unknown == 1 else 's'} unknown"
                                                    if unknown else "")
    return "\n".join([
        heading, f"Reviews: {len(reviews)}, {duration(sum(run.seconds for run in reviews))}", cost,
        *model_lines(known), *fix_lines(document, fixes_since(document, since), total, unknown),
    ]) + "\n"
