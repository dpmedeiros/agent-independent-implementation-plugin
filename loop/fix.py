"""`improve fix <id> [<instruction>]` and `improve fix <id> --rebase [<branch>]`: a model run that prepares a fix for
one item, on the user's request (K38 to K40).

Reviews only diagnose (K37), so this is the one way a fix is prepared. The command checks what the item allows, shows
the plan the run will follow and asks. After a `y` it takes the run lock, reads the item again and, like `improve
review`, stops when a tool, the sandbox or the disk is missing (`loop/runner.py`'s checks) or when the item's own repo
can't be copied. Then it makes the clones (`worker.prepare_clones`), records the run's start, which names the item and
no session (K39), and runs the agent with a review's model, time limit and sandbox. Neither the limits on automatic
starts nor a pause hold it back. The agent's fix note is applied to the item only, never kept in notes.jsonl, and the
item says how the run ended: a kept fix, or `last_fix` (`loop/review.py`).

An instruction is the user's own text, typed with the command. It is kept among the item's replies before the run
starts, and with it the run may replace a ready fix: it gets that fix's diff, and a fix it keeps takes the place of the
item's. In a repo whose `ship` setting is `pr`, ship's checks run before the question, and a kept fix is shipped by the
same command.

`--rebase` brings a ready fix onto the newest commit of its target without a model (`improve.rebase_fix`). The target
is the branch stored on the fix, or else the default branch; a `<branch>` given with it becomes the target. Only when
the rebase stops on conflicts does a run as above follow, with a fixed instruction that isn't kept as a reply. A run
for a fix with a target starts from that branch.

Everything the model wrote reaches the terminal through `runner.say`, which removes control characters, and none of it
reaches a log.
"""

import json
import secrets
import shutil
import signal
import sys
from collections.abc import Callable
from pathlib import Path

from loop import cleanup, commands, common, listing, reconcile, review, runner, state as loop_state, worker
from loop import config as loop_config
from loop.checks import Conflict, ShipFailure, TooLarge

NO_TERMINAL = "improve fix asks you to confirm; run it in a terminal"
CONSENT = ("This starts a model run that prepares a fix for #{number} in a copy of {repo}. Nothing in your files "
           "changes until you run improve ship.")
QUESTION = "Prepare a fix for #{number}?"
SHIP_CONSENT = ("This starts a model run that prepares a fix for #{number} in a copy of {repo}. When it prepares one, "
                "this command tests it in the sandbox and pushes it to origin, and opens a draft pull request when "
                "origin is on github.com and gh is signed in.")
SHIP_QUESTION = "Prepare and ship a fix for #{number}?"
SHIP_STOPPED = "stopped while shipping the fix for #{number}; run improve ship to go on"
CUT = "only the first {limit} characters of your instruction reach the run"
OPEN_PULL_REQUEST = ("improve: #{number} has an open pull request; comment there, or close it and run improve ship, "
                     "then improve fix {number} <instruction>")
NO_DIFF = "no fix run: the diff of #{number}'s fix can't be read: {problem}"
PREPARED = "prepared a fix for #{number}; run improve show {number}"
CHANGED = "#{number} changed; no run was started"
NOT_COPIED = "no fix run: {repo} couldn't be copied: {problem}"
STOPPED = "stopped; the fix run for #{number} was not completed"
REBASE_OPEN_PULL_REQUEST = ("improve: #{number} has an open pull request; close it and run improve ship, then "
                            "improve fix {number} and improve fix {number} --rebase")
NO_FIX_TO_REBASE = "improve: #{number} has no fix to rebase; run improve show {number}"
NOT_A_BRANCH = "improve: {branch} is not a branch name"
NOT_ADDED = "#{number} isn't in a repo you added{add}"
CONFLICTS = "the fix for #{number} conflicts with {target} in {paths}"
REDO = "Redo this fix on the current code, and keep what it does."
EXIT_DONE = 0
EXIT_FAILED, EXIT_USAGE, EXIT_LOCK_HELD = runner.EXIT_FAILED, runner.EXIT_USAGE, runner.EXIT_LOCK_HELD


def refusal_of(item: dict, repos: list[loop_config.Repo], instructed: bool) -> str | None:
    """Return why an item can't get a fix (K38), or None. A finding that is `open`, has no change, belongs to a
    configured repo and has a planned change: a brief with a `change`, or no brief at all. With an instruction, also an
    item with a ready fix that wasn't pushed: `waiting` or `blocked`, with a change, and not unsettled."""
    number = item["id"]
    if item.get("state") in ("dismissed", "done"):
        return f"#{number} is {item['state']}"
    if instructed and has_open_pull_request(item):
        return OPEN_PULL_REQUEST.format(number=number)
    ready = instructed and loop_state.ready_fix(item)
    if not ready and (item.get("change") or item.get("state") != "open"):
        return f"#{number} already has a fix; run improve show {number}"
    if refusal := repo_refusal(item, repos):
        return refusal
    if not listing.plans_change(listing.brief_of(item)):
        return f"#{number} has no planned change in your repos; only the changes it strongly suggests can fix it"
    return None


def has_open_pull_request(item: dict) -> bool:
    pull_request = item.get("pr")
    return isinstance(pull_request, dict) and pull_request.get("state") == "OPEN"


def repo_refusal(item: dict, repos: list[loop_config.Repo]) -> str | None:
    """Return the refusal of an item whose repo isn't added to the loop, or None."""
    if item.get("repo") in {repo.key for repo in repos}:
        return None
    add = f"; run {loop_state.ADD_REPO}" if item.get("repo") else ""
    return NOT_ADDED.format(number=item["id"], add=add)


def rebase_refusal(item: dict, repos: list[loop_config.Repo]) -> str | None:
    """Return why an item's fix can't be rebased, or None: it has no ready fix, or its repo isn't added."""
    if item.get("state") not in ("dismissed", "done") and has_open_pull_request(item):
        return REBASE_OPEN_PULL_REQUEST.format(number=item["id"])
    if not loop_state.ready_fix(item):
        return NO_FIX_TO_REBASE.format(number=item["id"])
    return repo_refusal(item, repos)


def branch_name_refusal(repo: Path, branch: str) -> str | None:
    """Return why git takes `branch` for no branch name, or None. `HEAD` is refused too: origin/HEAD is a symbolic ref,
    which a fetch would write through. Raise ShipFailure when git can't say."""
    result = common.checkout_git(repo, "check-ref-format", f"refs/heads/{branch}")
    if branch == "HEAD" or result.returncode == 1:
        return NOT_A_BRANCH.format(branch=branch)
    if result.returncode != 0:
        raise ShipFailure(f"could not check the branch name: {common.failure_text(result.stderr)}")
    return None


def rebase_command(state: Path, number: int, onto: str | None, rebase: Callable[[Path, int, dict, str | None], str],
                   ship_checks: Callable[[Path], int | None], ship_fix: Callable[[int], int]) -> int:
    """`improve fix <id> --rebase [<onto>]`. Run `rebase(repo_path, number, change, onto)` under the run lock; it asks
    nothing.
    On a conflict, let the lock go and go on as `fix_command` with the instruction REDO, whose code is then the
    command's. Return 0 when the fix is rebased or already up to date, 1 when a step failed, 2 for a refusal and 3 while
    another run holds the lock."""
    commands.require_configured(state)
    loaded = reconcile.refresh(state)
    item = loop_state.item_numbered(loaded.document, number)
    if item is None:
        runner.say(commands.NO_ITEM.format(number=number), sys.stderr)
        return EXIT_USAGE
    repos = loop_config.repos(loaded.settings)
    refusal = rebase_refusal(item, repos)
    if refusal:
        if onto is not None and refusal == REBASE_OPEN_PULL_REQUEST.format(number=number):
            refusal += f" {onto}"
    elif onto is not None:
        try:
            refusal = branch_name_refusal(listing.repo_path_of(item, repos), onto)
        except (ShipFailure, common.CheckoutUnreadable) as failure:
            runner.say(f"#{number}: {failure}")
            return EXIT_FAILED
    if refusal:
        runner.say(refusal, sys.stderr)
        return EXIT_USAGE
    lock, code = run_lock(state)
    if lock is None:
        return code
    conflicted = None
    try:
        runner.say(rebase(listing.repo_path_of(item, repos), number, item["change"], onto))
    except Conflict as conflict:
        runner.say(CONFLICTS.format(number=number, target=conflict.target, paths=", ".join(conflict.paths)))
        conflicted = conflict
    except (ShipFailure, TooLarge) as failure:
        runner.say(f"#{number}: {failure}")
        return EXIT_FAILED
    finally:
        common.release_worker_lock(lock)
        sweep_dismissed(state)
    if conflicted:
        return fix_command(state, number, REDO, ship_checks, ship_fix, redo=conflicted)
    return EXIT_DONE


def run_lock(state: Path) -> tuple[object, int]:
    """Take the run lock for a fix. Return (lock, 0), or (None, the exit code) after saying why it can't be had."""
    try:
        lock = common.acquire_worker_lock_after_cleanup(state, "fix", "user")
    except OSError as error:
        runner.say(f"improve: can't open {state / 'worker.lock'}: {error}", sys.stderr)
        return None, EXIT_FAILED
    if lock is None:
        runner.say(listing.held_text(state), sys.stderr)
        return None, EXIT_LOCK_HELD
    return lock, EXIT_DONE


def sweep_dismissed(state: Path) -> None:
    """Sweep the refs of items dismissed while the lock was held, once it is let go (R1-33)."""
    try:
        if reconcile.has_dismissed_refs(state):
            reconcile.sweep_if_free(state, "user")
    except OSError:
        worker.log_error(state)


def fix_command(state: Path, number: int, instruction: str | None,
                ship_checks: Callable[[Path], int | None], ship_fix: Callable[[int], int],
                redo: Conflict | None = None) -> int:
    """`improve fix <id> [<instruction>]`. In a repo on `ship = pr`, `ship_checks(repo_path)` runs before the question
    and ends the command with the code it returns, and `ship_fix(number)` ships a kept fix under the same lock; its code
    is then the command's. With `redo`, the conflict of a plain rebase, the instruction isn't the user's and isn't kept
    among the replies, and the run starts from the branch that rebase was moving to.
    Return 0 when the fix is prepared, 1 when the user said no, the item changed while it asked,
    or the run didn't prepare one, 2 for a refusal or a missing tool, and 3 while another run holds the lock. Raises
    the errors of a state or configuration that can't be used, for `improve.main` to print. Once the run has an
    outcome (`run_fix`), Ctrl+C is ignored until this returns, and the handler it found is put back there."""
    if not commands.at_terminal(NO_TERMINAL):
        return EXIT_USAGE
    commands.require_configured(state)
    loaded = reconcile.refresh(state)
    item = loop_state.item_numbered(loaded.document, number)
    if item is None:
        runner.say(commands.NO_ITEM.format(number=number), sys.stderr)
        return EXIT_USAGE
    repos = loop_config.repos(loaded.settings)
    refusal = refusal_of(item, repos, instruction is not None)
    if refusal:
        runner.say(refusal, sys.stderr)
        return EXIT_USAGE
    repo = next(repo for repo in repos if repo.key == item["repo"])
    ships = loop_config.ship_setting(loaded.settings, repo.path) == loop_config.SHIP_PR
    if ships and (code := ship_checks(repo.path)) is not None:
        return code
    print(listing.show(item, listing.repo_path_of(item, repos), repos=repos, document=loaded.document), end="")
    if instruction is not None and len(instruction) > worker.REPLY_CHARACTERS:
        runner.say(CUT.format(limit=worker.REPLY_CHARACTERS))
    runner.say((SHIP_CONSENT if ships else CONSENT).format(number=number, repo=item["repo"]))
    if not commands.confirmed((SHIP_QUESTION if ships else QUESTION).format(number=number)):
        return EXIT_FAILED
    lock, code = run_lock(state)
    if lock is None:
        return code
    handler = signal.getsignal(signal.SIGINT)
    try:
        try:
            code = run_under_lock(state, lock, number, item, instruction, redo)
        except KeyboardInterrupt:
            runner.say(STOPPED.format(number=number))
            code = EXIT_FAILED
        if ships and code == EXIT_DONE:
            signal.signal(signal.SIGINT, handler)  # The run ignored Ctrl+C; it stops the tests of the ship step.
            try:
                code = ship_fix(number)
            except KeyboardInterrupt:
                runner.say(SHIP_STOPPED.format(number=number))
                code = EXIT_FAILED
    finally:
        common.release_worker_lock(lock)
    try:
        sweep_dismissed(state)
    finally:
        signal.signal(signal.SIGINT, handler)
    return code


def run_under_lock(state: Path, lock, number: int, seen: dict, instruction: str | None,
                   redo: Conflict | None) -> int:
    """Everything after the `y`, holding the run lock: prepare state, read the item again and stop for what it needs
    (K38), run, then end the run (`end_run`). `seen` is the item as the user saw it."""
    runner.prepare_state(state)
    if shutil.which("git") is None:
        runner.say(runner.MISSING_GIT, sys.stderr)
        return EXIT_USAGE
    runner.delete_stale_staging(state)
    runner.load_state(state)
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
        return run_in_directory(state, lock, config, number, repo, instruction, redo)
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


def run_in_directory(state: Path, lock, config: dict, number: int, repo: loop_config.Repo,
                     instruction: str | None, redo: Conflict | None) -> int:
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
                context = runner.Context(state, config, lock, False, {})
                return run_fix(context, number, repo, run_dir, log, instruction, redo)
            finally:
                try:
                    worker.remove_run_directory(state, run_dir)
                except OSError:
                    worker.log_error(state)
        except OSError as error:
            runner.say(f"improve: couldn't run the fix: {error}", sys.stderr)
            return EXIT_FAILED


def run_fix(context: runner.Context, number: int, repo: loop_config.Repo, run_dir: Path, log,
            instruction: str | None, redo: Conflict | None) -> int:
    """Make the clones, record the start and run the agent. Print how the run ended and return the exit code. Without
    a clone of the item's own repo nothing starts and no start is recorded (K38). However the run ends, by itself, by
    an error or by Ctrl+C, the start gets its ending, and from then on Ctrl+C is ignored until `fix_command` returns,
    so only recording, printing and cleanup are left and none can change the result (K40)."""
    state = context.state
    document = loop_state.read_document(state) or {"items": {}}
    stored = loop_state.item_numbered(document, number)
    branch = redo.branch if redo else (loop_state.target_of(stored) or {}).get("branch")
    targets = {repo.key: common.ORIGIN_REFS + branch} if branch else {}
    workspace = worker.prepare_clones(context.config, state, run_dir, context.unreadable, targets)
    problem = workspace.unavailable.get(repo.key)
    if branch and not problem and repo.key not in workspace.bases:
        problem = f"could not read origin/{branch} in the copy"
    if problem:
        runner.say(NOT_COPIED.format(repo=repo.key, problem=problem), sys.stderr)
        return EXIT_FAILED
    target = {"branch": branch, "base": workspace.bases[repo.key]} if branch else None
    earlier = stored.get("change")  # The ready fix an instructed run may replace.
    fixed = {"session_id": None, "transcript_path": None, "cwd": None, "mode": "fix", "issues": None,
             "item": worker.fix_item(stored), **runner.run_input(context.config, run_dir, workspace, targets),
             "post_mortem": [], "exclude": []}
    if instruction is not None:
        fixed["instruction"] = loop_state.shown_text(instruction)[:worker.REPLY_CHARACTERS]
    if earlier:
        try:
            ref = common.quarantine_ref(repo.path, earlier["branch"])
            base = (loop_state.target_of(stored) or {}).get("base")
            diff = listing.diff_output(repo.path, ref, text=False, base=base)
        except common.CheckoutUnreadable as problem:
            runner.say(NO_DIFF.format(number=number, problem=problem), sys.stderr)
            return EXIT_FAILED
        path = run_dir / "earlier.diff"
        path.write_bytes(diff)
        fixed["earlier_diff"] = str(path)
    prompt = worker.build_prompt(worker.write_input(run_dir, worker.build_input(fixed, [], [])))
    if instruction is not None and redo is None:
        keep_instruction(state, number, instruction)
    try:
        record_start(state, number)
    except OSError as error:
        runner.say(f"improve: couldn't record the start in {state / 'starts.jsonl'}: {error}", sys.stderr)
        return EXIT_FAILED
    staged: dict[str, dict[str, str]] = {}  # What the run staged from its clones: its own commit.
    try:
        try:
            result = run_agent(context, number, repo, workspace, run_dir, prompt, log, earlier, staged, target)
        finally:
            signal.signal(signal.SIGINT, signal.SIG_IGN)
    except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001 - however it ended, the start gets an ending.
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # also when the Ctrl+C came before the line above ran.
        if isinstance(error, Exception) and not isinstance(error, worker.Stopped):
            worker.log_error(state)
        result = review.FAILED_FIX
    if result == review.FAILED_FIX:
        result = record_failure(state, number, (earlier or {}).get("head"), set(staged.get(repo.key, {}).values()))
    if result is None:
        runner.say(PREPARED.format(number=number))
        return EXIT_DONE
    runner.say(f"fix: {result}")
    return EXIT_FAILED


def keep_instruction(state: Path, number: int, instruction: str) -> None:
    """Keep the instruction among the item's replies, where a later review reads it, however the run ends."""
    with loop_state.transaction(state) as loaded:
        item = loop_state.item_numbered(loaded.document, number)
        if item is not None:
            before = loop_state.snapshot(item)
            loop_state.add_reply(item, "fix", instruction)
            loop_state.finish(item, before)


def record_start(state: Path, number: int) -> None:
    """Append the run's start to starts.jsonl in one write that begins with a newline, so a line a power loss cut short
    ends there (R3-7). It names the item and no session, so no reader of a session's starts takes it (K39)."""
    stamp = worker.now_utc()
    start = {"kind": "fix", "item": number, "run_started": stamp, "at": stamp}
    common.append_to_note_file(state / "starts.jsonl", "\n" + json.dumps(start))


def run_agent(context: runner.Context, number: int, repo: loop_config.Repo, workspace: worker.Workspace, run_dir: Path,
              prompt: str, log, earlier: dict | None, staged: dict, target: dict | None) -> str | None:
    """Run the agent and apply its note. Return None when the fix was kept, else the result the item holds (K40), or
    `failed`, which the caller records: a run that ran out of time, was killed by a signal or left no valid note
    failed, whatever a note it left says. Raises when the run was stopped or something failed; the caller records
    that as `failed` too."""
    state = context.state
    code, timed_out = runner.start_agent(context, prompt, run_dir, log, {"run": "fix", "item": number})
    note = None if timed_out or code is None or code < 0 else worker.select_fix_note(run_dir / "note.jsonl", number)
    if note is None:
        return review.FAILED_FIX
    return worker.apply_fix(state, number, repo, note, workspace, secrets.token_hex(6), earlier, staged, target)


def record_failure(state: Path, number: int, head: str | None, staged: set[str]) -> str | None:
    """End a started run that has no result yet (K40): record `failed` on its item, and return that result, or None
    when the item already holds this run's fix, which then stays. `head` is the commit of the fix the item had when the
    run began, or None, and `staged` the commits the run staged. A state that can't be written is logged."""
    try:
        return None if review.record_failed_fix(state, number, head, staged) else review.FAILED_FIX
    except Exception:  # noqa: BLE001 - the command still says that the run failed.
        worker.log_error(state)
        return review.FAILED_FIX
