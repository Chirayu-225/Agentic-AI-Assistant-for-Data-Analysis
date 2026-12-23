"""
added_by.py - who added the items of a page, for a team: {id of the item: id of the person, or None when the account is gone}.

    who(space, "datasets", ids)      also "documents", "history" and "results"

One question for a whole page. The row rules hold: an item that is not in this workspace is not in the answer.
"""
from __future__ import annotations

from typing import Iterable, Optional

from storage import database
from storage.space import Space

_PLACES = ("datasets", "documents", "history", "results")


def who(space: Space, place: str, ids: Iterable[str]) -> dict[str, Optional[str]]:
    if place not in _PLACES:
        raise ValueError("no such place")
    ids = list(ids)
    if not ids:
        return {}
    with database.transaction(space) as conn:
        rows = conn.execute(f"SELECT id, created_by FROM {place} WHERE id = ANY (%s::uuid[])", (ids,)).fetchall()
    return {str(i): str(by) if by else None for i, by in rows}
