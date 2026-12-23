"""
sessions.py - sign-in sessions: open, check, end.

The session id is random, is handed out once and is stored only as a SHA-256, so the database never holds anything that
could be used to sign in. A session ends after 7 days without use, after 30 days in any case, at sign-out, and when its
account is being deleted. An ended session cannot be opened again.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

IDLE = timedelta(days=7)
LONGEST = timedelta(days=30)
PAUSED = "account_paused"       # an administrator did that. The session stays, for when the account is resumed
_TOUCH = timedelta(minutes=5)      # last_seen is written at most this often, not on every request


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hash(session_id: str) -> str:
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class User:
    """The signed-in user of one request."""
    id: uuid.UUID
    email: str
    display_name: str
    audit_actor: uuid.UUID
    is_admin: bool
    session_hash: str


def open_session(conn, user_id: uuid.UUID, provider: str) -> str:
    session_id, now = secrets.token_urlsafe(32), _now()
    conn.execute("INSERT INTO sessions (id_hash, user_id, provider, created_at, last_seen, expires_at) VALUES (%s, %s, %s, %s, %s, %s)",
                 (_hash(session_id), user_id, provider, now, now, now + LONGEST))
    return session_id


def check(conn, session_id: str, user_id: uuid.UUID) -> tuple[Optional[User], str]:
    """(the user, "") for an active session of exactly this user, else (None, why). The reason is for the audit log."""
    row = conn.execute("SELECT s.last_seen, s.expires_at, s.ended_at, u.id, u.email, u.display_name, u.audit_actor, u.is_admin, u.erasing, u.paused_at "
                       "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.id_hash = %s AND s.user_id = %s",
                       (_hash(session_id), user_id)).fetchone()
    now = _now()
    if row is None:
        return None, "unknown_session"
    last_seen, expires_at, ended_at, uid, email, name, actor, is_admin, erasing, paused_at = row
    why = ("signed_out" if ended_at is not None else "session_expired" if now >= expires_at else
           "session_idle" if now - last_seen >= IDLE else "account_being_deleted" if erasing else PAUSED if paused_at is not None else "")
    if why:
        return None, why
    if now - last_seen >= _TOUCH:
        conn.execute("UPDATE sessions SET last_seen = %s WHERE id_hash = %s", (now, _hash(session_id)))
    return User(uid, email, name, actor, is_admin, _hash(session_id)), ""


def end(conn, user: User, everywhere: bool = False) -> int:
    """Ends this session, or all of the user's. Returns how many were still open."""
    sql = "UPDATE sessions SET ended_at = %s WHERE user_id = %s AND ended_at IS NULL"
    if everywhere:
        return conn.execute(sql, (_now(), user.id)).rowcount
    return conn.execute(sql + " AND id_hash = %s", (_now(), user.id, user.session_hash)).rowcount
