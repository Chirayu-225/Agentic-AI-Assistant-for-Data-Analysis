"""
signing.py - plays the web app: signs the tokens the backend expects. For tests only.
"""
from __future__ import annotations

import hashlib
import json
import time

import jwt

SERVICE_SECRET = "s3cret-for-tests"
KEY = "a-key-used-only-by-the-tests-0123456789"


def token(path: str, key: str = KEY, algorithm: str = "HS256", drop: tuple = (), **claims) -> str:
    now = int(time.time())
    body = {"iss": "ast-web", "aud": "ast-backend", "iat": now, "exp": now + 60, "path": path, **claims}
    return jwt.encode({k: v for k, v in body.items() if k not in drop}, key, algorithm=algorithm)


def headers(path: str, user_id, session_id: str, **changes) -> dict:
    """What the web app sends for a signed-in user."""
    claims = {"sub": str(user_id), "sid": session_id, **changes}
    return {"x-service-secret": SERVICE_SECRET, "x-user-assertion": token(path, **claims)}


def sign_in_call(body: dict, path: str = "/auth/sign-in", **changes) -> tuple[bytes, dict]:
    """(raw body, headers) of a sign-in report."""
    raw = json.dumps(body).encode()
    claims = {"aud": "ast-backend-sign-in", "body": hashlib.sha256(raw).hexdigest(), **changes}
    return raw, {"x-service-secret": SERVICE_SECRET, "content-type": "application/json", "x-user-assertion": token(path, **claims)}
