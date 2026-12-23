"""
test_route_coverage.py - every route of the backend needs a signed-in user, and a new one cannot be forgotten.

  * each registered route depends on api.current_user, or on api.outside_caller for AI programs outside of the app, never on both, or
    is on the short list of exceptions below
  * every route of the first kind refuses an access token, every one of the second kind refuses the web app's sign-in
  * on every one of them a missing, expired, wrong-path, unsigned, foreign-key or signed-out assertion gets the same 401,
    and so does a good assertion without the service secret; a good one gets further
  * /docs, /redoc and /openapi.json do not exist

Run from the "AST 2.0" folder:   python -m tests.api.test_route_coverage
"""
import contextlib
import io
import os
import time

from tests.support import signed, signing

os.environ["RATE_LIMIT_ENABLED"] = "0"
FAIL = []
# /health says only "up" and the model names. A sign-in has no user yet: it needs the secret and a token made for its body.
EXCEPTIONS = {("GET", "/health"), ("POST", "/auth/sign-in")}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:400]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def uses(dependant, wanted) -> bool:
    return any(d.call is wanted or uses(d, wanted) for d in dependant.dependencies)


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from auth import outside_tokens, service
    from fastapi.testclient import TestClient
    client = signed.client(api)
    user, session = client.who

    print("== which routes there are ==")
    routes = {(m, r.path): r for r in api.app.routes for m in (getattr(r, "methods", None) or {"?"}) - {"HEAD"}}
    check("there are routes to look at", len(routes) >= 29, len(routes))
    check("nothing is registered that is not an ordinary route", not [k for k, r in routes.items() if not hasattr(r, "dependant")], list(routes))
    open_to_all = {k for k, r in routes.items() if not uses(r.dependant, api.current_user)}
    outside = {k for k, r in routes.items() if uses(r.dependant, api.outside_caller)}
    check("every route uses exactly one of the two sign-ins, except /health and the sign-in itself", open_to_all - outside == EXCEPTIONS and outside <= open_to_all, (open_to_all - outside) ^ EXCEPTIONS)
    check("... and those for access tokens are the ones under /outside/", {p for _, p in outside} == {p for _, p in routes if p.startswith("/outside/")} and len(outside) >= 4, outside)
    for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
        check(f"{path} does not exist", client.get(path).status_code == 404)

    print("\n== what each of them asks for ==")
    _, ended = signed.account("ended")
    from storage import database
    with database.transaction() as conn:
        conn.execute("UPDATE sessions SET ended_at = now() WHERE user_id = %s", (signed.user_id("ended"),))
    now = int(time.time())
    claims = {"sub": user, "sid": session}
    client.request("POST", "/privacy/outside", headers={"x-service-secret": signing.SERVICE_SECRET}, json={"outside": "figures_and_text"})
    access = client.request("POST", "/outside-tokens", headers={"x-service-secret": signing.SERVICE_SECRET}, json={"name": "x", "rights": ["read", "compute", "documents"], "days": 1}).json()["token"]
    plain = TestClient(api.app)
    for method, path in sorted(outside):
        def status(headers):
            with contextlib.redirect_stdout(io.StringIO()):
                r = plain.request(method, path, headers=headers, json={})
            return r.status_code, r.text
        web = {"x-service-secret": signing.SERVICE_SECRET, "x-user-assertion": signing.token(path, **claims)}
        refused = {"nothing": {}, "the web app's sign-in": web, "a session": {"authorization": f"Bearer {session}"}, "the web app's assertion": {"authorization": f"Bearer {web['x-user-assertion']}"},
                   "a changed token": {"authorization": f"Bearer {access[:-2]}xx"}, "a token of another kind": {"authorization": f"Basic {access}"}}
        wrong = {label: got for label, h in refused.items() if (got := status(h))[0] != 401 or outside_tokens.NOT_ACCEPTED not in got[1]}
        check(f"{method} {path}: refuses {len(refused)} other kinds of sign-in, all in the same words", not wrong, wrong)
        check(f"{method} {path}: with an access token the request gets further", status({"authorization": f"Bearer {access}"})[0] in (200, 422), status({"authorization": f"Bearer {access}"}))
    for method, path in sorted(set(routes) - EXCEPTIONS - outside):
        def status(token, secret=signing.SERVICE_SECRET):
            headers = {"x-service-secret": secret, "x-user-assertion": token}
            with contextlib.redirect_stdout(io.StringIO()):
                r = client.request(method, path, headers=headers, **({} if method == "GET" else {"json": {}}))
            return r.status_code, r.text
        refused = {
            "no assertion": "",
            "an expired one": signing.token(path, iat=now - 120, exp=now - 60, **claims),
            "one for another path": signing.token("/somewhere/else", **claims),
            "an access token": access,
            "an unsigned one": signing.token(path, algorithm="none", key="", **claims),
            "one signed with another key": signing.token(path, key="x" * 40, **claims),
            "another user's id with this session": signing.token(path, sub=signed.user_id("ben"), sid=session),
            "a session that was signed out": signing.token(path, sub=signed.user_id("ended"), sid=ended),
        }
        wrong = {label: got for label, t in refused.items() if (got := status(t))[0] != 401 or service.SIGNED_OUT not in got[1]}
        check(f"{method} {path}: refuses {len(refused)} kinds of bad assertion, all in the same words", not wrong, wrong)
        with contextlib.redirect_stdout(io.StringIO()):
            r = plain.request(method, path, headers={"authorization": f"Bearer {access}"}, **({} if method == "GET" else {"json": {}}))
        check(f"{method} {path}: an access token does not open it", r.status_code == 401, r.text)
        good = signing.token(path, **claims)
        check(f"{method} {path}: a good assertion is not enough without the service secret", status(good, "wrong")[0] == 401)
        if path != "/auth/sign-out":              # it would end the session the next routes need
            check(f"{method} {path}: with both, the request gets further", status(good)[0] != 401, status(good))

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
