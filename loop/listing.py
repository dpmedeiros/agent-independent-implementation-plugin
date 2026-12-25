"""What `improve` and `improve show` print about the items: text built from a loaded state, ready to print.

Every string that came from an item, git, gh or a marketplace passes `loop.state.sanitize`, so no control or
bidirectional character reaches the terminal. Nothing here reads or writes state.
"""

from datetime import datetime, timezone
import os
from pathlib import Path

from loop import common, selection, state as loop_state, timer

INDENT = "    "
DRY_RUN_HEADER = "Dry run: nothing is reviewed. Run improve review to review these now."
NOT_READ_REASON = "a run reads the 1,000 most recently active within 10 minutes."
WAITS_FOR_A_SESSION = "fix: none yet; a review may prepare one when another session shows this problem"
NOTHING_LISTED = "No sessions were active in the last seven days."
STARTERS = {"timer": "the timer", "session-end": "a session that ended", "user": "you"}


def clean(text: object) -> str:
    return loop_state.sanitize(text)


def item_columns(item: dict) -> list[str]:
    """Return the cells of an item's listing line: id, label, state and reason, repo key, project and date."""
    project, date = loop_state.project_and_date(item, safe=False)
    where = clean(f"{project or '-'} {date or ''}".strip())
    return [f"#{item['id']}", loop_state.label(item), clean(loop_state.state_text(item)),
            clean(item.get("repo") or "-"), where]


def table(rows: list[list[str]]) -> list[str]:
    """Pad every column but the last to its widest cell, with two spaces between columns."""
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]) - 1)]
    return ["  ".join([*(cell.ljust(width) for cell, width in zip(row, widths)), row[-1]]).rstrip() for row in rows]


def running_line(running: dict | None) -> list[str]:
    if not running:
        return []
    starter = STARTERS.get(running.get("started_by"), "someone")
    return [f"A {clean(running['what'])} started at {loop_state.local_time(running.get('started_at'))} by {starter} "
            "is running."]


STRAY_HOLDER = "A process started by an earlier run still holds the run lock. Try again when it ends."


def process_runs(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def held_text(state: Path) -> str:
    """Say who holds the run lock (R3-4, 6.8), from the file's last content, read without the flock. A holder that
    ended normally emptied the file, so an empty or unreadable one means a process an earlier run started still holds
    the lock."""
    holder = common.read_lock_holder(state)
    if holder is None:
        return STRAY_HOLDER
    started = datetime.fromisoformat(holder["started_at"])
    started = (started if started.tzinfo else started.replace(tzinfo=timezone.utc)).astimezone()
    when = started.strftime("%H:%M" if started.date() == datetime.now().astimezone().date() else "%Y-%m-%d %H:%M")
    text = (f"A {holder['what']} started at {when} by {STARTERS[holder['started_by']]} is running. "
            "Try again when it ends; run improve to see it.")
    return text if process_runs(holder["pid"]) else f"{text} A process started by the agent may still hold the lock."


def sessions_text(count: int, one: str, many: str) -> str:
    return f"{count} session {one}" if count == 1 else f"{count} sessions {many}"


def waiting_line(count: int, reason: object) -> str:
    text = sessions_text(count, "waits for a review", "wait for a review")
    return f"{text}: {clean(reason)}." if reason else f"{text}."


def paused_line(state: Path) -> str:
    """Return the line that says the loop is paused, with the time from the pause file when it holds one (R3-24)."""
    since = common.paused_at(state)
    if since is None:
        return "Paused: no automatic reviews until improve resume."
    return f"Paused since {loop_state.local_time(since)}: no automatic reviews until improve resume."


def warning_lines(state: Path, warnings: dict) -> list[str]:
    """Return the lines after the items: what failed or was skipped, what the last run left, the no-timer text, and the
    pause. While paused, the pause stands in for the last run's waiting line (R3-24)."""
    paused = common.is_paused(state)
    lines = []
    if warnings["failed_runs"] > 0:
        lines.append(clean(common.failed_runs_message(state, warnings["failed_runs"])))
    if warnings["skipped_repos"] > 0:
        lines.append(clean(common.skipped_message(state, warnings["skipped_repos"])))
    if warnings["waiting_sessions"] > 0 and not paused:
        lines.append(waiting_line(warnings["waiting_sessions"], warnings["waiting_reason"]))
    if warnings["unreadable_sessions"] > 0:
        lines.append(sessions_text(warnings["unreadable_sessions"], "couldn't be read", "couldn't be read"))
    if warnings["sessions_not_read"] > 0:
        count = warnings["sessions_not_read"]
        lines.append(f"{sessions_text(count, 'wasn' + chr(39) + 't read', 'weren' + chr(39) + 't read')}: "
                     f"{NOT_READ_REASON}")
    no_timer = timer.no_timer_text(state)
    lines += [no_timer] if no_timer else []
    return lines + [paused_line(state)] if paused else lines


def unreadable_line(keys: list[str]) -> list[str]:
    if not keys:
        return []
    return [f"can't read {clean(', '.join(keys))}; their items are shown as last seen"]


def listing(loaded: loop_state.Loaded, status: dict) -> str:
    """Return the text of a bare `improve`: the items, what runs, and the warnings."""
    items = [item for item in loop_state.all_items(loaded.document) if loop_state.is_listed(item)]
    lines = table([item_columns(item) for item in items]) if items else ["No items."]
    lines += running_line(status["running"])
    lines += warning_lines(loaded.state, status["warnings"])
    lines += unreadable_line(loaded.unreadable)
    return "\n".join(lines) + "\n"


# improve show


def session_line(entry: object) -> str:
    entry = entry if isinstance(entry, dict) else {}
    return clean(f"{entry.get('id')} ({entry.get('project')} {entry.get('date')})")


def head_lines(item: dict) -> list[str]:
    lines = [f"#{item['id']} {loop_state.label(item)} - {clean(loop_state.state_text(item))}"]
    detail = [("detail", item.get("detail")), ("repo", item.get("repo")),
              ("source (reported by the review)", item.get("source")),
              ("count", item.get("count"))]
    lines += [f"{name}: {clean(value)}" for name, value in detail if value not in (None, "")]
    sessions = item.get("sessions") if isinstance(item.get("sessions"), list) else []
    lines += [f"session: {session_line(entry)}" for entry in sessions]
    if waits_for_a_session(item, sessions):
        lines.append(WAITS_FOR_A_SESSION)
    return lines


def waits_for_a_session(item: dict, sessions: list) -> bool:
    """Tell whether an open item with a repo and no change has fewer than two sessions: a fix waits for another."""
    return item.get("state") == "open" and bool(item.get("repo")) and not item.get("change") and len(sessions) < 2


def indented(text: str) -> str:
    """Indent every line of a text by four spaces, so no line of it can pass for one of show's own (R1-46)."""
    return "\n".join(f"{INDENT}{line}" for line in loop_state.sanitize(text, True).split("\n"))


def review_lines(item: dict) -> list[str]:
    lines = ["Written by the review agent (untrusted):", indented(item.get("summary") or "")]
    question = item.get("question")
    if isinstance(question, dict) and question.get("text"):
        lines.append(indented(f"question: {question['text']}"))
    return lines


def change_lines(item: dict) -> list[str]:
    change = item.get("change")
    if not isinstance(change, dict):
        return []
    check = loop_state.current_check(item)
    lines = [f"change: {clean(change.get('branch'))}", f"head: {clean(change.get('head'))}"]
    if check:
        lines.append(clean(f"check: {check.get('status')}" + (f" ({check['detail']})" if check.get("detail") else "")))
    tests = change.get("tests") if isinstance(change.get("tests"), dict) else {}
    if tests.get("result"):
        lines.append(f"tests (reported by the review): {clean(tests['result'])}")
    return lines


def pull_request_lines(item: dict) -> list[str]:
    pull_request = item.get("pr")
    if not isinstance(pull_request, dict):
        return []
    return [f"pull request: {clean(pull_request.get('url'))} ({clean(pull_request.get('state'))})"]


def reply_lines(item: dict) -> list[str]:
    replies = item.get("replies") if isinstance(item.get("replies"), list) else []
    lines = []
    for reply in replies:
        if isinstance(reply, dict):
            when = loop_state.local_time(reply.get("at"))
            text = loop_state.sanitize(reply.get("text") or "", True).replace("\n", f"\n{INDENT}")
            lines.append(f"reply ({clean(reply.get('via'))}, {when}): {text}")
    return lines


def diff_of(item: dict, repo_path: Path | None) -> list[str]:
    """Return the change's diff from the base, whole, or one line saying it can't be read. Read through
    common.inspection_arguments, so no repo configuration runs a program. A cut diff would hide what the user is asked
    to approve (R1-36), and so would a file git calls binary (R1-46). A control character is shown in a visible form,
    not removed, so it can't join two lines of code (R1-52)."""
    change = item.get("change")
    if not isinstance(change, dict) or not loop_state.SAFE_SHA.fullmatch(str(change.get("head"))):
        return []
    if repo_path is None:
        return ["the change can't be read: its repo is not configured"]
    try:
        base = common.base_ref(repo_path)
    except common.CheckoutUnreadable as problem:
        return [loop_state.sanitize(f"the change can't be read: {problem}")]
    if base is None:
        return [f"the change can't be read: {common.NO_DEFAULT_BRANCH}"]
    result = common.git(repo_path, *common.inspection_arguments("diff", "--no-color", "--text",
                                                                f"{base}...{change['head']}"))
    if result.returncode != 0:
        problem = common.failure_text(result.stderr) or "git diff failed"
        return [loop_state.sanitize(f"the change can't be read: {problem}")]
    return ["diff:", loop_state.visible(result.stdout).rstrip()]


def show(item: dict, repo_path: Path | None) -> str:
    """Return the text of `improve show`: the item, the review's words marked untrusted, the change and its diff,
    the pull request, and the replies."""
    lines = head_lines(item) + review_lines(item) + change_lines(item) + pull_request_lines(item)
    lines += diff_of(item, repo_path) + reply_lines(item)
    return "\n".join(lines) + "\n"


def repo_path_of(item: dict, repos: list) -> Path | None:
    return next((repo.path for repo in repos if repo.key == item.get("repo")), None)


# improve review --dry-run


def one_line(text: object) -> str:
    """Return a value from a transcript, a file name or a repo as one line of plain text: no control, bidirectional or
    invisible character, no line separator, and no run of spaces that could pass for the gap between two columns."""
    return " ".join(clean(text).split())


def line_ranges(ranges: list) -> str:
    """Write line numbers or [first, last] ranges, a range as `first-last` and a one-line range as one number."""
    texts = [str(each[0]) if each[0] == each[1] else f"{each[0]}-{each[1]}" for each in ranges]
    return ", ".join(texts)


def activity_text(seconds: float) -> str:
    try:
        return loop_state.local_time(datetime.fromtimestamp(seconds, timezone.utc).isoformat())
    except (OverflowError, OSError, ValueError):
        return "unknown time"


def row_lines(row: selection.Row) -> list[str]:
    """Return the lines of one listed session (R2-15): the row, then what it did and what was left out."""
    lines = [f"{row.short_id}  {one_line(row.project) or 'unknown'}  {activity_text(row.activity)}  {row.verdict}"]
    for name, model, user, other in row.repos:
        lines.append(f"{INDENT}{one_line(name)}: {model} by the model, {user} by you, {other} by others")
    if row.post_mortems:
        label = "line" if len(row.post_mortems) == 1 else "lines"
        lines.append(f"{INDENT}post-mortem: {label} {', '.join(str(number) for number in row.post_mortems)}")
    if row.left_out:
        label = "line" if len(row.left_out) == 1 and row.left_out[0][0] == row.left_out[0][1] else "lines"
        lines.append(f"{INDENT}left out: {label} {line_ranges(row.left_out)} (discussion of an item)")
    return lines + [f"{INDENT}note: {one_line(note)}" for note in row.notes]


def count_lines(idle: int, loop_runs: int) -> list[str]:
    lines = []
    if idle:
        lines.append("1 session idle for more than seven days isn't listed." if idle == 1
                     else f"{idle} sessions idle for more than seven days aren't listed.")
    if loop_runs:
        lines.append("1 of the loop's own runs isn't listed." if loop_runs == 1
                     else f"{loop_runs} of the loop's own runs aren't listed.")
    return lines


def unread_line(unread: int) -> str:
    """Say how many sessions a limit left unread (R3-2)."""
    return (f"{unread} sessions active in the last seven days weren't read{selection.UNREAD_REASON}" if unread != 1
            else f"1 session active in the last seven days wasn't read{selection.UNREAD_REASON}")


def dry_run(found: selection.Selection, closing: str) -> str:
    """Return the text of `improve review --dry-run`: the sessions newest first, the ones that can't be read, the
    counts of those left out, and `closing`, which says what automatic reviews do. Blocks are separated by a blank
    line."""
    blocks = [[line for row in found.rows for line in row_lines(row)]] if found.rows else []
    if found.unreadable:
        unreadable = [f"{one_line(name)[:80]}  {one_line(reason)}" for name, reason in found.unreadable]
        blocks.append(["Can't read:", *unreadable])
    blocks = blocks or [[NOTHING_LISTED]]
    counts = count_lines(found.idle, found.loop_runs)
    blocks += [counts] if counts else []
    blocks += [[unread_line(found.unread)]] if found.unread else []
    blocks.append([closing])
    return DRY_RUN_HEADER + "\n\n" + "\n\n".join("\n".join(block) for block in blocks) + "\n"
