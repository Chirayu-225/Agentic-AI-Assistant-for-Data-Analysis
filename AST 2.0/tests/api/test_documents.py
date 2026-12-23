"""
test_documents.py - indexed documents are kept per user: they survive a restart, an interrupted job says so, and answers
about them are saved as they were shown.

Through the real API with two users, real index files and stand-ins for the embedding model and the chat model
that count their calls. Two more processes play the backend: one is killed while it indexes, a new one plays the restart.
  * a document is indexed once per user and file; the same file of another user is indexed again, in that user's folder
  * after a restart it is listed, opens with its kept personal-data report and tables, and answers without indexing again
  * a job that was running when the backend stopped is "interrupted", in plain words, and can be indexed again
  * answers and insights are saved with their passages and figure check; reopening them asks no model and checks nothing
  * a document answer is BETA and never cross-checked; after indexing again it says that the index has changed
  * saving that fails or is slow costs the user nothing but a sentence; nothing secret is saved
  * user A against user B on every new route: B's id gets the same answer as an id that never existed

Run from the "AST 2.0" folder:   python -m tests.api.test_documents
"""
import contextlib
import gzip
import hashlib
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
CONTRACT = "Service contract. The notice period is 30 days. The fee is 900 euros a month. Questions go to asha@example.com.\n"
REPORT_PDF = "Annual report. Revenue grew in the north. Contact ben@example.com or call +44 20 7946 0958.\n"
BIG = "A long manual about pumps. " * 40
ANSWER = "The notice period is 30 days [Passage 1]. A late fee of 45 euros applies [Passage 1]."
INSIGHTS = "- The fee is 900 euros a month [Passage 1].\n- Notice takes 30 days [Passage 1]."
KEY = "gsk_" + "a1B2c3D4" * 5
TABLE = {"title": "Fees", "page": 1, "row_count": 2, "col_count": 2, "preview": [{"item": "base", "fee": 900}], "csv_bytes": b"item,fee\nbase,900\nlate,45\n"}
WORKERS = []
calls = {"model": 0, "embedded": 0, "figures": 0}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def start(model_allowed=True, block_embedding=False, worker=True):
    """The API with stand-ins for both models. `block_embedding`: indexing stops at its embedding stage and never goes on."""
    import threading
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    import numpy as np
    from ingestion import table_extraction
    from rag import figure_check, rag_engine as engine
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    api.start_warmup = lambda: None
    never = threading.Event()

    class Model:
        def encode(self, batch, **k):
            if block_embedding and len(batch) > 0 and "pumps" in batch[0]:
                never.wait()
            return np.array([[b / 255 for b in hashlib.sha256(t.encode()).digest()[:8]] for t in batch])
    engine.get_embed_model = lambda: Model()
    real_embed = engine.embed_chunks

    def embed(chunks, *a, **k):
        calls["embedded"] += 1
        return real_embed(chunks, *a, **k)
    engine.embed_chunks = embed

    def model(prompt, *a, **k):
        calls["model"] += 1
        if not model_allowed:
            raise AssertionError("a saved answer must not ask a model")
        return INSIGHTS if "insight" in prompt.lower() else ANSWER
    engine.llm_chat_call = model
    real_parse, real_figures = engine.parse_document, figure_check.check_figures
    engine.parse_document = lambda data, name: data.decode() if name.endswith(".pdf") else real_parse(data, name)
    table_extraction.extract_tables_from_pdf = lambda data, name: [dict(TABLE)]

    def figures(*a, **k):
        calls["figures"] += 1
        return real_figures(*a, **k)
    figure_check.check_figures = figures
    if worker:
        WORKERS.append(signed.worker())
    return api


def send(who, path, body=None, method=None):
    with contextlib.redirect_stdout(io.StringIO()):
        return who.request(method or ("GET" if body is None else "POST"), path, headers=H, **({} if body is None else {"json": body}))


def index(who, url, name, again=False, limit=30):
    """Starts indexing and follows the job, as the page does; the last status."""
    job = send(who, "/rag/index/start", {"fileUrl": url, "filename": name, "again": again}).json()
    end = time.time() + limit
    while time.time() < end:
        st = {"status": "done", "result": job["result"]} if "result" in job else send(who, "/rag/index/status", {"jobId": job["jobId"]}).json()
        if st.get("status") not in ("waiting", "running"):
            return {**st, "jobId": job["jobId"]}
        time.sleep(0.05)
    return st


def stored(db, user_id) -> bytes:
    """Everything kept for this user in history and documents, as raw text, the compressed parts opened."""
    import zlib
    out = []
    with db.connect("ast_owner") as c:
        for question, data in c.execute("SELECT question, response FROM history WHERE workspace_id = %s", (user_id,)).fetchall():
            out.append(question.encode())
            part = bytes(data)
            while part:
                d = zlib.decompressobj(31)
                out.append(d.decompress(part))
                part = d.unused_data
        out += [json.dumps(r, default=str).encode() for r in c.execute("SELECT name, pii_report, tables, error FROM documents WHERE workspace_id = %s", (user_id,)).fetchall()]
    return b"\n".join(out)


# ── the other processes ──────────────────────────────────────────────────────

def killed(given: dict) -> None:
    """A backend that is stopped while it indexes: says when the job is at its embedding stage, then waits to be killed."""
    api = start(block_embedding=True)
    asha = signed.SignedClient(api.app, tuple(given["who"]["asha"]))
    job = send(asha, "/rag/index/start", {"fileUrl": given["url"], "filename": "manual.txt"}).json()["jobId"]
    while send(asha, "/rag/index/status", {"jobId": job}).json().get("stage") != "embedding":
        time.sleep(0.05)
    print("RUNNING " + job, flush=True)
    time.sleep(600)


def restarted(given: dict) -> None:
    """The backend after the restart: the same database and data folder, nothing in memory."""
    api = start(worker=False)
    from storage import documents
    out, job = {}, given["job"]
    # Asked before a worker has looked: the job of the process that was killed waits for one.
    early = signed.SignedClient(api.app, tuple(given["who"]["asha"]))
    out["asked at once"] = send(early, "/rag/index/status", {"jobId": job}).json()
    out["row at once"] = documents.get(early.user_id, job).status
    signed.worker()
    with signed.SignedClient(api.app, tuple(given["who"]["asha"])) as asha, signed.SignedClient(api.app, tuple(given["who"]["ben"])) as ben:
        end = time.time() + 20
        while time.time() < end and documents.get(asha.user_id, job).status == "indexing":
            time.sleep(0.1)
        out["row after the worker looked"] = documents.get(asha.user_id, job).status
        out["interrupted"] = send(asha, "/rag/index/status", {"jobId": job}).json()
        out["listed"] = send(asha, "/documents").json()
        out["ben listed"] = send(ben, "/documents").json()
        out["opened"] = {d["id"]: send(asha, f"/documents/{d['id']}/open", {}).json() for d in out["listed"]["documents"]}
        out["details"] = {d["id"]: send(asha, f"/documents/{d['id']}").json() for d in out["listed"]["documents"]}
        before = dict(calls)
        out["history"] = send(asha, "/history?kind=documents").json()
        out["answers"] = {i["id"]: send(asha, f"/history/{i['id']}").json() for i in out["history"]["items"]}
        out["calls to reopen"] = {k: calls[k] - before[k] for k in calls}
        out["ben opens hers"] = [send(ben, f"/history/{i}").json() for i in out["answers"]] + [send(ben, f"/documents/{given['contract']}").json()]
        before = dict(calls)
        out["asked again"] = send(asha, "/rag/query", {"docId": given["contract"], "filename": "contract.txt", "query": "What is the notice period?"}).json()
        out["calls to ask"] = {k: calls[k] - before[k] for k in calls}
        out["ben asks about hers"] = send(ben, "/rag/query", {"docId": given["contract"], "filename": "contract.txt", "query": "notice?"}).json()
        out["indexed again"] = index(asha, given["url"], "manual.txt", again=False)
    with open(given["out"], "w", encoding="utf-8") as f:
        json.dump(out, f)
    raise SystemExit(0)


def other_process(mode: str, given: dict, wait_for_line: bool = False):
    from tests import ROOT
    cmd = [sys.executable, "-m", "tests.api.test_documents", mode, json.dumps(given)]
    if wait_for_line:
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
        for line in p.stdout:
            if line.startswith("RUNNING "):
                return p, line.split()[1]
        raise RuntimeError("the killed backend never started its job")
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    if r.returncode:
        raise RuntimeError(r.stderr[-2000:])
    with open(given["out"], encoding="utf-8") as f:
        return json.load(f)


# ── the test ─────────────────────────────────────────────────────────────────

def main():
    db = signed.database()
    api = start()
    from rag import index_files, rag_engine as engine
    from storage import database, datasets, documents, saved
    asha = signed.client(api)
    ben = asha.another("ben")
    upload = lambda who, data, name: who.post("/upload", content=data.encode(), headers={**H, "x-filename": name}).json()["url"]
    contract = upload(asha, CONTRACT, "contract.txt")

    print("== indexed once per user and file ==")
    first = index(asha, contract, "contract.txt")
    result = first.get("result") or {}
    doc = result.get("documentId")
    check("indexing ends with the document's id and its personal-data report", first["status"] == "done" and result.get("success") and result["doc_id"] == doc
          and result["piiReport"]["categories"]["EMAIL"]["count"] == 1 and first["jobId"] == doc, first)
    embedded = calls["embedded"]
    again = index(asha, contract, "contract.txt")
    check("the same file again: the same document, not indexed again, and it says so", calls["embedded"] == embedded and again["result"]["documentId"] == doc
          and again["result"]["reused"] is True and again["result"]["piiReport"] == result["piiReport"], again)
    check("... also under another name, which it takes", index(asha, upload(asha, CONTRACT, "contract copy.txt"), "contract copy.txt")["result"]["documentId"] == doc
          and calls["embedded"] == embedded and send(asha, "/documents").json()["documents"][0]["name"] == "contract copy.txt")
    index(asha, contract, "contract.txt")
    with database.transaction(asha.user_id) as c:
        rows = c.execute("SELECT count(*) FROM documents").fetchone()[0]
    check("one row for it", rows == 1, rows)
    his = index(ben, upload(ben, CONTRACT, "contract.txt"), "contract.txt")["result"]
    check("Ben's copy of the same file: indexed again, as a document of his own", calls["embedded"] == embedded + 1 and his["documentId"] != doc and his["success"])
    folders = [index_files.index_dir(u) for u in (asha.user_id, ben.user_id)]
    hers_index, his_index = documents.get(asha.user_id, doc).index, documents.get(ben.user_id, his["documentId"]).index
    check("... in a folder of his own", folders[0] != folders[1] and all(map(os.path.isdir, folders))
          and engine.has_index(his_index, ben.user_id) and not engine.has_index(his_index, asha.user_id) and not engine.has_index(hers_index, ben.user_id))

    pdf = index(asha, upload(asha, REPORT_PDF, "report.pdf"), "report.pdf")["result"]
    tables = pdf.get("tables") or []
    check("a table found in a PDF is kept as a dataset of its own, and the document keeps its address", len(tables) == 1 and tables[0]["url"].startswith("local://")
          and "csv_base64" not in tables[0] and any(d["source"] == "document_table" and d["name"] == "report.pdf - Table 1, page 1.csv" for g in send(asha, "/datasets").json()["groups"] for d in g["tables"]), pdf)

    print("\n== the list, and one document ==")
    listed = send(asha, "/documents").json()
    row = next(d for d in listed["documents"] if d["id"] == doc)
    check("the list: name, passages, personal data, status and date", listed["total"] == 2 and row["passages"] == result["chunk_count"] and row["personalData"] == "medium"
          and row["status"] == "ready" and row["createdAt"] and set(row) == {"id", "name", "fileType", "status", "passages", "personalData", "tables", "createdAt", "indexedAt"}, listed)
    check("... and its search", [d["name"] for d in send(asha, "/documents?search=REPORT").json()["documents"]] == ["report.pdf"])
    one = send(asha, f"/documents/{pdf['documentId']}").json()
    check("one document, with its kept report and tables", one["piiReport"] == pdf["piiReport"] and one["tables"] == tables and one["fileUrl"].startswith("local://"), one)
    before = dict(calls)
    opened = send(asha, f"/documents/{doc}/open", {}).json()
    check("opening it indexes, scans and asks nothing", {k: calls[k] - before[k] for k in calls} == {"model": 0, "embedded": 0, "figures": 0}
          and opened["success"] and opened["documentId"] == doc and opened["piiReport"] == result["piiReport"], opened)

    print("\n== answers about it are saved as they were shown ==")
    shown = lambda r: {k: v for k, v in r.items() if k != "saved"}
    asked = send(asha, "/rag/query", {"docId": doc, "filename": "contract.txt", "query": f"What is the notice period? my key is {KEY}"}).json()
    check("(the answer has passages and a figure check that finds a number missing)", asked["success"] and asked["sources"] and asked["figureCheck"]["status"] == "missing"
          and any("45" in m for m in asked["figureCheck"]["missing"]), asked)
    insights = send(asha, "/rag/insights", {"docId": doc, "filename": "contract.txt"}).json()
    check("both are saved, and say so", asked["saved"]["type"] == insights["saved"]["type"] == "answer", (asked.get("saved"), insights.get("saved")))
    tab = send(asha, "/history?kind=documents").json()
    check("the Documents tab lists them: title, document and BETA", [(i["kind"], i["status"], i["datasets"]) for i in tab["items"]]
          == [("document_insights", "beta", ["contract.txt"]), ("document_question", "beta", ["contract.txt"])]
          and tab["items"][0]["title"] == "Key insights", tab)
    check("... and the All tab, and a search for the document's name", send(asha, "/history").json()["total"] == 2 and send(asha, "/history?search=CONTRACT").json()["total"] == 2)
    before = dict(calls)
    reopened = send(asha, f"/history/{asked['saved']['id']}").json()
    check("reopened: the answer, its passages and its figure check exactly as shown", reopened["response"] == shown(asked), (reopened.get("response"), shown(asked)))
    check("... BETA, with the document and the same index", reopened["item"]["status"] == "beta" and reopened["document"]["id"] == doc
          and reopened["document"]["changed"] is False and reopened["document"]["ready"] is True and reopened["sources"] == [], reopened)
    check("... without asking a model or checking the figures again", {k: calls[k] - before[k] for k in calls} == {"model": 0, "embedded": 0, "figures": 0})
    check("the insights too", send(asha, f"/history/{insights['saved']['id']}").json()["response"] == shown(insights))
    failed = send(asha, "/rag/query", {"docId": str(uuid.uuid4()), "filename": "x.txt", "query": "q"}).json()
    check("a question about a document that is not there is not saved", "saved" not in failed and send(asha, "/history").json()["total"] == 2, failed)

    print("\n== never more than it was ==")
    with db.connect("ast_owner") as c:
        head = gzip.compress(json.dumps({"status": "cross_checked"}).encode(), mtime=0) + gzip.compress(json.dumps({"success": True, "answer": "x", "verification": {"status": "verified"}}).encode(), mtime=0)
        forged = c.execute("INSERT INTO history (workspace_id, kind, document_id, question, response) VALUES (%s, 'document_question', %s, 'forged', %s) RETURNING id",
                           (asha.user_id, doc, head)).fetchone()[0]
    listed_status = {i["id"]: i["status"] for i in send(asha, "/history").json()["items"]}
    check("a document answer is BETA in the list and when opened, whatever is stored", listed_status[str(forged)] == "beta"
          and send(asha, f"/history/{forged}").json()["item"]["status"] == "beta", listed_status)
    kept = stored(db, asha.user_id)
    check("a key typed into a question is not kept", KEY.encode() not in kept and b"[hidden]" in kept)

    print("\n== saving that goes wrong ==")
    real = saved.save_document_answer
    saved.save_document_answer = lambda *a, **k: 1 / 0
    r = send(asha, "/rag/query", {"docId": doc, "filename": "contract.txt", "query": "notice?"}).json()
    check("the database refuses: the answer arrives whole, with one plain sentence", r["success"] and r["answer"] == ANSWER and r["saved"] == {"note": api.NOT_SAVED}, r)
    saved.save_document_answer = lambda *a, **k: time.sleep(6)
    began = time.time()
    r = send(asha, "/rag/insights", {"docId": doc, "filename": "contract.txt"}).json()
    check("slow saving does not hold the answer up", time.time() - began < 5 and r["success"] and r["saved"] == {"note": api.NOT_SAVED_YET}, (time.time() - began, r.get("saved")))
    saved.save_document_answer = real
    time.sleep(3.5)

    print("\n== user A against user B ==")
    nobody = "00000000-0000-4000-8000-000000000000"
    for method, path, body in (("GET", "/documents/{}", None), ("POST", "/documents/{}/open", {}), ("POST", "/rag/query", "query"), ("POST", "/rag/insights", "insights"),
                               ("POST", "/rag/index/status", "status"), ("GET", "/history/{}", None)):
        answers = []
        for wanted in (doc if "history" not in path else asked["saved"]["id"], nobody):
            give = {"query": {"docId": wanted, "filename": "c.txt", "query": "notice?"}, "insights": {"docId": wanted, "filename": "c.txt"}, "status": {"jobId": wanted}}[body] if isinstance(body, str) else body
            r = send(ben, path.format(wanted), give, method)
            answers.append((r.status_code, r.text))
        check(f"{method} {path}: Asha's id and one that never existed get the same answer", answers[0] == answers[1] and '"success":false' in answers[0][1], answers)
    check("Ben's list has only his own", [d["id"] for d in send(ben, "/documents").json()["documents"]] == [his["documentId"]]
          and send(ben, "/documents?search=report").json()["total"] == 0)
    check("Ben's history has none of her answers", send(ben, "/history?kind=documents").json()["total"] == 0)
    with database.transaction(ben.user_id) as c:
        seen = c.execute("SELECT count(*) FROM documents WHERE workspace_id = %s", (asha.user_id,)).fetchone()[0]
    check("the database's rules alone: a query that forgets the owner sees nothing of hers", seen == 0)
    with db.connect("ast_owner") as c:
        c.execute("ALTER TABLE documents DISABLE ROW LEVEL SECURITY")
    try:
        check("with those rules switched off: the app's own queries name the owner", [d.id for d in documents.list_all(ben.user_id)[0]] == [uuid.UUID(his["documentId"])]
              and documents.get(ben.user_id, doc) is None and saved.list_items(ben.user_id, "documents")[1] == 0)
    finally:
        with db.connect("ast_owner") as c:
            c.execute("ALTER TABLE documents ENABLE ROW LEVEL SECURITY")

    print("\n== a stop while indexing, and a restart ==")
    manual = upload(asha, BIG, "manual.txt")
    given = {"who": {"asha": asha.who, "ben": ben.who}, "url": manual, "contract": doc, "out": os.path.join(os.environ["AST_TEST_STATE"], "restarted.json")}
    mine = WORKERS.pop()            # the other process has one of its own
    mine.end(), mine._alive.release()
    time.sleep(0.2)
    process, job = other_process("--killed", given, wait_for_line=True)
    check("(the other backend was indexing)", documents.get(asha.user_id, job).status == "indexing")
    process.kill()
    process.wait(30)
    with db.connect("ast_owner") as c:          # its lease has run out, and this was the second time
        c.execute("UPDATE jobs SET lease_until = now() - interval '1 second', crashes = 1 WHERE document_id = %s", (job,))
    after = other_process("--restarted", {**given, "job": job})
    plain = documents.INTERRUPTED
    check("right after the restart it waits, and the page is told that no worker runs", after["asked at once"]["status"] == "waiting" and after["asked at once"]["worker"] is False
          and after["row at once"] == "indexing", after["asked at once"])
    check("the worker records it as interrupted, because it was the second time: nothing stays indexing", after["row after the worker looked"] == "interrupted", after["row after the worker looked"])
    check("... in one plain sentence, with a way to index it again",
          after["interrupted"] == {"success": False, "status": "interrupted", "documentId": job, "canIndexAgain": True, "error": plain}, after["interrupted"])
    rows = {d["id"]: d for d in after["listed"]["documents"]}
    check("the list after the restart: every document, the interrupted one so marked", rows[job]["status"] == "interrupted" and rows[doc]["status"] == "ready"
          and rows[doc]["passages"] == result["chunk_count"] and len(rows) == 3, rows)
    check("Ben sees only his own", [d["id"] for d in after["ben listed"]["documents"]] == [his["documentId"]])
    check("a ready document opens with its kept report, from its index on disk", after["opened"][doc]["success"] and after["opened"][doc]["piiReport"] == result["piiReport"]
          and after["details"][pdf["documentId"]]["tables"] == tables, after["opened"][doc])
    check("the interrupted one does not open, says why and offers to index again", after["opened"][job]["success"] is False and after["opened"][job]["error"] == plain
          and after["opened"][job]["canIndexAgain"] is True, after["opened"][job])
    check("the saved answers reopen exactly as before", after["answers"][asked["saved"]["id"]] == reopened, after["answers"].get(asked["saved"]["id"]))
    check("... with no model call and no figure check", after["calls to reopen"] == {"model": 0, "embedded": 0, "figures": 0}, after["calls to reopen"])
    check("... and none for Ben", all(r["success"] is False for r in after["ben opens hers"]), after["ben opens hers"])
    check("a question after the restart is answered from the kept index: one model call, nothing indexed", after["asked again"]["success"]
          and after["calls to ask"]["model"] == 1 and after["calls to ask"]["embedded"] == 0, (after["asked again"], after["calls to ask"]))
    check("... and Ben cannot ask about her document", after["ben asks about hers"] == {"success": False, "error": "This document is no longer available. Please upload it again."})
    check("the interrupted document can be indexed again, and then is ready", after["indexed again"]["result"]["success"] and after["indexed again"]["result"]["documentId"] == job
          and documents.get(asha.user_id, job).status == "ready", after["indexed again"])

    print("\n== indexed again since ==")
    signed.worker()
    old = send(asha, f"/history/{asked['saved']['id']}").json()
    index(asha, contract, "contract.txt", again=True)
    now = send(asha, f"/history/{asked['saved']['id']}").json()
    check("indexing again on request builds a new index", calls["embedded"] > embedded + 1 and now["document"]["currentIndexedAt"] != now["document"]["indexedAt"] == old["document"]["indexedAt"])
    check("an old answer then says its document was indexed again, and is itself the same", now["document"]["changed"] is True and now["document"]["ready"] is True
          and now["response"] == old["response"] and now["item"]["status"] == "beta", now["document"])
    new = send(asha, "/rag/query", {"docId": doc, "filename": "contract.txt", "query": "and now?"}).json()
    check("a new answer is on the current index", send(asha, f"/history/{new['saved']['id']}").json()["document"]["changed"] is False)

    log = signed.audit_text()
    check("the audit log has no question, no document id and no user id", not [x for x in ("notice period", doc, asha.user_id, KEY) if x in log])
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--killed"]:
        killed(json.loads(sys.argv[2]))
    elif sys.argv[1:2] == ["--restarted"]:
        restarted(json.loads(sys.argv[2]))
    else:
        main()
