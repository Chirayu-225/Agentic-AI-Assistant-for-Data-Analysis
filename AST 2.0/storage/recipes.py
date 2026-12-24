"""
recipes.py - the rows of the recipes of regular tables (migration 0045). What they mean is in data_cleaning/clean_recipe.py.

    newest(space, feed id)                     None: this regular table has none
    add(space, feed id, ...) -> bool           a new version, when it says something else. False: this person may not change it
    changed(space, feed id)                    other answers than when the current file arrived
    feeds_of(space, dataset id)                [(feed id, "held" or "current", complete to)] of a file
"""
from __future__ import annotations

import json
from typing import NamedTuple, Optional

from storage import database


class Recipe(NamedTuple):
    version: int
    engine: int
    answers: list               # of {"rule", "column", "detail", "choice"}
    expected: dict              # {"columns": [...]}


def _newest(conn, space, feed_id) -> Optional[Recipe]:
    row = conn.execute("SELECT version_no, engine, answers, expected FROM feed_recipes WHERE feed_id = %s AND workspace_id = %s ORDER BY version_no DESC LIMIT 1", (feed_id, str(space))).fetchone()
    return Recipe(*row) if row else None


def newest(space, feed_id) -> Optional[Recipe]:
    with database.transaction(space) as conn:
        return _newest(conn, space, feed_id)


def add(space, feed_id, engine: int, answers: list, expected: dict) -> bool:
    with database.transaction(space) as conn:
        if not conn.execute("SELECT ast_recipe_right(%s)", (feed_id,)).fetchone()[0]:
            return False
        conn.execute("SELECT 1 FROM feeds WHERE id = %s AND workspace_id = %s FOR UPDATE", (feed_id, str(space)))
        now = _newest(conn, space, feed_id)
        if now is not None and (now.engine, now.answers, now.expected) == (engine, json.loads(json.dumps(answers)), json.loads(json.dumps(expected))):
            return True
        conn.execute("INSERT INTO feed_recipes (feed_id, workspace_id, version_no, engine, answers, expected) VALUES (%s, %s, %s, %s, %s::jsonb, %s::jsonb)",
                     (feed_id, str(space), now.version + 1 if now else 1, engine, json.dumps(answers, ensure_ascii=False), json.dumps(expected, ensure_ascii=False)))
        return True


def changed(space, feed_id) -> bool:
    """Whether the answers of the recipe are other ones than when the current file arrived: the files before were cleaned with those."""
    with database.transaction(space) as conn:
        rows = conn.execute("SELECT answers, created_at <= coalesce((SELECT max(added_at) FROM feed_files WHERE feed_id = %s AND workspace_id = %s AND state = 'current'), '-infinity') "
                            "FROM feed_recipes WHERE feed_id = %s AND workspace_id = %s ORDER BY version_no", (feed_id, str(space), feed_id, str(space))).fetchall()
    plain = [[{k: v for k, v in a.items() if k != "share"} for a in answers] for answers, _ in rows]
    before = [a for a, (_, old) in zip(plain, rows) if old]
    return bool(before) and plain[-1] != before[-1]


def feeds_of(space, dataset_id) -> list:
    with database.transaction(space) as conn:
        return conn.execute("SELECT feed_id, state, complete_to FROM feed_files WHERE workspace_id = %s AND dataset_id = %s AND state IN ('held', 'current') ORDER BY added_at",
                            (str(space), dataset_id)).fetchall()
