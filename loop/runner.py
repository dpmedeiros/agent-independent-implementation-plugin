"""The two ways sessions are reviewed: `improve review` by hand, and the queue drain that `SessionEnd` starts (R3-14).

Both take the run lock, keep the logs small, record a run that was killed, load state and sweep. `review` then selects
the sessions to review (`loop.selection`); the drain takes the queued files oldest first and finds each file's session
as `review <session>` would. One review (R3-15) is the same on both paths: `review_one`. `improve.py` calls
`review_command`, and `worker.py` calls `queue_main`. Everything a run uses is imported at the top, so a plugin update
during a run can't break a later import (R3-14 step 0).
"""

from functools import partial
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import sys
import tempfile
import time
import traceback
from typing import NamedTuple

from loop import (
    commands, common, config as loop_config, listing, reconcile, refs, review, selection, sessions,
    state as loop_state, worker,
)

MIN_FREE_BYTES = 2147483648
GIB = 1024 ** 3
EXPIRING_SECONDS = 6 * 24 * 3600
SESSION_ARGUMENT = re.compile(
    r"[0-9a-f]{8}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)
STATE_ERRORS = (loop_state.NewerStateError, loop_state.StateFileError, loop_config.ConfigError)
EXIT_FAILED, EXIT_USAGE, EXIT_LOCK_HELD = 1, 2, 3
PUBLISHED_UNREADABLE = ("published.json does not parse, so the loop can't tell which fixes were published; fix or "
                        "move it away (R1-39)")
# What came of one review.
DONE, FAILED, UNAPPLIED, UNRECORDED, NO_LOG, NO_ACTIVE_RUN, STOPPED = (
    "done", "failed", "unapplied", "unrecorded", "no log", "no active run", "stopped")
# What becomes of a queued file.
DELETE, FAIL, KEEP = "delete", "fail", "keep"
SIGTERM_CAUSE = "stopped by SIGTERM"


class Unrecorded(OSError):
    """A killed run's note couldn't be appended (R3-16)."""

    def __init__(self, session_id: str, error: OSError):
        super().__init__(f"couldn't record the interrupted review of {session_id[:8]}: {error}")


class Result(NamedTuple):
    """What came of one review: its kind, the note appended (None when none was), the ids of the items it created or
    joined, the `note:` texts for `review` to print, and the error text of the kinds that have one."""

    kind: str
    note: dict | None = None
    items: tuple = ()
    lines: tuple = ()
    error: str = ""


class Context(NamedTuple):
    """What a run holds: the state directory, the configuration, the run lock, in `refreshed` what came of the refresh
    of each repo this run has made one for, and in `stops` one entry for each review a signal stopped (R3-43)."""

    state: Path
    config: dict
    lock: object
    refreshed: dict
    stops: list


class Tally:
    """What `review` has done so far: sessions started and failed, the exit code, and whether a signal stopped the run
    or the closing line is to be left out."""

    def __init__(self) -> None:
        self.started = self.failures = self.code = 0
        self.stopped = self.summarize_is_off = False


# Before a run


def order(activities: dict[str, float], now: float) -> list[str]:
    """Return the session ids in review order (R3-11): those last active six days ago or more first, oldest first, as
    they are about to leave the seven-day window; then the rest, newest first. Ties go by id."""
    expiring = sorted((name for name, at in activities.items() if now - at >= EXPIRING_SECONDS),
                      key=lambda name: (activities[name], name))
    rest = sorted((name for name, at in activities.items() if now - at < EXPIRING_SECONDS),
                  key=lambda name: (-activities[name], name))
    return expiring + rest


def tools_problem() -> str | None:
    """Return the line that says a review can't start for want of a tool or a working sandbox, or None."""
    needed = ["git"] if os.environ.get("IMPROVEMENT_LOOP_CLAUDE") else ["git", "claude"]
    missing = [tool for tool in needed if shutil.which(tool) is None] + common.missing_sandbox_tools()
    if missing:
        return f"missing required tools: {', '.join(missing)}"
    problem = worker.bwrap_problem()
    return f"improve: the review sandbox can't start: {problem}" if problem else None


def disk_problem(state: Path) -> str | None:
    """Return the line that says the disk is too full for a review (R3-20), or None."""
    free = shutil.disk_usage(state).free
    if free >= common.seconds_from_environment("IMPROVEMENT_LOOP_MIN_FREE", MIN_FREE_BYTES):
        return None
    return f"improve: only {free / GIB:.1f} GiB are free in {state}; a review needs 2 GiB"


def prepare_state(state: Path) -> None:
    """Create logs/, notes.jsonl and runs/ readable only by the user, and remove what a crashed run left in an ordinary
    runs/ and its staging refs. What can't be removed is logged and left, and no run uses it (R1-66).

    Holding worker.lock means no agent is running, because each agent holds the lock until it exits. A link in place of
    runs/, which a user may point at another disk, is used and never emptied, since what it leads to may hold files the
    loop never made (R1-81). One that leads to no directory raises NotADirectoryError, which ends the run with the
    queue untouched, since the disk may only be unplugged. A notes.jsonl that can't be made fails at the first append.
    """
    common.keep_logs_small(state)
    common.make_private_directory(state / "logs")
    try:
        common.open_private_append(state / "notes.jsonl").close()
    except OSError:
        pass
    prepare_runs(state)
    delete_stale_staging(state)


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
        refs.delete_staging(repo.path)


def read_active_run(state: Path) -> dict | None:
    """Return active_run.json's content, None when there is no file, and {} when it can't be used: it doesn't parse, or
    names a session that isn't a safe id, a start that isn't text or a run that isn't a review."""
    try:
        text = (state / "active_run.json").read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        return {}
    parsed = worker.parse_lines(text)
    active = parsed[0] if parsed else None
    usable = (isinstance(active, dict) and common.is_safe_session_id(active.get("session"))
              and isinstance(active.get("run_started"), str) and active.get("run") in ("review", "follow-up"))
    return active if usable else {}


def recover_interrupted(state: Path) -> None:
    """Record a review that was killed, from the active_run.json it left (R3-16), and remove the file. Raises
    `Unrecorded`, an OSError, when the note can't be appended; the file stays."""
    active = read_active_run(state)
    if active is None:
        return
    if not active:
        (state / "active_run.json").unlink(missing_ok=True)
        common.log_line(state, "active_run.json couldn't be read; removed")
        return
    known = [note for note in worker.json_lines(state / "notes.jsonl") if isinstance(note, dict)
             and (note.get("session"), note.get("run_started")) == (active["session"], active["run_started"])]
    if not known:
        note = worker.failed_note(active["session"], "interrupted", active["run_started"], active["run"])
        append_interrupted(state, note)
    (state / "active_run.json").unlink(missing_ok=True)


def append_interrupted(state: Path, note: dict) -> None:
    try:
        worker.append_note(state, note)
    except OSError as error:
        raise Unrecorded(note["session"], error) from error


def current_config(state: Path) -> dict:
    """Read config.toml again, under the lock (R3-42): the run uses this copy. Raises ConfigError when it is gone or
    can't be used."""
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


def review_one(context: Context, row: selection.Row, queued_at: str | None) -> Result:
    """Review one session (R3-15). `queued_at` is the queue file's time, or None for a session nobody queued. An
    `OSError` the review raises before its note is recorded fails it like any other failure (R3-41)."""
    work, state = row.work, context.state
    log_path = state / "logs" / f"{work.session_id}.log"
    try:
        log = common.open_private_append(log_path)
    except OSError as error:
        return Result(NO_LOG, error=f"couldn't open its log {log_path}: {error}")
    with log:
        try:
            return run_in_directory(context, row, queued_at, log)
        except OSError as error:
            write_traceback(log)
            return failed_result(state, work, f"couldn't run the review: {error}", work.selected)


def write_traceback(log) -> None:
    """Put the exception being handled in the run log; the log is lost when that write fails too."""
    try:
        log.write(traceback.format_exc())
        log.flush()
    except OSError:
        pass


def run_in_directory(context: Context, row: selection.Row, queued_at: str | None, log) -> Result:
    state = context.state
    run_dir = worker.make_run_directory(state, worker.run_name(row.work.session_id))
    try:
        return run_review(context, row, queued_at, log, run_dir)
    finally:
        worker.remove_run_directory(state, run_dir)


def run_review(context: Context, row: selection.Row, queued_at: str | None, log, run_dir: Path) -> Result:
    state, work = context.state, row.work
    run_started = work.selected
    workspace = worker.prepare_clones(context.config, state, run_dir, context.refreshed)
    data = review_input(context, work, run_dir, workspace)
    lines = input_notes(workspace, data)
    try:
        prompt = worker.build_prompt(data)
    except worker.InputTooLarge:
        return failed_result(state, work, "input too large", run_started, lines)
    active = state / "active_run.json"
    try:
        write_active_run(active, work, run_started)
    except OSError as error:
        return Result(NO_ACTIVE_RUN, error=f"couldn't record the run in {active}: {error}")
    try:
        code, timed_out = start_agent(context, prompt, run_dir, log)
    except worker.Stopped as stopped:
        return stopped_result(state, work, stopped, run_started)
    note = worker.select_note(run_dir / "note.jsonl", work.session_id, run_started)
    if note["verdict"] == "failed":
        return failed_result(state, work, note["cause"], run_started, lines)
    lines = (*agent_notes(code, timed_out), *lines)
    note = kept_note(note, work, data)
    return apply_result(state, row, workspace, note, queued_at or run_started, lines)


def review_input(context: Context, work: selection.Work, run_dir: Path, workspace: worker.Workspace) -> dict:
    """Return R3-22's input for the session."""
    state, config = context.state, context.config
    keys = [repo.key for repo in loop_config.repos(loop_config.with_defaults(config))]
    fixed = {
        "session_id": work.session_id, "transcript_path": work.path, "cwd": work.folder, "mode": work.mode,
        "notes_path": str(run_dir / "note.jsonl"), "notes_history": str(state / "notes.jsonl"),
        "repos": [str(clone) for clone in workspace.clones],
        "user_repos": [str(repo.path) for repo in workspace.user_repos], "marketplace": config.get("marketplace"),
        "plugin_root": str(worker.PLUGIN_ROOT), "stale_refs": [key for key, _ in workspace.stale],
        "post_mortem": work.post_mortems, "exclude": work.exclude,
    }
    document = loop_state.read_document(state) or {"items": {}}
    return worker.build_input(fixed, work.commits, work.notes, document, keys)


def input_notes(workspace: worker.Workspace, data: dict) -> tuple:
    """Return what `review` says about the repos and the input of this review, as `note:` texts."""
    lines = [f"couldn't fetch {key}; reviewing against its refs from {since}" for key, since in workspace.stale]
    lines += workspace.problems
    left = data["left_out"]
    if any(left.values()):
        lines.append(f"{plural(left['commits'], 'commit')}, {plural(left['open_items'], 'item')} and "
                     f"{plural(left['reasons'], 'reason')} were left out of the review's input")
    return tuple(lines)


def write_active_run(path: Path, work: selection.Work, run_started: str) -> None:
    run = {"session": work.session_id, "run": work.mode, "run_started": run_started, "pid": os.getpid()}
    common.write_atomically(path, json.dumps(run))


def start_agent(context: Context, prompt: str, run_dir: Path, log) -> tuple[int | None, bool]:
    """Run `claude` for the review. Return its exit code and whether the hour ran out; raises worker.Stopped."""
    config, state = context.config, context.state
    marketplace = Path(config.get("marketplace") or "")
    arguments = worker.claude_arguments(
        prompt, run_dir, worker.agent_model(config), common.marketplace_name(marketplace) or marketplace.name,
        sessions.claude_directory(state), Path(os.environ.get("HOME") or Path.home()).resolve())
    return worker.run_claude(state, arguments, run_dir, log, context.lock)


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


def failed_result(state: Path, work: selection.Work, cause: str, run_started: str, lines: tuple = ()) -> Result:
    """Append a failed note, which also removes active_run.json, and return the result."""
    note = worker.failed_note(work.session_id, cause, run_started, work.mode)
    try:
        return Result(FAILED, worker.finish_review(state, note, no_apply), lines=lines)
    except OSError as error:
        return Result(UNRECORDED, error=str(error))


def stopped_result(state: Path, work: selection.Work, stopped: worker.Stopped, run_started: str) -> Result:
    """Settle a review a signal stopped while `claude` ran (R3-17): SIGTERM leaves a failed note, the others none."""
    if stopped.number == signal.SIGTERM:
        return failed_result(state, work, SIGTERM_CAUSE, run_started)
    (state / "active_run.json").unlink(missing_ok=True)
    return Result(STOPPED)


def apply_note(
    state: Path, workspace: worker.Workspace, session: review.SessionInfo, touched: list, note: dict,
) -> None:
    touched.extend(worker.apply_review(state, note, workspace, session, secrets.token_hex(6)))


def apply_result(state: Path, row: selection.Row, workspace: worker.Workspace, note: dict, queued_at: str,
                 lines: tuple) -> Result:
    session = review.SessionInfo(row.work.session_id, row.project, review.utc_date(queued_at))
    touched = []
    try:
        note = worker.finish_review(state, note, partial(apply_note, state, workspace, session, touched))
    except OSError as error:
        return Result(UNRECORDED, error=str(error))
    return Result(UNAPPLIED if "unapplied" in note else DONE, note, tuple(touched), lines)


# improve review


def say(text: str, stream=None) -> None:
    print(loop_state.sanitize(text), file=stream or sys.stdout, flush=True)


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
    try:
        code, stopped = locked_review(Context(state, {}, lock, {}, []), argument)
        reconcile.sweep(state)
    finally:
        common.release_worker_lock(lock)
    if reconcile.has_dismissed_refs(state):
        reconcile.sweep_if_free(state, "user")
    if code in (0, EXIT_FAILED) and not stopped:
        commands.start_worker_if_queued(state)
    return code


def locked_review(context: Context, argument: str | None) -> tuple[int, bool]:
    """Steps 2 to 6 of R3-14 under the lock. Return the exit code and whether a signal stopped the run."""
    state = context.state
    try:
        prepare_state(state)
        recover_interrupted(state)
    except Unrecorded as error:
        say(f"improve: {error}", sys.stderr)
        return EXIT_FAILED, False
    if not load_state(state):
        say(f"improve: {state / 'published.json'} does not parse; fix or move it away", sys.stderr)
        return EXIT_USAGE, False
    reconcile.sweep(state)
    context = context._replace(config=current_config(state))
    try:
        found = selection.select(state, context.config, time.time(), only=argument)
    except selection.SessionRefused as refused:
        say(f"improve: {refused}", sys.stderr)
        return refused.code, False
    return review_found(context, found, argument)


def review_found(context: Context, found: selection.Selection, argument: str | None) -> tuple[int, bool]:
    rows = {row.work.session_id: row for row in found.rows if row.work.mode is not None}
    if found.unread:
        say(listing.unread_line(found.unread))
    if not rows:
        say(f"nothing new to review in {found.rows[0].short_id}" if argument is not None else
            "Nothing to review. improve review --dry-run says why for each session.")
        return 0, False
    problem = tools_problem()
    if problem:
        say(problem, sys.stderr)
        return EXIT_USAGE, False
    ordered = order({name: row.activity for name, row in rows.items()}, time.time())
    say(f"Reviewing {plural(len(ordered), 'session')}; Ctrl+C stops.")
    return review_rows(context, [rows[name] for name in ordered])


def review_rows(context: Context, rows: list) -> tuple[int, bool]:
    tally = Tally()
    for row in rows:
        if not review_row(context, row, tally):
            break
    if not tally.summarize_is_off:
        say(f"Reviewed {plural(tally.started, 'session')}" + (f"; {tally.failures} failed." if tally.failures else "."))
    return tally.code, tally.stopped


def review_row(context: Context, row: selection.Row, tally: Tally) -> bool:
    """Review one session and say how it went. Return whether the run goes on."""
    state, work, short = context.state, row.work, row.short_id
    problem = disk_problem(state)
    if problem:
        say(problem, sys.stderr)
        tally.code = EXIT_FAILED
        return False
    say(f"{short}  {row.project}  {listing.activity_text(row.activity)}  reviewing"
        + (" (follow-up)" if work.mode == "follow-up" else ""))
    tally.started += 1
    try:
        result = review_one(context, row, None)
    except KeyboardInterrupt:
        return stop_review(short, tally)
    if result.kind == STOPPED:
        return stop_review(short, tally)
    if result.kind == NO_ACTIVE_RUN:
        say(f"improve: {result.error}", sys.stderr)
        tally.code, tally.summarize_is_off = EXIT_FAILED, True
        return False
    return report_result(context, row, result, tally)


def stop_review(short: str, tally: Tally) -> bool:
    say(f"stopped; {short} wasn't reviewed")
    tally.code, tally.stopped, tally.summarize_is_off = EXIT_FAILED, True, True
    return False


def report_result(context: Context, row: selection.Row, result: Result, tally: Tally) -> bool:
    """Print a finished review's lines. Return whether the run goes on."""
    state, short = context.state, row.short_id
    for text in (*row.notes, *result.lines):
        say(f"{short}  note: {text}")
    if result.kind == DONE:
        say(f"{short}  {done_text(result.items)}")
    else:
        tally.failures, tally.code = tally.failures + 1, EXIT_FAILED
        say(f"{short}  {failed_text(state, row.work, result)}")
    if result.note and result.note.get("cause") == SIGTERM_CAUSE:
        tally.stopped, tally.summarize_is_off = True, True
        return False
    return result.kind != UNRECORDED and state_is_usable(state, tally)


def state_is_usable(state: Path, tally: Tally) -> bool:
    """Load state again, which writes status.json. Say so and end the run when it can't be used."""
    try:
        usable = load_state(state)
        problem = None if usable else PUBLISHED_UNREADABLE
    except STATE_ERRORS as error:
        problem = str(error)
    if problem:
        say(f"improve: {problem}", sys.stderr)
        tally.code = EXIT_FAILED
    return problem is None


# The queue drain


class UnsettledClaim(Exception):
    """A claimed session could be neither deleted nor moved to queue/failed/, so it stays in queue/processing/."""


def require_settling_directories(queue: Path) -> tuple[Path, Path]:
    """Make queue/, queue/failed/ and queue/processing/, readable only by the user, and prove that a file can move from
    the second to the first, as filing a failed session does, which fails between two disks even when a file can be made
    in each (R1-82). Return (failed, processing). Raises OSError otherwise, and leaves no probe in either directory;
    NotADirectoryError when any of the three is a link or not a directory, so nothing is moved through it (R3-36). The
    probe's name doesn't end in .json, so it is never taken for a session, whenever the worker stops."""
    failed = common.own_directory(common.own_directory(queue) / "failed")
    processing = common.own_directory(queue / "processing")
    descriptor, name = tempfile.mkstemp(dir=processing, prefix=".probe-", suffix=".tmp")
    os.close(descriptor)
    probe = Path(name)
    try:
        os.replace(probe, failed / probe.name)
    finally:
        probe.unlink(missing_ok=True)
        (failed / probe.name).unlink(missing_ok=True)
    return failed, processing


def put_back(claimed: Path, queue: Path) -> None:
    """Return a claim to the queue, unless the session was queued again since: that newer file stays (R3-40). It links
    the claim to `queue/<name>`, then deletes the claim. Where hard links don't work, it moves the claim when the name
    is free and deletes it when not."""
    target = queue / claimed.name
    try:
        os.link(claimed, target)
    except FileExistsError:
        pass
    except OSError:
        if not os.path.lexists(target):
            os.replace(claimed, target)
            return
    claimed.unlink()


def requeue_abandoned(queue: Path) -> None:
    """Move items a crashed worker left in queue/processing/ back to the queue, unless the session was queued
    again meanwhile, in which case the newer item is kept."""
    for path in (queue / "processing").glob("*.json"):
        put_back(path, queue)


def process(path: Path, context: Context) -> bool:
    """Claim one queued session into queue/processing/ and run it. Return whether the drain ends here.

    queue/failed/ is made and a file moved into it before the claim, so a session that fails always has somewhere to go
    and a queue where it can't be is left untouched (R1-78, R1-82). The claimed file is settled whatever is raised while
    it runs (R1-66): an error is logged, the file moves to queue/failed/ and the next session runs. A claim that still
    can't be settled stays in processing/ and raises UnsettledClaim, which ends the run: the next one requeues it, and
    its note, when one was recorded, keeps Claude from running it again. A shutdown such as KeyboardInterrupt still ends
    the run, after the claim has left processing/, where every worker would requeue it first.
    """
    queue, state = path.parent, context.state
    failed, processing = require_settling_directories(queue)
    claimed = processing / path.name
    os.replace(path, claimed)
    disposition, ends = FAIL, False
    try:
        disposition, ends = run_claimed(claimed, context)
    except Exception:  # noqa: BLE001 - whatever failed, this session fails and the next one runs.
        worker.log_error(state)
    finally:
        settled = settle_claim(claimed, queue, failed, disposition, state)
    if not settled:
        raise UnsettledClaim(f"{claimed} could not be settled; it stays in queue/processing/")
    return ends


def settle_claim(claimed: Path, queue: Path, failed: Path, disposition: str, state: Path) -> bool:
    """Delete a claimed item, move it to queue/failed/ or move it back to the queue. Return whether the claim is gone
    from queue/processing/. Never raises an error of its own: a claim that can't be settled is logged and stays."""
    try:
        if disposition == DELETE:
            claimed.unlink(missing_ok=True)
        elif disposition == FAIL:
            os.replace(claimed, failed / claimed.name)
        else:
            put_back(claimed, queue)
    except OSError:
        worker.log_error(state)
        return False
    return True


def run_claimed(claimed: Path, context: Context) -> tuple[str, bool]:
    """Run a claimed session by the outcome table of R3-14. Return what becomes of its file and whether the drain
    ends."""
    state = context.state
    item = worker.read_item(claimed)
    session_id = item.get("session_id") if item else None
    if not common.is_safe_session_id(session_id):
        worker.log_line(state, f"skipping {claimed.name}: it names no session")
        return FAIL, False
    if worker.already_noted(state / "notes.jsonl", session_id, item.get("queued_at")):
        return DELETE, False
    try:
        row = selection.select(state, context.config, time.time(), only=session_id).rows[0]
    except selection.SessionRefused as refused:
        worker.log_line(state, f"skipping {session_id[:8]}: {refused}")
        return FAIL, False
    except loop_config.ConfigError as error:
        worker.log_line(state, str(error))
        return KEEP, True
    try:
        return review_queued(context, row, item.get("queued_at"))
    except STATE_ERRORS as error:
        worker.log_line(state, str(error))
        return KEEP, True


def review_queued(context: Context, row: selection.Row, queued_at: str | None) -> tuple[str, bool]:
    state, short = context.state, row.short_id
    if row.work.mode is None:
        worker.log_line(state, f"{short}: nothing new to review")
        return DELETE, False
    if row.work.failures >= 2:
        worker.log_line(state, f"skipping {short}: its last two reviews failed")
        return FAIL, False
    problem = tools_problem() or disk_problem(state)
    if problem:
        worker.log_line(state, problem)
        return KEEP, True
    return settle_result(context, short, review_one(context, row, queued_at))


def settle_result(context: Context, short: str, result: Result) -> tuple[str, bool]:
    """Log what came of a review and say what becomes of its queued file, by R3-14's table. A stop is noted in
    `context.stops`."""
    state = context.state
    if result.kind == DONE:
        worker.log_line(state, f"{short}: reviewed")
        return DELETE, False
    if result.kind == UNAPPLIED:
        worker.log_line(state, f"{short}: its note couldn't be applied: {result.note['unapplied']}; it is kept in "
                               f"{state}/notes.jsonl")
        return FAIL, False
    if result.kind == FAILED:
        worker.log_line(state, f"{short}: review failed: {result.note['cause']}")
        stopped = result.note["cause"] == SIGTERM_CAUSE
        if stopped:
            context.stops.append(True)
        return FAIL, stopped
    if result.kind == UNRECORDED:
        worker.log_line(state, f"{short}: couldn't record the note: {result.error}")
        return KEEP, True
    if result.kind == NO_LOG:
        worker.log_line(state, f"{short}: {result.error}")
        return FAIL, False
    if result.kind == NO_ACTIVE_RUN:
        worker.log_line(state, result.error)
        return KEEP, True
    worker.log_line(state, f"{short}: stopped; not reviewed")
    context.stops.append(True)
    return FAIL, True


def drain(context: Context) -> bool:
    """Process queued sessions, oldest first, rescanning after each, until the queue is empty or the drain must end.
    Return whether it ended because the queue is empty."""
    state = context.state
    require_settling_directories(state / "queue")
    requeue_abandoned(state / "queue")
    try:
        while published_is_usable(state):
            reconcile.sweep(state)
            path = worker.next_item(state / "queue")
            if path is None:
                return True
            if process(path, context._replace(config=current_config(state))):
                return False
    except STATE_ERRORS as error:
        worker.log_line(state, str(error))
    return False


def published_is_usable(state: Path) -> bool:
    """Load state for the drain. Return False, after logging why, when published.json can't be used."""
    if load_state(state):
        return True
    worker.log_line(state, f"not running: {PUBLISHED_UNREADABLE}")
    return False


class Drained(NamedTuple):
    """How a pass of the drain ended: whether the queue was emptied, and whether a signal stopped a review (R3-43)."""

    emptied: bool
    stopped: bool


def drain_while_locked(config: dict, state: Path) -> Drained:
    """Drain the queue under worker.lock. Return whether the lock was taken and the queue was emptied, and whether a
    stop ended it.

    The queue isn't emptied when another process holds the lock, or when the drain ended with a line in the log, so a
    repeating failure ends the run instead of looping.
    """
    lock = common.acquire_worker_lock(state, "review", "session-end")
    if lock is None:
        return Drained(False, False)
    context = Context(state, config, lock, {}, [])
    emptied = False
    try:
        prepare_state(state)
        recover_interrupted(state)
        emptied = drain(context)
        reconcile.sweep(state)
    except Unrecorded as error:
        worker.log_line(state, str(error))
    except Exception:  # noqa: BLE001 - a failure is logged; the worker still exits 0.
        worker.log_error(state)
    finally:
        common.release_worker_lock(lock)
        # The agents are gone and this process no longer holds the lock. A fresh flock would conflict with this
        # process's own descriptor, so the check runs after closing it, and a holder may also be a worker that
        # started in between.
        if worker.lock_still_held(state / "worker.lock"):
            worker.log_line(state, "lock still held after the agent exited, by a process the agent started or by a "
                                   "newly started worker")
    return Drained(emptied, bool(context.stops))


def work_remains(state: Path) -> bool:
    """Tell whether a session was queued, or a dismissal left a ref, after the last pass released the lock."""
    return worker.next_item(state / "queue") is not None or reconcile.has_dismissed_refs(state)


def queue_main() -> int:
    """Drain the queue, then look once more after releasing the lock.

    A hook can queue a session and start a worker between this worker's last scan and its unlock; that worker
    finds the lock held and exits. The recheck runs once, so a ref git refuses to delete can't make it loop.
    It exits 0 when the queue is empty, when another worker holds the lock, or when the loop is not configured, and 1
    without running anything when the state directory is in a temporary area the sandbox lets the agent write. It
    exits 1 too after a signal stopped a review (R3-43), and then makes no recheck.
    """
    state = common.state_dir()
    try:
        config = loop_config.load(state)
    except loop_config.ConfigError as error:
        worker.log_line(state, str(error))
        return 0
    if config is None:
        return 0
    refusal = common.temp_state_reason(state, os.environ, tempfile.gettempdir())
    if refusal is not None:
        worker.log_line(state, f"not running: {refusal}; set XDG_STATE_HOME to a directory outside it and reinstall")
        return 1
    drained = drain_while_locked(config, state)
    if drained.emptied and work_remains(state):
        drained = drain_while_locked(config, state)
    return 1 if drained.stopped else 0
