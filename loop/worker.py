"""What one run of the agent is made of: the clones, the input, the agent, the note. A run is a review of a session or,
when the user asks for a fix, a fix run for an item (K39).

`loop/runner.py` orders the steps of a review and `loop/fix.py` those of a fix run; both own the run lock, and this
module holds the steps. Each run goes in a fresh directory, <state>/runs/<session id>/ or <state>/runs/fix-<item id>/,
under Claude Code's sandbox, which lets the agent write only there. The clones in <run>/clones/ are made from the refs
of the user's checkouts, with no fetch (R3-11), and hold no branch of the agent's before it starts. A review's input
names the issues file the worker writes (K41). After the agent exits, its process group is killed, its cost is
recorded (`loop/costs.py`), its note is read, the clones' auto-improve/* branches are staged, and the note is applied
through loop/review.py, which turns a review's findings into items and keeps no branch, and turns a fix run's branch
into a quarantine ref. A review's note that can't be applied is still kept, with `unapplied`, so a session never runs
twice because applying its note failed. A fix run's note is never kept in notes.jsonl: one that can't be applied fails
the run. The log names each branch that wasn't kept. A run directory that can't be removed is logged and left, and the
next run of that name takes another. A runs/ that is a link is used and never emptied, since its target may hold files
the loop never made (R1-81).
"""

from datetime import datetime, timezone
from itertools import chain
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
import traceback
from typing import Callable, NamedTuple

sys.dont_write_bytecode = True
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT))

from loop import (  # noqa: E402
    checks, common, config as loop_config, costs, folders, review, state as loop_state, suggestions,
)
from loop.config import Repo  # noqa: E402

PROMPT_FILE = PLUGIN_ROOT / "loop" / "prompt.md"
# The headless agent must not publish anything: only `improve ship`, which the user runs, pushes or writes to GitHub.
DENIED_COMMANDS = ("git push", "gh pr", "gh api", "gh issue", "gh release", "gh repo")
# A user's RTK PreToolUse hook rewrites `gh pr list` to `rtk gh pr list`, which the plain patterns don't match.
DISALLOWED_TOOLS = (
    *(f"Bash({command}:*)" for command in DENIED_COMMANDS),
    *(f"Bash(rtk {command}:*)" for command in DENIED_COMMANDS),
    # Deferred and background tools need no permission, so dontAsk doesn't stop them; a scheduled wakeup kept
    # claude -p alive, holding worker.lock, long after the agent finished.
    "ScheduleWakeup", "CronCreate", "CronDelete", "Monitor", "RemoteTrigger", "PushNotification",
)
DEFAULT_TIMEOUT_SECONDS = 3600
BWRAP_CHECK_SECONDS = 10
CLONE_SECONDS = 600
# The program a clone's fetch runs in the user's checkout. A git without the CVE-2024-32465 fix has that upload-pack
# fetch a partial clone's missing objects from its promisor remote with the program `remote.<name>.uploadpack` names,
# and GIT_NO_LAZY_FETCH, which git knows from 2.44, doesn't stop it there. GIT_ALLOW_PROTOCOL=<common.NO_TRANSPORT>
# does: upload-pack opens no transport, so a clone whose objects the checkout lacks fails, as it does on a git with the
# fix. The value is the one of common.BOUNDED_ENVIRONMENT, and is explained there. It is a plain run of slashes, so the
# shell that runs this command takes it as one word.
CHECKOUT_UPLOAD_PACK = f"GIT_ALLOW_PROTOCOL={common.NO_TRANSPORT} GIT_NO_LAZY_FETCH=1 git-upload-pack"
# Credential files under the user's home that the agent's Read tool is denied, as a second barrier behind the
# sandbox's lack of network access.
CREDENTIAL_PATHS = (".ssh/**", ".config/gh/**", ".git-credentials", ".netrc", ".config/git/credentials", ".aws/**")
DEFAULT_MODEL = "claude-opus-5-5"
MAX_NOTE_BYTES = 64 * 1024
# A session id may be this long, so a suffix still leaves a name a file system takes.
RUN_NAME_LIMIT = 200
IDENTITY_KEYS = ("user.name", "user.email")
NOTE_VERDICTS = ("clean", "note-only", "changed")
UNAPPLIED_CHARACTERS = 300
# R3-12: the most commits in the input.
COMMIT_CAP = 100
# K41: a reply is cut to 500 characters in a record, and the first line of a cause to 200 in the issues list; a source
# isn't cut. The characters written as a space, and those written as `?`.
REPLY_CHARACTERS, LINE_CHARACTERS = 500, 200
SPACED_CHARACTERS = re.compile("[\\x00-\\x1f\\x7f-\\x9f\\u2028\\u2029]")
SURROGATES = re.compile("[\\ud800-\\udfff]")
ISSUES_HEADER = "issue, state, repo, source, files, cause"
FILE_SEPARATOR = " ; "


class Workspace(NamedTuple):
    """The configured repos the agent can work on in this run, each with its clone in the run directory, and what to
    say about the repos left out: `problems` as lines for `review`, and `unavailable` as {repo key: problem}. `bases`
    holds the commit each clone's `origin/main` had when the clone was made, for a brief to be judged against (K42)."""

    user_repos: list[Repo]
    clones: list[Path]
    problems: list[str]
    bases: dict[str, str]
    unavailable: dict[str, str]


def parse_time(text: object) -> datetime | None:
    """Return an ISO-8601 time as an aware datetime, reading a time without an offset as UTC, or None."""
    try:
        stamp = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def parse_lines(text: str) -> list[object]:
    """Parse each line that is JSON. Only a newline ends a line: JSON allows U+2028, U+0085 and the like in a string."""
    parsed = []
    for line in text.split("\n"):
        try:
            parsed.append(json.loads(line))
        except common.JSON_ERRORS:
            continue
    return parsed


# Notes


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def select_note(note_path: Path, session_id: str, run_started: str) -> dict:
    """Return the agent's first valid note line with `at` and `run_started` set, or a failed note when none qualifies.

    A valid line is a JSON object whose session is the item's and whose verdict is clean, note-only or changed. Only
    the fields a note may have are kept (R1-44), and a line that can't be read is not valid. The given `run_started`
    replaces any value the agent wrote.
    """
    now = now_utc()
    for note in parse_lines(read_note_file(note_path)):
        if isinstance(note, dict) and note.get("session") == session_id and note.get("verdict") in NOTE_VERDICTS:
            return {**review.stored_fields(note), "at": now, "run_started": run_started}
    return {"session": session_id, "verdict": "failed", "cause": "no valid note", "at": now, "run_started": run_started}


def select_fix_note(note_path: Path, number: int) -> dict | None:
    """Return the first line of a fix run's note file that is a valid note for item `number` (`review.fix_note_from`),
    or None when none is. The note is never kept in notes.jsonl (K39)."""
    notes = (review.fix_note_from(line, number) for line in parse_lines(read_note_file(note_path)))
    return next((note for note in notes if note is not None), None)


def read_note_file(note_path: Path) -> str:
    """Return the agent's note file text, or "" unless it is a regular file of at most MAX_NOTE_BYTES.

    The agent controls the run directory, so the file is opened without following a link or blocking on a FIFO,
    and checked through the open descriptor before anything is read.
    """
    try:
        descriptor = os.open(note_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return ""
    try:
        status = os.fstat(descriptor)
        if not stat.S_ISREG(status.st_mode) or status.st_size > MAX_NOTE_BYTES:
            return ""
        return os.read(descriptor, MAX_NOTE_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return ""
    finally:
        os.close(descriptor)


def append_note(state: Path, note: dict) -> None:
    common.append_to_note_file(state / "notes.jsonl", json.dumps(note) + "\n")


def failed_note(session_id: str, cause: str, run_started: str, run: str) -> dict:
    return {"session": session_id, "verdict": "failed", "cause": cause, "at": now_utc(), "run_started": run_started,
            "run": run}


def finish_review(state: Path, note: dict, apply: Callable[[dict], None]) -> dict:
    """Apply a note and append it (R3-8). An `Exception` from `apply` is logged with its traceback and recorded in the
    note as `unapplied`, so the note is kept all the same. Anything else, such as Ctrl+C, appends nothing and is
    raised again. An `OSError` from the append is raised. Return the note as appended."""
    try:
        apply(note)
    except Exception as error:  # noqa: BLE001 - whatever failed, the note is kept.
        log_error(state)
        lines = str(error).splitlines()
        text = f"{type(error).__name__}: {lines[0]}" if lines and lines[0] else type(error).__name__
        note = {**note, "unapplied": text[:UNAPPLIED_CHARACTERS]}
    append_note(state, note)
    return note


# Clones


def seconds_text(count: int) -> str:
    return f"{count} second" if count == 1 else f"{count} seconds"


def first_line(text: str, fallback: str) -> str:
    lines = text.strip().splitlines()
    return lines[0] if lines else fallback


def prepare_clones(config: dict, state: Path, run_dir: Path, unreadable: dict) -> Workspace:
    """Clone each configured repo from its checkout into <run>/clones/, unable to push, and record the repos left out
    in skipped.json. `unreadable` holds the repos whose checkout a read of this run couldn't finish, with the problem:
    later reviews of the run leave them out without running git there again (R3-19).

    A repo without a git identity, or whose clone fails, is logged and left out of this run."""
    clones = common.make_private_directory(run_dir / "clones")
    workspace = Workspace([], [], [], {}, {})
    skipped = []
    environment = {**common.no_push_environment(os.environ), "GIT_CONFIG_GLOBAL": "/dev/null",
                   "GIT_ALLOW_PROTOCOL": "file", "GIT_DEFAULT_REF_FORMAT": "files"}
    try:
        for repo in loop_config.repos(loop_config.with_defaults(config)):
            clone = clones / loop_config.repo_name(repo.path)
            problem = unreadable.get(repo.path) or (snapshot_folder(repo, state) if repo.folder else None) \
                or clone_repo(repo, clone, environment, unreadable)
            if problem:
                log_line(state, f"skipping {repo.path}: {problem}")
                skipped.append(str(repo.path))
                workspace.problems.append(f"{repo.key} wasn't available to the review: {problem}")
                workspace.unavailable[repo.key] = problem
                continue
            workspace.user_repos.append(repo)
            workspace.clones.append(clone)
            base = clone_base(clone, environment)
            if base:
                workspace.bases[repo.key] = base
    finally:
        common.remove_tree(Path(environment["GH_CONFIG_DIR"]))
    write_skipped(state, skipped)
    return workspace


def clone_base(clone: Path, environment: dict) -> str | None:
    """Return the commit the clone's `origin/main` holds, read before the agent runs with the environment of the clone's
    other steps, or None when it can't be read."""
    try:
        result = common.git_within(clone, "rev-parse", "--verify", "--quiet", f"{common.FALLBACK_BASE}^{{commit}}",
                                   seconds=CLONE_SECONDS, env=environment, inherit=False)
    except (subprocess.TimeoutExpired, OSError):
        return None
    return result.stdout.strip() or None if result.returncode == 0 else None


def kind_of(path: Path | Repo) -> str:
    """Return the kind of a repo, `plugin`, `skill` or `ordinary`, read at its checkout's default branch (K9), or of a
    folder, read from its files (K3). A repo whose kind can't be read is `ordinary`, the kind that has no manifest to
    keep."""
    try:
        return checks.kind_of_repo(path) if isinstance(path, Repo) else checks.kind_of_checkout(path)
    except checks.RepoUnreadable:
        return checks.ORDINARY


def snapshot_folder(repo: Repo, state: Path) -> str | None:
    """Commit the folder's files to its store when they changed (K11). Return the problem met, or None; the log says
    only how many files were left out."""
    try:
        _commit, left_out = folders.snapshot(repo)
    except folders.Unreadable as problem:
        return str(problem)
    if left_out:
        log_line(state, f"{repo.key}: left out {left_out} {'file' if left_out == 1 else 'files'} the loop doesn't copy")
    return None


def clone_repo(repo: Repo, clone: Path, environment: dict, unreadable: dict) -> str | None:
    """Make the repo's clone. Return the problem met, or None, and remember a checkout git couldn't read."""
    try:
        return create_clone(repo.home, clone, environment, repo.folder)
    except common.CheckoutUnreadable as problem:
        unreadable[repo.path] = str(problem)
        return str(problem)


def create_clone(repo: Path, clone: Path, environment: dict, folder: bool = False) -> str | None:
    """Make a clone of the checkout's `origin/*` refs, checked out at its default branch, which the clone calls
    origin/main whatever its name. Return the problem met, or None. The clone holds no branch of the agent's, and no
    step reaches the network (R3-11). Raises CheckoutUnreadable when reading the identity or the default branch ran out
    of time or printed too much (R3-19), or a clone step ran out of time: the repo is then left out for the rest of the
    run (K27).

    The identity is checked first, so no clone is made for a repo that can't commit under the user's identity. The
    first fetch leaves out the checkout's own `main` and the branches below it, which the second fetch's `main` could
    not live beside; the other branches stay, since the commits the prompt lists may be on them (H7).
    """
    identity = {key: common.checkout_output(repo, "config", "--get", key) for key in IDENTITY_KEYS}
    missing = [key for key, value in identity.items() if not value]
    if missing:
        return f"{' and '.join(missing)} not set in the repo"
    base = common.base_ref(repo)
    if base is None:
        return common.NO_DEFAULT_BRANCH
    fetch_options = ("--quiet", "--no-tags", "--no-recurse-submodules", "--update-shallow",
                     f"--upload-pack={CHECKOUT_UPLOAD_PACK}", str(repo))
    steps = (
        ("init", clone.parent, ("--quiet", "--template=", str(clone))),
        *(("config", clone, (key, value)) for key, value in identity.items()),
        ("fetch", clone, (*fetch_options, f"+{common.ORIGIN_REFS}*:{common.ORIGIN_REFS}*", f"^{common.FALLBACK_BASE}",
                          f"^{common.FALLBACK_BASE}/*")),
        ("fetch", clone, (*fetch_options, f"+{base}:{common.FALLBACK_BASE}")),
        ("checkout", clone, ("--quiet", "--no-recurse-submodules", "--detach", common.FALLBACK_BASE)),
    )
    for name, directory, arguments in steps:
        if folder and name == "checkout":
            folders.write_attributes(clone)
        try:
            result = common.git_within(directory, name, *arguments, seconds=CLONE_SECONDS, env=environment,
                                       inherit=False)
        except subprocess.TimeoutExpired:
            raise common.CheckoutUnreadable(f"git {name} ran out of time after {seconds_text(CLONE_SECONDS)}") from None
        if result.returncode != 0:
            return f"git {name} failed: {first_line(common.failure_text(result.stderr), f'exit {result.returncode}')}"
    return None


def write_skipped(state: Path, repos: list[str]) -> None:
    """Record the repos this run skipped, for the SessionStart message."""
    common.write_atomically(state / "skipped.json", json.dumps({"repos": repos}) + "\n")


# The input


def build_input(fixed: dict, commits: list[dict], notes: list[dict]) -> dict:
    """Return the input of a run (R3-12): `fixed`, `since` from the session's notes, and the commits cut to COMMIT_CAP.

    `commits` is the window's commits, each with `at`, its author time; those in an earlier note that isn't `failed`
    are left out, the rest go newest first and `at` is dropped. `left_out` counts what the cap dropped."""
    kept = [note for note in notes if note.get("verdict") != "failed"]
    covered = {entry.get("sha") for note in kept for entry in note.get("commits") or [] if isinstance(entry, dict)}
    fresh = sorted((entry for entry in commits if entry["sha"] not in covered), key=lambda entry: -entry["at"])
    listed = [{name: entry[name] for name in ("sha", "repo", "by", "subject")} for entry in fresh]
    return {**fixed, "since": since_of(kept), "commits": listed[:COMMIT_CAP],
            "left_out": {"commits": max(len(listed) - COMMIT_CAP, 0)}}


def since_of(kept: list[dict]) -> str | None:
    """Return the `reviewed_through` of the last note that isn't `failed`, else its `run_started`, else None."""
    last = kept[-1] if kept else {}
    return last.get("reviewed_through") or last.get("run_started")


def moment(text: object) -> float:
    stamp = parse_time(text)
    return stamp.timestamp() if stamp else 0.0


def replies_of(item: dict) -> list[dict]:
    """The replies of an item that are objects, latest first."""
    found = [(moment(reply.get("at")), index, reply) for index, reply in enumerate(item.get("replies") or [])
             if isinstance(reply, dict)]
    return [reply for _, _, reply in sorted(found, key=lambda entry: entry[:2], reverse=True)]


def session_dates(item: dict) -> list[str]:
    """The dates of an item's sessions, in its order, of those that have one."""
    dates = [entry.get("date") for entry in item.get("sessions") or [] if isinstance(entry, dict)]
    return [date for date in dates if isinstance(date, str) and loop_state.SAFE_DATE.fullmatch(date)]


def fix_item(item: dict) -> dict:
    """Return the item a fix run is given (K39): its id, repo, source, files, whole cause, count, the dates of its
    sessions, its replies latest first, each text cut to 500 characters, and its brief, or None when it has none. Each
    text is as `show` prints it, whatever an earlier version stored: the user agreed to that and no more (K38)."""
    shown = loop_state.shown_text
    replies = [{"at": reply.get("at"), "via": reply.get("via"),
                "text": shown(str(reply.get("text") or ""))[:REPLY_CHARACTERS]} for reply in replies_of(item)]
    files = [shown(entry, False) for entry in item.get("files") or [] if isinstance(entry, str)]
    brief = item.get("brief")
    return {
        "id": item["id"], "repo": item.get("repo"), "source": shown(item.get("source"), False) or None,
        "files": [entry for entry in files if entry.strip()], "cause": shown(item.get("summary")),
        "count": item.get("count"), "sessions": session_dates(item), "replies": replies,
        "brief": {**brief, **{name: shown(brief.get(name)) or None for name in review.BRIEF_LIMITS}}
        if isinstance(brief, dict) else None,
        "suggestions": suggestions_of(item, shown),
    }


def suggestions_of(item: dict, shown) -> list[dict]:
    """The item's suggestions a fix run is given (K34): each with its number, source, change, `needed`, and whether the
    user dismissed it, with their reason."""
    entries = item.get("suggestions") if isinstance(item.get("suggestions"), list) else []
    return [{"number": entry.get("number"), "source": shown(entry.get("source"), False) or None,
             "change": shown(entry.get("change")) or None, "needed": entry.get("needed"),
             "dismissed": bool(entry.get("dismissed")), "reason": shown(entry.get("reason")) or None}
            for entry in entries if isinstance(entry, dict)]


# The issues files (K41)


def plain(value: object) -> str:
    """Return a value for a line or a record: each character below U+0020, U+007F to U+009F, U+2028 and U+2029 as a
    space, so no text can make a field, a line or a record of another's, and a lone surrogate as `?`."""
    return SPACED_CHARACTERS.sub(" ", SURROGATES.sub("?", str(value)))


def issue_state(item: dict) -> str:
    """The state an issue's line gives: `dismissed`, else `shipped` for a shipped item (W1), else `listed`."""
    if item["state"] == "dismissed":
        return "dismissed"
    return "shipped" if loop_state.is_shipped(item) else "listed"


def issue_items(document: dict, keys: list[str]) -> list[dict]:
    """The listed, shipped and dismissed items of the configured repos, in that order (W2): the listed and the dismissed
    ones each by latest `updated`, the shipped ones by latest `shipped_at`, then higher id."""
    shown = [item for item in loop_state.all_items(document) if item.get("repo") in keys
             and (loop_state.is_listed(item) or item.get("state") == "dismissed" or loop_state.is_shipped(item))]
    states = ("listed", "shipped", "dismissed")
    return sorted(shown, key=lambda item: (
        states.index(issue_state(item)),
        -moment(item["shipped_at"] if loop_state.is_shipped(item) else item.get("updated")), -item["id"]))


def issue_fields(item: dict) -> dict[str, str]:
    """Return the labelled values an issue's record and its line share, each when it has one: its number, state, repo,
    source, files, which end with the sources of its suggestions (K43), and whole cause."""
    files = [entry for entry in item.get("files") or [] if isinstance(entry, str)]
    files = list(dict.fromkeys([*files, *suggestions.sources_of(item)]))
    fields = {"issue": f"#{item['id']}", "state": issue_state(item),
              "repo": item["repo"], "source": item.get("source"), "files": FILE_SEPARATOR.join(files),
              "cause": item.get("summary")}
    return {label: value for label, value in fields.items() if isinstance(value, str) and value}


def fix_fields(item: dict) -> list[tuple[str, object]]:
    """The labelled values of an item's fixes (W2): the number it repeats, as `#<id>`, and the date of that fix; for a
    shipped item also when and how it shipped and the merge commit ship recorded, when it is a commit's name."""
    repeated = item.get("repeat_of")
    fields = [("repeat_of", f"#{repeated}" if loop_state.is_integer(repeated) else None),
              ("fixed_at", item.get("fixed_at") if isinstance(item.get("fixed_at"), str) else None)]
    if loop_state.is_shipped(item):
        delivery = item.get("delivery") if isinstance(item.get("delivery"), dict) else {}
        merged = str(delivery.get("merge_commit"))
        fields += [("shipped_at", item["shipped_at"]), ("reason", item.get("reason")),
                   ("merge_commit", merged if loop_state.SAFE_SHA.fullmatch(merged) else None)]
    return fields


def issue_line(item: dict) -> str:
    """Return the line of an issue in issues.txt: six fields separated by tabs, `-` for one it hasn't."""
    fields = issue_fields(item)
    first = (str(item.get("summary") or "").splitlines() or [""])[0]
    cells = [fields["issue"], fields["state"], fields["repo"], fields.get("source", "-"),
             fields.get("files", "-"), first[:LINE_CHARACTERS]]
    return "\t".join(plain(cell) for cell in cells)


def suggestion_fields(item: dict) -> list[tuple[str, object]]:
    """The labelled values of an item's suggestions (K34): for each, its source, change and `needed`, and, when the user
    dismissed it, the reason they gave or `yes`."""
    fields = []
    for entry in suggestions.entries_of(item):
        label = f"suggestion {suggestions.name_of(item, entry)}"
        reason = str(entry.get("reason") or "")[:REPLY_CHARACTERS] or "yes"
        fields += [(f"{label} source", entry["source"]), (f"{label} change", entry.get("change")),
                   (f"{label} needed", suggestions.needed_of(entry))]
        fields += [(f"{label} dismissed", reason)] if suggestions.is_dismissed(entry) else []
    return fields


def issue_record(item: dict) -> list[str]:
    """Return the lines of an issue's record in issues/<id>.txt: its fields, how many sessions showed it and when, its
    brief, its suggestions and every reply, latest first. Each value is on its own labelled line."""
    brief = item.get("brief") if isinstance(item.get("brief"), dict) else {}
    lines = brief.get("lines")
    fields = [*issue_fields(item).items(), *fix_fields(item), ("count", item.get("count")),
              ("sessions", ", ".join(session_dates(item))),
              ("place", brief.get("place")), ("evidence", brief.get("evidence")),
              ("lines", ", ".join(map(str, lines)) if isinstance(lines, list) else None),
              *((name, brief.get(name)) for name in ("change", "ruled_out", "verify")),
              *suggestion_fields(item),
              *((f"reply ({reply.get('via')}, {reply.get('at')})", str(reply.get("text") or "")[:REPLY_CHARACTERS])
                for reply in replies_of(item))]
    return [f"{plain(label)}: {plain(value)}" for label, value in fields if value not in (None, "")]


def write_issues(run_dir: Path, document: dict, keys: list[str]) -> Path:
    """Write issues.txt and issues/<id>.txt in the run directory from state.json's `document`, for each listed, shipped
    and dismissed item of the configured repos `keys`, and return the path of issues.txt (K41, W2). The files are
    written again for each run, so nothing has to be kept in step with state.json."""
    items = issue_items(document, keys)
    records = common.make_private_directory(run_dir / "issues")
    for item in items:
        (records / f"{item['id']}.txt").write_text("\n".join(issue_record(item)) + "\n", encoding="utf-8")
    path = run_dir / "issues.txt"
    path.write_text("\n".join([ISSUES_HEADER, *map(issue_line, items)]) + "\n", encoding="utf-8")
    return path


def write_input(run_dir: Path, data: dict) -> Path:
    """Write the review's input to <run dir>/input.json and return its path. The ASCII escapes of `json.dumps` can write
    any string, a lone surrogate included."""
    path = run_dir / "input.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def build_prompt(path: Path) -> str:
    """Return prompt.md, a blank line, then the sentence that names the input file."""
    instructions = PROMPT_FILE.read_text(encoding="utf-8").rstrip()
    return f"{instructions}\n\nThe review's input is the JSON file {path}.\n"


# The agent


def agent_model(config: dict) -> str:
    """Return the model config.toml names, or the default."""
    model = config.get("model")
    return model if isinstance(model, str) and model else DEFAULT_MODEL


def denied_paths(claude_directory: Path, home: Path) -> list[str]:
    """Return the credential paths the agent may not read (R3-14), in Claude Code's `//<path>` form: the user's under
    `home`, Claude Code's login in its directory and the default login under `home`. Each is listed as written and, when
    that differs, at its real path; for a folder (`/**`), the folder before `/**` is resolved. Each appears once.

    The files of `gh` and git's credential store follow the user's configured folders: `$GH_CONFIG_DIR`, and
    `$XDG_CONFIG_HOME/gh` and `$XDG_CONFIG_HOME/git/credentials`, each when its variable holds an absolute path
    (K26)."""
    written = [*(f"{home}/{path}" for path in CREDENTIAL_PATHS),
               f"{claude_directory}/.credentials.json", f"{claude_directory}/.claude.json",
               f"{home}/.claude/.credentials.json", f"{home}/.claude.json", *configured_credential_paths()]
    return [f"//{path.lstrip('/')}" for path in dict.fromkeys(chain.from_iterable(map(with_real_path, written)))]


def configured_credential_paths() -> list[str]:
    """Return the credential paths under the folders GH_CONFIG_DIR and XDG_CONFIG_HOME name, for each that is set to an
    absolute path."""
    gh_folder, config_home = (os.environ.get(name, "") for name in ("GH_CONFIG_DIR", "XDG_CONFIG_HOME"))
    paths = [f"{gh_folder.rstrip('/')}/**"] if os.path.isabs(gh_folder) else []
    if os.path.isabs(config_home):
        paths += [f"{config_home.rstrip('/')}/gh/**", f"{config_home.rstrip('/')}/git/credentials"]
    return paths


def with_real_path(path: str) -> tuple[str, str]:
    """Return a path as written and at its real path."""
    if path.endswith("/**"):
        return path, f"{os.path.realpath(path.removesuffix('/**'))}/**"
    return path, os.path.realpath(path)


def claude_arguments(prompt: str, run_dir: Path, model: str, claude_directory: Path, home: Path) -> list[str]:
    """Return the arguments after the claude command: the prompt, only managed settings, the model, the plugin the
    prompt needs, no MCP server but the managed ones, dontAsk mode, the sandbox settings, the JSON output that reports
    the run's cost (U1) and the tools it may not use.

    `--setting-sources ""` keeps user, project and local settings out, so `--plugin-dir` loads the plugin the prompt
    needs: the copy that runs the loop (K7). The sandbox lets Bash write only in the cwd, the run directory, and the
    allow-list lets the agent read anywhere and edit only there. `Edit(//<path>/**)` is Claude Code's form for an
    absolute path.
    The deny list names the user's credential files under `home` and the folders they configured, and Claude Code's own
    login (R3-14), each as written and by its real path.
    """
    paths = denied_paths(Path(claude_directory), Path(home))
    settings = {
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "autoAllowBashIfSandboxed": True,
            "allowUnsandboxedCommands": False,
        },
        "permissions": {
            "allow": ["Read", "Grep", "Glob", "Agent", "Skill", f"Edit(//{str(run_dir).lstrip('/')}/**)"],
            "deny": [f"Read({path})" for path in paths],
        },
        # Hook code runs outside the sandbox, as the user. A hook that runs git in the agent's writable directory
        # would let planted repo config run a program, so no hook runs in the headless session.
        "disableAllHooks": True,
    }
    return ["-p", prompt, "--setting-sources", "", "--model", model, "--plugin-dir", str(PLUGIN_ROOT),
            "--strict-mcp-config", "--permission-mode", "dontAsk", "--settings", json.dumps(settings),
            "--output-format", "json", "--disallowedTools", *DISALLOWED_TOOLS]


def timeout_seconds() -> int:
    """Return the run timeout: IMPROVEMENT_LOOP_TIMEOUT when it is a positive integer, else one hour."""
    return common.seconds_from_environment("IMPROVEMENT_LOOP_TIMEOUT", DEFAULT_TIMEOUT_SECONDS)


class Stopped(Exception):
    """A signal stopped the loop while the agent ran. The agent's process group is dead."""

    def __init__(self, number: int):
        super().__init__(signal.Signals(number).name)
        self.number = number


def raise_stopped(number: int, _frame) -> None:
    raise Stopped(number)


def run_claude(state: Path, arguments: list[str], run_dir: Path, log, lock, who: dict) -> tuple[int | None, bool]:
    """Run the headless agent in the run directory, unable to push or call gh, with its errors in the open run log and
    its cost recorded as the run `who` names (`costs.Recording`).

    Return its exit code, or None when it can't start or outlives the timeout, and whether the timeout ran out.
    Session variables such as CLAUDECODE pass through unchanged. Raises Stopped on SIGINT, SIGHUP or SIGTERM, after
    killing the agent's group (R3-7)."""
    command = shlex.split(os.environ.get("IMPROVEMENT_LOOP_CLAUDE", "claude"))
    environment = {**common.no_push_environment(common.claude_environment(state, os.environ)),
                   "IMPROVEMENT_LOOP_WORKER": "1"}
    environment.pop(common.ALLOW_TEMP_STATE, None)
    handled = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)
    previous = {number: signal.signal(number, raise_stopped) for number in handled}
    try:
        return run_agent([*command, *arguments], run_dir, log, environment, lock, costs.Recording(state, who, log))
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
        common.remove_tree(Path(environment["GH_CONFIG_DIR"]))


def run_agent(command: list[str], run_dir: Path, log, environment: dict, lock,
              recording: costs.Recording) -> tuple[int | None, bool]:
    """Start the agent in its own session with its output in the recording's private file and its errors in the log,
    wait for it up to the timeout, then kill its process group, so no process it started outlives the run. Once the
    group is dead the run is recorded, however it ended; a run that never started is no run and has no line.

    The agent inherits the worker.lock descriptor, so the lock stays held while it runs even if the loop dies,
    and worker.lock names its pid beside the loop's.
    """
    limit = timeout_seconds()
    agent = None
    code = None
    try:
        try:
            agent = subprocess.Popen(
                command, cwd=run_dir, env=environment, stdin=subprocess.DEVNULL,
                stdout=recording.output or subprocess.DEVNULL, stderr=log, start_new_session=True,
                pass_fds=(lock.fileno(),),
            )
        except OSError as error:
            log.write(f"could not start {command!r}: {error}\n")
            return None, False
        common.set_agent_pid(lock, agent.pid)
        try:
            code = agent.wait(timeout=limit)
            return code, False
        except subprocess.TimeoutExpired:
            log.write(f"killed after {limit} seconds\n")
            return None, True
    finally:
        if agent is not None:
            common.kill_process_group(agent)
            recording.finish(code)
        recording.close()


def bwrap_problem() -> str | None:
    """On Linux, run `bwrap --ro-bind / / true` and return the cause when bwrap can't set up a sandbox, else None.

    Having bwrap on PATH is not enough: user namespaces may be restricted. The cause names the first line bwrap wrote
    to stderr. macOS needs no check.
    """
    if not sys.platform.startswith("linux"):
        return None
    try:
        result = subprocess.run(["bwrap", "--ro-bind", "/", "/", "true"], capture_output=True, text=True,
                                errors="replace", stdin=subprocess.DEVNULL, timeout=BWRAP_CHECK_SECONDS, check=False)
    except subprocess.TimeoutExpired:
        return f"bwrap failed (timed out after {BWRAP_CHECK_SECONDS} s)"
    except OSError as error:
        return f"bwrap failed ({error})"
    if result.returncode == 0:
        return None
    lines = result.stderr.strip().splitlines()
    return f"bwrap failed ({lines[0].strip() if lines else f'exit {result.returncode}'})"


# Applying the note


def apply_review(state: Path, note: dict, workspace: Workspace, session: review.SessionInfo, run_id: str) -> list[int]:
    """Stage the clones' branches the note names, apply the note to the items, and return the ids of the items the note
    created or joined. A review keeps no branch (K37): the staging keeps each commit in the user's repo, so the log can
    name it. However this ends, it logs each branch that wasn't kept and then deletes the staging refs."""
    pairs = list(zip(workspace.user_repos, workspace.clones))
    staged: dict[str, dict[str, str]] = {}
    try:
        review.stage_branches(state, pairs, run_id, review.findings_of(note), staged)
        return review.apply_note(state, note, session, workspace.bases)
    finally:
        log_unkept_branches(state, workspace.user_repos, staged)
        review.delete_staging(workspace.user_repos, run_id)


def apply_fix(state: Path, number: int, repo: Repo, note: dict, workspace: Workspace, run_id: str) -> str | None:
    """Stage the branch a fix run's note names, apply the note to its item, and return None when the fix was kept, else
    the result the item now holds (K40). A note's `findings` change nothing, and the log says so without their text.
    However this ends, it logs each branch that wasn't kept and then deletes the staging refs."""
    pairs = list(zip(workspace.user_repos, workspace.clones))
    staged: dict[str, dict[str, str]] = {}
    if note["findings"]:
        log_line(state, f"the fix note for #{number} held findings, which change nothing")
    try:
        review.stage_branches(state, pairs, run_id, [review.fix_finding(repo, note)], staged)
        return review.apply_fix(state, number, repo, note, staged)
    finally:
        log_unkept_branches(state, workspace.user_repos, staged)
        review.delete_staging(workspace.user_repos, run_id)


def log_unkept_branches(state: Path, repos: list[Repo], staged: dict[str, dict[str, str]]) -> None:
    """Name in logs/worker.log each branch that wasn't kept; its commit stays in the user's checkout until git prunes
    it. A log that can't be written is all there is to lose: it must not keep the staging refs, nor fail a note that
    was applied."""
    try:
        for branch, key, sha in review.unkept_branches(repos, staged):
            log_line(state, f"{branch} of {key} wasn't kept (commit {sha})")
    except OSError:
        pass


# Run directories


def run_name(session_id: object) -> str:
    """Return the name a run's directory carries: the session id, when it can be a file name."""
    return session_id if common.is_safe_session_id(session_id) else f"session-{secrets.token_hex(4)}"


def make_run_directory(state: Path, name: str) -> Path:
    """Make and return <state>/runs/<name>, or, when anything is there already, a directory with a random suffix on the
    name. Nothing is removed to make room, since in a linked runs/ it may be the user's own (R1-81), and a run
    directory that is left behind is never reused (R1-66). The directory is new, so it is the worker's and the only
    thing the worker removes there."""
    runs = (state / "runs").resolve()
    try:
        (runs / name).mkdir(mode=common.PRIVATE_DIRECTORY_MODE)
    except FileExistsError:
        return Path(tempfile.mkdtemp(prefix=f"{name[:RUN_NAME_LIMIT]}-", dir=runs))
    return runs / name


def remove_run_directory(state: Path, run_dir: Path) -> bool:
    """Remove a run directory the worker made, or an ordinary runs/ with what a worker left in it, whatever the agent
    did to its permissions or depth. Return whether it is gone; when not, say so in the log, since what is left stays
    until the user removes it."""
    if common.remove_tree(run_dir):
        return True
    log_line(state, f"{run_dir} could not be removed; it is left as it is and never reused")
    return False


log_line = common.log_line


def log_error(state: Path) -> None:
    """Log the exception being handled, with its traceback. A log that can't be written is all there is to lose."""
    try:
        logs = common.make_private_directory(state / "logs")
        with common.open_private_append(logs / "worker.log") as log:
            log.write(f"{datetime.now(timezone.utc).isoformat()}\n{traceback.format_exc()}\n")
    except OSError:
        pass
