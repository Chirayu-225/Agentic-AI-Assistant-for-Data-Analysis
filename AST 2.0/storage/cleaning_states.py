"""
cleaning_states.py - the rows of what cleaning found in a version of a dataset (migration 0042). What it means is in data_cleaning/notice.py.

    get(space, dataset id, version id, engine)      None: nobody looked yet
    of_current(space, engine)                       {dataset id: the state of the version that is used now}, for those that somebody looked at
    keep(space, dataset id, version id, engine, state)

A version is never changed, so neither is its row. The version id is None for the file as it came.
"""
from __future__ import annotations

import json
from typing import Optional

from storage import database
from storage.versions import ORIGINAL


def get(space, dataset_id, version_id, engine: int) -> Optional[dict]:
    with database.transaction(space) as conn:
        row = conn.execute("SELECT state FROM cleaning_states WHERE workspace_id = %s AND dataset_id = %s AND version_id IS NOT DISTINCT FROM %s AND engine = %s",
                           (str(space), dataset_id, version_id, engine)).fetchone()
    return row[0] if row else None


def of_current(space, engine: int) -> dict:
    with database.transaction(space) as conn:
        return {str(i): state for i, state in conn.execute(
            "SELECT s.dataset_id, s.state FROM cleaning_states s JOIN datasets d ON d.id = s.dataset_id AND d.workspace_id = s.workspace_id LEFT JOIN dataset_versions v ON v.id = d.current_version_id "
            "WHERE s.workspace_id = %s AND s.engine = %s AND s.version_id IS NOT DISTINCT FROM CASE WHEN v.kind = %s THEN NULL ELSE d.current_version_id END", (str(space), engine, ORIGINAL)).fetchall()}


def keep(space, dataset_id, version_id, engine: int, state: dict) -> None:
    """Does nothing when it is there, or when the dataset was deleted meanwhile."""
    import psycopg
    try:
        with database.transaction(space) as conn:
            conn.execute("INSERT INTO cleaning_states (workspace_id, dataset_id, version_id, engine, state) VALUES (%s, %s, %s, %s, %s::jsonb) ON CONFLICT DO NOTHING",
                         (str(space), dataset_id, version_id, engine, json.dumps(state, ensure_ascii=False).replace("\\u0000", "")))
    except (psycopg.errors.ForeignKeyViolation, psycopg.errors.InsufficientPrivilege):
        pass
