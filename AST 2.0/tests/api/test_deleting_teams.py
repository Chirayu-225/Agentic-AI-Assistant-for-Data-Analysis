"""
test_deleting_teams.py - every row of the table in section 4.4 of docs/design/scale-enterprise.md, through the real API.

  * one item of a team goes for everybody, and the confirmation says so and who added it
  * a team is deleted by an owner who types its name, with every row, file and detail; nobody else's data changes
  * a member who leaves or deletes the account leaves what was added there, "from a former member"
  * a last owner says who takes over, or that the team goes too; if the others leave meanwhile it does not wait for a new answer

A stop at any point: test_delete_resume.py.     Run from the "AST 2.0" folder:   python -m tests.api.test_deleting_teams
"""
import os
import uuid

from tests.api import test_deleting as one
from tests.api.test_delete_everything import fill, index
from tests.support import signed

FAIL = one.FAIL
check, send, upload, everywhere, id_of = one.check, one.send, one.upload, one.everywhere, one.id_of


def main():
    db = signed.database()
    api = one.start()
    from auth import accounts, workspaces
    from erasure import erase
    from storage import database, local_store
    from storage.space import Place
    asha = signed.client(api)
    people = {"asha": asha, **{n: asha.another(n) for n in ("ben", "cleo", "dan", "eve", "fay", "gus")}}
    root = db.connect("ast_owner", autocommit=True)
    rows = lambda sql, *p: root.execute(sql, p).fetchall()
    folder = lambda team: os.path.join(os.path.dirname(os.path.dirname(local_store.user_dir(asha.user_id))), "workspaces", team)
    inside = lambda name, team: people[name].within(team)
    lookup = lambda who, kind, i: send(who, f"/{kind}/{i}/deletion").json()
    delete_team = lambda who, name: send(who, "/workspace/delete", {"name": name}).json()
    delete_me = lambda name, **teams: send(people[name], "/me/delete", {"confirm": "DELETE", "teams": {k.replace("_", "-"): v for k, v in teams.items()}}).json()
    roles = lambda team: {e.split("@")[0]: r for e, r in rows("SELECT u.email, m.role FROM workspace_members m JOIN users u ON u.id = m.user_id WHERE m.workspace_id = %s", team)}
    names_of = lambda who: {d["name"]: d.get("addedBy") for d in send(who, "/datasets").json()["datasets"]}

    print("== one item ==")
    sales = signed.team("Sales", asha="owner", ben="editor", cleo="viewer")
    other = signed.team("Other", dan="owner", cleo="editor")
    filled = fill(inside("ben", sales), "MARKBENS")
    fill(inside("asha", sales), "MARKASHAS")
    fill(inside("cleo", other), "MARKOTHER")
    fill(asha, "MARKOWN", answers=False)
    in_files = lambda: {os.path.join(d, f): open(os.path.join(d, f), "rb").read() for d, _, names in os.walk(folder(other)) for f in names}
    in_rows = lambda: {k: v for k, v in one.belongs_to(db, Place(other, True)).items() if k != "audit"}
    before = in_rows(), in_files()
    owner = inside("asha", sales)
    words = [lookup(owner, "datasets", filled["dataset"]), lookup(owner, "documents", filled["keep"]), lookup(owner, "history", send(owner, "/history").json()["items"][-1]["id"])]
    check("the confirmation says that it goes for everybody, and who added it", all(w.get("forEverybody") == "This is deleted for everybody in the team. ben@example.com added it." for w in words), words)
    check("... or that it was oneself", lookup(inside("ben", sales), "datasets", filled["dataset"])["forEverybody"].endswith(" You added it."))
    check("in a personal workspace it says nothing of the kind", "forEverybody" not in lookup(asha, "datasets", id_of(asha, "MARKOWN sales.csv")))
    check("deleted by the owner, it is gone for everybody", send(owner, f"/datasets/{filled['dataset']}", method="DELETE").json() == {"success": True}
          and all(list(names_of(inside(n, sales))) == ["MARKASHAS sales.csv"] for n in ("asha", "ben", "cleo")))
    check("its name is erased from the entries of the colleague too", "MARKBENS sales" not in signed.audit_text() and "MARKASHAS sales" in signed.audit_text())

    print("\n== what colleagues made of it ==")
    ben = inside("ben", sales)
    his = {"fileUrl": upload(ben, "region,amount\nnorth,3\nsouth,4\n", "bens own.csv"), "filename": "bens own.csv"}
    hers = {"fileUrl": upload(owner, "region,amount\nnorth,5\nsouth,6\n", "ashas own.csv"), "filename": "ashas own.csv"}
    send(ben, "/analyze", {**his, "query": "what is the sum of amount?"})
    send(owner, "/analyze", {**hers, "query": "what is the sum of amount?"})
    i = id_of(ben, "bens own.csv")
    check("an editor may delete what they added and only they used", lookup(ben, "datasets", i)["success"])
    refusal = "Other people in the team have saved answers"
    def refused_for_him(what):
        said = [lookup(ben, "datasets", i), send(ben, f"/datasets/{i}", method="DELETE").json()]
        with database.transaction(signed.space(sales, "ben", "editor")) as c:
            said.append(c.execute("SELECT ast_erase_dataset(%s)", (i,)).fetchone()[0])
        check(f"not once a colleague has {what} it: only an owner can, and the database says so too", all(refusal in s["error"] for s in said[:2]) and said[2] is False and "bens own.csv" in names_of(owner), said)
    send(owner, "/analyze", {**his, "query": "how many rows are there?"})
    refused_for_him("an answer about")
    root.execute("DELETE FROM history WHERE dataset_id = %s AND created_by = %s", (i, str(people["asha"].user_id)))
    check("(without it he could)", lookup(ben, "datasets", i)["success"])
    root.execute("INSERT INTO dataset_versions (dataset_id, workspace_id, version_no, kind, content_sha256, file_path, created_by) SELECT dataset_id, workspace_id, 7, kind, content_sha256, file_path, %s "
                 "FROM dataset_versions WHERE dataset_id = %s LIMIT 1", (str(people["asha"].user_id), i))
    refused_for_him("a cleaned version of")
    root.execute("DELETE FROM dataset_versions WHERE dataset_id = %s AND version_no = 7", (i,))
    made = rows("INSERT INTO results (workspace_id, kind, title, response, created_by) VALUES (%s, 'join', 'x', 'x'::bytea, %s) RETURNING id", sales, str(people["asha"].user_id))[0][0]
    root.execute("INSERT INTO result_sources (result_id, dataset_id, workspace_id) VALUES (%s, %s, %s)", (made, i, sales))
    refused_for_him("a result from")
    root.execute("DELETE FROM results r USING result_sources s WHERE s.result_id = r.id AND s.dataset_id = %s", (i,))

    # The same name twice. What Asha did with her file stays readable to her when Ben deletes his.
    plan = index(owner, upload(owner, "Asha plans a garden.", "plan of both.txt"), "plan of both.txt")["result"]["documentId"]
    kept = lambda: signed.audit_text().count("plan of both.txt")
    of_hers = kept()
    sent_again = upload(ben, "Asha plans a garden.", "taken over.txt")
    index(ben, sent_again, "taken over.txt")
    named = lambda: {d["id"]: d["name"] for d in send(owner, "/documents").json()["documents"]}
    check("the same file sent by a colleague under another name does not rename hers", named()[plan] == "plan of both.txt" and of_hers > 0, named())
    upload(ben, "region,amount\nwest,1\n", "plan of both.csv")
    same_name = id_of(ben, "plan of both.csv")
    root.execute("UPDATE datasets SET name = 'plan of both.txt' WHERE workspace_id = %s AND name = 'plan of both.csv'", (sales,))
    before_his = kept()
    check("he deletes a file of his with the same name: her entries keep theirs", send(ben, f"/datasets/{same_name}", method="DELETE").json() == {"success": True} and kept() >= of_hers, (of_hers, before_his, kept()))
    check("when she deletes hers, the name is gone from everybody's", send(owner, f"/documents/{plan}", method="DELETE").json() == {"success": True} and kept() == 0, kept())
    for name in ("bens own.csv", "ashas own.csv"):
        send(owner, f"/datasets/{id_of(owner, name)}", method="DELETE")

    print("\n== leaving ==")
    send(inside("ben", sales), "/workspace/remove", {"person": str(people["ben"].user_id)})
    docs = lambda who: {d["name"]: d.get("addedBy") for d in send(who, "/documents").json()["documents"]}
    check("what he added stays, from a former member", docs(owner)["MARKBENS plan.txt"] == workspaces.FORMER, docs(owner))

    print("\n== a team ==")
    signed.put_in(sales, "ben", "editor")
    found = send(owner, "/workspace/deletion").json()
    # Ben's dataset went above, with an answer and a report. Both added the same keep.txt, which is one document in a team.
    check("its owner sees what goes, counted, and that others lose it", (found["name"], found["goes"], found["members"]) == ("Sales", ["1 dataset", "3 documents", "4 saved answers"], ["2 other members lose it too."]), found)
    for name in ("ben", "cleo"):
        who = inside(name, sales)
        check(f"not for {name}, who is no owner", "Only an owner" in send(who, "/workspace/deletion").json()["error"] and "Only an owner" in delete_team(who, "Sales")["error"])
    strange = [send(inside("eve", t), "/workspace/delete", {"name": "Sales"}) for t in (sales, str(uuid.uuid4()))]
    check("somebody who is not in it gets the answer of a team that never existed", [r.status_code for r in strange] == [404, 404] and strange[0].text == strange[1].text)
    check("another spelling of the name deletes nothing", all("exactly" in delete_team(owner, n)["error"] for n in ("", "sales", "Sales ", "Other")) and len(roles(sales)) == 3)
    check("a personal workspace is not deleted this way", "Only an owner" in delete_team(asha, "Personal")["error"] and lookup(asha, "datasets", id_of(asha, "MARKOWN sales.csv"))["success"])
    check("(its files are there)", os.path.isdir(folder(sales)) and everywhere(db, "MARKBENS") != [] and before[1] != {})
    signed.team("Sales", eve="owner")               # another one with the same name
    check("with its name typed it is deleted", delete_team(owner, "Sales") == {"success": True, "finished": True})
    check("no file, no row and no detail of it is left", not os.path.exists(folder(sales)) and everywhere(db, "MARKBENS") == everywhere(db, "MARKASHAS") == [] and rows("SELECT path FROM erasures") == [],
          (everywhere(db, "MARKBENS"), everywhere(db, "MARKASHAS")))
    check("... for nobody", all(send(inside(n, sales), "/datasets").status_code == 404 for n in ("asha", "ben", "cleo")) and "Deleted a team" in str(send(asha, "/my-activity").json()))
    check("the other team, and what she has for herself, are as they were", (in_rows(), in_files()) == before and "MARKOTHER sales.csv" in names_of(inside("cleo", other))
          and "MARKOWN sales.csv" in names_of(asha)
          and rows("SELECT count(*) FROM workspaces WHERE name = 'Sales'") == [(1,)])
    check("the audit chain verifies", one.chain_holds())
    for sql, who in (("SELECT ast_erase_team(%s)", "asha"), ("SELECT ast_begin_erase_team('Other')", "cleo")):
        with database.transaction(signed.space(other, who, "owner")) as c:
            out = c.execute(sql, (other,) if "%s" in sql else ()).fetchone()[0]
        check(f"the database refuses it by itself: {sql.split('(')[0]}", out in (False, "not allowed") and roles(other) == {"dan": "owner", "cleo": "editor"}, out)
    refused = 0
    for sql in ("UPDATE users SET erasing = true", "UPDATE workspaces SET erasing = true", "DELETE FROM workspaces", "SELECT ast_erase_empty_teams(ast_current_user())"):
        try:
            with database.transaction(signed.space(other, "dan", "owner")) as c:
                c.execute(sql)
        except Exception as e:
            refused += type(e).__name__ == "InsufficientPrivilege"
    check("... and there is no way around the functions", refused == 4, refused)

    print("\n== an account that is in teams ==")
    alone, shared, passed, gone, mixed = (signed.team(n, **m) for n, m in {"Alone": {"fay": "owner"}, "Shared": {"dan": "owner", "fay": "editor"}, "Passed": {"fay": "owner", "gus": "viewer", "eve": "editor"},
                                          "Gone": {"fay": "owner", "gus": "editor"}, "Two owners": {"fay": "owner", "gus": "owner"}}.items())
    marks = {alone: "MARKFAYa", shared: "MARKFAYs", passed: "MARKFAYp", gone: "MARKFAYg", mixed: "MARKFAYm"}
    for team, mark in marks.items():
        fill(inside("fay", team), mark, answers=False)
    fill(people["fay"], "MARKFAYown", answers=False)
    root.execute("INSERT INTO workspace_invitations (workspace_id, email, role) VALUES (%s, 'fay@example.com', 'viewer')", (other,))
    root.execute("INSERT INTO workspace_invitations (workspace_id, email, role, invited_by) VALUES (%s, 'shared@example.com', 'viewer', %s), (%s, 'guest@example.com', 'viewer', %s)",
                 (other, str(people["dan"].user_id), passed, str(people["fay"].user_id)))
    root.execute("UPDATE identities SET verified_emails = verified_emails || '{shared@example.com}'::text[] WHERE user_id = ANY (%s)", ([people["fay"].user_id.person, people["eve"].user_id.person],))
    found = send(people["fay"], "/me/deletion").json()
    check("she sees which teams wait for a choice, and who could take over", [(t["name"], sorted(m["email"] for m in t["members"])) for t in found["teams"]] == [("Gone", ["gus@example.com"]), ("Passed", ["eve@example.com", "gus@example.com"])], found["teams"])
    check("... that a team of her own goes, and that the rest stays", any("1 team with nobody else in it" in g and "(Alone)" in g for g in found["goes"]) and "from “a former member”" in found["stays"][0], found)
    gus, state = str(people["gus"].user_id), lambda: (rows("SELECT id, erasing FROM workspaces ORDER BY id"), rows("SELECT * FROM workspace_members ORDER BY 1, 2"), rows("SELECT erasing FROM users ORDER BY id"))
    was = state()
    for what, choice in {"no choice": {}, "one is missing": {gone: "delete"}, "somebody who is not in it": {gone: "delete", passed: str(people["dan"].user_id)}, "herself": {gone: "delete", passed: str(people["fay"].user_id)},
                         "no id": {gone: "delete", passed: "yes"}, "no text": {gone: "delete", passed: "\0"}}.items():
        out = delete_me("fay", **choice)
        check(f"{what}: nothing is deleted, and she is told to choose", out["success"] is False and "Say for each team" in out["error"] and state() == was, out)
    out = delete_me("fay", **{gone: "delete", passed: gus, shared: "delete", other: "delete"})
    check("with a choice for each it is done", out == {"success": True, "finished": True}, out)
    check("her own data, her own team and the team she gave up are gone", all(everywhere(db, m) == [] for m in ("MARKFAYown", marks[alone], marks[gone])) and not any(os.path.exists(folder(t)) for t in (alone, gone)),
          [everywhere(db, m) for m in ("MARKFAYown", marks[alone], marks[gone])])
    check("Gus owns the one that was handed over; a choice for a team that is not hers alone changes nothing", roles(passed) == {"gus": "owner", "eve": "editor"} and roles(shared) == {"dan": "owner"}
          and roles(other) == {"dan": "owner", "cleo": "editor"} and roles(mixed) == {"gus": "owner"}, (roles(passed), roles(shared), roles(other)))
    check("in the teams that stay, her data stays, from a former member", names_of(inside("gus", passed)) == {f"{marks[passed]} sales.csv": workspaces.FORMER} and names_of(inside("dan", shared)) == {f"{marks[shared]} sales.csv": workspaces.FORMER}
          and names_of(inside("gus", mixed)) == {f"{marks[mixed]} sales.csv": workspaces.FORMER})
    check("neither her address nor her id is anywhere, an invitation to her included", everywhere(db, "fay@example.com") == everywhere(db, str(people["fay"].user_id)) == [], (everywhere(db, "fay@example.com"), everywhere(db, str(people["fay"].user_id))))
    check("... but one to an address that somebody else has too waits for that person, and the ones she had made are gone", rows("SELECT email FROM workspace_invitations") == [("shared@example.com",)]
          and [i["team"] for i in send(people["eve"], "/workspaces").json()["invitations"]] == ["Other"], rows("SELECT email FROM workspace_invitations"))
    opened = send(inside("gus", passed), f"/datasets/{id_of(inside('gus', passed), marks[passed] + ' sales.csv')}/open", {}).json()
    check("... and the new owner can open and delete it", opened["success"] and send(inside("gus", passed), f"/datasets/{id_of(inside('gus', passed), marks[passed] + ' sales.csv')}", method="DELETE").json() == {"success": True})

    print("\n== the others leave while it runs ==")
    late, empty = signed.team("Late", dan="owner", gus="owner", eve="viewer", cleo="editor"), signed.team("Empty", dan="owner", gus="owner")
    fill(inside("dan", empty), "MARKEMPTY", answers=False)
    stop = erase._stop_work

    def they_leave(*a, **k):
        for team in (late, empty):
            root.execute("DELETE FROM workspace_members WHERE workspace_id = %s AND user_id = %s", (team, gus))
        return stop(*a, **k)
    erase._stop_work = they_leave
    settle = {t["id"]: "delete" for t in accounts.teams_to_settle(people["dan"].user_id.person)}
    out = delete_me("dan", **settle)
    erase._stop_work = stop
    check("the deletion does not wait for another answer: the editor owns the team now", out["success"] and roles(late) == {"cleo": "owner", "eve": "viewer"}, (out, roles(late)))
    check("a team that has nobody left goes too", erase.resume() and rows("SELECT 1 FROM workspaces WHERE id = %s", empty) == [] and everywhere(db, "MARKEMPTY") == [], everywhere(db, "MARKEMPTY"))
    check("no team is without an owner, and no job without a person waits", rows("SELECT name FROM workspaces w WHERE NOT EXISTS (SELECT 1 FROM workspace_members m WHERE m.workspace_id = w.id AND m.role = 'owner')") == []
          and rows("SELECT 1 FROM jobs WHERE created_by IS NULL AND status IN ('waiting', 'running')") == [])
    check("the chain verifies at the end, and nothing is noted", one.chain_holds() and rows("SELECT path FROM erasures") == [])
    root.close()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
