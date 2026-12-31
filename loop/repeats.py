"""Where a finding that names an item goes, when the item's fix may have shipped (W3, W4 of Release 4.5).

A finding's `same_as` names one item of a chain: the items linked by `repeat_of`, directly or through others, also
through the id of a deleted item. Which item it names doesn't matter. `place_of` picks the place in the chain from when
the session began and what the loop recorded about each fix, and says whether the finding joins an item or makes a
new one that repeats a fix. It reads only the loaded document: `same_as`, `after_fix` and the transcript's times are
untrusted, so they choose a place among the chain's items and never reopen an item, keep a branch or prepare a fix.
Nothing here reads or writes a file.
"""

from typing import NamedTuple

from loop import state as loop_state, transcripts


class Link(NamedTuple):
    """What a new item repeats: the number of the item whose fix came back and the date of that fix, or neither for an
    item that repeats nothing."""

    repeat_of: int | None = None
    fixed_at: str | None = None


class Place(NamedTuple):
    """Where a finding goes: the item it joins, or, when it makes an item, its link. With neither, no item is made."""

    join: dict | None = None
    link: Link | None = None


def repeated(item: dict) -> int | None:
    """Return the number an item repeats, or None when it repeats none or the number isn't a lower id: the loop follows
    a `repeat_of` only to a lower id, so every walk ends (W8)."""
    number = item.get("repeat_of")
    return number if loop_state.is_integer(number) and 0 < number < item["id"] else None


def chain_of(document: dict, number: int) -> list[dict]:
    """Return the existing items of the chain that holds the id `number`, which may be a deleted item's, in id order."""
    items = loop_state.all_items(document)
    neighbours: dict[int, set[int]] = {}
    for item in items:
        original = repeated(item)
        if original is not None:
            neighbours.setdefault(item["id"], set()).add(original)
            neighbours.setdefault(original, set()).add(item["id"])
    linked, waiting = {number}, [number]
    while waiting:
        for other in neighbours.get(waiting.pop(), ()):
            if other not in linked:
                linked.add(other)
                waiting.append(other)
    return [item for item in items if item["id"] in linked]


def counts(item: dict, began: float | None) -> bool:
    """Tell whether an item counts for a session: it has no `fixed_at`, or the session began after it. A `fixed_at` that
    isn't a time never counts, and a session with no time to begin at counts only the items with no `fixed_at`."""
    if item.get("fixed_at") is None:
        return True
    fixed = transcripts.parse_time(item["fixed_at"])
    return fixed is not None and began is not None and began > fixed


def settled(item: dict) -> Place:
    """Return the place an item gives: an item that isn't `done`, dismissed ones included, or a shipped one is joined; a
    `done` item that isn't shipped gives a new item that repeats what it repeats, with its `fixed_at`."""
    if item.get("state") != "done" or loop_state.is_shipped(item):
        return Place(join=item)
    original = repeated(item)
    return Place(link=Link(original, item.get("fixed_at") if original is not None else None))


def stepped_back(item: dict, chain: list[dict]) -> dict | None:
    """Return the item `item` repeats, `item` itself when it repeats none, and None when what it repeats isn't in the
    chain, such as a deleted item: the loop can't tell what the older copy was."""
    original = repeated(item)
    if original is None:
        return item
    return next((other for other in chain if other["id"] == original), None)


def place_of(chain: list[dict], began: float | None, after_fix: bool | None) -> Place:
    """Return where a finding goes in the chain (W4): the counting item with the latest `fixed_at`, then the highest id,
    an item with none being the earliest. When that item is shipped and the session began after its `shipped_at`, a new
    item repeats it. `after_fix` false steps back one link: from the new item to the one it would repeat, and from
    another item to the item it repeats, and the place is empty when that one was deleted. With no counting item the
    place is empty too."""
    counting = [item for item in chain if counts(item, began)]
    if not counting:
        return Place()
    last = max(counting, key=lambda item: (transcripts.parse_time(item.get("fixed_at")) or float("-inf"), item["id"]))
    shipped = transcripts.parse_time(last.get("shipped_at")) if loop_state.is_shipped(last) else None
    returned = shipped is not None and began is not None and began > shipped
    if returned and after_fix is not False:
        return Place(link=Link(last["id"], last["shipped_at"]))
    place = last if returned or after_fix is not False else stepped_back(last, chain)
    return settled(place) if place is not None else Place()
