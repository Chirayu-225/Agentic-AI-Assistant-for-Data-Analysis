"""
test_two_workspaces.py - two tabs of one browser with two workspaces, and an invitation, through the real web app.

The built web app runs on port 3100 and the backend on 8100, with a throwaway PostgreSQL (tests/support/website.py).
  * an invitation is shown to the person who signs in with that address, on every page, and to nobody else
  * the page of a team is at /w/<id>/...; each request of a tab goes to the workspace of that tab, uploads too
  * somebody else's team, an id of nothing and a made-up address give the same closed page; an API route cannot be reached through /w/

Run from the "AST 2.0" folder:   python -m tests.web.test_two_workspaces     (ports 3100 and 8100 must be free)
"""
import http.client
import re
import uuid

from tests.support import postgres as pg
from tests.web.test_sign_in import person, words

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    pg.skip_without_postgres()
    from tests.support import providers, website as w
    w.skip_without_web()
    stand = providers.Providers(w.APP)
    with pg.database() as db, w.website(db, stand) as site:
        def signed_in(name):
            stand.google = person(f"g-{name}", f"{name}@example.com")
            b = site.browser()
            page = b.sign_in("google")
            return b, page
        asha, _ = signed_in("asha")
        tab = lambda b, team: {"headers": {"X-Workspace": team}} if team else {}
        made = asha.post("/api/workspaces", json={"name": "Sales"}).json()
        team = made["id"]
        check("a team is made", made["success"] is True, made)

        def upload(b, team, name):
            return b.post("/api/upload", data=b"a,b\n1,2\n", headers={"X-Filename": name, "Content-Type": "application/octet-stream", **({"X-Workspace": team} if team else {})}).json()
        upload(asha, "", "mine.csv"), upload(asha, team, "ours.csv")
        names = lambda b, team: [d["name"] for d in b.get("/api/datasets", **tab(b, team)).json().get("datasets", [])]
        check("two tabs, two workspaces: each lists its own file only", names(asha, "") == ["mine.csv"] and names(asha, team) == ["ours.csv"], (names(asha, ""), names(asha, team)))
        first, second = asha.get("/datasets"), asha.get(f"/w/{team}/datasets")
        button = lambda r: re.search(r'aria-label="Workspace: ([^"]*)"', r.text)
        check("each page says in which workspace it is", first.status_code == second.status_code == 200 and (button(first)[1], button(second)[1]) == ("Personal", "Sales"), (first.status_code, second.status_code))
        check("... and its links stay there", f'href="/w/{team}"' in second.text and f"/w/{team}" not in re.sub(r"<script.*?</script>", "", first.text, flags=re.S))
        check("the page itself is at /w/<id>, with a slash or without", asha.get(f"/w/{team}").status_code == 200 and asha.follow(asha.get(f"/w/{team}/")).status_code == 200)
        check("a page cannot be told another workspace than its address", button(asha.get("/datasets", headers={"X-Workspace": team}))[1] == "Personal")

        print("\n== the invitation ==")
        asha.post("/api/workspace/invite", json={"email": "ben@example.com", "role": "viewer"}, **tab(asha, team))
        ben, page = signed_in("ben")
        eve, other = signed_in("eve")
        check("it is on the page that Ben sees after signing in, and not on Eve's", "asha@example.com invites you to the team “Sales” as viewer" in words(page) and "invites you" not in words(other), words(page)[:400])
        closed = [eve.get(p) for p in (f"/w/{team}/datasets", f"/w/{uuid.uuid4()}/datasets")]
        check("a team one is not in looks like one that never existed", {words(r) for r in closed} == {words(closed[0])} and "This workspace is not available" in words(closed[0]) and "Sales" not in closed[0].text, words(closed[0])[:300])
        said = [eve.get("/api/datasets", **tab(eve, t)) for t in (team, str(uuid.uuid4()))]
        check("... also for the requests of a page", [r.status_code for r in said] == [404, 404] and said[0].text == said[1].text and "not available" in said[0].json()["error"], said[0].text)
        [asked] = db_rows(db, "SELECT id::text FROM workspace_invitations")
        check("Eve cannot use Ben's invitation", eve.post("/api/invitations", json={"id": asked[0], "accept": True}).json()["success"] is False)
        joined = ben.post("/api/invitations", json={"id": asked[0], "accept": True}).json()
        check("Ben joins, sees the file and who added it", joined.get("id") == team and [(d["name"], d["addedBy"]) for d in ben.get("/api/datasets", **tab(ben, team)).json()["datasets"]] == [("ours.csv", "asha@example.com")], joined)
        page = ben.get(f"/w/{team}")
        check("... and is told that he may only look", "You are a viewer in Sales" in words(page) and "invites you" not in words(page))
        refused = ben.post("/api/upload", data=b"a\n1\n", headers={"X-Filename": "x.csv", "X-Workspace": team})
        check("an upload is refused, in the backend's words", refused.status_code == 403 and "Ask an owner for the editor role" in refused.json()["error"], refused.text)

        print("\n== addresses that are none ==")
        check("no API route behind /w/", all(asha.get(f"/w/{team}{p}").status_code == 404 for p in ("/api/datasets", "/api/auth/session", f"/w/{team}/datasets")))
        check("a request from elsewhere gets no further there", asha.send("POST", f"/w/{team}/api/workspaces", origin="http://evil.example", json={"name": "x"}).status_code in (403, 404)
              and db_rows(db, "SELECT count(*) FROM workspaces WHERE kind = 'team'") == [(1,)])
        check("an id that is none is a page that does not exist", asha.get("/w/junk/datasets").status_code == 404)
        [(own,)] = db_rows(db, "SELECT id::text FROM users WHERE email = 'asha@example.com'")
        home = asha.get(f"/w/{own}/datasets")
        check("the personal workspace has no id in its address: such a link leads to its first page", home.status_code in (302, 303, 307, 308) and home.headers["Location"].removeprefix(w.APP) == "/", (home.status_code, home.headers.get("Location")))
        check("a second slash leads nowhere else", asha.follow(asha.get(f"/w/{team}//evil.example")).url.startswith(w.APP + "/"))

        def raw(path):          # as it is written: requests would tidy the address first
            conn = http.client.HTTPConnection("localhost", 3100, timeout=30)
            conn.request("GET", path)
            return conn.getresponse().status
        check("an address with coded letters is none, so no check of an address is passed by", [raw(p) for p in ("/%61pi/datasets", f"/w/{team}/%61pi/datasets", "/%77/x")] == [404] * 3, [raw("/%61pi/datasets"), raw("/%77/x")])
        signed_out = site.browser().get(f"/w/{team}/history")
        check("signed out: the sign-in page, and back to the same workspace afterwards", signed_out.status_code in (302, 307) and f"callbackUrl=%2Fw%2F{team}%2Fhistory" in signed_out.headers["Location"], signed_out.headers.get("Location"))
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


def db_rows(db, sql):
    with db.connect("ast_owner") as conn:
        return conn.execute(sql).fetchall()


if __name__ == "__main__":
    main()
