"""
test_join_results.py - a join result can be exported, or used as a new dataset that is treated like any upload.

Through the real HTTP routes, with a stubbed model:
  * the answer carries the chart, takeaway and summary, and they are right
  * CSV and Excel hold every row, not only the rows on the page, with dates and whole numbers as a person writes them
  * text that a spreadsheet would run as a formula stays text
  * the new dataset goes through the personal-data scan, the profile, cleaning, a question and another join
  * another session cannot reach a result; it gets the same answer as for an id that never existed

Run from the "AST 2.0" folder:   python -m tests.api.test_join_results     (no model, no network)
"""
import io
import json
import os
import tempfile

_TMP = tempfile.mkdtemp(prefix="join_results_")
os.environ["AUDIT_LOG_PATH"] = os.path.join(_TMP, "audit.jsonl")
os.environ["LLM_USAGE_PATH"] = os.path.join(_TMP, "llm_usage.json")
os.environ["LOCAL_UPLOAD_DIR"] = os.path.join(_TMP, "uploads")
os.environ["PYTHON_SERVICE_SECRET"] = "s3cret-for-tests"
os.environ["RATE_LIMIT_ENABLED"] = "0"

import pandas as pd

FAIL = []
H = {"x-service-secret": "s3cret-for-tests"}
PEOPLE = ["asha", "ben", "chen", "dev", "esi", "fay"]
CUSTOMERS = "customer_id,country,email\n" + "".join(
    f"C{i},{c},{p}@example.com\n" for i, (c, p) in enumerate(zip(["India", "Japan", "Brazil", "Kenya", "Peru", "Chile"], PEOPLE)))
ORDERS = "order_id,customer_id,amount,day,note\n" + "".join(
    f"{1000 + i},C{i % 6},{(6 - i % 6) * 10},2024-{1 + i % 3:02d}-15,{'=1+1' if i == 0 else 'ok'}\n" for i in range(24))


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    from fastapi.testclient import TestClient
    import api
    from analysis import join_export, multi_table_service, query_engine
    from storage import local_store, result_store
    api.SERVICE_SECRET = "s3cret-for-tests"
    for k in list(os.environ):
        if k.startswith(("GEMINI_", "FALLBACK_", "GROQ_", "DATABASE_URL", "AST_DATASET")):
            os.environ.pop(k)
    client = TestClient(api.app)
    post = lambda path, body: client.post(path, json=body, headers=H)
    files = [{"alias": "orders", "fileUrl": local_store.save_bytes(ORDERS.encode()), "filename": "orders.csv"},
             {"alias": "customers", "fileUrl": local_store.save_bytes(CUSTOMERS.encode()), "filename": "customers.csv"}]

    def ask(sql, datasets=files, session="s1"):
        reply = f'REASONING: r.\n\n```python\nresult = con.sql("""\n{sql}\n""").df()\n```'
        query_engine.llm_with_fallback = lambda *a, **k: reply
        return post("/multi-table/query", {"datasets": datasets, "query": "q", "sessionId": session}).json()

    print("== what comes with the answer ==")
    join = "FROM orders o JOIN customers c ON o.customer_id = c.customer_id"
    r = ask(f"SELECT c.country, SUM(o.amount) AS revenue {join} GROUP BY 1 ORDER BY 2 DESC")
    check("chart, takeaway and summary", r["success"] and r["chart"]["type"] == "bar" and r["chart"]["x"][0] == "India"
          and r["takeaway"] == "Top 3 countries make up 71% of the total revenue."        # (60 + 50 + 40) / 210
          and r["summary"].startswith("Uses orders and customers."), {k: r.get(k) for k in ("chart", "takeaway", "summary", "error")})
    r = ask(f"SELECT c.country, SUM(o.amount) AS revenue {join} GROUP BY 1 ORDER BY 2 DESC LIMIT 2")
    check("a cut result claims no share of the total", r["takeaway"].startswith("Among the rows shown") and "%" not in r["takeaway"], r["takeaway"])
    r = ask(f"SELECT c.country, SUM(o.amount) AS revenue {join} GROUP BY 1 ORDER BY 2 DESC LIMIT 6")
    check("a LIMIT that cut nothing is still the whole result", r["takeaway"].startswith("Top 3 countries make up 71%"), r["takeaway"])
    r = ask(f"SELECT upper(c.country) AS place, SUM(o.amount) AS revenue {join} GROUP BY 1")
    check("SQL this reader does not know: no summary, and no guess", r["success"] and r["summary"] is None and r["chart"] is not None, r.get("summary"))

    print("\n== export ==")
    multi_table_service.MAX_RESULT_ROWS, keep = 5, multi_table_service._records.__defaults__
    multi_table_service._records.__defaults__ = (5,)
    full = ask(f"SELECT o.order_id, o.customer_id, o.amount, o.day, o.note, c.country, c.email {join} ORDER BY o.order_id")
    multi_table_service._records.__defaults__ = keep
    rid = full["resultId"]
    check("the page gets the first rows only", len(full["resultData"]) == 5 and full["joinCheck"]["showing"] == "Showing the first 5 of 24 rows.", full["joinCheck"])
    res = post("/multi-table/result", {"resultId": rid, "sessionId": "s1", "kind": "csv"})
    got = pd.read_csv(io.BytesIO(res.content), dtype=str)
    check("CSV: every row, as a download", len(got) == 24 and 'filename="join_result.csv"' in res.headers["content-disposition"]
          and res.headers["content-type"].startswith("text/csv"), (len(got), dict(res.headers)))
    check("CSV: dates without a time", got["day"][0] == "2024-01-15", got["day"][0])
    check("CSV: text that looks like a formula cannot run", got["note"][0] == "'=1+1", got["note"][0])
    res = post("/multi-table/result", {"resultId": rid, "sessionId": "s1", "kind": "xlsx"})
    from openpyxl import load_workbook
    sheet = load_workbook(io.BytesIO(res.content)).active
    rows = list(sheet.iter_rows())
    note = rows[1][[c.value for c in rows[0]].index("note")]
    check("Excel: every row, and the formula-like text is text", len(rows) == 25 and note.value == "=1+1" and note.data_type == "s", (len(rows), note.data_type))
    amount = rows[1][[c.value for c in rows[0]].index("amount")].value
    check("Excel: an amount is a number, an id stays the text the app treats it as", amount == 60 and not isinstance(amount, str)
          and rows[1][0].value == "1000", (amount, rows[1][0].value))
    blanks = join_export.to_csv(pd.DataFrame({"id": [1.0, None], "x": [1.5, 2.0], "t": ["-5", "é"]}), True).decode("utf-8-sig")
    check("a whole-number column with a blank stays whole; -5 and accents are kept", blanks.split() == ["id,x,t", "1,1.5,-5", ",2.0,é"], blanks)

    print("\n== as a new dataset ==")
    new = post("/multi-table/result", {"resultId": rid, "sessionId": "s1", "kind": "dataset"}).json()
    check("it is stored like an upload", new["success"] and new["url"].startswith("local://") and new["rows"] == 24, new)
    stored = local_store.load(new["url"])
    check("its values are unchanged (no apostrophe)", b",=1+1," in stored and not stored.startswith(b"\xef\xbb\xbf"), stored[:200])
    ref = {"fileUrl": new["url"], "filename": new["filename"]}
    scan = post("/pii/scan", {**ref, "sessionId": "s1"}).json()
    check("personal-data scan: the email column is flagged", scan["success"] and "email" in [c["column"] for c in scan["piiReport"]["flaggedColumns"]], str(scan)[:300])
    prof = post("/profile", ref).json()
    check("profile, with its own personal-data report", prof["success"] and prof["totalRows"] == 24 and prof["piiReport"]["flaggedColumns"], str(prof)[:200])
    check("cleaning", post("/clean", ref).json()["success"])
    q = post("/analyze", {**ref, "query": "What is the dataset about?", "sessionId": "s1"}).json()
    check("a question", q["success"], str(q)[:200])
    again = ask("SELECT j.order_id, c.country FROM joined j JOIN customers c ON j.customer_id = c.customer_id", [{"alias": "joined", **ref}, files[1]])
    check("another join", again["success"] and again["rowCount"] == 24 and again["joinCheck"]["recount"]["status"] == "matched", str(again)[:300])

    print("\n== who can reach it ==")
    body = {"resultId": rid, "sessionId": "someone-else", "kind": "csv"}
    other, never = post("/multi-table/result", body).json(), post("/multi-table/result", {**body, "resultId": "0" * 32}).json()
    check("another session gets nothing, exactly as for an unknown id", other == never == {"success": False, "error": join_export.EXPIRED}, (other, never))
    check("no service secret: refused", client.post("/multi-table/result", json=body).status_code == 401)
    empty = ask(f"SELECT o.order_id {join} WHERE o.amount < 0")
    out = post("/multi-table/result", {"resultId": empty["resultId"], "sessionId": "s1", "kind": "dataset"}).json()
    check("an empty result is not a dataset", out["success"] is False and "no rows" in out["error"], out)
    check("an unknown kind is refused", post("/multi-table/result", {"resultId": rid, "sessionId": "s1", "kind": "exe"}).json()["success"] is False)
    result_store._clock = lambda: 10 ** 9
    check("results expire", result_store.get("s1", rid) is None)
    with open(os.environ["AUDIT_LOG_PATH"], encoding="utf-8") as f:
        log = f.read()
    check("the audit log records the export, and no value from it", "join_result_export" in log and "asha" not in log and "India" not in log)
    json.dumps(full)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
