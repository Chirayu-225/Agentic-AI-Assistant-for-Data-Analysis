"""
providers.py - plays Google and GitHub for the sign-in tests, on 127.0.0.1 only.

It is as strict as the real ones are told to be: every request for a code must name the registered callback address and
carry a state and a PKCE challenge (S256), Google's a nonce too, and a code can be exchanged once, with the matching
verifier. Whatever is missing is refused and noted in `problems`.

    stand = Providers("http://localhost:3200")
    stand.google = {"sub": "g1", "name": "Asha", "email": "asha@example.com", "email_verified": True}
    stand.github = {"id": 7, "login": "asha", "emails": [{"email": ..., "verified": True, "primary": True}]}
    stand.answer = "approve" | "cancel" | "wrong nonce" | "wrong key"
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

CLIENT_ID = "test-client"
CLIENT_PASSWORD = "test-client-password"
PUBLIC_EMAIL = "shown-on-the-profile@example.net"      # GitHub's public profile email: must never be used


class Providers:
    def __init__(self, app: str):
        self.app = app
        self.google: dict = {}
        self.github: dict = {}
        self.answer = "approve"
        self.problems: list[str] = []
        self.asked: list[dict] = []                     # the parameters of every request for a code
        self.secrets: list[str] = []                    # every code and token handed out, to look for in logs and cookies
        self._codes: dict[str, dict] = {}
        self._tokens: dict[str, str] = {}
        self._key, self._other = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                url = urlsplit(self.path)
                owner._get(self, url.path, {k: v[0] for k, v in parse_qs(url.query).items()})

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("content-length", 0))).decode()
                owner._token(self, self.path, {k: v[0] for k, v in parse_qs(body).items()})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    # ── answers ───────────────────────────────────────────────────────────
    @staticmethod
    def _json(h, data, status=200):
        raw = json.dumps(data).encode()
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(raw)))
        h.end_headers()
        h.wfile.write(raw)

    def _refuse(self, h, problem, status=400):
        self.problems.append(problem)
        self._json(h, {"error": "invalid_request", "error_description": problem}, status)

    def _secret(self, kind):
        value = f"{kind}-{secrets.token_urlsafe(24)}"
        self.secrets.append(value)
        return value

    def _get(self, h, path, q):
        base = f"{self.url}/google"
        if path == "/google/.well-known/openid-configuration":
            return self._json(h, {
                "issuer": base, "authorization_endpoint": f"{base}/authorize", "token_endpoint": f"{base}/token", "jwks_uri": f"{base}/keys",
                "response_types_supported": ["code"], "subject_types_supported": ["public"], "id_token_signing_alg_values_supported": ["RS256"],
                "code_challenge_methods_supported": ["S256"]})
        if path == "/google/keys":
            key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self._key.public_key()))
            return self._json(h, {"keys": [{**key, "kid": "k1", "use": "sig", "alg": "RS256"}]})
        if path == "/google/authorize":
            return self._code(h, "google", q)
        if path == "/github/login/oauth/authorize":
            return self._code(h, "github", q)
        if path in ("/github/user", "/github/user/emails"):
            scope = self._tokens.get(h.headers.get("Authorization", "").removeprefix("Bearer "))
            if scope is None:
                return self._refuse(h, f"{path} asked without a valid token", 401)
            if path.endswith("/emails"):
                if "user:email" not in scope:
                    return self._refuse(h, "emails asked without the user:email scope", 404)
                return self._json(h, self.github.get("emails", []))
            return self._json(h, {"id": self.github["id"], "login": self.github["login"], "name": self.github.get("name"),
                                  "email": self.github.get("public_email", PUBLIC_EMAIL), "avatar_url": "x"})
        self._json(h, {"error": "not found"}, 404)

    def _code(self, h, provider, q):
        self.asked.append({"provider": provider, **q})
        callback = f"{self.app}/api/auth/callback/{provider}"
        need = {"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": callback, "code_challenge_method": "S256"}
        for name, value in need.items():
            if q.get(name) != value:
                return self._refuse(h, f"{provider}: {name} is {q.get(name)!r}")
        for name in ("state", "code_challenge", *(("nonce",) if provider == "google" else ())):
            if len(q.get(name, "")) < 20:
                return self._refuse(h, f"{provider}: no {name}")
        extra = {"iss": f"{self.url}/github/login/oauth"} if provider == "github" else {}
        if self.answer == "cancel":
            answer = {"error": "access_denied", "error_description": "The user has denied access", "state": q["state"], **extra}
        else:
            code = self._secret("code")
            self._codes[code] = {"provider": provider, **q}
            answer = {"code": code, "state": q["state"], **extra}
        h.send_response(302)
        h.send_header("Location", f"{callback}?{urlencode(answer)}")
        h.send_header("Content-Length", "0")
        h.end_headers()

    def _token(self, h, path, form):
        provider = path.split("/")[1]
        basic = h.headers.get("Authorization", "")
        who = base64.b64decode(basic[6:]).decode().split(":", 1) if basic.startswith("Basic ") else [form.get("client_id"), form.get("client_secret")]
        asked = self._codes.pop(form.get("code", ""), None)
        if who != [CLIENT_ID, CLIENT_PASSWORD]:
            return self._refuse(h, f"{provider}: wrong client", 401)
        if asked is None or asked["provider"] != provider or form.get("redirect_uri") != asked["redirect_uri"]:
            return self._refuse(h, f"{provider}: unknown or used code")
        digest = base64.urlsafe_b64encode(hashlib.sha256(form.get("code_verifier", "").encode()).digest()).rstrip(b"=").decode()
        if digest != asked["code_challenge"]:
            return self._refuse(h, f"{provider}: the PKCE verifier does not match")
        access = self._secret("access")
        self._tokens[access] = asked.get("scope", "")
        out = {"access_token": access, "token_type": "bearer", "scope": asked.get("scope", "")}
        if provider == "google":
            now = int(time.time())
            claims = {"iss": f"{self.url}/google", "aud": CLIENT_ID, "iat": now, "exp": now + 3600, **self.google,
                      "nonce": "x" * 43 if self.answer == "wrong nonce" else asked["nonce"]}
            key = self._other if self.answer == "wrong key" else self._key
            id_token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})
            self.secrets.append(id_token)
            out.update(id_token=id_token, refresh_token=self._secret("refresh"), expires_in=3600)
        self._json(h, out)
