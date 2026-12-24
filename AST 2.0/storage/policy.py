"""
policy.py - what a workspace allows to be sent to the AI (docs/design/scale-enterprise.md, section 6).

    read(space)      the policy as it is now. Unreadable when there is none to read: the caller sends nothing

One row for each workspace; a workspace without one has the starting values, which the database gives (ast_policy).
"""
from __future__ import annotations

from dataclasses import dataclass

from storage import database
from storage.space import Space


class Unreadable(RuntimeError):
    pass


@dataclass(frozen=True)
class WorkspacePolicy:
    level: str
    backup: str
    high_risk: str
    viewers_download: bool
    outside: str = "off"            # what AI programs outside of the app may get (outside/leaving.py). Changed by write_outside() only


def read(space: Space) -> WorkspacePolicy:
    with database.transaction(space) as conn:
        row = conn.execute("SELECT level, backup, high_risk, viewers_download, outside_ai FROM ast_policy()").fetchone()
    if row is None:
        raise Unreadable("this person is not in this workspace any more")
    return WorkspacePolicy(*row)


class NotAllowed(RuntimeError):
    """str(e) is written for the user."""


def write(space: Space, new: WorkspacePolicy) -> None:
    """For an owner. It counts from the next text for the AI on."""
    with database.transaction(space) as conn:
        how = conn.execute("SELECT ast_set_policy(%s, %s, %s, %s)", (new.level, new.backup, new.high_risk, new.viewers_download)).fetchone()[0]
    if how != "done":
        raise NotAllowed("Only an owner of this workspace can change this.")


def write_outside(space: Space, outside: str) -> None:
    """For an owner. Allowing more ends every yes to a file whose report says high."""
    with database.transaction(space) as conn:
        how = conn.execute("SELECT ast_set_outside(%s)", (outside,)).fetchone()[0]
    if how != "done":
        raise NotAllowed("Only an owner of this workspace can change this.")


def column_rules(space: Space, dataset_ids: list) -> dict[str, dict[str, bool]]:
    """{dataset: {column: whether it is private}}, for the columns that somebody marked."""
    if not dataset_ids:
        return {}
    with database.transaction(space) as conn:
        rows = conn.execute("SELECT dataset_id, name, private FROM dataset_column_rules WHERE dataset_id = ANY (%s::uuid[])", ([str(i) for i in dataset_ids],)).fetchall()
    out: dict[str, dict[str, bool]] = {}
    for dataset, name, private in rows:
        out.setdefault(str(dataset), {})[name] = private
    return out


def known_private(space: Space, dataset_id) -> frozenset:
    """Of a file of a regular table: what was private in any of its files, as hashes of the names (migration 0041)."""
    with database.transaction(space) as conn:
        row = conn.execute("SELECT known_private FROM datasets WHERE id = %s AND workspace_id = %s", (dataset_id, str(space))).fetchone()
    return frozenset(row[0]) if row else frozenset()


def mark_column(space: Space, dataset_id, name: str, private: bool) -> None:
    """`name` as security/sending.key() writes it."""
    with database.transaction(space) as conn:
        how = conn.execute("SELECT ast_mark_column(%s, %s, %s)", (dataset_id, name, private)).fetchone()[0]
    if how != "done":
        raise NotAllowed({"not allowed": "Viewers cannot change this." if private else "Only an owner can say that a column is not private.",
                          "no dataset": "This dataset is not available. Reload the page to see your list."}.get(how, "Too many columns are marked."))


def personal_data(space: Space, dataset_id) -> str | None:
    """What the report of this dataset says: none, low, medium or high. None: not looked at yet."""
    with database.transaction(space) as conn:
        row = conn.execute("SELECT personal_data FROM datasets WHERE id = %s AND workspace_id = %s", (dataset_id, str(space))).fetchone()
    return row[0] if row else None


def reports(space: Space, dataset_ids: list) -> dict[str, str | None]:
    """The same for several datasets at once."""
    if not dataset_ids:
        return {}
    with database.transaction(space) as conn:
        rows = conn.execute("SELECT id, personal_data FROM datasets WHERE workspace_id = %s AND id = ANY (%s::uuid[])", (str(space), [str(i) for i in dataset_ids])).fetchall()
    return {str(i): level for i, level in rows}


def note_personal_data(space: Space, dataset_id, level: str) -> None:
    with database.transaction(space) as conn:
        conn.execute("SELECT ast_note_personal_data(%s, %s)", (dataset_id, level))


def confirm(space: Space, item_id) -> bool:
    """This person says yes to the AI steps for one dataset or document whose report says high."""
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_confirm_ai(%s)", (item_id,)).fetchone()[0]


def confirmed(space: Space, item_ids) -> bool:
    with database.transaction(space) as conn:
        return conn.execute("SELECT ast_ai_confirmed(%s::uuid[])", (list(item_ids),)).fetchone()[0]
