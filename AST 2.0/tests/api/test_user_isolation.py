"""
test_user_isolation.py - Asha never reaches anything of Ben's, on any route that takes an id.

Through the real API with two signed-in users, real files, real index files and a throwaway PostgreSQL. Only the models are
stand-ins.
  * on every such route Asha gets for Ben's id exactly the answer she gets for an id that never existed: status, body and
    headers; and no file in Ben's folder is opened to find that out. Ben's own request works, so the comparison means something
  * naming somebody else in the request body changes nothing
  * the same file uploaded by both: two copies, two working tables, two sets of cache entries
  * the same document indexed by both: two indexes, and neither opens the other's
  * the per-minute limits count per user; /admin/stats is for administrators

Run from the "AST 2.0" folder:   python -m tests.api.test_user_isolation
"""
import contextlib
import hashlib
import io
import os
import sys
import time

from tests.support import signed, signing

os.environ["AST_QUERY_PLAN"] = "0"
FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
ORDERS = b"order_id,customer_id,amount,note\n" + b"".join(b"%d,%d,%d,x\n" % (i, i % 4, i * 10) for i in range(1, 21)) + b"21,1,210,\n21,1,210,\n"
PEOPLE = b"customer_id,country\n0,Peru\n1,Kenya\n2,Japan\n3,Chile\n"
BEN_TEXT = b"Ben's contract. The notice period is 30 days and the fee is 900 euros."
SHARED_TEXT = b"A leaflet both of them have. The office opens at nine."
ID_FIELDS = {"fileUrl", "docId", "jobId", "resultId", "datasets"}
opened: list = []
sys.addaudithook(lambda event, args: opened.append(str(args[0])) if event == "open" and args else None)


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from analysis import profiler, query_engine
    from audit import audit_ledger
    from rag import index_files, rag_engine
    from storage import cache_layer, datasets, local_store, session_cache, working_table
    asha = signed.client(api)
    ben = asha.another("ben")

    class Embedder:
        def encode(self, texts, **k):
            import numpy as np
            return np.array([[b / 255 for b in hashlib.sha256(t.encode()).digest()[:8]] for t in texts])
    rag_engine.get_embed_model = lambda: Embedder()
    rag_engine.llm_chat_call = lambda prompt, *a, **k: "- It says so [Passage 1]."
    join = 'REASONING: r.\n\n```python\nresult = con.sql("""SELECT o.order_id, o.amount, c.country FROM orders o JOIN people c ON o.customer_id = c.customer_id""").df()\n```'
    query_engine.llm_with_fallback = lambda prompt, *a, **k: join if "con.sql" in prompt else "result = df['amount'].sum()"
    ok = lambda *a, **k: {"success": True, "stub": True}
    # several model calls each, and tested elsewhere: here only who may reach them matters
    for name in ("run_auto_analyze", "redo_chart", "answer_followup", "run_cleaning_agent"):
        setattr(api, name, ok)
    from jobs import dataset_jobs
    dataset_jobs.run_auto_analyze = dataset_jobs.run_cleaning_agent = ok

    def send(who, path, body, **extra):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            return who.post(path, json={**body, **extra}, headers=H)

    def upload(who, data, name):
        signed.reset_limits()
        return who.post("/upload", content=data, headers={**H, "x-filename": name}).json()["url"]

    print("== Ben's things ==")
    orders, people = upload(ben, ORDERS, "orders.csv"), upload(ben, PEOPLE, "people.csv")
    contract = upload(ben, BEN_TEXT, "contract.txt")
    made = send(ben, "/rag/index", {"fileUrl": contract, "filename": "contract.txt"}).json()
    job = send(ben, "/rag/index/start", {"fileUrl": contract, "filename": "contract.txt"}).json()["jobId"]
    long = send(ben, "/auto-analyze/start", {"fileUrl": orders, "filename": "orders.csv"}).json()["jobId"]
    tables = [{"alias": "orders", "fileUrl": orders, "filename": "orders.csv"}, {"alias": "people", "fileUrl": people, "filename": "people.csv"}]
    joined = send(ben, "/multi-table/query", {"datasets": tables, "query": "orders with their country"}).json()
    check("Ben has files, a document, a job and a join result", made.get("doc_id") and job and joined.get("resultId"), (made, joined))
    own = [upload(asha, PEOPLE, "mine.csv")][0]                # Asha has files too: the same one as Ben's "people"
    nobody = "local://" + "0" * 32

    print("\n== Asha asks for them, on every route that takes an id ==")
    file = lambda url: {"fileUrl": url, "filename": "orders.csv"}
    story = {"insights": [{"finding": "f", "action": "a"}], "question": "q"}
    cases = {       # path: (body with Ben's id, the same body with an id that never existed)
        "/analyze": [{**file(u), "query": "total amount"} for u in (orders, nobody)],
        **{p: [file(u) for u in (orders, nobody)] for p in ("/profile", "/clean", "/pii/scan", "/data-checks", "/clean/agent", "/clean/fill", "/clean/audit",
                                                              "/clean/audit/csv", "/clean/duplicates", "/auto-analyze", "/rag/index", "/rag/index/start",
                                                              "/auto-analyze/start", "/clean/agent/start", "/jobs/latest", "/feeds/offer")},
        **{p: [{**file(u), **more} for u in (orders, nobody)] for p, more in (("/privacy/preview", {}), ("/privacy/allow", {}), ("/privacy/column", {"column": "amount", "private": True}))},
        "/clean/scale": [{**file(u), "columns": ["amount"]} for u in (orders, nobody)],
        "/auto-analyze/chart": [{**file(u), "title": "t", "spec": "s"} for u in (orders, nobody)],
        "/auto-analyze/follow-up": [{**file(u), **story} for u in (orders, nobody)],
        "/multi-table/query": [{"query": "q", "datasets": [{"alias": "a", "fileUrl": own, "filename": "mine.csv"}, {"alias": "b", "fileUrl": u, "filename": "orders.csv"}]} for u in (orders, nobody)],
        "/multi-table/result": [{"resultId": i, "kind": "csv"} for i in (joined["resultId"], "0" * 32)],
        "/rag/index/status": [{"jobId": i} for i in (job, "0" * 32)],
        "/rag/index/cancel": [{"jobId": i} for i in (job, "0" * 32)],
        "/jobs/status": [{"jobId": i} for i in (long, "0" * 32)],
        "/jobs/cancel": [{"jobId": i} for i in (long, "0" * 32)],
        "/rag/query": [{"docId": i, "filename": "contract.txt", "query": "the notice period?"} for i in (made["doc_id"], "0" * 16)],
        "/rag/insights": [{"docId": i, "filename": "contract.txt"} for i in (made["doc_id"], "0" * 16)],
    }
    takes_id = {r.path for r in api.app.routes if getattr(r, "body_field", None) is not None
                and ID_FIELDS & set(getattr(r.body_field.field_info.annotation, "model_fields", {}))}
    check("the list below has every route whose request names a file, document, job or result", takes_id == set(cases), takes_id ^ set(cases))
    secrets = [ben.user_id, "Kenya", "900 euros", "30 days"]
    for path, (his, none) in cases.items():
        opened.clear()
        a, b = send(asha, path, his), send(asha, path, none)
        same = [(r.status_code, r.content, {k: v for k, v in r.headers.items() if k != "x-request-id"}) for r in (a, b)]
        check(f"{path}: Ben's id and one that never existed get the same answer", same[0] == same[1] and a.status_code == 200
              and a.json()["success"] is False, (a.text, b.text))
        touched = [p for p in opened if ben.user_id in p]
        check(f"{path}: ... and nothing of his is opened to find out", not touched, touched)
        check(f"{path}: ... not even when the request claims to be his", send(asha, path, his, sessionId=ben.user_id, userId=ben.user_id).content == a.content)
        check(f"{path}: nothing of his is in the answer", not [s for s in secrets if s in a.text], a.text)
        if path == "/multi-table/query":
            his = {"query": "q", "datasets": tables}
        mine = send(ben, path, his)
        check(f"{path}: Ben himself gets an answer", mine.status_code == 200 and ("json" not in mine.headers["content-type"] or mine.json()["success"] is True), mine.text[:300])
    for kind in ("xlsx", "dataset"):
        a, b = (send(asha, "/multi-table/result", {"resultId": i, "kind": kind}) for i in (joined["resultId"], "0" * 32))
        check(f"/multi-table/result as {kind}: the same answer too", a.content == b.content and a.json()["success"] is False, a.text)
    first = send(asha, "/multi-table/query", {"query": "q", "datasets": [{"alias": "b", "fileUrl": orders, "filename": "o.csv"}, {"alias": "a", "fileUrl": own, "filename": "m.csv"}]})
    opened.clear()
    send(asha, "/multi-table/query", cases["/multi-table/query"][0])
    check("a join with one foreign table reads none of its tables, wherever it stands in the list",
          first.json()["success"] is False and not [p for p in opened if asha.user_id in p and p.endswith(".bin")], opened)
    for bad in ("local://../../" + ben.user_id + "/uploads/" + orders[8:], "local://..\\..\\" + ben.user_id + "\\uploads\\" + orders[8:], orders + "/../x", "file:///etc/passwd"):
        r = send(asha, "/profile", file(bad)).json()
        check(f"an address made to leave the folder reads nothing: {bad[:22]!r}", r["success"] is False)

    print("\n== Ben's datasets and saved answers, on the routes that name one in the address ==")
    ids = {d["name"]: d["id"] for d in ben.get("/datasets", headers=H).json()["datasets"]}
    check("Ben has a list, without his document", set(ids) == {"orders.csv", "people.csv"}, ids)
    ids["answer"] = send(ben, "/analyze", {"fileUrl": orders, "filename": "orders.csv", "query": "what is the sum of amount?"}).json()["saved"]["id"]
    ids["result"] = joined["saved"]["id"]
    ask = lambda who, method, path, body=None: (signed.reset_limits(), who.request(method, path, headers=H, **({"json": body} if body is not None else {})))[1]
    named = {("GET", "/datasets/{dataset_id}"): None, ("PATCH", "/datasets/{dataset_id}"): {"name": "mine now.csv"}, ("POST", "/datasets/{dataset_id}/open"): {},
             ("GET", "/datasets/{dataset_id}/cleaning"): None, ("POST", "/datasets/{dataset_id}/cleaning"): {"answers": [], "agree": True}, ("POST", "/datasets/{dataset_id}/cleaning/back"): {"version": 1, "instead": 2},
             ("GET", "/history/{item_id}"): None, ("GET", "/results/{item_id}"): None,
             ("GET", "/documents/{document_id}"): None, ("POST", "/documents/{document_id}/open"): {},
             **{(m, p): None for p in ("/datasets/{dataset_id}", "/documents/{document_id}", "/history/{item_id}", "/results/{item_id}")
                for m, p in (("GET", p + "/deletion"), ("DELETE", p))}}
    his_id = {"/history/{item_id}": ids["answer"], "/results/{item_id}": ids["result"], "/documents/{document_id}": made["doc_id"],
              "/documents/{document_id}/open": made["doc_id"]}
    his_id.update({p + "/deletion": i for p, i in his_id.items() if not p.endswith("/open")})
    # those of regular tables and metrics are asked in test_bi_isolation.py, which finds them by itself
    in_path = {(m, r.path) for r in api.app.routes if "{" in r.path and r.endpoint.__module__ != "bi_routes" for m in r.methods - {"HEAD"}}
    check("the list here has every route with an id in its address", in_path == set(named), in_path ^ set(named))
    before = ben.get("/datasets", headers=H).json()
    for (method, path), body in named.items():
        answers = []
        for wanted in (his_id.get(path, ids["orders.csv"]), "00000000-0000-4000-8000-000000000000", "not-an-id"):
            opened.clear()
            r = ask(asha, method, path.format(dataset_id=wanted, item_id=wanted, document_id=wanted), body)
            answers.append((r.status_code, r.content, {k: v for k, v in r.headers.items() if k != "x-request-id"}))
            check(f"{method} {path}: nothing of Ben's is opened ({wanted[:8]})", not [p for p in opened if ben.user_id in p], opened)
        check(f"{method} {path}: Ben's id, one that never existed and no id at all get the same answer",
              answers[0] == answers[1] == answers[2] and b'"success":false' in answers[0][1], answers)
        if method not in ("PATCH", "DELETE") and (method, "/cleaning" in path) != ("POST", True):       # that he can: test_deleting.py and test_cleaning_review.py
            check(f"{method} {path}: Ben himself gets an answer", ask(ben, method, path.format(dataset_id=ids["orders.csv"], item_id=his_id.get(path), document_id=his_id.get(path)), body).json()["success"] is True)
    check("... and nothing of his was renamed or deleted", ben.get("/datasets", headers=H).json() == before)
    listed = asha.get("/datasets", headers=H)
    check("Asha's list has only her own", [d["name"] for d in listed.json()["datasets"]] == ["mine.csv"] and listed.json()["total"] == 1, listed.text)
    check("... searching for Ben's file by name too", asha.get("/datasets?search=orders", headers=H).json() == {"success": True, "datasets": [], "total": 0, "groups": []})

    for path in ("/history", "/results"):
        hers, his = (who.get(path, headers=H).json() for who in (asha, ben))
        check(f"{path}: each lists their own", hers == {"success": True, "items": [], "total": 0, "page": 1, "pages": 1} and his["total"] >= 1, (hers, his["total"]))
    hers, his = (who.get("/documents?search=contract", headers=H).json() for who in (asha, ben))
    check("/documents: each lists their own, also when searching for the other's", hers == {"success": True, "documents": [], "total": 0}
          and [d["name"] for d in his["documents"]] == ["contract.txt"], (hers, his))
    check("... and his document answers are in his history only", ben.get("/history?kind=documents", headers=H).json()["total"] >= 1
          and asha.get("/history?kind=documents", headers=H).json()["total"] == 0)

    print("\n== the same file, uploaded by both ==")
    both = ORDERS + b"22,2,220,\n"                     # a file that neither has cleaned: a cleaned one is read from its version
    his, hers = upload(ben, both, "orders.csv"), upload(asha, both, "orders.csv")
    paths = [os.path.join(local_store.upload_dir(u.user_id), his[8:] + ".bin") for u in (asha, ben)]
    check("the same address, two copies", his == hers and paths[0] != paths[1] and all(map(os.path.isfile, paths)), paths)
    for c in (cache_layer, session_cache):
        getattr(c, "clear_all", getattr(c, "clear", None))()
    parses = []
    from ingestion import file_reader
    real = file_reader._read_tabular_file_uncached
    file_reader._read_tabular_file_uncached = lambda data, name, na_policy="legacy": parses.append(1) or real(data, name, na_policy=na_policy)
    answers = []
    for who in (asha, asha, ben, ben):
        answers.append(send(who, "/profile", file(his)).json())
    own = [a.pop("datasetId", None) for a in answers]
    check("... and each names the user's own dataset", own[0] == own[1] != own[2] == own[3] and all(own), own)
    check("each user's request is worked out for that user, once", len(parses) == 2 and all(a == answers[0] for a in answers), len(parses))
    for who in (asha, ben):
        send(who, "/analyze", {**file(his), "query": "what is the sum of amount?"})
        send(who, "/clean/audit", file(his))
    total = lambda who: send(who, "/analyze", {**file(his), "query": "what is the sum of amount?"}).json()["resultData"]
    before = total(ben)
    hers = datasets.find(asha.user_id, his, "orders.csv")
    key = working_table.key(his, hers.id)
    working_table.put(asha.user_id, key, "orders.csv", ORDERS, working_table.get(asha.user_id, key).cleaned_df.head(3), "fill")
    check("Asha's change to her table is in her answers and not in Ben's", total(asha) != before == total(ben), (total(asha), before, total(ben)))
    keys = [k for c in (cache_layer.frame_cache, cache_layer.result_cache) for k in c._data] + [*session_cache._cache, *audit_ledger._store, *profiler._PROFILE_CACHE]
    check("every cache entry begins with its user's id", {k[0] for k in keys} == {asha.user_id, ben.user_id}, {str(k[:2]) for k in keys})
    os.remove(paths[0])
    check("without her copy the file is gone for Asha and still there for Ben", send(asha, "/clean", file(his)).json()["success"] is False
          and send(ben, "/clean", file(his)).json()["success"] is True)

    print("\n== the same document, indexed by both ==")
    ids = {}
    for who in (asha, ben):
        ids[who] = send(who, "/rag/index", {"fileUrl": upload(who, SHARED_TEXT, "leaflet.txt"), "filename": "leaflet.txt"}).json()
    check("each has an index with an id of its own", ids[asha]["doc_id"] != ids[ben]["doc_id"] and "reused" not in ids[ben], ids)
    check("... in a folder of their own", all(os.path.isdir(index_files.index_dir(u.user_id)) for u in (asha, ben)))
    ask = lambda who, whose: send(who, "/rag/query", {"docId": ids[whose]["doc_id"], "filename": "leaflet.txt", "query": "when?"}).json()
    check("each asks their own", ask(asha, asha)["success"] and ask(ben, ben)["success"], ask(asha, asha))
    check("... and not the other's, although the text is the same", not ask(asha, ben)["success"] and not ask(ben, asha)["success"])
    rag_engine._indexed.clear()
    check("after a restart each still has their own", ask(ben, ben)["success"] and not ask(asha, ben)["success"] and send(ben, "/rag/insights", {"docId": made["doc_id"], "filename": "c"}).json()["success"])
    folder = index_files.index_dir(ben.user_id)
    os.rename(folder, folder + ".moved")                    # Windows refuses this while a file in it is open
    os.rename(folder + ".moved", folder)
    check("nothing stays open after an answer", ask(ben, ben)["success"])

    print("\n== limits ==")
    signed.reset_limits()
    auto = lambda who: who.post("/auto-analyze", json=file(orders), headers=H).status_code
    codes = [auto(ben) for _ in range(6)]
    check("Ben uses up his minute", codes == [200] * 4 + [429] * 2, codes)
    check("Asha still has hers", auto(asha) == 200)
    signed.reset_limits()
    codes = [ben.get("/me", headers=H).status_code for _ in range(301)]
    check("the backstop of 300 a minute counts Ben alone", codes[299] == 200 and codes[300] == 429 and asha.get("/me", headers=H).status_code == 200, codes[298:])
    check("... and never stops him from signing out", ben.another("ben").post("/auth/sign-out", json={}, headers={**H, "x-user-assertion": signing.token("/auth/sign-out", sub=ben.user_id, sid="x" * 30)}).status_code == 401)
    signed.reset_limits()
    with contextlib.redirect_stdout(io.StringIO()):
        codes = [asha.get("/me", headers={**H, "x-user-assertion": "made up"}).status_code for _ in range(302)]
    check("made-up assertions are counted per address", codes[299] == 401 and codes[-1] == 429, codes[298:])
    check("... which does not slow a signed-in user down", asha.get("/me", headers=H).status_code == 200)
    signed.reset_limits()

    print("\n== for administrators only ==")
    check("/admin/stats is closed to an ordinary user", asha.get("/admin/stats", headers=H).status_code == 403)
    from auth import make_admin
    with signed.database().connect("ast_owner") as conn:
        check("the command on the machine names one", make_admin.set_admin(conn, " Asha@Example.com ", True) and not make_admin.set_admin(conn, "nobody@example.com", True))
    r = asha.get("/admin/stats", headers=H)
    check("... who then sees totals, and nobody's data", r.status_code == 200 and not [s for s in (*secrets, asha.user_id, "example.com", "orders.csv") if s in r.text], r.text)

    log = signed.audit_text()
    check("the audit log names nobody by user id or email", not [s for s in (asha.user_id, ben.user_id, "example.com") if s in log])
    time.sleep(0.1)
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
