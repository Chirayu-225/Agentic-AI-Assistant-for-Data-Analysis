"""
outside_tokens.py - access tokens for AI programs outside of this app (docs/design/mcp-a2a.md, section 6).

    make(space, name, rights, days)    a new token for this person in this workspace. Its text is given once and is not kept
    mine(person)                       the active ones, without their text
    end(person, id)                    ends one, at once
    caller(token)                      who comes with it. NotAccepted, in the same words for every reason
    count(caller, rows, most)          an answered call

A token belongs to one person and one workspace, and never gives more than that person may do there now: the role is read at each
call. It ends after its days, when the person ends it or signs out everywhere, when they leave the workspace, when an owner
switches outside programs off, and with the account. Only its SHA-256 is stored. It is never logged.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from dataclasses import dataclass

from audit import audit_log
from storage import database
from storage.space import Person, Space

READ, COMPUTE, DOCUMENTS = "read", "compute", "documents"
RIGHTS = (READ, COMPUTE, DOCUMENTS)
DAYS, LONGEST_DAYS, MOST = 30, 90, 5
BEGINNING = "ast_out_"
_FORM = re.compile(re.escape(BEGINNING) + r"[A-Za-z0-9_-]{43}")
NOT_ACCEPTED = "This access token is not valid any more. Make a new one on the Account page of the app."
_WHY = {
    "switched off": "Outside AI programs are switched off for this workspace. An owner can allow them on the Privacy page.",
    "viewer": "You are a viewer in this workspace, so a program of yours cannot run calculations in it.",
    "too many": f"You have {MOST} access tokens. End one of them first.",
    "days": f"An access token is valid for 1 to {LONGEST_DAYS} days.",
}


class Refused(RuntimeError):
    """No token was made. str(e) is for the user."""


class NotAccepted(RuntimeError):
    """str(e) is NOT_ACCEPTED, whatever the reason was."""

    def __init__(self):
        super().__init__(NOT_ACCEPTED)


@dataclass(frozen=True)
class Caller:
    token_id: str
    name: str
    space: Space
    rights: frozenset


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def make(space: Space, name: str, rights: list[str], days: int = DAYS) -> dict:
    name = " ".join("".join(c if c.isprintable() else " " for c in name).split())
    if not 1 <= len(name) <= 60:
        raise Refused("Give the program a name of at most 60 letters.")
    rights = [r for r in RIGHTS if r in rights]
    if not rights:
        raise Refused("Choose what the program may do.")
    token = BEGINNING + secrets.token_urlsafe(32)
    with database.transaction(space) as conn:
        how, token_id, until = conn.execute("SELECT how, id, expires_at FROM ast_make_outside_token(%s, %s, %s, %s)", (_hash(token), name, rights, days)).fetchone()
    if how != "done":
        raise Refused(_WHY.get(how, "This access token could not be made."))
    audit_log.record("outside_token_made", token_id=str(token_id), kinds=rights, program=name)
    return {"id": str(token_id), "token": token, "expiresAt": until.isoformat(timespec="seconds")}


def mine(person: Person) -> list[dict]:
    with database.transaction(person) as conn:
        rows = conn.execute("SELECT id, name, workspace, team, rights, created_at, expires_at, last_used_at FROM ast_my_outside_tokens()").fetchall()
    day = lambda at: at.isoformat(timespec="seconds") if at else None
    return [{"id": str(i), "name": name, "workspace": str(w), "team": team, "rights": rights, "createdAt": day(made), "expiresAt": day(until), "lastUsedAt": day(used)}
            for i, name, w, team, rights, made, until, used in rows]


def end(person: Person, token_id: str) -> bool:
    if not re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", token_id.lower()):
        return False
    with database.transaction(person) as conn:
        ended = conn.execute("SELECT id, name FROM ast_end_outside_tokens(%s)", (token_id,)).fetchall()
    noted(ended)
    return bool(ended)


def end_all(conn) -> list:
    """Every token of the person of this transaction. The caller notes them, once the transaction is through: noted(...)."""
    return conn.execute("SELECT id, name FROM ast_end_outside_tokens(NULL)").fetchall()


def noted(ended: list) -> None:
    for token_id, name in ended:
        audit_log.record("outside_token_ended", token_id=str(token_id), program=name)


def count(who: Caller, rows: int, most: int) -> str:
    """One answered call and its lines, right before it leaves. done; rows: more than `most` today; gone: the token ended meanwhile."""
    with database.transaction(who.space) as conn:
        return conn.execute("SELECT ast_count_outside(%s, %s, %s)", (who.token_id, rows, most)).fetchone()[0]


def caller(token: str) -> Caller:
    """Asked at every call, so an end, a new role and the owner's switch count at once."""
    row = None
    if _FORM.fullmatch(token):
        with database.transaction() as conn:
            row = conn.execute("SELECT state, id, name, person, workspace, role, rights, actor FROM ast_outside_token(%s)", (_hash(token),)).fetchone()
    if row:
        audit_log.bind(actor=str(row[7]))
    if row is None or row[0] != "good":
        audit_log.record("outside_refused", reason="unknown_token" if row is None else row[0], token_id=str(row[1]) if row else None)
        raise NotAccepted()
    _, token_id, name, person, workspace, role, rights, _ = row
    space = Space(workspace, Person(person), role)
    if space.team:                          # an entry names a team only. The personal workspace has the id of its person, which is in no entry
        audit_log.bind(workspace_id=str(space))
    return Caller(str(token_id), name, space, frozenset(rights))
