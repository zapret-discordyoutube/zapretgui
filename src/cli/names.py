"""A person or an agent names a thing loosely; the command must hit exactly one or refuse."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import TypeVar

from cli.model import CommandFailed

T = TypeVar("T")
SHOWN_CANDIDATES = 10


def pick_one(wanted: str, items: Iterable[T], *, names: Callable[[T], Sequence[str]], what: str) -> T:
    """The exact name wins (letter case does not matter), then the only one that contains the words."""
    text = str(wanted or "").strip().casefold()
    entries = [(item, [str(name).strip() for name in names(item) if str(name or "").strip()]) for item in items]
    exact = [entry for entry in entries if any(name.casefold() == text for name in entry[1])]
    if exact:
        # the first name is the main one: two things may share a display name, never a file name
        primary = [entry for entry in exact if entry[1][0].casefold() == text]
        found = primary or exact
    else:
        found = [entry for entry in entries if text and any(text in name.casefold() for name in entry[1])]
    if len(found) == 1:
        return found[0][0]
    candidates = [entry[1][0] for entry in found][:SHOWN_CANDIDATES]
    if not found:
        raise CommandFailed(f"{what} «{wanted}» не найден.", data={"candidates": []})
    listed = "\n".join(f"  {name}" for name in candidates)
    more = f"\n  … и ещё {len(found) - len(candidates)}" if len(found) > len(candidates) else ""
    raise CommandFailed(f"Под «{wanted}» подходит несколько ({len(found)}), уточните имя:\n{listed}{more}", data={"candidates": candidates})


__all__ = ["pick_one"]
