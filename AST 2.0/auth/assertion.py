"""
assertion.py - checks the token with which the web app says which user a request is for (X-User-Assertion).

The shared service secret proves that the web app is calling. This token, signed with a key of its own
(AUTH_ASSERTION_SECRET, HS256), names the user and the session, and is good for one backend path and 60 seconds.

A sign-in has no user yet. Its token is made for a separate audience and carries the SHA-256 of the request body, so it
cannot be used for anything else and the provider's answer cannot be changed on the way.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import uuid

ISSUER = "ast-web"
AUDIENCE = "ast-backend"
SIGN_IN_AUDIENCE = "ast-backend-sign-in"
LIFETIME_S = 60
_CLOCK_SLACK_S = 2
MIN_KEY_LENGTH = 32


class Refused(Exception):
    """The token is not acceptable. `reason` is for the audit log, never for the user."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class NotConfigured(Exception):
    """AUTH_ASSERTION_SECRET is missing or too short to be safe."""


def _key() -> str:
    key = os.environ.get("AUTH_ASSERTION_SECRET", "")
    if len(key) < MIN_KEY_LENGTH:
        raise NotConfigured()
    return key


def _claims(token: str, path: str, audience: str) -> dict:
    import jwt
    key = _key()
    if not token:
        raise Refused("no_assertion")
    try:
        claims = jwt.decode(token, key, algorithms=["HS256"], audience=audience, issuer=ISSUER, leeway=_CLOCK_SLACK_S,
                            options={"require": ["iss", "aud", "iat", "exp", "path"], "strict_aud": True})
    except jwt.ExpiredSignatureError:
        raise Refused("assertion_expired") from None
    except jwt.PyJWTError as e:
        raise Refused("assertion_invalid:" + type(e).__name__) from None
    # The web app signs for 60 seconds. A longer life would mean someone else made the token, or a mistake did.
    if not 0 < claims["exp"] - claims["iat"] <= LIFETIME_S:
        raise Refused("assertion_lifetime")
    if not isinstance(claims["path"], str) or not hmac.compare_digest(claims["path"].encode(), path.encode()):
        raise Refused("assertion_path")
    return claims


def user_and_session(token: str, path: str) -> tuple[uuid.UUID, str]:
    claims = _claims(token, path, AUDIENCE)
    sub, sid = claims.get("sub"), claims.get("sid")
    try:
        user_id = uuid.UUID(sub)
    except (TypeError, ValueError, AttributeError):
        raise Refused("assertion_user") from None
    if not isinstance(sid, str) or not 20 <= len(sid) <= 200:
        raise Refused("assertion_session")
    return user_id, sid


def check_sign_in(token: str, path: str, body: bytes) -> None:
    claims = _claims(token, path, SIGN_IN_AUDIENCE)
    if not hmac.compare_digest(str(claims.get("body", "")).encode(), hashlib.sha256(body).hexdigest().encode()):
        raise Refused("assertion_body")
