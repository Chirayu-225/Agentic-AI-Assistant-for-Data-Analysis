"""
test_outside_and_metrics.py - where the access for AI programs outside of the app meets regular tables, metrics, briefs, dashboards and memory.

  * nothing of the second group is given: no explanation, investigation, name of a metric, remembered word or figure that used one, also not by its id
  * newer data of a regular table is about people when a file before it was: without the column, after a deletion, when it is held, when a column is
    marked later, and when nobody was there (the daily sheet)
  * of the files about people of a regular table only one gives figures (test_outside_together.py tries the ways around that)
  * deleting a file, an account, a pause, the privacy levels and the limits cover both

Run from the "AST 2.0" folder:   python -m tests.api.test_outside_and_metrics
"""
import contextlib
import io
import json
from datetime import UTC, datetime, timedelta

import pandas as pd

from tests.support import checks, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    log = io.StringIO()
    with contextlib.redirect_stdout(log):
        import api
    from fastapi.testclient import TestClient
    from llm import llm_provider
    from outside import calculate
    from storage import brief_rows, schedules
    asked, replies = [], []
    llm_provider._call_groq, llm_provider.fallback_configured = (lambda prompt, *a, **k: (asked.append(prompt), replies.pop(0) if replies else "")[1]), lambda: False
    db = signed.database()
    root = db.connect("ast_owner", autocommit=True)
    rows = lambda sql, *a: root.execute(sql, a).fetchall()
    plain = TestClient(api.app)
    asha, ben = signed.client(api, "asha"), signed.client(api, "ben")

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        llm_provider.cached_llm_call.clear()
        with contextlib.redirect_stdout(log):
            r = who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {}))
        return r.json()

    def work():
        with contextlib.redirect_stdout(log):
            return checks.do()

    def upload(who, name, table):
        url = send(who, "POST", "/upload", data=table.to_csv(index=False).encode(), headers={"x-filename": name})["url"]
        send(who, "POST", "/profile", {"fileUrl": url, "filename": name})
        return next(d["id"] for d in send(who, "GET", "/datasets")["datasets"] if d["name"] == name), {"fileUrl": url, "filename": name}

    def tool(path, **body):
        signed.reset_limits()
        with contextlib.redirect_stdout(log):
            return plain.post("/outside/" + path, content=json.dumps(body), headers={"authorization": f"Bearer {token}", "content-type": "application/json"})
    for who in (asha, ben):
        send(who, "POST", "/privacy", {"level": "standard", "backup": "not_high", "highRisk": "allow", "viewersDownload": False})
        send(who, "POST", "/privacy/outside", {"outside": "figures_and_text"})
    token = send(asha, "POST", "/outside-tokens", {"name": "Desk Helper", "rights": ["read", "compute", "documents"], "days": 7})["token"]

    week = brief_rows.week_of(datetime.now(UTC), "Asia/Kolkata")
    sunday = week + timedelta(days=6)

    def orders(last=400):
        return pd.DataFrame([((week - timedelta(weeks=9 - i) + timedelta(days=d)).isoformat(), r, round((last if i == 9 else 400) / 28 + len(r), 1)) for i in range(10) for d in range(7) for r in ("North", "South")], columns=["day", "region", "amount"])
    regular = lambda who, name, dataset: send(who, "POST", "/feeds", {"name": name, "datasetId": dataset, "dateColumn": "day", "completeTo": sunday.isoformat()})["feed"]["id"]
    newer = lambda who, feed, dataset, **more: send(who, "POST", f"/feeds/{feed}/files", {"datasetId": dataset, "completeTo": sunday.isoformat(), **more})
    total = {"select": [{"agg": "sum", "column": "amount", "as": "total"}]}
    calc = lambda dataset, **plan: tool("calculate", dataset_id=dataset, plan={**total, **plan}).json()

    print("== nothing of metrics, briefs, dashboards, investigations and memory ==")
    first, file = upload(asha, "orders.csv", orders())
    feed = regular(asha, "MARKTABLE", first)
    metric = send(asha, "POST", "/metrics", {"feedId": feed, "name": "MARKMETRIC", "description": "MARKABOUT", "definition": {"calculation": {"agg": "sum", "column": "amount"}, "splits": ["region"]}})["metric"]["id"]
    send(asha, "POST", "/kpis", {"metricId": metric, "period": "week", "target": 7.5, "rules": [{"kind": "limit", "settings": {"above": 1}}]})
    work()
    explained = send(asha, "POST", f"/metrics/{metric}/explain", {})["saved"]
    job = send(asha, "POST", "/metrics/investigate", {"question": "Why did MARKMETRIC change last week?"})
    with contextlib.redirect_stdout(log):
        while checks.do.worker.one("long"):
            pass
    inquiry = [str(i) for (i,) in rows("SELECT id FROM results WHERE kind = 'investigation'")]
    check("(an explanation and an investigation are saved)", explained and len(inquiry) == 1, (explained, job, inquiry))
    send(asha, "POST", "/memory", {"kind": "word", "text": "MARKWORD", "metricId": metric})
    send(asha, "POST", "/memory", {"kind": "note", "text": "MARKNOTE about the total amount"})
    plan = json.dumps({"select": [{"metric": "MARKMETRIC"}]})
    answers = []
    for question, reply in (("what was MARKMETRIC in all?", plan), ("what was the MARKWORD in all?", plan)):
        replies[:] = [reply] * 3
        out = send(asha, "POST", "/analyze", {**file, "query": question})
        answers.append((out.get("resultData"), out.get("metric"), out.get("remembered")))
    check("(answers with a saved metric and with a remembered word)", all(a[0] and a[1] for a in answers) and answers[1][2], answers)
    send(asha, "POST", "/memory", {"kind": "rule", "feedId": feed, "rule": {"column": "region", "op": "=", "value": "South"}})
    replies[:] = ["{}"] * 3
    ruled = send(asha, "POST", "/analyze", {**file, "query": "what is the sum of amount?"})
    check("(an answer with a rule, without any metric)", isinstance(ruled.get("resultData"), float) and ruled["remembered"]["rules"], ruled)
    send(asha, "POST", "/analyze", {**file, "query": "what is the average amount?", "withoutRules": True})
    given = tool("calculate", dataset_id=first, plan=total).json()
    check("(a calculation for an outside program)", given.get("success"), given)
    board = send(asha, "POST", "/dashboards", {"name": "MARKBOARD"})
    board = board.get("dashboard", board)["id"]
    mine = given["page"].split("/")[-1]
    check("a calculation of an outside program can be pinned by a person", send(asha, "POST", f"/dashboards/{board}/pin", {"what": "result", "id": mine})["success"])
    send(asha, "POST", "/briefs", {})
    work()
    check("(a brief is there)", len(rows("SELECT 1 FROM briefs")) >= 1)

    kinds = lambda: {k: tool("list-answers", kind=k) for k in ("all", "questions", "auto_analyze", "joins", "documents", "outside")}
    lists = {k: r.json() for k, r in kinds().items()}
    everything = rows("SELECT id::text, 'answer' FROM history UNION ALL SELECT id::text, 'result' FROM results")
    opened = {i: tool("get-answer", type=kind, id=i).json() for i, kind in everything}
    wrong_way = [tool("get-answer", type="answer", id=i).json() for i in [explained, *inquiry]]
    marks = ("MARKTABLE", "MARKMETRIC", "MARKABOUT", "MARKWORD", "MARKNOTE", "MARKBOARD", metric, feed, explained, *inquiry)
    described = [tool("list-data").json(), tool("list-data", search="MARK").json(), tool("describe-dataset", dataset_id=first).json()]
    text = json.dumps([lists, described, [o for i, o in opened.items() if i not in (explained, *inquiry)], wrong_way])
    check("no name, id, note or word of them is in any result", not [m for m in marks if m in text], [m for m in marks if m in text])
    never = {tool("get-answer", type="result", id="7a8f1f0e-1111-4222-8333-444455556666").json()["error"]}
    check("an explanation and an investigation are answered like an id that never was", {opened[i]["error"] for i in (explained, *inquiry)} == never and all(not o["success"] for o in wrong_way))
    counted = rows("SELECT (SELECT count(*) FROM history) + (SELECT count(*) FROM results WHERE kind NOT IN ('explanation', 'investigation'))")[0][0]
    check("the number of answers does not count them", lists["all"]["total"] == counted == len(lists["all"]["answers"]), (lists["all"]["total"], counted))
    check("the tab of metrics cannot be asked for", tool("list-answers", kind="metrics").status_code == 422)
    typed = [o for o in opened.values() if o["success"] and o["kind"] not in ("calculation for an AI program", "Auto-Analyze report")]
    check("in this workspace no typed question and no answer to one is given: each can hold such a name", len(typed) >= 4 and not any({"title", "value", "rows", "answer"} & set(o) for o in typed)
          and not any("title" in a for a in lists["questions"]["answers"]) and any("value" in o for o in opened.values()), typed)
    routes = [(m, r.path) for r in api.app.routes if getattr(r, "endpoint", None) and r.endpoint.__module__ == "bi_routes" for m in r.methods]
    with contextlib.redirect_stdout(log):
        let_in = [(m, p) for m, p in routes if plain.request(m, p.replace("{", "").replace("}", ""), headers={**H, "authorization": f"Bearer {token}"}, json={}).status_code not in (401, 403)]
    check(f"the token opens none of the {len(routes)} addresses of those pages", len(routes) > 40 and not let_in, let_in)

    print("\n== newer data of a regular table with people ==")
    base = [(f"Person {i}", "East" if i % 2 else "West", 1000.0 + i * i) for i in range(24)]

    def staff(people, name=True, **more):
        t = pd.DataFrame([(sunday - timedelta(days=i % 60), n, team, pay) for i, (n, team, pay) in enumerate(people)], columns=["day", "customer_name", "team", "amount"]).assign(**more)
        return t if name else t.drop(columns="customer_name")
    alone = [{"group_by": ["day"], "select": [{"column": "day"}, *total["select"]]}, {"filters": [{"column": "amount", "op": "=", "value": 1000.0}]}, {"select": [{"agg": "max", "column": "amount", "as": "m"}]}]
    closed = lambda d: [calc(d, **p)["success"] for p in alone] == [False] * 3
    guarded = lambda d: tool("describe-dataset", dataset_id=d).json().get("small_groups_are_shown_together")
    lone, _ = upload(asha, "lone.csv", staff(base, name=False, z=1))
    check("(the same table by itself shows nothing about people, so single rows can be calculated)", guarded(lone) is False and calc(lone, **alone[1])["success"])
    one, _ = upload(asha, "staff 1.csv", staff(base))
    people = regular(asha, "Staff", one)
    check("(the first file is about people)", guarded(one) and closed(one))
    two, _ = upload(asha, "staff 2.csv", staff(base, name=False))
    state = newer(asha, people, two)
    check("without the column with the names: still about people", state["state"] == "current" and guarded(two) is True, (state, guarded(two)))
    check("the file that was asked first gives its sum, and is the only one", closed(one) and calc(one)["success"] and calc(two) == {"success": False, "error": calculate.ONE_FILE} and calc(one)["success"])
    three, _ = upload(asha, "staff 3.csv", staff([*base, ("New Person", "East", 77777.0)], name=False))
    newer(asha, people, three)
    check("one person more than last week: nothing, so the new salary cannot be worked out", calc(three)["error"] == calc(three, group_by=["team"])["error"] == calc(three, select=[{"agg": "count", "as": "n"}])["error"] == calculate.ONE_FILE)
    said = tool("describe-dataset", dataset_id=three).json()
    check("... not even the number of rows", said["rows"] is None and all(c["blanks"] is c["different_values"] is None for c in said["columns"]) and {d["id"]: d["rows"] for d in tool("list-data").json()["datasets"]}[three] is None, said)
    check("... the page of the app still answers", isinstance(send(asha, "POST", "/analyze", {"fileUrl": rows("SELECT 'local://' || left(file_sha256, 32) FROM datasets WHERE id = %s", three)[0][0], "filename": "staff 3.csv", "query": "what is the sum of amount?"}).get("resultData"), float))
    held, _ = upload(asha, "staff held.csv", staff(base[:20], name=False).rename(columns={"day": "date"}))
    check("in a file that is held it is the same", newer(asha, people, held)["state"] == "held" and guarded(held) is True)

    for d in (one, two, three):
        send(asha, "DELETE", f"/datasets/{d}")
    check("(the regular table waits for a file)", send(asha, "GET", f"/feeds/{people}")["feed"]["current"] is None)
    after, _ = upload(asha, "staff 5.csv", staff(base, name=False, y=2))
    newer(asha, people, after)
    check("after every file with names was deleted: newer data is still about people", guarded(after) and closed(after) and calc(after)["error"] == calculate.ONE_FILE)
    send(asha, "DELETE", f"/feeds/{people}")
    check("... also after the regular table was deleted", guarded(after) and closed(after) and calc(after)["error"] == calculate.ONE_FILE)
    check("the names of the columns are kept as hashes only", not rows("SELECT 1 FROM datasets WHERE known_private::text ~ 'customer' UNION ALL SELECT 1 FROM feeds WHERE known_private::text || marked_private::text ~ 'customer'"))

    print("\n== a column that a person marks ==")
    mark = lambda who, f, private, column="team": send(who, "POST", "/privacy/column", {**f, "column": column, "private": private})
    a, fa = upload(asha, "desk 1.csv", staff(base, name=False, x=1))
    desks = regular(asha, "Desks", a)
    b, fb = upload(asha, "desk 2.csv", staff(base, name=False, x=2))
    newer(asha, desks, b)
    by_team = {"group_by": ["team"], "select": [{"column": "team"}, *total["select"]]}
    marked = lambda d: {c["name"]: c["private"] for c in tool("describe-dataset", dataset_id=d).json()["columns"]}["team"]
    check("(before: it is not private)", marked(a) is marked(b) is False and guarded(a) is guarded(b) is False)
    mark(asha, fa, True)
    check("marked in the earlier file: private in the newer one at once", marked(a) is marked(b) is guarded(b) is True and calc(b, **by_team)["success"] is False)
    check("an owner's word for one file counts for that one", mark(asha, fb, False)["success"] and marked(b) is False and marked(a) is True)
    for d in (a, b):
        send(asha, "DELETE", f"/datasets/{d}")
    c, _ = upload(asha, "desk 3.csv", staff(base, name=False, x=3))
    newer(asha, desks, c)
    check("after the marked file was deleted, the mark is on the next one, also for the app's own AI", dict(rows("SELECT name, private FROM dataset_column_rules WHERE dataset_id = %s", c)) == {"team": True} and marked(c) is True)

    print("\n== nobody is there: the daily sheet ==")
    from ingestion import data_connectors
    from monitoring import sheet
    s1, _ = upload(asha, "sheet.csv", staff(base, w=1))
    daily = regular(asha, "Daily", s1)
    data = staff(base, name=False, w=1).to_csv(index=False).encode()
    real, data_connectors.fetch_drive = data_connectors.fetch_drive, lambda link: (data, "sheet from drive.csv")
    with contextlib.redirect_stdout(log):
        from storage import in_use, owner as acting
        space = asha.user_id
        with in_use.working(space), acting.acting_for(space):
            done = sheet.fetch(space, daily, "https://docs.google.com/spreadsheets/d/1SheetOfTheOwner0123456789/edit", "UTC")
    data_connectors.fetch_drive = real
    brought = rows("SELECT id::text FROM datasets WHERE name = 'sheet from drive.csv'")[0][0]
    check("what it brings is about people too", done.state in ("new", "held") and guarded(brought) and closed(brought), (done, guarded(brought)))

    print("\n== straight to the database ==")
    from storage import database
    import psycopg

    def as_ben(sql, *p):
        try:
            with database.transaction(ben.user_id) as conn:
                return conn.execute(sql, p).fetchone()
        except psycopg.Error as e:
            return type(e).__name__
    theirs, _ = upload(ben, "bens.csv", orders(300))
    bens = regular(ben, "Bens", theirs)
    was = rows("SELECT id, known_private, marked_private FROM feeds ORDER BY id"), rows("SELECT id, known_private FROM datasets ORDER BY id")
    tried = as_ben("SELECT ast_file_arrived(%s, %s, ARRAY['x'], ARRAY['x'])", daily, brought), as_ben("SELECT ast_file_arrived(%s, %s, ARRAY['x'], ARRAY['x'])", bens, brought)
    check("nobody changes what is known about the files of another workspace", tried == ((False,), (False,)) and was == (rows("SELECT id, known_private, marked_private FROM feeds ORDER BY id"), rows("SELECT id, known_private FROM datasets ORDER BY id")), tried)
    check("the app cannot take it away", {as_ben("UPDATE datasets SET known_private = '{}'"), as_ben("UPDATE feeds SET known_private = '{}'"), as_ben("SELECT ast_share_private(%s, '{}', '{}')", bens), as_ben("DELETE FROM outside_first"), as_ben("SELECT count(*) FROM outside_columns"), as_ben("SELECT count(*) FROM family_files"), as_ben("SELECT count(*) FROM dataset_sources")} == {"InsufficientPrivilege"})

    print("\n== levels, the switch, a pause and the limits ==")
    levels = {}
    for level in ("strict", "no_ai", "standard"):
        send(asha, "POST", "/privacy", {"level": level, "backup": "not_high", "highRisk": "allow", "viewersDownload": False})
        before = len(asked)
        levels[level] = (calc(first)["success"], tool("list-data").json()["success"], send(asha, "POST", f"/metrics/{metric}/explain", {})["success"], len(asked) - before)
    check("Strict and No AI hold for both: the app still explains with its own words, and the outside program gets no figure", levels["strict"][:3] == (False, True, True) and levels["no_ai"] == (False, False, True, 0) and levels["standard"][:3] == (True, True, True), levels)
    count = lambda: rows("SELECT coalesce(sum(calls), 0) FROM usage_daily WHERE user_id = %s", asha.user_id)[0][0]
    n = count(), len(asked)
    calc(first)
    check("a calculation for an outside program uses no AI call", (count(), len(asked)) == n)
    root.execute("UPDATE users SET daily_call_limit = 0 WHERE id = %s", (asha.user_id,))
    out = send(asha, "POST", f"/metrics/{metric}/explain", {})
    check("without calls left: no AI call for a metric, and figures for outside programs go on", out["success"] and len(asked) == n[1] and calc(first)["success"], out)
    root.execute("UPDATE users SET daily_call_limit = NULL WHERE id = %s", (asha.user_id,))
    schedules.put(asha.user_id, schedules.BRIEF, None, 1, datetime.now().time().replace(microsecond=0), "UTC", True)
    root.execute("UPDATE schedules SET next_due = now() - interval '1 minute'")
    root.execute("UPDATE users SET paused_at = now() WHERE id = %s", (asha.user_id,))
    check("a pause stops both: the token, and work that comes back by itself", tool("list-data").status_code == 401 and rows("SELECT ast_run_due(now())") == [(0,)])
    root.execute("UPDATE users SET paused_at = NULL WHERE id = %s", (asha.user_id,))
    check("... and both go on afterwards", tool("list-data").json()["success"] and rows("SELECT ast_run_due(now())") == [(1,)])

    print("\n== deleting ==")
    goes = send(asha, "GET", f"/results/{mine}/deletion")
    check("the confirmation for a calculation names its place on a dashboard", "tile" in str(goes) and "AI program" in str(goes), goes)
    goes = send(asha, "GET", f"/datasets/{first}/deletion")
    check("the confirmation for a file names both: calculations of an AI program, and explanations, alerts, briefs and tiles", all(w in str(goes) for w in ("that an AI program asked for", "explanation", "alert", "brief", "tile", "MARKTABLE")), goes)
    send(asha, "DELETE", f"/datasets/{first}")
    left = rows("SELECT kind FROM results r JOIN result_sources s ON s.result_id = r.id WHERE s.dataset_id = %s", first) + rows("SELECT 1 FROM dashboard_tiles") + rows("SELECT 1 FROM results WHERE kind IN ('explanation', 'investigation')") + rows("SELECT 1 FROM briefs")
    check("everything made from it is gone, on both sides", left == [], left)
    goes = send(asha, "GET", "/me/deletion")
    check("the confirmation for the account names the AI program and the regular tables", "AI program" in str(goes) and "regular table" in str(goes), goes)
    bens_token = send(ben, "POST", "/outside-tokens", {"name": "Of Ben", "rights": ["read"], "days": 7})
    check("the account is deleted", send(asha, "POST", "/me/delete", {"confirm": "DELETE"}) == {"success": True, "finished": True})
    here = {}
    for (table,) in rows("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'schema_migrations'"):
        body = "\n".join(str(r[0]) for r in rows(f"SELECT t::text FROM {table} t"))
        if asha.user_id in body or "MARK" in body:
            here[table] = body[:200]
    check("no table holds anything of it", not here, here)
    check("the token is no access any more, and Ben has everything", tool("list-data").status_code == 401 and bens_token["success"] and len(send(ben, "GET", "/feeds")["feeds"]) == 1 and send(ben, "GET", "/outside-tokens")["items"])
    root.close()
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
