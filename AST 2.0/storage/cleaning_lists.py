"""
cleaning_lists.py - the rows of which operations made a version of a dataset (migration 0043). What they mean is in data_cleaning/clean_versions.py.

    add(conn, space, dataset id, version id, ...)    in the transaction that saves the version
    get(space, dataset id, version id)               None: the version was made before there were lists, or it is the original file
"""
from __future__ import annotations

import json
from typing import NamedTuple, Optional

from storage import database


class Kept(NamedTuple):
    raw_sha256: str
    engine: int
    digest: str
    ops: list                   # of dicts, as clean_ops.Op.to_dict() gives them
    effects: dict               # {op id: dict}
    decided: bool = True        # whether somebody decided something in it, or it holds automatic steps only
    answers: dict = {}          # {question: choice} that the list follows from


def add(conn, space, dataset_id, version_id, kept: Kept, checked: str) -> None:
    """When the version is one that is there already, it has the same list. Only the answers can be more: one that changes no cell gives no new version."""
    new = conn.execute("INSERT INTO cleaning_lists (version_id, dataset_id, workspace_id, raw_sha256, engine, digest, ops, effects, checked, decided, answers) "
                 "VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s, %s::jsonb) ON CONFLICT (version_id) DO NOTHING RETURNING 1",
                 (version_id, dataset_id, str(space), kept.raw_sha256, kept.engine, kept.digest, json.dumps(kept.ops, ensure_ascii=False), json.dumps(kept.effects), checked, kept.decided, json.dumps(kept.answers))).fetchone()
    if new is None:
        conn.execute("UPDATE cleaning_lists SET answers = %s::jsonb WHERE workspace_id = %s AND version_id = %s AND digest = %s AND answers <> %s::jsonb",
                     (json.dumps(kept.answers), str(space), version_id, kept.digest, json.dumps(kept.answers)))


def get(space, dataset_id, version_id) -> Optional[Kept]:
    with database.transaction(space) as conn:
        row = conn.execute("SELECT raw_sha256, engine, digest, ops, effects, decided, answers FROM cleaning_lists WHERE workspace_id = %s AND dataset_id = %s AND version_id = %s",
                           (str(space), dataset_id, version_id)).fetchone()
    return Kept(*row) if row else None
