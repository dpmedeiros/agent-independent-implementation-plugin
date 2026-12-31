"""The ways sessions are reviewed: `improve review` by hand, `improve review <session>` and `improve review --auto`,
which the timer runs (R3-5 to R3-10). A review only diagnoses (K37); `loop/fix.py` prepares fixes on request and reuses
this module's steps.

All three take the run lock, keep the logs small, load state and sweep. Then they select the sessions to review
(`loop.selection`) and review each one (R3-6): `review_one`. `improve.py` calls `review_command` and `auto_command`.
Everything a run uses is imported at the top, so a plugin update during a run can't break a later import (R3-5 step 0).
"""

from datetime import datetime
from functools import partial
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import sys
import time
import traceback
from typing import NamedTuple

from loop import (
    cleanup, common, config as loop_config, listing, reconcile, refs, review, selection, sessions,
    state as loop_state, timer, transcripts, worker,
)

MIN_FREE_BYTES = 2147483648
GIB = 1024 ** 3
EXPIRING_SECONDS = 6 * 24 * 3600
FAILING_SECONDS = 24 * 3600
IDLE_SECONDS = selection.TWO_HOURS
REVIEWS_PER_RUN, REVIEWS_PER_DAY = 2, 10
SESSION_ARGUMENT = re.compile(
    r"[0-9a-f]{8}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
STATE_ERRORS = (loop_state.NewerStateError, loop_state.StateFileError, loop_config.ConfigError)
EXIT_FAILED, EXIT_USAGE, EXIT_LOCK_HELD = 1, 2, 3
PUBLISHED_UNREADABLE = ("published.json does not parse, so the loop can't tell which fixes were published; fix or "
                        "move it away (R1-39)")
AUTO_PREFIX = "improve review --auto: "
TIME_FORMAT = "%Y-%m-%d %H:%M"
# What the user is told when automatic reviews wait for something they can act on (R3-25).
DAY_REASON = f"today's {REVIEWS_PER_DAY} automatic reviews have started"
FAILING_REASON = ("the last 2 reviews failed, so automatic reviews start again at {end} or when a review you run "
                  "succeeds")
DISK_REASON = "reviews need 2 GiB free in {state}"
MISSING_GIT = "missing required tools: git"
TOOLS_REASON = ("the timer can't find the tools reviews need; run improve review to see which, then improve timer on "
                "from a shell where they work")
# What came of one review.
DONE, FAILED, UNAPPLIED, UNRECORDED, NO_LOG, NO_START, STOPPED = (
    "done", "failed", "unapplied", "unrecorded", "no log", "no start", "stopped")


class Result(NamedTuple):
    """What came of one review: its kind, the note appended (None when none was), the ids of the items it created or
    joined, the `note:` texts for `review` to print, and the error text of the kinds that have one."""

    kind: str
    note: dict | None = None
    items: tuple = ()
    lines: tuple = ()
    error: str = ""


class Context(NamedTuple):
    """What a run holds: the state directory, the configuration, the run lock, whether the timer started it, and the
    repos whose checkout couldn't be read, which later reviews of the run leave out (R3-19)."""

    state: Path
    config: dict
    lock: object
    auto: bool
    unreadable: dict


class Tally:
    """What a run has done so far: sessions begun (`started`, for the closing line), starts recorded (`starts`, which
    count towards R3-3's limit), failures, the exit code, and whether a signal stopped it or the closing line is to be
    left out."""

    def __init__(self) -> None:
        self.started = self.starts = self.failures = self.code = 0
        self.stopped = self.summarize_is_off = self.tools_checked = False


class Done(NamedTuple):
    """How a run ended: its exit code, whether a signal stopped it, how many qualifying sessions it left waiting and
    the reason the user can act on, if there is one."""

    code: int
    stopped: bool = False
    waiting: int = 0
    reason: str | None = None


class Held(NamedTuple):
    """Why `--auto` starts no more reviews: the reason to tell the user (None when there is nothing to do) and the
    exit code."""

    reason: str | None = None
    code: int = 0


# Before a run


def order(activities: dict[str, float], now: float) -> list[str]:
    """Return the session ids in review order (R3-3): those last active six days ago or more first, oldest first, as
    they are about to leave the seven-day window; then the rest, newest first. Ties go by id."""
    expiring = sorted((name for name, at in activities.items() if now - at >= EXPIRING_SECONDS),
                      key=lambda name: (activities[name], name))
    rest = sorted((name for name, at in activities.items() if now - at < EXPIRING_SECONDS),
                  key=lambda name: (-activities[name], name))
    return expiring + rest


def started_today(starts: list[dict], now: float) -> int:
    """Count the starts that fall on the local calendar day of `now` (R3-3)."""
    today = datetime.fromtimestamp(now).date()
    moments = (transcripts.parse_time(start.get("at")) for start in starts)
    return sum(1 for moment in moments if moment is not None and datetime.fromtimestamp(moment).date() == today)


def failing(notes: list[dict], now: float) -> str | None:
    """Return the local time at which R3-9's pause ends, or None when it doesn't apply: the last two notes of reviews
    and follow-ups failed or weren't applied, name different sessions, and the later is less than 24 hours old."""
    last = [note for note in notes if note.get("run") in ("review", "follow-up")][-2:]
    unsuccessful = [note for note in last if note.get("verdict") == "failed" or "unapplied" in note]
    if len(unsuccessful) < 2 or last[0].get("session") == last[1].get("session"):
        return None
    times = [transcripts.parse_time(note.get("at")) for note in last]
    if None in times or max(times) + FAILING_SECONDS <= now:
        return None
    return datetime.fromtimestamp(max(times) + FAILING_SECONDS).strftime(TIME_FORMAT)


def tools_problem() -> str | None:
    """Return the line that says a review can't start for want of a tool or a working sandbox, or None. `git` was
    looked for at step 2 (R3-5)."""
    needed = [] if os.environ.get("IMPROVEMENT_LOOP_CLAUDE") else ["claude"]
    missing = [tool for tool in needed if shutil.which(tool) is None] + common.missing_sandbox_tools()
    if missing:
        return f"missing required tools: {', '.join(missing)}"
    problem = worker.bwrap_problem()
    return f"improve: the review sandbox can't start: {problem}" if problem else None


def disk_problem(state: Path, run: str = "a review") -> str | None:
    """Return the line that says the disk is too full for a run, a review unless `run` says another (R3-10), or None."""
    free = shutil.disk_usage(state).free
    if free >= common.seconds_from_environment("IMPROVEMENT_LOOP_MIN_FREE", MIN_FREE_BYTES):
        return None
    return f"improve: only {free / GIB:.1f} GiB are free in {state}; {run} needs 2 GiB"


def prepare_state(state: Path) -> None:
    """Keep the logs small, create logs/, notes.jsonl and runs/ readable only by the user, and remove what a crashed run
    left in an ordinary runs/. What can't be removed is logged and left, and no run uses it (R1-66).

    Holding worker.lock means no agent is running, because each agent holds the lock until it exits. A link in place of
    runs/, which a user may point at another disk, is used and never emptied, since what it leads to may hold files the
    loop never made (R1-81). One that leads to no directory raises NotADirectoryError, which ends the run. A notes.jsonl
    that can't be made fails at the first append. A notes.jsonl or starts.jsonl that is a link or not a regular file
    (NotRegularFile), or that exists and can't be read, ends the run.
    """
    common.keep_logs_small(state)
    common.make_private_directory(state / "logs")
    for path in (state / "notes.jsonl", state / "starts.jsonl"):
        try:
            os.close(common.open_note_file(path, os.O_RDONLY | os.O_CREAT))
        except common.NotRegularFile:
            raise
        except OSError as error:
            if os.path.lexists(path):
                raise OSError(f"{path} can't be read") from error
    prepare_runs(state)


def prepare_runs(state: Path) -> None:
    runs = state / "runs"
    if not runs.is_symlink():
        worker.remove_run_directory(state, runs)
    elif not runs.is_dir():
        raise NotADirectoryError(f"{runs} is a link that leads to no directory; the run did not start")
    common.make_private_directory(runs)


def delete_stale_staging(state: Path) -> None:
    """Delete the staging refs a crashed run left, in every configured repo."""
    try:
        settings = loop_config.load(state)
    except loop_config.ConfigError:
        return
    for repo in loop_config.repos(loop_config.with_defaults(settings or {})):
        if repo.folder and not (repo.home / "HEAD").is_file():
            continue
        refs.delete_staging(repo.home)


def current_config(state: Path) -> dict:
    """Read config.toml again, under the lock (R3-5 step 3): the run uses this copy. Raises ConfigError when it is gone
    or can't be used."""
    config = loop_config.load(state)
    if config is None:
        raise loop_config.ConfigError(loop_state.NOT_CONFIGURED)
    return config


def load_state(state: Path) -> bool:
    """Load and reconcile state, as every session's start does. Return False when published.json doesn't parse. Raises
    what a state that can't be used raises: a newer plugin version wrote it, or state.json or config.toml doesn't
    parse."""
    with loop_state.transaction(state) as loaded:
        return reconcile.apply(loaded)


# One review


def review_one(context: Context, row: selection.Row, tally: Tally) -> Result:
    """Review one session (R3-6). An `OSError` the review raises before its note is recorded fails it like any other
    failure."""
    work, state = row.work, context.state
    log_path = state / "logs" / f"{work.session_id}.log"
    try:
        log = common.open_private_append(log_path)
    except OSError as error:
        return Result(NO_LOG, error=f"couldn't open its log {log_path}: {error}")
    with log:
        try:
            return run_in_directory(context, row, log, tally)
        except OSError as error:
            write_traceback(log)
            return failed_result(state, work, f"couldn't run the review: {error}")


def write_traceback(log) -> None:
    """Put the exception being handled in the run log; the log is lost when that write fails too."""
    try:
        log.write(traceback.format_exc())
        log.flush()
    except OSError:
        pass


def run_in_directory(context: Context, row: selection.Row, log, tally: Tally) -> Result:
    state = context.state
    run_dir = worker.make_run_directory(state, worker.run_name(row.work.session_id))
    try:
        return run_review(context, row, log, run_dir, tally)
    finally:
        worker.remove_run_directory(state, run_dir)


def run_review(context: Context, row: selection.Row, log, run_dir: Path, tally: Tally) -> Result:
    state, work = context.state, row.work
    workspace = worker.prepare_clones(context.config, state, run_dir, context.unreadable)
    data = review_input(context, work, run_dir, workspace)
    lines = input_notes(workspace, data)
    try:
        began = transcripts.began_of(work.path, data["since"], work.last_work)
    except transcripts.Unreadable as problem:
        return failed_result(state, work, f"couldn't read when the session began: {problem}", lines)
    prompt = worker.build_prompt(worker.write_input(run_dir, data))
    try:
        record_start(state, work)
    except OSError as error:
        return Result(NO_START, error=f"couldn't record the start in {state / 'starts.jsonl'}: {error}")
    tally.starts += 1
    try:
        code, timed_out = start_agent(context, prompt, run_dir, log, {"run": work.mode, "session": work.session_id})
    except worker.Stopped as stopped:
        return Result(STOPPED, error=str(stopped))
    note = worker.select_note(run_dir / "note.jsonl", work.session_id, work.selected)
    if note["verdict"] == "failed":
        return failed_result(state, work, note["cause"], lines)
    lines = (*agent_notes(code, timed_out), *lines)
    return apply_result(state, row, workspace, kept_note(note, work, data), lines, began)


def review_input(context: Context, work: selection.Work, run_dir: Path, workspace: worker.Workspace) -> dict:
    """Return R3-12's input for the session."""
    state, config = context.state, context.config
    keys = [repo.key for repo in loop_config.repos(loop_config.with_defaults(config))]
    document = loop_state.read_document(state) or {"items": {}}
    fixed = {
        "session_id": work.session_id, "transcript_path": work.path, "cwd": work.folder, "mode": work.mode,
        **run_input(config, run_dir, workspace), "issues": str(worker.write_issues(run_dir, document, keys)),
        "item": None, "post_mortem": work.post_mortems, "exclude": work.exclude,
    }
    return worker.build_input(fixed, work.commits, work.notes)


def run_input(config: dict, run_dir: Path, workspace: worker.Workspace) -> dict:
    """Return what the input of a review and of a fix run have in common: where the note goes, the clones and the
    checkouts they were made from, their kinds, the marketplace and the plugin."""
    return {
        "notes_path": str(run_dir / "note.jsonl"), "repos": [str(clone) for clone in workspace.clones],
        "user_repos": [str(repo.path) for repo in workspace.user_repos],
        "marketplace": config.get("marketplace") or None,
        "kinds": [worker.kind_of(repo if repo.folder else repo.path) for repo in workspace.user_repos],
        "folders": [str(repo.path) for repo in workspace.user_repos if repo.folder],
        "plugin_root": str(worker.PLUGIN_ROOT),
    }


def input_notes(workspace: worker.Workspace, data: dict) -> tuple:
    """Return what `review` says about the repos and the input of this review, as `note:` texts."""
    lines = list(workspace.problems)
    if data["left_out"]["commits"]:
        count = data["left_out"]["commits"]
        lines.append(f"{plural(count, 'commit')} {'was' if count == 1 else 'were'} left out of the review's input")
    return tuple(lines)


def record_start(state: Path, work: selection.Work) -> None:
    """Append the start to starts.jsonl in one write that begins with a newline, so a line a power loss cut short ends
    there (R3-7)."""
    start = {"session": work.session_id, "run_started": work.selected, "at": worker.now_utc()}
    common.append_to_note_file(state / "starts.jsonl", "\n" + json.dumps(start))


def start_agent(context: Context, prompt: str, run_dir: Path, log, who: dict) -> tuple[int | None, bool]:
    """Run `claude` for a review or a fix run. `who` names the run in the cost record (U3). Return its exit code and
    whether the hour ran out; raises worker.Stopped."""
    config, state = context.config, context.state
    arguments = worker.claude_arguments(
        prompt, run_dir, worker.agent_model(config), sessions.claude_directory(state),
        Path(os.environ.get("HOME") or Path.home()).resolve())
    return worker.run_claude(state, arguments, run_dir, log, context.lock, who)


def agent_notes(code: int | None, timed_out: bool) -> tuple:
    if timed_out:
        return ("claude ran out of time; its note was applied",)
    return (f"claude exited with status {code}; its note was applied",) if code != 0 else ()


def kept_note(note: dict, work: selection.Work, data: dict) -> dict:
    """Return the agent's note with what the run adds: `run`, the commits the input passed and what it read to."""
    kept = {**note, "run": work.mode, "commits": [{name: entry[name] for name in ("sha", "repo", "by")}
                                                  for entry in data["commits"]]}
    return {**kept, "reviewed_through": work.last_work} if work.last_work else kept


def no_apply(_note: dict) -> None:
    """The `apply` of a note that changes nothing."""


def failed_result(state: Path, work: selection.Work, cause: str, lines: tuple = ()) -> Result:
    """Append a failed note and return the result."""
    note = worker.failed_note(work.session_id, cause, work.selected, work.mode)
    try:
        return Result(FAILED, worker.finish_review(state, note, no_apply), lines=lines)
    except OSError as error:
        return Result(UNRECORDED, error=str(error))


def apply_note(
    state: Path, workspace: worker.Workspace, session: review.SessionInfo, touched: list, note: dict,
) -> None:
    touched.extend(worker.apply_review(state, note, workspace, session, secrets.token_hex(6)))


def apply_result(state: Path, row: selection.Row, workspace: worker.Workspace, note: dict, lines: tuple,
                 began: float | None) -> Result:
    """Apply the note of a review whose work began at `began` (None when it has none to place by), and append it."""
    session = review.SessionInfo(row.work.session_id, row.project, review.utc_date(row.work.selected), began)
    touched = []
    try:
        note = worker.finish_review(state, note, partial(apply_note, state, workspace, session, touched))
    except OSError as error:
        return Result(UNRECORDED, error=str(error))
    return Result(UNAPPLIED if "unapplied" in note else DONE, note, tuple(touched), lines)


# Telling the user


def say(text: str, stream=None) -> None:
    print(loop_state.sanitize(text), file=stream or sys.stdout, flush=True)


def show(context: Context, text: str) -> None:
    """Print a line of `review`'s output. `--auto` prints nothing on stdout."""
    if not context.auto:
        say(text)


def refuse(context: Context, text: str) -> None:
    """Report a failure: `review` prints it on stderr, `--auto` as a line `improve review --auto: <text>`, also in
    worker.log."""
    if not context.auto:
        say(text, sys.stderr)
        return
    line = loop_state.sanitize(text)
    try:
        common.log_line(context.state, line)
    except OSError:
        pass
    print(f"{AUTO_PREFIX}{line}", file=sys.stderr, flush=True)


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def done_text(items: tuple) -> str:
    if not items:
        return "done: nothing found"
    numbers = ", ".join(f"#{number}" for number in items)
    return f"done: item {numbers}" if len(items) == 1 else f"done: items {numbers}"


def failed_text(state: Path, work: selection.Work, result: Result) -> str:
    if result.kind == UNAPPLIED:
        return (f"failed: its note couldn't be applied; see {state}/logs/worker.log; it is kept in "
                f"{state}/notes.jsonl")
    if result.kind == UNRECORDED:
        return f"failed: couldn't record the note: {result.error}"
    if result.kind == NO_LOG:
        return f"failed: {result.error}"
    return f"failed: {result.note['cause']}; see {state}/logs/{work.session_id}.log"


# improve review


def review_command(state: Path, argument: str | None) -> int:
    """`improve review` and `improve review <session>`. Raises the errors of a state or configuration that can't be
    used, for `improve.main` to print."""
    if argument is not None and not SESSION_ARGUMENT.fullmatch(argument):
        say(f"improve: {argument} isn't a session id; give the whole id or its first 8 characters", sys.stderr)
        return EXIT_USAGE
    try:
        lock = common.acquire_worker_lock_after_cleanup(state, "review", "user")
    except OSError as error:
        say(f"improve: can't open {state / 'worker.lock'}: {error}", sys.stderr)
        return EXIT_FAILED
    if lock is None:
        say(listing.held_text(state), sys.stderr)
        return EXIT_LOCK_HELD
    return run_under_lock(Context(state, {}, lock, False, {}), argument)


def auto_command(state: Path) -> int:
    """`improve review --auto`, which the timer runs: it reviews the sessions nobody has used for two hours, within
    R3-3's limits (R3-5). Nothing is printed on stdout, and each failure is one line on stderr and in worker.log."""
    if common.is_paused(state) or not timer.is_on(timer.home_directory()):
        return 0
    try:
        lock = common.acquire_worker_lock(state, "review", "timer")
    except OSError as error:
        return fail_auto(state, f"can't open {state / 'worker.lock'}: {error}")
    if lock is None:
        return 0
    try:
        return run_under_lock(Context(state, {}, lock, True, {}), None)
    except loop_state.NewerStateError as error:
        common.log_line(state, str(error))
        return 0
    except (loop_state.StateFileError, loop_config.ConfigError, OSError) as error:
        return fail_auto(state, str(error))


def fail_auto(state: Path, text: str) -> int:
    refuse(Context(state, {}, None, True, {}), text)
    return EXIT_FAILED


def run_under_lock(context: Context, argument: str | None) -> int:
    """Steps 2 to 6 of R3-5, then clean up (K18), release the lock and sweep once more when a dismissed item still has a
    ref. Without `git` nothing is reconciled, swept or cleaned up, since each needs it."""
    state = context.state
    has_git = False
    try:
        prepare_state(state)
        has_git = shutil.which("git") is not None
        done = locked_run(context, argument) if has_git else without_git(context)
        if has_git:
            reconcile.sweep(state)
            cleanup.clean_up(state)
    finally:
        common.release_worker_lock(context.lock)
    if has_git and reconcile.has_dismissed_refs(state):
        reconcile.sweep_if_free(state, "timer" if context.auto else "user")
    return done.code


def without_git(context: Context) -> Done:
    """Say that git is missing (R3-5 step 2). `review` ends there with nothing recorded. `--auto` records the tools reason
    in `last_run`, and counts as waiting the sessions idle for two hours, since nothing can be judged without git."""
    refuse(context, MISSING_GIT)
    if not context.auto:
        return Done(EXIT_USAGE)
    now = time.time()
    idle = [each for each in sessions.discover(sessions.claude_directory(context.state), now).candidates
            if now - each.activity >= IDLE_SECONDS]
    done = Done(EXIT_FAILED, waiting=len(idle), reason=TOOLS_REASON)
    write_last_run(context.state, 0, 0, done, reconciles=False)
    return done


def locked_run(context: Context, argument: str | None) -> Done:
    state = context.state
    delete_stale_staging(state)
    if not load_state(state):
        refuse(context, f"improve: {state / 'published.json'} does not parse; fix or move it away")
        return Done(EXIT_FAILED if context.auto else EXIT_USAGE)
    reconcile.sweep(state)
    context = context._replace(config=current_config(state))
    try:
        found = selection.select(state, context.config, time.time(), only=argument)
    except selection.SessionRefused as refused:
        say(f"improve: {refused}", sys.stderr)
        return Done(refused.code)
    done = review_found(context, found, argument)
    if context.auto or (argument is None and not done.stopped):
        write_last_run(state, len(found.unreadable), found.unread, done)
    return done


def write_last_run(state: Path, unreadable: int, not_read: int, done: Done, reconciles: bool = True) -> None:
    """Record what the run left in state.json's `last_run`, for `improve`, status.json and the SessionStart message
    (R3-25). `reconciles` is False when git is missing, which reconciling needs."""
    last = {"at": loop_state.now_text(), "unreadable": unreadable, "not_read": not_read,
            "waiting": done.waiting, "reason": done.reason}
    try:
        with loop_state.transaction(state) as loaded:
            if reconciles:
                reconcile.apply(loaded)
            loaded.document["last_run"] = last
    except (*STATE_ERRORS, OSError) as error:
        common.log_line(state, f"couldn't record the last run: {error}")


def review_found(context: Context, found: selection.Selection, argument: str | None) -> Done:
    now = time.time()
    rows = {row.work.session_id: row for row in found.rows if row.work.mode is not None}
    if context.auto:
        rows = {name: row for name, row in rows.items() if now - row.activity >= IDLE_SECONDS}
    if found.unread:
        show(context, listing.unread_line(found.unread))
    if not rows:
        show(context, f"nothing new to review in {found.rows[0].short_id}" if argument is not None else
             "Nothing to review. improve review --dry-run says why for each session.")
        return Done(0)
    ordered = order({name: row.activity for name, row in rows.items()}, now)
    if not context.auto:
        problem = tools_problem()
        if problem:
            refuse(context, problem)
            return Done(EXIT_USAGE)
    show(context, f"Reviewing {plural(len(ordered), 'session')}; Ctrl+C stops.")
    return review_rows(context, [rows[name] for name in ordered])


def review_rows(context: Context, rows: list) -> Done:
    tally = Tally()
    for position, row in enumerate(rows):
        held = hold_back(context, tally) if context.auto else None
        if held is not None:
            return Done(held.code or tally.code, tally.stopped, len(rows) - position if held.reason else 0,
                        held.reason)
        if context.auto and used_since(row):
            continue
        if not review_row(context, row, tally):
            break
    if not tally.summarize_is_off:
        show(context, f"Reviewed {plural(tally.started, 'session')}" + (
            f"; {tally.failures} failed." if tally.failures else "."))
    return Done(tally.code, tally.stopped)


def hold_back(context: Context, tally: Tally) -> Held | None:
    """Tell whether `--auto` starts no more reviews, before each one (R3-5 steps 4 and 5): while paused or after
    `timer off`, at the run's and the day's limits, after two sessions' failed reviews, without the tools or the disk
    space. Return None when it may start one."""
    state = context.state
    if common.is_paused(state) or not timer.is_on(timer.home_directory()) or tally.starts >= REVIEWS_PER_RUN:
        return Held()
    if started_today(loop_state.read_starts(state), time.time()) >= REVIEWS_PER_DAY:
        return Held(DAY_REASON)
    end = failing(loop_state.common_notes(state), time.time())
    if end is not None:
        return Held(FAILING_REASON.format(end=end))
    return unready(context, tally)


def unready(context: Context, tally: Tally) -> Held | None:
    """Return why a review can't start for want of tools or disk, after saying so; None when it can."""
    problem = None if tally.tools_checked else tools_problem()
    tally.tools_checked = True
    if problem:
        refuse(context, problem)
        return Held(TOOLS_REASON, EXIT_FAILED)
    problem = disk_problem(context.state)
    if problem:
        refuse(context, problem)
        return Held(DISK_REASON.format(state=context.state), EXIT_FAILED)
    return None


def used_since(row: selection.Row) -> bool:
    """Tell whether a session's files changed within two hours: a review that ran meanwhile can last an hour, and the
    session may have been used again. A session that can't be read again is left for a later run too."""
    path = row.work.path
    try:
        activity = sessions.activity_of(os.stat(path), os.path.dirname(path), os.path.basename(path))
    except OSError:
        return True
    return time.time() - activity < IDLE_SECONDS


def review_row(context: Context, row: selection.Row, tally: Tally) -> bool:
    """Review one session and say how it went. Return whether the run goes on."""
    state, work, short = context.state, row.work, row.short_id
    if not context.auto:
        problem = disk_problem(state)
        if problem:
            refuse(context, problem)
            tally.code = EXIT_FAILED
            return False
    show(context, f"{short}  {row.project}  {listing.activity_text(row.activity)}  reviewing"
         + (" (follow-up)" if work.mode == "follow-up" else ""))
    tally.started += 1
    try:
        result = review_one(context, row, tally)
    except KeyboardInterrupt:
        result = Result(STOPPED, error=signal.Signals(signal.SIGINT).name)
    if result.kind == STOPPED:
        return stop_review(context, short, result, tally)
    if result.kind == NO_START:
        refuse(context, f"improve: {result.error}")
        tally.code, tally.summarize_is_off = EXIT_FAILED, True
        return False
    return report_result(context, row, result, tally)


def stop_review(context: Context, short: str, result: Result, tally: Tally) -> bool:
    if context.auto:
        refuse(context, f"stopped by {result.error}; {short} wasn't reviewed")
    else:
        show(context, f"stopped; {short} wasn't reviewed")
    tally.code, tally.stopped, tally.summarize_is_off = EXIT_FAILED, True, True
    return False


def report_result(context: Context, row: selection.Row, result: Result, tally: Tally) -> bool:
    """Print a finished review's lines. Return whether the run goes on."""
    state, short = context.state, row.short_id
    for text in (*row.notes, *result.lines):
        show(context, f"{short}  note: {text}")
    if result.kind == DONE:
        show(context, f"{short}  {done_text(result.items)}")
    else:
        tally.failures, tally.code = tally.failures + 1, EXIT_FAILED
        text = f"{short}  {failed_text(state, row.work, result)}"
        refuse(context, text) if context.auto else show(context, text)
    return result.kind != UNRECORDED and state_is_usable(context, tally)


def state_is_usable(context: Context, tally: Tally) -> bool:
    """Load state again, which writes status.json. Say so and end the run when it can't be used."""
    try:
        usable = load_state(context.state)
        problem = None if usable else PUBLISHED_UNREADABLE
    except STATE_ERRORS as error:
        problem = str(error)
    if problem:
        refuse(context, f"improve: {problem}")
        tally.code = EXIT_FAILED
    return problem is None


def preview_line(state: Path, now: float) -> str:
    """Return the last line of `improve review --dry-run`: what automatic reviews do now (R3-3, R3-9, R3-27)."""
    if not timer.is_on(timer.home_directory()):
        if timer.is_macos():
            return "Automatic reviews aren't available on macOS yet: run improve review to review these."
        return "Automatic reviews need the timer: run improve timer on."
    if common.is_paused(state):
        return "Automatic reviews are paused: run improve resume to start them again."
    end = failing(loop_state.common_notes(state), now)
    if end is not None:
        return f"Automatic reviews are paused after 2 failed reviews until {end}."
    return (f"Automatic reviews: {started_today(loop_state.read_starts(state), now)} of today's {REVIEWS_PER_DAY} have "
            f"started, and at most {REVIEWS_PER_RUN} start each time the timer runs.")
