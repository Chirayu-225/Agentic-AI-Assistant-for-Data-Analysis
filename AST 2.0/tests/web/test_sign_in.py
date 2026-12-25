"""
test_sign_in.py - signing in and out of the real web app, against stand-ins for Google and GitHub.

The built web app runs on port 3100 and the backend on 8100, with a throwaway PostgreSQL (tests/support/website.py).
  * the whole way through both providers: state, PKCE, nonce, the cookie and what is in it
  * linking end to end; refusals and a cancelled sign-in change nothing and show a plain sentence
  * an answer that belongs to another browser, or was altered, signs nobody in
  * the cookie: altered, from another key, of an ended, expired or idle session, after sign-out, and everywhere
  * requests from elsewhere are refused on every route; redirects stay inside the app; 127.0.0.1 leads to localhost
  * nothing secret in the cookie, the page, or either server's output

Run from the "AST 2.0" folder:   python -m tests.web.test_sign_in     (ports 3100 and 8100 must be free)
"""
import base64
import html
import json
import os
import re
import time
from urllib.parse import parse_qs, urlsplit

from tests.support import postgres as pg

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def person(sub, email, verified=True):
    return {"sub": sub, "name": "Asha Rao", "email": email, "email_verified": verified}


def hub(number, *emails):
    return {"id": number, "login": "asha", "name": None, "emails": [{"email": e, "verified": v, "primary": p, "visibility": None} for e, v, p in emails]}


def opened(cookie, secret):
    """What is inside the encrypted cookie. The tests know the key; nobody else does."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    un = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    head, _, iv, data, tag = cookie.split(".")
    key = HKDF(hashes.SHA256(), 32, b"", b"NextAuth.js Generated Encryption Key").derive(secret.encode())
    return json.loads(AESGCM(key).decrypt(un(iv), un(data) + un(tag), head.encode()))


def words(response):
    """The page's visible text."""
    body = re.sub(r"<(script|style).*?</\1>", " ", response.text, flags=re.S)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"</(p|li|h1|button|a|section)>", " ", body))).split())


def routes():
    """(method, path) of every API route of the web app, read from the source."""
    from tests.support.website import WEB
    out = []
    for d, _, files in os.walk(os.path.join(WEB, "app", "api")):
        if "route.ts" in files and "[..." not in d:         # [id] stands for an id that never existed
            with open(os.path.join(d, "route.ts"), encoding="utf-8") as f:
                out += [(m, "/" + os.path.relpath(d, os.path.join(WEB, "app")).replace(os.sep, "/").replace("[id]", "00000000-0000-4000-8000-000000000000").replace("/bi/[kind]", "/bi/feeds")) for m in
                        re.findall(r"export (?:async )?function (GET|POST|PUT|PATCH|DELETE)\b", f.read())]
    return sorted(out)


def main():
    pg.skip_without_postgres()
    from tests.support import providers, website as w
    w.skip_without_web()
    stand = providers.Providers(w.APP)
    with pg.database() as db, w.website(db, stand) as site:
        def rows(sql, *params):
            with db.connect("ast_owner") as c:
                cur = c.execute(sql, params)
                return cur.fetchall() if cur.description else None

        totals = lambda: rows("SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM identities), (SELECT count(*) FROM sessions)")[0]

        print("== before signing in ==")
        guest = site.browser()
        for path in ("/", "/datasets", "/metrics", "/monitor", "/dashboards", "/briefs", "/memory", "/history", "/account", "/activity"):
            r = guest.get(path)
            check(f"{path} leads to the sign-in page", r.status_code == 307 and urlsplit(r.headers["location"]).path == "/signin"
                  and parse_qs(urlsplit(r.headers["location"]).query)["callbackUrl"] == [path], r.headers)
        page = words(guest.get("/signin"))
        check("the sign-in page", all(x in page for x in ("// SIGN IN", "ANALYST_ASSISTANT", "Continue with Google", "Continue with GitHub",
              "Your files and answers are saved to your account. Only you see them. What you add to a team is seen by its members too.")), page[:400])
        api = routes()
        check("there are routes to look at", len(api) >= 25, len(api))
        open_to_all = [p for m, p in api if guest.send(m, p, json={}).status_code != 401]
        check("every API route answers 401 without a sign-in", not open_to_all, open_to_all)
        check("... with a plain sentence", guest.post("/api/analyze", json={}).json()["error"] == "You have been signed out. Sign in to continue.")
        wanted = {"x-frame-options": "DENY", "content-security-policy": "frame-ancestors 'none'", "x-content-type-options": "nosniff",
                  "referrer-policy": "strict-origin-when-cross-origin"}
        script = re.search(r'src="(/_next/static/[^"]+\.js)"', guest.get("/signin").text)
        for label, r in (("the sign-in page", guest.get("/signin")), ("a redirect to it", guest.get("/")), ("a refused API request", guest.post("/api/analyze", json={})),
                         ("the upload route", guest.post("/api/upload", json={})), ("a script file", guest.get(script.group(1))), ("a page that is not there", guest.get("/signin/x"))):
            got = {k: r.headers.get(k) for k in wanted}
            check(f"{label}: not to be framed, no type guessing, a referrer policy", got == wanted, got)

        print("\n== Google ==")
        stand.google = person("g1", "Asha@example.com")
        asha = site.browser()
        r = asha.sign_in("google", "/account")
        text = words(r)
        check("the whole way ends on the page asked for, signed in", r.status_code == 200 and urlsplit(r.url).path == "/account" and "Signed in as asha@example.com" in text, (r.url, text[:300]))
        check("the account page shows today's AI calls: none yet, of the usual 100", "AI calls today: 0 of 100" in text, text)
        check("the account page shows the linked provider and its date", re.search(r"Google linked \d{1,2} [A-Z][a-z]{2} \d{4}", text) and "Sign out everywhere" in text and 'href="/activity"' in r.text, text)
        q = stand.asked[-1]
        check("asked with state, PKCE (S256) and a nonce", q["code_challenge_method"] == "S256" and min(len(q[k]) for k in ("state", "code_challenge", "nonce")) >= 20, q)
        check("asked only for identity, email and profile", q["scope"] == "openid email profile", q["scope"])
        line = [c for c in asha.set_cookies if c.startswith(w.COOKIE + "=ey")]
        check("the cookie is HttpOnly, SameSite=Lax and for the whole site", len(line) == 1 and all(f in line[0] for f in ("HttpOnly", "SameSite=Lax", "Path=/"))
              and "Domain" not in line[0] and "Secure" not in line[0], line and line[0].split(";", 1)[1])
        inside = opened(asha.cookie, w.COOKIE_SECRET)
        check("it holds the two random ids and nothing about the person", set(inside) == {"uid", "sid", "iat", "exp", "jti"}, sorted(inside))
        check("no provider cookie is left over", not [c.name for c in asha.http.cookies if any(x in c.name for x in ("pkce", "state", "nonce"))], [c.name for c in asha.http.cookies])
        shown = asha.get("/api/auth/session").json()
        check("a script on the page learns only that there is a session", set(shown) == {"expires"}, shown)
        for path, title in (("/", "Spreadsheet Analysis"), ("/datasets", "SEARCH BY NAME"), ("/history", "SEARCH QUESTIONS AND DATASETS"), ("/activity", "SEARCH YOUR ACTIVITY")):
            r = asha.get(path)
            check(f"{path} opens, with the account in the header", r.status_code == 200 and title in r.text and "asha@example.com" in r.text, r.status_code)
        check("signed in already: the sign-in page leads on", asha.get("/signin?callbackUrl=/history").headers.get("location", "").endswith("/history"))

        print("\n== GitHub, the same person ==")
        stand.github = hub(7, ("asha@example.com", True, True))
        again = site.browser()
        text = words(again.sign_in("github", "/account"))
        check("the same verified email is the same account, with two sign-ins", totals()[:2] == (1, 2) and "Google linked" in text and "GitHub linked" in text, (totals(), text[:400]))
        q = stand.asked[-1]
        check("asked with state and PKCE, and for the emails", q["code_challenge_method"] == "S256" and len(q["state"]) >= 20 and q["scope"] == "read:user user:email", q)
        check("signing in again adds a session, not an account", site.browser().sign_in("google").status_code == 200 and totals() == (1, 2, 3), totals())

        print("\n== refused or cancelled: nothing changes ==")
        before = totals()

        def ends_with(browser, provider, sentence, label):
            r = browser.sign_in(provider)
            check(label, r.status_code == 200 and urlsplit(r.url).path == "/signin" and sentence in words(r) and browser.cookie is None
                  and totals() == before, (r.url, words(r)[-260:], totals()))
        for label, who in {"an unverified email": hub(8, ("asha@example.com", False, True)), "no email": hub(8),
                           "only a noreply address": hub(8, ("8+asha@users.noreply.github.com", True, True))}.items():
            stand.github = who
            ends_with(site.browser(), "github", "Your GitHub account has no verified email address. Verify one in GitHub's email settings, then sign in again.",
                      f"GitHub, {label}: refused")
        stand.github = {**hub(8), "public_email": "asha@example.com"}
        ends_with(site.browser(), "github", "has no verified email address", "GitHub, the address only on the public profile: refused")
        stand.google = person("g8", "asha@example.com", verified=False)
        ends_with(site.browser(), "google", "Your Google account has no verified email address.", "Google, an unverified email: refused")
        stand.google = person("g2", "ben@example.com")
        ben = site.browser()
        ben.sign_in("google")
        before = totals()
        stand.github = hub(9, ("asha@example.com", True, True), ("ben@example.com", True, False))
        ends_with(site.browser(), "github", "These email addresses belong to two different accounts here. Sign in the way you did before.", "addresses of two accounts: refused")
        for provider in ("google", "github"):
            stand.answer = "cancel"
            ends_with(site.browser(), provider, "Sign-in was cancelled. Nothing was changed.", f"cancelled at {provider}")
        stand.answer = "approve"
        check("the stand-in saw nothing wrong in any of this", not stand.problems, stand.problems)

        print("\n== answers that are not for this browser ==")
        stand.google, before = person("g3", "mallory@example.com"), totals()
        mallory, victim = site.browser(), site.browser()
        stolen = mallory.get(mallory.start("google")).headers["location"]       # the way back, with Mallory's code in it
        r = victim.follow(victim.get(stolen))
        check("somebody else's way back signs nobody in", victim.cookie is None and "Sign-in did not work." in words(r) and totals() == before, (r.url, totals()))
        victim.start("google")
        r = victim.follow(victim.get(stolen))
        check("... not even in a browser that just started its own sign-in", victim.cookie is None and totals() == before, r.url)
        b = site.browser()
        back = b.get(b.start("google")).headers["location"]
        r = b.follow(b.get(re.sub(r"state=[^&]+", "state=" + "x" * 43, back)))
        check("an altered state: refused", b.cookie is None and "Sign-in did not work." in words(r), r.url)
        b = site.browser()
        back = b.get(b.start("github")).headers["location"]
        kept = [c for c in b.http.cookies if "pkce" in c.name]
        for c in kept:
            b.http.cookies.clear(c.domain, c.path, c.name)
        b.follow(b.get(back))
        check("without the PKCE verifier kept in the browser: refused", len(kept) == 1 and b.cookie is None, len(kept))
        for answer in ("wrong nonce", "wrong key"):
            stand.answer, b = answer, site.browser()
            b.sign_in("google")
            check(f"Google's answer with the {answer}: refused", b.cookie is None and totals() == before, totals())
        stand.answer = "approve"
        b = site.browser()
        back = b.get(b.start("google")).headers["location"]
        b.follow(b.get(back))
        check("a way back works once", b.cookie is not None)
        b.cookie = None
        b.follow(b.get(back))
        check("... and not twice", b.cookie is None)
        for path in ("?error=server_error", "?error=<script>", ""):
            r = guest.follow(guest.get("/api/auth/callback/google" + path))
            check(f"a made-up way back {path or 'with nothing in it'}: one plain sentence", r.status_code == 200 and "Sign-in did not work. Nothing was changed. Please try again." in words(r), words(r)[-200:])
        stand.problems.clear()

        print("\n== the cookie ==")
        stand.google = person("g1", "asha@example.com")

        def fresh():
            b = site.browser()
            b.sign_in("google")
            return b

        def session_of(b):
            import hashlib
            return hashlib.sha256(opened(b.cookie, w.COOKIE_SECRET)["sid"].encode()).hexdigest()
        b = fresh()
        good, parts = b.cookie, b.cookie.split(".")
        flip = lambda s: ("A" if s[10] != "A" else "B").join((s[:10], s[11:]))
        for label, value in {"its content altered": ".".join([*parts[:3], flip(parts[3]), parts[4]]), "its seal altered": ".".join([*parts[:4], flip(parts[4])]),
                             "cut short": good[:-20], "not a cookie of ours": "abc", "empty": ""}.items():
            b.cookie = value
            check(f"{label}: signed out everywhere in the app", b.get("/").status_code == 307 and b.get("/api/health").status_code == 401
                  and b.post("/api/upload", data=b"x").status_code == 401)
        b.cookie = good
        check("the untouched cookie still works", b.signed_in)
        for label, sql in {"not used for 7 days": "UPDATE sessions SET last_seen = now() - interval '7 days 1 minute' WHERE id_hash = %s",
                           "30 days old": "UPDATE sessions SET expires_at = now() - interval '1 second' WHERE id_hash = %s"}.items():
            b = fresh()
            rows(sql, session_of(b))
            r = b.follow(b.get("/account"))
            check(f"a session {label}: the sign-in page says so", "You have been signed out. Sign in to continue." in words(r) and "callbackUrl=%2Faccount" in r.url, (r.url, words(r)[-200:]))
            check("... and an upload is refused", b.post("/api/upload", data=b"x").status_code == 401)

        print("\n== signing out ==")
        here, copy, phone = fresh(), site.browser(), fresh()
        copy.cookie = here.cookie
        check("a copied cookie works while the session is open", copy.signed_in)
        r = here.post("/api/account/sign-out", json={}).json()
        check("sign out ends the session", r == {"success": True, "message": "signed-out"} and here.cookie in (None, "") and not here.signed_in, r)
        check("... for the copied cookie too", not copy.signed_in and copy.post("/api/upload", data=b"x").status_code == 401)
        check("... and for no other session", phone.signed_in and ben.signed_in)
        check("the page says it", "You have signed out." in words(here.get("/signin?message=signed-out")))
        desk = fresh()
        r = desk.post("/api/account/sign-out", json={"everywhere": True}).json()
        check("sign out everywhere ends all of this person's sessions", r["message"] == "signed-out-everywhere" and not (desk.signed_in or phone.signed_in or asha.signed_in or again.signed_in), r)
        check("... and nobody else's", ben.signed_in)
        b = fresh()
        sid = session_of(b)
        token = b.get("/api/auth/csrf").json()["csrfToken"]
        b.post("/api/auth/signout", data={"csrfToken": "wrong", "json": "true"})
        check("Auth.js's own sign-out needs its own token", b.signed_in)
        b.post("/api/auth/signout", data={"csrfToken": token, "json": "true"})
        check("... and ends the session in the database too", b.cookie in (None, "") and rows("SELECT ended_at IS NOT NULL FROM sessions WHERE id_hash = %s", sid) == [(True,)])

        print("\n== requests from elsewhere ==")
        b = fresh()
        elsewhere = {"no Origin": None, "another site": "https://evil.example", "another port of this machine": "http://localhost:8888", "127.0.0.1": "http://127.0.0.1:3100",
                     "https": "https://localhost:3100", "an opaque page": "null", "a longer name": w.APP + ".evil.example"}
        writes = [(m, p) for m, p in api if m != "GET"] + [("POST", "/api/auth/signin/google"), ("POST", "/api/auth/signout")]
        for label, origin in elsewhere.items():
            let_in = [p for m, p in writes if b.send(m, p, origin=origin, json={}).status_code != 403]
            check(f"{label}: refused on all {len(writes)} routes that can change something", not let_in, let_in)
        r = b.post("/api/analyze", origin="https://evil.example", json={})
        check("... with a plain sentence", r.json()["error"].startswith("This request did not come from this app"), r.text)
        check("the session is still open after all that", b.signed_in)

        print("\n== the app still works ==")
        csv = b"region,amount\nNorth,10\nSouth,20\n"
        up = b.post("/api/upload", data=csv, headers={"X-Filename": "a.csv", "X-File-Size": str(len(csv))})
        check("an upload", up.status_code == 200 and up.json()["url"].startswith("local://"), up.text)
        r = b.post("/api/profile", json={"fileUrl": up.json().get("url"), "filename": "a.csv"}).json()
        check("a profile of it", r.get("success") and r["totalRows"] == 2, str(r)[:200])
        check("the status in the sidebar", b.get("/api/health").json()["online"] is True)
        url = up.json()["url"]
        for path, key in {"clean": "log", "data-checks": "cards", "pii-scan": "piiReport", "clean/audit": "summary", "clean/fill": "after", "clean/duplicates": "rows"}.items():
            r = b.post("/api/" + path, json={"fileUrl": url, "filename": "a.csv"})
            check(f"{path} of it", r.status_code == 200 and r.json().get("success") and key in r.json(), r.text[:200])
        r = b.post("/api/clean/audit/csv", json={"fileUrl": url, "filename": "a.csv"})
        check("the audit as a file", r.status_code == 200 and r.headers["content-type"].startswith("text/csv"), r.text[:200])
        r = b.post("/api/analyze", json={"fileUrl": url, "filename": "a.csv", "query": "What is the dataset about?"}).json()
        check("a question that needs no model", r.get("success") is True, str(r)[:200])
        check("a join result that never was: the backend's own sentence", b.post("/api/multi-table/result", json={"resultId": "0" * 32, "kind": "csv"}).json()["success"] is False)
        check("a job that never was", b.post("/api/rag/index/status", json={"jobId": "0" * 32}).json()["status"] == "lost")

        print("\n== somebody else's file, through the web app ==")
        asha_id = opened(b.cookie, w.COOKIE_SECRET)["uid"]
        for path, extra in {"profile": {}, "clean": {}, "data-checks": {}, "pii-scan": {}, "clean/audit": {}, "clean/audit/csv": {}, "clean/fill": {}, "clean/duplicates": {},
                            "analyze": {"query": "What is the dataset about?"}}.items():
            answers = [ben.post("/api/" + path, json={"fileUrl": u, "filename": "a.csv", **extra, **who}) for u in (url, "local://" + "0" * 32)
                       for who in ({}, {"sessionId": asha_id, "userId": asha_id})]
            check(f"{path}: the same answer as for a file that never was, whoever the request says it is from",
                  len({(r.status_code, r.text) for r in answers}) == 1 and "no longer available" in answers[0].text, [r.text[:120] for r in answers])
        check("... and it is still there for its owner", b.post("/api/profile", json={"fileUrl": url, "filename": "a.csv"}).json()["success"] is True)

        print("\n== my datasets, and both servers started again ==")
        repeated = csv + b"North,10\n"
        up = b.post("/api/upload", data=repeated, headers={"X-Filename": "repeats.csv", "X-File-Size": str(len(repeated))}).json()["url"]
        mine = {"fileUrl": up, "filename": "repeats.csv"}
        b.post("/api/profile", json=mine)
        done = [b.post("/api/clean/duplicates", json=mine).json(), b.post("/api/clean/fill", json={**mine, "unknown": True}).json()]
        check("cleaning it", done[0].get("success") and done[0]["removed"] == 1, done)
        listed = lambda who, q="": who.get("/api/datasets" + q).json()
        before = listed(b)
        row = next((d for d in before["datasets"] if d["name"] == "repeats.csv"), {})
        check("the list has it, with its rows and versions", row.get("rows") == 2 and row["versions"] == 2 and row["source"] == "upload" and before["total"] == 2, before)
        trail = b.post("/api/clean/audit", json=mine).json()
        asked = b.post("/api/analyze", json={**mine, "query": "What is the dataset about?"}).json()
        saved = f"/api/history/{asked['saved']['id']}"
        history, opened_before = b.get("/api/history").json(), b.get(saved).json()
        check("no documents yet: an empty list", b.get("/api/documents").json() == {"success": True, "documents": [], "total": 0})
        with db.connect("ast_owner") as c:        # a document indexed earlier: its record, as indexing leaves it
            doc = str(c.execute("INSERT INTO documents (workspace_id, name, file_sha256, file_type, status, chunk_count, pii_report, indexed_at) "
                                "SELECT workspace_id, 'report.pdf', repeat('a', 64), 'pdf', 'ready', 249, '{\"risk\": \"high\"}', now() FROM datasets "
                                "WHERE name = 'repeats.csv' RETURNING id").fetchone()[0])
        documents_before = b.get("/api/documents").json()
        check("... then the document, with its passages and personal data", [(d["name"], d["passages"], d["personalData"], d["status"]) for d in documents_before["documents"]]
              == [("report.pdf", 249, "high", "ready")], documents_before)
        check("an answer is in the history", history["total"] == 2 and history["items"][0]["title"] == "What is the dataset about?" and opened_before["response"]["description"] == asked["description"], history)
        site.restart()
        check("after both servers were started again: still signed in, and the same list", b.signed_in and listed(b) == before, listed(b))
        check("the documents after the restart: the same list", b.get("/api/documents").json() == documents_before, b.get("/api/documents").text[:300])
        r = b.post(f"/api/documents/{doc}/open").json()
        check("... and one whose index is gone says so, and offers to index it again", r["success"] is False and r["canIndexAgain"] is True and "Index it again" in r["error"], r)
        check("My datasets has a part for documents", "// DOCUMENTS" in b.get("/datasets").text)
        check("the history after the restart: the same list, and the answer opens as it was", b.get("/api/history").json() == history and b.get(saved).json() == opened_before, b.get(saved).text[:300])
        r = b.post(f"/api/datasets/{row['id']}/open").json()
        check("open loads it without an upload", r.get("success") and r["url"] == up and r["filename"] == "repeats.csv" and r["versionNo"] == 2, r)
        r = b.post("/api/profile", json=mine).json()
        check("... on its current version", r.get("totalRows") == 2 and r["dataset"]["versionNo"] == 2, r.get("dataset"))
        after = b.post("/api/clean/audit", json=mine).json()
        [x["summary"].pop("builtAt") for x in (trail, after)]
        check("the audit trail is the same as before", after == trail and after["summary"]["totals"]["rowsRemoved"] == 1, after)
        check("search, through the web app", [d["name"] for d in listed(b, "?search=REPEAT")["datasets"]] == ["repeats.csv"] and listed(b, "?search=nothing+like+it")["datasets"] == [])
        check("a new name", b.send("PATCH", f"/api/datasets/{row['id']}", json={"name": "Repeats"}).json() == {"success": True, "name": "Repeats.csv"})
        none = "00000000-0000-4000-8000-000000000000"
        for m, tail, body in (("GET", "", None), ("PATCH", "", {"name": "x"}), ("POST", "/open", None)):
            two = [ben.send(m, f"/api/datasets/{i}{tail}", json=body) for i in (row["id"], none)]
            check(f"somebody else's dataset, {m} {tail or 'itself'}: the same answer as for one that never was", two[0].text == two[1].text and two[0].json()["success"] is False, two[0].text)
        check("... and his list does not have it", listed(ben) == {"success": True, "datasets": [], "total": 0, "groups": []}, listed(ben))
        for m, tail in (("GET", ""), ("POST", "/open")):
            two = [ben.send(m, f"/api/documents/{i}{tail}") for i in (doc, none)]
            check(f"somebody else's document, {m} {tail or 'itself'}: the same answer as for one that never was", two[0].text == two[1].text and two[0].json()["success"] is False, two[0].text)
        check("... and his document list is empty", ben.get("/api/documents?search=report").json() == {"success": True, "documents": [], "total": 0})
        check("an address made to lead elsewhere finds nothing", b.get("/api/datasets/..%2Fme").json().get("success") is False)

        check("... its page opens too", b.get(f"/history/answer/{asked['saved']['id']}").status_code == 200 and b.get("/history/other/x").status_code == 404)
        def activity(who, query="", until=lambda d: d["total"]):        # an entry is written a moment after the answer
            for _ in range(50):
                d = who.get("/api/my-activity" + query).json()
                if until(d):
                    break
                time.sleep(0.1)
            return d
        hers = activity(b)
        check("My activity, through the web app: her own entries, also those from before the restart", hers["success"] and any(i["text"].startswith("Signed in with") for i in hers["items"])
              and activity(b, "?search=added+a+file")["total"] > 0, hers)
        his = activity(ben, "?search=added+a+file", until=lambda d: True)      # Ben asked about her file, which is in his list, but never added one
        check("... and none of them for somebody else", his["success"] and his["total"] == 0 and activity(ben)["total"] > 0, his)
        check("its tabs and search, through the web app", b.get("/api/history?kind=joins").json()["total"] == 0 and b.get("/api/history?search=ABOUT&page=x").json()["total"] == 2
              and b.get("/api/results").json()["total"] == 0)
        for path in (saved, saved.replace("history", "results")):
            two = [ben.get(p) for p in (path, f"/api/history/{none}")]
            check("somebody else's saved answer: the same as one that never was", two[0].text == two[1].text and two[0].json()["success"] is False, two[0].text)

        print("\n== where a sign-in may lead ==")
        for bad in ("https://evil.example/", "//evil.example", "/\\evil.example", "/\t/evil.example", "http://localhost:3100.evil.example/", "http://localhost:3100@evil.example",
                    "http://localhost:8888/", "javascript:alert(1)", "/api/auth/signout", "/signin"):
            b = site.browser()
            r = b.sign_in("google", bad)
            check(f"{bad!r}: the start page instead", b.cookie and r.url == w.APP + "/" and all(urlsplit(t).netloc in ("localhost:3100", urlsplit(stand.url).netloc) for t in b.trail), b.trail)
        r = b.get("/signin?callbackUrl=https://evil.example/")
        check("the sign-in page does not lead out either", r.headers.get("location") in ("/", w.APP + "/"), r.headers.get("location"))
        b = site.browser()
        check("a path in the app is kept, with its query", b.sign_in("google", "/history?x=1").url == w.APP + "/history?x=1", b.trail)
        r = guest.get("/signin?message=<b>Call%20this%20number</b>")
        check("a made-up link cannot put its own words on the page", "Call this number" not in words(r) and "Sign-in did not work." in words(r), words(r)[-200:])

        print("\n== 127.0.0.1 ==")
        for path in ("/", "/account?x=1", "/signin", "/api/auth/csrf"):
            r = guest.http.get("http://127.0.0.1:3100" + path, allow_redirects=False, timeout=30)
            check(f"{path} leads to localhost", r.status_code == 307 and r.headers["location"] == w.APP + path, (r.status_code, r.headers.get("location")))
        check("a POST there is refused instead", guest.http.post("http://127.0.0.1:3100/api/analyze", headers={"Origin": "http://127.0.0.1:3100"}, json={}, timeout=30).status_code == 403)
        check("the helper address itself leads to the start page", ben.get("/own-address").headers.get("location") == w.APP + "/")
        r = guest.get("/signin", headers={"Host": "evil.example:3100"})
        check("a foreign host name is never used in a redirect", "evil.example" not in r.headers.get("location", ""))

        print("\n== the access code is gone ==")
        b = fresh()
        check("its page and its route do not exist", b.get("/access").status_code == 404 and b.post("/api/access", json={}).status_code == 404)

        print("\n== deleting, through the web app ==")
        usual, stand.google = stand.google, {"sub": "g-gone", "name": "Dora", "email": "dora@example.com", "email_verified": True}
        dora = site.browser()
        dora.sign_in("google")
        for name in ("one.csv", "two.csv"):
            dora.post("/api/upload", data=csv + name.encode() + b",1\n", headers={"X-Filename": name})
        first = dora.get("/api/datasets?search=one").json()["datasets"][0]["id"]
        address = f"/api/deletion/datasets/{first}"
        check("the confirmation comes from the backend", dora.get(address).json()["goes"] == ["1 version"], dora.get(address).text)
        check("somebody else gets nothing for it, and cannot delete it", ben.get(address).json()["success"] is False and ben.send("DELETE", address).json()["success"] is False)
        check("another site cannot delete it either", dora.send("DELETE", address, origin="https://evil.example").status_code == 403)
        check("an unknown kind is no route", dora.send("DELETE", f"/api/deletion/users/{first}").status_code == 404)
        check("she can", dora.send("DELETE", address).json() == {"success": True} and [d["name"] for d in dora.get("/api/datasets").json()["datasets"]] == ["two.csv"])
        check("the account page has the button", "Delete my data" in words(dora.get("/account")))
        check("the counts, in words", dora.get("/api/account/delete").json()["goes"][:3] == ["your account", "1 linked sign-in", "1 dataset"], dora.get("/api/account/delete").text)
        check("another word deletes nothing", dora.post("/api/account/delete", json={"confirm": "yes"}).json()["success"] is False and dora.signed_in)
        users = totals()[0]
        r = dora.post("/api/account/delete", json={"confirm": "DELETE"}).json()
        check("DELETE deletes the account and signs the browser out", r == {"success": True, "message": "account-deleted"} and dora.cookie in (None, "") and not dora.signed_in and totals()[0] == users - 1, r)
        check("the sign-in page says it", "Your account and everything in it have been deleted." in words(dora.get("/signin?message=account-deleted")))
        stand.google = usual
        check("nobody else's session ended", ben.signed_in)

        print("\n== the database is down ==")
        with db.connect(pg.ADMIN, autocommit=True) as c, pg.Database(db.port, "postgres").connect(pg.ADMIN, autocommit=True) as admin:
            c.close()
            admin.execute(f"ALTER DATABASE {db.name} ALLOW_CONNECTIONS false")
            admin.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (db.name,))
            down = "Saved data cannot be reached right now. Check that PostgreSQL is running, then reload."
            r = b.get("/")
            check("the app shows why, and not the workspace", down in words(r) and "Spreadsheet Analysis" not in r.text, words(r)[:300])
            r = b.post("/api/upload", data=csv)
            check("an upload gets the same sentence", r.status_code == 503 and r.json()["error"] == down, r.text)
            r = b.post("/api/account/sign-out", json={"everywhere": True})
            check("signing out everywhere says that it did not work", r.status_code == 503 and r.json()["error"] == down and b.cookie, r.text)
            n = site.browser()
            r = n.sign_in("google")
            check("a new sign-in: no session, and the reason", n.cookie is None and down in words(r), words(r)[-200:])
            r = b.post("/api/account/sign-out", json={}).json()
            check("signing out of this browser still works, and is honest about the rest", r["message"] == "signed-out-here" and b.cookie in (None, ""), r)
            admin.execute(f"ALTER DATABASE {db.name} ALLOW_CONNECTIONS true")
        end = time.time() + 40
        while time.time() < end and not ben.signed_in:
            time.sleep(0.5)
        check("when it is back, an open session goes on", ben.signed_in)

        print("\n== nothing secret leaks ==")
        output = site.output()
        ids = [opened(x, w.COOKIE_SECRET) for x in (good, copy.cookie)]
        hidden = [*stand.secrets, good, copy.cookie, *(i["sid"] for i in ids), *(i["uid"] for i in ids), "example.com", w.COOKIE_SECRET, "test-client-password"]
        check("(there is something to look for)", len(stand.secrets) > 60, len(stand.secrets))
        check("no code, token, cookie, id, secret or email in either server's output", not [h for h in hidden if h in output], [h[:12] for h in hidden if h in output])
        check("Auth.js's failures are logged by name only", "[auth] OAUTH_CALLBACK_ERROR" in output, output[-600:])
        kept = str(rows("SELECT * FROM identities")) + str(rows("SELECT * FROM sessions")) + str(rows("SELECT * FROM users"))
        check("no provider token is stored", not [s for s in stand.secrets if s in kept])
        check("GitHub's public profile email is stored nowhere", providers.PUBLIC_EMAIL not in kept)
    stand.stop()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
