"""
test_deleting.py - deleting one dataset, document, saved answer, report or join result deletes it for good.

Through the real API with two users, real index files and stand-ins for the models. Texts that begin with MARK are
planted in files and file names; after each delete every file of the data folder and every column of every table is searched.
  * what the confirmation lists is what goes, and what it says stays is still there
  * an upload is removed only when nothing else uses it; a document's text leaves the index files too
  * the details of the audit entries go, the chain still verifies, and nothing is written about the item afterwards
  * a document can be deleted while it is being indexed
  * user A against user B: the same answer as for an id that never existed, and nothing of B changes

Run from the "AST 2.0" folder:   python -m tests.api.test_deleting
"""
import contextlib
import hashlib
import io
import json
import os
import threading
import time
import uuid
import zlib

from tests.api import test_documents as docs
from tests.support import signed

os.environ["RATE_LIMIT_ENABLED"] = "0"
FAIL = []
H, send, index = docs.H, docs.send, docs.index
SALES = "region,amount,customer_id\n" + "".join(f"{'MARKSALES' if i % 2 else 'south'},{i * 10},C{i % 4}\n" for i in range(1, 9)) + "south,80,C0\n"
PEOPLE = "customer_id,country\n" + "".join(f"C{i},Land{i}\n" for i in range(4))
JOIN = 'REASONING: r.\n\n```python\nresult = con.sql("""\nSELECT s.region, s.amount, s.customer_id, p.country FROM sales s JOIN people p ON s.customer_id = p.customer_id\n""").df()\n```'
REPORT = {"success": True, "filename": "x", "insights": [{"finding": "MARKSALES leads", "action": "Look", "verified": True}], "charts": [], "droppedUnverified": 0, "error": None}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:700]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def start():
    api = docs.start()
    from analysis import query_engine
    from llm import llm_provider
    query_engine.llm_with_fallback = llm_provider.llm_with_fallback = llm_provider._call = lambda *a, **k: JOIN
    answer = lambda out: lambda *a, **k: json.loads(json.dumps(out))
    api.run_auto_analyze = answer(REPORT)
    api.answer_followup = answer({"success": True, "answer": "Because of MARKSALES.", "error": None})
    return api


def upload(who, data: str, name: str) -> str:
    with contextlib.redirect_stdout(io.StringIO()):
        return who.post("/upload", content=data.encode(), headers={**H, "x-filename": name}).json()["url"]


def id_of(who, name: str) -> str:
    """The id of a listed dataset, a table taken from a document included."""
    found = send(who, "/datasets").json()
    return next(d["id"] for d in [*found["datasets"], *(t for g in found["groups"] for t in g["tables"])] if d["name"] == name)


def _opened(data: bytes) -> bytes:
    """What a stored answer says: its compressed parts opened."""
    out = []
    while data[:2] == b"\x1f\x8b":
        d = zlib.decompressobj(31)
        out.append(d.decompress(data))
        data = d.unused_data
    return b" ".join(out) + data


def everywhere(db, word: str) -> list[str]:
    """Every file below the test's own folder and every table that holds the word. Compressed tables and answers are opened first."""
    import pandas as pd
    from audit import audit_log
    assert audit_log.flush(20)
    found = []
    for folder, inside, names in os.walk(os.environ["AST_TEST_STATE"]):
        inside[:] = [d for d in inside if not d.startswith("ast_test_pg_")]     # run alone, the database server's own files are here too
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as f:
                data = f.read()
            if name.endswith(".parquet"):
                data += pd.read_parquet(io.BytesIO(data)).to_csv().encode()
            if word.encode() in data or word in path:
                found.append(os.path.relpath(path, os.environ["AST_TEST_STATE"]))
    with db.connect("ast_owner") as c:
        for (table,) in c.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'").fetchall():
            for row in c.execute(f"SELECT * FROM {table}").fetchall():
                if any(word.encode() in (_opened(bytes(v)) if isinstance(v, (bytes, memoryview)) else json.dumps(v, default=str, ensure_ascii=False).encode()) for v in row):
                    found.append("table " + table)
    return sorted(set(found))


def belongs_to(db, user_id: str) -> dict:
    """Everything of one user as it is: each row of each table, and a hash of each file."""
    from storage import local_store
    out = {}
    with db.connect("ast_owner") as c:
        for table in ("users", "identities", "sessions", "datasets", "dataset_versions", "documents", "history", "results", "result_sources", "usage_daily", "feeds", "feed_files", "metrics", "metric_versions", "metric_runs", "metric_values", "kpis", "alert_rules", "alerts", "schedules", "dashboards", "dashboard_tiles", "briefs", "brief_sources", "brief_writers", "memory_entries", "cleaning_states", "cleaning_lists", "cleaning_proposals", "cleaning_decisions", "feed_recipes", "cleaning_work", "cleaning_help"):
            out[table] = sorted(map(repr, c.execute(f"SELECT * FROM {table} WHERE {'id' if table == 'users' else 'user_id' if table in ('identities', 'sessions', 'usage_daily') else 'workspace_id'} = %s", (user_id,)).fetchall()))
        out["audit"] = c.execute("SELECT count(*), count(detail) FROM audit_entries WHERE actor = (SELECT audit_actor FROM users WHERE id = %s)", (user_id,)).fetchone()
    for folder, _, names in os.walk(local_store.user_dir(user_id)):
        for name in names:
            with open(os.path.join(folder, name), "rb") as f:
                out[os.path.join(folder, name)] = hashlib.sha256(f.read()).hexdigest()
    return out


def chain_holds() -> bool:
    from audit import audit_log, audit_store
    return audit_log.flush(20) and audit_store.verify()["ok"]


def main():
    db = signed.database()
    api = start()
    from rag import rag_engine
    from storage import cache_layer, documents, local_store, result_store, session_cache
    asha = signed.client(api)
    ben = asha.another("ben")
    lookup = lambda kind, i, who=asha: send(who, f"/{kind}/{i}/deletion").json()
    delete = lambda kind, i, who=asha: send(who, f"/{kind}/{i}", method="DELETE").json()
    uploads = lambda who=asha: sorted(os.listdir(local_store.upload_dir(who.user_id)))
    noted = lambda: [r[0] for r in db.connect("ast_owner").execute("SELECT path FROM erasures").fetchall()]

    def work(who) -> dict:
        """A cleaned dataset with an answer, a report with a follow-up, and a join result with a dataset made from it."""
        sales, people = upload(who, SALES, "MARKNAME sales.csv"), upload(who, PEOPLE, "people.csv")
        file = {"fileUrl": sales, "filename": "MARKNAME sales.csv"}
        send(who, "/clean/duplicates", file)
        send(who, "/pii/scan", file)
        q = send(who, "/analyze", {**file, "query": "what is the sum of amount?"}).json()["saved"]["id"]
        report = send(who, "/auto-analyze", file).json()["saved"]["id"]
        follow = send(who, "/auto-analyze/follow-up", {**file, "insights": [{"finding": "f", "action": "a"}], "question": "Why MARKSALES?", "reportId": report}).json()["saved"]["id"]
        join = send(who, "/multi-table/query", {"datasets": [{"alias": "sales", **file}, {"alias": "people", "fileUrl": people, "filename": "people.csv"}], "query": "all of it"}).json()["saved"]["id"]
        made = send(who, "/multi-table/result", {"resultId": join, "kind": "dataset"}).json()
        return {"url": sales, "file": file, "sales": id_of(who, "MARKNAME sales.csv"), "answer": q, "report": report, "follow": follow, "join": join, "made": made["filename"]}

    hers, his = work(asha), work(ben)
    index(ben, upload(ben, "MARKBEN private words", "ben.txt"), "ben.txt")
    his_doc = send(ben, "/documents").json()["documents"][0]["id"]
    check("(the planted text is in files and in tables)", len([f for f in everywhere(db, "MARKSALES") if not f.startswith("table")]) >= 5
          and {"table history", "table results"} <= set(everywhere(db, "MARKSALES")) and "table audit_entries" in everywhere(db, "MARKNAME"), everywhere(db, "MARKSALES"))

    print("\n== user A against user B ==")
    before = belongs_to(db, ben.user_id)
    for kind, i in (("datasets", his["sales"]), ("documents", his_doc), ("history", his["answer"]), ("results", his["report"]), ("results", his["join"])):
        for what, ask in (("looking up", lookup), ("deleting", delete)):
            a, b, c = ask(kind, i), ask(kind, str(uuid.uuid4())), ask(kind, "not-an-id")
            check(f"{what} his {kind}: the same answer as for one that never existed", a == b == c and a["success"] is False, (a, b, c))
    check("nothing of his changed", belongs_to(db, ben.user_id) == before)
    check("... and no file is noted for removal", noted() == [], noted())

    print("\n== an answer, a follow-up, a report, a join result ==")
    words = lookup("history", hers["answer"])
    check("the confirmation of an answer names what stays", words["success"] and words["goes"] == ["the saved question and its answer"] and "MARKNAME sales.csv" in words["stays"][0], words)
    check("an answer is deleted, once", delete("history", hers["answer"]) == {"success": True} and delete("history", hers["answer"])["success"] is False
          and send(asha, f"/history/{hers['answer']}").json()["success"] is False)
    check("a follow-up says that its copy in the report goes too", any("copy in the Auto-Analyze report" in g for g in lookup("history", hers["follow"])["goes"]), lookup("history", hers["follow"]))
    check("... and it does", delete("history", hers["follow"])["success"] and send(asha, f"/results/{hers['report']}").json()["response"]["followUps"] == [])
    check("a report is deleted, the dataset stays", delete("results", hers["report"])["success"] and send(asha, f"/results/{hers['report']}").json()["success"] is False
          and send(asha, f"/datasets/{hers['sales']}").json()["success"])
    check("the chain verifies after each of them", chain_holds())
    second = send(asha, "/multi-table/query", {"datasets": [{"alias": "sales", **hers["file"]}, {"alias": "people", "fileUrl": upload(asha, PEOPLE, "people.csv"), "filename": "people.csv"}], "query": "once more"}).json()["saved"]["id"]
    files = lambda: os.listdir(os.path.join(local_store.user_dir(asha.user_id), "results"))
    words = lookup("results", hers["join"])
    check("the confirmation of a join says that the dataset made from it stays", any(hers["made"] in s for s in words["stays"]), words)
    check("a join result goes with its whole table, from disk and memory", len(files()) == 2 and delete("results", hers["join"])["success"] and files() == [uuid.UUID(second).hex + ".parquet"] or files() == [second + ".parquet"], files())
    check("... and cannot be downloaded any more, while the other one can", result_store.get(asha.user_id, uuid.UUID(hers["join"]).hex) is None
          and send(asha, "/multi-table/result", {"resultId": hers["join"], "kind": "csv"}).headers["content-type"].startswith("application/json")
          and "MARKSALES" in send(asha, "/multi-table/result", {"resultId": second, "kind": "csv"}).text)
    check("the dataset made from it is still there", id_of(asha, hers["made"]) and chain_holds())

    print("\n== a dataset, whose upload has a second name ==")
    upload(asha, SALES, "copy.csv")
    delete("datasets", id_of(asha, hers["made"]))                   # made from a join that is gone: it is no longer known where from
    send(asha, "/multi-table/result", {"resultId": second, "kind": "dataset"})
    send(asha, "/analyze", {**hers["file"], "query": "what is the sum of amount?"})
    send(asha, "/auto-analyze", hers["file"])
    send(asha, "/profile", {"fileUrl": hers["url"], "filename": "copy.csv"})
    own_file = hers["url"][len("local://"):] + ".bin"
    words = lookup("datasets", hers["sales"])
    check("the confirmation has the real counts", words["goes"] == ["2 versions, 1 saved answer, 1 Auto-Analyze report and 1 join result that used it"], words["goes"])
    check("... and what stays: the dataset made from a join, and the upload with the name that uses it", any(hers["made"] in s for s in words["stays"]) and any("copy.csv still uses it" in s for s in words["stays"]), words["stays"])
    check("it is deleted", delete("datasets", hers["sales"]) == {"success": True})
    check("with its versions, answers, reports and joins", [send(asha, p).json()["total"] for p in ("/history", "/results")] == [0, 0] and files() == [], (files(), send(asha, "/history").json()))
    check("the shared upload is still there, and the other name opens", own_file in uploads() and send(asha, f"/datasets/{id_of(asha, 'copy.csv')}/open", {}).json()["success"]
          and send(asha, "/analyze", {"fileUrl": hers["url"], "filename": "copy.csv", "query": "what is the sum of amount?"}).json()["success"])
    check("the dataset made from the join too", send(asha, f"/datasets/{id_of(asha, hers['made'])}/open", {}).json()["success"])
    check("the file name is gone from every table", not [t for t in everywhere(db, "MARKNAME") if t.startswith("table") and _of(db, t, asha.user_id, "MARKNAME")], everywhere(db, "MARKNAME"))
    late = send(asha, "/analyze", {**hers["file"], "query": "sum of amount?"}).json()
    send(asha, "/clean", hers["file"])
    check("a page that still has it open works on the file's other name, and does not bring the deleted one back", late["datasetVersion"]["datasetId"] == id_of(asha, "copy.csv") and not _of(db, "table audit_entries", asha.user_id, "MARKNAME"), late)
    check("the chain verifies", chain_holds())
    copy = id_of(asha, "copy.csv")
    check("deleting the last name removes the upload", not any("still use" in s for s in lookup("datasets", copy)["stays"]) and delete("datasets", copy)["success"] and own_file not in uploads(), uploads())
    delete("datasets", id_of(asha, hers["made"]))
    mine = [f for f in everywhere(db, "MARKSALES") if asha.user_id in f or (f.startswith("table") and _of(db, f, asha.user_id, "MARKSALES"))]
    check("with the dataset made from the join deleted too, the planted text is nowhere", mine == [], mine)
    kept = [k for c in (cache_layer.frame_cache, cache_layer.result_cache) for k in c._data] + list(session_cache._cache)
    check("... and nothing of hers is left in memory", not [k for k in kept if k[0] == asha.user_id], kept)
    check("his rows, details and files are still there", send(ben, f"/history/{his['answer']}").json()["success"] and "table audit_entries" in everywhere(db, "MARKNAME"))

    print("\n== a document ==")
    from ingestion import table_extraction
    old = index(asha, upload(asha, "The first contents, MARKOLD.", "plan.txt"), "plan.txt")["result"]["documentId"]
    index(asha, upload(asha, "Kept words about gardens.", "keep.txt"), "keep.txt")
    keep = next(d["id"] for d in send(asha, "/documents").json()["documents"] if d["name"] == "keep.txt")
    text = "The second contents, MARKDOC."
    url = upload(asha, text, "plan.txt")
    new = index(asha, url, "plan.txt")["result"]["documentId"]
    upload(asha, text, "words.csv")                                 # the same bytes as a dataset
    send(asha, "/rag/query", {"docId": new, "filename": "plan.txt", "query": "What of MARKDOC?"})
    folder = os.path.relpath(local_store.user_dir(asha.user_id), os.environ["AST_TEST_STATE"])
    in_index = lambda word: [f for f in everywhere(db, word) if f.startswith(os.path.join(folder, "index"))]
    check("(both contents are in the index files)", old != new and in_index("MARKOLD") and in_index("MARKDOC"))
    words = lookup("documents", new)
    check("the confirmation: index, report, answers, the older contents, and the file that is still used", "1 saved answer" in words["goes"][0] and "1 older document with the same name" in str(words["goes"])
          and any("words.csv still uses it" in s for s in words["stays"]), words)
    embedded = docs.calls["embedded"]
    check("it is deleted", delete("documents", new) == {"success": True})
    check("its text and that of the older contents left the index files", in_index("MARKOLD") == in_index("MARKDOC") == [], (in_index("MARKOLD"), in_index("MARKDOC")))
    check("... and with them the older document and the answer", [d["name"] for d in send(asha, "/documents").json()["documents"]] == ["keep.txt"] and send(asha, "/history").json()["total"] == 0)
    ask = send(asha, "/rag/query", {"docId": keep, "filename": "keep.txt", "query": "gardens?"}).json()
    check("the other document answers, without having been indexed again", ask["success"] and "gardens" in ask["sources"][0]["text"] and docs.calls["embedded"] == embedded, ask)
    check("the upload stays while a dataset uses it", url[len("local://"):] + ".bin" in uploads() and send(asha, "/datasets?search=words").json()["total"] == 1)
    late = send(asha, "/rag/query", {"docId": new, "filename": "plan.txt", "query": "x"}).json()
    check("no table has its name, also after a page still asked about it", late["success"] is False and not _of(db, "table audit_entries", asha.user_id, "plan.txt"), late)
    delete("datasets", id_of(asha, "words.csv"))
    check("with that dataset gone, the planted text is nowhere", everywhere(db, "MARKDOC") == everywhere(db, "MARKOLD") == [], (everywhere(db, "MARKDOC"), everywhere(db, "MARKOLD")))
    check("the chain verifies", chain_holds())

    print("\n== a document with tables ==")
    table_extraction.extract_tables_from_pdf = lambda data, name: [{**docs.TABLE, "csv_base64": __import__("base64").b64encode(b"a,b\nMARKTABLE,2\nx,3\n").decode()}]
    pdf = index(asha, upload(asha, "Report with a table.", "tables.pdf"), "tables.pdf")["result"]["documentId"]
    twin = index(asha, upload(asha, "Another report, the same table.", "twin.pdf"), "twin.pdf")["result"]["documentId"]
    tables = [t for g in send(asha, "/datasets").json()["groups"] for t in g["tables"]]
    for t in tables:
        opened = send(asha, f"/datasets/{t['id']}/open", {}).json()
        send(asha, "/analyze", {"fileUrl": opened["url"], "filename": opened["filename"], "query": "what is the sum of b?"})
    words, saved_before = lookup("documents", pdf), send(asha, "/history").json()["total"]
    check("the confirmation counts its tables and what was made from them", any(g.startswith("1 table taken from it, with 1 version and what was made from it: 1 saved answer") for g in words["goes"]), words["goes"])
    check("deleting it takes its table and the answer about it, and leaves the other document's", delete("documents", pdf)["success"]
          and [(g["documentName"], len(g["tables"])) for g in send(asha, "/datasets").json()["groups"]] == [("twin.pdf", 1)] and len(tables) == 2 and send(asha, "/history").json()["total"] == saved_before - 1, send(asha, "/datasets").json()["groups"])
    one = send(asha, "/datasets").json()["groups"][0]["tables"][0]["id"]
    check("a table deleted by itself leaves its document, without the table's first rows", delete("datasets", one)["success"] and send(asha, f"/documents/{twin}").json()["success"]
          and not _of(db, "table documents", asha.user_id, "MARKTABLE"), send(asha, f"/documents/{twin}").json())
    check("... and the planted text is nowhere", everywhere(db, "MARKTABLE") == [], everywhere(db, "MARKTABLE"))
    delete("documents", twin)

    print("\n== a document that is being indexed ==")
    reached, go_on, model = threading.Event(), threading.Event(), rag_engine.get_embed_model()

    class Slow:
        def encode(self, batch, **k):
            reached.set()
            go_on.wait(20)
            return model.encode(batch, **k)
    fast, rag_engine.get_embed_model = rag_engine.get_embed_model, lambda: Slow()
    job = send(asha, "/rag/index/start", {"fileUrl": upload(asha, "MARKBUSY " * 20, "busy.txt"), "filename": "busy.txt"}).json()["jobId"]
    reached.wait(20)
    threading.Timer(0.5, go_on.set).start()
    check("it is deleted, once the running step has ended", delete("documents", job) == {"success": True} and go_on.is_set())
    rag_engine.get_embed_model = fast
    time.sleep(0.5)
    check("... and the job leaves nothing behind", documents.get(asha.user_id, job) is None and everywhere(db, "MARKBUSY") == [], everywhere(db, "MARKBUSY"))
    check("nothing is still noted for removal, and the chain verifies", noted() == [] and chain_holds(), noted())

    print("\n== the user next door ==")
    check("everything of his is as it was", {k: v for k, v in belongs_to(db, ben.user_id).items() if k in before and k not in ("audit", "sessions")} == {k: v for k, v in before.items() if k not in ("audit", "sessions")})
    actions = [i["text"] for i in send(asha, "/my-activity").json()["items"]]
    check("My activity says in words that something was deleted", {"Deleted a dataset", "Deleted a document", "Deleted a saved answer", "Deleted a saved report or join result"} <=
          {i["text"] for p in range(1, 6) for i in send(asha, f"/my-activity?search=Deleted&page={p}").json()["items"]}, actions[:10])

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


def _of(db, table: str, user_id: str, word: str) -> bool:
    """Whether a row of this user in this table holds the word."""
    name = table.split()[1]
    shared = name not in ("usage_daily", "identities", "sessions", "request_counts")
    own = {"audit_entries": "actor = (SELECT audit_actor FROM users WHERE id = %s)", "users": "id = %s", "workspaces": "id = %s"}.get(
        name, "workspace_id = %s" if shared else "user_id = %s")
    if name in ("erasures", "schema_migrations", "usage_all", "usage_models"):
        return True
    with db.connect("ast_owner") as c:
        return any(word.encode() in (_opened(bytes(v)) if isinstance(v, (bytes, memoryview)) else json.dumps(v, default=str, ensure_ascii=False).encode())
                   for row in c.execute(f"SELECT * FROM {name} WHERE {own}", (user_id,)).fetchall() for v in row)


if __name__ == "__main__":
    main()
