"""
test_briefs.py - the weekly brief: facts, text, approval and history (step W2 of docs/design/phase-2.md, section 6.1).

  * the draft: for the last finished week only, from the same figures as the metric page; none from half a week, and made when the data came
  * made once, by two workers at the same moment too; a crash in between changes nothing
  * approval counts for the text, the facts and the data that were shown; two people at once; nobody by a job, a viewer or after 14 days
  * what is approved stays: a correction is a new revision; the database refuses every other change
  * a file takes every brief with its figures; a deleted account leaves no trace in the text

Run from the "AST 2.0" folder:   python -m tests.briefs.test_briefs
"""
import contextlib
import io
import os
import re
import threading
import uuid
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from tests.support import checks, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}
UTC = timezone.utc


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:900]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def words_first():
    from briefs import text
    yes = ["12", "x²", "½ of it", "٣ people", "Two regions", "it doubled", "a dozen", "five percent", "twenty-one", "3rd", "IN ONE WEEK", "half"]
    no = ["The North team was on holiday", "someone", "often", "tension", "Everything is fine", "weight"]
    check("a figure is seen in digits of any script and in words, and not inside other words", all(map(text.has_figure, yes)) and not any(map(text.has_figure, no)), ([t for t in yes if not text.has_figure(t)], [t for t in no if text.has_figure(t)]))
    facts = {"figures": [{"sentence": "Net fell by 5%.", "againstTarget": "", "where": None, "expected": None}], "note": "n"}
    old = [{"text": "Net fell by 5%."}, {"text": "Typed 7", "by": 1, "typed": True}]
    new = text.changed(old, facts, ["Net fell by 5%.", "Typed 7", " Net  fell by 6%. ", "All fine\x07 here", "", "Net fell by 5%. "], 2)
    check("a line of the code stays the code's; every other one is marked with its person, and as typed when it holds a figure",
          new == [{"text": "Net fell by 5%."}, old[1], {"text": "Net fell by 6%.", "by": 2, "typed": True}, {"text": "All fine here", "by": 2, "typed": False}, {"text": "Net fell by 5%."}], new)

    def no_(lines):
        try:
            text.changed(old, facts, lines, 1)
        except text.Refused as e:
            return str(e)
    check("nothing, too long and too many are refused in words", all((no_([" "]), no_(["x" * 1001]), no_([f"line {i}" for i in range(81)]))))


def main():
    words_first()
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    from jobs import brief_job, clock, worker
    from llm import llm_provider
    from storage import brief_rows, job_queue, schedules
    asked = []
    llm_provider._call_groq, llm_provider.fallback_configured = (lambda *a, **k: asked.append(1)), lambda: False
    asha = signed.client(api)
    root = signed.database().connect("ast_owner", autocommit=True)
    one = lambda sql, *a: root.execute(sql, a).fetchone()

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def quiet(fn):
        with contextlib.redirect_stdout(io.StringIO()):
            return fn()
    week = brief_rows.week_of(datetime.now(UTC), "Asia/Kolkata")          # the last one that is over
    sunday = week + timedelta(days=6)
    check("the week of a moment: until Sunday night the one before, in the time zone of the workspace", [str(brief_rows.week_of(datetime(2026, 12, d, h, tzinfo=UTC), z)) for d, h, z in ((21, 3, "Asia/Kolkata"), (20, 18, "Asia/Kolkata"), (20, 19, "Asia/Kolkata"), (20, 19, "UTC"), (27, 12, "UTC"))]
          == ["2026-12-14", "2026-12-07", "2026-12-14", "2026-12-07", "2026-12-14"])

    def table(last, *weeks, extra=0):
        """Weekly totals, the last one for the week of `last`; two regions, the North with 6 of 10 parts except in the last week."""
        rows = []
        for i, w in enumerate(weeks):
            start = last - timedelta(weeks=len(weeks) - 1 - i)
            north = w - 160 if i == len(weeks) - 1 - extra else w * .6
            rows += [((start + timedelta(days=d)).isoformat(), r, v / 2) for r, v in (("North", north), ("South", w - north)) for d in (0, 3)]
        return pd.DataFrame(rows, columns=["day", "region", "amount"])

    def upload(who, name, df):
        url = send(who, "POST", "/upload", data=df.to_csv(index=False).encode(), headers={"x-filename": name})["url"]
        send(who, "POST", "/profile", {"fileUrl": url, "filename": name})
        return next(d["id"] for d in send(who, "GET", "/datasets")["datasets"] if d["name"] == name)
    team = signed.team("Sales", asha="owner", ben="editor", cleo="viewer", dan="editor", eve="owner")
    boss, ben, cleo, dan, eve = (asha.another(n).within(team) for n in ("asha", "ben", "cleo", "dan", "eve"))
    # The whole of this file is without AI: a brief must be complete by itself. With it: tests/agents/test_writer.py
    send(boss, "POST", "/privacy", {"level": "no_ai", "backup": "not_high", "highRisk": "allow", "viewersDownload": False})
    space = lambda who, role: signed.space(team, who, role)
    get = lambda who=ben: send(who, "GET", "/briefs")
    read = lambda i, who=ben: send(who, "GET", f"/briefs/{i}")
    newest = lambda: read(get()["briefs"][0]["id"])["brief"]

    print("\n== what it needs ==")
    check("without a watched figure there is nothing to write about", "Watch a figure" in send(ben, "POST", "/briefs", {})["error"])
    first = upload(ben, "one.csv", table(week - timedelta(weeks=1), 400, 400, 410, 400))
    feed = send(ben, "POST", "/feeds", {"name": "Orders", "datasetId": first, "dateColumn": "day", "completeTo": (sunday - timedelta(days=1)).isoformat()})["feed"]["id"]
    metric = send(ben, "POST", "/metrics", {"feedId": feed, "name": "Net revenue", "definition": {"calculation": {"agg": "sum", "column": "amount"}, "unit": "₹", "splits": ["region"]}})["metric"]["id"]
    kpi = send(ben, "POST", "/kpis", {"metricId": metric, "period": "week", "target": 320, "rules": [{"kind": "limit", "settings": {"below": 300}}]})["kpi"]["id"]
    quiet(checks.do)
    early = get()
    check("a week that is not whole: the page says what is missing, and no draft is made of it", early["week"]["missing"] == [{"feed": "Orders", "completeTo": (sunday - timedelta(days=1)).isoformat()}] and "not complete yet: Orders" in send(ben, "POST", "/briefs", {})["error"], early)
    check("... also not without that table, when it is the only one", "No watched figure" in send(ben, "POST", "/briefs", {"without": True})["error"])
    check("an editor cannot switch it on, an owner can", "Only an owner" in send(ben, "POST", "/briefs/schedule", {})["error"] and send(boss, "POST", "/briefs/schedule", {"weekday": 1, "time": "08:00"})["schedule"]["enabled"] is True)
    due = datetime.combine(week + timedelta(days=7), datetime.min.time(), UTC) + timedelta(hours=2, minutes=30)
    root.execute("UPDATE schedules SET next_due = %s", (due,))
    root.execute("ALTER TABLE schedules DISABLE TRIGGER schedules_set")
    quiet(lambda: clock.look(due + timedelta(minutes=1))), quiet(checks.do)
    check("on Monday morning, with half a week of data: no draft", get()["briefs"] == [] and one("SELECT status FROM jobs WHERE kind = 'make_brief'")[0] == "done")

    print("\n== the draft ==")
    second = upload(ben, "two.csv", table(week + timedelta(weeks=1), 400, 400, 410, 400, 290, 9999, extra=1))
    send(ben, "POST", f"/feeds/{feed}/files", {"datasetId": second, "completeTo": sunday.isoformat()})
    quiet(checks.do)
    rows = get()
    check("... and the database adds no second one unless it is asked for", brief_rows.add(space("ben", "editor"), week, {}, [], [], [], False) is None and one("SELECT count(*) FROM briefs")[0] == 1)
    check("when the data is there, the draft is made by itself, once", [(b["week"], b["revision"], b["state"]) for b in rows["briefs"]] == [(week.isoformat(), 1, "draft")] and rows["making"] is False, rows)
    b = newest()
    f = b["facts"]["figures"][0]
    page = send(cleo, "GET", f"/metrics/{metric}?period=week")
    at = {v["start"]: v["value"] for v in page["series"]["values"]}
    check("its figures are those of the metric page, for that week and the one before", (f["value"], f["before"]) == (at[week.isoformat()], at[(week - timedelta(weeks=1)).isoformat()]) == (290, 400), (f, at))
    text = "\n".join(line["text"] for line in b["lines"])
    check("the text: change, target and where", all(x in text for x in ("Net revenue fell by 27.5%", "from ₹400", "to ₹290", "₹30 below the target of ₹320", "By region, the largest part is North: −₹110 of −₹110.", "not what caused it")), text)
    check("nothing of the week that followed is in it", "9,999" not in str(b) and "9999" not in str(b))
    from briefs import facts
    earlier = facts.gather(space("ben", "editor"), week - timedelta(weeks=1)).facts
    check("... and a brief for an earlier week does not look at the finished one after it", (earlier["figures"][0]["value"], earlier["figures"][0]["before"]) == (400, 410) and "290" not in str(earlier), earlier)
    check("why there is no forecast is kept, and no sentence pretends one", "at least" in f["noForecast"] and f["expected"] is None and "may be about" not in text)
    check("no word of cause", not re.search(r"\b(because|due to|caused by|thanks to|driven)\b", text, re.I), text)
    check("no AI was asked", asked == [])
    check("a second look of the clock and a second check make no other one", (quiet(lambda: clock.look(due + timedelta(minutes=5))), quiet(checks.do), len(get()["briefs"]))[-1] == 1)

    print("\n== who sees it ==")
    v = get(cleo)
    check("a viewer does not see a draft, in the list, by its address or in what is missing", v["briefs"] == [] and read(b["id"], cleo)["success"] is False and v["week"]["missing"] == [], v)
    tries = [send(cleo, "POST", f"/briefs/{b['id']}/decide", {"seen": b["seen"], "approve": True}), send(cleo, "PATCH", f"/briefs/{b['id']}", {"seen": b["seen"], "lines": ["x"]}), send(cleo, "POST", "/briefs", {}), send(cleo, "POST", f"/briefs/{b['id']}/again", {})]
    check("a viewer's own request changes nothing", not any(t.get("success") for t in tries) and read(b["id"])["brief"] == b, tries)
    check("... and in the database neither, whatever the app believes", brief_rows.decide(space("cleo", "editor"), b["id"], b["seen"], True) == "not allowed" and brief_rows.add(space("cleo", "editor"), week, {}, [], [], [], True) is None and brief_rows.write(space("cleo", "editor"), b["id"], b["seen"], []) is False)
    own = signed.space(signed.team("Other", asha="owner"), "asha", "owner")
    check("somebody of another workspace: as if it was not there", brief_rows.get(own, b["id"]) is None and brief_rows.decide(own, b["id"], b["seen"], True) == "none")

    print("\n== changed text ==")
    lines = [line["text"] for line in b["lines"]]
    said = send(ben, "PATCH", f"/briefs/{b['id']}", {"seen": b["seen"], "lines": [lines[0], "The North team was on holiday.", "We expect 350 next week."]})["brief"]
    marks = [(line["typedBy"], line["changedBy"]) for line in said["lines"]]
    check("a typed figure names who typed it, other words who wrote them", marks == [(None, None), (None, "ben@example.com"), ("ben@example.com", None)], said["lines"])
    late = send(dan, "POST", f"/briefs/{b['id']}/decide", {"seen": b["seen"], "approve": True})
    check("changed after viewing: approval is refused, in words", "changed the text" in late["error"] and newest()["state"] == "draft", late)
    check("... and so is a second change to the old text", "changed the text" in send(dan, "PATCH", f"/briefs/{b['id']}", {"seen": b["seen"], "lines": ["mine"]})["error"] and newest()["seen"] == said["seen"])

    print("\n== changed data ==")
    from storage import versions
    versions.add(space("ben", "editor"), uuid.UUID(second), table(week, 400, 400, 410, 400, 300).assign(day=lambda d: pd.to_datetime(d["day"])), "scale")
    old = newest()
    refused = send(dan, "POST", f"/briefs/{b['id']}/decide", {"seen": said["seen"], "approve": True})
    check("the data changed: not approved, and the page knew", old["current"] is False and "data changed" in refused["error"], (old["current"], refused))
    quiet(checks.do)
    b2 = newest()
    check("... a new draft is made with the new figure, and the old one says replaced", (b2["revision"], b2["state"], b2["facts"]["figures"][0]["value"], b2["current"]) == (2, "draft", 300, True) and read(b["id"])["brief"]["state"] == "replaced", b2)
    check("the replaced draft was never approved, so no viewer sees it", read(b["id"], cleo)["success"] is False)
    send(ben, "PATCH", f"/kpis/{kpi}", {"target": 310, "rules": []}), quiet(checks.do)
    check("a new target counts as a change too", newest()["current"] is False and "data changed" in send(dan, "POST", f"/briefs/{b2['id']}/decide", {"seen": b2["seen"], "approve": True})["error"])
    quiet(checks.do)
    b3 = newest()
    check("... and is in the next draft", b3["facts"]["figures"][0]["target"] == 310 and b3["revision"] == 3)

    print("\n== approved ==")
    results, meet = [], threading.Barrier(2)

    def approve(who):
        meet.wait()
        results.append((who, brief_rows.decide(space(who, "editor"), b3["id"], b3["seen"], True)))
    threads = [threading.Thread(target=approve, args=(w,)) for w in ("ben", "dan")]
    [t.start() for t in threads], [t.join() for t in threads]
    check("two people at the same moment: one approval", sorted(r[1] for r in results) == ["decided", "done"], results)
    winner = next(w for w, how in results if how == "done")
    seen = read(b3["id"], cleo)["brief"]
    check("now the viewer sees it, with who approved it", seen["state"] == "approved" and seen["decidedBy"] == f"{winner}@example.com" and seen["seen"] == b3["seen"] and [x["id"] for x in get(cleo)["briefs"]] == [b3["id"]], seen)

    def refuses(sql, *a):
        try:
            root.execute(sql, a)
            return False
        except Exception as e:  # noqa: BLE001
            return "fixed" in str(e)
    check("the database refuses another text, other facts and going back to a draft, also for its owner", all((refuses("UPDATE briefs SET lines = '[]' WHERE id = %s", b3["id"]), refuses("UPDATE briefs SET facts = '{}' WHERE id = %s", b3["id"]),
          refuses("UPDATE briefs SET state = 'draft', decided_at = NULL, decided_by = NULL WHERE id = %s", b3["id"]), refuses("UPDATE briefs SET decided_at = now() WHERE id = %s", b3["id"]), refuses("UPDATE briefs SET state = 'rejected' WHERE id = %s", b3["id"]))))
    from psycopg import errors
    from storage import database

    def app(sql, *a):
        try:
            with database.transaction(space("ben", "editor")) as conn:
                conn.execute(sql, a)
            return "done"
        except errors.InsufficientPrivilege:
            return "no right"
    check("the app has no right to add one, to approve one or to delete one by itself", [app("UPDATE briefs SET state = 'approved'"), app("INSERT INTO briefs (workspace_id) VALUES (%s)", team), app("DELETE FROM briefs"), app("UPDATE briefs SET sha256 = 'x'"), app("INSERT INTO brief_sources (brief_id) VALUES (%s)", b3["id"])] == ["no right"] * 5)
    versions.add(space("ben", "editor"), uuid.UUID(second), table(week, 400, 400, 410, 400, 200).assign(day=lambda d: pd.to_datetime(d["day"])), "scale")
    quiet(checks.do)
    check("newer data does not touch what was approved", read(b3["id"], cleo)["brief"] == seen)
    send(ben, "POST", f"/briefs/{b3['id']}/again", {}), quiet(checks.do)
    b4 = newest()
    check("a correction is a new draft; until it is approved, the approved one counts", b4["revision"] == 4 and b4["state"] == "draft" and read(b3["id"], cleo)["brief"]["state"] == "approved" and len(get(cleo)["briefs"]) == 1)
    done = send(dan, "POST", f"/briefs/{b4['id']}/decide", {"seen": b4["seen"], "approve": True})
    was = read(b3["id"], cleo)["brief"]
    check("... then the old one says replaced, with its text as it was", done["success"] and was["state"] == "replaced" and {**was, "state": "approved"} == seen and read(b4["id"], cleo)["brief"]["state"] == "approved", done)
    check("rejected: kept for those who may change, never shown to viewers", (send(ben, "POST", f"/briefs/{b4['id']}/again", {}), quiet(checks.do), send(ben, "POST", f"/briefs/{newest()['id']}/decide", {"seen": newest()["seen"], "approve": False})["brief"]["state"])[-1] == "rejected" and len(get(cleo)["briefs"]) == 2)

    print("\n== nobody approves ==")
    check("no job and no module but the route approves", [f for f in _files() if re.search(r"brief_rows\.decide\(|ast_decide_brief\(|import decide", _text(f)) and not f.endswith((".sql",))] == ["bi_routes.py", os.path.join("storage", "brief_rows.py")])
    send(ben, "POST", f"/briefs/{b4['id']}/again", {}), quiet(checks.do)
    b6 = newest()
    root.execute("ALTER TABLE briefs DISABLE TRIGGER briefs_guarded")
    root.execute("UPDATE briefs SET created_at = now() - interval '14 days 1 minute' WHERE id = %s", (b6["id"],))
    root.execute("ALTER TABLE briefs ENABLE TRIGGER briefs_guarded")
    check("after 14 days it is too late, also before the clock looked", "older than 14 days" in send(ben, "POST", f"/briefs/{b6['id']}/decide", {"seen": b6["seen"], "approve": True})["error"] and newest()["state"] == "expired")
    root.execute("ALTER TABLE briefs DISABLE TRIGGER briefs_guarded")
    root.execute("UPDATE briefs SET state = 'draft' WHERE id = %s", (b6["id"],))
    root.execute("ALTER TABLE briefs ENABLE TRIGGER briefs_guarded")
    quiet(clock.look)
    root.execute("UPDATE schedules SET next_due = NULL")
    check("the clock ends it by itself, and nothing else", newest()["state"] == "expired" and read(b4["id"])["brief"]["state"] == "approved")

    print("\n== two workers, a crash ==")
    root.execute("DELETE FROM briefs")
    job = lambda **s: job_queue.start(space("asha", "owner"), job_queue.BRIEF, settings={"week": brief_job.number(week), **s})
    job(), job(again=False)
    workers = [worker.Worker(), worker.Worker()]
    threads = [threading.Thread(target=w.one, args=(job_queue.CHECKS,)) for w in workers]
    quiet(lambda: ([t.start() for t in threads], [t.join() for t in threads]))
    check("two workers at the same moment make one draft", [b["revision"] for b in get()["briefs"]] == [1], get()["briefs"])
    root.execute("DELETE FROM briefs")
    job()
    real, brief_rows.add = brief_rows.add, lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()) if False else (real(*a, **k), (_ for _ in ()).throw(RuntimeError("stopped")))[0]
    quiet(checks.do)
    brief_rows.add = real
    job(), quiet(checks.do)
    check("a crash after it was written: the next try finds it, and makes no second one", [b["revision"] for b in get()["briefs"]] == [1], get()["briefs"])

    print("\n== a table that is late ==")
    other = upload(ben, "stock.csv", table(week - timedelta(weeks=2), 50, 60))
    f2 = send(ben, "POST", "/feeds", {"name": "Stock", "datasetId": other, "dateColumn": "day", "completeTo": (sunday - timedelta(days=14)).isoformat()})["feed"]["id"]
    m2 = send(ben, "POST", "/metrics", {"feedId": f2, "name": "Stock value", "definition": {"calculation": {"agg": "sum", "column": "amount"}}})["metric"]["id"]
    send(ben, "POST", "/kpis", {"metricId": m2, "period": "month", "target": 5, "rules": []}), quiet(checks.do)
    root.execute("DELETE FROM briefs")
    check("one late table keeps the draft from being made by itself", "Stock" in send(ben, "POST", "/briefs", {})["error"])
    send(ben, "POST", "/briefs", {"without": True}), quiet(checks.do)
    b = newest()
    check("without it, because a person asked: the brief says what is left out", [f["name"] for f in b["facts"]["figures"]] == ["Net revenue"] and b["facts"]["leftOut"][0]["feed"] == "Stock", b["facts"])

    print("\n== deleted ==")
    send(ben, "PATCH", f"/briefs/{b['id']}", {"seen": b["seen"], "lines": ["Ben wrote 5."]})
    b = newest()
    send(dan, "POST", f"/briefs/{b['id']}/decide", {"seen": b["seen"], "approve": True})
    goes = send(boss, "GET", f"/datasets/{second}/deletion")
    check("the confirmation of a file counts the briefs with its figures", any("1 weekly brief with figures of it" in g for g in goes["goes"]), goes)
    check("an editor does not delete a file whose brief a colleague approved", "Only an owner" in send(ben, "DELETE", f"/datasets/{second}")["error"] and newest()["state"] == "approved")
    check("only an owner deletes a brief", send(ben, "DELETE", f"/briefs/{b['id']}")["success"] is False and "Reload" not in send(boss, "GET", f"/briefs/{b['id']}/deletion").get("error", ""))
    send(boss, "DELETE", f"/metrics/{metric}")
    kept = read(b["id"], cleo)["brief"]
    check("a deleted metric: the approved brief stays, with the name as it was", kept["state"] == "approved" and kept["facts"]["figures"][0]["name"] == "Net revenue")
    ben_id = str(signed.user_id("ben").person)
    root.execute("DELETE FROM users WHERE id = %s", (ben_id,))
    row = one("SELECT row_to_json(b)::text || (SELECT string_agg(row_to_json(w)::text, '') FROM brief_writers w) FROM briefs b WHERE id = %s", b["id"])[0]
    now = read(b["id"], cleo)["brief"]
    check("a deleted account leaves the brief as it was, without a trace of the person", ben_id not in row and "ben@" not in str(now) and now["lines"][0]["text"] == "Ben wrote 5." and now["lines"][0]["typedBy"] and now["seen"] == b["seen"], now["lines"])
    check("the file is deleted: so is the brief", send(boss, "DELETE", f"/datasets/{second}")["success"] and get(cleo)["briefs"] == [] and one("SELECT count(*) FROM briefs")[0] == 0)
    log = signed.audit_text()
    check("the log says what was done, without a figure or a name of a metric", all(f'"{e}"' in log for e in ("brief_made", "brief_changed", "brief_decided", "brief_schedule")) and "Net revenue" not in log and "₹" not in log, [e for e in ("brief_made", "brief_changed", "brief_decided", "brief_schedule", "Net revenue", "₹") if e in log])
    check("no AI was asked in all of this", asked == [])
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


def _files():
    out = []
    for folder, dirs, names in os.walk("."):
        dirs[:] = [d for d in dirs if d not in ("tests", "astfs", "data", "__pycache__", "eval_data")]
        out += [os.path.normpath(os.path.join(folder, n)) for n in names if n.endswith((".py", ".sql"))]
    return sorted(out)


def _text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


if __name__ == "__main__":
    main()
