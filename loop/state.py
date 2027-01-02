"""The loop's state: state.json (the numbered items), status.json (what a session may show) and the state lock.

Every writer of config.toml, state.json or status.json takes the state lock with `transaction`, loads, changes and
saves in that one hold; nothing keeps a copy of the document across a hold. The lock is held only for local work:
file reads and writes and local git reads. Never take it around a network call, a model run or the privacy checks.
Lock order is the run lock (worker.lock), then this one. The lock isn't reentrant: asking for it again in the same
process raises StateLockError at once, instead of waiting for itself.

status.json holds only ids, codes, hex shas, numbers, times, paths and repo keys, never text a review, a
transcript, GitHub or a marketplace wrote.
"""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import time

from loop import common, config as loop_config, transcripts
from loop.transcripts import read_regular_file

SCHEMA = 1
NEWER_MESSAGE = "the loop was updated by a newer plugin version; run improve from a session started after the update"
NOT_CONFIGURED = "improvement loop not configured; run install.py (see the guide)"
LISTED_STATES = ("open", "waiting", "blocked", "merged")
CHECKED_STATES = ("waiting", "blocked")
FIX_STATES = ("merged", "done")
BLOCKING_STATUSES = ("privacy", "ci-config", "too-large")
# The reasons of a `done` item whose fix reached its origin, as a merge or as a branch.
PUBLISHED_REASONS = ("shipped", "pushed", "applied")
# The first version of the merge rules whose stored results name kinds and places, in short text (K21).
FIRST_SHORT_RULES = 4
FINISHED_DAYS = 7
FAILED_RUN_SECONDS = 24 * 3600
MAX_REPLY_CHARACTERS = 2000
# What an item of a repo that isn't configured says to run. No item keeps its checkout's path.
ADD_REPO = "improve repos add <path>"
SAFE_NAME = re.compile(r"[A-Za-z0-9._-]{1,100}")
SAFE_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
SAFE_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
PULL_REQUEST_URL = re.compile(r"https://github\.com/[A-Za-z0-9._-]{1,100}/[A-Za-z0-9._-]{1,100}/pull/[0-9]{1,12}")
# C0 controls except tab and newline, DEL, C1 controls, every bidirectional control, every other character Unicode calls
# default-ignorable (R1-71), which a terminal shows as nothing and which can carry hidden text, and lone surrogates,
# which a terminal's encoding can't write. The default-ignorable ones are the soft hyphen, the combining grapheme
# joiner, the Hangul and Khmer fillers, the Mongolian selectors, the zero-width and directional formatting characters,
# the variation selectors, the byte order mark, the reserved specials, a few format controls of Duployan and music, and
# the tag characters with the supplementary variation selectors.
UNSAFE_CHARACTERS = re.compile(
    "[\\x00-\\x08\\x0b-\\x1f\\x7f-\\x9f\\u00ad\\u034f\\u061c\\u115f\\u1160\\u17b4\\u17b5\\u180b-\\u180f"
    "\\u200b-\\u200f\\u202a-\\u202e\\u2060-\\u206f\\u3164\\ufe00-\\ufe0f\\ufeff\\uffa0\\ufff0-\\ufff8"
    "\\ud800-\\udfff\\U0001bca0-\\U0001bca3\\U0001d173-\\U0001d17a\\U000e0000-\\U000e0fff]")
WHITESPACE_RUNS = re.compile("[\\n\\t]+")
HELD = set()
ITEM_TYPES = {
    "state": str, "reason": (str, type(None)), "repo": (str, type(None)), "count": int, "sessions": list,
    "replies": list,
    "change": (dict, type(None)), "pr": (dict, type(None)), "delivery": (dict, type(None)),
    "question": (dict, type(None)),
}

REASON_TEXTS = {
    "ready-to-ship": "ready to ship",
    "pull-request-open": "pull request open",
    "privacy": "contains private text",
    "ci-config": "changes CI or git configuration",
    "too-large": "too large to check",
    "marketplace-not-updated": "merged; marketplace not updated",
    "shipped": "merged",
    "pushed": "pushed to origin; merge it there",
    "gone": "removed outside the loop",
}
# No command sets this any more; an item an earlier version applied keeps it.
RETIRED_REASON_TEXTS = {"applied": "applied to the folder"}


class NewerStateError(Exception):
    """state.json was written by a newer plugin version, so nothing here may read or write it."""


class StateFileError(Exception):
    """state.json can't be used as it is; the message names the file and what to do. The file is never overwritten."""


class StateLockError(RuntimeError):
    """The state lock was asked for by a process that already holds it: a bug, not a wait."""


# Printing


def sanitize(text: object, multiline: bool = False) -> str:
    """Remove C0 and C1 controls, bidirectional controls, characters that show nothing and lone surrogates from text
    meant for a terminal.

    A multiline body keeps newlines and tabs; anything else becomes one line, each run of newlines and tabs one space.
    """
    cleaned = UNSAFE_CHARACTERS.sub("", str(text))
    return cleaned if multiline else WHITESPACE_RUNS.sub(" ", cleaned)


def shown_text(value: object, multiline: bool = True) -> str:
    """Return a text as `sanitize` prints it, or "" when the value isn't text. A text a user approves is kept, and
    judged for being there (after `strip`), in this form, so a run is given no more than `show` prints (K38). Not for
    names that must stay as they are, like a branch."""
    return sanitize(value, multiline) if isinstance(value, str) else ""


def visible(text: object) -> str:
    """Return a multiline text with each character `sanitize` would remove written as a form a terminal shows: a
    control as caret notation (a carriage return as ^M, escape as ^[, delete as ^?) and any other as <U+XXXX>. A diff
    keeps its meaning this way: `# note<CR>print()` can't pass for one comment (R1-52)."""
    return UNSAFE_CHARACTERS.sub(visible_form, str(text))


def visible_form(match: re.Match) -> str:
    code = ord(match.group())
    if code < 0x20:
        return "^" + chr(code ^ 0x40)
    return "^?" if code == 0x7F else f"<U+{code:04X}>"


def local_time(stamp: object) -> str:
    """Return an ISO time as `YYYY-MM-DD HH:MM` in the local time zone, or "unknown time" when it isn't one."""
    try:
        moment = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return "unknown time"
    moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


# Items


def now_text() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def today_text() -> str:
    """Return today's UTC date, which is how `last_seen` and the `expired` entries are dated (K18)."""
    return datetime.now(timezone.utc).date().isoformat()


def days_since(stamp: object) -> int | None:
    """Return how many UTC dates before today a date or time was, or None when it isn't one."""
    moment = moment_of(stamp)
    try:
        then = moment.astimezone(timezone.utc).date() if moment is not None else None
    except (OverflowError, ValueError):
        return None
    return None if then is None else (datetime.now(timezone.utc).date() - then).days


def label(item: dict) -> str:
    """Return `finding` or `fix` for an item: a `fix` is a change that waits to ship or has merged."""
    state = item.get("state")
    if not item.get("change"):
        return "finding"
    return "fix" if state == "waiting" or state in FIX_STATES else "finding"


def is_listed(item: dict) -> bool:
    return item.get("state") in LISTED_STATES


def reason_text(item: dict) -> str | None:
    """Return the fixed text of an item's reason code, or None when it has no known one."""
    reason = item.get("reason")
    return REASON_TEXTS.get(reason) or RETIRED_REASON_TEXTS.get(reason)


def state_text(item: dict) -> str:
    """Return `<state>: <reason text>`, or only the state when the item has no reason."""
    text = reason_text(item)
    return f"{item.get('state')}: {text}" if text else str(item.get("state"))


def all_items(document: dict) -> list[dict]:
    """Return every item of a document in id order."""
    items = [item for item in document["items"].values() if isinstance(item, dict) and is_integer(item.get("id"))]
    return sorted(items, key=lambda item: item["id"])


def configured_keys(settings: dict) -> set[str]:
    return {repo.key for repo in loop_config.repos(settings)}


def repo_configured(item: dict, keys: set[str]) -> bool:
    """Tell whether an item's repo is one of `keys`, the configured ones. An item with no repo waits for none."""
    return not item.get("repo") or item["repo"] in keys


def repo_item_names(document: dict, key: str) -> list[str]:
    """Return the names, in the document's `items`, of every item of a repo, whatever its state (K5)."""
    return [name for name, item in document["items"].items() if isinstance(item, dict) and item.get("repo") == key]


def is_integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def item_numbered(document: dict, number: int) -> dict | None:
    item = document["items"].get(str(number))
    return item if isinstance(item, dict) else None


def new_item(document: dict, **fields) -> dict:
    """Add an item with the next id to the document, set the given fields, and return it."""
    number = document["next_id"]
    document["next_id"] = number + 1
    now = now_text()
    item = {
        "id": number, "state": "open", "reason": None, "detail": None,
        "repo": None, "source": None, "files": [], "count": 1, "summary": "", "sessions": [], "brief": None,
        "change": None, "pr": None, "delivery": None, "last_fix": None, "replies": [], "created": now, "updated": now,
        "question": None,  # Nothing asks one, but 0.21.0 and earlier refuse a state.json whose item lacks the key.
        **fields,
    }
    document["items"][str(number)] = item
    return item


def new_change(branch: str, head: str, head_date: str | None, tests: object = None, evals: list[str] | None = None,
               no_failing_test: str | None = None) -> dict:
    return {"branch": branch, "head": head, "head_date": head_date, "check": None, "tests": tests, "evals": evals,
            "no_failing_test": no_failing_test}


def set_state(item: dict, state: str, reason: str | None, detail: str | None = None) -> None:
    """Change an item's state. The step that makes an item `done` with a reason of PUBLISHED_REASONS also dates its fix
    in `shipped_at`, in the caller's hold of the state lock (W1); an item that was `done` already keeps its date."""
    if state == "done" and reason in PUBLISHED_REASONS and item.get("state") != "done":
        item["shipped_at"] = now_text()
    item.update(state=state, reason=reason, detail=detail)


def is_shipped(item: dict) -> bool:
    """Tell whether an item is a shipped item (W1): `done` with a `shipped_at` that is a time. A `gone` item isn't."""
    return item.get("state") == "done" and transcripts.parse_time(item.get("shipped_at")) is not None


def finish(item: dict, before: str) -> None:
    """Stamp `updated` when the item no longer matches the JSON it had before a change."""
    if json.dumps(item, sort_keys=True) != before:
        item["updated"] = now_text()


def snapshot(item: dict) -> str:
    return json.dumps(item, sort_keys=True)


def owns(item: dict, sha: str | None) -> bool:
    """Tell whether an item still holds its branch's ref: any unfinished item does. A `done` item does only when it
    shipped or pushed its branch and the ref is still at the commit it published (R1-31); a ref that comes back after
    `gone` is new."""
    if item.get("state") != "done":
        return True
    return item.get("reason") in PUBLISHED_REASONS and sha is not None and item["change"].get("head") == sha


def holders_of(document: dict, repo_key: str, branch: str, sha: str | None = None) -> list[dict]:
    """Return the items that hold a repo's branch, in id order."""
    return [item for item in all_items(document)
            if item.get("repo") == repo_key and isinstance(item.get("change"), dict)
            and item["change"].get("branch") == branch and owns(item, sha)]


def owner_of(document: dict, repo_key: str, branch: str, sha: str | None = None) -> dict | None:
    """Return the item that holds a repo's branch: an unfinished one before a dismissed one, the newest of those."""
    held = holders_of(document, repo_key, branch, sha)
    return min(held, key=lambda item: (item.get("state") == "dismissed", -item["id"]), default=None)


def unsettled(item: dict) -> str | None:
    """Return why an item is unsettled, or None: its pull request is open, or it merged and the marketplace pin failed.
    `improve ship` settles such an item; nothing else moves or deletes it."""
    pull_request, delivery = item.get("pr"), item.get("delivery")
    if isinstance(pull_request, dict) and pull_request.get("state") == "OPEN":
        return "it has an open pull request"
    if isinstance(delivery, dict) and delivery.get("pinned") is False:
        return "the marketplace isn't updated for its merge yet"
    return None


def ready_fix(item: dict) -> bool:
    """Tell whether an item has a fix that may be ready: `waiting` or `blocked`, with a change, and not unsettled."""
    return item.get("state") in CHECKED_STATES and isinstance(item.get("change"), dict) and not unsettled(item)


def ready_names(document: dict, repo_key: str) -> set[str]:
    """Return the branch names of the repo's items whose fix may be ready: `waiting` or `blocked`, and not unsettled."""
    return {item["change"].get("branch") for item in all_items(document)
            if item.get("repo") == repo_key and ready_fix(item)}


def apply_check(item: dict, check: dict) -> None:
    """Store a check result on its item and let it decide the item's reason, as the design's R1-4 says.

    A check always sets what `protected` reports. It blocks an item, or makes a `waiting` or `blocked`
    one `ready to ship`. An unsettled item is never moved: its fix has left the machine.
    """
    before = snapshot(item)
    item["change"]["check"] = dict(check)
    if item["state"] in CHECKED_STATES and not unsettled(item):
        place(item, check)
    finish(item, before)


def place(item: dict, check: dict) -> None:
    status = check["status"]
    if status in BLOCKING_STATUSES:
        set_state(item, "blocked", status, check["detail"])
    else:
        set_state(item, "waiting", "ready-to-ship")


def current_check(item: dict) -> dict | None:
    """Return an item's stored check when it was made at the change's current head under the current merge rules, else
    None."""
    change = item.get("change")
    check = change.get("check") if isinstance(change, dict) else None
    if not isinstance(check, dict) or check.get("sha") != change.get("head"):
        return None
    return check if check.get("rules") == common.CHECK_RULES else None


def check_is_due(item: dict) -> bool:
    return item.get("state") in CHECKED_STATES and isinstance(item.get("change"), dict) and current_check(item) is None


def dismiss(item: dict, reason: str | None) -> None:
    """Move an item to `dismissed`, keeping its change (R1-1), and keep the reason as a reply.

    A `gone` item's change is cleared: nothing is left of it, and its branch name must not hold back a new item that
    has the same one (R1-53)."""
    before = snapshot(item)
    if item.get("state") == "done" and item.get("reason") == "gone":
        item["change"] = None
    set_state(item, "dismissed", None)
    if reason:
        add_reply(item, "dismiss", reason)
    finish(item, before)


def add_reply(item: dict, via: str, text: str) -> None:
    """Keep what the user typed with a command among the item's replies, cut at MAX_REPLY_CHARACTERS."""
    item["replies"].append({"at": now_text(), "via": via, "text": text[:MAX_REPLY_CHARACTERS]})


def pr_number(url: object) -> int | None:
    match = re.search(r"/pull/(\d+)/?\Z", url) if isinstance(url, str) else None
    return int(match.group(1)) if match else None


def record_outcome(item: dict, state: str | None = None, reason: str | None = None, pr_state: str | None = None,
                   url: str | None = None, delivery: dict | None = None) -> None:
    """Record how a ship step ended on the item that holds the branch.

    A dismissed item stays dismissed whatever ship records; only what happened to its pull request and its merge is
    noted. An item that becomes `open` again loses its change.
    """
    before = snapshot(item)
    if pr_state or url:
        item["pr"] = pull_request_record(item.get("pr"), pr_state, url)
    if delivery is not None:
        item["delivery"] = {**(item.get("delivery") or {}), **delivery}
    if state is not None and item["state"] != "dismissed":
        if state == "open" and item["state"] != "open":
            item["last_seen"] = today_text()  # The problem is unfixed again, so the findings window starts over (K18).
            item["change"] = None
        set_state(item, state, reason)
    finish(item, before)


def move_head(change: dict, head: str) -> None:
    """Point a change at another commit. Its test result described the old one, so it goes (R1-46); the stored check
    stays, and is ignored until it is made again at this head."""
    if change.get("head") != head:
        change["head"] = head
        change["tests"] = None


def pull_request_record(earlier: object, pr_state: str | None, url: str | None) -> dict:
    record = dict(earlier) if isinstance(earlier, dict) else {"number": None, "url": None, "state": "OPEN"}
    if url:
        record.update(url=url, number=pr_number(url))
    if pr_state:
        record["state"] = pr_state
    return record


# The files


def new_document() -> dict:
    return {"schema": SCHEMA, "next_id": 1, "items": {}}


def read_document(state: Path) -> dict | None:
    """Return state.json's document, None when the file doesn't exist.

    Raise NewerStateError for a higher schema and StateFileError for a file that isn't a document this version can
    use. Nothing is written or changed.
    """
    path = state / "state.json"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as error:
        raise StateFileError(f"{path} is not UTF-8 text ({error}); move it away to rebuild the list") from error
    try:
        document = json.loads(text)
    except common.JSON_ERRORS as error:
        raise StateFileError(f"{path} does not parse as JSON ({error}); move it away to rebuild the list") from error
    return checked_document(path, document)


def checked_document(path: Path, document: object) -> dict:
    """Return a stored document with its defaults filled in, or raise for one this version can't use.

    An item of the wrong shape refuses the whole file, as an unparseable one does (R1-37). A `next_id` that isn't above
    every item's id is raised, so an item is never overwritten.
    """
    unusable = StateFileError(f"{path} is not in a format this version reads; move it away to rebuild the list")
    if not isinstance(document, dict) or not is_integer(document.get("schema")):
        raise unusable
    if document["schema"] > SCHEMA:
        raise NewerStateError(NEWER_MESSAGE)
    if document["schema"] < 1 or not isinstance(document.get("items"), dict) or not is_integer(document.get("next_id")):
        raise unusable
    if not all(has_item_shape(key, item) for key, item in document["items"].items()):
        raise unusable
    next_id = max([document["next_id"], *(item["id"] + 1 for item in document["items"].values())])
    return {**new_document(), **document, "next_id": next_id}


def has_item_shape(key: str, item: object) -> bool:
    """Tell whether a stored item has the fields the code reads, with the types it reads them as."""
    if not isinstance(item, dict) or not is_integer(item.get("id")) or str(item["id"]) != key:
        return False
    typed = all(name in item and isinstance(item[name], types) for name, types in ITEM_TYPES.items())
    return typed and is_integer(item["count"]) and change_has_shape(item["change"])


def change_has_shape(change: object) -> bool:
    if change is None:
        return True
    target = change.get("target")
    if target is not None and not (isinstance(target, dict) and isinstance(target.get("branch"), str)
                                   and SAFE_SHA.fullmatch(str(target.get("base")))):
        return False
    return isinstance(change.get("branch"), str) and isinstance(change.get("head"), str)


def target_of(item: dict) -> dict | None:
    """Return `{"branch", "base"}` of the branch the item's fix targets, or None when that is the default branch.
    `base` is the commit of that branch the fix was last put on, and `<base>..<head>` are the fix's own commits."""
    change = item.get("change")
    return change.get("target") if isinstance(change, dict) else None


def set_target(change: dict, target: dict | None) -> None:
    """Store a change's target, or remove it for the default branch. A check made from another base is dropped."""
    if target == change.get("target"):
        return
    change["check"] = None
    if target is None:
        del change["target"]
    else:
        change["target"] = target


class Loaded:
    """What a transaction holds: the settings, the document, and what a reconciliation learned about the repos."""

    def __init__(self, state: Path, settings: dict, document: dict, original: dict | None):
        self.state = state
        self.settings = settings
        self.document = document
        self.original = original
        self.unreadable: list[str] = []
        self.dismissed_refs: list = []
        self.status: dict | None = None
        self.defer_status = False
        self.defer_save = False

    @property
    def fresh(self) -> bool:
        return self.original is None


@contextmanager
def state_lock(state: Path):
    """Hold the state lock for the body. Raise StateLockError when this process already holds it."""
    name = os.path.realpath(state)
    if name in HELD:
        raise StateLockError("the state lock is already held by this process")
    handle = common.open_private_append(state / "state.lock")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        HELD.add(name)
        try:
            yield
        finally:
            HELD.discard(name)
    finally:
        handle.close()


@contextmanager
def transaction(state: Path):
    """Hold the state lock, load state, yield it, and save what the body changed in the same hold.

    Loading reads state.json, then config.toml, and adds what 0.2.81's configuration lacks (`installed_at`, a [repo]
    table for each repo). A newer schema, a file that doesn't parse, or a value the config writer can't keep stops it
    before anything is written. Nothing is saved when the body raises.
    """
    if not (state / "config.toml").is_file():
        raise loop_config.ConfigError(NOT_CONFIGURED)
    with state_lock(state):
        loaded = load(state)
        yield loaded
        save(loaded)


def load(state: Path) -> Loaded:
    document = read_document(state)
    settings = loop_config.load(state)
    if settings is None:
        raise loop_config.ConfigError(NOT_CONFIGURED)
    migrated = loop_config.with_defaults(settings)
    if migrated != settings:
        common.write_atomically(state / "config.toml", loop_config.dump(migrated))
    original = json.loads(json.dumps(document)) if document is not None else None
    if document is not None:
        drop_old_details(document)
    return Loaded(state, migrated, document if document is not None else new_document(), original)


def drop_old_details(document: dict) -> None:
    """Set `detail` to None in each stored check whose `rules` isn't an integer of FIRST_SHORT_RULES or more, and in its
    item: a result names its matches by kind and place, and a result under earlier rules is checked again (K21).

    A fix of a folder without git, which no command applies any more, makes its item an open finding again. An item in
    a removed state returns to `waiting` when it has a change, else to `open`, so that it is listed. A `waiting` item
    with a removed reason is `pull request open` or `ready to ship`, even where no check can run or move it."""
    for item in all_items(document):
        if item.get("state") in ("revising", "approved", "shipping"):
            if item.get("change"):
                set_state(item, "waiting", "ready-to-ship")
            else:
                set_state(item, "open", None)
        if item.get("state") in CHECKED_STATES and item.get("reason") in ("ready-to-apply", "unsafe-file"):
            set_state(item, "open", None)
            item.update(change=None, last_seen=today_text())
            item.pop("approval", None)  # Earlier versions stored one.
        if item.get("state") == "waiting" and item.get("change") and item.get("reason") not in REASON_TEXTS:
            pull_request_open = (item.get("pr") or {}).get("state") == "OPEN"
            set_state(item, "waiting", "pull-request-open" if pull_request_open else "ready-to-ship")
        check = item["change"].get("check") if isinstance(item.get("change"), dict) else None
        if isinstance(check, dict) and not (is_integer(check.get("rules")) and check["rules"] >= FIRST_SHORT_RULES):
            check["detail"] = item["detail"] = None


def save(loaded: Loaded) -> None:
    """Write state.json when it changed, and status.json when what it says changed."""
    if loaded.document != loaded.original and not loaded.defer_save:
        common.write_atomically(loaded.state / "state.json", json.dumps(loaded.document, indent=2) + "\n")
    if not loaded.defer_status and not loaded.defer_save:
        loaded.status = write_status(loaded)


# status.json


def write_status(loaded: Loaded) -> dict:
    """Write status.json when its content, apart from `generation`, differs from what is there. Return the document."""
    current = status_document(loaded)
    path = loaded.state / "status.json"
    previous = read_status(path)
    if previous is not None and without_generation(previous) == without_generation(current):
        return previous
    generation = previous["generation"] + 1 if previous is not None else 1
    document = {"schema": 1, "generation": generation, **without_generation(current)}
    common.write_atomically(path, json.dumps(document, indent=2) + "\n")
    return document


def read_status(path: Path) -> dict | None:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, *common.JSON_ERRORS):
        return None
    usable = isinstance(document, dict) and document.get("schema") == 1 and is_integer(document.get("generation"))
    return document if usable else None


def without_generation(document: dict) -> dict:
    return {name: value for name, value in document.items() if name != "generation"}


def is_start(start: object) -> bool:
    """Tell whether a parsed line is a start: a review's, which names its session, or a fix run's (K39), which names its
    item and has `kind` `fix`. Each has the times of the run and when it began."""
    if not isinstance(start, dict) or not all(isinstance(start.get(name), str) for name in ("run_started", "at")):
        return False
    if is_fix_start(start):
        return is_integer(start.get("item"))
    return isinstance(start.get("session"), str)


def is_fix_start(start: dict) -> bool:
    return start.get("kind") == "fix"


def read_starts(state: Path) -> list[dict]:
    """Return the lines of starts.jsonl that parse as a start, in file order (R3-7): a review's, and a fix run's, which
    counts toward the day's starts and which no reader of a session's starts takes. A line cut short by a power loss,
    an empty line and a file that isn't a regular one give none."""
    content = read_regular_file(state / "starts.jsonl")
    lines = content.decode("utf-8", "replace").split("\n") if content else []
    return [start for start in map(parse_line, lines) if is_start(start)]


def failed_start_times(notes: list[dict], starts: list[dict], lock_started: str | None) -> list[tuple[str, float]]:
    """Return the session and time of each review's start that is a failed try (R3-7): no note matches it by session
    and `run_started`, and the run that holds the run lock may not have made it, which one at or after `lock_started`
    could have. A start whose time isn't a time is left out, and so is a fix run's, which never names a session: its
    failure shows on its item (K40). 6.5's rule 1 and `failed_runs` both count these."""
    noted = {(note.get("session"), transcripts.parse_time(note.get("run_started"))) for note in notes}
    locked = transcripts.parse_time(lock_started)
    tries = []
    for start in starts:
        if is_fix_start(start):
            continue
        at = transcripts.parse_time(start.get("at"))
        began = transcripts.parse_time(start.get("run_started"))
        matched = began is not None and (start.get("session"), began) in noted
        if at is not None and not matched and (locked is None or at < locked):
            tries.append((start.get("session"), at))
    return tries


def failed_runs(notes: list[dict], starts: list[dict], now: float, lock_started: str | None) -> int:
    """Count what failed in the 24 hours before `now`, a later time included (6.3): the notes that are `failed` or
    have `unapplied`, and the failed tries among the starts (R3-7)."""
    def recent(moment: float | None) -> bool:
        return moment is not None and now - moment <= FAILED_RUN_SECONDS

    count = sum(1 for note in notes if recent(transcripts.parse_time(note.get("at")))
                and (note.get("verdict") == "failed" or "unapplied" in note))
    return count + sum(1 for _, at in failed_start_times(notes, starts, lock_started) if recent(at))


def moment_of(text: object) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def status_document(loaded: Loaded) -> dict:
    state, document = loaded.state, loaded.document
    messages = ["repo-unreadable"] if loaded.unreadable else []
    keys = configured_keys(loaded.settings)
    return {
        "schema": 1, "generation": 0, "paused": common.is_paused(state), "running": running_status(state),
        "items": [{**status_item(item), "repo_configured": repo_configured(item, keys)}
                  for item in all_items(document) if is_listed(item)],
        "upgrades": [{"plugin": plugin, **record} for plugin, record in sorted(document.get("upgrades", {}).items())],
        "finished": finished_sessions(state, document), "warnings": warnings_of(state, document, messages),
        "expired": expired_total(document, loop_config.findings_days(loaded.settings)[0]),
    }


def live_expired(document: dict, days: int) -> list[dict]:
    """Return the entries of `expired` that are still inside the findings window: well formed, and no more than `days`
    dates before today (K18)."""
    entries = document.get("expired")
    live = []
    for entry in entries if isinstance(entries, list) else []:
        age = days_since(entry.get("date")) if isinstance(entry, dict) else None
        if age is not None and age <= days and is_integer(entry.get("count")) and entry["count"] > 0:
            live.append(entry)
    return live


def expired_total(document: dict, days: int) -> int:
    """Return how many findings expired inside the window: only entries still inside it count."""
    return sum(entry["count"] for entry in live_expired(document, days))


def warnings_of(state: Path, document: dict, messages: list[str]) -> dict:
    """Return status.json's warnings: what the last run left in `last_run` (R3-25), and the failed runs."""
    last = document.get("last_run") if isinstance(document.get("last_run"), dict) else {}
    holder = common.running_holder(state)
    failed = failed_runs(common_notes(state), read_starts(state), time.time(), holder["started_at"] if holder else None)
    reason = last.get("reason")
    return {"unreadable_sessions": count_of(last.get("unreadable")), "failed_runs": failed,
            "skipped_repos": common.skipped_count(state), "sessions_not_read": count_of(last.get("not_read")),
            "waiting_sessions": count_of(last.get("waiting")),
            "waiting_reason": reason if isinstance(reason, str) else None, "messages": messages}


def count_of(value: object) -> int:
    return value if is_integer(value) and value > 0 else 0


def running_status(state: Path) -> dict | None:
    holder = common.running_holder(state)
    if holder is None:
        return None
    return {"what": holder["what"], "started_at": holder["started_at"], "started_by": holder["started_by"],
            "repo": None}


def safe_name(value: object) -> str | None:
    return value if isinstance(value, str) and SAFE_NAME.fullmatch(value) else None


def first_session(item: dict) -> dict:
    sessions = item.get("sessions")
    first = sessions[0] if isinstance(sessions, list) and sessions else None
    return first if isinstance(first, dict) else {}


def project_and_date(item: dict, safe: bool = True) -> tuple[str | None, str | None]:
    """Return the first session's project and date, or the repo key and the head commit's date for an item with no
    session. With `safe`, a project that isn't a plain name is replaced by the repo key, for status.json."""
    session = first_session(item)
    project = session.get("project")
    if safe or not isinstance(project, str):
        project = safe_name(project) or safe_name(item.get("repo"))
    change = item.get("change") if isinstance(item.get("change"), dict) else {}
    date = session.get("date") if session else change.get("head_date")
    return project, date if isinstance(date, str) and SAFE_DATE.fullmatch(date) else None


def status_item(item: dict) -> dict:
    change = item.get("change") if isinstance(item.get("change"), dict) else {}
    check = current_check(item)
    project, date = project_and_date(item)
    sessions = item.get("sessions") if isinstance(item.get("sessions"), list) else []
    return {
        "id": item["id"], "label": label(item), "state": item["state"],
        "reason": item["reason"] if item.get("reason") in {*REASON_TEXTS, *RETIRED_REASON_TEXTS} else None, "repo": safe_name(item.get("repo")),
        "head": change.get("head") if SAFE_SHA.fullmatch(str(change.get("head"))) else None,
        "protected": protected_flag(check),
        "sessions": [entry["id"] for entry in sessions if isinstance(entry, dict) and common.is_safe_session_id(
            entry.get("id"))], "project": project, "date": date, "pr": status_pull_request(item.get("pr")),
    }


def protected_flag(check: dict | None) -> bool | None:
    """A `ready` check's detail is why the change is to a protected path (checks.protected_reason)."""
    return bool(check.get("detail")) if check and check.get("status") == "ready" else None


def status_pull_request(pr: object) -> dict | None:
    if not isinstance(pr, dict) or not is_integer(pr.get("number")):
        return None
    record = {"number": pr["number"]}
    url = pr.get("url")
    # Only GitHub's own address form: ship opens pull requests on github.com alone, and the pane links to this.
    if isinstance(url, str) and PULL_REQUEST_URL.fullmatch(url) and url.endswith(f"/pull/{pr['number']}"):
        record["url"] = url
    return record


def finished_sessions(state: Path, document: dict) -> list[dict]:
    """Return each session whose last note in the past seven days isn't `failed`, with the items it touched."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=FINISHED_DAYS)
    last = {}
    for note in common_notes(state):
        stamp = note_time(note)
        recorded = last.get(note["session"])
        if stamp is not None and stamp >= cutoff and note.get("verdict") != "failed" and (
                recorded is None or stamp >= recorded[0]):
            last[note["session"]] = (stamp, note["at"])
    touched = items_by_session(document)
    ordered = sorted(last.items(), key=lambda entry: (entry[1][0], entry[0]))
    return [{"session": session, "items": touched.get(session, []), "at": at} for session, (_stamp, at) in ordered]


def common_notes(state: Path) -> list[dict]:
    """Return the notes of notes.jsonl that name a session safe to show, in file order."""
    try:
        text = common.read_note_file(state / "notes.jsonl")
    except OSError:
        return []
    # Only a newline ends a line: JSON allows U+2028, U+0085 and the like inside a string.
    notes = [parse_line(line) for line in text.split("\n")]
    return [note for note in notes if isinstance(note, dict) and common.is_safe_session_id(note.get("session"))]


def parse_line(line: str) -> object:
    try:
        return json.loads(line)
    except common.JSON_ERRORS:
        return None


def note_time(note: dict) -> datetime | None:
    return moment_of(note.get("at"))


def items_by_session(document: dict) -> dict[str, list[int]]:
    touched = {}
    for item in all_items(document):
        sessions = item.get("sessions") if isinstance(item.get("sessions"), list) else []
        for entry in sessions:
            touched.setdefault(entry.get("id") if isinstance(entry, dict) else None, []).append(item["id"])
    return touched
