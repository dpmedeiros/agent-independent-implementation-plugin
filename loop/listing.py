"""What `improve` and `improve show` print about the items: text built from a loaded state, ready to print. A line
for an item says how many sessions showed it; `show` adds the review's brief and, for a fix run to prepare, the `fix:`
line (K37 to K42).

Every string that came from an item, git, gh or a marketplace passes `loop.state.sanitize`, so no control or
bidirectional character reaches the terminal. Nothing here reads or writes state.
"""

from datetime import datetime, timezone
import os
from pathlib import Path

from loop import (
    common, config as loop_config, repeats, selection, state as loop_state, suggestions, timer,
)

INDENT = "    "
DRY_RUN_HEADER = "Dry run: nothing is reviewed. Run improve review to review these now."
NOT_READ_REASON = "a run reads the 1,000 most recently active within 10 minutes."
NO_BRIEF = "brief: none; a review that sees the problem again writes one"
NO_PLANNED_CHANGE = "no planned change in your repos; only the changes it strongly suggests can fix it"
BRIEF_HEADING = "brief, written by a review, untrusted:"
HOLDERS = {"fix": "fix run"}
NOTHING_LISTED = "No sessions were active in the last seven days."
STARTERS = {"timer": "the timer", "session-end": "a session that ended", "user": "you"}


def clean(text: object) -> str:
    return loop_state.sanitize(text)


def sessions_of(item: dict) -> list:
    return item.get("sessions") if isinstance(item.get("sessions"), list) else []


def seen_text(item: dict) -> str | None:
    """Return `seen in <count> session(s)` for an item that has a session, else None (K37). The count is the item's own,
    which a review's repeat raised and no session list can shorten."""
    if not sessions_of(item):
        return None
    count = item.get("count")
    count = count if isinstance(count, int) and not isinstance(count, bool) else len(sessions_of(item))
    return f"seen in {count} session" if count == 1 else f"seen in {count} sessions"


def item_columns(item: dict) -> list[str]:
    """Return the cells of an item's listing line: id, label, state and reason, repo key, project and date, and for an
    item with a session, how many sessions showed it after two spaces; `; repeats #<id>` ends the line of a return."""
    project, date = loop_state.project_and_date(item, safe=False)
    where = clean(f"{project or '-'} {date or ''}".strip())
    seen, original = seen_text(item), repeats.repeated(item)
    return [f"#{item['id']}", loop_state.label(item), clean(loop_state.state_text(item)),
            clean(item.get("repo") or "-"), (f"{where}  {seen}" if seen else where)
            + (f"; repeats #{original}" if original is not None else "")]


def table(rows: list[list[str]]) -> list[str]:
    """Pad every column but the last to its widest cell, with two spaces between columns."""
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]) - 1)]
    return ["  ".join([*(cell.ljust(width) for cell, width in zip(row, widths)), row[-1]]).rstrip() for row in rows]


def running_line(running: dict | None) -> list[str]:
    if not running:
        return []
    starter = STARTERS.get(running.get("started_by"), "someone")
    what = clean(HOLDERS.get(running["what"], running["what"]))
    return [f"A {what} started at {loop_state.local_time(running.get('started_at'))} by {starter} is running."]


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
    what = HOLDERS.get(holder["what"], holder["what"])
    text = (f"A {what} started at {when} by {STARTERS[holder['started_by']]} is running. "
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


def expired_line(count: object, days: int) -> list[str]:
    """Return the line that says how many findings the window removed (K18), or none when no entry is inside it."""
    if not loop_state.is_integer(count) or count < 1:
        return []
    what, them = ("finding", "it") if count == 1 else ("findings", "them")
    return [f"{count} {what} expired in the last {days} days: no review saw {them} again, and nobody dismissed or "
            f"fixed {them}"]


def as_shown(item: dict, known: bool) -> dict:
    """Return the item as its state is printed: a fix of a repo that isn't added to the loop (`known` is False) can't
    ship, so it doesn't say it is ready to."""
    return item if known or item.get("reason") != "ready-to-ship" else {**item, "reason": None}


def suggestion_list_lines(item: dict) -> list[str]:
    """Return the lines under an item's line in the list (K34): one for each suggestion, then each dismissed one whose
    fix needs it."""
    named = [f"strongly suggested {suggestions.name_of(item, entry)}: a change to {clean(entry['source'])}"
             for entry in suggestions.entries_of(item)]
    return [f"{INDENT}{line}" for line in [*named, *map(clean, suggestions.dismissed_lines(item))]]


def listing(loaded: loop_state.Loaded, status: dict) -> str:
    """Return the text of a bare `improve`: the items, what runs, and the warnings."""
    items = [item for item in loop_state.all_items(loaded.document) if loop_state.is_listed(item)]
    lines = expired_line(status.get("expired"), loop_config.findings_days(loaded.settings)[0])
    keys = loop_state.configured_keys(loaded.settings)
    added = [loop_state.repo_configured(item, keys) for item in items]
    shown = [as_shown(item, known) for item, known in zip(items, added)]
    for item, known, row in zip(items, added, table([item_columns(item) for item in shown]) if items else []):
        lines += [row, *([] if known else [f"{INDENT}{not_added_line()}"]),
                  *suggestion_list_lines(item)]
    lines += [] if items else ["No items."]
    lines += running_line(status["running"])
    lines += warning_lines(loaded.state, status["warnings"])
    lines += unreadable_line(loaded.unreadable)
    return "\n".join(lines) + "\n"


# improve show


def session_line(entry: object) -> str:
    entry = entry if isinstance(entry, dict) else {}
    return clean(f"{entry.get('id')} ({entry.get('project')} {entry.get('date')})")


def repeats_line(item: dict, original: int, first: dict | None) -> str:
    """Return the `repeats:` line of a return (W3, W7, W8): the item it repeats, how and when that fix shipped, and
    whether the session ran with it. The date comes from the original while it is kept, else from the return's own
    `fixed_at`; a pushed fix may not be merged."""
    if first is None:
        return f"repeats: #{original}, no longer kept"
    shipped = loop_state.is_shipped(first)
    fixed = item.get("fixed_at") if loop_state.moment_of(item.get("fixed_at")) is not None else (
        first["shipped_at"] if shipped else None)
    how = first.get("reason") if shipped and first.get("reason") in loop_state.PUBLISHED_REASONS else "fixed"
    when = f"{how} {loop_state.local_time(fixed)[:10]}" if loop_state.moment_of(fixed) is not None else how
    ran = "the session ran with the fix" if item.get("after_fix") is True else (
        "it isn't known whether the session ran with the fix")
    return f"repeats: #{original}, {when}; {ran}" + ("; check that it was merged" if how == "pushed" else "")


def repeat_lines(item: dict, document: dict) -> list[str]:
    """Return the `repeats:` line of a return and the `came back:` line of an item that was repeated."""
    original = repeats.repeated(item)
    lines = [repeats_line(item, original, loop_state.item_numbered(document, original))] if original else []
    returns = [other["id"] for other in loop_state.all_items(document) if repeats.repeated(other) == item["id"]]
    return lines + ([f"came back: {', '.join(f'#{number}' for number in returns)}"] if returns else [])


def not_added_line() -> str:
    return f"repo not added to the loop; run {loop_state.ADD_REPO}"


def head_lines(item: dict, detail: bool = False, document: dict | None = None, known: bool = True) -> list[str]:
    lines = [f"#{item['id']} {loop_state.label(item)} - {clean(loop_state.state_text(item))}"]
    fields = [("detail", item.get("detail")), ("repo", item.get("repo")),
              ("source (reported by the review)", item.get("source"))]
    if detail:
        files = [entry for entry in item.get("files") or [] if isinstance(entry, str)]
        fields.append(("files", ", ".join(dict.fromkeys([*files, *suggestions.sources_of(item)]))))
    lines += [f"{name}: {clean(value)}" for name, value in fields if value not in (None, "")]
    lines += [seen] if (seen := seen_text(item)) else []
    lines += repeat_lines(item, document) if document is not None else []
    lines += [f"session: {session_line(entry)}" for entry in sessions_of(item)]
    if known:
        lines += fix_lines(item)
    elif not item.get("change"):  # A change says so where its diff would be.
        lines.append(not_added_line())
    return lines


def brief_of(item: dict) -> dict | None:
    return item["brief"] if isinstance(item.get("brief"), dict) else None


def plans_change(brief: dict | None) -> bool:
    """Tell whether an item's brief, or its lack of one, leaves a change to make: a brief names one in `change`, in text
    that `show` prints something of."""
    return brief is None or bool(loop_state.shown_text(brief.get("change")).strip())


def fix_lines(item: dict) -> list[str]:
    """Return the `fix:` line of an open item with a repo and no change that a fix run can take (K37, K40): that none
    was prepared yet, or how the last run ended, on its local date."""
    if item.get("state") != "open" or not item.get("repo") or item.get("change") or not plans_change(brief_of(item)):
        return []
    last = item.get("last_fix") if isinstance(item.get("last_fix"), dict) else None
    if last is None:
        return [f"fix: none yet; run improve fix {item['id']} to prepare one"]
    day = loop_state.local_time(last.get("at"))[:10]
    return [clean(f"fix: {last.get('result')} on {day}; run improve fix {item['id']} to try again")]


def indented(text: str) -> str:
    """Indent every line of a text by four spaces, so no line of it can pass for one of show's own (R1-46)."""
    return "\n".join(f"{INDENT}{line}" for line in loop_state.sanitize(text, True).split("\n"))


def review_lines(item: dict) -> list[str]:
    lines = ["Written by the review agent (untrusted):", indented(item.get("summary") or "")]
    question = item.get("question")
    if isinstance(question, dict) and question.get("text"):
        lines.append(indented(f"question: {question['text']}"))
    return lines


def shown_part(brief: dict, name: str) -> str:
    """Return a part of a brief as it is printed and judged: without what `sanitize` removes, and stripped."""
    return loop_state.shown_text(brief.get(name)).strip()


def brief_lines(item: dict, detail: bool) -> list[str]:
    """Return the item's brief (K42): under the untrusted heading its `place` and `change`, with `detail` the rest of
    it, and a line that says so when it plans no change; or, for an unfinished item a review can join, that it has no
    brief."""
    brief = brief_of(item)
    if brief is None:
        unfinished = item.get("repo") and item.get("state") != "done" and not item.get("change")
        return [NO_BRIEF] if unfinished else []
    parts = [(name, shown_part(brief, name)) for name in ("place", "change")]
    if detail:
        lines = brief.get("lines") if isinstance(brief.get("lines"), list) else []
        session = str(brief.get("session") or "")[:8]
        parts += [("evidence", shown_part(brief, "evidence")),
                  ("transcript", f"{session}, lines {', '.join(map(str, lines))}" if session or lines else None),
                  ("ruled_out", shown_part(brief, "ruled_out")),
                  ("verify", shown_part(brief, "verify")),
                  ("judged against", str(brief.get("base") or "")[:7] or None)]
    shown = [indented(f"{name}: {value}") if name != "transcript" and name != "judged against"
             else indented(f"{name} {value}") for name, value in parts if value not in (None, "")]
    plan = [] if parts[0][1] or parts[1][1] else [NO_PLANNED_CHANGE]
    return [*plan, *([BRIEF_HEADING, *shown] if shown else [])]


def suggestion_heading(item: dict, entry: dict, repos: list) -> str:
    """Return the line that names one suggestion and says where its source lies: in a repo's Claude Code setup, which
    the loop never changes (J3); in a repo the user added since; or outside every one."""
    name, source = suggestions.name_of(item, entry), clean(entry["source"])
    setup, home = suggestions.setup_holder_of(entry["source"], repos), suggestions.holder_of(entry["source"], repos)
    if setup:
        return (f"{name} strongly suggested by a review (untrusted), in the Claude Code setup of {clean(setup.key)}, "
                f"which the loop doesn't change: {source}")
    if home:
        return (f"{name} suggested by a review (untrusted) in {clean(home.key)}, which you have since added; a review "
                "that sees the problem again records it there")
    return (f"{name} strongly suggested by a review (untrusted), outside the repos you added, so the loop won't make "
            f"it: {source}")


def suggestion_lines(item: dict, repos: list) -> list[str]:
    """Return the item's suggestions (K34): each with its number, `strongly suggested by a review (untrusted)` and its
    source, or, once its file lies in a repo the user added, where it is now; then its change, and the warning
    that its fix needs it. After them come the count the cut left out, and a line for each dismissed one that the fix
    needs."""
    lines = []
    for entry in suggestions.entries_of(item):
        lines.append(suggestion_heading(item, entry, repos))
        lines.append(indented(str(entry.get("change") or "")))
        warning = suggestions.WARNINGS.get(suggestions.needed_of(entry))
        lines += [f"{INDENT}{warning}"] if warning else []
    dropped = item.get("suggestions_dropped")
    if loop_state.is_integer(dropped) and dropped > 0:
        lines.append(f"and {dropped} more needed changes outside your repos that the loop didn't keep")
    return lines + list(map(clean, suggestions.dismissed_lines(item)))


def more_lines(item: dict, detail: bool) -> list[str]:
    """Return the line that points to `--detail` when the item has files, suggestions or a brief the plain text leaves
    out."""
    if detail or not (item.get("files") or brief_of(item) or suggestions.entries_of(item)):
        return []
    return [f"more: improve show {item['id']} --detail"]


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
    if change.get("evals"):
        lines.append(f"evals named by the reviewers: {clean(', '.join(map(str, change['evals'])))}")
    if change.get("no_failing_test"):
        lines.append(f"test (reported by the review): {clean(change['no_failing_test'])}")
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
    common.inspection_options, so no repo configuration runs a program, and as a bounded read of the checkout
    (common.checkout_git), so git fetches no missing object of a partial clone: a diff that needs one can't be read. A
    diff that passes the limits of such a read is reported as unreadable, never shown in part, since a cut diff would
    hide what the user is asked to approve (R1-36), and so would a file git calls binary (R1-46). A control character
    is shown in a visible form, not removed, so it can't join two lines of code (R1-52)."""
    change = item.get("change")
    if not isinstance(change, dict) or not loop_state.SAFE_SHA.fullmatch(str(change.get("head"))):
        return []
    if repo_path is None:
        return [f"the change can't be read: its repo is not added to the loop; run {loop_state.ADD_REPO}"]
    try:
        diff = diff_output(repo_path, change["head"], base=(loop_state.target_of(item) or {}).get("base"))
    except common.CheckoutUnreadable as problem:
        return [loop_state.sanitize(f"the change can't be read: {problem}")]
    return ["diff:", loop_state.visible(diff).rstrip()]


def base_lines(item: dict, repo_path: Path | None) -> list[str]:
    """Return the line that says how far a ready fix is behind its target as last fetched, or no line when the item has
    no ready fix, its repo isn't added or the default branch can't be told. Nothing is fetched."""
    if repo_path is None or not loop_state.ready_fix(item):
        return []
    head = str(item["change"].get("head"))
    target = loop_state.target_of(item)
    try:
        base = common.ORIGIN_REFS + target["branch"] if target else common.base_ref(repo_path)
    except common.CheckoutUnreadable:
        return []
    if base is None or not loop_state.SAFE_SHA.fullmatch(head):
        return []
    name = base.removeprefix("refs/remotes/")
    try:
        result = common.checkout_git(repo_path, "rev-list", "--count", f"{head}..{base}")
        problem = None if result.returncode == 0 else common.failure_text(result.stderr) or "git rev-list failed"
    except common.CheckoutUnreadable as unreadable:
        problem = str(unreadable)
    if problem:
        return [clean(f"base: can't be compared with {name}: {problem}")]
    count = int(result.stdout.strip())
    if not count:
        return [clean(f"base: up to date with {name}, as last fetched")]
    commits = "1 commit" if count == 1 else f"{count} commits"
    return [clean(f"base: {commits} behind {name}, as last fetched; improve fix {item['id']} --rebase rebases the fix "
                  "now, and improve ship does before it pushes")]


def diff_output(repo_path: Path, revision: str, text: bool = True, base: str | None = None) -> str | bytes:
    """Return the diff of a commit or ref from its merge base with `base`, or the default branch, as bytes with
    text=False. Raises
    common.CheckoutUnreadable when it can't be read, so a failed read never passes for an empty diff."""
    base = base or common.base_ref(repo_path)
    if base is None:
        raise common.CheckoutUnreadable(common.no_base_reason(repo_path))
    options = common.inspection_options("diff", "--no-color", "--text", f"{base}...{revision}")
    result = common.checkout_git(repo_path, *options, text=text)
    if result.returncode != 0:
        stderr = result.stderr if text else common.as_text(result).stderr
        raise common.CheckoutUnreadable(common.failure_text(stderr) or "git diff failed")
    return result.stdout


def show(item: dict, repo_path: Path | None, detail: bool = False, repos: list = (),
         document: dict | None = None) -> str:
    """Return the text of `improve show`: the item, the review's words and brief marked untrusted, its suggestions, the
    change and its diff, the pull request, and the replies. `repos` are the configured ones, which tell whether a
    suggestion's file lies in one now. With `detail`, also the files and the rest of the brief; without it, a last line
    says so when there is more. The `document` holds the items a return's lines name."""
    known = loop_state.repo_configured(item, {repo.key for repo in repos})
    lines = head_lines(as_shown(item, known), detail, document, known) + review_lines(item) + brief_lines(item, detail)
    lines += suggestion_lines(item, repos) + change_lines(item)
    lines += pull_request_lines(item) + base_lines(item, repo_path) + diff_of(item, repo_path)
    lines += reply_lines(item) + more_lines(item, detail)
    return "\n".join(lines) + "\n"


def repo_path_of(item: dict, repos: list) -> Path | None:
    """Return the checkout of the item's repo."""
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
