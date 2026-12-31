"""`improve fix <id>`: a model run that prepares a fix for one item, on the user's request (K38 to K40).

Reviews only diagnose (K37), so this is the one way a fix is prepared. The command checks what the item allows, shows
the plan the run will follow and asks. After a `y` it takes the run lock, reads the item again and, like `improve
review`, stops when a tool, the sandbox or the disk is missing (`loop/runner.py`'s checks) or when the item's own repo
can't be copied. Then it makes the clones (`worker.prepare_clones`), records the run's start, which names the item and
no session (K39), and runs the agent with a review's model, time limit and sandbox. Neither the limits on automatic
starts nor a pause hold it back. The agent's fix note is applied to the item only, never kept in notes.jsonl, and the
item says how the run ended: a kept fix, or `last_fix` (`loop/review.py`).

Everything the model wrote reaches the terminal through `runner.say`, which removes control characters, and none of it
reaches a log.
"""

import json
import secrets
import shutil
import signal
import sys
from pathlib import Path

from loop import cleanup, commands, common, listing, reconcile, review, runner, state as loop_state, worker
from loop import config as loop_config

NO_TERMINAL = "improve fix asks you to confirm; run it in a terminal"
CONSENT = ("This starts a model run that prepares a fix for #{number} in a copy of {repo}. Nothing in your files "
           "changes until you run improve ship.")
FOLDER_CONSENT = ("This starts a model run that prepares a fix for #{number} in a copy of {repo}. Nothing in the folder "
                  "changes until you run improve apply.")
QUESTION = "Prepare a fix for #{number}?"
PREPARED = "prepared a fix for #{number}; run improve show {number}"
CHANGED = "#{number} changed; no run was started"
NOT_COPIED = "no fix run: {repo} couldn't be copied: {problem}"
STOPPED = "stopped; the fix run for #{number} was not completed"
EXIT_DONE = 0
EXIT_FAILED, EXIT_USAGE, EXIT_LOCK_HELD = runner.EXIT_FAILED, runner.EXIT_USAGE, runner.EXIT_LOCK_HELD


def refusal_of(item: dict, repos: list[loop_config.Repo]) -> str | None:
    """Return why an item can't get a fix (K38), or None. A finding that is `open`, has no change, belongs to a
    configured repo and has a planned change: a brief with a `change`, or no brief at all."""
    number = item["id"]
    if item.get("state") in ("dismissed", "done"):
        return f"#{number} is {item['state']}"
    if item.get("change") or item.get("state") != "open":
        return f"#{number} already has a fix; run improve show {number}"
    if item.get("repo") not in {repo.key for repo in repos}:
        return f"#{number} isn't in a repo you added"
    if not listing.plans_change(listing.brief_of(item)):
        return f"#{number} has no planned change in your repos; only the changes it strongly suggests can fix it"
    return None


def fix_command(state: Path, number: int) -> int:
    """`improve fix <id>`. Return 0 when the fix is prepared, 1 when the user said no, the item changed while it asked,
    or the run didn't prepare one, 2 for a refusal or a missing tool, and 3 while another run holds the lock. Raises
    the errors of a state or configuration that can't be used, for `improve.main` to print. Once the run has an
    outcome (`run_fix`), Ctrl+C is ignored until this returns, and the handler it found is put back there."""
    if not commands.at_terminal(NO_TERMINAL):
        return EXIT_USAGE
    commands.require_configured(state)
    loaded = reconcile.refresh(state)
    commands.warn_if_published_unreadable(loaded)
    item = loop_state.item_numbered(loaded.document, number)
    if item is None:
        runner.say(commands.NO_ITEM.format(number=number), sys.stderr)
        return EXIT_USAGE
    repos = loop_config.repos(loaded.settings)
    refusal = refusal_of(item, repos)
    if refusal:
        runner.say(refusal, sys.stderr)
        return EXIT_USAGE
    print(listing.show(item, listing.repo_path_of(item, repos), repos=repos, document=loaded.document), end="")
    is_folder = next((repo.folder for repo in repos if repo.key == item["repo"]), False)
    runner.say((FOLDER_CONSENT if is_folder else CONSENT).format(number=number, repo=item["repo"]))
    if not commands.confirmed(QUESTION.format(number=number)):
        return EXIT_FAILED
    try:
        lock = common.acquire_worker_lock_after_cleanup(state, "fix", "user")
    except OSError as error:
        runner.say(f"improve: can't open {state / 'worker.lock'}: {error}", sys.stderr)
        return EXIT_FAILED
    if lock is None:
        runner.say(listing.held_text(state), sys.stderr)
        return EXIT_LOCK_HELD
    handler = signal.getsignal(signal.SIGINT)
    try:
        code = run_under_lock(state, lock, number, item)
    except KeyboardInterrupt:
        runner.say(STOPPED.format(number=number))
        code = EXIT_FAILED
    finally:
        common.release_worker_lock(lock)
    try:
        if reconcile.has_dismissed_refs(state):
            reconcile.sweep_if_free(state, "user")
    except OSError:
        worker.log_error(state)
    finally:
        signal.signal(signal.SIGINT, handler)
    return code


def run_under_lock(state: Path, lock, number: int, seen: dict) -> int:
    """Everything after the `y`, holding the run lock: prepare state, read the item again and stop for what it needs
    (K38), run, then end the run (`end_run`). `seen` is the item as the user saw it."""
    runner.prepare_state(state)
    if shutil.which("git") is None:
        runner.say(runner.MISSING_GIT, sys.stderr)
        return EXIT_USAGE
    runner.delete_stale_staging(state)
    if not runner.load_state(state):
        runner.say(f"improve: {state / 'published.json'} does not parse; fix or move it away", sys.stderr)
        return EXIT_USAGE
    reconcile.sweep(state)
    config = runner.current_config(state)
    repo = repo_of_unchanged_item(state, config, number, seen)
    if repo is None:
        runner.say(CHANGED.format(number=number), sys.stderr)
        return EXIT_FAILED
    for problem, code in ((runner.tools_problem(), EXIT_USAGE), (runner.disk_problem(state, "a fix run"), EXIT_FAILED)):
        if problem:
            runner.say(problem, sys.stderr)
            return code
    try:
        return run_in_directory(state, lock, config, number, repo)
    finally:
        end_run(state, number)


def end_run(state: Path, number: int) -> None:
    """The steps after a run, whatever its outcome and without changing it. The item was seen today (K18), so after an
    attempt it has a whole window to be retried or dismissed. Then the refs of items dismissed meanwhile are swept, and
    cleanup deletes what is old. A failure is logged."""
    try:
        with loop_state.transaction(state) as loaded:
            item = loop_state.item_numbered(loaded.document, number)
            if item is not None:
                item["last_seen"] = loop_state.today_text()
        reconcile.sweep(state)
    except reconcile.READ_ERRORS:
        worker.log_error(state)
    cleanup.clean_up(state)


def repo_of_unchanged_item(state: Path, config: dict, number: int, seen: dict) -> loop_config.Repo | None:
    """Return the repo of the item `number` when it is the item the user was shown, in the stored form, and its repo is
    still configured; otherwise None (K38)."""
    item = loop_state.item_numbered(loop_state.read_document(state) or {"items": {}}, number)
    if item is None or json.dumps(item, sort_keys=True) != json.dumps(seen, sort_keys=True):
        return None
    repos = loop_config.repos(loop_config.with_defaults(config))
    return next((repo for repo in repos if repo.key == item["repo"]), None)


def run_in_directory(state: Path, lock, config: dict, number: int, repo: loop_config.Repo) -> int:
    """Open the run's log, make its directory and run in it, then remove the directory. A directory that can't be
    removed is logged and never changes the run's result."""
    log_path = state / "logs" / f"fix-{number}.log"
    try:
        log = common.open_private_append(log_path)
    except OSError as error:
        runner.say(f"improve: couldn't open its log {log_path}: {error}", sys.stderr)
        return EXIT_FAILED
    with log:
        try:
            run_dir = worker.make_run_directory(state, f"fix-{number}")
            try:
                return run_fix(runner.Context(state, config, lock, False, {}), number, repo, run_dir, log)
            finally:
                try:
                    worker.remove_run_directory(state, run_dir)
                except OSError:
                    worker.log_error(state)
        except OSError as error:
            runner.say(f"improve: couldn't run the fix: {error}", sys.stderr)
            return EXIT_FAILED


def run_fix(context: runner.Context, number: int, repo: loop_config.Repo, run_dir: Path, log) -> int:
    """Make the clones, record the start and run the agent. Print how the run ended and return the exit code. Without
    a clone of the item's own repo nothing starts and no start is recorded (K38). However the run ends, by itself, by
    an error or by Ctrl+C, the start gets its ending, and from then on Ctrl+C is ignored until `fix_command` returns,
    so only recording, printing and cleanup are left and none can change the result (K40)."""
    state = context.state
    workspace = worker.prepare_clones(context.config, state, run_dir, context.unreadable)
    if repo.key in workspace.unavailable:
        runner.say(NOT_COPIED.format(repo=repo.key, problem=workspace.unavailable[repo.key]), sys.stderr)
        return EXIT_FAILED
    document = loop_state.read_document(state) or {"items": {}}
    stored = loop_state.item_numbered(document, number)
    unchanged = stored.get("state") == "open" and not stored.get("change")
    fixed = {"session_id": None, "transcript_path": None, "cwd": None, "mode": "fix", "issues": None,
             "item": worker.fix_item(stored), **runner.run_input(context.config, run_dir, workspace),
             "post_mortem": [], "exclude": []}
    prompt = worker.build_prompt(worker.write_input(run_dir, worker.build_input(fixed, [], [])))
    try:
        record_start(state, number)
    except OSError as error:
        runner.say(f"improve: couldn't record the start in {state / 'starts.jsonl'}: {error}", sys.stderr)
        return EXIT_FAILED
    try:
        try:
            result = run_agent(context, number, repo, workspace, run_dir, prompt, log)
        finally:
            signal.signal(signal.SIGINT, signal.SIG_IGN)
    except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001 - however it ended, the start gets an ending.
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # also when the Ctrl+C came before the line above ran.
        if isinstance(error, Exception) and not isinstance(error, worker.Stopped):
            worker.log_error(state)
        result = review.FAILED_FIX
    if result == review.FAILED_FIX:
        result = record_failure(state, number, unchanged)
    if result is None:
        runner.say(PREPARED.format(number=number))
        return EXIT_DONE
    runner.say(f"fix: {result}")
    return EXIT_FAILED


def record_start(state: Path, number: int) -> None:
    """Append the run's start to starts.jsonl in one write that begins with a newline, so a line a power loss cut short
    ends there (R3-7). It names the item and no session, so no reader of a session's starts takes it (K39)."""
    stamp = worker.now_utc()
    start = {"kind": "fix", "item": number, "run_started": stamp, "at": stamp}
    common.append_to_note_file(state / "starts.jsonl", "\n" + json.dumps(start))


def run_agent(context: runner.Context, number: int, repo: loop_config.Repo, workspace: worker.Workspace, run_dir: Path,
              prompt: str, log) -> str | None:
    """Run the agent and apply its note. Return None when the fix was kept, else the result the item holds (K40), or
    `failed`, which the caller records: a run that ran out of time, was killed by a signal or left no valid note
    failed, whatever a note it left says. Raises when the run was stopped or something failed; the caller records
    that as `failed` too."""
    state = context.state
    code, timed_out = runner.start_agent(context, prompt, run_dir, log, {"run": "fix", "item": number})
    note = None if timed_out or code is None or code < 0 else worker.select_fix_note(run_dir / "note.jsonl", number)
    if note is None:
        return review.FAILED_FIX
    return worker.apply_fix(state, number, repo, note, workspace, secrets.token_hex(6))


def record_failure(state: Path, number: int, unchanged: bool) -> str | None:
    """End a started run that has no result yet (K40): record `failed` on its item, and return that result, or None
    when the item already holds this run's fix, which then stays. `unchanged` is whether the item was `open` with no
    change when the run began. A state that can't be written is logged."""
    try:
        return None if review.record_failed_fix(state, number, unchanged) else review.FAILED_FIX
    except Exception:  # noqa: BLE001 - the command still says that the run failed.
        worker.log_error(state)
        return review.FAILED_FIX
