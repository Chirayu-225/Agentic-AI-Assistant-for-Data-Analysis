"""
request_counts.py - how many requests came in the last minute and the last hour, counted once for all processes of the app.

    wait = request_counts.count(user_id, key, [(4, 60), (30, 3600)])     0: counted. More: seconds to wait, not counted.

The counting is one database function (migration 0008), so two processes cannot both take the last free place. None means the
database cannot be asked; security/rate_limiter.py then counts in this process only.
"""
from __future__ import annotations

from typing import Optional

from storage import database
from storage.space import only_person


def count(person, key: str, rules: list[tuple[int, float]]) -> Optional[float]:
    try:
        with database.transaction(None if person is None else only_person(person)) as conn:
            return conn.execute("SELECT ast_count_request(%s, %s::int[], %s::int[])",
                                (key, [n for n, _ in rules], [int(w) for _, w in rules])).fetchone()[0]
    except database.DatabaseUnavailable:
        return None
