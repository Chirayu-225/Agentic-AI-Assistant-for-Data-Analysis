"""
test_history.py - what a user was answered is kept as it was shown, for that user only, and claims no more when reopened.

Through the real API with two users. A second, new process plays the restarted backend: the same database and data folder,
nothing in memory, and a model that fails the test when it is asked. The models are stand-ins that count their calls.
  * questions, a follow-up, an Auto-Analyze report with a redrawn chart and a join: listed, and opened exactly as they were
  * after a restart the same, the join's download included; opening anything asks no model
  * cross-checked stays cross-checked; a join or a document answer never becomes it, whatever the stored answer says
  * after the data was cleaned again the saved answer says so, and nothing computed from newer data gets into an old report
  * saving that fails or is slow costs the user nothing but a sentence
  * keys, passwords and tokens in a question, an answer or a connection are not in the database
  * a join's table is recorded only when its file is in place; what a stop leaves behind is removed
  * the owner filter and the database's row rules each hold on their own

Run from the "AST 2.0" folder:   python -m tests.api.test_history
"""
import contextlib
import gzip
import io
import json
import os
import subprocess
import sys
import time
import uuid

from tests.support import signed, signing

os.environ["RATE_LIMIT_ENABLED"] = "0"
FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
SALES = "region,amount,customer_id\n" + "".join(f"{['north', 'south', 'east'][i % 3]},{i * 10},C{i % 4}\n" for i in range(1, 31)) + "north,300,C2\n"
PEOPLE = "customer_id,country\n" + "".join(f"C{i},Land{i}\n" for i in range(4))
PLAN = '{"select":[{"agg":"sum","column":"amount","as":"total"}],"group_by":["region"]}'
JOIN = ('REASONING: every sale with its country.\n\n```python\nresult = con.sql("""\nSELECT s.region, s.amount, p.country FROM sales s JOIN people p ON s.customer_id = p.customer_id ORDER BY s.amount\n""").df()\n```')
CHART = {"title": "Amount by region", "why": "1", "resultType": "chart", "code": "fig = px.bar(df)", "resultData": {"data": [{"type": "bar", "x": ["north", "south"], "y": [3, 4]}], "layout": {"title": {"text": "Amount"}}}}
BROKEN = {"title": "Amount over time", "why": "2", "resultType": "error", "resultData": None, "error": None, "failed": True, "spec": "line of amount over time"}
REPORT = {"success": True, "filename": "sales.csv", "droppedUnverified": 1, "chartsError": None, "error": None, "insights": [
    {"finding": "North sells most.", "action": "Look north.", "question": "which region?", "code": "df.groupby('region')", "evidence": "north 3", "verified": True},
    {"finding": "South is close.", "action": "Keep an eye on it.", "question": "and second?", "code": "df", "evidence": "south 2", "verified": False}], "charts": [CHART, BROKEN]}
asked = {"model": 0}
KEY = "gsk_" + "a1B2c3D4" * 5
PLANTED = {"a Groq key": KEY, "a GitHub token": "ghp_" + "Z9y8X7w6" * 4, "a Google token": "ya29." + "a0AfB_by" * 4, "a signed token": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJlLXBhcnQ", "a password": "hunter2secret",
           "a password in an address": "pa55-in-url", "a private key": "MIIEvQIBADANBg"}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def start(model_allowed=True):
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from analysis import query_engine
    from llm import llm_provider
    api.SERVICE_SECRET = signing.SERVICE_SECRET

    def model(prompt, *a, **k):
        asked["model"] += 1
        if not model_allowed:
            raise AssertionError("a saved answer must not ask a model")
        return JOIN if "con.sql" in prompt else PLAN if os.environ.get("AST_QUERY_PLAN") != "0" else f"result = df['amount'].max()  # {KEY}"

    def service(answer):
        def run(*a, **k):
            model("")
            return json.loads(json.dumps(answer))
        return run
    query_engine.llm_with_fallback = llm_provider.llm_with_fallback = llm_provider._call = model
    api.run_auto_analyze = service(REPORT)
    api.answer_followup = service({"success": True, "answer": "**Because** of C2.", "error": None})
    api.redo_chart = service({"success": True, "redosLeft": 1, "chart": {**CHART, "title": BROKEN["title"], "why": "2"}})
    return api


def send(who, path, body=None, method=None):
    with contextlib.redirect_stdout(io.StringIO()):
        return who.request(method or ("GET" if body is None else "POST"), path, headers=H, **({} if body is None else {"json": body}))


def everything(who) -> dict:
    """The whole history as the pages get it: every list, and every item opened."""
    lists = {f"{route} {tab}": send(who, f"{route}?kind={tab}").json() for route in ("/history", "/results") for tab in ("all", "questions", "auto_analyze", "joins", "documents")}
    opened = {i["id"]: send(who, f"/{'history' if i['type'] == 'answer' else 'results'}/{i['id']}").json() for i in lists["/history all"]["items"]}
    files = {i["id"]: send(who, "/multi-table/result", {"resultId": i["id"], "kind": "csv"}).text for i in lists["/results joins"]["items"]}
    return {"lists": lists, "opened": opened, "downloads": files}


def restarted(given: dict) -> None:
    """The second process."""
    api = start(model_allowed=False)
    made = {name: signed.SignedClient(api.app, tuple(who)) for name, who in given["who"].items()}
    out = {"asha": everything(made["asha"]), "ben": everything(made["ben"]), "asked": asked["model"],
           "ben opens hers": [send(made["ben"], p.format(i)).json() for i in given["ids"] for p in ("/history/{}", "/results/{}")]}
    with open(given["out"], "w", encoding="utf-8") as f:
        json.dump(out, f)
    raise SystemExit(0)


def restart(asha, ben, ids) -> dict:
    from tests import ROOT
    out = os.path.join(os.environ["AST_TEST_STATE"], "restarted.json")
    given = {"who": {"asha": asha.who, "ben": ben.who}, "ids": ids, "out": out}
    r = subprocess.run([sys.executable, "-m", "tests.api.test_history", "--restarted", json.dumps(given)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=200)
    if r.returncode:
        raise RuntimeError(r.stderr[-2000:])
    with open(out, encoding="utf-8") as f:
        return json.load(f)


def main():
    db = signed.database()
    api = start()
    from auth import accounts
    from ingestion import data_connectors
    from storage import database, datasets, result_store, saved
    asha = signed.client(api)
    ben = asha.another("ben")
    upload = lambda who, data, name: who.post("/upload", content=data.encode(), headers={**H, "x-filename": name}).json()["url"]
    sales, people = upload(asha, SALES, "sales.csv"), upload(asha, PEOPLE, "people.csv")
    file = {"fileUrl": sales, "filename": "sales.csv"}
    send(asha, "/profile", file)
    of = lambda r: f"/{'history' if r['saved']['type'] == 'answer' else 'results'}/{r['saved']['id']}"
    visible = lambda r: {k: v for k, v in r.items() if k not in ("saved", "datasetVersion", "plan", "sql", "retried", "verification", "planFallback", "resultId", "error")}

    print("== answers are saved as they were shown ==")
    question = "Give me the sum of amount for each region, largest first"
    q1 = send(asha, "/analyze", {**file, "query": question}).json()
    check("(the first answer was cross-checked)", q1["success"] and q1["verification"]["status"] == "verified" and "cross-checked by" in q1["basis"], q1)
    os.environ["AST_QUERY_PLAN"] = "0"
    q2 = send(asha, "/analyze", {**file, "query": "the peak, as code"}).json()
    report = send(asha, "/auto-analyze", file).json()
    follow = send(asha, "/auto-analyze/follow-up", {**file, "insights": [{"finding": "f", "action": "a"}], "question": "Why north?", "reportId": report["saved"]["id"]}).json()
    redo = send(asha, "/auto-analyze/chart", {**file, "title": BROKEN["title"], "spec": BROKEN["spec"], "why": "2", "reportId": report["saved"]["id"]}).json()
    tables = [{"alias": "sales", **file}, {"alias": "people", "fileUrl": people, "filename": "people.csv"}]
    join = send(asha, "/multi-table/query", {"datasets": tables, "query": "sales with their country"}).json()
    check("every answer says where it was saved", all(set(r["saved"]) == {"type", "id"} for r in (q1, q2, report, follow, redo, join)), [r.get("saved") for r in (q1, q2, report, follow, redo, join)])
    before_opening = asked["model"]
    o1 = send(asha, of(q1)).json()
    check("a question: every visible part of the answer, unchanged", visible(o1["response"]) == visible(q1) and o1["question"] == question, (o1, q1))
    check("... with its cross-check, its dataset and its version", o1["item"]["status"] == "cross_checked" and o1["response"]["verification"] == {"status": "verified"}
          and o1["item"]["datasets"] == ["sales.csv"] and o1["item"]["versionNo"] == 1 and o1["sources"][0]["changed"] is False, o1)
    o2 = send(asha, of(q2)).json()
    check("one that was not cross-checked says so", o2["item"]["status"] == "not_checked" and visible(o2["response"])["resultData"] == q2["resultData"], o2["item"])
    o3 = send(asha, of(report)).json()
    check("a report: its findings with their verified marks, and what was left out", o3["response"]["insights"] == REPORT["insights"] and o3["response"]["droppedUnverified"] == 1
          and o3["item"] == {**o3["item"], "status": "findings", "findings": 2, "verified": 1, "title": "Auto-Analyze, 2 findings"}, o3["item"])
    check("... its charts, the redrawn one in the place of the failed one, counted", o3["response"]["charts"][0] == CHART and o3["response"]["charts"][1]["resultData"] == CHART["resultData"]
          and "failed" not in o3["response"]["charts"][1] and o3["redosUsed"] == {"1": 1}, (o3["response"]["charts"], o3["redosUsed"]))
    check("... and the follow-up", o3["response"]["followUps"] == [{"question": "Why north?", "answer": "**Because** of C2.", "fallbackUsed": False}], o3["response"]["followUps"])
    o4 = send(asha, of(follow)).json()
    check("the follow-up is in the history too, and leads to its report", o4["item"]["kind"] == "follow_up" and o4["response"]["answer"] == "**Because** of C2." and o4["response"]["reportId"] == report["saved"]["id"], o4)
    o5 = send(asha, of(join)).json()
    check("a join: the table, the SQL, how the tables connect, the checks", visible(o5["response"]) == visible(join) and o5["response"]["relationships"]["links"] and "JOIN people" in o5["response"]["code"]
          and o5["response"]["joinCheck"]["recount"]["status"] == "matched", o5)
    check("... every dataset and version it used, with the name it had", [(s["name"], s["alias"], s["versionNo"]) for s in o5["sources"]] == [("people.csv", "people", 1), ("sales.csv", "sales", 1)], o5["sources"])
    check("... and it is BETA, even though its recount matched", o5["item"]["status"] == "beta" and "verification" not in o5["response"])
    check("opening them asked no model", asked["model"] == before_opening, asked)
    failed = send(asha, "/multi-table/query", {"datasets": tables[:1], "query": "x"}).json()
    check("a request that failed is no answer and is not saved", failed["success"] is False and "saved" not in failed)

    print("\n== the list ==")
    items = lambda who=asha, q="": send(who, "/history" + q).json()
    titles = lambda q: [i["title"] for i in items(q=q)["items"]]
    check("everything, the newest first", titles("") == ["sales with their country", "Why north?", "Auto-Analyze, 2 findings", "the peak, as code", question], titles(""))
    for tab, want in {"questions": 3, "auto_analyze": 1, "joins": 1, "documents": 0, "nonsense": 5}.items():
        check(f"the tab {tab}: {want}", items(q=f"?kind={tab}")["total"] == want)
    check("search looks in questions and in dataset names, whatever the case", titles("?search=NORTH") == ["Why north?"] and titles("?search=people.CSV") == ["sales with their country"] and titles("?search=%25") == [])
    check("only results on the other list", [i["kind"] for i in send(asha, "/results").json()["items"]] == ["join", "auto_analyze"])
    source = saved.source_of(datasets.find(asha.user_id, sales, "sales.csv"))
    many = [saved.save_answer(asha.user_id, "question", source, f"number {n}", '{"success": true}') for n in range(saved.PAGE + 2)]
    one, two = items(q="?search=number&page=1"), items(q="?search=number&page=2")
    check("pages, without a gap or a repeat", one["pages"] == 2 and one["total"] == len(many) and len(one["items"]) == saved.PAGE and {i["id"] for i in one["items"] + two["items"]} == set(map(str, many)), (one["pages"], one["total"]))
    with db.connect("ast_owner") as c:
        c.execute("DELETE FROM history WHERE question LIKE 'number %'")

    print("\n== a new backend process ==")
    upload(ben, PEOPLE, "ben.csv")
    send(ben, "/analyze", {"fileUrl": upload(ben, SALES, "sales.csv"), "filename": "sales.csv", "query": "Ben's own question"})
    before = json.loads(json.dumps(everything(asha)))
    check("(the download has every row)", len(list(before["downloads"].values())[0].split()) == 32, before["downloads"])
    ids = [r["saved"]["id"] for r in (q1, report, join)]
    after = restart(asha, ben, ids)
    for part in before:
        check(f"{part}: the same as before", after["asha"][part] == before[part], (after["asha"][part], before[part]))
    check("no model was asked for any of it", after["asked"] == 0, after["asked"])
    check("Ben has his own history and none of hers", [i["title"] for i in after["ben"]["lists"]["/history all"]["items"]] == ["Ben's own question"], after["ben"]["lists"]["/history all"])
    nothing = send(ben, "/history/" + str(uuid.uuid4())).json()
    check("... and opens hers as if they had never existed", nothing["success"] is False and all(r == nothing for r in after["ben opens hers"]), after["ben opens hers"])
    result_store.clear()
    for kind in ("csv", "xlsx"):
        a, b = (send(ben, "/multi-table/result", {"resultId": i, "kind": kind}) for i in (join["saved"]["id"], "0" * 32))
        check(f"her saved table as {kind}: the same refusal as for one that never was", a.content == b.content and a.json()["success"] is False, a.text[:200])
    made = send(asha, "/multi-table/result", {"resultId": join["saved"]["id"], "kind": "dataset"}).json()
    with db.connect("ast_owner") as c:
        origin = c.execute("SELECT origin_result_id FROM datasets WHERE source = 'join'").fetchall()
    check("a saved join becomes a dataset that knows where it came from", made["success"] and origin == [(uuid.UUID(join["saved"]["id"]),)], (made, origin))

    print("\n== somebody else's report ==")
    ben_report = send(ben, "/auto-analyze", {"fileUrl": sales, "filename": "sales.csv"}).json()["saved"]["id"]
    ben_before = send(ben, "/results/" + ben_report).json()
    for path, body in {"/auto-analyze/follow-up": {"insights": [], "question": "q?"}, "/auto-analyze/chart": {"title": BROKEN["title"], "spec": BROKEN["spec"]}}.items():
        a, b = (send(asha, path, {**file, **body, "reportId": i}).json() for i in (ben_report, str(uuid.uuid4())))
        a["saved"].pop("id", None), b["saved"].pop("id", None)
        check(f"{path}: Ben's report and one that never existed are the same to Asha", a == b and a["saved"]["note"] == api.NOT_IN_REPORT, (a, b))
    check("... and his report is as it was", send(ben, "/results/" + ben_report).json() == ben_before)

    print("\n== the data is cleaned again ==")
    r = send(asha, "/clean/duplicates", file).json()
    old, old_report, old_join = (send(asha, of(x)).json() for x in (q1, report, join))
    check("(a new version was made)", r["removed"] == 1, r)
    check("an old answer says that its data has changed, and is itself the same", old["sources"][0] == {**old["sources"][0], "versionNo": 1, "currentVersionNo": 2, "changed": True} and old["response"] == o1["response"], old["sources"])
    check("so do the report and the join, the latter for the changed dataset only", old_report["sources"][0]["changed"] and [s["changed"] for s in old_join["sources"]] == [False, True])
    late = send(asha, "/auto-analyze/follow-up", {**file, "insights": [], "question": "And now?", "reportId": report["saved"]["id"]}).json()
    chart = send(asha, "/auto-analyze/chart", {**file, "title": BROKEN["title"], "spec": BROKEN["spec"], "reportId": report["saved"]["id"]}).json()
    check("an answer from newer data does not get into the old report, and the user is told", late["saved"]["note"] == chart["saved"]["note"] == api.NOT_IN_REPORT
          and send(asha, of(report)).json() == old_report, (late["saved"], chart["saved"]))
    check("... but it is in the history, with its own version", send(asha, of(late)).json()["item"]["versionNo"] == 2 and "reportId" not in send(asha, of(late)).json()["response"])
    check("a new question is on the new version", send(asha, of(send(asha, "/analyze", {**file, "query": "the peak, as code"}).json())).json()["item"]["versionNo"] == 2)

    print("\n== an answer never claims more than it did ==")
    lie = json.dumps({"success": True, "verification": {"status": "verified"}, "answer": "x", "insights": []})
    with db.connect("ast_owner") as c:
        c.execute("UPDATE results SET response = %s WHERE id = %s", (saved._pack({"status": "cross_checked"}, lie), join["saved"]["id"]))
        doc = c.execute("INSERT INTO documents (workspace_id, name, file_sha256, file_type, status) VALUES (%s, 'a.pdf', %s, 'pdf', 'ready') RETURNING id", (asha.user_id, "0" * 64)).fetchone()[0]
        doc_answer = c.execute("INSERT INTO history (workspace_id, kind, document_id, question, response) VALUES (%s, 'document_question', %s, 'notice?', %s) RETURNING id",
                               (asha.user_id, doc, saved._pack({"status": "cross_checked"}, lie))).fetchone()[0]
        c.execute("ALTER TABLE history DISABLE TRIGGER history_fixed")
        c.execute("UPDATE history SET response = %s WHERE id = %s", (saved._pack({"status": "cross_checked"}, lie), follow["saved"]["id"]))
        c.execute("ALTER TABLE history ENABLE TRIGGER history_fixed")
    listed = {i["id"]: i["status"] for i in items()["items"]}
    check("a join and a document answer are BETA in the list, whatever is stored", listed[join["saved"]["id"]] == listed[str(doc_answer)] == "beta", listed)
    opened = {i: send(asha, p + i).json()["item"]["status"] for p, i in (("/results/", join["saved"]["id"]), ("/history/", str(doc_answer)), ("/history/", follow["saved"]["id"]))}
    check("... and when opened; a follow-up is never cross-checked either", list(opened.values()) == ["beta", "beta", "not_checked"], opened)
    with db.connect("ast_app") as c:
        c.execute("SELECT set_config('ast.user_id', %s, true), set_config('ast.workspace_id', %s, true)", (asha.user_id, asha.user_id))
        try:
            c.execute("UPDATE history SET question = 'other' WHERE id = %s", (q1["saved"]["id"],))
            refused = False
        except Exception:
            refused = True
    check("the app itself cannot change a saved answer", refused)

    print("\n== when saving goes wrong ==")
    real = saved.save_answer, saved.save_result, api.SAVE_WAIT_S
    for label, broken in {"the database refuses": lambda *a, **k: (_ for _ in ()).throw(database.DatabaseUnavailable()), "a fault of our own": lambda *a, **k: 1 / 0}.items():
        saved.save_answer = saved.save_result = broken
        count = items()["total"]
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            got = asha.post("/analyze", json={**file, "query": "the peak, as code"}, headers=H).json()
        others = [send(asha, p, b).json() for p, b in (("/auto-analyze", file), ("/auto-analyze/follow-up", {**file, "insights": [], "question": "q"}), ("/multi-table/query", {"datasets": tables, "query": "q"}))]
        check(f"{label}: the answer arrives whole, with one plain sentence", got["resultData"] == 300 and got["success"] and got["saved"] == {"note": "This answer could not be saved, so it will not be in your History."}, got)
        check("... for reports, follow-ups and joins too", all(o["success"] and o["saved"] == got["saved"] for o in others) and others[0]["insights"] and others[2]["resultData"], [o.get("saved") for o in others])
        check("... said once in the log, without the question", log.getvalue().count("was not saved") == 1 and "peak" not in log.getvalue(), log.getvalue())
        check("... and nothing is in the history", items()["total"] == count)
    api.SAVE_WAIT_S = 0.3
    saved.save_answer = lambda *a, **k: time.sleep(2)
    began = time.time()
    got = send(asha, "/analyze", {**file, "query": "the peak, as code"}).json()
    took = time.time() - began
    api.SAVE_WAIT_S = 30
    saved.save_answer = lambda *a, **k: uuid.uuid4()
    began = time.time()
    send(asha, "/analyze", {**file, "query": "the peak, as code"})
    check("slow saving does not hold the answer up", got["resultData"] == 300 and got["saved"] == {"note": api.NOT_SAVED_YET} and took < (time.time() - began) + 1.5, (took, got.get("saved")))
    saved.save_answer, saved.save_result, api.SAVE_WAIT_S = real

    print("\n== secrets ==")
    os.environ["EXAMPLE_API_KEY"] = own = "this-servers-own-key-0123"
    words = (f"my key is {KEY} and {PLANTED['a GitHub token']}, bearer {PLANTED['a Google token']}, {PLANTED['a signed token']}, password={PLANTED['a password']} "
             f"postgres://bob:{PLANTED['a password in an address']}@db/x -----BEGIN PRIVATE KEY-----\n{PLANTED['a private key']}\n-----END PRIVATE KEY----- {own}: the peak, as code")
    s1 = send(asha, "/analyze", {**file, "query": words}).json()
    s2 = send(asha, "/multi-table/query", {"datasets": tables, "query": words}).json()
    s3 = send(asha, "/auto-analyze/follow-up", {**file, "insights": [], "question": words}).json()
    fetch = data_connectors.fetch_mysql, data_connectors.fetch_postgres, data_connectors.fetch_drive
    import pandas as pd
    frame = pd.DataFrame({"amount": [1, 2]})
    data_connectors.fetch_mysql, data_connectors.fetch_postgres = lambda *a, **k: (frame, False), lambda *a, **k: (frame, False, "public.stock")
    data_connectors.fetch_drive = lambda *a, **k: (b"amount\n1\n", "shared.csv")
    login = {"host": "db.internal.example", "port": 3306, "user": "reader_login", "password": "connect0r-pass", "database": "shop", "table": "stock"}
    drive = "https://drive.google.com/file/d/" + "D" * 30 + "/view?resourcekey=0-res0urceKey"
    imported = [send(asha, p, b).json() for p, b in (("/connect/mysql", login), ("/connect/postgres", login), ("/connect/google-drive", {"link": drive}))]
    data_connectors.fetch_mysql, data_connectors.fetch_postgres, data_connectors.fetch_drive = fetch
    for i in imported:
        send(asha, "/analyze", {"fileUrl": i["url"], "filename": i["filename"], "query": "the peak, as code"})
    check("(those answers were saved, and shown as before)", all(r["success"] and r["saved"].get("id") for r in (s1, s2, s3)) and KEY in s1["code"], [r.get("saved") for r in (s1, s2, s3)])
    with db.connect("ast_owner") as c:
        kept = [str(r) for t in ("datasets", "dataset_versions", "result_sources") for r in c.execute(f"SELECT * FROM {t}")]
        for t, name in (("history", "question"), ("results", "title")):
            kept += [text + gzip.decompress(bytes(data)).decode() for text, data in c.execute(f"SELECT {name}, response FROM {t}")]
    everywhere = "\n".join(kept)
    for label, secret in {**PLANTED, "this server's own key": own, "a connection's password": login["password"], "its login": login["user"], "its host": login["host"], "the Drive link": "D" * 30, "its key": "res0urceKey"}.items():
        check(f"{label} is nowhere in what is kept", secret not in everywhere, everywhere[max(everywhere.find(secret) - 60, 0):][:160] if secret in everywhere else "")
    check("(there is something to look through, and the rest of the question is there)", "the peak, as code" in everywhere and everywhere.count("[hidden]") >= 8, everywhere.count("[hidden]"))
    from security.secret_text import without_secrets
    for plain in ("total sales by region", "the password column is empty", "secret santa budget", "tokens = 5", "https://example.com/a?b=1", 'df["password"].nunique()', "sk-12", "what is 10:30@noon?"):
        check(f"ordinary words stay: {plain}", without_secrets(plain) == plain, without_secrets(plain))

    print("\n== a stop while a join is saved ==")
    folder = saved.folder(asha.user_id)
    files = lambda: sorted(os.listdir(folder))
    before_files, order = files(), []
    real_transaction = saved.database.transaction

    @contextlib.contextmanager
    def watched(owner=None):
        order.append([n for n in files() if n not in before_files])
        with real_transaction(owner) as c:
            yield c
            raise KeyboardInterrupt
    new, body = uuid.uuid4(), json.dumps({"success": True})
    saved.database.transaction = watched
    try:
        saved.save_result(asha.user_id, new, "join", "t", body, [source], frame)
    except KeyboardInterrupt:
        pass
    saved.database.transaction = real_transaction
    check("the file is in place under its final name before anything is recorded", order == [[f"{new}.parquet"]], order)
    check("a stop leaves no result behind", saved.get_result(asha.user_id, str(new)) is None and f"{new}.parquet" in files())
    for n in files():
        os.utime(os.path.join(folder, n), (time.time() - 7200,) * 2)
    check("the next start removes the file nobody recorded, and no other", datasets.sweep(accounts.is_known) == 1 and files() == before_files, files())
    good = [i["id"] for i in send(asha, "/results?kind=joins").json()["items"] if i["id"] != join["saved"]["id"]][0]
    path = os.path.join(folder, good + ".parquet")
    with open(path, "r+b") as f:
        f.seek(200)
        byte = f.read(1)
        f.seek(200)
        f.write(bytes([byte[0] ^ 1]))
    result_store.clear()
    r = send(asha, "/multi-table/result", {"resultId": good, "kind": "csv"}).json()
    check("an altered table is not downloaded, and the reason is in plain words", r == {"success": False, "error": str(saved.TableDamaged())}, r)

    print("\n== two users, each rule on its own ==")
    def seen_by_ben():
        mine, total = saved.list_items(ben.user_id)
        theirs = [f(ben.user_id, i) for i in ids for f in (saved.get_answer, saved.get_result)]
        return sorted(i.title for i in mine), total, set(theirs), saved.load_table(ben.user_id, good), {p for p in datasets.recorded(ben.user_id) if not p.startswith("uploads/")}, \
            saved.change_report(ben.user_id, report["saved"]["id"], source, lambda body, redos: json.dumps(body))
    wanted = (["Auto-Analyze, 2 findings", "Ben's own question"], 2, {None}, None, set(), False)
    check("Ben lists, opens, downloads and changes nothing of hers", seen_by_ben() == wanted, seen_by_ben())
    with database.transaction(ben.user_id) as c:
        seen = [c.execute(f"SELECT count(*) FROM {t} WHERE workspace_id = %s", (asha.user_id,)).fetchone()[0] for t in ("history", "results", "result_sources")]
    check("the database's rules alone: a query that forgets the owner sees nothing of hers", seen == [0, 0, 0], seen)
    with db.connect("ast_owner") as c:
        for t in ("history", "results", "result_sources", "datasets", "dataset_versions"):
            c.execute(f"ALTER TABLE {t} DISABLE ROW LEVEL SECURITY")
    check("with those rules switched off: the app's own queries name the owner", seen_by_ben() == wanted, seen_by_ben())

    log = signed.audit_text()
    check("the audit log has no question, id of an answer or user id", not [x for x in ("largest first", q1["saved"]["id"], report["saved"]["id"], asha.user_id, KEY) if x in log])
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--restarted"]:
        restarted(json.loads(sys.argv[2]))
    main()
