"""Suggestions (K34): changes to files outside the configured repos that are part of a tracked item's fix.

An item holds them in `suggestions`, each `{"number", "source", "change", "needed", "dismissed", "reason"}`, with
`next_suggestion`, the number the next new one takes, and `suggestions_dropped`, how many needed ones a cut left out.
The loop never makes a suggested change and nothing waits for one: `needed` only ever adds a warning.

This module holds what is the same wherever a suggestion is used: the cut to five, how a new list or a fix note's list
joins what an item has, where a source lies, and the warning lines. The checks on an agent's entries are in
`loop/review.py`, which has the privacy scan and the other rules for a file's name (K43). Every text here came from an
agent: callers print it through `loop.state.sanitize`.
"""

from pathlib import Path
from typing import NamedTuple

from loop import state as loop_state
from loop.config import Repo

MAX_SUGGESTIONS = 5
CHANGE_CHARACTERS = 1000
# From the need that most holds a fix back to the least; the cut keeps them in this order.
NEEDED_ORDER = ("yes", "likely", "no")
WARNINGS = {"yes": "the fix can't work without it", "likely": "the fix is unlikely to work without it"}
CLEAR_WARNINGS = {"yes": "can't work without", "likely": "is unlikely to work without"}


class Listed(NamedTuple):
    """A checked list: the entries kept, each `{"source", "change", "needed"}` in the agent's order, the ones the cut to
    five left out, and every valid entry before the cut. An entry's `change` is None when the agent gave no text, which
    only an item that already has an entry for its source can use (`settle`)."""

    kept: list[dict]
    over: list[dict]
    entries: list[dict] = []


def cut(entries: list[dict]) -> Listed:
    """Keep at most five entries: those with `needed` `yes`, then `likely`, then `no`, each in the order given (K34)."""
    if len(entries) <= MAX_SUGGESTIONS:
        return Listed(entries, [], entries)
    ranked = sorted(range(len(entries)), key=lambda place: (NEEDED_ORDER.index(entries[place]["needed"]), place))
    kept = set(ranked[:MAX_SUGGESTIONS])
    return Listed([entry for place, entry in enumerate(entries) if place in kept],
                  [entry for place, entry in enumerate(entries) if place not in kept], entries)


def settle(item: dict, listed: Listed) -> tuple[Listed, int]:
    """Cut the list again for an item (K34): an entry without a `change` text counts only when the item already has an
    entry for its source, so it never takes the place of one that can be added. Return the list and how many entries
    that left out, which the caller logs: the log counts every drop."""
    held = {entry["source"] for entry in entries_of(item)}
    usable = [entry for entry in listed.entries if entry["change"] is not None or entry["source"] in held]
    return cut(usable), len(listed.entries) - len(usable)


# What an item holds


def entries_of(item: dict) -> list[dict]:
    """The item's suggestions that are objects with a whole number and a source, in the order stored."""
    stored = item.get("suggestions")
    return [entry for entry in stored if isinstance(entry, dict) and loop_state.is_integer(entry.get("number"))
            and isinstance(entry.get("source"), str)] if isinstance(stored, list) else []


def entry_numbered(item: dict, number: int) -> dict | None:
    return next((entry for entry in entries_of(item) if entry["number"] == number), None)


def needed_of(entry: dict) -> str:
    """What the fix needs of an entry: a value other than `yes` and `no` reads as `likely`, so it only warns."""
    return entry.get("needed") if entry.get("needed") in ("yes", "no") else "likely"


def is_dismissed(entry: dict) -> bool:
    return entry.get("dismissed") is True


def name_of(item: dict, entry: dict) -> str:
    """The entry as the user types it: `<id>.<n>`."""
    return f"{item['id']}.{entry['number']}"


def sources_of(item: dict) -> list[str]:
    """The sources of the item's suggestions, which the issues file and `show --detail` list with its files (K43)."""
    return [entry["source"] for entry in entries_of(item)]


def dismissed_lines(item: dict) -> list[str]:
    """The line for each dismissed entry whose `needed` isn't `no` (K34), which `show`, the list, `ship` and `apply`
    print."""
    return [f"{name_of(item, entry)} dismissed: {WARNINGS[needed_of(entry)]}" for entry in entries_of(item)
            if is_dismissed(entry) and needed_of(entry) != "no"]


def fix_warnings(document: dict, keys: set[str]) -> list[str]:
    """The dismissed-suggestion lines of every item of the repos `keys` that has a fix still in play, which `ship`
    prints before it goes on and still ships (K34)."""
    return [line for item in loop_state.all_items(document)
            if item.get("repo") in keys and isinstance(item.get("change"), dict)
            and item.get("state") not in ("done", "dismissed") for line in dismissed_lines(item)]


def next_number(item: dict) -> int:
    """The number the next new entry takes: the item's counter, or above every number it holds, so none is reused."""
    counter = item.get("next_suggestion")
    counter = counter if loop_state.is_integer(counter) else 1
    return max([counter, *(entry["number"] + 1 for entry in entries_of(item))])


def store(item: dict, entries: list[dict], number: int, dropped: int | None = None) -> None:
    """Keep the entries, ordered by number, and the counters on the item. An item that never had a suggestion gets no
    field."""
    if entries or "suggestions" in item:
        item["suggestions"] = sorted(entries, key=lambda entry: entry["number"])
        item["next_suggestion"] = number
    if dropped is not None and (dropped or "suggestions_dropped" in item):
        item["suggestions_dropped"] = dropped


def added(entry: dict, number: int) -> dict:
    return {"number": number, "source": entry["source"], "change": entry["change"], "needed": entry["needed"],
            "dismissed": False, "reason": None}


# Joining a list to an item


def replace(item: dict, listed: Listed) -> int:
    """Give a repeat's list to an item whose diagnosis it replaces (K34), by source: an entry the item has keeps its
    number, dismissal and reason; another takes the next number. An entry the list doesn't name goes unless it is
    dismissed, which stays with `needed` `no`. A dismissed entry the cut left out stays with the `needed` the list gave
    it, and isn't counted as dropped. `suggestions_dropped` counts the others the cut left out whose `needed` isn't
    `no`. An entry without a `change` keeps the text the item has. Return how many entries it left out for having no
    `change` and no entry of the item to take it."""
    listed, unsettled = settle(item, listed)
    old, number = entries_of(item), next_number(item)
    known = {entry["source"]: entry for entry in old}
    entries = []
    for entry in listed.kept:
        if entry["source"] in known:
            change = entry["change"] if entry["change"] is not None else known[entry["source"]]["change"]
            entries.append({**known[entry["source"]], "change": change, "needed": entry["needed"]})
        else:
            entries.append(added(entry, number))
            number += 1
    named = {entry["source"] for entry in listed.kept}
    given = {entry["source"]: entry["needed"] for entry in listed.over}
    for entry in old:
        if entry["source"] not in named and is_dismissed(entry):
            entries.append({**entry, "needed": given.get(entry["source"], "no")})
    held = {entry["source"] for entry in old if is_dismissed(entry)}
    store(item, entries, number, sum(1 for entry in listed.over if entry["needed"] != "no"
                                     and entry["source"] not in held))
    return unsettled


def merge_fix_note(item: dict, listed: Listed) -> int:
    """Join the list of a fix note that prepared a fix (K34): an entry it names takes its `needed`, also one the cut to
    five left out, a new one takes the next number if the cut kept it, and every other entry stays as it is, so a needed
    one never goes without a warning. The note's cut adds to `suggestions_dropped` the needed entries it left out that
    the item doesn't hold. Return how many entries it left out for having no `change`, as `replace` does."""
    listed, unsettled = settle(item, listed)
    old, number = entries_of(item), next_number(item)
    needs = {entry["source"]: entry["needed"] for entry in (*listed.kept, *listed.over)}
    entries = [{**entry, "needed": needs.get(entry["source"], entry.get("needed"))} for entry in old]
    held = {entry["source"] for entry in old}
    for entry in listed.kept:
        if entry["source"] not in held:
            entries.append(added(entry, number))
            number += 1
    lost = sum(1 for entry in listed.over if entry["needed"] != "no" and entry["source"] not in held)
    dropped = item.get("suggestions_dropped")
    store(item, entries, number, (dropped if loop_state.is_integer(dropped) else 0) + lost)
    return unsettled


def dismiss(entry: dict, reason: str | None) -> None:
    """Mark one entry dismissed, with the reason kept on it and not among the item's replies (O41)."""
    entry["dismissed"] = True
    entry["reason"] = reason[:loop_state.MAX_REPLY_CHARACTERS] if reason else entry.get("reason")


def remove(item: dict, entry: dict) -> None:
    """Delete one entry with its dismissal and reason (K44). The counter stays, so its number isn't used again."""
    store(item, [each for each in entries_of(item) if each is not entry], next_number(item))


# Where a source lies


def place_of(source: str) -> Path | None:
    """The path a source names when it is written as a path under the home directory or an absolute one, judged from its
    text alone: a file named by an agent is never looked up."""
    if source.startswith("~/"):
        try:
            return Path.home() / source[2:]
        except RuntimeError:
            return None
    return Path(source) if source.startswith("/") else None


def holder_of(source: str, repos: list[Repo]) -> Repo | None:
    """Return the configured repo a source names, as `<repo>:<path>`, or whose folder it lies in, or None when it is
    outside every one (K34). Both the configured path and where it leads count."""
    name, colon, _path = source.partition(":")
    if colon and not source.startswith("plugin:"):
        named = next((repo for repo in repos if name in repo.names), None)
        if named is not None:
            return named
    place = place_of(source)
    if place is None:
        return None
    for repo in repos:
        roots = {repo.path, repo.path.resolve()}
        if any(place == root or root in place.parents for root in roots):
            return repo
    return None


SETUP_FILES = (".claude/settings.json", ".claude/settings.local.json")
SETUP_HOOKS = ".claude/hooks/"


def setup_holder_of(source: str, repos: list[Repo]) -> Repo | None:
    """Return the configured repo whose project setup a source names (J3), or None. The source is written as
    `<name>:<path>`, and `<path>` is, byte for byte, `.claude/settings.json`, `.claude/settings.local.json` or a path
    under `.claude/hooks/` with no empty, `.` or `..` part. A path outside the repo's top, or in another letter case,
    isn't project setup."""
    name, colon, path = source.partition(":")
    repo = next((repo for repo in repos if name in repo.names), None) if colon and name != "plugin" else None
    if repo is None:
        return None
    if path in SETUP_FILES:
        return repo
    inside = path.removeprefix(SETUP_HOOKS) if path.startswith(SETUP_HOOKS) else None
    if inside is None or any(part in ("", ".", "..") for part in inside.split("/")):
        return None
    return repo
