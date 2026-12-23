"""
test_teams.py - teams through the routes: making one, inviting, joining, roles, leaving, and the names on what was added.

  * an invitation is for one verified address: nobody else sees it or can use it, not with its id either; not when it has ended,
    was withdrawn or used; not when the address is only written on the account, or was never verified
  * who may do what to a team, through every route, in every role; the last owner; two answers to one invitation at the same moment
  * in a team each dataset, document and saved answer says who added it; a personal workspace says nothing of the kind
  * My activity says it in words, and no audit entry has the address of somebody else

Run from the "AST 2.0" folder:   python -m tests.api.test_teams
"""
import contextlib
import io
import uuid
from concurrent.futures import ThreadPoolExecutor

from tests.support import signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    db = signed.database()
    import api
    from auth import workspaces
    signed.worker()
    asha = signed.client(api)
    ben, cleo, eve = (asha.another(n) for n in ("ben", "cleo", "eve"))
    root = db.connect("ast_owner", autocommit=True)

    def send(who, path, body=None, method=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request(method or ("GET" if body is None else "POST"), path, headers=H, **({} if body is None else {"json": body}))
    said = lambda *a, **k: send(*a, **k).json()
    asked = lambda who: said(who, "/workspaces")["invitations"]
    answer = lambda who, i, yes=True: said(who, "/invitations/answer", {"id": i, "accept": yes})

    print("== a team ==")
    check("at first everybody has the personal workspace only", [(w["kind"], w["role"]) for w in said(asha, "/workspaces")["workspaces"]] == [("personal", "owner")])
    check("a name is needed", all(said(asha, "/workspaces", {"name": n}) == {"success": False, "error": "Give the team a name of 1 to 80 characters."} for n in ("", "  \n ", "x" * 81)))
    team = said(asha, "/workspaces", {"name": "  Sales\u202e  north "})["id"]
    check("it is there, with who made it as owner", said(asha, "/workspaces")["workspaces"][1] == {"id": team, "name": "Sales north", "kind": "team", "role": "owner"}, said(asha, "/workspaces"))
    check("nobody else sees it", len(said(ben, "/workspaces")["workspaces"]) == 1)
    a = asha.within(team)
    own = said(asha, "/workspace")
    check("a personal workspace has one member and cannot be shared", own["kind"] == "personal" and [m["you"] for m in own["members"]] == [True]
          and said(asha, "/workspace/invite", {"email": "ben@example.com", "role": "editor"}) == {"success": False, "error": workspaces.PERSONAL}, own)

    print("\n== an invitation ==")
    invite = lambda email, role="editor", who=a: said(who, "/workspace/invite", {"email": email, "role": role})
    check("an owner invites an address", invite(" Ben@Example.com ") == {"success": True})
    check("a word that is no address, or no role", invite("ben")["error"] == invite("b\x00@example.com")["error"] == "This is not an email address." and send(a, "/workspace/invite", {"email": "b@example.com", "role": "king"}).status_code == 422)
    [his] = asked(ben)
    check("the one who has it verified sees the team's name, the role and who asks", (his["team"], his["role"], his["invitedBy"]) == ("Sales north", "editor", "asha@example.com"), his)
    check("nobody else sees it", asked(eve) == [] == asked(asha))
    never = str(uuid.uuid4())
    check("... nor can use its id: the same answer as for one that never existed", answer(eve, his["id"]) == answer(eve, never) == answer(eve, "junk") == {"success": False, "error": workspaces.NO_INVITATION}
          and len(said(eve, "/workspaces")["workspaces"]) == 1 and asked(ben) == [his])
    check("it opens nothing before the answer", send(ben.within(team), "/datasets").status_code == 404)
    root.execute("UPDATE users SET email = 'ben@example.com' || 'x' WHERE id = %s", (ben.user_id,))
    root.execute("UPDATE users SET email = 'old@example.com' WHERE id = %s", (eve.user_id,))
    invite("old@example.com")
    check("an address that is on the account but not verified by a provider does not count", asked(eve) == [], asked(eve))
    root.execute("UPDATE users SET email = split_part(email, '@', 1) || '@example.com' WHERE id = %s", (ben.user_id,))
    root.execute("UPDATE users SET email = 'eve@example.com' WHERE id = %s", (eve.user_id,))
    from auth import accounts
    from storage import database
    with database.transaction() as conn:
        accounts.sign_in(conn, "github", "eve-hub", "Eve", [accounts.Email("eve@example.com", True, True), accounts.Email("old@example.com", False)])
    check("... nor one that the provider calls unverified", asked(eve) == [], asked(eve))
    with database.transaction() as conn:
        accounts.sign_in(conn, "github", "eve-hub", "Eve", [accounts.Email("eve@example.com", True, True), accounts.Email("old@example.com", True)])
    check("a second verified address counts", [i["team"] for i in asked(eve)] == ["Sales north"], asked(eve))
    hers = asked(eve)[0]["id"]
    check("an owner withdraws it: it is gone for both", said(a, "/workspace/withdraw", {"id": hers}) == {"success": True} and asked(eve) == [] and answer(eve, hers)["error"] == workspaces.NO_INVITATION
          and [i["email"] for i in said(a, "/workspace")["invitations"]] == ["ben@example.com"])
    root.execute("UPDATE workspace_invitations SET expires_at = now() - interval '1 second'")
    check("after its end it is not shown and not taken", asked(ben) == [] and answer(ben, his["id"])["error"] == workspaces.NO_INVITATION and said(a, "/workspace")["invitations"] == [])
    invite("ben@example.com", "viewer")
    invite("ben@example.com", "editor")
    days = root.execute("SELECT round(extract(epoch FROM expires_at - now()) / 86400)::int, count(*) OVER () FROM workspace_invitations").fetchall()
    check("asked again: one invitation, for 14 days, with the newest role", days == [(14, 1)] and asked(ben)[0]["role"] == "editor", days)
    asked_id = asked(ben)[0]["id"]
    with contextlib.redirect_stdout(io.StringIO()), ThreadPoolExecutor(4) as pool:         # for all four at once: each its own would leave it switched off
        got = [r.json() for r in pool.map(lambda _: ben.post("/invitations/answer", headers=H, json={"id": asked_id, "accept": True}), range(4))]
    check("answered four times at once: one yes", sorted(g["success"] for g in got) == [False, False, False, True] and [g["id"] for g in got if g["success"]] == [team], got)
    b = ben.within(team)
    check("he is in, as editor, and the team knows him by his address", [(m["email"], m["role"], m["you"]) for m in said(b, "/workspace")["members"]] == [("asha@example.com", "owner", False), ("ben@example.com", "editor", True)])
    check("he cannot be invited again", invite("ben@example.com")["error"] == "This person is in the team already.")
    invite("cleo@example.com", "viewer")
    check("a no uses it up and joins nothing", answer(cleo, asked(cleo)[0]["id"], False) == {"success": True, "id": None} and asked(cleo) == [] and len(said(cleo, "/workspaces")["workspaces"]) == 1)
    invite("cleo@example.com", "viewer")
    answer(cleo, asked(cleo)[0]["id"])
    c = cleo.within(team)
    root.execute("INSERT INTO workspace_invitations (workspace_id, email, role) SELECT %s, 'p' || n || '@example.com', 'viewer' FROM generate_series(1, 50) n", (team,))
    check("no more than 50 are open at once, and asking one of them again is fine", "50 open invitations" in invite("new@example.com")["error"] and invite("p1@example.com") == {"success": True})
    root.execute("DELETE FROM workspace_invitations")

    print("\n== who may do what ==")
    ids = {m["email"].split("@")[0]: m["id"] for m in said(a, "/workspace")["members"]}
    invite("eve@example.com")
    waiting = said(a, "/workspace")["invitations"][0]["id"]
    changes = {"rename": {"name": "Mine"}, "invite": {"email": "x@example.com", "role": "owner"}, "withdraw": {"id": waiting}, "role": {"person": ids["cleo"], "role": "owner"}, "remove": {"person": ids["asha"]}}
    rows = lambda: [root.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall() for t in ("workspaces", "workspace_members", "workspace_invitations")]
    before = rows()
    for what, body in changes.items():
        for name, who in {"editor": b, "viewer": c}.items():
            check(f"{what}: refused for a {name}, in words", said(who, "/workspace/" + what, body) == {"success": False, "error": "Only an owner of this team can do that."}, said(who, "/workspace/" + what, body))
        out, unknown = (send(eve.within(w), "/workspace/" + what, body) for w in (team, never))
        check(f"{what}: a stranger gets the answer of a team that never existed", out.status_code == unknown.status_code == 404 and out.text == unknown.text)
    check("... and nothing changed", rows() == before)
    check("an editor and a viewer do not see who else is invited", said(b, "/workspace")["invitations"] == said(c, "/workspace")["invitations"] == [])
    check("the last owner stays", said(a, "/workspace/remove", {"person": ids["asha"]})["error"] == said(a, "/workspace/role", {"person": ids["asha"], "role": "viewer"})["error"]
          == "A team needs an owner. Make somebody else an owner first." and rows() == before)
    check("an id that is none, or of nobody here", said(a, "/workspace/role", {"person": "junk", "role": "editor"})["error"] == said(a, "/workspace/remove", {"person": str(eve.user_id)})["error"]
          == "This person is not in the team any more. Reload the page to see who is.")
    check("an owner renames it", said(a, "/workspace/rename", {"name": "Sales"}) == {"success": True} and said(b, "/workspace")["name"] == "Sales")

    print("\n== an invitation ends with the rights of who made it ==")
    with database.transaction() as conn:
        accounts.sign_in(conn, "github", "cleo-hub", "Cleo", [accounts.Email("cleo@example.com", True, True), accounts.Email("cleo.second@example.com", True)])
        accounts.sign_in(conn, "github", "eve-hub", "Eve", [accounts.Email("eve@example.com", True, True)])
    change = lambda what, body, who=a: said(who, "/workspace/" + what, body)
    open_now = lambda: sorted(i["email"] for i in said(a, "/workspace")["invitations"])
    root.execute("DELETE FROM workspace_invitations")
    change("role", {"person": ids["cleo"], "role": "owner"})
    invite("cleo.second@example.com", "owner", c), invite("eve@example.com", "owner", c), invite("dan@example.com", "viewer")
    kept = [i["id"] for who in (cleo, eve) for i in asked(who)]
    check("a second owner may invite, also an address of their own that the team does not know", len(kept) == 2 and len(open_now()) == 3, open_now())
    change("role", {"person": ids["cleo"], "role": "viewer"})
    check("no owner any more: what they sent is gone, what others sent stays", open_now() == ["dan@example.com"] and asked(eve) == [] == asked(cleo)
          and all(answer(who, i)["error"] == workspaces.NO_INVITATION for who, i in ((cleo, kept[0]), (eve, kept[1]))), open_now())
    change("role", {"person": ids["cleo"], "role": "owner"})
    invite("eve@example.com", "owner", c), invite("cleo.second@example.com", "owner")
    kept = [i["id"] for who in (cleo, eve) for i in asked(who)]
    change("remove", {"person": ids["cleo"]})
    check("a removed owner does not come back, neither with their own invitation nor with one to another address of theirs", len(kept) == 2 and open_now() == ["dan@example.com"]
          and "error" in answer(cleo, kept[0]) and "error" in answer(eve, kept[1]) and send(c, "/workspace").status_code == 404 == send(eve.within(team), "/workspace").status_code, open_now())
    root.execute("INSERT INTO workspace_invitations (workspace_id, email, role, invited_by) VALUES (%s, 'eve@example.com', 'owner', %s), (%s, 'cleo@example.com', 'owner', NULL)", (team, ids["cleo"], team))
    left = {e: str(i) for e, i in root.execute("SELECT email, id FROM workspace_invitations").fetchall()}
    check("... and should one be left, it is neither shown nor taken", asked(eve) == [] == asked(cleo) and "error" in answer(eve, left["eve@example.com"]) and "error" in answer(cleo, left["cleo@example.com"])
          and [m["email"] for m in said(a, "/workspace")["members"]] == ["asha@example.com", "ben@example.com"])
    root.execute("DELETE FROM workspace_invitations")
    invite("cleo@example.com", "viewer")
    answer(cleo, asked(cleo)[0]["id"])

    print("\n== the names ==")
    def add(who, name):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            url = who.post("/upload", content=f"region,amount\nnorth,{len(name)}\nsouth,2\n".encode(), headers={**H, "x-filename": name}).json()["url"]
            who.post("/analyze", headers=H, json={"fileUrl": url, "filename": name, "query": "What is this dataset about?"})
    add(a, "asha.csv"), add(b, "bens.csv"), add(asha, "own.csv")
    listed = lambda who: {d["name"]: d.get("addedBy") for d in said(who, "/datasets")["datasets"]}
    answers = lambda who: {i["datasets"][0]: i.get("addedBy") for i in said(who, "/history")["items"]}
    names = {"asha.csv": "asha@example.com", "bens.csv": "ben@example.com"}
    check("each dataset and each answer says who, for every member", listed(a) == listed(c) == names and answers(a) == answers(c) == names, (listed(c), answers(c)))
    one = said(c, "/history")["items"][0]
    check("... and so does an opened one", said(c, "/history/" + one["id"])["item"]["addedBy"] == one["addedBy"])
    check("in a personal workspace nothing is said", listed(asha) == {"own.csv": None} and "addedBy" not in str(said(asha, "/datasets")) + str(said(asha, "/history")))
    check("a member leaves: what he added stays, from a former member", said(b, "/workspace/remove", {"person": ids["ben"]}) == {"success": True} and listed(a) == {**names, "bens.csv": workspaces.FORMER} and send(b, "/datasets").status_code == 404, listed(a))

    print("\n== what is written down ==")
    texts = lambda who: [i["text"] for n in range(1, said(who, "/my-activity")["pages"] + 1) for i in said(who, f"/my-activity?page={n}")["items"]]
    check("My activity says it in words", {"Created a team", "Renamed a team", "Invited somebody to a team as editor", "Withdrew an invitation to a team"} <= set(texts(asha))
          and {"Joined a team", "Left a team"} <= set(texts(ben)) and "Declined an invitation to a team" in texts(cleo), (texts(asha), texts(ben)))
    check("no audit entry has an address", "@example.com" not in signed.audit_text(), [line for line in signed.audit_text().splitlines() if "@example.com" in line][:2])
    root.close()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
