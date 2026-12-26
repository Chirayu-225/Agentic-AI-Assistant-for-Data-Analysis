"""
test_catalogue.py - metrics that people define, on every way through the API (step M2 of docs/design/phase-2.md).

  * the value on the page is the value of the calculation (tests/metrics/planted.py), in days, weeks and months
  * a column that is not there, text to add up, personal data to split by, a formula: refused in words, and nothing is saved
  * a change makes a new version; the old one stays as it was; two people at once: one of them is told
  * newer data is computed at once; without a used column it is held; a damaged file gives a sentence, never a value
  * two computations that differ: no value anywhere
  * deleted: nothing is left. An editor does not delete what a colleague made or changed

Run from the "AST 2.0" folder:   python -m tests.metrics.test_catalogue
"""
import contextlib
import io
import os
import threading
import uuid
from datetime import date

from tests.metrics import planted
from tests.support import checks, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from metrics import catalogue, definition, periods, values
    from storage import datasets, feeds, local_store
    asha = signed.client(api)

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def upload(name, table, who=asha):
        url = send(who, "POST", "/upload", data=table.to_csv(index=False).encode(), headers={"x-filename": name})["url"]
        send(who, "POST", "/profile", {"fileUrl": url, "filename": name})
        return next(d["id"] for d in send(who, "GET", "/datasets")["datasets"] if d["name"] == name)
    root = signed.database().connect("ast_owner", autocommit=True)
    count = lambda t: root.execute(f"SELECT count(*) FROM {t}").fetchone()[0]

    table = planted.sales()
    table["contact_email"] = [f"p{i % 3}@example.com" for i in range(len(table))]
    file = upload("sales.csv", table)
    last = table["order_date"].max().date()
    feed = send(asha, "POST", "/feeds", {"name": "Sales", "datasetId": file, "dateColumn": "order_date", "completeTo": "2026-12-13"})["feed"]["id"]
    total = {"calculation": {"agg": "sum", "column": "amount"}, "splits": ["region"], "unit": "₹", "better": "higher", "filters": [{"column": "status", "op": "=", "value": "paid"}]}
    only = lambda region: {**total, "filters": [*total["filters"], {"column": "region", "op": "=", "value": region}]}

    print("== the form ==")
    offered = {c["name"]: c for c in send(asha, "GET", f"/feeds/{feed}/columns")["columns"]}
    check("what can be chosen: each column with what it holds", offered["amount"]["kind"] == "num" and offered["order_date"]["kind"] == "datetime" and offered["region"]["maySplit"], offered)
    check("a column with personal data is not offered to split by, and its values are not listed", offered["contact_email"]["personal"] and not offered["contact_email"]["maySplit"] and offered["contact_email"]["values"] == [])
    seen = send(asha, "POST", "/metrics/preview", {"feedId": feed, "definition": total})
    check("before saving: the definition in words, and the last two periods", seen["sentence"] == "Sum of amount, only rows where status is “paid”, by order_date." and [v["value"] for v in seen["last"]["values"]] == [planted.SALES["before"], planted.SALES["after"]] and count("metrics") == 0, seen)
    typo = send(asha, "POST", "/metrics/preview", {"feedId": feed, "definition": {**total, "filters": [{"column": "status", "op": "=", "value": "Paid"}]}})
    check("a value that no row has is named before saving, because the metric would be 0", typo["note"] == "No row has “Paid” in status: check the spelling." and typo["success"] and seen["note"] == "", (typo, seen))
    wrong = {"a column that is not there": ({"calculation": {"agg": "sum", "column": "profit"}}, "no column profit"), "text to add up": ({"calculation": {"agg": "sum", "column": "region"}}, "not numbers"),
             "personal data to split by": ({**total, "splits": ["contact_email"]}, "personal data"), "a formula": ({**total, "formula": "a*b"}, "not complete"), "nothing": ({}, "how the metric"),
             "a filter of another kind": ({**total, "filters": [{"column": "amount", "op": ">", "value": "much"}]}, "does not fit")}
    for label, (raw, says) in wrong.items():
        got = [send(asha, "POST", p, {"feedId": feed, "name": "Wrong", "definition": raw}) for p in ("/metrics", "/metrics/preview")]
        check(f"refused, in words: {label}", all(g["success"] is False and says in g["error"] for g in got) and count("metrics") == 0, got)

    print("\n== values ==")
    made = send(asha, "POST", "/metrics", {"feedId": feed, "name": "Revenue", "description": "All of it", "definition": total})
    metric = made["metric"]["id"]
    one = lambda period="week", who=asha: send(who, "GET", f"/metrics/{metric}?period={period}")
    for period in ("day", "week", "month"):
        expected = values.over_time(table, definition.read({**total, "date": "order_date"}), period, date(2026, 12, 13))
        got = one(period)["series"]
        check(f"by {period}: exactly what the calculation gives, and as many rows", [(v["start"], v["value"], v["rows"]) for v in got["values"]] == [(v.start.isoformat(), v.value, v.rows) for v in expected.values] and got["values"], got)
    week = one()["series"]
    check("the row without a date is counted and said", week["withoutDate"] == planted.SALES["without_date"], week)
    check("three calculations are kept, with their values", count("metric_runs") == 3 and count("metric_values") > 3)
    real_read, reads = catalogue.source.read, []
    catalogue.source.read = lambda *a: reads.append(1) or real_read(*a)
    before = count("metric_values")
    listed = send(asha, "GET", "/metrics")["metrics"][0]
    check("the list has the last two weeks, and neither it nor the page reads the file again", [v["value"] for v in listed["last"]["values"]] == [400.0, 290.0] and one()["success"] and not reads and count("metric_values") == before, listed)
    catalogue.source.read = real_read
    check("the same name twice is refused", "already a metric" in send(asha, "POST", "/metrics", {"feedId": feed, "name": "REVENUE", "definition": total})["error"])

    print("\n== versions ==")
    change = lambda version, raw, name="Revenue", who=asha: send(who, "PATCH", f"/metrics/{metric}", {"version": version, "name": name, "description": "", "definition": raw})
    check("the same definition again is no new version; a new name neither", change(1, total)["metric"]["version"] == 1 and change(1, None, "Net revenue")["metric"]["version"] == 1)
    kept = root.execute("SELECT * FROM metric_values ORDER BY 1, 2, 3, 5").fetchall()
    south = only("South")
    after = change(1, south, "Net revenue")
    page = one()
    check("another definition is version 2, and its values are its own", after["metric"]["version"] == 2 and [v["value"] for v in page["series"]["values"][-2:]] == [200.0, 90.0], page["series"])
    check("the page lists both, in words", [v["version"] for v in page["versions"]] == [2, 1] and "“South”" in page["versions"][0]["sentence"] and "South" not in page["versions"][1]["sentence"], page["versions"])
    check("... and what was computed with version 1 is as it was", [r for r in root.execute("SELECT * FROM metric_values ORDER BY 1, 2, 3, 5").fetchall() if r in kept] == kept)
    check("somebody who looked at version 1 is told, and changes nothing", "meanwhile" in change(1, total)["error"] and one()["metric"]["version"] == 2)
    said, meet, real = [], threading.Barrier(2), catalogue.metric_rows.change

    def together(*a):
        with contextlib.suppress(threading.BrokenBarrierError):
            meet.wait(5)
        return real(*a)
    catalogue.metric_rows.change = together
    space, m = asha.user_id, catalogue.metric_rows.get(asha.user_id, metric)

    def edit(value):
        try:
            said.append(catalogue.change(space, feeds.get(space, feed), m, 2, "Net revenue", "", only(value)).version_no)
        except feeds.Refused as e:
            said.append(str(e))
    threads = [threading.Thread(target=edit, args=(v,)) for v in ("North", "West")]
    [t.start() for t in threads], [t.join() for t in threads]
    catalogue.metric_rows.change = real
    check("two changes at the same moment: one version 3, the other person is told", sorted(map(str, said)) == ["3", catalogue.metric_rows.CHANGED], said)
    change(3, total, "Net revenue")

    print("\n== newer data ==")
    more = table.copy()
    more.loc[len(more)] = {**{c: None for c in more.columns}, "order_date": "2026-12-15", "region": "South", "amount": 1000.0, "status": "paid", "contact_email": "x@example.com"}
    new = upload("sales-2.csv", more)
    got = send(asha, "POST", f"/feeds/{feed}/files", {"datasetId": new, "completeTo": "2026-12-20"})
    with contextlib.redirect_stdout(io.StringIO()):
        done = checks.do()
    check("it is used, and one check computes its values", got["state"] == "current" and done >= 1 and send(asha, "GET", "/metrics")["metrics"][0]["last"]["values"][-1]["value"] == 1000.0, got)
    lacks = upload("sales-3.csv", more.drop(columns=["amount"]))
    got = send(asha, "POST", f"/feeds/{feed}/files", {"datasetId": lacks, "completeTo": "2026-12-20"})
    check("a file without a column that a metric uses is held, and names it", got["state"] == "held" and "amount" in got["reasons"][0]["text"] and one()["series"]["values"][-1]["value"] == 1000.0, got)
    text = more.copy()
    text["amount"] = "much"
    got = send(asha, "POST", f"/feeds/{feed}/files", {"datasetId": upload("sales-4.csv", text), "completeTo": "2026-12-20"})
    check("... and one where it holds text", got["state"] == "held" and "holds text now, and held numbers before" in got["reasons"][0]["text"], got)

    print("\n== when it cannot be computed ==")
    real_verify = values.plan_verify.verify
    values.plan_verify.verify = lambda *a: type("V", (), {"status": "mismatch"})()
    try:
        shown = send(asha, "POST", "/metrics/preview", {"feedId": feed, "definition": total})
        bad = send(asha, "POST", "/metrics", {"feedId": feed, "name": "Doubtful", "definition": total})["metric"]["id"]
    finally:
        values.plan_verify.verify = real_verify
    kept_bad = send(asha, "GET", f"/metrics/{bad}")["series"]
    check("the two computations differ: no value on the page, in the list or kept, and a sentence", shown["last"]["values"] == [] and "did not agree" in shown["last"]["problem"] and kept_bad["values"] == [] and "did not agree" in kept_bad["problem"], (shown, kept_bad))
    send(asha, "DELETE", f"/metrics/{bad}")
    path = os.path.join(local_store.user_dir(space), "uploads", datasets.get(space, new).url[8:] + ".bin")
    root.execute("DELETE FROM metric_runs")
    with open(path, "r+b") as f:
        original = f.read()
        f.seek(0), f.write(b"X")
    damaged = one()
    with open(path, "wb") as f:
        f.write(original)
    check("the stored file was changed outside the app: a sentence, no value", damaged["success"] is False and "changed outside the app" in damaged["error"], damaged)
    check("... and with the right file again it is computed, without being kept by looking", one()["series"]["values"][-1]["value"] == 1000.0 and count("metric_runs") == 0)

    catalogue.compute(space, feeds.get(space, feed), [catalogue.metric_rows.get(space, metric)])
    before = one()["series"]
    runs = count("metric_runs")
    with open(os.path.join(os.path.dirname(catalogue.source.versions.__file__), "migrations", "0050_values_are_computed_again.sql"), encoding="utf-8") as f:
        root.execute(f.read())
    check("migration 0050: kept values go, and are computed again from the same file", runs == 3 and count("metric_runs") == count("metric_values") == 0 and one()["series"] == before and before["values"], (runs, before))

    print("\n== in a team ==")
    sales = signed.team("Sales", asha="owner", ben="editor", cleo="viewer", dan="editor")
    ben, cleo, dan, boss = (asha.another(n).within(sales) for n in ("ben", "cleo", "dan", "asha"))
    theirs = upload("team.csv", table, ben)
    shared = send(ben, "POST", "/feeds", {"name": "Sales", "datasetId": theirs, "dateColumn": "order_date", "completeTo": last.isoformat()})["feed"]["id"]
    metric = send(ben, "POST", "/metrics", {"feedId": shared, "name": "Revenue", "definition": total})["metric"]["id"]
    check("a viewer sees the values, also ones that nobody kept", one("week", cleo)["series"]["values"] and one("month", cleo)["success"])
    check("another editor does not delete it", send(dan, "DELETE", f"/metrics/{metric}")["success"] is False and one("week", ben)["success"])
    change(1, south, "Revenue", dan)
    check("after a colleague changed it, its maker deletes neither it, nor the regular table, nor the file", all(send(ben, "DELETE", p)["success"] is False for p in (f"/metrics/{metric}", f"/feeds/{shared}", f"/datasets/{theirs}")) and one("week", ben)["success"])
    root.execute("DELETE FROM users WHERE id = %s", (signed.user_id("dan").person,))
    check("a person who changed a metric can delete their account: the version stays, without the person", root.execute("SELECT count(*), count(v.created_by) FROM metric_versions v JOIN metrics m ON m.id = v.metric_id WHERE m.feed_id = %s", (shared,)).fetchone() == (2, 1) and one("week", ben)["success"])
    words = send(boss, "GET", f"/feeds/{shared}/deletion")
    check("the owner sees what goes with the regular table", any("1 metric of it" in g for g in words["goes"]), words)
    check("... and deletes it", send(boss, "DELETE", f"/feeds/{shared}")["success"] and send(boss, "GET", "/metrics")["metrics"] == [])

    print("\n== deleted ==")
    unknown = [send(asha, m, f"/metrics/{i}{p}", b)["error"] for i in (uuid.uuid4(), "junk", metric) for m, p, b in (("GET", "", None), ("PATCH", "", {"version": 1, "name": "x"}), ("GET", "/deletion", None), ("DELETE", "", None))]
    check("one that never existed, or is somebody else's: the same sentence everywhere", len(set(unknown)) == 1, unknown)
    mine = send(asha, "GET", "/metrics")["metrics"][0]["id"]
    check("a metric goes with its versions and values, and the regular table stays", send(asha, "DELETE", f"/metrics/{mine}")["success"] and [count(t) for t in ("metrics", "metric_versions", "metric_runs", "metric_values")] == [0] * 4 and count("feeds") == 1)
    log = signed.audit_text()
    check("the log says what was done, without names or values", all(f'"{e}"' in log for e in ("metric_made", "metric_changed", "metric_deleted")) and "Net revenue" not in log and "South" not in log)
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
