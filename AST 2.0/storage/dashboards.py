"""
dashboards.py - the rows of dashboards and their tiles (migration 0036). What a tile shows is put together in bi_routes.py.

    list_all(space), get(space, id)                 each with its tiles, in their order
    make(space, name), change(space, id, name, order)
    pin(space, id, what, item, period, forecast)    raise Refused: full, there already, or nothing that can be pinned
    unpin(space, id, tile), may_erase, erase
    tiles_of(space, what, id)                       how many tiles go with a metric, a regular table, an answer, a result or a dataset
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Optional

from storage import database, work_locks
from storage.feeds import Refused, as_id, clean_name

MOST_PAGES, MOST_TILES = 5, 12
METRIC, ANSWER, RESULT = "metric", "answer", "result"
_COLUMN = {METRIC: "metric_id", ANSWER: "answer_id", RESULT: "result_id"}
_NAMED = "There is already a dashboard with this name."


@dataclass(frozen=True)
class Tile:
    id: uuid.UUID
    what: str
    item_id: uuid.UUID
    period: Optional[str]
    forecast: bool


@dataclass(frozen=True)
class Dashboard:
    id: uuid.UUID
    name: str
    tiles: list[Tile] = field(default_factory=list)


def _read(conn, space, only=None) -> list[Dashboard]:
    rows = conn.execute("SELECT id, name FROM dashboards WHERE workspace_id = %s AND (%s::uuid IS NULL OR id = %s) ORDER BY created_at, id", (str(space), only, only)).fetchall()
    tiles: dict = {r[0]: [] for r in rows}
    for page, tile, metric, answer, result, period, forecast in conn.execute(
            "SELECT dashboard_id, id, metric_id, answer_id, result_id, period, forecast FROM dashboard_tiles WHERE workspace_id = %s AND dashboard_id = ANY(%s) ORDER BY position, id", (str(space), list(tiles))).fetchall():
        tiles[page].append(Tile(tile, METRIC if metric else ANSWER if answer else RESULT, metric or answer or result, period, forecast))
    return [Dashboard(*r, tiles=tiles[r[0]]) for r in rows]


def list_all(space) -> list[Dashboard]:
    with database.transaction(space) as conn:
        return _read(conn, space)


def get(space, dashboard_id) -> Optional[Dashboard]:
    wanted = as_id(dashboard_id)
    if wanted is None:
        return None
    with database.transaction(space) as conn:
        return next(iter(_read(conn, space, wanted)), None)


def _name(name) -> str:
    out = clean_name(name)
    if not out:
        raise Refused("Type a name for the dashboard, such as Monday.")
    return out


def make(space, name: str) -> uuid.UUID:
    import psycopg
    try:
        with database.transaction(space) as conn:
            conn.execute("SELECT pg_advisory_xact_lock(%s)", (work_locks.number("adding a dashboard", str(space)),))
            if conn.execute("SELECT count(*) FROM dashboards WHERE workspace_id = %s", (str(space),)).fetchone()[0] >= MOST_PAGES:
                raise Refused(f"A workspace can have up to {MOST_PAGES} dashboards.")
            return conn.execute("INSERT INTO dashboards (workspace_id, name) VALUES (%s, %s) RETURNING id", (str(space), _name(name))).fetchone()[0]
    except psycopg.errors.UniqueViolation:
        raise Refused(_NAMED) from None


def change(space, dashboard_id, name: Optional[str], order: Optional[list]) -> bool:
    """`order`: the ids of the tiles as they shall stand. One that is not named keeps its place behind them."""
    import psycopg
    try:
        with database.transaction(space) as conn:
            if not conn.execute("UPDATE dashboards SET name = coalesce(%s, name) WHERE id = %s AND workspace_id = %s", (_name(name) if name is not None else None, dashboard_id, str(space))).rowcount:
                return False
            if order is not None:
                there = [t.id for d in _read(conn, space, dashboard_id) for t in d.tiles]
                wanted = [i for i in dict.fromkeys(map(as_id, order)) if i in there]
                for position, tile in enumerate([*wanted, *(i for i in there if i not in wanted)]):
                    conn.execute("UPDATE dashboard_tiles SET position = %s WHERE id = %s AND workspace_id = %s", (position, tile, str(space)))
            return True
    except psycopg.errors.UniqueViolation:
        raise Refused(_NAMED) from None


def pin(space, dashboard_id, what: str, item_id, period: Optional[str] = None, forecast: bool = False) -> Optional[uuid.UUID]:
    """None: no such dashboard, or no such item in this workspace."""
    import psycopg
    try:
        with database.transaction(space) as conn:
            if not conn.execute("SELECT 1 FROM dashboards WHERE id = %s AND workspace_id = %s FOR UPDATE", (dashboard_id, str(space))).fetchone():
                return None
            count, last = conn.execute("SELECT count(*), coalesce(max(position), -1) FROM dashboard_tiles WHERE dashboard_id = %s AND workspace_id = %s", (dashboard_id, str(space))).fetchone()
            if count >= MOST_TILES:
                raise Refused(f"A dashboard can have up to {MOST_TILES} tiles. Take one off first, or use another dashboard.")
            return conn.execute(f"INSERT INTO dashboard_tiles (workspace_id, dashboard_id, {_COLUMN[what]}, period, forecast, position) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                                (str(space), dashboard_id, item_id, period if what == METRIC else None, forecast and what == METRIC, last + 1)).fetchone()[0]
    except psycopg.errors.UniqueViolation:
        raise Refused("This is on that dashboard already.") from None
    except psycopg.errors.ForeignKeyViolation:
        return None


def unpin(space, tile_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_unpin(%s)", (tile_id,)).fetchone()[0]


def may_erase(space, dashboard_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_may_erase_dashboard(%s)", (dashboard_id,)).fetchone()[0]


def erase(space, dashboard_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_erase_dashboard(%s)", (dashboard_id,)).fetchone()[0]


_OF = {METRIC: "t.metric_id = %s", ANSWER: "t.answer_id = %s", RESULT: "t.result_id = %s", "feed": "t.metric_id IN (SELECT id FROM metrics WHERE feed_id = %s)",
       "dataset": "(t.answer_id IN (SELECT id FROM history WHERE dataset_id = %s) OR t.result_id IN (SELECT result_id FROM result_sources WHERE dataset_id = %s))",
       "document": "t.answer_id IN (SELECT id FROM history WHERE document_id = %s)"}


def tiles_of(space, what: str, item_id) -> int:
    with database.transaction(space) as conn:
        return conn.execute(f"SELECT count(*) FROM dashboard_tiles t WHERE t.workspace_id = %s AND {_OF[what]}", (str(space), *[item_id] * _OF[what].count("%s"))).fetchone()[0]
