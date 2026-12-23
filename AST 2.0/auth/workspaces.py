"""
workspaces.py - which workspace a request is for. The browser names one, but that is only a wish: whether the signed-in person is a
member, and in which role, is looked up in the database for each request, and again by the row rules in each transaction.

    enter(user id, wished id or "")     the workspace with this person's role. "": the personal one
    NoSuchWorkspace                     not a member, being deleted, or never existed: the answer is the same
    mine(person), create, answer        the teams of a person, and the invitations to them
    about(space), rename, invite, withdraw, set_role, remove, names       the open team; Refused says why something was not done
"""
from __future__ import annotations

import uuid
from typing import Optional

from auth import accounts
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


# ── teams ────────────────────────────────────────────────────────────────────
# The rules are in the database (0013, 0014): who may do what, the last owner, and who sees an invitation. Here they get their words.

class Refused(Exception):
    """str(e) is written for the user."""


_WHY = {
    "not allowed": "Only an owner of this team can do that.",
    "last owner": "A team needs an owner. Make somebody else an owner first.",
    "no member": "This person is not in the team any more. Reload the page to see who is.",
    "member": "This person is in the team already.",
    "too many": "There are 50 open invitations. Withdraw one first.",
    "no invitation": "This invitation is not there any more. Reload the page.",
}
PERSONAL = "Your personal workspace cannot be shared. Create a team for that."
NO_INVITATION = "This invitation is not open any more. Ask for a new one."
FORMER = "a former member"


def _iso(when) -> str:
    return when.isoformat(timespec="seconds")


def _uuid(value) -> str:
    """An id from the browser. One that is none gets the same answer as one that is unknown."""
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return str(uuid.UUID(int=0))


def _name(name: str) -> str:
    name = " ".join("".join(c for c in name if c.isprintable()).split())
    if not 1 <= len(name) <= 80:
        raise Refused("Give the team a name of 1 to 80 characters.")
    return name


def _team(space: Space, sql: str, *values) -> None:
    """Runs one of the functions that change a team, and says why when it did nothing."""
    if not space.team:
        raise Refused(PERSONAL)
    with database.transaction(space) as conn:
        how = conn.execute(sql, values).fetchone()[0]
    if how != "done":
        raise Refused(_WHY[how])


def mine(person: Person) -> dict:
    """The workspaces of a person, the personal one first, and the invitations to their verified addresses."""
    with database.transaction(person) as conn:
        found = conn.execute("SELECT w.id, w.name, w.kind, m.role FROM workspaces w JOIN workspace_members m ON m.workspace_id = w.id AND m.user_id = %s "
                             "WHERE NOT w.erasing ORDER BY w.kind, lower(w.name), w.id", (person,)).fetchall()
        asked = conn.execute("SELECT id, team, role, invited_by, expires_at FROM ast_my_invitations()").fetchall()
    return {"workspaces": [{"id": str(i), "name": name, "kind": kind, "role": role} for i, name, kind, role in found],
            "invitations": [{"id": str(i), "team": team, "role": role, "invitedBy": by or FORMER, "expiresAt": _iso(ends)} for i, team, role, by, ends in asked]}


def create(person: Person, name: str) -> str:
    name = _name(name)
    with database.transaction(person) as conn:
        made = conn.execute("SELECT ast_make_workspace(%s)", (name,)).fetchone()[0]
    if made is None:
        raise Refused("You own 20 teams already. Delete one, or make somebody else its only owner.")
    return str(made)


def about(space: Space) -> dict:
    """Who is in the open workspace. The open invitations are for its owners only."""
    with database.transaction(space) as conn:
        people = conn.execute("SELECT person, email, role, added_at FROM ast_members()").fetchall()
        asked = conn.execute("SELECT id, email, role, expires_at FROM ast_team_invitations()").fetchall()
        name = conn.execute("SELECT name FROM workspaces WHERE id = %s", (str(space),)).fetchone()
    return {"name": name[0] if name else "", "kind": "team" if space.team else "personal", "role": space.role,
            "members": [{"id": str(i), "email": email, "role": role, "since": _iso(at), "you": str(i) == str(space.person)} for i, email, role, at in people],
            "invitations": [{"id": str(i), "email": email, "role": role, "expiresAt": _iso(ends)} for i, email, role, ends in asked]}


def rename(space: Space, name: str) -> None:
    _team(space, "SELECT ast_rename_workspace(%s)", _name(name))


def invite(space: Space, email: str, role: str) -> None:
    address = accounts.normal_address(email)
    if address is None:
        raise Refused("This is not an email address.")
    _team(space, "SELECT ast_invite(%s, %s)", address, role)


def withdraw(space: Space, invitation: str) -> None:
    _team(space, "SELECT ast_withdraw_invitation(%s)", _uuid(invitation))


def set_role(space: Space, person: str, role: str) -> None:
    _team(space, "SELECT ast_set_role(%s, %s)", _uuid(person), role)


def remove(space: Space, person: str) -> None:
    """An owner removes somebody, or a member leaves."""
    _team(space, "SELECT ast_remove_member(%s)", _uuid(person))


def answer(person: Person, invitation: str, yes: bool) -> Optional[str]:
    """The id of the team after a yes."""
    with database.transaction(person) as conn:
        done, team = conn.execute("SELECT answered, workspace FROM ast_answer_invitation(%s, %s)", (_uuid(invitation), yes)).fetchone()
    if not done:
        raise Refused(NO_INVITATION)
    return str(team) if team else None


def names(space: Space) -> dict[str, str]:
    """What people are called in this team. Whoever is not in it (any more) is FORMER."""
    with database.transaction(space) as conn:
        return {str(i): email for i, email in conn.execute("SELECT person, email FROM ast_members()").fetchall()}
