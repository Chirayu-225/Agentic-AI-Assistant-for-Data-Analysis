"""
given_outside.py - what is known about people in files that belong together, and what AI programs outside of this app were given of them (migration 0041).

    about(space, dataset)                        what is known from this file and the ones it belongs together with
    looked(space, dataset, found)                the app looked for private columns in this version and found these
    not_looked(space, dataset)                   the files that belong together with it in which nobody looked yet
    first(space, dataset, take)                  whether this file, in this version, may give figures about people. take: it is asked now
    columns(space, dataset, figure, allowed)     which of these columns may still split this figure. All names as SHA-256
    counts_closed(space)                         files about people that belong to a regular table: not even their number of rows.
                                                 Also while nobody looked at a version of one of them
    own_words(space)                             whether the workspace has names of its own, of metrics, dashboards or remembered words
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Iterable

from storage import database, datasets

YES, OTHER, CHANGED, NOBODY = "yes", "other", "changed", "nobody"


@dataclass(frozen=True)
class About:
    known: frozenset                # private columns, as SHA-256 of their names
    from_people: bool               # made from a file about people
    in_table: bool                  # belongs to a regular table


def _version(dataset: datasets.Dataset) -> str:
    return "original" if dataset.version is None or dataset.version.is_original else str(dataset.version.id)


def _exact(name) -> str:
    """Two columns whose names differ in a space or a capital letter only are two columns here."""
    return hashlib.sha256(str(name).encode("utf-8", "replace")).hexdigest()


def about(space, dataset_id) -> About:
    with database.transaction(space) as conn:
        row = conn.execute("SELECT known_private, from_people, in_table FROM datasets WHERE id = %s AND workspace_id = %s", (dataset_id, str(space))).fetchone()
    return About(frozenset(row[0]), row[1], row[2]) if row else About(frozenset(), True, True)


def looked(space, dataset: datasets.Dataset, found: Iterable[str]) -> None:
    """`found` as security/private_columns.names_hash() writes them."""
    with database.transaction(space) as conn:
        conn.execute("SELECT ast_looked_at(%s, %s, %s)", (dataset.id, _version(dataset), sorted(set(found))))


def not_looked(space, dataset_id) -> list[str]:
    with database.transaction(space) as conn:
        return [str(i) for (i,) in conn.execute("SELECT ast_not_looked_at(%s)", (dataset_id,))]


def first(space, dataset: datasets.Dataset, take: bool = False) -> str:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_outside_first(%s, %s, %s)", (dataset.id, _version(dataset), take)).fetchone()[0]


def columns(space, dataset: datasets.Dataset, figure, allowed: list) -> list:
    """`figure`: a column, or None for the number of rows."""
    with database.transaction(space) as conn:
        left = set(conn.execute("SELECT ast_outside_columns(%s, %s, %s, %s)", (dataset.id, _version(dataset), "" if figure is None else _exact(figure), [_exact(c) for c in allowed])).fetchone()[0])
    return [c for c in allowed if _exact(c) in left]


def counts_closed(space) -> set[str]:
    with database.transaction(space) as conn:
        return {str(i) for (i,) in conn.execute("""SELECT d.id FROM datasets d WHERE d.workspace_id = %s AND (d.from_people OR d.in_table AND (d.known_private <> '{}'
            OR EXISTS (SELECT 1 FROM datasets o WHERE o.family = d.family AND o.workspace_id = d.workspace_id AND o.looked_at IS DISTINCT FROM ast_version_now(o.id))))""", (str(space),))}


def own_words(space) -> bool:
    with database.transaction(space) as conn:
        row = conn.execute("SELECT own_words FROM workspaces WHERE id = %s", (str(space),)).fetchone()
    return row is None or row[0]
