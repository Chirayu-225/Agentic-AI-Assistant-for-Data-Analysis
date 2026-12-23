"""
workspaces.py - which workspace a request is for. The browser names one, but that is only a wish: whether the signed-in person is a
member, and in which role, is looked up in the database for each request, and again by the row rules in each transaction.

    enter(user id, wished id or "")     the workspace with this person's role. "": the personal one
    NoSuchWorkspace                     not a member, being deleted, or never existed: the answer is the same
"""
from __future__ import annotations

from storage import database
from storage.space import Person, Space, personal


class NoSuchWorkspace(Exception):
    """str(e) is written for the user."""

    def __init__(self):
        super().__init__("This workspace is not available. Choose another one.")


def enter(user_id, wished: str = "") -> Space:
    me = Person(user_id)
    if not wished or wished.strip().lower() == str(me):
        return personal(me)
    try:
        asked = Space(wished.strip(), me, "viewer")         # the least, until the database has said more
    except ValueError:
        raise NoSuchWorkspace() from None
    with database.transaction(asked) as conn:
        role = conn.execute("SELECT ast_workspace_role()").fetchone()[0]
    if role is None:
        raise NoSuchWorkspace()
    return Space(asked, me, role)
