"""The reading and dismissing commands: `improve`, `improve show`, `improve dismiss`, `improve report` and
`improve review --dry-run`, the commands that list, add and remove repos (`improve repos`, `improve repos add` and
`improve repos remove`) and the command that deletes items for good (`improve clear`).

Each one loads state through `loop.reconcile` or `loop.state`, which take the state lock only for local work. The
commands raise the loading errors (a newer schema, a file that doesn't parse, a value the config can't keep) for
`improve.main` to turn into an exit code.
"""

from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import NamedTuple

from loop import (
    checks, cleanup, common, config as loop_config, costs, folders, install, listing, reconcile, refs, runner,
    selection, state as loop_state, suggestions, timer,
)

NO_ITEM = "improve: no item {number}"
NO_SUGGESTION = "improve: no suggestion {number}.{suggestion}"
EXIT_USAGE = 2
EXIT_LOCK_HELD = 3
REPOS_NO_TERMINAL = "repos add and repos remove ask you to confirm; run them in a terminal"
CLEAR_NO_TERMINAL = "clearing asks you to confirm; run it in a terminal"
CLEAR_PUBLISHED_UNREADABLE = "published.json can't be read; nothing was cleared"
CLEAR_CHANGED = "the items changed; nothing was cleared"
PAUSED_TEXT = "Paused: automatic reviews stop on this computer until improve resume. A review that is running finishes."
RESUMED_TEXT = "Resumed: the next timer run reviews again."
RESUMED_WITHOUT_TIMER = "Resumed. No timer is installed: run improve timer on, or review by hand with improve review."
RESUMED_ON_MACOS = "Resumed. Automatic reviews aren't available on macOS yet; review by hand with improve review."


def sweep_if_dismissed(state: Path) -> None:
    """Delete the refs of dismissed items when the run lock is free. The lock is taken only when a dismissed item still
    has a ref, so a plain listing or a dismissal with nothing to sweep never waits for a review (R1-17, R1-33)."""
    reconcile.sweep_if_free(state, "user")


def status_of(loaded: loop_state.Loaded) -> dict:
    return loaded.status if loaded.status is not None else loop_state.status_document(loaded)


def warn_if_published_unreadable(loaded: loop_state.Loaded) -> None:
    """Name published.json on stderr when it doesn't parse: nothing was reconciled, so the list may lack a prepared
    fix, and a first load shows "No items." (R1-39)."""
    if loaded.published_unreadable:
        print(loop_state.sanitize(f"improve: {loaded.state / 'published.json'} does not parse, so the list may be "
                                  "missing fixes; fix or move it away"), file=sys.stderr)


def list_items(state: Path, as_json: bool) -> int:
    loaded = reconcile.refresh(state)
    warn_if_published_unreadable(loaded)
    if loaded.dismissed_refs:
        sweep_if_dismissed(state)
    status = status_of(loaded)
    print(json.dumps(status, indent=2) if as_json else listing.listing(loaded, status), end="\n" if as_json else "")
    return 0


def show_item(state: Path, number: int, as_json: bool, detail: bool = False) -> int:
    loaded = reconcile.refresh(state)
    warn_if_published_unreadable(loaded)
    item = loop_state.item_numbered(loaded.document, number)
    if item is None:
        print(NO_ITEM.format(number=number), file=sys.stderr)
        return EXIT_USAGE
    if as_json:
        print(json.dumps(item, indent=2))
        return 0
    repos = loop_config.repos(loaded.settings)
    print(listing.show(item, listing.repo_path_of(item, repos), detail, repos, loaded.document), end="")
    return 0


def dismiss_item(state: Path, number: int, reason: str | None) -> int:
    """Move an item to `dismissed`, keep the reason as a reply, and delete its quarantine ref when no run holds the
    lock, as a listing does (R1-33). A run that holds it deletes the ref before it ends."""
    reconcile.refresh(state)  # A dismissal is made on a list whose due checks have run.
    with loop_state.transaction(state) as loaded:
        reconcile.apply(loaded)
        item = loop_state.item_numbered(loaded.document, number)
        if item is None:
            warn_if_published_unreadable(loaded)
            print(NO_ITEM.format(number=number), file=sys.stderr)
            return EXIT_USAGE
        loop_state.dismiss(item, reason)
        pull_request = item.get("pr") if isinstance(item.get("pr"), dict) else {}
    message = f"dismissed #{number}"
    if pull_request.get("state") == "OPEN" and pull_request.get("url"):
        message += f"; its pull request is still open: {pull_request['url']}"
    print(loop_state.sanitize(message))
    if reconcile.has_dismissed_refs(state):
        sweep_if_dismissed(state)
    return 0


def dismiss_suggestion(state: Path, number: int, suggestion: int, reason: str | None) -> int:
    """Mark one suggestion of an item dismissed (K34), keeping the reason on it. It starts no run and leaves the item as
    it is. Return 2 when the item or the suggestion doesn't exist."""
    reconcile.refresh(state)  # As a dismissal of an item is, it is made on a list whose due checks have run.
    with loop_state.transaction(state) as loaded:
        reconcile.apply(loaded)
        item = loop_state.item_numbered(loaded.document, number)
        if item is None:
            warn_if_published_unreadable(loaded)
            print(NO_ITEM.format(number=number), file=sys.stderr)
            return EXIT_USAGE
        entry = suggestions.entry_numbered(item, suggestion)
        if entry is None:
            print(NO_SUGGESTION.format(number=number, suggestion=suggestion), file=sys.stderr)
            return EXIT_USAGE
        before = loop_state.snapshot(item)
        suggestions.dismiss(entry, reason)
        loop_state.finish(item, before)
    print(f"dismissed {number}.{suggestion}")
    return 0


def check_state(state: Path) -> None:
    """Load and reconcile state once, so `improve ship` stops before it runs anything when state can't be used, and
    every branch it ships already has its item."""
    with loop_state.transaction(state) as loaded:
        reconcile.apply(loaded)


def print_text(text: str) -> None:
    """Print text that may hold characters the terminal's encoding can't write, as `?`, so one odd file name can't stop
    the list."""
    encoding = sys.stdout.encoding or "utf-8"
    sys.stdout.write(text.encode(encoding, "replace").decode(encoding))


def report(state: Path) -> int:
    """`improve report` (U6): print what the model runs of the last 90 days cost and how many fixes shipped and came
    back. It reads costs.jsonl and state.json, takes no lock, starts nothing and needs no network."""
    print_text(costs.report(state))
    return 0


def dry_run(state: Path) -> int:
    """List the sessions a review would cover, and why (R2-2), then what automatic reviews do (R3-3). Reads state and
    the transcripts; writes nothing but scan.json, and takes no lock. Refuses, as other commands do, a configuration
    or state this version can't use."""
    settings = require_configured(state)
    loop_state.read_document(state)
    now = time.time()
    found = selection.select(state, settings, now)
    if found.cache_problem:
        print(loop_state.sanitize(f"improve: couldn't save scan.json ({found.cache_problem}); "
                                  "the next run reads the transcripts again"), file=sys.stderr)
    print_text(listing.dry_run(found, runner.preview_line(state, now)))
    return 0


def require_installed(state: Path) -> None:
    """Raise ConfigError when the loop isn't installed, which only a missing config.toml means. A file that doesn't
    parse is another failure, which `improve review --auto` logs and reports itself (R3-5 step 3)."""
    if not (state / "config.toml").is_file():
        raise loop_config.ConfigError(loop_state.NOT_CONFIGURED)


def require_configured(state: Path) -> dict:
    """Return the configuration. Raises ConfigError when the loop isn't installed or its config can't be used."""
    settings = loop_config.load(state)
    if settings is None:
        raise loop_config.ConfigError(loop_state.NOT_CONFIGURED)
    return settings


# pause and resume (R3-24)


def rewrite_status(state: Path) -> None:
    """Write status.json again, so its `paused` follows the file. When that fails, the pause or resume has still
    happened: say so on stderr."""
    try:
        with loop_state.transaction(state) as loaded:
            reconcile.apply(loaded)
    except (loop_state.NewerStateError, loop_state.StateFileError, loop_config.ConfigError, OSError) as error:
        print(loop_state.sanitize(f"improve: couldn't update status.json: {error}"), file=sys.stderr)


def pause(state: Path) -> int:
    """Pause automatic reviews: write the pause file, unless there is one."""
    require_configured(state)
    path = state / "paused"
    if common.is_paused(state):
        since = common.paused_at(state)
        print(f"Already paused since {loop_state.local_time(since)}." if since else "Already paused.")
        return 0
    stamp = datetime.now(timezone.utc).isoformat()
    try:
        common.write_atomically(path, json.dumps({"at": stamp, "via": "terminal"}))
    except OSError as error:
        print(loop_state.sanitize(f"improve: couldn't pause: {error}"), file=sys.stderr)
        return 1
    rewrite_status(state)
    print(PAUSED_TEXT)
    return 0


def resume_text() -> str:
    if timer.is_on(timer.home_directory()):
        return RESUMED_TEXT
    return RESUMED_ON_MACOS if timer.is_macos() else RESUMED_WITHOUT_TIMER


def resume(state: Path) -> int:
    """Resume automatic reviews: delete the pause file, when there is one."""
    require_configured(state)
    if not common.is_paused(state):
        print("Not paused.")
        return 0
    try:
        (state / "paused").unlink()
    except OSError as error:
        print(loop_state.sanitize(f"improve: couldn't resume: {error}"), file=sys.stderr)
        return 1
    rewrite_status(state)
    print(resume_text())
    return 0


# repos (K3 to K5)


def repo_line(repo: loop_config.Repo) -> str:
    """Return a repo's line for `improve repos`: its name, kind and path, with why when its kind can't be read."""
    word = " folder" if repo.folder else ""
    try:
        return f"{repo.key}  {checks.kind_of_repo(repo)}{word}  {repo.path}"
    except checks.RepoUnreadable as problem:
        return f"{repo.key}  unknown{word}  {repo.path}; can't be read: {problem or 'git gave no reason'}"


def list_repos(state: Path) -> int:
    """Print one line for each configured repo. It changes nothing, so an agent session may run it."""
    repos = loop_config.repos(require_configured(state))
    for repo in repos:
        print(loop_state.sanitize(repo_line(repo)))
    if not repos:
        print("No repos are configured; run improve repos add <path>.")
    return 0


def at_terminal(refusal: str = REPOS_NO_TERMINAL) -> bool:
    """Tell whether a person can answer: input and output are a terminal. Say `refusal` on stderr when they aren't."""
    if sys.stdin.isatty() and sys.stdout.isatty():
        return True
    print(f"improve: {refusal}", file=sys.stderr)
    return False


def confirmed(question: str) -> bool:
    """Ask a yes-or-no question, and tell whether the answer was `y`."""
    print(loop_state.sanitize(f"{question} [y/N] "), end="", flush=True)
    answer = sys.stdin.readline().strip()
    print()
    return answer == "y"


class Addition(NamedTuple):
    """What `repos add` found: why the path can't be added, else its kind and whether it is added as a folder."""

    refusal: str | None
    kind: str | None = None
    folder: bool = False


def add_refusal(path: Path, document: dict) -> Addition:
    """Return why a path can't be added (K1, K2, K35, the identity check, a checkout that can't be read), else its kind
    and whether it is a folder."""
    known = [Path(entry) for entry in loop_config.repo_paths(document)]
    same = next((entry for entry in known if install.same_checkout(entry, path)), None)
    if same is not None:
        return Addition(f"{path} is already configured as {same}")
    taken = [(entry, loop_config.is_folder(document, str(entry))) for entry in known]
    folder, refusal = install.new_target_refusal(path, taken)
    if not refusal and not folder:
        refusal = install.identity_refusal([path])
    if refusal:
        return Addition(refusal)
    try:
        return Addition(None, checks.kind_of_folder(path) if folder else checks.kind_of_checkout(path), folder)
    except checks.RepoUnreadable as problem:
        return Addition(f"{path} can't be read: {problem}")


def add_repo(state: Path, text: str) -> int:
    """`improve repos add <path>`: refuse what K1 and K2 refuse, say what the loop may then do, ask, and add the path to
    config.toml. Once the user says yes, the checks run again in the hold of the state lock, and config.toml is never
    made. Return 0 when the repo is configured, 1 when the user said no, 2 for a refusal."""
    if not at_terminal():
        return EXIT_USAGE
    path = Path(text).resolve()
    found = add_refusal(path, require_configured(state))
    if found.refusal:
        print(loop_state.sanitize(found.refusal), file=sys.stderr)
        return EXIT_USAGE
    kind = found.kind
    article = "an" if kind[:1] in ("a", "e", "i", "o", "u") else "a"
    if found.folder:
        extra = f" {install.GIT_FOLDER_TEXT}" if common.is_checkout(path) else ""
        print(loop_state.sanitize(f"The loop may change {path}, {article} {kind} folder. {install.FOLDER_TEXT}{extra}"))
    else:
        print(loop_state.sanitize(
            f"The loop may change {path}, {article} {kind} repo. Nothing leaves this computer until you run improve "
            "ship. Every fix passes the privacy scan first, so in a work repo most fixes stay here for you to apply "
            "by hand."))
    if not confirmed(f"Add {loop_config.repo_name(path)}?"):
        print("Cancelled; nothing was changed.")
        return 1
    with loop_state.state_lock(state):
        document = loop_config.load(state)
        if document is None:
            raise loop_config.ConfigError(loop_state.NOT_CONFIGURED)
        again = add_refusal(path, document)
        if again.refusal:
            print(loop_state.sanitize(again.refusal), file=sys.stderr)
            return EXIT_USAGE
        common.write_atomically(state / "config.toml", loop_config.dump(loop_config.with_install(
            document, [] if again.folder else [str(path)], None, [str(path)] if again.folder else [])))
    if again.folder:
        try:
            folders.ensure_store(loop_config.Repo(loop_config.repo_name(path), path, True))
        except folders.Unreadable as problem:
            print(loop_state.sanitize(f"improve: the store of {loop_config.repo_name(path)} wasn't made ({problem}); "
                                      "the next review makes it"), file=sys.stderr)
            return 1
    print(loop_state.sanitize(f"added {loop_config.repo_name(path)}"))
    return 0


def counted(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def loop_refs(path: Path, key: str, folder: bool = False) -> tuple[dict[str, str], list[str]] | None:
    """Return the repo's quarantine refs, as {suffix: sha}, and the full names of its staging refs, or None when the
    checkout is gone or its refs can't be listed. A missing default branch doesn't matter here. A folder's refs are in
    its store, and a folder whose store is gone has none."""
    if folder:
        home = loop_config.store_path(path)
        if not os.path.lexists(home):
            return {}, []
        if not (home / "HEAD").is_file():
            return None
    elif not refs.is_own_checkout(path):
        return None
    else:
        home = path
    quarantined = refs.listing(home, common.quarantine_prefix(path))
    staged = refs.listing(home, f"{refs.STAGING}/")
    if quarantined is None or staged is None:
        return None
    # A staging ref is <run id>/<repo key>/<suffix>.
    return quarantined, [f"{refs.STAGING}/{name}" for name in staged if name.split("/")[1:2] == [key]]


def leftover_store_refs(path: Path) -> dict[str, str] | None:
    """Return the quarantine refs of a store that a folder of this name left, for a path that is a git repo now, or
    None when there is no store or it can't be read."""
    home = loop_config.store_path(path)
    if not (home / "HEAD").is_file():
        return None
    return refs.listing(home, common.quarantine_prefix(path))


def refused_deletion(path: Path) -> int:
    print(loop_state.sanitize(f"improve: git refused to delete the loop's refs in {path}; nothing else was deleted and "
                              "the repo stays configured"), file=sys.stderr)
    return 1


class Removal(NamedTuple):
    """What `repos remove` means for one configured repo: its entry in config.toml, its key, the names of its items, and
    its quarantine refs with their commits and its staging refs (None when the checkout can't be read). Two plans are
    equal only when all of that is the same."""

    entry: str
    key: str
    items: tuple[str, ...]
    refs: tuple[dict[str, str], list[str]] | None
    folder: bool = False
    leftover: tuple[tuple[str, str], ...] | None = None  # A git repo's leftover store's quarantine refs.
    shared: bool = False  # Another configured folder has this name: only the path goes.
    unapplied: tuple[int, ...] = ()  # The folder fixes that wait or are blocked, by id.
    partial: tuple[int, ...] = ()  # Those of them that have a backup.

    @property
    def branches(self) -> int | None:
        if self.shared:
            return 0
        extra = len(self.leftover) if self.leftover is not None else 0
        return extra if self.refs is None and self.leftover is not None else (
            None if self.refs is None else len(self.refs[0]) + extra)


def configured_matches(settings: dict, asked: Path) -> list[str]:
    """Return the configured paths `repos remove` could mean: the one that equals the path made absolute without
    following links; if none does, every one that leads to the same place."""
    entries = loop_config.repo_paths(settings)
    exact = [entry for entry in entries if Path(entry) == asked]
    return exact or [entry for entry in entries if Path(entry).resolve() == asked.resolve()]


def plan_removal(state: Path, entry: str) -> Removal | None:
    """Work out, from the configuration and state as they are now, what removing the configured path `entry` deletes.
    Return None when the path is no longer configured. The question and the check after `y` both use it."""
    settings = loop_config.load(state)
    if settings is None or entry not in loop_config.repo_paths(settings):
        return None
    loop_config.dump(loop_config.without_repos(settings, [entry]))  # Refuses a config the loop can't rewrite.
    key = loop_config.repo_key(settings, entry)
    folder = loop_config.is_folder(settings, entry)
    if any(other != entry and loop_config.repo_name(other) == loop_config.repo_name(entry)
           for other in loop_config.repo_paths(settings)):
        return Removal(entry, key, (), ({}, []), folder, shared=True)
    document = loop_state.read_document(state) or {"items": {}}
    names = tuple(loop_state.repo_item_names(document, key))
    leftover = None if folder else leftover_store_refs(Path(entry))
    unapplied, partial = (), ()
    if folder:
        waiting = [item for item in loop_state.all_items(document) if item.get("repo") == key
                   and item.get("state") in ("waiting", "blocked") and isinstance(item.get("change"), dict)]
        unapplied = tuple(item["id"] for item in waiting)
        partial = tuple(item["id"] for item in waiting if item["state"] == "waiting" and (
            (place := folders.backup_path(state, item)) is not None and os.path.lexists(place)))
    return Removal(entry, key, names, loop_refs(Path(entry), key, folder), folder,
                   None if leftover is None else tuple(sorted(leftover.items())), False, unapplied, partial)


def delete_repo_data(state: Path, plan: Removal) -> int:
    """Delete a repo's data in K5's order, holding the run lock: its refs and published.json entries, its items, and
    last its entry in config.toml. Whatever a stop leaves, a second run finishes."""
    path, key = Path(plan.entry), plan.key
    published = common.published_state(state)
    if published is None:
        print(loop_state.sanitize(f"improve: {state / 'published.json'} does not parse; fix or move it away"),
              file=sys.stderr)
        return 1
    found = plan.refs
    home = loop_config.store_path(path) if plan.folder else path
    if found and (found[0] or found[1]) and not plan.shared:
        doomed = [f"delete {common.quarantine_prefix(path)}{suffix}" for suffix in found[0]]
        if not refs.update_refs(home, [*doomed, *(f"delete {name}" for name in found[1])]):
            return refused_deletion(path)
    if not plan.shared:
        kept = {name: entry for name, entry in published.items()
                if not name.startswith(common.published_prefix(path))}
        with loop_state.state_lock(state):
            if kept != published:
                common.write_published(state, kept)
        if os.path.lexists(loop_config.store_path(path)):
            common.remove_tree(loop_config.store_path(path))
        with loop_state.transaction(state) as loaded:
            for name in plan.items:
                loaded.document["items"].pop(name, None)
    with loop_state.state_lock(state):
        document = loop_config.load(state) or {}
        common.write_atomically(state / "config.toml",
                                loop_config.dump(loop_config.without_repos(document, [plan.entry])))
    if plan.branches is None:
        leftover = f"; couldn't delete its branches in {path}"
    else:
        leftover = f" and {counted(plan.branches, 'branch', 'branches')}"
    print(loop_state.sanitize(f"removed {key}; deleted {counted(len(plan.items), 'item', 'items')}{leftover}"))
    return 0


def remove_repo(state: Path, text: str) -> int:
    """`improve repos remove <path>`: ask, then delete the loop's data for a configured repo and take its path out of
    config.toml, while no review or ship runs. The repo itself, its branches and the pull requests are not touched.
    Under the run lock, after `y`, everything is worked out again, and a repo that differs from the question is left
    alone. Return 0 when done, 1 when the user said no or a step failed, 2 for a refusal and 3 while a run holds the
    lock."""
    if not at_terminal():
        return EXIT_USAGE
    asked = Path(os.path.abspath(text))
    matches = configured_matches(require_configured(state), asked)
    if not matches:
        print(loop_state.sanitize(f"improve: {asked} isn't a configured repo; run improve repos to list them"),
              file=sys.stderr)
        return EXIT_USAGE
    if len(matches) > 1:
        named = f"{', '.join(matches[:-1])} and {matches[-1]}"
        print(loop_state.sanitize(f"{asked} is configured as {named}; name one of them"), file=sys.stderr)
        return EXIT_USAGE
    plan = plan_removal(state, matches[0])
    if plan is None:
        print(loop_state.sanitize(f"improve: {asked} isn't a configured repo; run improve repos to list them"),
              file=sys.stderr)
        return EXIT_USAGE
    what = counted(len(plan.items), "item", "items") + (
        f" and {counted(plan.branches, 'branch', 'branches')}" if plan.branches is not None else "")
    if plan.unapplied:
        say_lines([f"{len(plan.unapplied)} fixes for {plan.key} haven't been applied and are deleted with its store; "
                   "save one first with improve show <id> --patch.",
                   *(f"#{number} is only partly applied; finish it with improve apply {number} or restore the folder "
                     f"with improve apply {number} --undo first." for number in plan.partial)])
    if not confirmed(f"Remove {plan.key} and delete the loop's {what} for it?"):
        print("Cancelled; nothing was changed.")
        return 1
    lock = common.acquire_worker_lock_after_cleanup(state, "cleanup", "user")
    if lock is None:
        print(listing.held_text(state), file=sys.stderr)
        return EXIT_LOCK_HELD
    try:
        again = plan_removal(state, plan.entry)
        if again != plan:
            print(loop_state.sanitize(f"{plan.key} changed while this waited; run it again"), file=sys.stderr)
            return 1
        return delete_repo_data(state, again)
    finally:
        common.release_worker_lock(lock)


# clear (K44)

KIND_TEXTS = {"open": ("open finding", "open findings"), "dismissed": ("dismissed item", "dismissed items"),
              "done": ("done item", "done items"), "fix": ("prepared fix", "prepared fixes")}


def clearing_kind(item: dict) -> str:
    """Return what clearing an item deletes, for the question: a prepared fix (a change that isn't `done` or dismissed,
    which cost a model run), a dismissed item, a `done` item or an open finding."""
    if item.get("state") in ("done", "dismissed"):
        return item["state"]
    return "fix" if item.get("change") else "open"


def clearing_lines(items: list[dict], everything: bool) -> list[str]:
    """Return what the question is about: for one item its number and kind, and for all of them the count of each kind,
    then each prepared fix that would be lost, as `#<id> in <repo>`."""
    kinds = Counter(clearing_kind(item) for item in items)
    fixes = [f"#{item['id']} in {item['repo']}" for item in items if clearing_kind(item) == "fix"]
    if not everything:
        if fixes:
            return [f"{fixes[0]}: a prepared fix, which cost a model run."]
        return [f"#{items[0]['id']}: {KIND_TEXTS[next(iter(kinds))][0]}."]
    lines = ["Everything below is deleted, and nothing about it is kept:"]
    lines += [f"  {counted(kinds[kind], *KIND_TEXTS[kind])}" for kind in KIND_TEXTS if kinds[kind]]
    return lines + (["Each prepared fix cost a model run:", *(f"  {fix}" for fix in fixes)] if fixes else [])


def say_lines(lines: list[str], stream=None) -> None:
    for line in lines:
        print(loop_state.sanitize(line), file=stream or sys.stdout)


def clear_items(state: Path, number: int | None) -> int:
    """`improve clear <id>` (`number`) and `improve clear --all` (None): delete items and their quarantine refs with no
    record kept (K44), after the user says `y`. Return 0 when done or when `--all` has nothing it may clear, 1 when the
    user said no, the items changed while it asked, published.json can't be read or git refused a ref, 2 for a refusal
    and 3 while a run holds the lock. Once the user says yes, everything is worked out again under both locks, and only
    the items the question named, each exactly as it was, are deleted."""
    if not at_terminal(CLEAR_NO_TERMINAL):
        return EXIT_USAGE
    settings = loop_config.with_defaults(require_configured(state))
    document = loop_state.read_document(state) or loop_state.new_document()
    loop_state.drop_old_details(document)
    entries = common.published_state(state)
    if entries is None:
        print(CLEAR_PUBLISHED_UNREADABLE, file=sys.stderr)
        return 1
    if number is not None and loop_state.item_numbered(document, number) is None:
        print(NO_ITEM.format(number=number), file=sys.stderr)
        return EXIT_USAGE
    plan = cleanup.plan_clear(document, settings, entries, number, state)
    if number is not None and number in plan.kept:
        print(loop_state.sanitize(f"improve: #{number} can't be cleared now: {plan.kept[number]}"), file=sys.stderr)
        return EXIT_USAGE
    say_lines([f"#{each} can't be cleared now: {why}; it stays" for each, why in plan.kept.items()])
    if not plan.items:
        if number is None and loop_state.expired_total(document, loop_config.findings_days(settings)[0]):
            return clear_expired_count(state)
        print("Nothing to clear.")
        return 0
    say_lines(clearing_lines(plan.items, number is None))
    if not confirmed(f"Clear {counted(len(plan.items), 'item', 'items')}? Nothing about "
                     f"{'it' if len(plan.items) == 1 else 'them'} is kept."):
        print("Cancelled; nothing was changed.")
        return 1
    lock = common.acquire_worker_lock_after_cleanup(state, "cleanup", "user")
    if lock is None:
        print(listing.held_text(state), file=sys.stderr)
        return EXIT_LOCK_HELD
    try:
        return clear_under_lock(state, number, plan)
    finally:
        common.release_worker_lock(lock)


def clear_suggestion(state: Path, number: int, suggestion: int) -> int:
    """`improve clear <id>.<n>`: delete one suggestion with its dismissal and reason, and keep no record of it (K44).
    When the fix needs it, it first says so once. Return 0 when done, 1 when the user said no or the suggestion changed
    while it asked, 2 for a refusal and 3 while a run holds the lock."""
    if not at_terminal(CLEAR_NO_TERMINAL):
        return EXIT_USAGE
    require_configured(state)
    item = loop_state.item_numbered(loop_state.read_document(state) or loop_state.new_document(), number)
    if item is None:
        print(NO_ITEM.format(number=number), file=sys.stderr)
        return EXIT_USAGE
    entry = suggestions.entry_numbered(item, suggestion)
    if entry is None:
        print(NO_SUGGESTION.format(number=number, suggestion=suggestion), file=sys.stderr)
        return EXIT_USAGE
    if suggestions.needed_of(entry) != "no":
        say_lines([f"#{number}'s fix {suggestions.CLEAR_WARNINGS[suggestions.needed_of(entry)]} {number}.{suggestion}"])
    if not confirmed("Clear 1 suggestion? Nothing about it is kept."):
        print("Cancelled; nothing was changed.")
        return 1
    lock = common.acquire_worker_lock_after_cleanup(state, "cleanup", "user")
    if lock is None:
        print(listing.held_text(state), file=sys.stderr)
        return EXIT_LOCK_HELD
    try:
        with loop_state.transaction(state) as loaded:
            now = loop_state.item_numbered(loaded.document, number)
            current = suggestions.entry_numbered(now, suggestion) if now is not None else None
            if current is None or json.dumps(current, sort_keys=True) != json.dumps(entry, sort_keys=True):
                print(CLEAR_CHANGED, file=sys.stderr)
                return 1
            suggestions.remove(now, current)
    finally:
        common.release_worker_lock(lock)
    print(f"cleared {number}.{suggestion}")
    return 0


def clear_expired_count(state: Path) -> int:
    """Empty the count of expired findings when `clear --all` has no item to clear, without a question: the count is no
    item, and nothing else changes. Return 3 while a run holds the lock and 1 when published.json can't be read."""
    lock = common.acquire_worker_lock_after_cleanup(state, "cleanup", "user")
    if lock is None:
        print(listing.held_text(state), file=sys.stderr)
        return EXIT_LOCK_HELD
    try:
        with loop_state.transaction(state) as loaded:
            if common.published_state(state) is None:
                print(CLEAR_PUBLISHED_UNREADABLE, file=sys.stderr)
                return 1
            loaded.document["expired"] = []
    finally:
        common.release_worker_lock(lock)
    print("Cleared only the count of expired findings; no item was cleared.")
    return 0


def clear_under_lock(state: Path, number: int | None, asked: cleanup.ClearPlan) -> int:
    """Delete the items the question named, holding the run lock, in one hold of the state lock. An item the question
    didn't name stays, whenever it was made. Nothing is logged but how many items went; the log is written after the
    state, so it can't stop it."""
    with loop_state.transaction(state) as loaded:
        entries = common.published_state(state)
        if entries is None:
            print(CLEAR_PUBLISHED_UNREADABLE, file=sys.stderr)
            return 1
        planned = cleanup.plan_clear(loaded.document, loaded.settings, entries, number, state)
        now = {item["id"]: item for item in planned.items}
        if any(item["id"] not in now or loop_state.snapshot(now[item["id"]]) != loop_state.snapshot(item)
               for item in asked.items):
            print(CLEAR_CHANGED, file=sys.stderr)
            return 1
        cleared, refused = cleanup.clear_items(loaded.document, [now[item["id"]] for item in asked.items],
                                               planned.checkouts)
        if number is None:
            loaded.document["expired"] = []
    if cleared:
        common.log_line(state, f"cleared {counted(cleared, 'item', 'items')}")
        print(f"cleared {counted(cleared, 'item', 'items')}")
    say_lines([f"#{each} wasn't cleared: git refused to delete its branch" for each in refused], sys.stderr)
    return 1 if refused else 0
