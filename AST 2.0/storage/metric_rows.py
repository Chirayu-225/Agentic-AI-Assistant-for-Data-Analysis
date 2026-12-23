"""
metric_rows.py - the rows of metrics, their versions and computed values (migration 0032). What they mean: metrics/catalogue.py.

    list_all(space, feed), get(space, id)          each with its newest version
    versions_of(space, id)                         every version, the newest first
    make, change, erase
    keep(space, run, values), run_of, values_of    what was computed. Keeping the same again changes nothing
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

from storage import checks, database
from storage.feeds import Refused, as_id, clean_name

MOST = 50                                       # for each regular table
NAME_TAKEN = "There is already a metric with this name."
CHANGED = "Somebody changed this metric meanwhile. Reload the page to see it."


@dataclass(frozen=True)
class Metric:
    id: uuid.UUID
    feed_id: uuid.UUID
    name: str
    description: str
    version_id: uuid.UUID
    version_no: int
    definition: dict
    columns: dict
    changed_at: datetime


@dataclass(frozen=True)
class Run:
    metric_version_id: uuid.UUID
    dataset_version_id: uuid.UUID
    dataset_id: uuid.UUID
    period: str
    complete_to: date
    problem: str = ""
    without_date: int = 0
    open_rows: int = 0


_COLUMNS = "m.id, m.feed_id, m.name, m.description, v.id, v.version_no, v.definition, v.columns, v.created_at"
_NEWEST = "metrics m JOIN LATERAL (SELECT * FROM metric_versions x WHERE x.metric_id = m.id AND x.workspace_id = m.workspace_id ORDER BY x.version_no DESC LIMIT 1) v ON true"


def list_all(space, feed_id=None) -> list[Metric]:
    with database.transaction(space) as conn:
        return [Metric(*r) for r in conn.execute(f"SELECT {_COLUMNS} FROM {_NEWEST} WHERE m.workspace_id = %s AND (%s::uuid IS NULL OR m.feed_id = %s) ORDER BY lower(m.name)",
                                                 (str(space), feed_id, feed_id)).fetchall()]


def get(space, metric_id) -> Optional[Metric]:
    wanted = as_id(metric_id)
    if wanted is None:
        return None
    with database.transaction(space) as conn:
        row = conn.execute(f"SELECT {_COLUMNS} FROM {_NEWEST} WHERE m.workspace_id = %s AND m.id = %s", (str(space), wanted)).fetchone()
    return Metric(*row) if row else None


def of_dataset(space, dataset_id) -> list[Metric]:
    """The metrics of the regular tables that this dataset is or was the data of."""
    with database.transaction(space) as conn:
        rows = conn.execute(f"SELECT {_COLUMNS} FROM {_NEWEST} WHERE m.workspace_id = %s AND EXISTS (SELECT 1 FROM feed_files x WHERE x.feed_id = m.feed_id AND x.workspace_id = m.workspace_id "
                            "AND x.dataset_id = %s AND x.state <> 'held') ORDER BY m.name", (str(space), dataset_id)).fetchall()
    return [Metric(*r) for r in rows]


def versions_of(space, metric_id) -> list[tuple[int, dict, datetime]]:
    with database.transaction(space) as conn:
        return conn.execute("SELECT version_no, definition, created_at FROM metric_versions WHERE metric_id = %s AND workspace_id = %s ORDER BY version_no DESC", (metric_id, str(space))).fetchall()


def _named(name) -> str:
    if not clean_name(name):
        raise Refused("Type a name for the metric, such as Net revenue.")
    return clean_name(name)


def _version(conn, space, metric_id, number: int, definition: dict, columns: dict) -> None:
    conn.execute("INSERT INTO metric_versions (metric_id, workspace_id, version_no, definition, columns) VALUES (%s, %s, %s, %s, %s)",
                 (metric_id, str(space), number, json.dumps(definition, ensure_ascii=False), json.dumps(columns, ensure_ascii=False)))


def make(space, feed_id, name: str, description: str, definition: dict, columns: dict) -> Optional[uuid.UUID]:
    """None: the regular table is not there any more."""
    import psycopg
    named = _named(name)
    try:
        with database.transaction(space) as conn:
            if not conn.execute("SELECT 1 FROM feeds WHERE id = %s AND workspace_id = %s FOR UPDATE", (feed_id, str(space))).fetchone():
                return None
            if conn.execute("SELECT count(*) FROM metrics WHERE feed_id = %s AND workspace_id = %s", (feed_id, str(space))).fetchone()[0] >= MOST:
                raise Refused(f"A regular table can have up to {MOST} metrics.")
            made = conn.execute("INSERT INTO metrics (workspace_id, feed_id, name, description) VALUES (%s, %s, %s, %s) RETURNING id", (str(space), feed_id, named, clean_name(description, 300))).fetchone()[0]
            _version(conn, space, made, 1, definition, columns)
            return made
    except psycopg.errors.UniqueViolation:
        raise Refused(NAME_TAKEN) from None


def change(space, metric: Metric, name: str, description: str, definition: Optional[dict], columns: Optional[dict]) -> bool:
    """`metric` as it was when the person looked. A definition: a new version of it. None: only the name and the description."""
    import psycopg
    named = _named(name)
    try:
        with database.transaction(space) as conn:
            if not conn.execute("UPDATE metrics SET name = %s, description = %s WHERE id = %s AND workspace_id = %s", (named, clean_name(description, 300), metric.id, str(space))).rowcount:
                return False
            if definition is not None:
                try:
                    with conn.transaction():
                        _version(conn, space, metric.id, metric.version_no + 1, definition, columns or {})
                except psycopg.errors.UniqueViolation:
                    raise Refused(CHANGED) from None
                checks.soon(conn, space, feed_id=metric.feed_id)
            return True
    except psycopg.errors.UniqueViolation:
        raise Refused(NAME_TAKEN) from None


def may_erase(space, metric_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_may_erase_metric(%s)", (metric_id,)).fetchone()[0]


def erase(space, metric_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_erase_metric(%s)", (metric_id,)).fetchone()[0]


def keep(space, run: Run, values: list) -> None:
    """All of it or nothing. When the metric or the file was deleted meanwhile, there is nothing to keep."""
    import psycopg
    key = (run.metric_version_id, run.dataset_version_id, run.period, run.complete_to)
    try:
        with database.transaction(space) as conn:
            new = conn.execute("INSERT INTO metric_runs (metric_version_id, dataset_version_id, period, complete_to, workspace_id, dataset_id, problem, without_date, open_rows) "
                               "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING", (*key, str(space), run.dataset_id, run.problem[:700], run.without_date, run.open_rows)).rowcount
            if new and values:
                with conn.cursor() as cur:
                    cur.executemany("INSERT INTO metric_values (metric_version_id, dataset_version_id, period, complete_to, period_start, workspace_id, value, rows_used) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                                    [(*key, v.start, str(space), v.value, v.rows) for v in values])
    except psycopg.errors.ForeignKeyViolation:
        print("[metrics] a value was not kept: its metric or file is gone", flush=True)


def run_of(space, metric_version_id, dataset_version_id, period: str, complete_to: date) -> Optional[Run]:
    with database.transaction(space) as conn:
        row = conn.execute("SELECT metric_version_id, dataset_version_id, dataset_id, period, complete_to, problem, without_date, open_rows FROM metric_runs "
                           "WHERE metric_version_id = %s AND dataset_version_id = %s AND period = %s AND complete_to = %s AND workspace_id = %s",
                           (metric_version_id, dataset_version_id, period, complete_to, str(space))).fetchone()
    return Run(*row) if row else None


def values_of(space, run: Run) -> list[tuple[date, Optional[float], int]]:
    """(start of the period, value, rows), the first period first."""
    with database.transaction(space) as conn:
        return conn.execute("SELECT period_start, value, rows_used FROM metric_values WHERE metric_version_id = %s AND dataset_version_id = %s AND period = %s AND complete_to = %s AND workspace_id = %s "
                            "ORDER BY period_start", (run.metric_version_id, run.dataset_version_id, run.period, run.complete_to, str(space))).fetchall()
