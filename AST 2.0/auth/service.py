"""
service.py - signing in, signing out, and finding out who a request is from. api.py's routes call only this module.

What went wrong is written to the audit log under the user's random audit name; the user reads one plain sentence, the
same for every way a session can be invalid. No email, token or session id is ever logged.
"""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from audit import audit_log
from auth import accounts, assertion, outside_tokens, sessions, usage
from auth.sessions import User
from storage import database
from storage.space import Person

SIGNED_OUT = "You have been signed out. Sign in to continue."
NOT_SET_UP = "Sign-in is not set up on this server yet."


class Paused(Exception):
    """An administrator paused the account. str(e) is for the user."""
    def __init__(self):
        super().__init__(accounts.PAUSED)


class NotSignedIn(Exception):
    """str(e) is SIGNED_OUT."""

    def __init__(self):
        super().__init__(SIGNED_OUT)


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")      # "true" is not true, and nothing unexpected is ignored


class ProviderEmail(_Strict):
    email: str = Field(max_length=400)
    verified: bool
    primary: bool = False


class SignInRequest(_Strict):
    """What the provider said about the person, unjudged."""
    provider: str = Field(pattern="^(google|github)$")
    providerAccountId: str = Field(min_length=1, max_length=255)
    displayName: str = Field(default="", max_length=1000)
    emails: list[ProviderEmail] = Field(max_length=100)


def _refused(reason: str) -> NotSignedIn:
    audit_log.record("auth_refused", reason=reason)
    return NotSignedIn()


def current_user(token: str, path: str) -> User:
    """The signed-in user, or NotSignedIn. Also raises assertion.NotConfigured and database.DatabaseUnavailable."""
    try:
        user_id, session_id = assertion.user_and_session(token, path)
    except assertion.Refused as e:
        raise _refused(e.reason) from None
    with database.transaction() as conn:
        user, why = sessions.check(conn, session_id, user_id)
    if why == sessions.PAUSED:
        raise Paused()
    if user is None:
        raise _refused(why)
    audit_log.bind(actor=str(user.audit_actor))
    return user


def audit_actor(user_id: str) -> str | None:
    """The random id under which this user is named in the audit entries."""
    with database.transaction() as conn:
        return accounts.audit_actor(conn, user_id)


def read_sign_in(token: str, path: str, body: bytes) -> SignInRequest:
    """Checks the token against the body before anything in the body is believed."""
    try:
        assertion.check_sign_in(token, path, body)
        return SignInRequest.model_validate_json(body)
    except assertion.Refused as e:
        raise _refused(e.reason) from None
    except ValidationError:
        raise _refused("sign_in_body") from None


def sign_in(req: SignInRequest) -> dict:
    emails = [accounts.Email(e.email, e.verified, e.primary) for e in req.emails]
    try:
        with database.transaction() as conn:
            done = accounts.sign_in(conn, req.provider, req.providerAccountId, req.displayName, emails)
            session_id = sessions.open_session(conn, done.user_id, req.provider)
    except accounts.SignInRefused as e:
        audit_log.record("sign_in_refused", provider=req.provider, reason=e.code)
        return {"success": False, "code": e.code, "error": str(e)}
    audit_log.record("sign_in", provider=req.provider, outcome=done.outcome, actor=str(done.audit_actor))
    return {"success": True, "userId": str(done.user_id), "sessionId": session_id,
            "idleSeconds": int(sessions.IDLE.total_seconds()), "longestSeconds": int(sessions.LONGEST.total_seconds())}


def sign_out(user: User, everywhere: bool) -> dict:
    """Everywhere: the access of AI programs outside of the app ends too."""
    with database.transaction(Person(user.id)) as conn:
        ended = sessions.end(conn, user, everywhere)
        tokens = outside_tokens.end_all(conn) if everywhere else []
    outside_tokens.noted(tokens)
    audit_log.record("sign_out", everywhere=everywhere, sessions=ended)
    return {"success": True, "sessionsEnded": ended}


def profile(user: User) -> dict:
    with database.transaction(Person(user.id)) as conn:
        rows = conn.execute("SELECT provider, email, linked_at FROM identities WHERE user_id = %s ORDER BY linked_at, provider", (user.id,)).fetchall()
        calls, limit = usage.today(conn, user.id)
    return {"success": True, "email": user.email, "displayName": user.display_name, "isAdmin": user.is_admin,
            "aiCalls": {"used": calls, "limit": limit},
            "providers": [{"provider": p, "email": e, "linkedAt": at.isoformat(timespec="seconds")} for p, e, at in rows]}
