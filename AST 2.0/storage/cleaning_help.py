"""
cleaning_help.py - the rows of what the AI suggested for a layout (migration 0047). What they mean is in data_cleaning/clean_ai.py.

    get(space, layout)                       Help, or None: nobody asked yet
    pairs(space, dataset id)                 the pairs of values that were suggested for this dataset
    claim(space, layout, dataset id)         True for exactly one caller, right before the call is made
    end(space, layout, state, suggestion)    "done", "failed", or "free" when nothing was sent after all
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import NamedTuple, Optional

from storage import database


class Help(NamedTuple):
    state: str
    suggestion: dict
    asked_at: datetime


def get(space, layout: str) -> Optional[Help]:
    with database.transaction(space) as conn:
        row = conn.execute("SELECT state, suggestion, asked_at FROM cleaning_help WHERE workspace_id = %s AND layout = %s", (str(space), layout)).fetchone()
    return Help(*row) if row else None


def pairs(space, dataset_id) -> list:
    with database.transaction(space) as conn:
        rows = conn.execute("SELECT suggestion -> 'pairs' FROM cleaning_help WHERE workspace_id = %s AND dataset_id = %s AND state = 'done' ORDER BY asked_at, layout", (str(space), dataset_id)).fetchall()
    return [p for (found,) in rows for p in found or ()]


def claim(space, layout: str, dataset_id) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("INSERT INTO cleaning_help (workspace_id, layout, dataset_id) VALUES (%s, %s, %s) ON CONFLICT (workspace_id, layout) DO UPDATE SET state = 'asking', dataset_id = EXCLUDED.dataset_id "
                            "WHERE cleaning_help.state = 'free' RETURNING 1", (str(space), layout, dataset_id)).fetchone() is not None


def end(space, layout: str, state: str, suggestion: Optional[dict] = None) -> None:
    with database.transaction(space) as conn:
        conn.execute("UPDATE cleaning_help SET state = %s, suggestion = %s::jsonb WHERE workspace_id = %s AND layout = %s AND state = 'asking'",
                     (state, json.dumps(suggestion or {}, ensure_ascii=False).replace("\\u0000", ""), str(space), layout))
