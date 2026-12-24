"""
test_cleaning_notice.py - what is open in the cleaning of a file is said wherever a figure of it is shown (step 2 of docs/design/cleaning-engine.md).

  * questions, follow-ups, joins, Auto-Analyze, metrics, the Monitor page, alerts, dashboards, briefs, explanations and the history
  * the line says whether the open point touches a column that was used
  * it is looked up each time: an answer from before shows what became of its points, also when the figure itself comes from a cache
  * a file over 50 MB says that it was not cleaned, a check that crashed is named, and a state that cannot be read is not taken for "nothing is open"
  * the kept state holds no value from a cell, belongs to its workspace, and goes with the dataset

Run from the "AST 2.0" folder:   python -m tests.api.test_cleaning_notice
"""
import contextlib
import io
import json
import os
import tempfile
from datetime import UTC, datetime, timedelta

import pandas as pd

from tests.support import checks, fake_ai, signed, signing

os.environ["AST_TEST_AI_LOG"] = os.path.join(tempfile.mkdtemp(prefix="ast_ai_"), "calls.jsonl")
FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


class Said(dict):
    """An answer. A part that is missing fails the check that wanted it, and not the whole test."""

    def __missing__(self, name):
        return [Said()] if name in ("cleaning", "alerts", "kpis", "metrics", "tiles") else Said()


def main():
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        import api
    from data_cleaning import cleaning, notice, value_validators
    from ingestion import file_reader
    import psycopg
    from storage import brief_rows, cache_layer, database, datasets, space as spaces, versions
    fake_ai.install()
    from llm import llm_provider
    others = llm_provider._call_groq

    def reply(prompt, *a, **k):
        for column in ("amount", "units", "id"):
            if f"total {column}" in prompt and "select" in prompt:
                return json.dumps({"select": [{"agg": "sum", "column": column, "as": "total"}]})
        if "con.sql" in prompt and "join them" not in prompt:              # the way of a large file
            return "REASONING: r.\n\n```python\nresult = con.sql(\"SELECT sum(amount) AS total FROM data\").df()\n```"
        return others(prompt, *a, **k).replace("SELECT o.order_id, o.amount, c.country FROM orders o JOIN people c ON o.customer_id = c.customer_id", "SELECT a.region, a.units, b.amount FROM a JOIN b ON a.day = b.day AND a.region = b.region")
    llm_provider._call_groq = reply
    db = signed.database()
    root = db.connect("ast_owner", autocommit=True)
    one = lambda sql, *a: root.execute(sql, a).fetchone()[0]
    asha, ben = signed.client(api, "asha"), signed.client(api, "ben")

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(log):
            r = who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {}))
        got = json.loads(r.text, object_hook=Said)
        if isinstance(got, dict) and not got.get("success", True):
            print(f"      ({method} {path}: {str(got)[:300]})")
        return got

    def upload(who, name, table):
        url = send(who, "POST", "/upload", data=table if isinstance(table, bytes) else table.to_csv(index=False).encode(), headers={"x-filename": name})["url"]
        return url, next(d["id"] for d in send(who, "GET", "/datasets")["datasets"] if d["name"] == name)

    def ask(url, name, question, who=asha):
        return send(who, "POST", "/analyze", {"fileUrl": url, "filename": name, "query": question})
    for who in (asha, ben):
        send(who, "POST", "/privacy", {"level": "standard", "backup": "not_high", "highRisk": "allow", "viewersDownload": False})

    # ── one file: `amount` has numbers that may stand for "missing", `sold` has two readings, `region` is fine ──
    week = brief_rows.week_of(datetime.now(UTC), "Asia/Kolkata")
    sunday = week + timedelta(days=6)

    def orders(last=400, doubt=True):
        t = pd.DataFrame([((week - timedelta(weeks=9 - i) + timedelta(days=d)).isoformat(), r, round((last if i == 9 else 400) / 28 + len(r) + d, 1), 5 + d) for i in range(10) for d in range(7) for r in ("North", "South")],
                         columns=["day", "region", "amount", "units"])
        if doubt:
            t.loc[[3, 60, 90], "amount"] = 999999
        return t
    url, first = upload(asha, "orders.csv", orders())

    print("\n== questions ==")
    a = ask(url, "orders.csv", "total amount")
    said = a.get("cleaning") or [{}]
    check("an answer names the open point on the column it used", a["success"] and said[0].get("columns") == ["amount"] and said[0]["touching"] == 1 and said[0]["strong"] and "`amount`" in said[0]["text"], a)
    b = ask(url, "orders.csv", "total units")
    check("... and says in grey that there is one, when it touches nothing that was used", b["success"] and b["cleaning"][0]["open"] == 1 and b["cleaning"][0]["touching"] == 0 and not b["cleaning"][0]["strong"], b.get("cleaning"))
    told = notice.used_columns({"code": "len(df)"}, ["amount", "units"])
    every = notice.Notice(open=(notice.Open("placeholder_number", "amount", 3),)).about(told)
    check("when the columns cannot be told from the code, every open point counts", told is None and every["touching"] == 1 and every["strong"], (told, every))
    clean_url, _ = upload(asha, "clean.csv", orders(doubt=False))
    check("a file with nothing open says nothing", ask(clean_url, "clean.csv", "total amount")["cleaning"] == [], ask(clean_url, "clean.csv", "total amount"))
    kept = one("SELECT state::text FROM cleaning_states WHERE dataset_id = %s", first)
    check("the kept state names the rule, the column and a count, and no value", json.loads(kept)["open"] == [["placeholder_number", "amount", 3]] and "999999" not in kept and "North" not in kept, kept)
    check("it is above the profile too", send(asha, "POST", "/profile", {"fileUrl": url, "filename": "orders.csv"})["cleaning"][0]["open"] == 1)

    print("\n== a cached answer shows the new state ==")
    real = notice._state
    notice._state = lambda *a, **k: {"open": [["placeholder_number", "amount", 3], ["exact_copies", "", 2]], "failed": [], "limited": []}
    again = ask(url, "orders.csv", "total amount")
    notice._state = lambda *a, **k: {"open": [], "failed": [], "limited": []}
    settled = ask(url, "orders.csv", "total amount")
    item = send(asha, "GET", f"/history/{a['saved']['id']}")
    notice._state = real
    check("the same question a moment later: the same figure, with the points of now", again["resultData"] == a["resultData"] == settled["resultData"] and again["cleaning"][0]["open"] == 2 and settled["cleaning"] == [], (again.get("cleaning"), settled.get("cleaning")))
    check("the history keeps what was said then, and says what became of it", item["response"]["cleaning"][0]["open"] == 1 and item["cleaningSince"] == "Since then 1 open point was settled.", item["response"])
    check("... and is silent when nothing changed", send(asha, "GET", f"/history/{a['saved']['id']}")["cleaningSince"] == "")

    print("\n== a regular table: metric, Monitor page, alert, dashboard, brief, explanation ==")
    feed = send(asha, "POST", "/feeds", {"name": "Orders", "datasetId": first, "dateColumn": "day", "completeTo": sunday.isoformat()})["feed"]["id"]
    sum_of = lambda column: {"calculation": {"agg": "sum", "column": column}, "dividedBy": None, "filters": [], "splits": ["region"], "unit": "", "better": "higher"}
    check("the preview of a metric says it", send(asha, "POST", "/metrics/preview", {"feedId": feed, "definition": sum_of("amount")})["cleaning"][0]["open"] == 1)
    metric = send(asha, "POST", "/metrics", {"feedId": feed, "name": "Net revenue", "definition": sum_of("amount")})["metric"]["id"]
    plain = send(asha, "POST", "/metrics", {"feedId": feed, "name": "Pieces", "definition": sum_of("units")})["metric"]["id"]
    page, other = send(asha, "GET", f"/metrics/{metric}"), send(asha, "GET", f"/metrics/{plain}")
    check("the page of a metric: strong when its column is open", page["cleaning"][0]["strong"] and page["cleaning"][0]["name"] == "Orders" and page["series"]["values"], page.get("cleaning"))
    check("... grey when it is another one", not other["cleaning"][0]["strong"], other.get("cleaning"))
    check("the list of metrics", {m["name"]: m["cleaning"][0]["touching"] for m in send(asha, "GET", "/metrics")["metrics"]} == {"Net revenue": 1, "Pieces": 0})
    kpi = send(asha, "POST", "/kpis", {"metricId": metric, "period": "week", "rules": [{"kind": "limit", "settings": {"above": 1}}]})
    check("a watched figure", kpi["success"] and kpi["kpi"]["cleaning"][0]["touching"] == 1 and send(asha, "GET", "/kpis")["kpis"][0]["cleaning"][0]["touching"] == 1, kpi)
    with contextlib.redirect_stdout(log):
        checks.do()
    alerts = send(asha, "GET", "/alerts")["alerts"]
    check("an alert is raised all the same, and says first that it may be the data", len(alerts) == 1 and alerts[0]["cleaning"][0]["text"].startswith("This may be the data."), alerts)
    check("... also when it is opened alone", send(asha, "GET", f"/alerts/{alerts[0]['id']}")["alert"]["cleaning"][0]["touching"] == 1)
    board = send(asha, "POST", "/dashboards", {"name": "Board"})["dashboard"]["id"]
    tiles = send(asha, "POST", f"/dashboards/{board}/pin", {"what": "metric", "id": metric, "period": "week"})["dashboard"]["tiles"]
    check("a tile of a dashboard", tiles[0]["cleaning"][0]["touching"] == 1, tiles)
    why = send(asha, "GET", f"/metrics/{metric}/why")
    check("where a change is", why["success"] and why["why"]["cleaning"][0]["touching"] == 1, why)
    told = send(asha, "POST", f"/metrics/{metric}/explain", {})
    check("... and the saved explanation", told["success"] and send(asha, "GET", f"/results/{told['saved']}")["response"]["why"]["cleaning"][0]["touching"] == 1, told)
    from briefs import facts
    with contextlib.redirect_stdout(log):
        gathered = facts.gather(spaces.personal(one("SELECT workspace_id FROM datasets WHERE id = %s", first)), week)
    check("a weekly brief names the table", [n["name"] for n in gathered.facts["cleaning"]] == ["Orders"], gathered.facts["cleaning"])

    print("\n== a waiting date stops what is computed over time ==")
    notice._state = lambda *a, **k: {"open": [["date_reading", "day", 4]], "failed": [], "limited": []}
    stopped = send(asha, "POST", "/metrics/preview", {"feedId": feed, "definition": sum_of("units")})
    notice._state = real
    check("no value, and the reason", stopped["last"]["values"] == [] and "can be read in two ways" in stopped["last"]["problem"], stopped)
    check("a waiting point on another column stops nothing", send(asha, "POST", "/metrics/preview", {"feedId": feed, "definition": sum_of("amount")})["last"]["values"] != [])

    print("\n== joins, Auto-Analyze and its follow-up ==")
    join = send(asha, "POST", "/multi-table/query", {"datasets": [{"fileUrl": url, "filename": "orders.csv", "alias": "a"}, {"fileUrl": clean_url, "filename": "clean.csv", "alias": "b"}], "query": "join them"})
    check("a join names the table with an open point, and only that one", join["success"] and [n["name"] for n in join["cleaning"]] == ["orders.csv"], join)
    report = send(asha, "POST", "/auto-analyze", {"fileUrl": url, "filename": "orders.csv"})
    check("an Auto-Analyze report", report["success"] and report["cleaning"][0]["touching"] == 1, report)
    check("... also when it is opened again", send(asha, "GET", f"/results/{report['saved']['id']}")["response"]["cleaning"][0]["open"] == 1)
    after = send(asha, "POST", "/auto-analyze/follow-up", {"fileUrl": url, "filename": "orders.csv", "insights": [{"finding": "x", "action": "y"}], "question": "why?"})
    check("... and a follow-up", after["success"] and after["cleaning"][0]["open"] == 1, after)

    print("\n== 28. a file over 50 MB was not cleaned, and it is said ==")
    big, _ = upload(asha, "big.csv", b"id,amount\n" + b"".join(b"%d,%d\n" % (i, i % 7) for i in range(3000)))
    real_limit = file_reader.LARGE_FILE_THRESHOLD_BYTES
    file_reader.LARGE_FILE_THRESHOLD_BYTES = 1000
    out = ask(big, "big.csv", "total amount")
    large = send(asha, "POST", "/profile", {"fileUrl": big, "filename": "big.csv"})
    file_reader.LARGE_FILE_THRESHOLD_BYTES = real_limit
    check("above the profile", "over 50 MB" in large["cleaning"][0]["text"], large.get("cleaning"))
    check("under an answer", out["success"] and "It was not cleaned" in out["cleaning"][0]["text"], out)

    print("\n== a check that crashed, and a state that cannot be read ==")
    odd, odd_id = upload(asha, "odd.csv", orders(doubt=False).assign(k=1))
    space = spaces.personal(one("SELECT workspace_id FROM datasets WHERE id = %s", odd_id))
    d = datasets.get(space, odd_id)
    with contextlib.redirect_stdout(log):
        versions.add(space, d.id, orders(doubt=False).assign(k=1), "agent", from_original=True)
    broken = value_validators._RULES
    value_validators._RULES = tuple((c, r, (lambda *a: 1 / 0) if c == "units" else f) for c, r, f in broken)
    said = ask(odd, "odd.csv", "total units")["cleaning"]
    value_validators._RULES = broken
    check("the check is named, and the data is called not fully checked", said and said[0]["failed"] == ["units"] and "1 check could not run: units" in said[0]["text"] and said[0]["strong"], said)
    look = notice._look

    def crash(*a):
        raise OSError("gone")
    notice._look = crash
    third, _ = upload(asha, "third.csv", orders(doubt=False).assign(z=2))
    said = ask(third, "third.csv", "total units")
    notice._look = look
    check("a state that cannot be read is said, and the answer is given", said["success"] and notice.NOT_LOOKED in said["cleaning"][0]["text"] and said["cleaning"][0]["strong"], said.get("cleaning"))
    check("... and is not kept", ask(third, "third.csv", "total units")["cleaning"] == [])

    print("\n== whose it is ==")
    theirs = one("SELECT count(*) FROM cleaning_states WHERE workspace_id = %s", str(space))
    check("another person gets nothing of it", ask(url, "orders.csv", "total amount", ben)["success"] is False and theirs > 0)
    team = signed.team("Sales", asha="owner", ben="viewer")
    shared = one("INSERT INTO datasets (workspace_id, name, file_sha256, bytes, source, created_by) SELECT %s, name, file_sha256, bytes, 'upload', created_by FROM datasets WHERE id = %s RETURNING id", team, odd_id)
    wrote = []
    for engine, (name, role) in enumerate((("ben", "viewer"), ("asha", "owner")), 1):
        try:
            with database.transaction(signed.space(team, name, role)) as c:
                c.execute("INSERT INTO cleaning_states (workspace_id, dataset_id, engine, state) VALUES (%s, %s, %s, '{}')", (team, shared, engine))
            wrote.append(name)
        except psycopg.errors.InsufficientPrivilege:
            pass
    check("a viewer cannot write one, past the app either", wrote == ["asha"], wrote)
    root.execute("INSERT INTO cleaning_states (workspace_id, dataset_id, engine, state) VALUES (%s, %s, 99, '{}')", (str(space), odd_id))       # of the file as it came
    with contextlib.redirect_stdout(log):
        send(asha, "DELETE", f"/datasets/{odd_id}")
    check("it goes with the dataset, also when it names no version", one("SELECT count(*) FROM cleaning_states WHERE dataset_id = %s", odd_id) == 0 and one("SELECT count(*) FROM datasets WHERE id = %s", odd_id) == 0)
    words = {o for o in notice.OPEN}
    check("every rule that can wait has words of its own", {"date_reading", "date_order", "placeholder_number", "total_label", "exact_copies", "same_key", "sheet", "structure", "decimal_sign", "currencies", "percent_or_number",
                                                           *(c for c, r, _ in value_validators._RULES)} <= words and cleaning is not None and cache_layer is not None)
    print()
    if FAIL:
        print(f"FAILED: {FAIL}")
        print(log.getvalue()[-3000:])
        raise SystemExit(1)
    print("all checks passed")


if __name__ == "__main__":
    main()
