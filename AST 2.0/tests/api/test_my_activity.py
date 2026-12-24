"""
test_my_activity.py - "My activity": each user reads their own audit entries in plain words, and nobody else's.

Through the real API with two users, and the page rendered from the real TypeScript.
Run from the "AST 2.0" folder:   python -m tests.api.test_my_activity
"""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import time

from tests.support import signed, signing

os.environ["RATE_LIMIT_ENABLED"] = "0"
FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
WEB = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "AST NextJS"))


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def views(items):
    from tests.frontend.test_dataset_views import HARNESS
    head = HARNESS[:HARNESS.index("const list = load(")]
    script = head + """
const l = load("components/ActivityList"), h = React.createElement, out = (e) => renderToStaticMarkup(e);
process.stdout.write(JSON.stringify({ rows: out(h(l.ActivityRows, { items: JSON.parse(process.argv[3]) })), none: out(h(l.NoActivity, { search: "" })),
  nothing: out(h(l.NoActivity, { search: "<i>x" })), page: out(h(l.default)) }));"""
    r = subprocess.run([shutil.which("node"), "-", WEB, json.dumps(items)], input=script, capture_output=True, text=True, encoding="utf-8", timeout=120)
    check("the page renders under Node", r.returncode == 0, r.stderr[-800:])
    return json.loads(r.stdout) if r.returncode == 0 else None


def main():
    signed.database()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from audit import activity, audit_log, audit_store
    from storage import database
    asha = signed.client(api)
    ben = asha.another("ben")
    upload = lambda who, name, text: who.post("/upload", content=text.encode(), headers={**H, "x-filename": name}).json()["url"]

    def mine(who, **params):
        audit_log.flush(20)
        return who.get("/my-activity", params=params, headers=H).json()

    print("== each user's own entries ==")
    url = upload(asha, "orders.csv", "a,b\n1,2\n")
    upload(ben, "bens secret.csv", "a,b\n3,4\n")
    asha.post("/pii/scan", json={"fileUrl": url, "filename": "orders.csv"}, headers=H)
    dataset = asha.get("/datasets", headers=H).json()["datasets"][0]
    asha.post(f"/datasets/{dataset['id']}/open", headers=H)
    asha.patch(f"/datasets/{dataset['id']}", json={"name": "orders 2025.csv"}, headers=H)
    a, b = mine(asha), mine(ben)
    texts = [(i["text"], i["file"]) for i in a["items"]]
    check("the newest first, in plain words, with the file", texts == [("Renamed a dataset", "orders 2025.csv"), ("Opened a dataset, version 1", "orders.csv"), ("Checked for personal data. Level: none", "orders.csv"),
                                                                      ("Added a file, 8 bytes", "orders.csv")], texts)
    check("Ben has his one entry and nothing of hers", [(i["text"], i["file"]) for i in b["items"]] == [("Added a file, 8 bytes", "bens secret.csv")] and b["total"] == 1, b)
    check("searching for the other's file finds nothing, the same as for a file nobody has", mine(ben, search="orders") == mine(ben, search="zzz") == {"success": True, "items": [], "total": 0, "page": 1, "pages": 1})
    check("nobody's id can be asked for", mine(ben, user=asha.user_id, actor=asha.user_id, owner=asha.user_id) == b)
    with database.transaction() as c:
        check("the database gives no entry when no user is named", c.execute("SELECT count(*) FROM ast_my_activity(%s, 100, 0)", (activity.KINDS,)).fetchone()[0] == 0)
    check("signed out: refused", asha.get("/my-activity", headers={**H, "x-user-assertion": "x"}).status_code == 401)

    print("\n== what the entries say about the user ==")
    entries = signed.audit_entries()
    with signed.database().connect("ast_owner") as c:
        names = {str(r[0]): str(r[1]) for r in c.execute("SELECT id, audit_actor FROM users")}
        raw = " ".join(str(r) for r in c.execute("SELECT body, detail, actor FROM audit_entries"))
    check("the random audit name, never the user id or the email", {e["actor"] for e in entries if e.get("actor")} == set(names.values()) and not [x for x in (*names, "example.com") if x in raw])
    check("entries about a dataset carry its id, so its details can be erased with it", all(e.get("dataset_id") == dataset["id"] for e in entries if e.get("filename") in ("orders.csv", "orders 2025.csv")), entries)

    print("\n== search and pages ==")
    check("a word of the sentence, in any letters", [i["text"] for i in mine(asha, search="RENAMED")["items"]] == ["Renamed a dataset"])
    check("a file name", mine(asha, search="orders 2025")["total"] == 1 and mine(asha, search="orders")["total"] == 4)
    actor = names[asha.user_id]
    for i in range(60):
        audit_log.record("dataset_opened", version=i + 1, actor=actor, filename="many.csv")
    pages = [mine(asha, page=n) for n in (1, 2, 3, 4)]
    seen = [i["text"] for p in pages for i in p["items"]]
    check("25 on a page, every entry once, in order", [len(p["items"]) for p in pages] == [25, 25, 14, 0] and pages[0]["pages"] == 3 and seen[0].endswith("version 60") and len(seen) == 64 and
          seen[:60] == [f"Opened a dataset, version {n}" for n in range(60, 0, -1)], [len(p["items"]) for p in pages])
    found = [mine(asha, search="many", page=n) for n in (1, 3)]
    check("a search has pages too", [len(p["items"]) for p in found] == [25, 10] and found[0]["total"] == 60)

    print("\n== every kind of entry has a plain sentence ==")
    samples = {"upload": {"bytes": 3_000_000}, "sign_in": {"provider": "github"}, "sign_out": {"everywhere": True}, "connect_import": {"source": "mysql", "rows": 1}, "connect_failed": {"source": "google_drive"},
               "pii_redacted": {"counts": {"EMAIL": 2}}, "rate_limited": {"retry_after": 1}, "sandbox_run": {"outcome": "timeout"}, "pii_scan": {"risk": "high"}}
    said = [f(samples.get(k, {})) for k, f in activity.SENTENCES.items()] + [f({}) for f in activity.SENTENCES.values()] + [activity.sentence({"event": "request", "path": p, "status": 429}) for p in activity.REQUESTS]
    check("no code names, no underscores, no brackets", not [t for t in said if re.search(r"[_{}\[\]<>=]|None|null|sha|uuid|traceback", t, re.I)], said)
    check("the listed requests exist", {p for p in activity.REQUESTS} <= {r.path for r in api.app.routes})
    check("... and an entry of a route that is gone still reads well", not {p for p in activity.GONE} & {r.path for r in api.app.routes} and all(f"request POST {p}" in activity.KINDS for p in activity.GONE)
          and activity.sentence({"event": "request", "path": "/clean/agent", "status": 200}) == "Ran the Data Quality Agent")
    audit_log.record("sandbox_blocked", actor=actor, kind="pandas", error="Security block: KeyError at C:\\x\\y.py", code_preview="import os", filename="evil.csv", success=False)
    top = mine(asha)["items"][0]
    check("a blocked calculation is said in words, without its code or error", top["text"] == "A calculation was stopped by the safety rules" and set(top) == {"at", "text", "file", "erased"} and top["file"] == "evil.csv", top)
    check("... and its code cannot be searched for either", mine(asha, search="import os")["total"] == 0)

    print("\n== erased details ==")
    with database.transaction(asha.user_id) as c:
        c.execute("SELECT ast_erase_dataset(%s)", (dataset["id"],))
    left = mine(asha, search="Renamed")["items"]
    check("the entry stays, its file name is gone, and it says so", [(i["text"], i["file"], i["erased"]) for i in left] == [("Renamed a dataset", "", True)] and mine(asha, search="orders")["total"] == 0, left)
    check("the chain still holds", audit_store.verify()["ok"])

    print("\n== an answer does not depend on the audit entries ==")
    real, out = audit_store._write, io.StringIO()
    def broken(*_):
        raise RuntimeError("the disk is full")
    audit_log.reset_for_tests()
    audit_store._write = broken
    with contextlib.redirect_stdout(out):
        url = upload(ben, "after.csv", "a,b\n1,2\n")
        r = ben.post("/profile", json={"fileUrl": url, "filename": "after.csv"}, headers=H).json()
        audit_log.flush(20)
    check("writing fails: uploading and reading a file work as before, and it is said once", r["success"] and r["totalRows"] == 1 and out.getvalue().count("[audit_log] WARNING") == 1, out.getvalue())
    audit_store._write = lambda *entry: (time.sleep(3), real(*entry))
    t = time.time()
    r = ben.post("/profile", json={"fileUrl": url, "filename": "after.csv"}, headers=H).json()
    check("writing is slow: the answer does not wait for it", r["success"] and time.time() - t < 2.5, time.time() - t)
    audit_store._write = real
    audit_log.flush(20)

    print("\n== the administrator's totals read the same entries ==")
    admin = asha.another("root", admin=True)
    s = admin.get("/admin/stats", headers=H).json()["audit"]
    check("the chain in the database is the one that is checked", s["store"] == "database" and s["chain"]["ok"] and s["chain"]["records"] >= 80 and s["eventCounts"]["dataset_opened"] == 61, s)
    check("only totals: no name of a file or a user", not [x for x in ("orders", "many.csv", *names.values()) if x in json.dumps(s)])
    check("not for anybody else", ben.get("/admin/stats", headers=H).status_code == 403)

    if shutil.which("node") and os.path.isdir(os.path.join(WEB, "node_modules", "react-dom")):
        print("\n== the page ==")
        o = views([{"at": "2025-12-20T10:00:00+00:00", "text": "Added a file, 8 bytes", "file": "<b>a</b>.csv", "erased": False}, {"at": "2025-12-20T09:00:00+00:00", "text": "Renamed a dataset", "file": "", "erased": True}])
        if o:
            check("a line: date, sentence, file as text", "20 Dec 2025" in o["rows"] and "Added a file, 8 bytes" in o["rows"] and "&lt;b&gt;a&lt;/b&gt;.csv" in o["rows"], o["rows"])
            check("erased details are named once", o["rows"].count("The details of this entry were deleted.") == 1)
            check("nothing yet, nothing found, and the search box", "Nothing is recorded yet." in o["none"] and "“&lt;i&gt;x”" in o["nothing"] and 'type="search"' in o["page"] and "SEARCH YOUR ACTIVITY" in o["page"])
            check("no Delete button", "delete</button" not in "".join(o.values()).lower())

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
