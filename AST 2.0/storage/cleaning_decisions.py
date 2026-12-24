"""
cleaning_decisions.py - the rows of what waits for a decision about cleaning, and of what was decided (migration 0044).

    right(conn or None, space, dataset id)       "" when this person may not decide, else by which right. The database works it out
    decided(space, dataset id)                   {question: choice}, the newest of each
    shown(space, dataset id, cards)              keeps what a page showed, when it is new. A decision can only name the newest card of its question
    decide(conn, space, dataset id, [...])       in the transaction that makes the version. The database refuses a card that is not the newest one
"""
from __future__ import annotations

import hashlib
from contextlib import nullcontext
from typing import NamedTuple

from storage import database


OPEN = "open"                   # not decided any more: after going back to a version from before the decision
GONE = "gone"                   # the rule of a question that is not asked any more
STOPPED = "stopped"             # the name of the row that says that the check stopped a cleaning


class Shown(NamedTuple):
    question: str
    rule: str
    column: str
    touched: int
    digest: str
    waits: bool = False


def _in(conn, space):
    return database.transaction(space) if conn is None else nullcontext(conn)


def right(conn, space, dataset_id) -> str:
    with _in(conn, space) as c:
        return c.execute("SELECT ast_cleaning_right(%s)", (dataset_id,)).fetchone()[0]


def decided(space, dataset_id, conn=None, by_people: bool = False) -> dict:
    """`by_people`: without the answers that a recipe gave."""
    with _in(conn, space) as c:
        rows = c.execute("SELECT DISTINCT ON (question) question, choice, recipe FROM cleaning_decisions WHERE workspace_id = %s AND dataset_id = %s ORDER BY question, id DESC",
                         (str(space), dataset_id)).fetchall()
    return {q: c for q, c, recipe in rows if c != OPEN and not (by_people and recipe)}


def recipe_of(space, dataset_id) -> int | None:
    """The version of the recipe that cleaned this file, if one did."""
    with database.transaction(space) as c:
        return c.execute("SELECT max(recipe) FROM cleaning_decisions WHERE workspace_id = %s AND dataset_id = %s", (str(space), dataset_id)).fetchone()[0]


def last(space, dataset_id) -> dict:
    """{question: (who, when, by which right)} of the newest decision of each."""
    with database.transaction(space) as c:
        rows = c.execute("SELECT DISTINCT ON (question) question, created_by, created_at, right_of FROM cleaning_decisions WHERE workspace_id = %s AND dataset_id = %s ORDER BY question, id DESC",
                         (str(space), dataset_id)).fetchall()
    return {q: (who, when, by) for q, who, when, by in rows}


def shown(space, dataset_id, cards: list, engine: int, every: bool = False) -> None:
    """`every`: these are all cards that there are. A question that waited and is not among them does not wait any more."""
    if not (cards or every) or not getattr(space, "may_change", False):
        return
    with database.transaction(space) as c:
        c.execute("SELECT 1 FROM datasets WHERE id = %s AND workspace_id = %s FOR UPDATE", (dataset_id, str(space)))          # two pages at once take turns
        known = {q: tuple(x) for q, *x in c.execute("SELECT DISTINCT ON (question) question, digest, waits FROM cleaning_proposals WHERE workspace_id = %s AND dataset_id = %s ORDER BY question, id DESC",
                               (str(space), dataset_id)).fetchall()}
        gone = [Shown(q, GONE, "", 0, _of(GONE)) for q, (_, waited) in known.items() if waited and q not in {x.question for x in cards}] if every else []
        for card in (*cards, *gone):
            if known.get(card.question) != (card.digest, card.waits):
                c.execute("INSERT INTO cleaning_proposals (workspace_id, dataset_id, question, rule, column_name, touched, waits, digest, engine) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                          (str(space), dataset_id, card.question, card.rule, card.column[:1000], card.touched, card.waits, card.digest, engine))


def _of(version_id) -> str:
    return hashlib.sha256(str(version_id or "original").encode()).hexdigest()


def stop(space, dataset_id, version_id, engine: int) -> None:
    """The check stopped a cleaning, so this version stays in use."""
    with database.transaction(space) as c:
        c.execute("INSERT INTO cleaning_proposals (workspace_id, dataset_id, question, rule, column_name, touched, digest, engine) VALUES (%s, %s, %s, %s, '', 0, %s, %s)",
                  (str(space), dataset_id, STOPPED, STOPPED, _of(version_id), engine))


def stopped(space, dataset_id, version_id) -> bool:
    """Whether that was the last thing that happened to this version."""
    with database.transaction(space) as c:
        return c.execute("SELECT coalesce((SELECT p.digest = %s AND p.created_at > coalesce((SELECT max(d.created_at) FROM cleaning_decisions d WHERE d.dataset_id = p.dataset_id), '-infinity') "
                         "FROM cleaning_proposals p WHERE p.workspace_id = %s AND p.dataset_id = %s AND p.question = %s ORDER BY p.id DESC LIMIT 1), false)",
                         (_of(version_id), str(space), dataset_id, STOPPED)).fetchone()[0]


def restore(conn, space, dataset_id, answers: dict, by: str) -> None:
    """The decisions become the ones of an earlier version. “Keep as it is” stays: it changes no table."""
    now = decided(space, dataset_id, conn)
    cards = dict(conn.execute("SELECT DISTINCT ON (question) question, digest FROM cleaning_proposals WHERE workspace_id = %s AND dataset_id = %s ORDER BY question, id DESC",
                              (str(space), dataset_id)).fetchall())
    wanted = {q: answers.get(q, OPEN) for q in {*now, *answers} if q in cards and now.get(q, OPEN) != answers.get(q, OPEN) and not (now.get(q) == "keep" and q not in answers)}
    decide(conn, space, dataset_id, [(q, c, cards[q]) for q, c in sorted(wanted.items())], by)


def decide(conn, space, dataset_id, answers: list, by: str, recipe: int | None = None) -> None:
    """answers: [(question, choice, the digest that was on the screen)]. `recipe`: the version of the recipe that gave them."""
    for question, choice, seen in answers:
        conn.execute("INSERT INTO cleaning_decisions (workspace_id, dataset_id, question, choice, seen, right_of, recipe) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                     (str(space), dataset_id, question, choice, seen, by, recipe))
