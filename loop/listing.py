"""What `improve` and `improve show` print about the items: text built from a loaded state, ready to print.

Every string that came from an item, git, gh or a marketplace passes `loop.state.sanitize`, so no control or
bidirectional character reaches the terminal. Nothing here reads or writes state.
"""

from pathlib import Path

from loop import common, state as loop_state

INDENT = "    "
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


def warning_lines(state: Path, warnings: dict) -> list[str]:
    lines = []
    if warnings["failed_runs"] > 0:
        lines.append(clean(common.failed_runs_message(state, warnings["failed_runs"])))
    if warnings["skipped_repos"] > 0:
        lines.append(clean(common.skipped_message(state, warnings["skipped_repos"])))
    return lines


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
    return lines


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
    result = common.git(repo_path, *common.inspection_arguments(
        "diff", "--no-color", "--text", f"{common.BASE_REF}...{change['head']}"))
    if result.returncode != 0:
        return [loop_state.sanitize(f"the change can't be read: {result.stderr.strip() or 'git diff failed'}")]
    return ["diff:", loop_state.visible(result.stdout).rstrip()]


def show(item: dict, repo_path: Path | None) -> str:
    """Return the text of `improve show`: the item, the review's words marked untrusted, the change and its diff,
    the pull request, and the replies."""
    lines = head_lines(item) + review_lines(item) + change_lines(item) + pull_request_lines(item)
    lines += diff_of(item, repo_path) + reply_lines(item)
    return "\n".join(lines) + "\n"


def repo_path_of(item: dict, repos: list) -> Path | None:
    return next((repo.path for repo in repos if repo.key == item.get("repo")), None)
