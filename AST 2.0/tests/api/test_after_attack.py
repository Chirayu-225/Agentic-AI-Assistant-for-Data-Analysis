"""
test_after_attack.py - what an attack on the finished steps found, so that it stays closed (docs/build-report-phase-2.md).

  * a private column stays private in newer data, also when nobody is there; an owner's "not private" does not go on
  * a column that is marked after a metric was split by it is in no explanation, brief or answer from then on
  * a person's name is accepted neither as a metric nor in a note for every table, and the writer is told no names at all
  * a check goes on when the person whose upload began it loses the role
  * an editor does not delete a colleague's note, paragraph or daily sheet by deleting what it hangs on
  * the database refuses rows and briefs that mix two workspaces

Run from the "AST 2.0" folder:   python -m tests.api.test_after_attack
"""
import contextlib
import io
import json
from datetime import UTC, date, datetime, time, timedelta

import pandas as pd

from tests.support import checks, signed, signing

FAIL = []
H = {"x-service-secret": signing.SERVICE_SECRET}


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:700]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        import api
    import psycopg
    from agents import writer
    from llm import llm_provider
    from storage import brief_rows, database, feeds, job_queue, schedules
    sent, replies = [], []
    llm_provider._call_groq, llm_provider.fallback_configured = (lambda prompt, *a, **k: (sent.append(prompt), replies.pop(0) if replies else "")[1]), lambda: False
    asha = signed.client(api)
    root = signed.database().connect("ast_owner", autocommit=True)
    one = lambda sql, *a: root.execute(sql, a).fetchone()[0]
    team = signed.team("Sales", asha="owner", ben="editor", cleo="viewer", dan="editor")
    boss, ben, cleo, dan = (asha.another(n).within(team) for n in ("asha", "ben", "cleo", "dan"))
    space = lambda name, role: signed.space(team, name, role)

    def send(who, method, path, body=None, data=None, headers=None):
        signed.reset_limits()
        llm_provider.cached_llm_call.clear()
        with contextlib.redirect_stdout(io.StringIO()):
            return who.request(method, path, headers={**H, **(headers or {})}, **({"content": data} if data is not None else {"json": body} if body is not None else {})).json()

    def work():
        with contextlib.redirect_stdout(io.StringIO()):
            return checks.do()
    send(boss, "POST", "/privacy", {"level": "standard", "backup": "not_high", "highRisk": "allow", "viewersDownload": False})
    week = brief_rows.week_of(datetime.now(UTC), "Asia/Kolkata")
    sunday = week + timedelta(days=6)

    def table(last):
        return pd.DataFrame([((week - timedelta(weeks=9 - i) + timedelta(days=d)).isoformat(), r, k, (last if i == 9 else 400) / 28, n) for i in range(10) for d in range(7) for r in ("North", "South")
                             for k, n in (("Zebulon Desk", "Quillonne Persona"), ("Yolanda Desk", "Tarquin Persona"))], columns=["day", "region", "desk", "amount", "customer_name"])

    def upload(who, name, df):
        url = send(who, "POST", "/upload", data=df.to_csv(index=False).encode(), headers={"x-filename": name})["url"]
        send(who, "POST", "/profile", {"fileUrl": url, "filename": name})
        return next(d["id"] for d in send(who, "GET", "/datasets")["datasets"] if d["name"] == name), {"fileUrl": url, "filename": name}
    mark = lambda who, file, private, column="desk": send(who, "POST", "/privacy/column", {**file, "column": column, "private": private})
    regular = lambda who, name, dataset: send(who, "POST", "/feeds", {"name": name, "datasetId": dataset, "dateColumn": "day", "completeTo": sunday.isoformat()})["feed"]["id"]
    newer = lambda who, feed, dataset: send(who, "POST", f"/feeds/{feed}/files", {"datasetId": dataset, "completeTo": sunday.isoformat()})
    define = lambda who, feed, name, *splits, **more: send(who, "POST", "/metrics", {"feedId": feed, "name": name, "definition": {"calculation": {"agg": "sum", "column": "amount"}, "splits": list(splits)}, **more})

    print("== a private column and newer data ==")
    first, file = upload(ben, "one.csv", table(290))
    feed = regular(ben, "Orders", first)
    check("an owner marks it", mark(boss, file, True)["success"] and mark(boss, file, False, "customer_name")["success"])
    second, file2 = upload(ben, "two.csv", table(291))
    newer(ben, feed, second)
    rules = dict(root.execute("SELECT name, private FROM dataset_column_rules WHERE dataset_id = %s", (second,)).fetchall())
    check("it is private in the newer file, and nothing else went on", rules == {"desk": True}, rules)
    send(ben, "POST", "/metrics/suggestions", {"feedId": feed})
    check("... so its values are not sent", sent and "Zebulon" not in "".join(sent) and "desk" in "".join(sent), sent)
    check("... no metric is split by it", define(ben, feed, "By desk", "desk")["success"] is False)
    check("... and an editor cannot take the mark off", mark(ben, file2, False)["success"] is False)
    held, file3 = upload(ben, "three.csv", table(292).drop(columns=["amount"]))
    define(ben, feed, "Net revenue", "region")
    check("in a file that is held it is private too", newer(ben, feed, held)["state"] == "held" and one("SELECT private FROM dataset_column_rules WHERE dataset_id = %s AND name = 'desk'", held) is True)
    other = signed.team("Other", eve="owner")
    spare, _ = upload(ben, "spare.csv", table(280))              # has no marks
    theirs, _ = upload(asha.another("eve").within(other), "theirs.csv", table(281))
    n = one("SELECT count(*) FROM dataset_column_rules")

    def carried(who, source, target):
        with database.transaction(who) as conn:
            conn.execute("SELECT ast_carry_private_columns(%s, %s)", (source, target))
        return one("SELECT count(*) FROM dataset_column_rules") - n
    eve = signed.space(other, "eve", "owner")
    check("the function does nothing for a viewer", carried(space("cleo", "viewer"), first, spare) == carried(space("cleo", "editor"), first, spare) == 0)
    check("... nor from or to a file of another workspace", (carried(eve, first, theirs), carried(space("ben", "editor"), first, theirs), carried(eve, first, spare)) == (0, 0, 0))
    check("... and works for an editor of this one", carried(space("ben", "editor"), first, spare) == 1)

    print("\n== marked after a metric is split by it ==")
    d2, f2 = upload(ben, "desks.csv", table(250))
    feed2 = regular(ben, "Desks", d2)
    made = define(ben, feed2, "Desk total", "desk", "region")["metric"]["id"]
    send(ben, "POST", "/kpis", {"metricId": made, "period": "week"})
    work()
    why = lambda who=cleo: send(who, "GET", f"/metrics/{made}/why")["why"]
    check("before: the groups are shown", "Zebulon" in str(why()))
    mark(ben, f2, True)
    now = why()
    check("after: they are not, and it says why; the others are", "Zebulon" not in str(now) and "Yolanda" not in str(now) and ["personal data" in s.get("withheld", "") for s in now["splits"] if s["column"] == "desk"] == [True]
          and any(s["column"] == "region" and s.get("groups") for s in now["splits"]), now)
    send(ben, "POST", f"/metrics/{made}/explain", {})
    send(ben, "POST", "/briefs", {})
    work()
    brief = send(ben, "GET", f"/briefs/{send(ben, 'GET', '/briefs')['briefs'][0]['id']}")["brief"]
    check("a new explanation and a new brief do not name them", "Desk total" in str(brief) and not any(x in str(brief) + str(send(ben, "GET", "/results")) for x in ("Zebulon", "Yolanda")), brief)

    print("\n== names ==")
    count = lambda: (one("SELECT count(*) FROM metrics"), one("SELECT count(*) FROM memory_entries"))
    n = count()
    for label, r in {"a metric with a name of the table": define(ben, feed2, "Revenue of Quillonne Persona"), "... in its description": define(ben, feed2, "Fine", description="Asked for by Tarquin Persona"), "... with an email": define(ben, feed2, "For jane.doe@example.com"),
                     "a value of a column that was marked": define(ben, feed2, "Only Zebulon Desk"), "a change of the name": send(ben, "PATCH", f"/metrics/{made}", {"version": 1, "name": "Quillonne Persona"}),
                     "a note for every table": send(ben, "POST", "/memory", {"kind": "note", "text": "Quillonne Persona pays late"})}.items():
        check(f"refused: {label}", r["success"] is False and "personal data" in r["error"] and count() == n, r)
    check("other names are taken", define(ben, feed2, "Revenue of the North")["success"] and send(ben, "POST", "/memory", {"kind": "note", "text": "The north opened in March"})["success"])
    root.execute("UPDATE metrics SET name = 'Total of Quillonne Persona' WHERE id = %s", (made,))          # as it may be from before
    sent.clear()
    send(ben, "POST", "/metrics/investigate", {"question": "is there something odd about the money?"})
    check("one from before is masked where the AI picks from a list", len(sent) == 1 and "Quillonne" not in sent[0] and "Net revenue" in sent[0], sent)
    prompt = writer._prompt({"f1": {"name": "Total of Quillonne", "change": "fell by 3%"}}, "one week")
    check("the writer is told no name and no figure", "Quillonne" not in prompt and "3%" not in prompt and "{f1.name}" in prompt)
    root.execute("UPDATE metrics SET name = 'Desk total' WHERE id = %s", (made,))

    print("\n== a check whose person loses the role ==")
    for label, change in {"made a viewer": lambda: send(boss, "POST", "/workspace/role", {"person": str(signed.user_id("dan").person), "role": "viewer"}), "put out": lambda: send(boss, "POST", "/workspace/remove", {"person": str(signed.user_id("dan").person)})}.items():
        signed.put_in(team, "dan", "editor")
        root.execute("UPDATE jobs SET status = 'done', ended_at = now() WHERE status = 'waiting'")
        with database.transaction(space("dan", "editor")) as conn:
            from storage import checks as check_rows
            check_rows.soon(conn, space("dan", "editor"), feed_id=feed2)
        job_queue.start(space("dan", "editor"), job_queue.REPORT, feeds.as_id(d2))
        done = change()
        rows = {k: (s, str(p)) for k, s, p in root.execute("SELECT kind, status, created_by FROM jobs WHERE ended_at IS NULL OR status = 'cancelled' ORDER BY created_at").fetchall()}
        check(f"{label}: the check waits on, for an owner; their other work is cancelled", done["success"] and rows["check_feed"] == ("waiting", str(signed.user_id("asha").person)) and rows["auto_analyze"][0] == "cancelled", (done, rows))
        check("... and is done", work() == 1 and one("SELECT count(*) FROM jobs WHERE kind = 'check_feed' AND status = 'waiting'") == 0)
    signed.put_in(team, "dan", "editor")

    print("\n== a colleague's work ==")
    refused = lambda who, path: (lambda r: r["success"] is False and "owner" in r["error"])(send(who, "DELETE", path)) and send(boss, "GET", path)["success"]
    d3, _ = upload(ben, "mine.csv", table(100))
    feed3 = regular(ben, "Mine", d3)
    m3 = define(ben, feed3, "My total")["metric"]["id"]
    k3 = send(ben, "POST", "/kpis", {"metricId": m3, "period": "week", "rules": [{"kind": "limit", "settings": {"below": 300}}]})["kpi"]["id"]
    work()
    alert = next(a["id"] for a in send(ben, "GET", "/alerts")["alerts"] if a["kpiId"] == k3)
    may = lambda: [send(ben, "GET", p + "/deletion")["success"] for p in (f"/kpis/{k3}", f"/metrics/{m3}", f"/feeds/{feed3}", f"/datasets/{d3}")]
    check("their own things: they may", may() == [True] * 4, may())
    send(dan, "PATCH", f"/alerts/{alert}", {"state": "seen", "note": ""})
    check("a colleague only looked at the alert: they still may", may() == [True] * 4, may())
    send(dan, "PATCH", f"/alerts/{alert}", {"state": "seen", "note": "The shop was closed"})
    check("a colleague wrote a note on the alert: only an owner may", all(refused(ben, p) for p in (f"/kpis/{k3}", f"/metrics/{m3}", f"/feeds/{feed3}", f"/datasets/{d3}")), may())
    send(ben, "PATCH", f"/alerts/{alert}", {"state": "seen", "note": ""})
    schedules.put(space("asha", "owner"), "fetch", feeds.as_id(feed3), None, time(6), "UTC", True, "https://docs.google.com/spreadsheets/d/1SheetOfTheOwner0123456789/edit")
    check("the daily sheet of an owner: the regular table stays", may()[2] is False and refused(ben, f"/feeds/{feed3}"), may())
    root.execute("DELETE FROM schedules")
    root.execute("DELETE FROM briefs")
    v = root.execute("SELECT id FROM dataset_versions WHERE dataset_id = %s", (d3,)).fetchone()[0]
    b = brief_rows.add(space("ben", "editor"), week, {"name": "week", "figures": []}, [{"text": "a"}], [], [brief_rows.Source(feeds.as_id(feed3), feeds.as_id(d3), v, sunday)], True)
    check("their own brief: the file may go", may()[3] is True, may())
    seen = send(dan, "GET", f"/briefs/{b}")["brief"]["seen"]
    send(dan, "PATCH", f"/briefs/{b}", {"seen": seen, "lines": ["a", "A paragraph of Dan"]})
    check("a colleague wrote a paragraph in it: only an owner may", may()[3] is False and refused(ben, f"/datasets/{d3}"), may())
    check("an owner deletes it all", all(send(boss, "DELETE", p) == {"success": True} for p in (f"/kpis/{k3}", f"/metrics/{m3}", f"/feeds/{feed3}", f"/datasets/{d3}")))

    print("\n== straight to the database ==")
    def raises(sql, *a):
        try:
            with database.transaction(eve) as conn:
                conn.execute(sql, a)
        except psycopg.Error as e:
            return type(e).__name__
        return ""
    run = root.execute("SELECT metric_version_id, dataset_version_id, period, complete_to FROM metric_runs LIMIT 1").fetchone()
    check("a value on a computation of another workspace is refused", raises("INSERT INTO metric_values (metric_version_id, dataset_version_id, period, complete_to, period_start, workspace_id, value, rows_used) VALUES (%s, %s, %s, %s, '1999-01-04', %s, 1, 1)", *run, other) == "ForeignKeyViolation")
    check("a brief does not name a definition of another workspace", brief_rows.add(eve, date(2026, 11, 2), {"name": "w", "figures": []}, [], [run[0]], [], True) is None and one("SELECT count(*) FROM briefs WHERE workspace_id = %s", other) == 0)

    print("\n== a check that was cancelled ==")
    job = one("SELECT id FROM jobs WHERE kind = 'check_feed' LIMIT 1")
    root.execute("UPDATE jobs SET status = 'cancelled', ended_at = now(), lease_until = NULL WHERE id = %s", (job,))
    said = send(boss, "POST", "/jobs/status", {"jobId": str(job)})
    check("asked about, it says so in words", said.get("cancelled") is True and "stopped" in said["error"], said)
    root.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
