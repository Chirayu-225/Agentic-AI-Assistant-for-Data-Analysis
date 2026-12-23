"""
memory_rows.py - the rows of what a workspace remembers (migration 0039). What an entry does to a question is in metrics/remembered.py.

    list_all(space), get(space, id)            every entry, the newest first
    make(space, kind, content, feed, metric)   raises Refused: full, or there already
    switch(space, id, on)                      the only thing that can be changed
    for_dataset(space, dataset id)             the entries that are switched on and are meant for this dataset
    may_erase, erase, count_for(space, feed or metric)
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from storage import database
from storage.feeds import Refused, as_id

MOST, LONGEST = 50, 300
WORD, RULE, NOTE = "word", "rule", "note"
_COLUMNS = "e.id, e.kind, e.content, e.enabled, coalesce(e.feed_id, m.feed_id), f.name, e.metric_id, m.name, e.created_by, e.created_at"
_FROM = "memory_entries e LEFT JOIN metrics m ON m.id = e.metric_id AND m.workspace_id = e.workspace_id LEFT JOIN feeds f ON f.id = coalesce(e.feed_id, m.feed_id) AND f.workspace_id = e.workspace_id"


@dataclass(frozen=True)
class Entry:
    id: uuid.UUID
    kind: str
    content: str
    enabled: bool
    feed_id: Optional[uuid.UUID]
    feed_name: Optional[str]
    metric_id: Optional[uuid.UUID]
    metric_name: Optional[str]
    created_by: Optional[uuid.UUID]
    created_at: datetime


def list_all(space) -> list[Entry]:
    with database.transaction(space) as conn:
        return [Entry(*r) for r in conn.execute(f"SELECT {_COLUMNS} FROM {_FROM} WHERE e.workspace_id = %s ORDER BY e.created_at DESC, e.id", (str(space),)).fetchall()]


def get(space, entry_id) -> Optional[Entry]:
    wanted = as_id(entry_id)
    return next((e for e in list_all(space) if e.id == wanted), None) if wanted else None


def for_dataset(space, dataset_id) -> list[Entry]:
    """The oldest first. A note without a regular table is meant for every dataset."""
    with database.transaction(space) as conn:
        rows = conn.execute(f"SELECT {_COLUMNS} FROM {_FROM} WHERE e.workspace_id = %s AND e.enabled AND ((e.kind = 'note' AND e.feed_id IS NULL) OR EXISTS (SELECT 1 FROM feed_files x "
                            "WHERE x.feed_id = coalesce(e.feed_id, m.feed_id) AND x.workspace_id = e.workspace_id AND x.dataset_id = %s AND x.state <> 'held')) ORDER BY e.created_at, e.id", (str(space), dataset_id)).fetchall()
    return [Entry(*r) for r in rows]


def make(space, kind: str, content: str, feed_id=None, metric_id=None) -> uuid.UUID:
    import psycopg
    try:
        with database.transaction(space) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('memory ' || %s, 0))", (str(space),))              # so that two at once are counted
            if conn.execute("SELECT count(*) FROM memory_entries WHERE workspace_id = %s", (str(space),)).fetchone()[0] >= MOST:
                raise Refused(f"A workspace can remember up to {MOST} entries. Delete one first.")
            return conn.execute("INSERT INTO memory_entries (workspace_id, kind, feed_id, metric_id, content) VALUES (%s, %s, %s, %s, %s) RETURNING id", (str(space), kind, feed_id, metric_id, content)).fetchone()[0]
    except psycopg.errors.UniqueViolation:
        raise Refused("This word has a meaning already. Delete that entry first." if kind == WORD else "This rule is there already.") from None


def switch(space, entry_id, on: bool) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("UPDATE memory_entries SET enabled = %s WHERE id = %s AND workspace_id = %s", (on, entry_id, str(space))).rowcount > 0


def may_erase(space, entry_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_may_erase_memory(%s)", (entry_id,)).fetchone()[0]


def erase(space, entry_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_erase_memory(%s)", (entry_id,)).fetchone()[0]


def count_for(space, feed_id=None, metric_id=None) -> int:
    """How many entries go with a regular table (its metrics' words too) or with a metric."""
    return sum((feed_id is not None and e.feed_id == feed_id) or (metric_id is not None and e.metric_id == metric_id) for e in list_all(space))
