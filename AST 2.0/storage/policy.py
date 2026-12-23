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


def read(space: Space) -> WorkspacePolicy:
    with database.transaction(space) as conn:
        row = conn.execute("SELECT level, backup, high_risk, viewers_download FROM ast_policy()").fetchone()
    if row is None:
        raise Unreadable("this person is not in this workspace any more")
    return WorkspacePolicy(*row)
