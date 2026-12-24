"""
feeds.py - the rows of regular tables: a named place for data that comes again (migration 0031). Whether a file fits is decided in
monitoring/arrivals.py.

    list_all(space), get(space, id)            each with its current file and the files that are held
    make(space, name, date column)             a new one without a file. Raises Refused
    put(space, feed, dataset, ..., seen)       a file as current or held. False: another file came in between, look again
    change, leave_out, erase
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Iterable, Optional

from storage import checks, database

MOST = 50
HELD, CURRENT, REPLACED = "held", "current", "replaced"


class Refused(ValueError):
    """str(e) is written for the user."""


NAME_TAKEN = "There is already a regular table with this name."


@dataclass(frozen=True)
class File:
    dataset_id: uuid.UUID
    dataset_name: str
    state: str
    complete_to: date
    reasons: list
    added_at: datetime
    version_id: Optional[uuid.UUID]             # the version the dataset is on now


@dataclass(frozen=True)
class Feed:
    id: uuid.UUID
    name: str
    date_column: str
    expected_every: Optional[int]
    created_at: datetime
    files: list[File] = field(default_factory=list)         # the newest first

    @property
    def current(self) -> Optional[File]:
        return next((f for f in self.files if f.state == CURRENT), None)

    @property
    def held(self) -> list[File]:
        return [f for f in self.files if f.state == HELD]


def as_id(value) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def clean_name(name, most: int = 80) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in str(name or "")).split())[:most].strip()


def _read(conn, space, only: Optional[uuid.UUID] = None) -> list[Feed]:
    rows = conn.execute("SELECT id, name, date_column, expected_every, created_at FROM feeds WHERE workspace_id = %s AND (%s::uuid IS NULL OR id = %s) ORDER BY lower(name)",
                        (str(space), only, only)).fetchall()
    files: dict = {r[0]: [] for r in rows}
    for feed_id, *rest in conn.execute(
            "SELECT f.feed_id, f.dataset_id, d.name, f.state, f.complete_to, f.reasons, f.added_at, d.current_version_id FROM feed_files f "
            "JOIN datasets d ON d.id = f.dataset_id AND d.workspace_id = f.workspace_id WHERE f.workspace_id = %s AND f.feed_id = ANY(%s) ORDER BY f.added_at DESC", (str(space), list(files))).fetchall():
        files[feed_id].append(File(*rest))
    return [Feed(*r, files=files[r[0]]) for r in rows]


def list_all(space) -> list[Feed]:
    with database.transaction(space) as conn:
        return _read(conn, space)


def get(space, feed_id) -> Optional[Feed]:
    wanted = as_id(feed_id)
    if wanted is None:
        return None
    with database.transaction(space) as conn:
        return next(iter(_read(conn, space, wanted)), None)


def make(space, name: str, date_column: str) -> uuid.UUID:
    import psycopg
    if not clean_name(name):
        raise Refused("Type a name for the regular table, such as Sales.")
    try:
        with database.transaction(space) as conn:
            if conn.execute("SELECT count(*) FROM feeds WHERE workspace_id = %s", (str(space),)).fetchone()[0] >= MOST:
                raise Refused(f"A workspace can have up to {MOST} regular tables.")
            return conn.execute("INSERT INTO feeds (workspace_id, name, date_column) VALUES (%s, %s, %s) RETURNING id", (str(space), clean_name(name), date_column)).fetchone()[0]
    except psycopg.errors.UniqueViolation:
        raise Refused(NAME_TAKEN) from None


def put(space, feed_id, dataset_id, state: str, complete_to: date, reasons: list, seen: Optional[tuple], found: Iterable[str] = (), columns: Iterable[str] = ()) -> bool:
    """`found`: its private columns, `columns`: all of them, both as security/sending.key() writes them.
    `seen`: (dataset id, version id) of the current file this was compared with, or None. The regular table is locked, so of two files
    that arrive together the second one is compared with the first."""
    with database.transaction(space) as conn:
        if not conn.execute("SELECT 1 FROM feeds WHERE id = %s AND workspace_id = %s FOR UPDATE", (feed_id, str(space))).fetchone():
            return False
        now = conn.execute("SELECT f.dataset_id, d.current_version_id FROM feed_files f JOIN datasets d ON d.id = f.dataset_id WHERE f.feed_id = %s AND f.workspace_id = %s AND f.state = 'current'",
                           (feed_id, str(space))).fetchone()
        if (tuple(now) if now else None) != seen:
            return False
        if now and now[0] != dataset_id:        # a column that is private stays it in newer data
            conn.execute("SELECT ast_carry_private_columns(%s, %s)", (now[0], dataset_id))
        if state == CURRENT:                    # what waited for an answer is older than this one
            conn.execute("UPDATE feed_files SET state = 'replaced' WHERE feed_id = %s AND workspace_id = %s AND dataset_id <> %s", (feed_id, str(space), dataset_id))
        conn.execute("INSERT INTO feed_files (feed_id, dataset_id, workspace_id, state, complete_to, reasons) VALUES (%s, %s, %s, %s, %s, %s) "
                     "ON CONFLICT (feed_id, dataset_id) DO UPDATE SET state = EXCLUDED.state, complete_to = EXCLUDED.complete_to, reasons = EXCLUDED.reasons, added_at = clock_timestamp()",
                     (feed_id, dataset_id, str(space), state, complete_to, json.dumps(reasons)))
        conn.execute("SELECT ast_file_arrived(%s, %s, %s, %s)", (feed_id, dataset_id, list(found), [c for c in columns if 0 < len(c) <= 500]))
        if state == CURRENT:
            checks.soon(conn, space, feed_id=feed_id)
        return True


def change(space, feed_id, name: Optional[str], expected_every: Optional[int], clear: bool = False) -> bool:
    import psycopg
    if name is not None and not clean_name(name):
        raise Refused("Type a name for the regular table, such as Sales.")
    try:
        with database.transaction(space) as conn:
            return conn.execute("UPDATE feeds SET name = coalesce(%s, name), expected_every = CASE WHEN %s THEN NULL ELSE coalesce(%s, expected_every) END WHERE id = %s AND workspace_id = %s",
                                (clean_name(name) if name is not None else None, clear, expected_every, feed_id, str(space))).rowcount > 0
    except psycopg.errors.UniqueViolation:
        raise Refused(NAME_TAKEN) from None


def leave_out(space, feed_id, dataset_id) -> bool:
    """A held file is not used. It stays a dataset."""
    with database.transaction(space) as conn:
        return conn.execute("UPDATE feed_files SET state = 'replaced' WHERE feed_id = %s AND dataset_id = %s AND workspace_id = %s AND state = 'held'",
                            (feed_id, dataset_id, str(space))).rowcount > 0


def earlier_files(space, dataset_id) -> list[str]:
    """The other files of the regular tables this one is in that were added to the workspace before it, the oldest first."""
    with database.transaction(space) as conn:
        return [str(r[0]) for r in conn.execute(
            "SELECT DISTINCT d.id, d.created_at FROM feed_files f JOIN feed_files g ON g.feed_id = f.feed_id AND g.workspace_id = f.workspace_id JOIN datasets d ON d.id = g.dataset_id "
            "JOIN datasets me ON me.id = f.dataset_id WHERE f.dataset_id = %s AND f.workspace_id = %s AND (d.created_at, d.id) < (me.created_at, me.id) ORDER BY d.created_at, d.id",
            (dataset_id, str(space))).fetchall()]


def needed_columns(space, feed_id) -> dict[str, str]:
    """{column: kind} of everything the metrics of this regular table read, each in its newest version."""
    with database.transaction(space) as conn:
        rows = conn.execute("SELECT DISTINCT ON (v.metric_id) v.columns FROM metric_versions v JOIN metrics m ON m.id = v.metric_id AND m.workspace_id = v.workspace_id "
                            "WHERE m.feed_id = %s AND m.workspace_id = %s ORDER BY v.metric_id, v.version_no DESC", (feed_id, str(space))).fetchall()
    return {column: kind for (columns,) in rows for column, kind in columns.items()}


def may_erase(space, feed_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_may_erase_feed(%s)", (feed_id,)).fetchone()[0]


def erase(space, feed_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_erase_feed(%s)", (feed_id,)).fetchone()[0]


def of_datasets(space, dataset_ids: list) -> list[str]:
    """The names of the regular tables whose current file is one of these."""
    with database.transaction(space) as conn:
        return [r[0] for r in conn.execute("SELECT DISTINCT f.name FROM feeds f JOIN feed_files x ON x.feed_id = f.id AND x.workspace_id = f.workspace_id WHERE f.workspace_id = %s AND x.state = 'current' "
                                           "AND x.dataset_id = ANY(%s::uuid[]) ORDER BY f.name", (str(space), [str(i) for i in dataset_ids])).fetchall()]
