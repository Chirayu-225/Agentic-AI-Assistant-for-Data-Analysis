"""
test_datasets.py - what a user cleaned is still there after the backend was restarted, and only for that user.

Through the real API. A second, new process plays the restarted backend: it has the same database and data folder and nothing
in memory. The model is a stand-in.
  * upload, agent, fill, divide by 1000, remove repeats: each change is a version
  * after the restart: the list, the profile, the answers, the data checks, the audit trail and its CSV, Auto-Analyze's table
    and a join all come from the saved version, exactly as before
  * opening, searching and renaming; every source has its name in the list; documents are not in it
  * an altered version is reported in plain words, and the way out that the sentence names works

Run from the "AST 2.0" folder:   python -m tests.api.test_datasets
"""
import contextlib
import io
import json
import os
import subprocess
import sys
from types import SimpleNamespace

from tests.support import signed, signing

os.environ.update(RATE_LIMIT_ENABLED="0", AST_QUERY_PLAN="0")
FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
ROWS = [[1000 + i, f"C{i % 6}", ["Pune", "Delhi", "Goa"][i % 3], "" if i in (4, 9) else ["MH", "DL", "GA"][i % 3], 12 if i % 30 else 12000, f"2025-0{1 + i % 6}-1{i % 9}"] for i in range(60)]
ORDERS = "order_no,customer,city,state,price,day\n" + "".join(",".join(map(str, r)) + "\n" for r in ROWS + [["", "C1", "Goa", "GA", 12, "2025-01-11"]] * 3)
PEOPLE = "customer,country\n" + "".join(f"C{i},Land{i}\n" for i in range(6))
JOIN = 'REASONING: r.\n\n```python\nresult = con.sql("""SELECT count(*) AS n, sum(o.price) AS price FROM orders o JOIN people p ON o.customer = p.customer""").df()\n```'


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def start():
    """The app with its models replaced, as the test and as the restarted process."""
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from analysis import query_engine
    from execution import sandbox_limits
    from llm import llm_provider
    api.SERVICE_SECRET = signing.SERVICE_SECRET
    query_engine.llm_with_fallback = lambda prompt, *a, **k: JOIN if "con.sql" in prompt else "result = int(df['price'].sum())"
    llm_provider.llm_with_fallback = lambda prompt, *a, **k: ("REASONING:\n- price: marked\n```python\ncleaned_df = df.copy()\n```" if "Defects to fix" in prompt
                                                               else "COLUMN: price\nTYPE: outliers\nEVIDENCE: some are large\nACTION: mark them\n")
    sandbox_limits.run_sandboxed_real = sandbox_limits.run_sandboxed
    sandbox_limits.run_sandboxed = lambda code, df, *a, **k: (SimpleNamespace(success=True, produced=True, value=df.assign(price_is_large=df["price"] > 1000), error=None)
                                                              if "cleaned_df" in code else sandbox_limits.run_sandboxed_real(code, df, *a, **k))
    api.run_auto_analyze = lambda content, filename, owner, table=None: {"success": True, "rows": None if table is None else [len(table), *map(str, table.columns)]}
    return api


def send(who, path, body=None, method="POST"):
    with contextlib.redirect_stdout(io.StringIO()):
        return who.request(method, path, headers=H, **({} if body is None else {"json": body}))


def everything(who, url, others) -> dict:
    """All that the saved versions stand behind, as the pages get it."""
    file = {"fileUrl": url, "filename": "orders.csv"}
    audit = send(who, "/clean/audit", {**file, "scope": "agent", "limit": 500}).json()
    audit.get("summary", {}).pop("builtAt", None)
    join = {"query": "q", "datasets": [{"alias": "orders", **file}, {"alias": "people", "fileUrl": others, "filename": "people.csv"}]}
    answer = send(who, "/analyze", {**file, "query": "total price"}).json()
    return {
        "list": send(who, "/datasets", method="GET").json(), "profile": send(who, "/profile", file).json(), "checks": send(who, "/data-checks", file).json(),
        "answer": [answer.get("resultData"), answer.get("rowsAnalyzed"), answer.get("datasetVersion")],
        "audit": audit, "csv": send(who, "/clean/audit/csv", {**file, "scope": "agent"}).text,
        "auto": send(who, "/auto-analyze", file).json()["rows"], "join": send(who, "/multi-table/query", join).json().get("resultData"),
    }


def restarted(given: dict) -> None:
    """The second process."""
    api = start()
    made = {name: signed.SignedClient(api.app, tuple(who)) for name, who in given["who"].items()}
    out = {"asha": everything(made["asha"], given["url"], given["people"]), "ben": send(made["ben"], "/datasets", method="GET").json(),
           "ben reads": send(made["ben"], "/profile", {"fileUrl": given["url"], "filename": "orders.csv"}).json()}
    from storage import session_cache
    with open(given["out"], "w", encoding="utf-8") as f:
        json.dump({**out, "cached": len(session_cache._cache)}, f)
    raise SystemExit(0)


def restart(asha, ben, url, people) -> dict:
    out = os.path.join(os.environ["AST_TEST_STATE"], "restarted.json")
    given = {"who": {"asha": asha.who, "ben": ben.who}, "url": url, "people": people, "out": out}
    from tests import ROOT
    r = subprocess.run([sys.executable, "-m", "tests.api.test_datasets", "--restarted", json.dumps(given)], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=200)
    if r.returncode:
        raise RuntimeError(r.stderr[-2000:])
    with open(out, encoding="utf-8") as f:
        return json.load(f)


def main():
    signed.database()
    api = start()
    from ingestion import data_connectors
    from storage import datasets, session_cache, versions
    asha = signed.client(api)
    ben = asha.another("ben")

    def upload(who, data, name, **headers):
        return who.post("/upload", content=data, headers={**H, "x-filename": name, **headers}).json()["url"]

    print("== upload and clean ==")
    url, people = upload(asha, ORDERS.encode(), "orders.csv"), upload(asha, PEOPLE.encode(), "people.csv")
    file = {"fileUrl": url, "filename": "orders.csv"}
    listed = lambda who=asha, q="": {d["name"]: d for d in send(who, "/datasets" + q, method="GET").json()["datasets"]}
    check("an upload is in the list at once, with its rows counted, before anything opened it", (listed()["orders.csv"]["rows"], listed()["orders.csv"]["columns"]) == (63, 6)
          and listed()["orders.csv"]["versions"] == 1 and listed()["orders.csv"]["source"] == "upload")
    p = send(asha, "/profile", file).json()
    d = listed()["orders.csv"]
    check("once it was read: rows, columns, size and date", (d["rows"], d["columns"], d["versions"], d["bytes"]) == (63, 6, 1, len(ORDERS)) and d["createdAt"] and "dataset" not in p, d)
    a0 = send(asha, "/analyze", {**file, "query": "total price"}).json()
    steps = [("the agent", "/clean/agent", {}, "Data Quality Agent"), ("divide by 1000", "/clean/scale", {"columns": ["price"]}, "Values divided by 1000"),
             ("remove repeats", "/clean/duplicates", {}, "Repeated rows removed"), ("fill with Unknown", "/clean/fill", {"unknown": True}, "Blanks filled")]
    counts = [1]
    for label, path, extra, words in steps:
        r = send(asha, path, {**file, **extra}).json()
        one = send(asha, "/datasets/" + d["id"], method="GET").json()
        counts.append(len(one["versions"]))
        made = counts[-1] > counts[-2]
        check(f"{label}: a new version, and the current one", r["success"] and (made or label == "fill with Unknown") and [v["current"] for v in one["versions"]] == [False] * (counts[-1] - 1) + [True]
              and (not made or one["versions"][-1]["madeBy"] == words), (r.get("message"), r.get("error"), one["versions"]))
    check("the agent says that its result is saved", "saved as a new version" in send(asha, "/clean/agent", {**file, "filename": "orders.csv"}).json()["message"])
    for _, path, extra, _ in steps[1:]:
        send(asha, path, {**file, **extra})
    again = send(asha, "/datasets/" + d["id"], method="GET").json()
    check("the same steps with the same results make no copies", len(again["versions"]) == counts[-1] and again["versions"][-1]["current"], again["versions"])
    before = everything(asha, url, people)
    check("answers come from the current version and name it", before["answer"][0] != a0["resultData"] and before["answer"][2]["versionNo"] == counts[-1] and a0["datasetVersion"]["versionNo"] == 1, (a0.get("resultData"), before["answer"]))
    check("the profile is of the cleaned table, and says which version it is", before["profile"]["totalRows"] == 61 and before["profile"]["dataset"]["versionNo"] == counts[-1]
          and before["profile"]["dataset"]["changedBy"] and before["profile"]["dataset"]["agentRan"] is True, before["profile"].get("dataset"))
    check("Auto-Analyze and the data checks look at it too", before["auto"][0] == 61 and "price_is_large" in before["auto"] and before["checks"]["nRows"] == 61, (before["auto"], before["checks"].get("nRows")))
    check("so does a join", before["join"] == [{"n": 61, "price": before["answer"][0]}], (before["join"], before["answer"]))
    check("the audit trail has the steps", before["audit"]["summary"]["totals"]["rowsRemoved"] == 2 and before["audit"]["summary"]["unexplained"]["count"] == 0
          and any("Divided by 1000" in r["rule"] for r in before["audit"]["summary"]["byRule"]), before["audit"].get("summary", before["audit"]))

    print("\n== a new backend process ==")
    upload(ben, PEOPLE.encode(), "ben.csv")
    after = restart(asha, ben, url, people)
    for what in before:
        check(f"{what}: the same as before the restart", after["asha"][what] == json.loads(json.dumps(before[what])), (after["asha"][what], before[what]))
    check("Ben has his own list and cannot read hers", [x["name"] for x in after["ben"]["datasets"]] == ["ben.csv"] and after["ben reads"]["success"] is False, after["ben"])
    session_cache.clear()
    check("after half an hour the same: the table is read back, not cleaned anew", everything(asha, url, people)["answer"] == before["answer"])

    print("\n== open, search, rename ==")
    r = send(asha, f"/datasets/{d['id']}/open", {}).json()
    check("open answers like an upload does", r == {"success": True, "url": url, "filename": "orders.csv", "versionNo": counts[-1]}, r)
    check("search looks in the name, whatever the case", set(listed(q="?search=ORD")) == {"orders.csv"} and listed(q="?search=%25") == {} and listed(q="?search=_") == {})
    r = send(asha, "/datasets/" + d["id"], {"name": "  Orders 2025 "}, "PATCH").json()
    check("a new name keeps the ending, which decides how the file is read", r == {"success": True, "name": "Orders 2025.csv"}, r)
    check("a page that still has the old name open goes on with the same dataset", send(asha, "/analyze", {**file, "query": "total price"}).json()["resultData"] == before["answer"][0])
    for bad, why in {"": "Type a name", " \n ": "Type a name"}.items():
        check(f"{bad!r} is no name", why in send(asha, "/datasets/" + d["id"], {"name": bad}, "PATCH").json()["error"])
    other = upload(asha, ORDERS.encode(), "copy.csv")
    ids = {n: x["id"] for n, x in listed().items()}
    r = send(asha, "/datasets/" + ids["copy.csv"], {"name": "Orders 2025"}, "PATCH").json()
    check("two datasets with the same file cannot share a name", other == url and r == {"success": False, "error": "You already have this file under that name."}, r)
    check("that copy is a dataset of its own, still the original", listed()["copy.csv"]["versions"] == 1 and send(asha, "/profile", {"fileUrl": url, "filename": "copy.csv"}).json()["totalRows"] == 63)
    send(asha, "/datasets/" + d["id"], {"name": "orders.csv"}, "PATCH")

    print("\n== where a dataset came from ==")
    joined = send(asha, "/multi-table/query", {"query": "q", "datasets": [{"alias": "orders", **file}, {"alias": "people", "fileUrl": people, "filename": "people.csv"}]}).json()
    made = send(asha, "/multi-table/result", {"resultId": joined["resultId"], "kind": "dataset"}).json()
    import pandas as pd
    frame = pd.DataFrame({"a": [1, 2]})
    fetch = data_connectors.fetch_mysql, data_connectors.fetch_postgres, data_connectors.fetch_drive
    data_connectors.fetch_mysql = lambda params, connect=None: (frame, False)
    data_connectors.fetch_postgres = lambda params, connect=None: (frame.assign(b=1), False, "public.stock")
    data_connectors.fetch_drive = lambda link, http=None: (b"x,y\n1,2\n", "shared.csv")
    login = {"host": "localhost", "port": 3306, "user": "u", "password": "p", "database": "shop", "table": "sales"}
    imports = [send(asha, "/connect/mysql", login).json(), send(asha, "/connect/postgres", {**login, "table": "stock"}).json(),
               send(asha, "/connect/google-drive", {"link": "https://drive.google.com/file/d/" + "a" * 30 + "/view"}).json()]
    data_connectors.fetch_mysql, data_connectors.fetch_postgres, data_connectors.fetch_drive = fetch
    upload(asha, b"p,q\n1,2\n", "Table 1 (page 1).csv", **{"x-source": "document_table"})
    upload(asha, b"a report", "report.pdf"), upload(asha, b"notes", "notes.txt")
    got = {n: (x["source"], x["rows"]) for n, x in listed().items()}
    check("each has its own source, with its rows where they are known", all(i["success"] for i in imports) and made["success"]
          and got == {"orders.csv": ("upload", 61), "copy.csv": ("upload", 63), "people.csv": ("upload", 6), "join_result.csv": ("join", 1), "sales.csv": ("mysql", 2),
                      "stock.csv": ("postgres", 2), "shared.csv": ("drive", 1), "Table 1 (page 1).csv": ("document_table", 1)}, (got, imports, made))
    check("the last changed first", list(listed())[0] in ("Table 1 (page 1).csv",), list(listed()))
    send(asha, "/pii/scan", {"fileUrl": people, "filename": "people.csv"})
    check("the personal-data check of a joined file counts its rows too", listed()["people.csv"]["rows"] == 6)

    print("\n== an altered version ==")
    current = datasets.get(asha.user_id, d["id"]).version
    path = os.path.join(versions.folder(asha.user_id), f"{current.id}.parquet")
    with open(path, "r+b") as f:
        f.seek(300)
        byte = f.read(1)
        f.seek(300)
        f.write(bytes([byte[0] ^ 1]))
    session_cache.clear()
    audit_ledger = api.audit_ledger
    audit_ledger._store.clear()
    from storage import cache_layer
    cache_layer.clear_all()
    sentence = str(versions.Damaged(current.number))
    said = {p: send(asha, p, b).json().get("error") for p, b in {
        f"/datasets/{d['id']}/open": {}, "/profile": file, "/analyze": {**file, "query": "total price"}, "/clean/fill": file, "/clean/scale": {**file, "columns": ["price"]},
        "/clean/duplicates": file, "/clean/audit": file, "/auto-analyze": file}.items()}
    check("every page that needs it says so, in the same plain words", set(said.values()) == {sentence} and "Traceback" not in sentence and ".parquet" not in sentence, said)
    check("... a join too", sentence in send(asha, "/multi-table/query", {"query": "q", "datasets": [{"alias": "o", **file}, {"alias": "p", "fileUrl": people, "filename": "people.csv"}]}).json()["error"])
    url2 = upload(asha, ORDERS.encode(), "orders.csv")
    r = send(asha, "/clean/agent", file).json()
    check("the way out it names works: upload again, run the agent", url2 == url and r["success"] and send(asha, "/analyze", {**file, "query": "total price"}).json()["success"], r.get("error"))
    with open(path, "r+b") as f:
        f.write(b"????")
    check("the older, altered version is not repaired by guessing", datasets.get(asha.user_id, d["id"]).version.id != current.id)

    log = signed.audit_text()
    check("the audit log has the opening and the renaming, and no value or user id", all(e in log for e in ("dataset_opened", "dataset_renamed")) and not [x for x in (asha.user_id, "Land1") if x in log])
    with signed.database().connect("ast_owner") as c:
        bodies = " ".join(r[0] for r in c.execute("SELECT body FROM audit_entries"))
    check("a dataset's id is in the lasting part of an entry, its name only in the part that can be erased", d["id"] in bodies and "Orders 2025" in log and "Orders 2025" not in bodies)

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--restarted"]:
        restarted(json.loads(sys.argv[2]))
    main()
