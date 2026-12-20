"""
test_sessions.py - how a request proves which user it is for, through the real /auth/sign-in, /auth/sign-out and /me.

On a throwaway PostgreSQL, with tests/support/signing.py in the place of the web app:
  * signing in gives a session; /me answers for that user only
  * refused, all with the same sentence: no token, altered data, wrong key, another algorithm, wrong path, issuer or
    audience, an expired or long-lived token, a missing claim, another user's session
  * a session ends after 7 days without use, after 30 days in any case, at sign-out, and everywhere at once
  * a sign-in report cannot be changed on the way, used twice for something else, or made without its own token
  * nothing secret reaches the database, the audit log or the server's output
  * the existing routes still work without any of this

Run from the "AST 2.0" folder:   python -m tests.auth.test_sessions
"""
import base64
import contextlib
import io
import json
import os
import time
from datetime import timedelta

from tests.support import postgres as pg

FAIL = []
ASHA = {"provider": "google", "providerAccountId": "g-1", "displayName": "Asha",
        "emails": [{"email": "Asha@Example.com", "verified": True, "primary": True}]}
BEN = {"provider": "github", "providerAccountId": "h-2", "displayName": "Ben",
       "emails": [{"email": "ben@example.com", "verified": True, "primary": True}]}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    pg.skip_without_postgres()
    from tests.support import signing
    os.environ["RATE_LIMIT_ENABLED"] = "0"
    os.environ["AUTH_ASSERTION_SECRET"] = signing.KEY
    output = io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from fastapi.testclient import TestClient
    from auth import service, sessions
    from storage import database
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    client = TestClient(api.app)
    secrets_seen = [signing.KEY]

    def sign_in(body, **changes):
        raw, headers = signing.sign_in_call(body, **changes)
        secrets_seen.append(headers["x-user-assertion"])
        with contextlib.redirect_stdout(output):
            return client.post("/auth/sign-in", content=raw, headers=headers)

    def me(headers):
        if len(headers.get("x-user-assertion", "")) > 40:      # a real token; "abc" would be found in any hash by chance
            secrets_seen.append(headers["x-user-assertion"])
        with contextlib.redirect_stdout(output):
            return client.get("/me", headers=headers)

    def sign_out(who, everywhere=False):
        with contextlib.redirect_stdout(output):
            return client.post("/auth/sign-out", json={"everywhere": everywhere}, headers=signing.headers("/auth/sign-out", *who))

    def session(body=ASHA):
        r = sign_in(body).json()
        secrets_seen.append(r["sessionId"])
        return r["userId"], r["sessionId"]

    def works(who):
        return me(signing.headers("/me", *who)).status_code == 200

    with pg.database() as db:
        os.environ["AST_DATABASE_URL"] = db.url("ast_app")

        print("== signing in ==")
        r = sign_in(ASHA)
        check("a verified Google sign-in gives a session of 7 and at most 30 days", r.status_code == 200 and r.json()["success"]
              and (r.json()["idleSeconds"], r.json()["longestSeconds"]) == (7 * 86400, 30 * 86400), r.text)
        asha, ben = session(), session(BEN)
        check("every sign-in is a new session", session()[1] != asha[1] and session()[0] == asha[0])
        got = me(signing.headers("/me", *asha)).json()
        check("/me answers for that user", got["email"] == "asha@example.com" and got["displayName"] == "Asha" and got["isAdmin"] is False
              and [p["provider"] for p in got["providers"]] == ["google"], got)
        check("... and for the other user as well", me(signing.headers("/me", *ben)).json()["email"] == "ben@example.com")
        r = sign_in({**BEN, "providerAccountId": "h-3", "emails": [{"email": "x@example.com", "verified": False, "primary": True}]})
        check("an unverified email: no session, a code and a plain sentence", r.status_code == 200 and r.json()["code"] == "no_verified_email"
              and "sessionId" not in r.json() and "GitHub" in r.json()["error"], r.text)

        print("\n== the token ==")
        uid, sid = asha
        good = signing.headers("/me", *asha)["x-user-assertion"]
        head, data, sig = good.split(".")

        def altered(**changes):
            claims = json.loads(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)))
            claims.update(changes)
            return ".".join((head, base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode(), sig))
        none = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode() + "." + data + "."
        now = time.time
        refused = {
            "no token": "", "not a token": "abc", "data altered to another user": altered(sub=ben[0]),
            "data altered to live longer": altered(exp=int(now()) + 9999), "signature altered": good[:-4] + ("AAAA" if good[-4:] != "AAAA" else "BBBB"),
            "signed with the wrong key": signing.token("/me", key="another-key-of-enough-length-0123456789", sub=uid, sid=sid),
            "signed with the service secret": signing.token("/me", key=signing.SERVICE_SECRET * 3, sub=uid, sid=sid),
            "no signature at all": none, "another algorithm": signing.token("/me", algorithm="HS512", sub=uid, sid=sid),
            "made for another path": signing.token("/auth/sign-out", sub=uid, sid=sid),
            "made for a longer path": signing.token("/me/", sub=uid, sid=sid),
            "from another issuer": signing.token("/me", iss="someone", sub=uid, sid=sid),
            "for another audience": signing.token("/me", aud="other", sub=uid, sid=sid),
            "a sign-in token": signing.token("/me", aud="ast-backend-sign-in", sub=uid, sid=sid),
            "for several audiences": signing.token("/me", aud=["ast-backend", "other"], sub=uid, sid=sid),
            "expired": signing.token("/me", iat=int(now()) - 70, exp=int(now()) - 10, sub=uid, sid=sid),
            "made to live longer than 60 seconds": signing.token("/me", exp=int(now()) + 3600, sub=uid, sid=sid),
            "from the future": signing.token("/me", iat=int(now()) + 30, exp=int(now()) + 90, sub=uid, sid=sid),
            "another user's session": signing.token("/me", sub=ben[0], sid=sid), "an unknown session": signing.token("/me", sub=uid, sid="x" * 43),
            "an unknown user": signing.token("/me", sub="00000000-0000-0000-0000-000000000000", sid=sid),
            "a user id that is not one": signing.token("/me", sub="1 OR 1=1", sid=sid), "a session id that is not text": signing.token("/me", sub=uid, sid=5),
            **{f"without {c}": signing.token("/me", drop=(c,), sub=uid, sid=sid) for c in ("iss", "aud", "iat", "exp", "path", "sub", "sid")},
        }
        for label, tok in refused.items():
            r = me({"x-service-secret": signing.SERVICE_SECRET, "x-user-assertion": tok})
            check(f"refused: {label}", r.status_code == 401 and r.json() == {"detail": service.SIGNED_OUT}, (r.status_code, r.text))
        for label, secret in (("a wrong service secret", "wrong"), ("no service secret", "")):
            check(f"refused: a good token with {label}", me({"x-service-secret": secret, "x-user-assertion": good}).status_code == 401)
        check("the untouched token still works", me({"x-service-secret": signing.SERVICE_SECRET, "x-user-assertion": good}).status_code == 200)

        print("\n== how long a session lasts ==")
        real = sessions._now

        def later(**kw):
            sessions._now = lambda: real() + timedelta(**kw)
        who = session()
        later(days=6, hours=23)
        check("used after almost 7 days: still signed in", works(who))
        later(days=13)
        check("... and that use counts: 6 more days are fine", works(who))
        later(days=20, hours=1)
        check("7 days without use: signed out", not works(who))
        sessions._now = real
        who = session()
        for day in (6, 12, 18, 24, 29):
            later(days=day)
            check(f"in use on day {day}", works(who))
        later(days=30)
        check("day 30: signed out, however much it was used", not works(who))
        sessions._now = real

        print("\n== signing out ==")
        one, two, three = session(), session(), session(BEN)
        check("sign-out ends this session", sign_out(one).json() == {"success": True, "sessionsEnded": 1} and not works(one))
        check("... and only this one", works(two) and works(three))
        check("an ended session cannot sign out again, or sign in by itself", sign_out(one).status_code == 401 and not works(one))
        r = sign_out(two, everywhere=True).json()
        check("sign out everywhere ends all of this user's sessions", r["sessionsEnded"] >= 2 and not works(two) and not works(asha), r)
        check("... and nobody else's", works(three) and works(ben))
        check("signing in again works", works(session()))
        who = session()
        with database.transaction() as c:
            c.execute("UPDATE users SET erasing = true WHERE id = %s", (who[0],))
        check("an account being deleted: its sessions stop at once", not works(who))
        with database.transaction() as c:
            c.execute("UPDATE users SET erasing = false WHERE id = %s", (who[0],))

        print("\n== the sign-in report ==")
        raw, headers = signing.sign_in_call(BEN)
        with contextlib.redirect_stdout(output):
            changed = client.post("/auth/sign-in", content=raw.replace(b"ben@example.com", b"asha@example.com"), headers=headers)
        check("changed on the way: refused", changed.status_code == 401, changed.text)
        check("with a token of a signed-in user: refused", sign_in(BEN, aud="ast-backend", sub=uid, sid=sid).status_code == 401)
        check("with the wrong key, or for another path: refused", sign_in(BEN, key="another-key-of-enough-length-0123456789").status_code == 401
              and sign_in(BEN, path="/me").status_code == 401)
        for label, body in {
            "another provider": {**BEN, "provider": "evil"}, "verified as text": {**BEN, "emails": [{"email": "a@b.c", "verified": "true"}]},
            "an unknown field": {**BEN, "userId": uid}, "no account id": {**BEN, "providerAccountId": ""}, "no emails field": {k: v for k, v in BEN.items() if k != "emails"},
        }.items():
            check(f"{label}: refused", sign_in(body).status_code == 401)
        check("a huge report: refused", sign_in({**BEN, "displayName": "x" * 70_000}).status_code == 413)

        print("\n== not set up ==")
        for value in ("", "short"):
            os.environ["AUTH_ASSERTION_SECRET"] = value
            r = me(signing.headers("/me", *ben))
            check(f"{'no' if not value else 'a short'} signing key: closed, with a plain sentence", r.status_code == 503 and r.json()["detail"] == service.NOT_SET_UP, r.text)
        os.environ["AUTH_ASSERTION_SECRET"] = signing.KEY

        print("\n== nothing secret is kept ==")
        with db.connect("ast_owner") as c:
            rows = "".join(str(r) for t in ("users", "identities", "sessions") for r in c.execute(f"SELECT * FROM {t}"))
        check("session ids are not in the database", not [s for s in secrets_seen if s in rows])
        with open(os.environ["AUDIT_LOG_PATH"], encoding="utf-8") as f:
            log = f.read()
        events = [json.loads(line) for line in log.splitlines() if line.strip()]
        names = {e["event"] for e in events}
        check("the audit log has the sign-ins, refusals and sign-outs", {"sign_in", "sign_in_refused", "auth_refused", "sign_out"} <= names, names)
        check("... with why each request was refused", {"assertion_expired", "assertion_path", "unknown_session", "signed_out", "session_idle", "session_expired",
              "assertion_body", "account_being_deleted"} <= {e.get("reason") for e in events}, {e.get("reason") for e in events})
        everything = log + output.getvalue()
        check("(the list of secrets to look for is a real one)", len(secrets_seen) > 60 and min(map(len, secrets_seen)) >= 39, len(secrets_seen))
        check("no key, token, session id, email or user id in the log or the output", not [s for s in (*secrets_seen, "example.com", uid, ben[0]) if s in everything])
        actors = {e.get("actor") for e in events if e["event"] == "sign_out"}
        with database.transaction() as c:
            known = {str(r[0]) for r in c.execute("SELECT audit_actor FROM users")}
        check("entries name the user only by the random audit name", actors and actors <= known, actors)

        print("\n== the rest of the app ==")
        with contextlib.redirect_stdout(output):
            r = client.post("/profile", json={"fileUrl": "local://" + "0" * 32, "filename": "a.csv"}, headers={"x-service-secret": signing.SERVICE_SECRET})
        check("existing routes do not ask for a user yet", r.status_code == 200 and "no longer available" in r.json()["error"], r.text)
        check("no existing route uses current_user yet", {r.path for r in api.app.routes if any(d.call is api.current_user for d in getattr(getattr(r, "dependant", None), "dependencies", []))}
              == {"/me", "/auth/sign-out"})
        database.close()

    print("\n== the database is down ==")
    os.environ["AST_DATABASE_URL"] = pg.url(pg._free_port(), "ast_app", "x")
    database.TIMEOUT_S = 1
    r = me(signing.headers("/me", *ben))
    check("a plain sentence, and no one gets in", r.status_code == 503 and r.json()["detail"] == database.UNAVAILABLE, r.text)
    database.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
