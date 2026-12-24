"""
cleaning_states.py - the rows of what cleaning found in a version of a dataset (migration 0042). What it means is in data_cleaning/notice.py.

    get(space, dataset id, version id, engine)      None: nobody looked yet
    keep(space, dataset id, version id, engine, state)

A version is never changed, so neither is its row. The version id is None for the file as it came.
"""
from __future__ import annotations

import json
from typing import Optional

from storage import database


def get(space, dataset_id, version_id, engine: int) -> Optional[dict]:
    with database.transaction(space) as conn:
        row = conn.execute("SELECT state FROM cleaning_states WHERE workspace_id = %s AND dataset_id = %s AND version_id IS NOT DISTINCT FROM %s AND engine = %s",
                           (str(space), dataset_id, version_id, engine)).fetchone()
    return row[0] if row else None


def keep(space, dataset_id, version_id, engine: int, state: dict) -> None:
    """Does nothing when it is there, or when the dataset was deleted meanwhile."""
    import psycopg
    try:
        with database.transaction(space) as conn:
            conn.execute("INSERT INTO cleaning_states (workspace_id, dataset_id, version_id, engine, state) VALUES (%s, %s, %s, %s, %s::jsonb) ON CONFLICT DO NOTHING",
                         (str(space), dataset_id, version_id, engine, json.dumps(state, ensure_ascii=False).replace("\\u0000", "")))
    except (psycopg.errors.ForeignKeyViolation, psycopg.errors.InsufficientPrivilege):
        pass
